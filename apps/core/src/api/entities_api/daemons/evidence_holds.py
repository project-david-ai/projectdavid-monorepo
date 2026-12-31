# src/api/entities_api/daemons/evidence_holds.py
#!/usr/bin/env python3
"""
evidence_holds.py
─────────────────
Keeps the evidence of a Run for an investigation or a legal duty (spec 006 FR-015, INV-LED-09).

Evidence is deleted after its period (daemons/purge_expired_evidence.py). A hold on a Run stops
that for the Run and for everything that it delegated: their ledger, their records and, where the
owner deletes the conversation meanwhile, what the Runs hold of it. It also keeps the account from
being erased until the hold is released. A hold has no end of its own: whoever placed it releases
it.

Usage (inside the API container)
────────────────────────────────
  python -m src.api.entities_api.daemons.evidence_holds list
  python -m src.api.entities_api.daemons.evidence_holds place <run id> \\
      --case <reference> --reason <code> --by <who>
  python -m src.api.entities_api.daemons.evidence_holds release <hold id>

  --reason is a short code such as investigation or legal_duty. A delegated Run is held with the
  Run that it worked for. Exit status: 0 done, 1 refused.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from typing import Optional, Sequence, TextIO

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.models.models import Run
from src.api.entities_api.services.conversation_cleanup import first_run
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerError,
    ExecutionLedgerService,
    LedgerNotFound,
)


def _day(at: Optional[int]) -> str:
    if at is None:
        return "-"
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d")


def _held_with(db, run_id: str) -> str:
    """The Run to hold for ``run_id``: the one of the owner's own conversation."""
    run = db.get(Run, run_id)
    if run is None:
        raise LedgerNotFound(f"Run not found: {run_id}")
    return first_run(db, run).id


def main(argv: Optional[Sequence[str]] = None, *, out: Optional[TextIO] = None) -> int:
    parser = argparse.ArgumentParser(description="Holds on the evidence of a Run")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="the holds that are open")
    place = commands.add_parser("place", help="keep the evidence of a Run")
    place.add_argument("run_id")
    place.add_argument("--case", required=True, help="the reference of the case")
    place.add_argument("--reason", required=True, help="a short code, no text")
    place.add_argument("--by", required=True, help="who authorised it")
    release = commands.add_parser("release", help="let the evidence go again")
    release.add_argument("hold_id")
    args = parser.parse_args(argv)
    out = out or sys.stdout

    ledger = ExecutionLedgerService()
    try:
        with SessionLocal.begin() as db:
            read_committed(db)
            if args.command == "place":
                hold = ledger.create_retention_hold(
                    db,
                    root_run_id=_held_with(db, args.run_id),
                    case_reference=args.case,
                    reason_code=args.reason,
                    authorised_by=args.by,
                )
                print(f"HELD {hold.root_run_id} hold={hold.id}", file=out)
            elif args.command == "release":
                hold = ledger.release_retention_hold(db, hold_id=args.hold_id)
                print(f"RELEASED {hold.root_run_id} hold={hold.id}", file=out)
            else:
                holds = ledger.open_retention_holds(db)
                print(f"OPEN HOLDS: {len(holds)}", file=out)
                for hold in holds:
                    print(
                        f"{hold.id} run={hold.root_run_id} since={_day(hold.created_at)} "
                        f"reason={hold.reason_code} case={hold.case_reference!r} "
                        f"by={hold.authorised_by!r}",
                        file=out,
                    )
    except ExecutionLedgerError as refused:
        print(f"REFUSED {refused}", file=out)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
