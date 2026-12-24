"""Approve mode of the coding tool (spec 016 T045, research D85; contracts/coding-tools.md, 7).

A Run whose snapshot declares ``{"type": "coding", "mode": "approve"}`` is offered build mode's
tools and works in a build session, and each of its calls but a ``view`` waits for its owner's
decision before it runs (INV-COD-27). So does each web search, each page that it opens and each call
to an MCP server, whose tools can change things that no mode of the session holds back: they wait in
plan mode too (``asks``, INV-COD-50).

1. the engine records the call's Action as waiting (``result.approval`` is ``required``), marks
   the Run as waiting for its client, tells the client with a ``coding_approval`` frame that
   carries all that the call would do, and waits, at most ``CODING_APPROVAL_SECONDS``. A call that
   is too long to be shown whole (``MOST_CHARS``) is neither asked about nor run;
2. the Run's owner decides with ``POST /v1/actions/{action_id}/decision``, once, under the Run's
   row lock: the decision is kept on the Action and recorded in the Run's ledger;
3. an approved call runs as in build mode; one that is declined, or that nobody decides in time,
   is not run, and the model is told so in a fixed text.

Core's admission refuses a call of such a Run that is not a view and whose Action was not
approved, whatever the engine did, so a call never reaches its session without the yes.
Nothing here keeps a command, a path or content: the decision and the facts only (INV-COD-10).
"""

from __future__ import annotations

import os
from typing import Any, Mapping, Optional

from fastapi import HTTPException
from sqlalchemy import select

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.harness import recorder
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.models.models import Action, Run
from src.api.entities_api.services import coding_outside, coding_tool
from src.api.entities_api.services.erasure_state import require_mutable_user

APPROVE = coding_tool.APPROVE

#: ``result.approval`` of a coding call's Action in approve mode.
REQUIRED = "required"
APPROVED = "approved"
DECLINED = "declined"
EXPIRED = "expired"
#: The decision a request names, and what it makes of the call.
DECISIONS = {"approve": APPROVED, "decline": DECLINED}

#: How long a call waits for its decision (``CODING_APPROVAL_SECONDS``), and the bounds.
DEFAULT_SECONDS = 600
MIN_SECONDS = 10
MAX_SECONDS = 3600
#: How often the waiting engine reads the decision.
POLL_SECONDS = 0.5

#: The longest text of a call that its owner is asked about: they are shown all of it (FR-077), so
#: a client is never sent more than it can show.
MOST_CHARS = 30_000

TEXT_TOO_LONG = (
    "This call was not run, and the user was not asked about it: before they say yes they are shown "
    f"all of a call, and one with a text of more than {MOST_CHARS:,} characters is too long for that. "
    "Do it in smaller calls, for example create a long file with its first part and insert the rest."
)
TEXT_DECLINED = "The user declined this call, so it was not run."
TEXT_NOT_DECIDED = "No decision on this call came in time, so it was not run."
TEXT_NOT_FOUND = "Action not found."
TEXT_NOT_WAITING = "This call does not wait for a decision."


#: What changes nothing and sends nothing out: a file that is viewed, and the pages that a web page
#: was already loaded in.
UNASKED = frozenset({"view", coding_outside.WEB_SCROLL, coding_outside.WEB_FIND})


def asks(coding: Optional[Mapping[str, Any]], operation: Any) -> bool:
    """Whether a call with this operation waits for the yes of the owner of a Run with the
    declaration ``coding``."""
    mode = coding.get("mode") if coding else None
    if mode == APPROVE:
        return operation not in UNASKED
    return mode == "plan" and operation == coding_outside.MCP_CALL


def too_long(shown: Mapping[str, Any]) -> bool:
    """Whether a call, by all that it would show its owner, is too long to ask them about."""
    return any(
        len(text) > MOST_CHARS for text in shown.values() if isinstance(text, str)
    )


def approval_seconds(environ: Mapping[str, str] | None = None) -> int:
    """How long a call waits for its decision, within the bounds (the default when not valid)."""
    raw = (os.environ if environ is None else environ).get("CODING_APPROVAL_SECONDS")
    try:
        seconds = int(str(raw).strip()) if raw is not None else DEFAULT_SECONDS
    except ValueError:
        seconds = DEFAULT_SECONDS
    return min(max(seconds, MIN_SECONDS), MAX_SECONDS)


