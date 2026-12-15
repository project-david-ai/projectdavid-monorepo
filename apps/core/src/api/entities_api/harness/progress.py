"""What an operator sees of an Agent Mode Run (spec 014, INV-HRN-07).

A read model over rows that already exist: the Run, its Actions, its newest epoch and the
ledger events of the harness. It adds no state. The caller has already established that the
Run belongs to the requester; a foreign Run answers exactly like a missing one before this
module is reached.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.api.entities_api.harness import lease, recorder
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.activation import run_is_agent_mode
from src.api.entities_api.models.models import Action, Run


def _action_counts(db: Session, run_id: str) -> Dict[str, Any]:
    rows = db.execute(
        select(Action.status, func.count())
        .where(Action.run_id == run_id)
        .group_by(Action.status)
    ).all()
    by_status = {
        recorder.status_text(status) or "unknown": count for status, count in rows
    }
    return {"total": sum(by_status.values()), "by_status": by_status}


def _newest(db: Session, run_id: str, types) -> Optional[ExecutionEvent]:
    return db.execute(
        select(ExecutionEvent)
        .where(
            ExecutionEvent.origin_run_id == run_id,
            ExecutionEvent.event_type.in_(sorted(types)),
        )
        .order_by(ExecutionEvent.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def build_progress(db: Session, run: Run) -> Dict[str, Any]:
    """The progress of ``run``: its mode, turn, attempt, lease, Actions, checkpoint and outcome."""
    status = recorder.status_text(run.status)
    progress: Dict[str, Any] = {
        "object": "agent_run.progress",
        "run_id": run.id,
        "agent_mode": run_is_agent_mode(run),
        "status": status,
    }
    if not progress["agent_mode"]:
        return progress

    epoch = recorder.latest_epoch(db, run.id)
    if epoch is not None and epoch.root_run_id != run.id:
        epoch = None  # a delegated child: its attempt belongs to its parent's execution

    state = lease.lease_state(db, epoch)
    seen = (epoch.last_seen_at or epoch.created_at) if epoch is not None else None
    session_event = _newest(
        db,
        run.id,
        {v.SESSION_STARTED, v.SESSION_CONTINUED, v.SESSION_RECOVERED},
    )
    budget = (
        session_event.details.get("turn_budget")
        if session_event is not None and isinstance(session_event.details, dict)
        else None
    )
    attempts = (
        db.execute(
            select(func.count()).where(RunExecutionEpoch.run_id == run.id)
        ).scalar()
        if epoch is not None
        else 0
    )

    checkpoint = _newest(db, run.id, {v.CHECKPOINT})
    checkpoint_view = None
    if checkpoint is not None:
        details = checkpoint.details if isinstance(checkpoint.details, dict) else {}
        checkpoint_view = {
            "checkpoint_id": details.get("checkpoint_id"),
            "turn": details.get("turn"),
            "outcome": details.get("outcome"),
            "recorded_at_us": checkpoint.recorded_at_us,
            "sha256": checkpoint.evidence_sha256,
            "verified": recorder.verify_checkpoint(db, checkpoint),
        }

    failure = None
    if status in ("failed", "cancelled", "expired"):
        ended = _newest(db, run.id, set(v.RUN_ENDED.values()))
        ended_details = (
            ended.details
            if ended is not None and isinstance(ended.details, dict)
            else {}
        )
        failure = {
            "reason_code": ended_details.get("reason_code")
            or recorder.failure_code(run.last_error),
            "message": run.last_error,
        }

    progress.update(
        {
            "turn": int(run.current_turn or 0),
            "turn_budget": budget,
            "attempt": epoch.epoch_number if epoch is not None else None,
            "attempts": attempts,
            "epoch": (
                {
                    "id": epoch.id,
                    "state": epoch.state,
                    "started_at": epoch.started_at,
                    "last_seen_at": epoch.last_seen_at,
                    "ended_at": epoch.ended_at,
                }
                if epoch is not None
                else None
            ),
            "lease": {
                "state": state,
                "seconds_since_seen": (
                    max(0, int(time.time()) - int(seen)) if seen is not None else None
                ),
                "stall_after_seconds": lease.stall_seconds(),
            },
            "actions": _action_counts(db, run.id),
            "last_checkpoint": checkpoint_view,
            "failure": failure,
            # A stalled attempt is taken over by the next call that continues the Run.
            "resumable": state == lease.STALLED
            and status not in v.TERMINAL_RUN_STATUSES,
        }
    )
    return progress
