"""What the Run and Action services call at their write points (spec 014, INV-HRN-03, 05, 06, 08).

The Run service and the Action service are the only writers of a Run's status and of an
Action's status: the engine, the cancel route, the tools' handlers and the client's tool-output
route all go through them. Hooking them, instead of the engine, is what makes the record
complete and crash-safe: an Action that a client completes through the API is recorded exactly
like one that a handler completes, and a Run that an owner cancels from another process ends
its ledger attempt in the same transaction that cancels it.

Every hook is a no-op for a Run that is not in Agent Mode, and costs ordinary chat nothing
beyond reading the Run's own snapshot. Every hook runs in the caller's transaction and never
commits.

Lock order, for every transaction that writes to an Agent Mode Run's record (PI-22): the Run's
row, and then what belongs to the Run, its Actions and its attempt. The writers wait for each
other at the Run's row, so a hook takes it before it looks at anything that another writer may
be changing. A caller that changes the record began its transaction with ``read_committed``, so
that what it reads once the row is free is what the other writer left.
"""

from __future__ import annotations

import re
from typing import Any, List, Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from src.api.entities_api.harness import recorder
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.activation import run_is_agent_mode
from src.api.entities_api.harness.errors import HarnessEnded, HarnessFenced
from src.api.entities_api.models.models import Action, Run
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerService,
)

_LEDGER = ExecutionLedgerService()


def assert_current(db: Session, run_id: str, epoch_id: Optional[str]) -> None:
    """Refuse a write that carries a superseded generation of the Run.

    ``epoch_id`` is the attempt the writer was executing under. When a newer attempt exists the
    writer is a worker that was presumed lost and has woken up: its write must not land. An
    attempt that has merely ended (the Run is terminal) is not superseded: the Run's own state
    machine decides what a late write to a finished Run means.

    The check reads under the locks of the Run's row and then of the attempt's, the ones a
    takeover takes before it begins the next attempt. A write therefore either lands before the
    takeover, or waits for it and is refused: no write of the old generation lands after the new
    one began. The attempt's row alone would not do: MySQL finds the newest attempt through an
    index, locks the index before the row, and two transactions that come from different sides
    wait for each other.
    """
    if epoch_id is None:
        return
    recorder.lock_run(db, run_id)
    mine = recorder.lock_epoch(db, epoch_id)
    newest = recorder.latest_epoch(db, run_id, lock=True)
    if mine is None or newest is None or newest.id != mine.id:
        raise HarnessFenced("The Run is executed by a newer attempt.")


def _agent_run(db: Session, run_id: Optional[str]) -> Optional[Run]:
    """The Agent Mode Run that a write belongs to, its row locked; None for ordinary chat."""
    run = db.get(Run, run_id) if run_id else None
    if not run_is_agent_mode(run):
        return None
    recorder.lock_run(db, run.id)
    return run


def lock_action(db: Session, action: Action) -> None:
    """Read an Action of an Agent Mode Run again, under the locks that its new status needs.

    Its Run may have ended, or another caller may have answered it, since it was read: the
    status that the write replaces is the one that the Action has now.
    """
    if _agent_run(db, action.run_id) is not None:
        db.refresh(action, with_for_update=True)


def action_created(
    db: Session, action: Action, *, epoch_id: Optional[str] = None
) -> None:
    """Record that an Action of an Agent Mode Run began (and fence a superseded writer).

    The engine (``epoch_id`` given) begins none once its Run has ended: nobody would ever write
    how such an Action ended (INV-HRN-06, PI-15).
    """
    run = _agent_run(db, action.run_id)
    if run is None:
        return
    assert_current(db, run.id, epoch_id)
    epoch = recorder.active_epoch(db, run)
    if epoch is None:
        if epoch_id is not None:
            raise HarnessEnded("The Run has ended.")
        return
    recorder.record(
        db,
        epoch.id,
        v.ACTION_STARTED,
        action_id=action.id,
        tool_call_id=action.tool_call_id,
        details={
            "tool_name": recorder.clean_text(action.tool_name or "unknown"),
            "status": recorder.clean_text(
                recorder.status_text(action.status) or "pending"
            ),
            "turn": int(action.turn_index or 0),
        },
    )


