# src/api/entities_api/daemons/agent_run_recovery.py
"""Close the Agent Mode Runs whose worker was lost (specs/014-agent-harness).

A worker that is lost leaves its Run ``in_progress`` and lets its lease run out. The next call
that continues the Run takes it over and carries on; nothing here is needed for that. A Run that
nobody continues would stay "stalled" for ever, and its owner would see a Run that never ends.
This program closes such Runs with an explicit failure.

The API's container runs it with ``--apply --serve``: a pass every
``AGENT_RUN_RECOVERY_INTERVAL_SECONDS`` (300; 0 makes none).

Read-only by default. ``--apply`` fails each stalled Run in one transaction, the one that every
Run status change uses: the transition closes the Run's open Actions (their outcome is
unknown), writes the ledger outcome (reason ``worker_lost``) and ends the attempt. A Run that
waits for its client (its lease was released) is never touched: waiting for a client is not a
lost worker. The lease is checked again under the Run's lock, so a worker that renewed it, or a
caller that took the Run over, between the scan and the repair keeps its Run.

Elsewhere run it without ``--serve`` from cron or a Kubernetes CronJob, like the other daemons
here.
"""

from __future__ import annotations

import argparse
import os
import time
from dataclasses import dataclass
from typing import List, Optional

from projectdavid_common.validation import StatusEnum
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionActor,
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.harness import lease, recorder
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.activation import run_is_agent_mode
from src.api.entities_api.models.models import Run
from src.api.entities_api.services.logging_service import LoggingUtility
from src.api.entities_api.services.runs_service import TERMINAL_RUN_STATUSES, RunService
from src.api.entities_api.utilities.safe_errors import RUN_STALLED

DEFAULT_OLDER_THAN_SECONDS = 3600
DEFAULT_INTERVAL_SECONDS = 300

LOG = LoggingUtility()
_sleep = time.sleep


@dataclass(frozen=True)
class Stalled:
    run_id: str
    attempt: int
    seconds_since_seen: int


def _stalled(
    db: Session, epoch: RunExecutionEpoch, *, older_than_seconds: int, now: int
) -> bool:
    seen = int(epoch.last_seen_at or epoch.created_at or 0)
    return (
        lease.lease_state(db, epoch, now=now) == lease.STALLED
        and now - seen >= older_than_seconds
    )


def scan(
    db: Session,
    *,
    older_than_seconds: int = DEFAULT_OLDER_THAN_SECONDS,
    limit: int = 500,
    now: Optional[int] = None,
) -> List[Stalled]:
    """At most ``limit`` Agent Mode Runs that no worker has renewed for ``older_than_seconds``.

    The attempts that were handed back to a client wait with no time limit, so they are the
    oldest ones of all: they are left out by the query, before anything is counted.
    """
    current = int(time.time()) if now is None else now
    older_than = max(int(older_than_seconds), lease.stall_seconds())
    handed_back = (
        select(ExecutionEvent.event_type)
        .where(
            ExecutionEvent.epoch_id == RunExecutionEpoch.id,
            ExecutionEvent.event_type.in_(sorted(v.SESSION_EVENTS)),
        )
        .order_by(ExecutionEvent.id.desc())
        .limit(1)
        .correlate(RunExecutionEpoch)
        .scalar_subquery()
    )
    epochs = db.execute(
        select(RunExecutionEpoch)
        .join(ExecutionActor, ExecutionActor.epoch_id == RunExecutionEpoch.id)
        .where(
            ExecutionActor.slot == v.ACTOR_SLOT,
            RunExecutionEpoch.state.in_(sorted(v.ACTIVE_EPOCH_STATES)),
            RunExecutionEpoch.run_id == RunExecutionEpoch.root_run_id,
            func.coalesce(
                RunExecutionEpoch.last_seen_at, RunExecutionEpoch.created_at, 0
            )
            <= current - older_than,
            func.coalesce(handed_back, "") != v.SESSION_RELEASED,
        )
        .order_by(RunExecutionEpoch.last_seen_at)
    ).scalars()
    found: List[Stalled] = []
    for epoch in epochs:
        if len(found) >= limit:
            break
        run = db.get(Run, epoch.run_id)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            continue
        if not _stalled(db, epoch, older_than_seconds=older_than, now=current):
            continue
        found.append(
            Stalled(
                run_id=run.id,
                attempt=epoch.epoch_number,
                seconds_since_seen=current
                - int(epoch.last_seen_at or epoch.created_at or 0),
            )
        )
    return found


