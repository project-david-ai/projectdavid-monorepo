"""Who is executing a Run: the epoch's heartbeat, read from the database (spec 014, INV-HRN-08).

A Run has one live execution attempt at a time, and that attempt is its newest epoch. The worker
that executes it renews ``last_seen_at`` on the epoch while it works. No other store is needed
and nothing here depends on the worker's process: any Core process that reads the epoch reaches
the same answer.

* ``held``      a worker renewed the lease within the stall window: it is alive, do not touch the Run.
* ``released``  the worker handed the Run back (to a client that must run a tool, say): nobody
                executes it, and the next worker continues the same attempt.
* ``stalled``   no worker has renewed the lease for longer than the stall window and none
                released it: the worker is presumed lost, and the next worker takes over with a
                new attempt. Presumed is not proved, so a takeover is always fenced (see ``session``):
                a slow worker that wakes up later finds that it no longer owns the Run.
* ``ended``     the attempt is over (the Run reached a terminal status).
* ``none``      no worker has begun to execute the Run.
"""

from __future__ import annotations

import os
import time
from typing import Optional

from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from src.api.entities_api.harness import vocabulary as v

DEFAULT_HEARTBEAT_SECONDS = 15
DEFAULT_STALL_SECONDS = 120

HELD = "held"
RELEASED = "released"
STALLED = "stalled"
ENDED = "ended"
NONE = "none"


def _seconds(name: str, default: int, minimum: int) -> int:
    try:
        value = int(os.getenv(name, "") or default)
    except ValueError:
        value = default
    return max(value, minimum)


def heartbeat_seconds() -> int:
    """How often a worker renews its lease (``AGENT_HARNESS_HEARTBEAT_SECONDS``)."""
    return _seconds("AGENT_HARNESS_HEARTBEAT_SECONDS", DEFAULT_HEARTBEAT_SECONDS, 1)


def stall_seconds() -> int:
    """How long without a renewal makes a worker presumed lost (``AGENT_HARNESS_STALL_SECONDS``).

    Never less than three heartbeats, so that one late renewal cannot look like a lost worker.
    """
    return max(
        _seconds("AGENT_HARNESS_STALL_SECONDS", DEFAULT_STALL_SECONDS, 1),
        3 * heartbeat_seconds(),
    )


def lease_state(
    db: Session, epoch: Optional[RunExecutionEpoch], *, now: Optional[int] = None
) -> str:
    """The state of the lease on ``epoch`` (one of the constants above)."""
    if epoch is None:
        return NONE
    if epoch.state not in v.ACTIVE_EPOCH_STATES:
        return ENDED
    newest = db.execute(
        select(ExecutionEvent.event_type)
        .where(
            ExecutionEvent.epoch_id == epoch.id,
            ExecutionEvent.event_type.in_(sorted(v.SESSION_EVENTS)),
        )
        .order_by(ExecutionEvent.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if newest == v.SESSION_RELEASED:
        return RELEASED
    seen = epoch.last_seen_at or epoch.created_at or 0
    current = int(time.time()) if now is None else now
    return HELD if current - int(seen) <= stall_seconds() else STALLED


def renew(db: Session, epoch_id: str, *, now: Optional[int] = None) -> bool:
    """Renew the lease on an epoch. False when the epoch has ended: the caller was superseded."""
    result = db.execute(
        update(RunExecutionEpoch)
        .where(
            RunExecutionEpoch.id == epoch_id,
            RunExecutionEpoch.state.in_(sorted(v.ACTIVE_EPOCH_STATES)),
        )
        .values(last_seen_at=int(time.time()) if now is None else now)
    )
    return bool(result.rowcount)
