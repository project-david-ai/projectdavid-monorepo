# src/api/entities_api/daemons/purge_expired_evidence.py
#!/usr/bin/env python3
"""
purge_expired_evidence.py
─────────────────────────
Deletes the evidence that is older than its period: 365 days (spec 006 FR-014, INV-LED-09).

What goes
─────────
  1. The execution ledger of a Run and of everything that it delegated (epochs, actors, events,
     delegations and released holds), as a whole, once nothing in it is younger than the period.
  2. A Run whose conversation is gone, with its Actions, once the ledger has let go of it.
  3. Audit records older than the period.
  4. The ledger's anchors of the months before the oldest ledger that is still there, where
     LEDGER_ANCHOR_SINK keeps them in a directory (docs/execution-ledger-anchors.md).
  5. Entries of the deletion journal that no kept backup needs any more
     (docs/restoring-a-backup.md). Their period is DELETION_JOURNAL_DAYS, not the one above.

What stays
──────────
  Everything that an open evidence hold names (daemons/evidence_holds.py places and releases
  holds), the Runs of conversations that still exist, and the billing evidence, which has a
  period of its own.

  The period is not a setting. DRY_RUN says what would go.

Environment variables  (same .env the API uses)
────────────────────────────────────────────────
  DATABASE_URL           — resolved automatically via database.py
  LEDGER_ANCHOR_SINK     — where the anchor daemon writes (default: log)
  DELETION_JOURNAL_DAYS  — how long a deletion is noted   (default: 35)
  CHECK_INTERVAL_SECONDS — daemon polling interval        (default: 3600)
  PURGE_BATCH_SIZE       — rows looked up at a time       (default: 200)
  DRY_RUN                — "true" to log without deleting (default: false)

Usage
─────
  # What would go
  DRY_RUN=true python .../purge_expired_evidence.py --once --skip-wait

  # One pass
  python .../purge_expired_evidence.py --once

  # Daemon (supervisord)
  python .../purge_expired_evidence.py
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
from src.api.entities_api.services.deletion_journal import forget_old
from src.api.entities_api.services.evidence_retention import Expired, expire_evidence
from src.api.entities_api.services.execution_ledger_integrity import (
    AnchorSink,
    build_anchor_sink,
)
from src.api.entities_api.services.execution_ledger_service import (
    EVIDENCE_PERIOD_SECONDS,
)

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("purge-expired-evidence")

# ── Config ────────────────────────────────────────────────────────────────────

CHECK_INTERVAL: int = int(os.getenv("CHECK_INTERVAL_SECONDS", "3600"))
BATCH_SIZE: int = int(os.getenv("PURGE_BATCH_SIZE", "200"))
DRY_RUN: bool = os.getenv("DRY_RUN", "false").lower() == "true"


def _sink() -> Optional[AnchorSink]:
    """Where the anchors are. A mistyped setting stops the anchor daemon, not this one."""
    try:
        return build_anchor_sink(os.getenv("LEDGER_ANCHOR_SINK"))
    except ValueError as exc:
        log.error("No anchor file goes: %s", exc)
        return None


def run_cycle() -> Expired:
    gone = expire_evidence(batch=BATCH_SIZE, dry_run=DRY_RUN, sink=_sink())
    log.info(
        "%sOlder than %d days — ledgers: %d (events: %d)  runs: %d  audit records: %d  "
        "anchor files: %d",
        "[DRY_RUN] would delete. " if DRY_RUN else "",
        EVIDENCE_PERIOD_SECONDS // 86_400,
        gone.ledgers,
        gone.events,
        gone.runs,
        gone.audit_records,
        gone.anchor_files,
    )
    log.info(
        "%sEntries of the deletion journal: %d",
        "[DRY_RUN] would delete. " if DRY_RUN else "",
        forget_old(dry_run=DRY_RUN),
    )
    return gone


def run_daemon() -> None:
    log.info(
        "=== Evidence purge daemon started | interval=%ds | DRY_RUN=%s ===",
        CHECK_INTERVAL,
        DRY_RUN,
    )
    while True:
        try:
            run_cycle()
        except Exception as exc:
            log.error("The evidence purge failed: %s", exc, exc_info=True)
        time.sleep(CHECK_INTERVAL)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Delete the evidence that is older than its period"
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
    args = parser.parse_args(argv)
    if not args.skip_wait:
        wait_for_databases()
    if args.once:
        run_cycle()
        return 0
    run_daemon()
    return 0


if __name__ == "__main__":
    sys.exit(main())