def action_status_changed(
    db: Session,
    action: Action,
    previous: Any,
    *,
    epoch_id: Optional[str] = None,
) -> None:
    """Record that an Action of an Agent Mode Run reached a terminal status."""
    run = _agent_run(db, action.run_id)
    if run is None:
        return
    assert_current(db, run.id, epoch_id)
    current = recorder.status_text(action.status)
    if (
        current == recorder.status_text(previous)
        or current not in v.TERMINAL_ACTION_STATUSES
    ):
        return
    epoch = recorder.active_epoch(db, run)
    if epoch is None:
        return
    recorder.record(
        db,
        epoch.id,
        v.ACTION_FINISHED,
        action_id=action.id,
        tool_call_id=action.tool_call_id,
        details={
            "tool_name": recorder.clean_text(action.tool_name or "unknown"),
            "status": current,
            "turn": int(action.turn_index or 0),
        },
    )
    if epoch_id is not None and (
        action.tool_name in v.CODING_TOOL_NAMES
        or v.outside_operation(run.tools, action.function_args)
        or v.engine_operation(action.tool_name, run.tools, action.function_args)
    ):
        # The engine's own write of the end of a coding call, or of a coding Run's call outside
        # its session (spec 016, INV-COD-10): its facts, never its content, in the same
        # transaction.
        recorder.record(
            db,
            epoch.id,
            v.CODING_CALL_FINISHED,
            action_id=action.id,
            tool_call_id=action.tool_call_id,
            details=coding_call_facts(action),
        )
        # The pushes that the session made during the call (phase 2c, INV-COD-24): one event
        # each, in the same transaction, with no repository's or branch's name.
        for push in coding_push_facts(action):
            recorder.record(
                db,
                epoch.id,
                v.CODING_PUSH_FINISHED,
                action_id=action.id,
                tool_call_id=action.tool_call_id,
                details=push,
            )
    elif (
        action.tool_name == v.CODING_EXPLORE
        and epoch_id is not None
        and _declares_explorers(run)
    ):
        # The engine's own write of an explore call's end (tasks T081, INV-COD-28): its
        # outcome and how many explorers it started and completed, never a task or a report,
        # in the same transaction.
        recorder.record(
            db,
            epoch.id,
            v.CODING_EXPLORE_FINISHED,
            action_id=action.id,
            tool_call_id=action.tool_call_id,
            details=coding_explore_facts(action),
        )


#: At most this many pushes of one call reach the ledger (the git proxy bounds a session's).
MAX_PUSH_EVENTS = 64
_COMMIT_ID = re.compile(r"[0-9a-f]{40}")
_REFUSAL_CODE = re.compile(r"[a-z_]{1,32}")


def coding_push_facts(action: Action) -> List[dict]:
    """The pushes of a coding call that the ledger keeps, each checked field by field."""
    facts = action.result if isinstance(action.result, dict) else {}
    pushes = facts.get("pushes")
    found: List[dict] = []
    for push in pushes if isinstance(pushes, list) else []:
        if (
            not isinstance(push, dict)
            or push.get("outcome") not in v.CODING_PUSH_OUTCOMES
        ):
            continue
        details: dict = {"outcome": push["outcome"]}
        code = push.get("refusal_code")
        if isinstance(code, str) and _REFUSAL_CODE.fullmatch(code):
            details["refusal_code"] = code
        for key in ("old_commit", "new_commit"):
            value = push.get(key)
            if isinstance(value, str) and _COMMIT_ID.fullmatch(value):
                details[key] = value
        for key in ("pack_bytes", "duration_ms"):
            value = push.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                details[key] = value
        found.append(details)
    return found[:MAX_PUSH_EVENTS]


def coding_call_facts(action: Action) -> dict:
    """The facts of a coding call that the ledger keeps, checked one by one."""
    facts = action.result if isinstance(action.result, dict) else {}
    details: dict = {
        "tool_name": recorder.clean_text(action.tool_name),
        "turn": int(action.turn_index or 0),
    }
    if facts.get("operation") in v.CODING_OPERATIONS:
        details["operation"] = facts["operation"]
    details["outcome"] = (
        facts["outcome"] if facts.get("outcome") in v.CODING_OUTCOMES else "failed"
    )
    for key in ("exit_code", "output_chars", "duration_ms"):
        value = facts.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            if key == "exit_code" or value >= 0:
                details[key] = value
    if isinstance(facts.get("truncated"), bool):
        details["truncated"] = facts["truncated"]
    together = facts.get("together")
    if isinstance(together, int) and 2 <= together <= v.CODING_TOGETHER_MAX:
        # How many calls of the reply ran at the same time, this one included (INV-COD-44).
        details["together"] = together
    return details


