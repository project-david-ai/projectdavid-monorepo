"""Coding session time: what the sandbox service reports, and what the billing service reads.

The sandbox service asks before it starts a session (``open``) and says when the session ended
(``close``). Core holds the time with the billing service before it answers yes, and records the
one outcome of each session. The billing service reads that record with the administrator's key.
"""

from __future__ import annotations

import logging
import re

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from src.api.entities_api.clients.sandbox_billing_bridge import (
    InsufficientSandboxCredit,
    SandboxBillingUnavailable,
    is_sandbox_billing_enabled,
)
from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.dependencies import (
    get_api_key,
    get_db,
    get_sandbox_caller,
    is_sandbox_or_admin,
)
from src.api.entities_api.harness import lease, recorder
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.models.models import Run
from src.api.entities_api.models.models import User as UserModel
from src.api.entities_api.services import coding_explore, coding_tool
from src.api.entities_api.services.erasure_state import erasure_state
from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.services.sandbox_billing_lifecycle import (
    admit_session,
    close_session,
    confirm_row,
)
from src.api.entities_api.services.sandbox_billing_service import (
    SandboxBillingConflict,
    SandboxBillingService,
)

router = APIRouter()
logger = logging.getLogger(__name__)

#: The most time that one hold covers. A sandbox's lifetime is its own setting; this bounds what
#: a wrong one could hold.
MAX_BILLED_SECONDS = 86_400
#: An explorer answers one question of the Run that sent it, so one hour covers it.
EXPLORER_BILLED_SECONDS = 3_600

_SESSION_RE = re.compile(r"^[0-9a-f]{32}$")


class SessionOpenReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    run_id: str = Field(min_length=1, max_length=64)
    attempt_id: str = Field(min_length=1, max_length=64)
    max_seconds: int = Field(strict=True, ge=1, le=10**9)


class SessionCloseReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    elapsed_ms: int = Field(strict=True, ge=0, le=10**12)
    opened: bool = Field(strict=True)


def _deny():
    raise HTTPException(status_code=403, detail="Sandbox access denied.")


def _billed_attempt(run_id: str, attempt_id: str) -> tuple[str, bool]:
    """The owner of the Run's current attempt, and whether it is an explorer's."""
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        # Never a 404: the sandbox service reads that as a Core without this route.
        if run is None or not run.user_id or coding_tool.run_declaration(run) is None:
            raise HTTPException(status_code=409, detail="The attempt has ended.")
        newest = recorder.latest_epoch(db, run.id)
        if (
            recorder.status_text(run.status) != "in_progress"
            or newest is None
            or newest.id != attempt_id
            or lease.lease_state(db, newest) != lease.HELD
            or erasure_state(db, run.user_id) is not None
        ):
            raise HTTPException(status_code=409, detail="The attempt has ended.")
        return run.user_id, coding_explore.binding(run) is not None


@router.post("/internal/sandbox/coding-billing/open", include_in_schema=False)
async def open_billed_session(
    report: SessionOpenReport,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_sandbox_caller),
):
    """Before a coding session starts: hold its time, or say that it may not start.

    ``billed`` is false where this platform does not bill sandbox time.
    """
    if not is_sandbox_or_admin(db, auth_key):
        _deny()
    if not is_sandbox_billing_enabled():
        return {"billed": False}
    owner_user_id, explorer = await run_tracked_sync(
        _billed_attempt, report.run_id, report.attempt_id
    )
    bound = min(report.max_seconds, MAX_BILLED_SECONDS)
    if explorer:
        bound = min(bound, EXPLORER_BILLED_SECONDS)
    try:
        granted = await admit_session(
            session_id=report.session_id,
            owner_user_id=owner_user_id,
            run_id=report.run_id,
            attempt_id=report.attempt_id,
            max_seconds=bound,
        )
    except InsufficientSandboxCredit:
        raise HTTPException(
            status_code=402, detail="Insufficient available service credit."
        ) from None
    except SandboxBillingUnavailable:
        raise HTTPException(
            status_code=503, detail="Sandbox billing is unavailable."
        ) from None
    except SandboxBillingConflict:
        raise HTTPException(
            status_code=409, detail="This session is already recorded."
        ) from None
    return {"billed": True, "max_seconds": granted}


@router.post("/internal/sandbox/coding-billing/close", include_in_schema=False)
def close_billed_session(
    report: SessionCloseReport,
    background: BackgroundTasks,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_sandbox_caller),
):
    """A billed session ended, or did not start. The first report counts; a repeat changes
    nothing. It is accepted whatever became of the Run or its owner since: it closes a hold.
    """
    if not is_sandbox_or_admin(db, auth_key):
        _deny()
    try:
        row = close_session(
            session_id=report.session_id,
            elapsed_ms=report.elapsed_ms,
            opened=report.opened,
        )
    except SandboxBillingConflict:
        raise HTTPException(status_code=404, detail="Session not found.") from None
    background.add_task(confirm_row, row)
    return {"recorded": True}


def _require_admin(
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
) -> str:
    user = db.query(UserModel).filter(UserModel.id == auth_key.user_id).first()
    if not user or not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required for this operation.",
        )
    return user.id


@router.get("/sandbox-billing/{session_id}")
def get_sandbox_billing_session(
    session_id: str,
    db: Session = Depends(get_db, scope="function"),
    _admin_id: str = Depends(_require_admin),
):
    """Return one authoritative session record for the billing service to verify."""
    if _SESSION_RE.fullmatch(session_id) is None:
        raise HTTPException(status_code=422, detail="Invalid sandbox session id.")
    record = SandboxBillingService.get_by_session_id(db, session_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Sandbox session not found.")
    return record
