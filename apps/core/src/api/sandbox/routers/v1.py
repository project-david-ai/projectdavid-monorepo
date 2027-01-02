import asyncio
import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import (
    APIRouter,
    Header,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel
from sandbox.services import owner_limits
from sandbox.services.account_drain import (
    DEFAULT_ROOTS,
    DrainBlocked,
    activity,
    drain_account,
)
from sandbox.services.code_execution_service import StreamingCodeExecutionHandler
from sandbox.services.coding import installed as coding_installed
from sandbox.services.coding.settings import CodingConfigError, workspace_root_from_env
from sandbox.services.core_artifacts import (
    admit_session,
    admit_session_context,
    from_the_api,
    verify_pending_erasure,
)
from sandbox.services.room_manager import RoomManager
from sandbox.services.run_workspaces import workspace_lock
from sandbox.services.shell_session import PersistentShellSession

# Load environment variables
load_dotenv()

logger = logging.getLogger(__name__)
v1_router = APIRouter()
room_manager = RoomManager()
CODE_EXECUTION_SUBPROTOCOL = "projectdavid.code.v2"
#: How long an admitted execution socket may wait before it sends its code.
FIRST_FRAME_SECONDS = 30
#: How long a client that is turned away at a bound gets to take the answer.
REFUSAL_SECONDS = 10


async def validate_token(
    websocket: WebSocket, token: str, *, mode="execute", room=None, role="executor"
) -> str | None:
    """Core validates the signed ticket and returns its current account owner."""
    try:
        return await admit_session(token, mode=mode, room=room, role=role)
    except Exception:
        logger.warning("Sandbox admission rejected or unavailable")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return None


@v1_router.websocket("/execute")
@activity.track_socket
async def websocket_execute(
    websocket: WebSocket,
    token: str = Query(..., description="Short-lived JWT from Main API"),
):
    """
    Handles code execution via WebSocket.
    Secured via JWT Query parameter.
    """
    framed_stdout = CODE_EXECUTION_SUBPROTOCOL in websocket.scope.get(
        "subprotocols", []
    )
    if framed_stdout:
        await websocket.accept(subprotocol=CODE_EXECUTION_SUBPROTOCOL)
    else:
        await websocket.accept()

    # 1. Security Check
    try:
        admission = await admit_session_context(token, mode="execute")
    except Exception:
        logger.warning("Sandbox admission rejected or unavailable")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    user_id = admission.owner_id
    # An answer that arrives once the account's drain has begun starts nothing.
    if not activity.admits(user_id):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    logger.info(f"Execution connection established for User: {user_id}")
    most = owner_limits.executions_per_owner()
    with owner_limits.held.one("execution", user_id, most) as within:
        if not within:
            await _turn_away(
                websocket, {"error": owner_limits.TOO_MANY_EXECUTIONS.format(most=most)}
            )
            return
        with activity.working(user_id):
            await _serve_execution(websocket, token, admission, framed_stdout)


async def _turn_away(websocket, *messages: dict) -> None:
    """Say why the account gets nothing more, then close: it may try again later."""
    try:
        for message in messages:
            await asyncio.wait_for(websocket.send_json(message), REFUSAL_SECONDS)
        await asyncio.wait_for(
            websocket.close(code=status.WS_1013_TRY_AGAIN_LATER), REFUSAL_SECONDS
        )
    except Exception:
        logger.warning("A refused sandbox client did not take the answer.")


async def _serve_execution(websocket, token, admission, framed_stdout: bool) -> None:
    user_id = admission.owner_id
    try:
        try:
            data = await asyncio.wait_for(
                websocket.receive_text(), timeout=FIRST_FRAME_SECONDS
            )
        except asyncio.TimeoutError:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        parsed_data = json.loads(data)

        # Validate input
        if "code" not in parsed_data:
            await websocket.send_json({"error": "Missing required field: code"})
            await websocket.close(code=1003)
            return

        # Never accept owner or Run identity from the WebSocket payload.
        async def execute(context):
            if context.artifact_upload_token is not None and not framed_stdout:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                return
            handler = StreamingCodeExecutionHandler(
                owner_id=user_id,
                run_id=context.run_id,
                framed_stdout=framed_stdout,
                artifact_upload_token=context.artifact_upload_token,
            )
            await handler.execute_code_streaming(
                websocket=websocket, code=parsed_data["code"], user_id=user_id
            )

        if admission.run_id is None:
            await execute(admission)
        else:
            async with workspace_lock(user_id, admission.run_id):
                # A queued call may outlive its ticket or the active Run.
                # Revalidate after waiting, not against client-supplied metadata.
                try:
                    current = await admit_session_context(token, mode="execute")
                    if (
                        current.owner_id != admission.owner_id
                        or current.run_id != admission.run_id
                        or (current.artifact_upload_token is None)
                        != (admission.artifact_upload_token is None)
                        or not activity.admits(current.owner_id)
                    ):
                        raise RuntimeError("Sandbox admission changed.")
                except Exception:
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                    return
                full = await asyncio.to_thread(
                    owner_limits.workspaces_full,
                    os.path.join(os.getcwd(), "account_executions"),
                    current.owner_id,
                )
                if full is not None:
                    await _turn_away(websocket, {"error": full})
                    return
                await execute(current)

    except json.JSONDecodeError:
        await websocket.send_json({"error": "Invalid JSON input"})
        await websocket.close(code=1003)
    except KeyError as e:
        await websocket.send_json({"error": f"Missing required field: {str(e)}"})
        await websocket.close(code=1003)
    except WebSocketDisconnect:
        logger.info(f"Client {user_id} disconnected")
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        await websocket.send_json({"error": "Internal server error"})
        await websocket.close(code=1011)


@v1_router.websocket("/computer")
@activity.track_socket
async def websocket_endpoint(
    websocket: WebSocket,
    room: str = Query(..., description="The Thread/Room ID"),
    elevated: bool = Query(False),
    token: str = Query(..., description="Signed JWT from Main API"),
    role: str = Query(
        "executor", description="Role of the client (viewer or executor)"
    ),
):
    """
    SECURED: Interactive Shell Session.
    """
    await websocket.accept()

    user_id = await validate_token(
        websocket, token, mode="computer", room=room, role=role
    )
    if user_id is None:
        return
    if not activity.admits(user_id):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    # 3. Handle Frontend UI (Viewer)
    if role == "viewer":
        logger.info(f"Viewer UI connected to Room: {room}")
        await room_manager.connect(room, websocket, user_id, viewer=True)
        try:
            # Keep the connection alive and listen for the client disconnecting
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await room_manager.disconnect(room, websocket)
            logger.info(f"Viewer UI disconnected from Room: {room}")
        return

    # 4. Handle AI SDK (Executor)
    logger.info(f"Shell session started for User: {user_id} in Room: {room}")
    most = owner_limits.shells_per_owner()
    with owner_limits.held.one("shell", user_id, most) as within:
        if not within:
            words = owner_limits.TOO_MANY_SHELLS.format(most=most)
            await _turn_away(
                websocket,
                {"type": "shell_error", "thread_id": room, "content": words},
                {"type": "command_complete", "thread_id": room},
            )
            return
        with activity.working(user_id):
            session = PersistentShellSession(
                websocket, room, room_manager, elevated=elevated, owner_id=user_id
            )
            await session.start()


class AccountDrainRequest(BaseModel):
    owner_id: str


@v1_router.post("/internal/account-drain", include_in_schema=False)
async def account_drain_endpoint(
    request: AccountDrainRequest, x_api_key: str = Header(default="")
):
    if not await from_the_api(x_api_key):
        raise HTTPException(status_code=403, detail="Sandbox drain denied.")
    try:
        await verify_pending_erasure(request.owner_id)
    except Exception:
        raise HTTPException(
            status_code=503, detail="Cannot verify pending erasure."
        ) from None
    # The owner's coding sessions end first (reason ``erasure``), and the coding
    # workspaces are drained with the owner's other sandbox directories; other owners'
    # live sessions are the only processes the drain runs beside (spec 016, INV-COD-04).
    # Without a coding service the drain is the one it always was.
    # Nothing new starts for the account from here on. Its viewers are no work and are
    # closed; its executions, shells and sessions are waited for, and only its own.
    activity.begin_erasure(request.owner_id)
    await room_manager.close_viewers(request.owner_id)
    coding = coding_installed.service()
    beside = {}
    try:
        if coding is not None:
            await coding.close_owner(request.owner_id, "erasure")
            beside["allowed_pids"] = frozenset(
                coding.session_pids(except_owner=request.owner_id)
            )
            # Also when the tool is off or a limit is not valid: an account is never reported
            # as drained while its workspaces may be there.
            root = (
                coding.settings.workspace_root
                if coding.settings is not None
                else workspace_root_from_env(os.environ)
            )
            beside["roots"] = (*DEFAULT_ROOTS, Path(root))
        drain_account(
            request.owner_id,
            rooms_busy=room_manager.busy_for(request.owner_id),
            **beside,
        )
    except (DrainBlocked, OSError, CodingConfigError):
        raise HTTPException(status_code=409, detail="Sandbox drain pending.") from None
    return {"owner_id": request.owner_id, "drained": True}


@v1_router.get("/internal/capacity", include_in_schema=False)
async def capacity_endpoint(x_api_key: str = Header(default="")):
    """What is asked of the sandbox now and since it started, in numbers alone (INV-COD-62)."""
    if not await from_the_api(x_api_key):
        raise HTTPException(status_code=403, detail="Sandbox capacity denied.")
    coding = coding_installed.service()
    return {
        "executions": owner_limits.held.all("execution"),
        "shells": owner_limits.held.all("shell"),
        "coding": None if coding is None else await coding.capacity(),
    }
