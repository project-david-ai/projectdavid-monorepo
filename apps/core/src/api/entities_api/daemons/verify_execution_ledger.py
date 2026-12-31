# src/api/entities_api/daemons/verify_execution_ledger.py
#!/usr/bin/env python3
"""
verify_execution_ledger.py
──────────────────────────
Read-only audit of the execution-event hash chains (GAP-17, INV-LED-05).

What it does
────────────
  1. Recomputes every event's digest from the stored row and checks that each event
     names the digest of the one before it. This finds an edited event and an event
     removed from the middle of a chain.
  2. With --anchors, compares each chain with the anchors that
     daemons/anchor_execution_ledger.py published: the Nth event of an epoch must still
     carry the digest anchored for N, and the epoch must not hold fewer events than were
     anchored. This finds a chain that was rewritten consistently and one that lost its
     newest events, which step 1 cannot see. An anchored epoch that is gone from the
     database is reported as well (an erased account removes its epochs, so compare the
     report with the erasure receipts before calling it tampering), unless its last anchor is
     older than the period after which evidence is deleted: it is counted as expired.

  Nothing is written to the database.

Usage
─────
  # Chains only
  python -m src.api.entities_api.daemons.verify_execution_ledger

  # Chains against collected anchors (lines containing LEDGER_ANCHOR; other lines are
  # skipped, so the raw output of the anchor daemon or a log export works; - is stdin, and
  # the directory of LEDGER_ANCHOR_SINK=dir:<path> stands for the files in it)
  python -m src.api.entities_api.daemons.verify_execution_ledger --anchors anchors.log

  # One epoch
  python -m src.api.entities_api.daemons.verify_execution_ledger --epoch <epoch id>

Exit status: 0 when every chain verifies, 1 when a problem was found, 2 when an anchor
file could not be read.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Callable, List, Optional, Sequence, TextIO

from sqlalchemy.orm import Session

from src.api.entities_api.services.execution_ledger_integrity import (
    AnchorFormatError,
    DirectoryAnchorSink,
    LedgerAnchor,
    read_anchors,
    verify_ledger,
)


class UnreadableAnchors(Exception):
    """An anchor file cannot be opened or holds a damaged anchor."""


def _files_of(path: str) -> List[str]:
    if not os.path.isdir(path):
        return [path]
    files = [str(each) for each in DirectoryAnchorSink(path).files()]
    if not files:
        raise UnreadableAnchors(f"no anchor file in the directory {path}")
    return files


def _load_anchors(paths: Sequence[str]) -> List[LedgerAnchor]:
    anchors: List[LedgerAnchor] = []
    for path in [file for each in paths for file in _files_of(each)]:
        try:
            if path == "-":
                anchors.extend(read_anchors(sys.stdin))
            else:
                with open(path, encoding="utf-8", errors="replace") as handle:
                    anchors.extend(read_anchors(handle))
        except OSError as exc:
            raise UnreadableAnchors(
                f"cannot read the anchor file {path}: {exc}"
            ) from exc
        except AnchorFormatError as exc:
            raise UnreadableAnchors(f"{path}: {exc}") from exc
    return anchors


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    out: Optional[TextIO] = None,
    session_factory: Optional[Callable[[], Session]] = None,
) -> int:
    parser = argparse.ArgumentParser(
        description="Verify the execution-event hash chains, optionally against anchors"
    )
    parser.add_argument(
        "--anchors",
        action="append",
        default=[],
        metavar="FILE",
        help="a file holding LEDGER_ANCHOR lines, or the directory of the anchor files "
        "('-' reads stdin); repeat for several",
    )
    parser.add_argument(
        "--epoch",
        action="append",
        default=[],
        metavar="EPOCH_ID",
        help="check only this epoch; repeat for several",
    )
    args = parser.parse_args(argv)
    out = out or sys.stdout

    try:
        anchors = _load_anchors(args.anchors)
    except UnreadableAnchors as exc:
        print(f"ERROR {exc}", file=out)
        return 2

    if session_factory is None:
        from src.api.entities_api.db.database import SessionLocal

        session_factory = SessionLocal
    db = session_factory()
    try:
        result = verify_ledger(db, anchors=anchors, epoch_ids=args.epoch or None)
    finally:
        db.close()

    print("MODE: READ ONLY", file=out)
    print(f"EPOCHS CHECKED: {result.epochs}", file=out)
    print(f"EVENTS CHECKED: {result.events}", file=out)
    print(f"ANCHORS CHECKED: {result.anchors}", file=out)
    print(f"EPOCHS EXPIRED: {result.expired}", file=out)
    for report in result.failed:
        for problem in report.problems:
            event = "-" if problem.event_id is None else problem.event_id
            print(
                f"PROBLEM epoch={report.epoch_id} kind={problem.kind} "
                f"event={event} {problem.detail}",
                file=out,
            )
    if result.ok:
        print("LEDGER CHAINS OK", file=out)
        return 0
    print(f"LEDGER CHAIN PROBLEMS: {len(result.failed)} epoch(s)", file=out)
    return 1


if __name__ == "__main__":
    sys.exit(main())
