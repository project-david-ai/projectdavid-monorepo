"""Writes the Agent Harness's records to the execution ledger (spec 014, INV-HRN-03..05).

Every function takes the caller's SQLAlchemy session and never commits: like the ledger service
it builds on, the harness takes part in the caller's transaction, so a status change and the
event that records it become durable together or not at all.

Nothing here stores a prompt, a reasoning text, a tool argument or a tool output. An event says
which step happened, to which Action, in which turn, with which outcome code. A checkpoint
commits to the rows of the thread and the Actions of a turn by their identifiers and order, so
that a later reader can show that none of them was removed or reordered.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional, Sequence, Tuple

from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionActor,
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.activation import run_is_agent_mode
from src.api.entities_api.models.models import Action, Message, Run
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerService,
    event_record_digest,
)

CHECKPOINT_VERSION = 1

_LEDGER = ExecutionLedgerService()
_CHECKPOINT_ID = re.compile(r"(\d{1,9})\.(\d{1,9})\.(\d{1,18})")


def status_text(value: Any) -> str:
    """The text of a Run or Action status, whether it is an enum member or a string."""
    return str(getattr(value, "value", value) or "")


def clean_text(value: Any, limit: int = 128) -> str:
    """A ledger-safe detail: printable characters only, at most ``limit`` of them."""
    return "".join(ch for ch in str(value or "") if ch.isprintable())[:limit]


def clean_id(value: Any) -> Optional[str]:
    """An identifier the ledger accepts, or None (an identifier must never fail a write)."""
    if (
        isinstance(value, str)
        and 0 < len(value) <= 64
        and all(ord(ch) >= 32 for ch in value)
    ):
        return value
    return None


# --- epochs and actors -------------------------------------------------------------------------


def lock_run(db: Session, run_id: str) -> None:
    """Take the Run's row: the first lock of every transaction that writes to its record.

    An event and an Action name their Run by a foreign key, so the database locks the Run's row
    for each of them in any case. Taken first, it is the lock at which a worker's write, a
    cancel and a takeover wait for each other; left to the insert, it comes after the attempt's
    lock, and a cancel that holds the Run and waits for the attempt is a deadlock.
    """
    db.execute(select(Run.id).where(Run.id == run_id).with_for_update())


def latest_epoch(
    db: Session, run_id: str, *, lock: bool = False
) -> Optional[RunExecutionEpoch]:
    """The newest execution attempt of a Run (the highest epoch number)."""
    stmt = (
        select(RunExecutionEpoch)
        .where(RunExecutionEpoch.run_id == run_id)
        .order_by(RunExecutionEpoch.epoch_number.desc())
        .limit(1)
    )
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return db.execute(stmt).scalar_one_or_none()


def lock_epoch(db: Session, epoch_id: str) -> Optional[RunExecutionEpoch]:
    stmt = (
        select(RunExecutionEpoch)
        .where(RunExecutionEpoch.id == epoch_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return db.execute(stmt).scalar_one_or_none()


def harness_actor_id(db: Session, epoch_id: str) -> Optional[str]:
    return db.execute(
        select(ExecutionActor.id).where(
            ExecutionActor.epoch_id == epoch_id,
            ExecutionActor.slot == v.ACTOR_SLOT,
        )
    ).scalar_one_or_none()


def active_epoch(db: Session, run: Optional[Run]) -> Optional[RunExecutionEpoch]:
    """The active epoch of an Agent Mode root Run, or None when the harness does not apply.

    None for ordinary chat, for a Run that no worker has begun to execute, for a delegated
    child Run (the epoch of a child belongs to its parent's execution) and for a Run whose
    epoch has ended.
    """
    if run is None or not run_is_agent_mode(run):
        return None
    epoch = latest_epoch(db, run.id)
    if (
        epoch is None
        or epoch.root_run_id != run.id
        or epoch.state not in v.ACTIVE_EPOCH_STATES
    ):
        return None
    return epoch


# --- events -----------------------------------------------------------------------------------


def record(
    db: Session,
    epoch_id: str,
    event_type: str,
    *,
    action_id: Optional[str] = None,
    tool_call_id: Optional[str] = None,
    details: Optional[Mapping[str, Any]] = None,
    evidence_sha256: Optional[str] = None,
) -> ExecutionEvent:
    """Append one event to the epoch's hash chain, attributed to the harness actor."""
    return _LEDGER.append_event(
        db,
        epoch_id=epoch_id,
        event_type=event_type,
        actor_id=harness_actor_id(db, epoch_id),
        evidence_class="structured",
        details=details,
        action_id=clean_id(action_id),
        tool_call_id=clean_id(tool_call_id),
        evidence_sha256=evidence_sha256,
    )


def failure_code(last_error: Optional[str]) -> str:
    """The reason code for a failed Run, from the fixed text the engine stored for it.

    The text is one the product wrote (``safe_errors``), so matching it is exact; any other text
    is a reason that a ``SafeError`` carried, and says only that the Run failed.
    """
    from src.api.entities_api.utilities import safe_errors

    text = (last_error or "").strip()
    if not text:
        return v.REASON_RUN_FAILED
    if text == safe_errors.EMPTY_REPLY:
        return v.REASON_EMPTY_REPLY
    if text == safe_errors.REPLY_CUT_OFF:
        return v.REASON_REPLY_CUT_OFF
    if text == safe_errors.REPLY_BROKEN:
        return v.REASON_REPLY_BROKEN
    if text == safe_errors.REPLY_WITHHELD:
        return v.REASON_REPLY_WITHHELD
    if text == safe_errors.MODEL_AWAY:
        return v.REASON_MODEL_AWAY
    if text == safe_errors.BILLING_AWAY:
        return v.REASON_BILLING_AWAY
    if text == safe_errors.RUN_FAILED:
        return v.REASON_INTERNAL_ERROR
    if text == safe_errors.RUN_STALLED:
        return v.REASON_WORKER_LOST
    if text.startswith("Maximum conversation turns"):
        return v.REASON_MAX_TURNS
    if text == safe_errors.CONTEXT_EXHAUSTED:
        return v.REASON_CONTEXT_EXHAUSTED
    if text == safe_errors.TASK_LOOPING:
        return v.REASON_LOOPING
    if text == safe_errors.UNVERIFIED_UNAVAILABLE:
        return v.REASON_CHECK_UNAVAILABLE
    if text.startswith(safe_errors.UNVERIFIED):
        return v.REASON_UNVERIFIED
    return v.REASON_RUN_FAILED


# --- checkpoints ------------------------------------------------------------------------------


def checkpoint_id(generation: int, turn: int, last_sequence: int) -> str:
    return f"{generation}.{turn}.{last_sequence}"


def parse_checkpoint_id(text: Any) -> Optional[Tuple[int, int, int]]:
    """(generation, turn, last message sequence) of a checkpoint id, or None."""
    match = _CHECKPOINT_ID.fullmatch(text) if isinstance(text, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def checkpoint_digest(
    *,
    run_id: str,
    generation: int,
    turn: int,
    after_sequence: int,
    last_sequence: int,
    messages: Sequence[Sequence[Any]],
    actions: Sequence[Sequence[Any]],
) -> str:
    """SHA-256 of the canonical record of one checkpoint (the ledger's own canonical form)."""
    return event_record_digest(
        {
            "v": CHECKPOINT_VERSION,
            "run_id": run_id,
            "generation": generation,
            "turn": turn,
            "after": after_sequence,
            "last": last_sequence,
            "messages": [list(row) for row in messages],
            "actions": [list(row) for row in actions],
        }
    )


def _boundary(
    db: Session, run: Run, turn: int, after_sequence: int, last_sequence: int
) -> Tuple[list, list]:
    """The identities a checkpoint commits to: thread rows since the last one, and this turn's Actions."""
    messages = db.execute(
        select(Message.id, Message.sequence_no, Message.role, Message.tool_call_id)
        .where(
            Message.thread_id == run.thread_id,
            Message.sequence_no > after_sequence,
            Message.sequence_no <= last_sequence,
        )
        .order_by(Message.sequence_no, Message.id)
    ).all()
    actions = db.execute(
        select(Action.id, Action.tool_call_id, Action.tool_name, Action.turn_index)
        .where(Action.run_id == run.id, Action.turn_index == turn)
        .order_by(Action.triggered_at, Action.id)
    ).all()
    return messages, actions


def _previous_checkpoint(
    db: Session, run_id: str, *, before_id: Optional[int] = None
) -> Optional[ExecutionEvent]:
    stmt = (
        select(ExecutionEvent)
        .where(
            ExecutionEvent.origin_run_id == run_id,
            ExecutionEvent.event_type == v.CHECKPOINT,
        )
        .order_by(ExecutionEvent.id.desc())
        .limit(1)
    )
    if before_id is not None:
        stmt = stmt.where(ExecutionEvent.id < before_id)
    return db.execute(stmt).scalar_one_or_none()


def _sequence_of(event: Optional[ExecutionEvent]) -> int:
    if event is None or not isinstance(event.details, dict):
        return 0
    parsed = parse_checkpoint_id(event.details.get("checkpoint_id"))
    return parsed[2] if parsed else 0


def record_checkpoint(
    db: Session, epoch: RunExecutionEpoch, run: Run, turn: int, *, outcome: str
) -> ExecutionEvent:
    """Record that turn ``turn`` reached a boundary, with a digest of what it left behind."""
    last_sequence = (
        db.execute(
            select(func.max(Message.sequence_no)).where(
                Message.thread_id == run.thread_id
            )
        ).scalar()
        or 0
    )
    after_sequence = _sequence_of(_previous_checkpoint(db, run.id))
    last_sequence = max(int(last_sequence), after_sequence)
    messages, actions = _boundary(db, run, turn, after_sequence, last_sequence)
    digest = checkpoint_digest(
        run_id=run.id,
        generation=epoch.epoch_number,
        turn=turn,
        after_sequence=after_sequence,
        last_sequence=last_sequence,
        messages=messages,
        actions=actions,
    )
    return record(
        db,
        epoch.id,
        v.CHECKPOINT,
        details={
            "turn": turn,
            "status": status_text(run.status),
            "outcome": outcome,
            "checkpoint_id": checkpoint_id(epoch.epoch_number, turn, last_sequence),
        },
        evidence_sha256=digest,
    )


def verify_checkpoint(db: Session, event: ExecutionEvent) -> bool:
    """Recompute a checkpoint from the rows it committed to; True when nothing has changed."""
    details = event.details if isinstance(event.details, dict) else {}
    parsed = parse_checkpoint_id(details.get("checkpoint_id"))
    run = db.get(Run, event.origin_run_id)
    if parsed is None or run is None or not event.evidence_sha256:
        return False
    generation, turn, last_sequence = parsed
    after_sequence = _sequence_of(_previous_checkpoint(db, run.id, before_id=event.id))
    messages, actions = _boundary(db, run, turn, after_sequence, last_sequence)
    expected = checkpoint_digest(
        run_id=run.id,
        generation=generation,
        turn=turn,
        after_sequence=after_sequence,
        last_sequence=last_sequence,
        messages=messages,
        actions=actions,
    )
    return expected == event.evidence_sha256