def close(
    run_id: str,
    *,
    older_than_seconds: int = DEFAULT_OLDER_THAN_SECONDS,
    now: Optional[int] = None,
) -> bool:
    """Fail one stalled Agent Mode Run. False when it is no longer a stalled Run."""
    current = int(time.time()) if now is None else now
    older_than = max(int(older_than_seconds), lease.stall_seconds())
    with SessionLocal() as db:
        read_committed(db)
        run = db.execute(
            select(Run)
            .where(Run.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if (
            run is None
            or run.status in TERMINAL_RUN_STATUSES
            or not run_is_agent_mode(run)
        ):
            return False
        # The Run's lock first, then the attempt: the order of every Run status change.
        epoch = recorder.latest_epoch(db, run_id, lock=True)
        if (
            epoch is None
            or epoch.root_run_id != run_id
            or not _stalled(db, epoch, older_than_seconds=older_than, now=current)
        ):
            return False
        run.last_error = RUN_STALLED
        RunService._transition_with_artifact_recovery(db, run, StatusEnum.failed)
        db.commit()
        return True


def interval_seconds() -> int:
    value = os.getenv("AGENT_RUN_RECOVERY_INTERVAL_SECONDS", "").strip()
    return int(value) if value.isdecimal() else DEFAULT_INTERVAL_SECONDS


def serve(args: argparse.Namespace) -> None:
    """A pass, again and again, for as long as the process runs: one that fails (the database
    is away) does not stop the next."""
    every = interval_seconds()
    while True:
        if every:
            try:
                run_pass(args, quiet=True)
            except Exception as exc:
                LOG.warning("AGENT_RUN_RECOVERY_FAILED outcome=%s", type(exc).__name__)
        _sleep(every or 3600)


def run_pass(args: argparse.Namespace, *, quiet: bool = False) -> int:
    """One scan and, with ``--apply``, one repair. ``quiet`` says nothing when nothing is lost."""
    with SessionLocal() as db:
        found = scan(db, older_than_seconds=args.older_than_seconds, limit=args.limit)
    if quiet and not found:
        return 0
    print("MODE:", "APPLY" if args.apply else "DRY RUN")
    print(f"STALLED AGENT RUNS: {len(found)}")
    for item in found:
        print(
            f"STALLED run={item.run_id} attempt={item.attempt} "
            f"seconds_since_seen={item.seconds_since_seen}"
        )
    if not args.apply:
        print("DRY RUN COMPLETE - NO CHANGES")
        return 0

    closed = 0
    for item in found:
        if close(item.run_id, older_than_seconds=args.older_than_seconds):
            closed += 1
        else:
            print(f"SKIPPED {item.run_id}: it is no longer stalled")
    print(f"CLOSED: {closed}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Fail the stalled Runs (the default only lists them)",
    )
    parser.add_argument(
        "--older-than-seconds",
        type=int,
        default=DEFAULT_OLDER_THAN_SECONDS,
        help="Close a Run only when no worker has renewed it for this long "
        "(never less than the stall window of the lease)",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Make a pass every AGENT_RUN_RECOVERY_INTERVAL_SECONDS (300; 0 makes none)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=500,
        help="At most this many stalled Runs in one pass",
    )
    args = parser.parse_args(argv)
    if args.older_than_seconds <= 0 or args.limit <= 0:
        parser.error("--older-than-seconds and --limit must be positive")

    if args.serve:
        serve(args)
    return run_pass(args)


if __name__ == "__main__":
    raise SystemExit(main())
