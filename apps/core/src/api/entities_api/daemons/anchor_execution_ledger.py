# src/api/entities_api/daemons/anchor_execution_ledger.py
#!/usr/bin/env python3
"""
anchor_execution_ledger.py
──────────────────────────
Publishes the head of every active execution-event hash chain outside the database.

Why
───
  Each ledger event carries the digest of its predecessor, so an edited event breaks the
  chain, but whoever can write the table can rewrite a whole chain consistently. A chain
  is evidence only against a copy of its head that the database cannot reach. Every cycle
  this daemon writes one line per epoch that was active recently:

      LEDGER_ANCHOR {"anchored_at":...,"epoch_id":"...","event_count":N,"head_digest":"...",
      "last_seen_at":...,"v":2}

  The line holds no payload, owner or run. Keep it where the database's administrators
  cannot rewrite it (a write-once bucket, a log store with retention locks), then check the
  ledger with daemons/verify_execution_ledger.py --anchors <collected lines>.

What an anchor covers
─────────────────────
  Only what was committed when the cycle ran. Between two cycles (and for an event whose
  transaction stays open longer than LEDGER_ANCHOR_OVERLAP_SECONDS) an alteration is not
  yet covered. A failed cycle leaves its window open: the next one reads it again.

Environment variables  (same .env the API uses)
────────────────────────────────────────────────
  DATABASE_URL                    — resolved automatically via database.py
  LEDGER_ANCHOR_SINK              — "dir:<path>" (one file a month, each kept until all of
                                    it is older than the evidence), "file:<path>" (appended
                                    and synced to disk) or "log" (the output of this
                                    process). Default: the volume at /app/ledger_anchors
                                    where the stack mounts it, else "log"
  LEDGER_ANCHOR_INTERVAL_SECONDS  — seconds between cycles                    (default: 300)
  LEDGER_ANCHOR_OVERLAP_SECONDS   — epochs active this long before the previous cycle
                                    began are published again                 (default: 600)
  LEDGER_ANCHOR_LOOKBACK_SECONDS  — how far the first cycle of a process reaches back
                                    (default: 86400)

Usage
─────
  # Daemon (supervisord)
  python .../anchor_execution_ledger.py

  # One cycle
  python .../anchor_execution_ledger.py --once

  # Every epoch that holds events, once (first run on an existing database)
  python .../anchor_execution_ledger.py --once --all

Supervisord stanza
──────────────────
  [program:anchor_execution_ledger]
  command=python /app/src/api/entities_api/daemons/anchor_execution_ledger.py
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
from typing import Optional, Sequence

from dotenv import load_dotenv

load_dotenv()

# ── Reuse the centralised engine / session factory ────────────────────────────
from src.api.entities_api.db.database import wait_for_databases
from src.api.entities_api.services.execution_ledger_integrity import (
    DEFAULT_INTERVAL_SECONDS,
    DEFAULT_LOOKBACK_SECONDS,
    DEFAULT_OVERLAP_SECONDS,
    LedgerAnchorer,
    build_anchor_sink,
)

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("anchor-execution-ledger")

# ── Config ────────────────────────────────────────────────────────────────────


def _seconds(name: str, default: int, *, minimum: int) -> int:
    """A whole number of seconds from the environment; a bad value stops the daemon."""
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError:
        value = minimum - 1
    if value < minimum:
        raise SystemExit(
            f"{name} must be a whole number of seconds >= {minimum}, not {raw!r}"
        )
    return value


def build_anchorer() -> tuple[LedgerAnchorer, int]:
    """The anchorer the environment describes, and the seconds between its cycles."""
    try:
        sink = build_anchor_sink(os.getenv("LEDGER_ANCHOR_SINK"))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    interval = _seconds(
        "LEDGER_ANCHOR_INTERVAL_SECONDS", DEFAULT_INTERVAL_SECONDS, minimum=1
    )
    anchorer = LedgerAnchorer(
        sink,
        lookback_seconds=_seconds(
            "LEDGER_ANCHOR_LOOKBACK_SECONDS", DEFAULT_LOOKBACK_SECONDS, minimum=1
        ),
        overlap_seconds=_seconds(
            "LEDGER_ANCHOR_OVERLAP_SECONDS", DEFAULT_OVERLAP_SECONDS, minimum=0
        ),
    )
    return anchorer, interval


# ── Entry points ──────────────────────────────────────────────────────────────


def run_daemon(anchorer: LedgerAnchorer, interval: int) -> None:
    log.info("=== Ledger anchor daemon started | interval=%ds ===", interval)
    while True:
        try:
            published = anchorer.run_once()
            log.info("Published %d ledger anchor(s).", published)
        except Exception as exc:
            log.error(
                "Ledger anchoring failed, the window stays open | %s",
                exc,
                exc_info=True,
            )
        time.sleep(interval)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publish the head of every active execution-event hash chain"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single cycle then exit (default: run as daemon)",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="With --once: publish every epoch that holds events, not only recent ones",
    )
    parser.add_argument(
        "--skip-wait",
        action="store_true",
        help="Skip the DB readiness check (useful if DB is already confirmed up)",
    )
    args = parser.parse_args(argv)
    if args.all and not args.once:
        parser.error("--all needs --once")

    anchorer, interval = build_anchorer()
    if not args.skip_wait:
        wait_for_databases()

    if args.once:
        published = anchorer.run_once(everything=args.all)
        log.info("Published %d ledger anchor(s).", published)
        return 0
    run_daemon(anchorer, interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
