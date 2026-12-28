import os
import re
import time
from typing import Literal

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.dependencies import (
    get_api_key,
    get_db,
    get_sandbox_caller,
    is_sandbox_or_admin,
)
from src.api.entities_api.harness import lease, recorder
from src.api.entities_api.harness import vocabulary as harness_vocabulary
from src.api.entities_api.models.models import Action
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.models.models import Run, Thread, User
from src.api.entities_api.services import (
    coding_approval,
    coding_credentials,
    coding_egress,
    coding_explore,
    coding_git,
    coding_tool,
)
from src.api.entities_api.services.erasure_state import PENDING, erasure_state
from src.api.entities_api.services.generated_artifact_registration import (
    ArtifactExecution,
    mint_artifact_upload_token,
    validate_artifact_execution,
)
from src.api.entities_api.services.logging_service import LoggingUtility
from src.api.entities_api.services.request_activity import track_authenticated_request
from src.api.entities_api.services.sandbox_key import is_sent_to_the_sandbox
from src.api.entities_api.utilities.mint_computer_ticket import (
    TicketSigningUnavailable,
    mint_computer_ticket,
)

router = APIRouter()
logging_utility = LoggingUtility()

# Configuration
SECRET_KEY = os.getenv("SANDBOX_AUTH_SECRET")
SANDBOX_URL = os.getenv("SHELL_SERVER_EXTERNAL_URL", "ws://localhost:9000/ws/computer")
ALGORITHM = "HS256"
TOKEN_EXPIRATION_SECONDS = 60  # Short life! Client must connect immediately.


# --- Response Model ---
class SandboxAccessResponse(BaseModel):
    token: str
    sandbox_url: str
    expires_in: int


@router.post("/tools/sandbox/authorize", response_model=SandboxAccessResponse)
async def authorize_sandbox_execution(
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """
    Generates a short-lived JWT for the Sandbox WebSocket.

    1. Validates the User's API Key (via Depends).
    2. Signs a JWT with the User ID.
    3. Returns the JWT + Sandbox URL.
    """

    if not SECRET_KEY:
        logging_utility.error("SANDBOX_AUTH_SECRET is missing in Main API env")
        raise HTTPException(status_code=500, detail="Server misconfiguration")

    # 1. Create the Payload
    # We embed the User ID so the Sandbox knows who is running code
    payload = {
        "sub": str(auth_key.user_id),
        "iat": int(time.time()),
        "exp": int(time.time()) + TOKEN_EXPIRATION_SECONDS,
        "type": "sandbox_access",
    }

    # 2. Sign the Token
    try:
        token = jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)
    except Exception as e:
        logging_utility.error(f"Failed to sign sandbox token: {str(e)}")
        raise HTTPException(status_code=500, detail="Could not generate credentials")

    logging_utility.info(f"Generated Sandbox Token for User ID: {auth_key.user_id}")

    return {
        "token": token,
        "sandbox_url": SANDBOX_URL,
        "expires_in": TOKEN_EXPIRATION_SECONDS,
    }


@router.get("/computer/session")
def get_sandbox_connection_ticket(
    room_id: str = Query(..., description="The ID of the room to join"),
    auth_key: ApiKeyModel = Depends(get_api_key),  # <--- SECURED BY API KEY
):
    """
    Exchanges a valid API Key for a short-lived WebSocket Ticket (JWT).
    """
    logging_utility.info(
        f"SDK Client '{auth_key.user_id}' requesting WS ticket for {room_id}"
    )

    # 1. (Optional) Validation: Can this API Key access this room?
    # if not access_control.can_access(auth_key.user_id, room_id):
    #     raise HTTPException(403, "Access Denied")

    # 2. Mint the Ticket (valid for 30-60 seconds)
    # The ticket encodes the User ID and Room ID
    try:
        ticket = mint_computer_ticket(user_id=auth_key.user_id, room_id=room_id)
    except TicketSigningUnavailable:
        logging_utility.error("SANDBOX_AUTH_SECRET is missing in Main API env")
        raise HTTPException(status_code=500, detail="Could not generate credentials")

    return {"room_id": room_id, "token": ticket, "ws_url": SANDBOX_URL}


class SandboxAdmissionRequest(BaseModel):
    token: str
    mode: Literal["execute", "computer", "coding"]
    room: str | None = None
    role: Literal["viewer", "executor"] = "executor"


def _deny_sandbox():
    raise HTTPException(status_code=403, detail="Sandbox access denied.")


