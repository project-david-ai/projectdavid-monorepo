"""Retry durable coding credential and Git revocation notifications.

A pass repeats what is due and deletes what was confirmed more than a day ago. One pass by
default; ``--serve`` repeats it. Mirrors
``reconcile_tool_invocations.py``. Never logs secrets, tokens, hosts, or raw
user IDs — only counts, revocation IDs, and fixed error codes.
"""

from __future__ import annotations

import argparse
import logging
import time

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.services import coding_revocations

log = logging.getLogger(__name__)

INTERVAL_SECONDS = 15
PAGE = 100


def run_once(sessions=SessionLocal) -> dict[str, int]:
    """Process due pending revocations once, purge old confirmed ones, return the counts."""
    counts = coding_revocations.process_due(sessions, limit=PAGE)
    counts["purged"] = coding_revocations.purge_confirmed(sessions, limit=PAGE)
    if any(counts.values()):
        log.info(
            "Coding revocation pass: confirmed=%d retried=%d purged=%d",
            counts["confirmed"],
            counts["retried"],
            counts["purged"],
        )
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile pending coding credential and Git revocations."
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Run continuously at a fixed interval.",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if not args.serve:
        run_once()
        return 0

    while True:
        try:
            run_once()
        except Exception as exc:
            log.error("Coding revocation pass failed (%s).", type(exc).__name__)
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
