# src/api/entities_api/daemons/run_metadata_audit.py
"""List the Runs whose metadata carries what a client should never have been able to write
(specs/015-execution-authority).

Until the engine's keys were reserved, a client could write the engine's own bookkeeping into
the metadata of a Run it created or changed (``POST /v1/runs``, ``PUT /v1/runs/{id}/metadata``,
``PATCH /v1/runs/{id}/fields``). The engine no longer reads an owner out of it, but a Run written
before that keeps its metadata, so an operator who wants to know whether anything ever did so can
ask this program. It finds three kinds of Run:

* ``owner``     the metadata names an owner (``batfish_owner_user_id``) other than the Run's own;
                the engine always writes the Run's owner there;
* ``lineage``   the metadata names a root or parent Run (``root_run_id``, ``parent_run_id``) that
                belongs to someone else;
* ``endpoint``  the metadata carries the removed model endpoint override (``vllm_base_url``,
                ``ollama_base_url``).

It only reads: there is no ``--apply``, it never changes a row, and it prints Run ids, owners and
the names of the keys, never the value of one (what a client wrote may be hostile text; the claimed
owner is shown cut short and quoted). Run it from cron or by hand, like the other programs here.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from typing import Iterator, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.models.models import Run

OWNER_KEY = "batfish_owner_user_id"
LINEAGE_KEYS = ("root_run_id", "parent_run_id")
ENDPOINT_KEYS = ("vllm_base_url", "ollama_base_url")

DEFAULT_BATCH_SIZE = 1000


@dataclass(frozen=True)
class Finding:
    kind: str  # owner | lineage | endpoint
    run_id: str
    run_owner: str
    key: str
    claimed: Optional[str] = None  # the claimed owner or Run id, never an endpoint


def _quoted(value: object) -> str:
    """A client's text, cut short and quoted so that it cannot add lines to the output."""
    return json.dumps(str(value)[:64])


def _runs(db: Session, *, batch_size: int) -> Iterator[Run]:
    """Every Run that has metadata, in id order, one batch at a time."""
    last = ""
    while True:
        batch = (
            db.execute(
                select(Run).where(Run.id > last).order_by(Run.id).limit(batch_size)
            )
            .scalars()
            .all()
        )
        if not batch:
            return
        for run in batch:
            yield run
        last = batch[-1].id
        db.expunge_all()


def scan(
    db: Session,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    max_runs: Optional[int] = None,
) -> List[Finding]:
    """The findings among the Runs of the database, read only."""
    findings: List[Finding] = []
    seen = 0
    for run in _runs(db, batch_size=batch_size):
        seen += 1
        if max_runs is not None and seen > max_runs:
            break
        meta = run.meta_data
        if not isinstance(meta, dict) or not meta:
            continue

        claimed_owner = meta.get(OWNER_KEY)
        if claimed_owner is not None and claimed_owner != run.user_id:
            findings.append(
                Finding("owner", run.id, run.user_id, OWNER_KEY, str(claimed_owner))
            )

        for key in LINEAGE_KEYS:
            claimed_run = meta.get(key)
            if not isinstance(claimed_run, str) or not claimed_run:
                continue
            other = db.execute(
                select(Run.user_id).where(Run.id == claimed_run)
            ).scalar_one_or_none()
            if other is not None and other != run.user_id:
                findings.append(
                    Finding("lineage", run.id, run.user_id, key, claimed_run)
                )

        for key in ENDPOINT_KEYS:
            if meta.get(key) is not None:
                findings.append(Finding("endpoint", run.id, run.user_id, key))
    return findings


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument(
        "--max-runs",
        type=int,
        default=None,
        help="Stop after this many Runs (the default reads them all)",
    )
    args = parser.parse_args(argv)
    if args.batch_size <= 0 or (args.max_runs is not None and args.max_runs <= 0):
        parser.error("--batch-size and --max-runs must be positive")

    with SessionLocal() as db:
        found = scan(db, batch_size=args.batch_size, max_runs=args.max_runs)
    print("MODE: READ ONLY")
    print(f"FINDINGS: {len(found)}")
    for item in found:
        line = (
            f"FINDING kind={item.kind} run={item.run_id} "
            f"run_owner={item.run_owner} key={item.key}"
        )
        if item.claimed is not None:
            line += f" claimed={_quoted(item.claimed)}"
        print(line)
    print("READ ONLY COMPLETE - NO CHANGES")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