def _decode_admission_claims(request: SandboxAdmissionRequest) -> dict:
    secret = os.getenv("SANDBOX_AUTH_SECRET")
    if not secret:
        raise HTTPException(
            status_code=503, detail="Sandbox authentication unavailable."
        )
    try:
        claims = jwt.decode(
            request.token,
            secret,
            algorithms=[ALGORITHM],
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.InvalidTokenError:
        _deny_sandbox()
    return claims


def _resolve_sandbox_owner(
    db: Session, request: SandboxAdmissionRequest, *, claims: dict | None = None
) -> str:
    """Resolve only signed identities; never trust an owner from socket data."""
    if claims is None:
        claims = _decode_admission_claims(request)
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        _deny_sandbox()
    scopes = claims.get("scopes", [])
    if not isinstance(scopes, list):
        _deny_sandbox()
    kind = claims.get("type")
    if request.mode == "coding":
        # A coding call has an admission of its own (``_admit_coding_call``).
        _deny_sandbox()
    if request.mode == "computer":
        if not request.room or claims.get("room") != request.room:
            _deny_sandbox()
    elif request.room is not None or request.role != "executor":
        _deny_sandbox()

    if kind == "sandbox_access":
        if request.mode != "execute":
            _deny_sandbox()
        owner = subject
    elif kind == "ws_ticket":
        if (
            request.mode != "computer"
            or request.role != "viewer"
            or "observation" not in scopes
        ):
            _deny_sandbox()
        owner = subject
        thread = db.get(Thread, request.room)
        if thread is None or (
            thread.owner_id != owner
            and not any(p.id == owner for p in thread.participants)
        ):
            _deny_sandbox()
    elif kind is None and subject.startswith("run_") and "execution" in scopes:
        if request.role != "executor" or (
            request.mode == "computer" and "shell" not in scopes
        ):
            _deny_sandbox()
        if request.mode == "execute" and (
            "shell" in scopes or claims.get("room") is not None
        ):
            _deny_sandbox()
        # Existing Core tokens prepend run_ to the entire persisted Run ID.
        run = db.get(Run, subject.removeprefix("run_"))
        if run is None or not run.user_id:
            _deny_sandbox()
        if str(getattr(run.status, "value", run.status)) not in {
            "in_progress",
            "action_required",
        }:
            _deny_sandbox()
        if request.mode == "computer" and run.thread_id != request.room:
            _deny_sandbox()
        owner = run.user_id
    else:
        _deny_sandbox()
    return owner


@router.post("/internal/sandbox/admission", include_in_schema=False)
def admit_sandbox_session(
    request: SandboxAdmissionRequest,
    db: Session = Depends(get_db),
    auth_key: ApiKeyModel = Depends(get_sandbox_caller),
):
    if not is_sandbox_or_admin(db, auth_key):
        _deny_sandbox()
    claims = _decode_admission_claims(request)
    if request.mode == "coding":
        if request.room is not None or request.role != "executor":
            _deny_sandbox()
        return _admit_coding_call(claims)
    owner = _resolve_sandbox_owner(db, request, claims=claims)
    track_authenticated_request(owner)
    with SessionLocal() as admission_db:
        if (
            erasure_state(admission_db, owner) is not None
            or admission_db.get(User, owner) is None
        ):
            _deny_sandbox()
    response = {"owner_id": owner}
    # The owner and Run were resolved from the signed ticket and active DB Run.
    if request.mode == "execute" and claims.get("type") is None:
        response["run_id"] = claims["sub"].removeprefix("run_")
    # Only a signed Core run token can opt into execution provenance.
    # Legacy standalone and computer admissions retain their existing response.
    if "action_id" in claims:
        action_id = claims["action_id"]
        subject = claims["sub"]
        if (
            request.mode != "execute"
            or claims.get("type") is not None
            or not subject.startswith("run_")
            or not isinstance(action_id, str)
            or not action_id
            or len(action_id) > 64
        ):
            _deny_sandbox()
        execution = ArtifactExecution(owner, subject.removeprefix("run_"), action_id)
        validate_artifact_execution(db, execution)
        response["artifact_upload_token"] = mint_artifact_upload_token(execution)
    return response


# --- the coding tool (spec 016) ---------------------------------------------------------------


def _bounded_id(value) -> str | None:
    if isinstance(value, str) and 0 < len(value) <= 64 and value.isprintable():
        return value
    return None


def _claimed_actions(claims: dict) -> list[str]:
    """The Actions that a coding token names: the one of a single call, or each of the calls of
    one reply that run at the same time (INV-COD-44); an empty list for anything else.
    """
    if "action_ids" not in claims:
        single = _bounded_id(claims.get("action_id"))
        return [single] if single else []
    named = claims["action_ids"]
    if (
        "action_id" in claims
        or not isinstance(named, list)
        or not 2 <= len(named) <= harness_vocabulary.CODING_TOGETHER_MAX
        or not all(_bounded_id(value) for value in named)
    ):
        return []
    return named


def _close_session(run_id: str, attempt_id: str | None, reason: str) -> JSONResponse:
    """Refuse a coding call and tell the sandbox which sessions end with it (INV-COD-05)."""
    return JSONResponse(
        status_code=409,
        content={
            "detail": "Coding call refused.",
            "close": {"run_id": run_id, "attempt_id": attempt_id, "reason": reason},
        },
    )


def _admit_coding_call(claims: dict):
    """Admit one coding call, under the Run's row lock (contracts/workspace-session.md, 4).

    Yes only when the Run is in progress and its owner is not under erasure, the attempt the
    token names is the Run's newest and its lease is held, the Action belongs to the Run and is
    open, the Run's own snapshot declares the coding tool, the Run's owner owns the thread, and,
    in approve mode, the call is a view or its owner approved it (INV-COD-27). The answer's
    values come from the Run, never from the token or the request; its mode is the one that the
    session enforces (approve mode's approved calls run in build mode). A refusal executes
    nothing; when the attempt is over, it also closes that attempt's session.

    Calls that run at the same time are admitted once, all of them or none (INV-COD-44): each
    has an Action that passes the same checks, and is a view or a command.

    An explorer (tasks T081, INV-COD-28) works in plan mode on its parent's workspace: its
    calls are admitted only while its parent is in progress and the parent's ``explore`` call
    is open, and the answer names the parent's thread and the parent Run, which gives the
    session a key of its own beside the parent's.
    """
    if claims.get("type") != coding_tool.TOKEN_TYPE or claims.get("scopes") != [
        coding_tool.TOKEN_SCOPE
    ]:
        _deny_sandbox()
    subject = claims.get("sub")
    attempt_id = _bounded_id(claims.get("attempt_id"))
    action_ids = _claimed_actions(claims)
    if not isinstance(subject, str) or not subject.startswith("run_"):
        _deny_sandbox()
    run_id = _bounded_id(subject.removeprefix("run_"))
    if run_id is None or attempt_id is None or not action_ids:
        _deny_sandbox()

    with SessionLocal() as db:
        # Lock order: Run, then its Actions, then the attempt (spec 014).
        run = db.execute(
            select(Run)
            .where(Run.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if run is None or not run.user_id:
            _deny_sandbox()
        coding = coding_tool.run_declaration(run)
        if coding is None:
            _deny_sandbox()
        explorer = coding_explore.binding(run)
        if explorer is not None and (
            coding["mode"] != "plan"
            or coding.get("network") != "none"
            or coding.get("git")
            or coding_explore.declared(coding)
        ):
            # An explorer reads, nothing more, and starts no explorers of its own.
            _deny_sandbox()
        status = recorder.status_text(run.status)
        if status in ("cancelled", "cancelling"):
            return _close_session(run.id, None, "cancelled")
        if status in harness_vocabulary.TERMINAL_RUN_STATUSES:
            return _close_session(run.id, None, "run_ended")
        if status != "in_progress":
            # Handed to its client or not started: the session may live on (a hand-over
            # keeps the attempt), but nothing runs now.
            _deny_sandbox()
        if (
            erasure_state(db, run.user_id) is not None
            or db.get(User, run.user_id) is None
        ):
            return _close_session(run.id, None, "erasure")
        actions = (
            db.execute(
                select(Action)
                .where(Action.id.in_(action_ids))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            .scalars()
            .all()
        )
        newest = recorder.latest_epoch(db, run.id, lock=True)
        if newest is None:
            _deny_sandbox()
        if newest.id != attempt_id:
            return _close_session(run.id, attempt_id, "attempt_superseded")
        state = lease.lease_state(db, newest)
        if state == lease.ENDED:
            return _close_session(run.id, attempt_id, "run_ended")
        if state != lease.HELD:
            _deny_sandbox()
        # One Action for each name: none is unknown, and none is named twice.
        if len(actions) != len(action_ids) or any(
            action.run_id != run.id
            or recorder.status_text(action.status)
            in harness_vocabulary.TERMINAL_ACTION_STATUSES
            for action in actions
        ):
            _deny_sandbox()
        if any(
            coding_approval.refused_at_admission(coding, action) for action in actions
        ):
            # Approve mode: a change or a command runs only with its owner's yes.
            _deny_sandbox()
        if len(actions) > 1 and any(
            action.function_args
            not in ({"operation": "view"}, {"operation": "command"})
            for action in actions
        ):
            # Typed input, a reset or an edit never runs beside another call.
            _deny_sandbox()
        thread = db.get(Thread, run.thread_id)
        if thread is None or thread.owner_id != run.user_id:
            _deny_sandbox()
        workspace_thread = run.thread_id
        if explorer is not None:
            parent = (
                db.get(Run, explorer["parent_run_id"])
                if explorer["parent_run_id"]
                else None
            )
            parent_coding = coding_tool.run_declaration(parent)
            if (
                parent is None
                or parent.id == run.id
                or parent.user_id != run.user_id
                or not coding_explore.declared(parent_coding)
                or parent_coding.get("environment") != coding["environment"]
            ):
                _deny_sandbox()
            call = (
                db.get(Action, explorer["action_id"]) if explorer["action_id"] else None
            )
            if (
                recorder.status_text(parent.status) != "in_progress"
                or call is None
                or call.run_id != parent.id
                or call.tool_name != coding_explore.TOOL
                or recorder.status_text(call.status)
                in harness_vocabulary.TERMINAL_ACTION_STATUSES
            ):
                # The parent's call is over: the explorer's session ends with it.
                return _close_session(run.id, attempt_id, "cancelled")
            workspace = db.get(Thread, parent.thread_id)
            if workspace is None or workspace.owner_id != run.user_id:
                _deny_sandbox()
            workspace_thread = parent.thread_id
        answer = {
            "owner_id": run.user_id,
            "thread_id": workspace_thread,
            "run_id": run.id,
            "attempt_id": newest.id,
            **(
                {"action_ids": action_ids}
                if len(action_ids) > 1
                else {"action_id": action_ids[0]}
            ),
            "mode": coding_tool.session_mode(coding["mode"]),
            "environment": coding["environment"],
            # The session's network (phase 2b): the Run's snapshot after the operator's
            # switch, owner gates and deny list, as they are now (INV-COD-14).
            "egress": coding_tool.egress(coding, run.user_id),
        }
        if explorer is not None:
            # The session's key beside its parent's, and the parent it counts under.
            answer["explorer"] = {"parent_run_id": explorer["parent_run_id"]}
        # The session's git (phase 2c): what the snapshot asks for, and the binding and the
        # link it rests on, read under the same lock (INV-COD-19).
        git_config = coding_git.git_config()
        git_want = coding_git.admission_want(
            db,
            coding,
            owner_id=run.user_id,
            thread_id=run.thread_id,
            config=git_config,
        )
        db.rollback()
    # The socket and its token are dealt with after the transaction has ended, never under
    # the Run's row lock (INV-COD-23); the answer names the socket, never the token.
    git = coding_git.session_git(
        git_want,
        owner_id=answer["owner_id"],
        run_id=answer["run_id"],
        attempt_id=answer["attempt_id"],
        config=git_config,
    )
    if git["level"] != coding_git.NONE:
        answer["git"] = git
    # The session's egress socket (phase 2b), opened by Core alone, for the host list of this
    # admission and after its transaction: the sandbox service mounts the socket that the
    # answer names and can never open one for hosts of its own choosing (T059, INV-COD-14).
    answer["egress"] = coding_egress.session_egress(
        answer["egress"],
        owner_id=answer["owner_id"],
        run_id=answer["run_id"],
        attempt_id=answer["attempt_id"],
        # The owner's credentials for the hosts that the Run's snapshot names go to the proxy
        # on its control socket and nowhere else: the answer below names none (INV-COD-29).
        credentials=coding_credentials.session_credentials,
    )
    track_authenticated_request(answer["owner_id"])
    return answer


class CodingEventReport(BaseModel):
    run_id: str = Field(min_length=1, max_length=64)
    attempt_id: str = Field(min_length=1, max_length=64)
    event_type: Literal["coding_session_opened", "coding_session_closed"]
    details: dict


def _session_details(event_type: str, details: dict) -> dict | None:
    """The details of a session event, checked one by one (INV-COD-10); None if invalid."""
    network = details.get("network", "none")
    if network not in harness_vocabulary.CODING_NETWORK_STATES:
        return None
    # The session's git (phase 2c), named only for a session whose Run asked for it.
    git = details.get("git", "none")
    if git not in harness_vocabulary.CODING_GIT_STATES:
        return None
    if event_type == harness_vocabulary.CODING_SESSION_OPENED:
        mode, environment = details.get("mode"), details.get("environment")
        if (
            mode not in harness_vocabulary.CODING_MODES
            or _bounded_id(environment) is None
        ):
            return None
        if environment not in coding_tool.environment_names():
            return None
        opened = {"mode": mode, "environment": environment, "network": network}
        if git != "none":
            opened["git"] = git
        return opened
    reason = details.get("reason_code")
    if reason not in harness_vocabulary.CODING_CLOSE_REASONS:
        return None
    clean = {"reason_code": reason, "network": network}
    if git != "none":
        clean["git"] = git
    for key in (
        "calls",
        "duration_ms",
        "cpu_seconds",
        "egress_requests",
        "egress_refused",
        "egress_bytes_in",
        "egress_bytes_out",
    ):
        value = details.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if value != value or value < 0 or value > 10**15:  # NaN or out of range
            continue
        clean[key] = int(value) if key != "cpu_seconds" else round(float(value), 3)
    return clean


@router.post("/internal/sandbox/coding-events", include_in_schema=False)
def record_coding_session_event(
    report: CodingEventReport,
    db: Session = Depends(get_db),
    auth_key: ApiKeyModel = Depends(get_sandbox_caller),
):
    """A coding session's opening or closing, reported by the sandbox service.

    It goes into the attempt it belongs to, after the attempt has ended too (a session closes
    because its attempt ended): the session's last facts belong to that attempt. A report is not
    the worker's heartbeat: it never renews the lease of an attempt that is still active.
    """
    if not is_sandbox_or_admin(db, auth_key):
        _deny_sandbox()
    details = _session_details(report.event_type, report.details)
    if details is None:
        raise HTTPException(status_code=422, detail="Invalid coding event.")
    socket_name = report.details.get("git_socket")
    if (
        report.event_type == harness_vocabulary.CODING_SESSION_CLOSED
        and details.get("git") in ("fetch", "push")
        and isinstance(socket_name, str)
        and re.fullmatch(r"[0-9a-f]{32}", socket_name)
    ):
        # The session's git socket closes with it and its token is revoked; its counts
        # come from the git proxy, never from the report (phase 2c, INV-COD-23).
        details.update(
            coding_git.close_socket(report.run_id, report.attempt_id, socket_name)
        )
    with SessionLocal.begin() as ledger_db:
        read_committed(ledger_db)
        run = ledger_db.get(Run, report.run_id)
        if run is None or coding_tool.run_declaration(run) is None:
            raise HTTPException(status_code=404, detail="Attempt not found.")
        recorder.lock_run(ledger_db, run.id)
        epoch = recorder.lock_epoch(ledger_db, report.attempt_id)
        if epoch is None or epoch.run_id != run.id or epoch.root_run_id != run.id:
            raise HTTPException(status_code=404, detail="Attempt not found.")
        active = epoch.state in harness_vocabulary.ACTIVE_EPOCH_STATES
        if report.event_type == harness_vocabulary.CODING_SESSION_OPENED and not active:
            raise HTTPException(status_code=409, detail="The attempt has ended.")
        seen = epoch.last_seen_at
        recorder.record(ledger_db, epoch.id, report.event_type, details=details)
        if active:
            epoch.last_seen_at = seen
    return {"recorded": True}


class SandboxErasureRequest(BaseModel):
    owner_id: str


@router.post("/internal/sandbox/erasure-pending", include_in_schema=False)
def verify_sandbox_erasure_pending(
    request: SandboxErasureRequest,
    db: Session = Depends(get_db),
    auth_key: ApiKeyModel = Depends(get_sandbox_caller),
):
    if not is_sandbox_or_admin(db, auth_key):
        _deny_sandbox()
    with SessionLocal() as fresh:
        if erasure_state(fresh, request.owner_id) != PENDING:
            _deny_sandbox()
    return {"owner_id": request.owner_id, "pending": True}


class SandboxCallerRequest(BaseModel):
    key: str = Field(min_length=1, max_length=512)


@router.post("/internal/sandbox/caller", include_in_schema=False)
def confirm_sandbox_caller(
    request: SandboxCallerRequest,
    db: Session = Depends(get_db),
    auth_key: ApiKeyModel = Depends(get_sandbox_caller),
):
    """Whether ``key`` is one that this API presents to the sandbox. A sandbox whose compose
    file is older holds only the administrator's key, and asks about the key it was shown.
    """
    if not is_sandbox_or_admin(db, auth_key) or not is_sent_to_the_sandbox(request.key):
        _deny_sandbox()
    return {"confirmed": True}