def state(action: Any) -> Optional[str]:
    """The approval state that an Action's result holds, or None."""
    result = getattr(action, "result", None)
    value = result.get("approval") if isinstance(result, dict) else None
    return value if value in (REQUIRED, APPROVED, DECLINED, EXPIRED) else None


def refused_at_admission(coding: Mapping[str, Any], action: Any) -> bool:
    """Whether Core's admission refuses the call: approve mode, not a view, and no yes."""
    if coding.get("mode") != APPROVE:
        return False
    stored = getattr(action, "function_args", None)
    operation = stored.get("operation") if isinstance(stored, dict) else None
    # The plan of the platform's check reads the project's files, as a view does, and runs nothing
    # of the project; the run of its tests needs the yes like any command (INV-COD-41).
    reads = operation in ("view", coding_tool.PLAN_CHECK)
    return not reads and state(action) != APPROVED


def _locked(db: Any, action_id: str) -> tuple[Any, Any]:
    """The Action's Run and the Action, locked in the order Run, then Action (spec 014)."""
    found = db.execute(
        select(Action.run_id).where(Action.id == action_id)
    ).scalar_one_or_none()
    if found is None:
        return None, None
    run = db.execute(
        select(Run)
        .where(Run.id == found)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    action = db.execute(
        select(Action)
        .where(Action.id == action_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    return run, action


def decide(action_id: str, user_id: str, decision: str) -> dict[str, str]:
    """The owner's decision on a call that waits (the decision route).

    404 unless the Action exists and its Run is the caller's; 409 unless the Run declares a
    mode that asks about such a call, has not ended, and the Action is an open call of the coding
    tool, or one outside the session, that waits. An owner
    under erasure decides nothing (principle II). Locks: the User, then the Run, then the Action.
    """
    outcome = DECISIONS[decision]
    with SessionLocal() as db:
        read_committed(db)
        require_mutable_user(db, user_id)
        run, action = _locked(db, action_id)
        if run is None or action is None or run.user_id != user_id:
            raise HTTPException(status_code=404, detail=TEXT_NOT_FOUND)
        coding = coding_tool.run_declaration(run)
        stored = action.function_args if isinstance(action.function_args, dict) else {}
        if (
            not asks(coding, stored.get("operation"))
            or recorder.status_text(run.status) in v.TERMINAL_RUN_STATUSES
            or action.run_id != run.id
            or not (
                action.tool_name in coding_tool.CODING_TOOL_NAMES
                or coding_outside.is_outside_call(action, run)
            )
            or recorder.status_text(action.status) in v.TERMINAL_ACTION_STATUSES
            or state(action) != REQUIRED
        ):
            raise HTTPException(status_code=409, detail=TEXT_NOT_WAITING)
        result = dict(action.result)
        result["approval"] = outcome
        action.result = result
        epoch = recorder.active_epoch(db, run)
        if epoch is not None:
            details: dict[str, Any] = {
                "tool_name": recorder.clean_text(action.tool_name),
                "outcome": outcome,
            }
            if result.get("operation") in v.CODING_OPERATIONS:
                details["operation"] = result["operation"]
            recorder.record(
                db,
                epoch.id,
                v.CODING_CALL_DECIDED,
                action_id=action.id,
                tool_call_id=action.tool_call_id,
                details=details,
            )
        db.commit()
        return {"action_id": action_id, "decision": outcome}


def decided(action_id: str) -> Optional[str]:
    """The decision on a waiting call, once there is one (the engine reads it while it waits)."""
    with SessionLocal() as db:
        action = db.get(Action, action_id)
        found = state(action)
        return found if found in (APPROVED, DECLINED) else None


def close_wait(action_id: str) -> str:
    """End a wait that its time ran out on: the decision if one came, else ``expired``.

    Under the Run's and the Action's locks, so a decision and the end of the wait cannot both
    win: a decision that comes after this answers 409.
    """
    with SessionLocal() as db:
        read_committed(db)
        run, action = _locked(db, action_id)
        found = state(action)
        if found in (APPROVED, DECLINED):
            db.rollback()
            return found
        if action is not None and found == REQUIRED:
            result = dict(action.result)
            result["approval"] = EXPIRED
            action.result = result
            db.commit()
        else:
            db.rollback()
        return EXPIRED
