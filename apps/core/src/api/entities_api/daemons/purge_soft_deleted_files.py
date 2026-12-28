# src/api/entities_api/daemons/purge_soft_deleted_files.py
#!/usr/bin/env python3
"""
purge_soft_deleted_files.py
───────────────────────────
Hard-purges File records that have been soft-deleted (deleted_at IS NOT NULL)
and whose grace period has elapsed.

Soft-delete stamps deleted_at but preserves the physical Samba bytes and the
DB row for the grace window.  No route restores a deleted file.  This daemon
is what actually performs the final irreversible destruction once the window
has closed.

Deletion order (safest first):
  a. Remove the physical file from the Samba share
  b. Delete FileStorage row  (or let CASCADE handle it)
  c. Delete File row

Once a day it also looks for the objects of uploads that stopped before their commit, which
no row names (services/orphaned_uploads.py). It only counts them, unless
PURGE_ORPHANED_UPLOADS=true: a removal can't be undone, and where two databases write to one
bucket and prefix, or the database was restored from an older copy, an object without a row
here may be a file that is still wanted.

Usage
  DRY_RUN=true python purge_soft_deleted_files.py --once
  python purge_soft_deleted_files.py --once
  python purge_soft_deleted_files.py          # daemon

Environment variables:
  SHARED_PATH              — host path mounted as Samba share root (default: ./shared_data)
  CHECK_INTERVAL_SECONDS   — daemon polling interval in seconds    (default: 300)
  SOFT_DELETE_GRACE_HOURS  — hours after deleted_at before purge   (default: 48)
  DRY_RUN                  — "true" to log without deleting        (default: false)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text

load_dotenv()

from src.api.entities_api.db.database import SessionLocal, wait_for_databases
from src.api.entities_api.services.ingestion.source_deletion import (
    delete_source,
    remove_storage_replicas,
)

# ─── Logging ──────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("soft-delete-file-purge")

# ─── Config ───────────────────────────────────────────────────────────────────

SHARED_PATH: str = os.getenv("SHARED_PATH", "./shared_data")
CHECK_INTERVAL: int = int(os.getenv("CHECK_INTERVAL_SECONDS", "300"))
GRACE_HOURS: int = int(os.getenv("SOFT_DELETE_GRACE_HOURS", "48"))
DRY_RUN: bool = os.getenv("DRY_RUN", "false").lower() == "true"

# ─── Helpers ──────────────────────────────────────────────────────────────────


def samba_path(storage_path: str) -> Path:
    root = Path(SHARED_PATH).resolve()
    if not DRY_RUN and not root.is_dir():
        raise ValueError("Samba share root is unavailable.")
    relative = Path(storage_path)
    path = root / relative
    if (
        relative.is_absolute()
        or not path.resolve().is_relative_to(root)
        or path == root
    ):
        raise ValueError("Storage path escapes the Samba share.")
    return path


def delete_physical_file(path: Path) -> bool:
    if DRY_RUN:
        log.info("[DRY_RUN] Would delete physical file: %s", path)
        return True
    try:
        path.unlink(missing_ok=True)
        log.debug("Deleted or already absent: %s", path)
        return True
    except OSError as exc:
        log.error("Failed to delete %s: %s", path, exc)
        return False


# ─── Core logic ───────────────────────────────────────────────────────────────


def purge_soft_deleted(session) -> tuple[int, int]:
    """Recheck the grace period under the tenant lock before removing bytes."""
    cutoff = int(time.time() - GRACE_HOURS * 3600)
    candidates = session.execute(
        text(
            """
        SELECT DISTINCT f.id, f.user_id FROM files f
        JOIN file_storage fs ON fs.file_id = f.id
        WHERE f.deleted_at IS NOT NULL AND f.deleted_at < :cutoff
        ORDER BY f.id
    """
        ),
        {"cutoff": cutoff},
    ).all()
    session.rollback()

    def eligible(source, replicas):
        return source.deleted_at is not None and source.deleted_at < cutoff

    def remove(targets):
        from projectdavid_services.storage import get_storage_backend

        # Only a legacy Samba row is found through SHARED_PATH, where the share is mounted.
        # Every other copy is where its backend's settings put it: forcing SHARED_PATH on a
        # local copy under STORAGE_LOCAL_ROOT found nothing there, and its row was deleted.
        def _factory(system):
            if system == "samba":
                if os.getenv("STORAGE_BACKEND", "local").strip().lower() == "local":
                    return get_storage_backend("local", local_root_override=SHARED_PATH)
                return get_storage_backend("samba", local_root_override=SHARED_PATH)
            return get_storage_backend(system)

        return remove_storage_replicas(targets, backend_factory=_factory)

    attempted = deleted = 0
    for file_id, owner_id in candidates:
        try:
            result = delete_source(
                session,
                owner_id,
                file_id,
                eligible=eligible,
                remove_replica_rows=remove,
                dry_run=DRY_RUN,
            )
            if result:
                if DRY_RUN:
                    session.rollback()
                    log.info("[DRY_RUN] Would remove source | file_id=%s", file_id)
                else:
                    session.commit()
                    log.info(
                        "Source removed; managed locators retained | file_id=%s",
                        file_id,
                    )
                attempted += 1
                deleted += 1
            else:
                session.rollback()
        except Exception as exc:
            attempted += 1
            session.rollback()
            log.warning(
                "Source purge incomplete; retaining recovery locators | file_id=%s | %s",
                file_id,
                type(exc).__name__,
            )
    return attempted, deleted


_swept_on = None  # the day whose sweep for orphaned uploads is complete


def sweep_uploads(session) -> None:
    """Once a day, count the bytes of uploads that stopped before their commit, and remove them
    where the operator has said so (PURGE_ORPHANED_UPLOADS)."""
    global _swept_on
    today = time.strftime("%Y%m%d", time.gmtime())
    if _swept_on == today:
        return
    from src.api.entities_api.services.file_service import FileService
    from src.api.entities_api.services.orphaned_uploads import (
        BATCH,
        sweep_orphaned_uploads,
    )

    remove = os.getenv("PURGE_ORPHANED_UPLOADS", "false").strip().lower() == "true"
    report_only = DRY_RUN or not remove
    try:
        backend = FileService(session)._resolve_write_backend()
        try:
            found = sweep_orphaned_uploads(session, backend, dry_run=report_only)
        finally:
            backend.close()
    except Exception as exc:
        log.warning("Orphaned upload sweep failed | %s", type(exc).__name__)
        return
    finally:
        session.rollback()
    if report_only:
        if found:
            log.warning(
                "Uploads that no record names: %d%s. They are removed only with "
                "PURGE_ORPHANED_UPLOADS=true (and DRY_RUN off).",
                found,
                " or more" if found >= BATCH else "",
            )
        _swept_on = today
        return
    log.info("Orphaned uploads removed: %d", found)
    if found < BATCH:
        _swept_on = today


# ─── Entry points ─────────────────────────────────────────────────────────────


def run_once() -> None:
    log.info(
        "=== One-shot soft-delete purge | grace=%dh | SHARED_PATH=%s | DRY_RUN=%s ===",
        GRACE_HOURS,
        SHARED_PATH,
        DRY_RUN,
    )
    db = SessionLocal()
    try:
        attempted, deleted = purge_soft_deleted(db)
        sweep_uploads(db)
    finally:
        db.close()
    log.info("Done. %d/%d files hard-purged.", deleted, attempted)


def run_daemon() -> None:
    log.info(
        "=== Soft-delete purge daemon started | interval=%ds | grace=%dh | DRY_RUN=%s ===",
        CHECK_INTERVAL,
        GRACE_HOURS,
        DRY_RUN,
    )
    while True:
        try:
            db = SessionLocal()
            try:
                attempted, deleted = purge_soft_deleted(db)
                sweep_uploads(db)
            finally:
                db.close()
            log.info("Cycle complete. %d/%d files hard-purged.", deleted, attempted)
        except Exception as exc:
            log.error("Unexpected error during purge cycle: %s", exc, exc_info=True)
        log.info("Sleeping %ds until next cycle…", CHECK_INTERVAL)
        time.sleep(CHECK_INTERVAL)


# ─── CLI ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Soft-deleted file hard-purge utility")
    parser.add_argument("--once", action="store_true", help="Single pass then exit")
    parser.add_argument(
        "--skip-wait", action="store_true", help="Skip DB readiness check"
    )
    args = parser.parse_args()

    if not args.skip_wait:
        wait_for_databases()

    if args.once:
        run_once()
    else:
        run_daemon()
