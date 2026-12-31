# src/api/entities_api/daemons/purge_orphaned_threads.py
#!/usr/bin/env python3
"""
purge_orphaned_threads.py
─────────────────────────
GDPR / housekeeping daemon — two complementary thread cleanup passes, one over what ended
deep research left behind, and one over the Runs of the threads that are gone.

Pass 1 — Orphaned threads  (GDPR)
  Threads without an owner: owner_id IS NULL, such as those that an erasure kept for
  their other participants.
  Messages must be deleted manually (no FK cascade on Message.thread_id).
  Retained for ORPHAN_THREAD_RETENTION_DAYS before deletion (default: 30), counted
  from the erasure that kept the thread; without one on record, from its creation.

Pass 2 — Abandoned threads  (housekeeping)
  Threads whose owner still exists but that were never used:
    owner_id IS NOT NULL
    AND no messages
    AND no runs
  Retained for ABANDONED_THREAD_RETENTION_DAYS before deletion (default: 7).
  thread_participants rows cascade automatically (FK ondelete=CASCADE).
  No messages to delete by definition.

Pass 3 — Research leftovers  (spec 005 FR-023)
  The threads of deep research workers and the temporary research Assistants whose Runs all
  ended RESEARCH_LEFTOVER_RETENTION_HOURS ago (default: 24) and that no evidence retention
  hold needs. Their Runs, Actions and execution ledger stay (services/research_cleanup.py).

Pass 4 — Runs of deleted conversations  (spec 005 FR-030)
  A Run whose conversation is gone loses what the conversation put into it: its instructions,
  its metadata, the definitions of its tools, and what its Actions were asked and answered. The
  deletion of a thread asks for this at once; this pass finds the Runs that were still at work
  then, those of threads that went another way, and those of the time before this pass existed.
  The record that the Run took place stays. A message that was being saved as its thread went is
  stored after it, and goes here too (services/conversation_cleanup.py).

Key schema facts (from models.py)
──────────────────────────────────
  Thread.created_at  — Integer (Unix epoch seconds), NOT a DateTime column.
  Message.thread_id  — plain String, no FK constraint, no DB-level cascade.
  Run.thread_id      — plain String, no FK constraint.
  thread_participants.thread_id — FK with ondelete=CASCADE (auto-deleted).

Deletion order
──────────────
  Orphaned  : DELETE messages → DELETE threads
  Abandoned : DELETE threads only (participants cascade; no messages by definition)

Environment variables  (same .env the API uses)
────────────────────────────────────────────────
  DATABASE_URL                    — resolved automatically via database.py
  ORPHAN_THREAD_RETENTION_DAYS    — orphan retention in days      (default: 30)
  ABANDONED_THREAD_RETENTION_DAYS — abandoned retention in days   (default: 7)
  RESEARCH_LEFTOVER_RETENTION_HOURS — research leftovers, hours   (default: 24)
  CHECK_INTERVAL_SECONDS          — daemon polling interval        (default: 3600)
  PURGE_BATCH_SIZE                — rows per batch deletion        (default: 200)
  DRY_RUN                         — "true" to log without deleting (default: false)

Usage
─────
  # Safe dry-run (both passes)
  DRY_RUN=true python .../purge_orphaned_threads.py --once --skip-wait

  # One-shot
  python .../purge_orphaned_threads.py --once

  # Daemon (supervisord)
  python .../purge_orphaned_threads.py

Supervisord stanza
──────────────────
  [program:purge_orphaned_threads]
  command=python /app/src/api/entities_api/daemons/purge_orphaned_threads.py
  directory=/app
  autostart=true
  autorestart=true
  startretries=5
  startsecs=10
  stdout_logfile=/dev/stdout
  stdout_logfile_maxbytes=0
  stderr_logfile=/dev/stderr
  stderr_logfile_maxbytes=0
  environment=PYTHONPATH="/app"
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from sqlalchemy import text

load_dotenv()

# ── Reuse the centralised engine / session factory ────────────────────────────
from src.api.entities_api.db.database import SessionLocal, wait_for_databases
from src.api.entities_api.services.erasure_content import ORPHANED_AT, stored_mapping

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("purge-orphaned-threads")

# ── Config ────────────────────────────────────────────────────────────────────

ORPHAN_RETENTION_DAYS: int = int(os.getenv("ORPHAN_THREAD_RETENTION_DAYS", "30"))
ABANDONED_RETENTION_DAYS: int = int(os.getenv("ABANDONED_THREAD_RETENTION_DAYS", "7"))
RESEARCH_RETENTION_HOURS: int = int(
    os.getenv("RESEARCH_LEFTOVER_RETENTION_HOURS", "24")
)
CHECK_INTERVAL: int = int(os.getenv("CHECK_INTERVAL_SECONDS", "3600"))
BATCH_SIZE: int = int(os.getenv("PURGE_BATCH_SIZE", "200"))
DRY_RUN: bool = os.getenv("DRY_RUN", "false").lower() == "true"


# ── Helpers ───────────────────────────────────────────────────────────────────


def _cutoff_epoch(retention_days: int) -> int:
    return int(
        (datetime.now(tz=timezone.utc) - timedelta(days=retention_days)).timestamp()
    )


def _batch_delete(session, batch_ids: list[str], label: str) -> tuple[int, int]:
    """
    Delete one batch of threads (and their messages if orphaned).

    Returns (threads_deleted, messages_deleted).
    """
    id_params = {f"id_{i}": v for i, v in enumerate(batch_ids)}
    in_clause = ", ".join(f":id_{i}" for i in range(len(batch_ids)))

    msg_count = 0

    if label == "orphaned":
        # Message.thread_id has no FK cascade — must delete manually.
        msg_result = session.execute(
            text(
                f"DELETE FROM messages WHERE thread_id IN ({in_clause})"  # nosec B608
            ),  # nosec B608
            id_params,
        )
        msg_count = msg_result.rowcount

    thr_result = session.execute(
        text(f"DELETE FROM threads WHERE id IN ({in_clause})"),  # nosec B608
        id_params,
    )
    # thread_participants cascades automatically on thread deletion.

    session.commit()
    return thr_result.rowcount, msg_count


# ── Pass 1: Orphaned threads (owner erased → owner_id IS NULL) ────────────────


def _past_retention(meta_data, cutoff: int) -> bool:
    """Whether an ownerless thread created before the cutoff is due.

    One that an erasure kept is due when the erasure lies before the cutoff too.
    """
    orphaned_at = stored_mapping(meta_data).get(ORPHANED_AT)
    return not (isinstance(orphaned_at, int) and orphaned_at >= cutoff)


def purge_orphaned_threads(session) -> tuple[int, int]:
    """
    Delete the ownerless threads whose ORPHAN_RETENTION_DAYS have passed,
    plus their messages (no FK cascade on Message.thread_id).

    Returns (threads_deleted, messages_deleted).
    """
    cutoff = _cutoff_epoch(ORPHAN_RETENTION_DAYS)
    threads_deleted = messages_deleted = 0
    after = ""

    while True:
        # By id, so that a batch of threads that are not yet due is passed over.
        rows = session.execute(
            text(
                """
                SELECT id, meta_data FROM threads
                WHERE  owner_id   IS NULL
                  AND  created_at  < :cutoff
                  AND  id          > :after
                ORDER BY id
                LIMIT  :batch_size
                """
            ),
            {"cutoff": cutoff, "after": after, "batch_size": BATCH_SIZE},
        ).fetchall()

        if not rows:
            break
        after = rows[-1].id

        due = [r.id for r in rows if _past_retention(r.meta_data, cutoff)]
        if due and DRY_RUN:
            threads_deleted += len(due)
        elif due:
            try:
                t, m = _batch_delete(session, due, "orphaned")
            except Exception as exc:
                session.rollback()
                log.error(
                    "[orphaned] Batch failed — rolled back | %s", exc, exc_info=True
                )
                raise
            threads_deleted += t
            messages_deleted += m
            log.info(
                "[orphaned] Batch: threads=%d  messages=%d  (running: %d / %d)",
                t,
                m,
                threads_deleted,
                messages_deleted,
            )

        if len(rows) < BATCH_SIZE:
            break
        time.sleep(0.05)

    log.info(
        "[orphaned]%s Past %d day(s) of retention — threads: %d  messages: %d",
        "[DRY_RUN] would delete." if DRY_RUN else "",
        ORPHAN_RETENTION_DAYS,
        threads_deleted,
        messages_deleted,
    )
    return threads_deleted, messages_deleted


# ── Pass 2: Abandoned threads (owner exists, never used) ─────────────────────


def purge_abandoned_threads(session) -> int:
    """
    Delete threads that have a live owner but were never used:
      - owner_id IS NOT NULL
      - no rows in messages for this thread_id
      - no rows in runs    for this thread_id
      - created_at older than ABANDONED_RETENTION_DAYS

    thread_participants rows cascade automatically (FK ondelete=CASCADE).
    There are no messages to delete by definition.

    Returns threads_deleted.
    """
    cutoff = _cutoff_epoch(ABANDONED_RETENTION_DAYS)

    count_row = session.execute(
        text(
            """
            SELECT COUNT(*) AS cnt
            FROM   threads t
            WHERE  t.owner_id   IS NOT NULL
              AND  t.created_at  < :cutoff
              AND  NOT EXISTS (
                       SELECT 1 FROM messages m WHERE m.thread_id = t.id
                   )
              AND  NOT EXISTS (
                       SELECT 1 FROM runs r WHERE r.thread_id = t.id
                   )
            """
        ),
        {"cutoff": cutoff},
    ).fetchone()

    total = count_row.cnt if count_row else 0
    log.info(
        "[abandoned] Threads with no messages/runs older than %d day(s): %d  (cutoff epoch=%d)",
        ABANDONED_RETENTION_DAYS,
        total,
        cutoff,
    )

    if total == 0:
        log.info("[abandoned] Nothing to purge.")
        return 0

    if DRY_RUN:
        log.info("[abandoned][DRY_RUN] Would delete %d abandoned thread(s).", total)
        return total

    threads_deleted = 0

    while True:
        rows = session.execute(
            text(
                """
                SELECT t.id
                FROM   threads t
                WHERE  t.owner_id   IS NOT NULL
                  AND  t.created_at  < :cutoff
                  AND  NOT EXISTS (
                           SELECT 1 FROM messages m WHERE m.thread_id = t.id
                       )
                  AND  NOT EXISTS (
                           SELECT 1 FROM runs r WHERE r.thread_id = t.id
                       )
                LIMIT  :batch_size
                """
            ),
            {"cutoff": cutoff, "batch_size": BATCH_SIZE},
        ).fetchall()

        if not rows:
            break

        batch_ids = [r.id for r in rows]
        id_params = {f"id_{i}": v for i, v in enumerate(batch_ids)}
        in_clause = ", ".join(f":id_{i}" for i in range(len(batch_ids)))

        try:
            result = session.execute(
                text(f"DELETE FROM threads WHERE id IN ({in_clause})"),  # nosec B608
                id_params,
            )
            # thread_participants cascade automatically — no manual step needed.
            session.commit()
        except Exception as exc:
            session.rollback()
            log.error("[abandoned] Batch failed — rolled back | %s", exc, exc_info=True)
            raise

        t = result.rowcount
        threads_deleted += t
        log.info(
            "[abandoned] Batch: threads=%d  (running total: %d)",
            t,
            threads_deleted,
        )

        if len(batch_ids) < BATCH_SIZE:
            break
        time.sleep(0.05)

    log.info("[abandoned] Complete — threads deleted: %d", threads_deleted)
    return threads_deleted


# ── Pass 3: Research leftovers ───────────────────────────────────────────────


def purge_research_leftovers() -> tuple[int, int]:
    """Threads and temporary Assistants of deep research whose Runs ended long enough ago."""
    from src.api.entities_api.services.research_cleanup import remove_research_leftovers

    threads, assistants = remove_research_leftovers(
        before=int(time.time()) - RESEARCH_RETENTION_HOURS * 3600, dry_run=DRY_RUN
    )
    log.info(
        "[research]%s Ended %d hour(s) ago — threads: %d  assistants: %d",
        "[DRY_RUN] would delete." if DRY_RUN else "",
        RESEARCH_RETENTION_HOURS,
        threads,
        assistants,
    )
    return threads, assistants


# ── Pass 4: Runs of deleted conversations ────────────────────────────────────


def purge_deleted_conversations() -> tuple[int, int]:
    """What conversations that are gone left in the records of their Runs, and as messages."""
    from src.api.entities_api.services.conversation_cleanup import (
        forget_deleted_conversations,
        remove_stray_messages,
    )

    emptied = forget_deleted_conversations(batch=BATCH_SIZE, dry_run=DRY_RUN)
    messages = remove_stray_messages(batch=BATCH_SIZE, dry_run=DRY_RUN)
    log.info(
        "[deleted]%s Runs of deleted conversations: %d  messages without a thread: %d",
        "[DRY_RUN] would empty and delete." if DRY_RUN else "",
        emptied,
        messages,
    )
    return emptied, messages


# ── Combined cycle ────────────────────────────────────────────────────────────


def run_cycle() -> None:
    """Run the passes, the first two inside a single DB session lifecycle."""
    db = SessionLocal()
    try:
        log.info("── Pass 1: orphaned threads ──────────────────────────────")
        orphan_t, orphan_m = purge_orphaned_threads(db)

        log.info("── Pass 2: abandoned threads ─────────────────────────────")
        abandoned_t = purge_abandoned_threads(db)

        log.info("── Pass 3: research leftovers ────────────────────────────")
        purge_research_leftovers()

        log.info("── Pass 4: runs of deleted conversations ─────────────────")
        purge_deleted_conversations()

        log.info(
            "Cycle summary — orphaned: %d threads / %d messages  |  abandoned: %d threads",
            orphan_t,
            orphan_m,
            abandoned_t,
        )
    finally:
        db.close()


# ── Entry points ──────────────────────────────────────────────────────────────


def run_once() -> None:
    log.info(
        "=== One-shot thread purge"
        " | orphan_retention=%dd | abandoned_retention=%dd | DRY_RUN=%s ===",
        ORPHAN_RETENTION_DAYS,
        ABANDONED_RETENTION_DAYS,
        DRY_RUN,
    )
    run_cycle()
    log.info("=== Done ===")


def run_daemon() -> None:
    log.info(
        "=== Thread purge daemon started"
        " | interval=%ds | orphan_retention=%dd | abandoned_retention=%dd | DRY_RUN=%s ===",
        CHECK_INTERVAL,
        ORPHAN_RETENTION_DAYS,
        ABANDONED_RETENTION_DAYS,
        DRY_RUN,
    )
    while True:
        try:
            run_cycle()
        except Exception as exc:
            log.error("Unexpected error during purge cycle: %s", exc, exc_info=True)
        log.info("Sleeping %d seconds until next cycle…", CHECK_INTERVAL)
        time.sleep(CHECK_INTERVAL)


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Orphaned + abandoned thread cleanup daemon"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single pass then exit (default: run as daemon)",
    )
    parser.add_argument(
        "--skip-wait",
        action="store_true",
        help="Skip the DB readiness check (useful if DB is already confirmed up)",
    )
    args = parser.parse_args()

    if not args.skip_wait:
        wait_for_databases()

    if args.once:
        run_once()
    else:
        run_daemon()