def _declares_explorers(run: Run) -> bool:
    """Whether the Run's own snapshot offers ``explore``: another Run's function of that name
    is the Assistant's, not the coding tool's."""
    tools = run.tools if isinstance(run.tools, list) else []
    return any(
        isinstance(tool, dict)
        and tool.get("type") == "coding"
        and tool.get("explore") is True
        for tool in tools
    )


def coding_explore_facts(action: Action) -> dict:
    """The facts of an explore call that the ledger keeps: its outcome and how many explorers
    it started and how many completed, checked one by one; never a task or a report (the
    explorers' Runs are named by the call's Action and bound to it by their own metadata).
    """
    facts = action.result if isinstance(action.result, dict) else {}
    outcome = facts.get("outcome")
    found = facts.get("explorers")
    explorers = [
        explorer
        for explorer in (found if isinstance(found, list) else [])
        if isinstance(explorer, dict)
    ][: v.CODING_EXPLORERS_MAX]
    details: dict = {
        "turn": int(action.turn_index or 0),
        "outcome": outcome if outcome in v.CODING_EXPLORE_OUTCOMES else "failed",
        "explorers": len(explorers),
        "explorers_completed": sum(
            1 for explorer in explorers if explorer.get("outcome") == "completed"
        ),
    }
    duration = facts.get("duration_ms")
    if isinstance(duration, int) and not isinstance(duration, bool) and duration >= 0:
        details["duration_ms"] = duration
    return details


def _open_actions(db: Session, run: Run) -> List[Action]:
    """The Run's Actions that have no terminal status, locked in a fixed order.

    The caller holds the Run's row, which a client that completes an Action takes first
    (``lock_action``), so a cancel and a completion that meet cannot wait for each other.
    """
    return list(
        db.execute(
            select(Action)
            .where(
                Action.run_id == run.id,
                or_(
                    Action.status.is_(None),
                    Action.status.notin_(sorted(v.TERMINAL_ACTION_STATUSES)),
                ),
            )
            .order_by(Action.triggered_at, Action.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        .scalars()
        .all()
    )


def _close_unresolved(
    db: Session, open_actions: List[Action], epoch_id: str, status: str
) -> int:
    """End the Actions that a failed, cancelled or expired Run left open.

    An Action that has no terminal status when its Run ends has no outcome that anyone will
    ever write, and a client that lists the Run's Actions would wait for it forever. A
    cancelled Run's Actions are cancelled; the others are failed, and the ledger says that the
    outcome is unknown, because the tool may have run (INV-HRN-05).
    """
    cancelled = status == "cancelled"
    closed_as = "cancelled" if cancelled else "failed"
    reason = v.REASON_CANCELLED if cancelled else v.REASON_OUTCOME_UNKNOWN
    for action in open_actions:
        action.status = closed_as
        recorder.record(
            db,
            epoch_id,
            v.ACTION_UNRESOLVED,
            action_id=action.id,
            tool_call_id=action.tool_call_id,
            details={
                "tool_name": recorder.clean_text(action.tool_name or "unknown"),
                "status": closed_as,
                "reason_code": reason,
                "turn": int(action.turn_index or 0),
            },
        )
    return len(open_actions)


def run_transitioned(db: Session, run: Run, status: str) -> None:
    """End the ledger attempt of an Agent Mode Run that reached a terminal status.

    Called by the one function that applies every status transition, with the Run row locked,
    so the Run's status and its ledger outcome are written by one transaction: whichever
    process ends the Run (the engine, the owner's cancel, a reconciler), the attempt ends with
    it, its open Actions are closed and its actor is retired.
    """
    if status not in v.TERMINAL_RUN_STATUSES:
        return
    epoch = recorder.active_epoch(db, run)
    if epoch is None:
        return
    # Run (locked by the caller), then its open Actions, then the attempt.
    open_actions = [] if status == "completed" else _open_actions(db, run)
    epoch = recorder.lock_epoch(db, epoch.id)
    if epoch is None or epoch.state not in v.ACTIVE_EPOCH_STATES:
        return

    _close_unresolved(db, open_actions, epoch.id, status)

    details = {"status": status}
    if status == "failed":
        details["reason_code"] = recorder.failure_code(run.last_error)
    elif status == "cancelled":
        details["reason_code"] = v.REASON_CANCELLED
    elif status == "expired":
        details["reason_code"] = v.REASON_EXPIRED
    recorder.record(db, epoch.id, v.RUN_ENDED[status], details=details)

    actor_id = recorder.harness_actor_id(db, epoch.id)
    if actor_id is not None:
        _LEDGER.retire_actor(db, actor_id=actor_id)
    _LEDGER.complete_epoch(db, epoch_id=epoch.id, terminal_status=status)
