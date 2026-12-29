"""The coding routes of the sandbox service (spec 016).

- ``POST /ws/coding/call``: one coding call, with the short-lived token that Core minted for
  it. Core's admission decides, under the Run's row lock, whether the attempt the token names
  is the Run's current one, and answers the owner, the workspace, the mode and the
  environment from the Run's snapshot (INV-COD-05, PI-16); nothing comes from the caller.
  The answer is a stream of JSON lines: the output as it comes, then the result.
- ``POST /ws/coding/calls``: two or more calls of one reply that only read, which run at the
  same time (INV-COD-44). One token names the Action of each, the admission takes all or none
  of them, and every line of the answer names its call by its place.
- ``/ws/internal/coding/...``: Core's own calls, with the service key: the workspace routes
  (after Core has checked that the caller owns the thread) and the closing of a Run's
  sessions when its attempt ends.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from typing import Any, AsyncIterator, Awaitable, Callable, Literal, TypeVar

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sandbox.services.account_drain import activity
from sandbox.services.coding import git as session_git
from sandbox.services.coding.installed import service
from sandbox.services.coding.service import CallAdmission, CodingService
from sandbox.services.coding.session import TEXT_UNAVAILABLE
from sandbox.services.coding.workspaces import WorkspaceError
from sandbox.services.core_artifacts import (
    CodingRefusal,
    admit_coding_call,
    from_the_api,
)
from sandbox.services.logging_service import LoggingUtility

logging_utility = LoggingUtility()
coding_router = APIRouter()

MAX_CALL_BODY = 4 * 1024 * 1024
Asked = TypeVar("Asked", bound=BaseModel)


async def _admin(x_api_key: str) -> None:
    if not await from_the_api(x_api_key):
        raise HTTPException(status_code=403, detail="Coding route denied.")


def _line(message: dict[str, Any]) -> bytes:
    return (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")


def _refusal(text: str) -> dict[str, Any]:
    return {
        "type": "result",
        "outcome": "failed",
        "operation": None,
        "text": text,
        "exit_code": None,
        "output_chars": 0,
        "truncated": False,
        "duration_ms": 0,
        "still_running": False,
        "edit": None,
        "rest": "",
        "background": [],
        "session_opened": False,
    }


class CodingCall(BaseModel):
    token: str = Field(min_length=1, max_length=8192)
    #: ``check`` is Core's own: the check of a Run's work, which no model can ask for.
    tool: Literal["terminal", "file_editor", "check", "invoke_skill"]
    arguments: dict[str, Any]
    #: The Action of an earlier call, in whose session alone this one may run (INV-COD-27).
    follows: str | None = Field(default=None, max_length=64)


class CallTogether(BaseModel):
    """One of the calls that run at the same time. ``directory`` is where the command's leading
    ``cd`` leads: the session's shell is there once they have run."""

    tool: Literal["terminal", "file_editor"]
    arguments: dict[str, Any]
    directory: str | None = Field(default=None, max_length=4096)


class CodingCalls(BaseModel):
    token: str = Field(min_length=1, max_length=8192)
    calls: list[CallTogether] = Field(min_length=2, max_length=8)


#: Passes on one line of a call's answer.
Send = Callable[[dict[str, Any]], Awaitable[None]]


async def _parsed(request: Request, model: type[Asked]) -> Asked:
    body = await request.body()
    if len(body) > MAX_CALL_BODY:
        raise HTTPException(status_code=413, detail="The call is too large.")
    try:
        return model.model_validate_json(body)
    except ValueError:
        raise HTTPException(status_code=422, detail="The call is not valid.") from None


async def _admitted(coding: CodingService, token: str, **calls: int) -> CallAdmission:
    try:
        answer = await admit_coding_call(token, **calls)
    except Exception:
        logging_utility.warning("Coding admission unavailable")
        raise HTTPException(status_code=503, detail="Admission unavailable.") from None
    if isinstance(answer, CodingRefusal):
        # A refused admission executes nothing and ends the session of that attempt
        # (INV-COD-05, PI-16).
        if answer.run_id and answer.reason:
            await coding.close_run(
                answer.run_id, answer.reason, attempt_id=answer.attempt_id
            )
        raise HTTPException(status_code=403, detail="Coding call refused.")
    return CallAdmission(**answer)


def _answer(run: Callable[[Send], Awaitable[None]]) -> StreamingResponse:
    """What ``run`` sends, as it sends it. The work goes on when the caller has gone."""

    async def stream() -> AsyncIterator[bytes]:
        queue: asyncio.Queue[bytes | None] = asyncio.Queue()

        async def send(message: dict[str, Any]) -> None:
            await queue.put(_line(message))

        async def work() -> None:
            await run(send)
            await queue.put(None)

        task = activity.create_task(work())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
        finally:
            if not task.done():
                await asyncio.shield(task)

    return StreamingResponse(stream(), media_type="application/x-ndjson")


@coding_router.post("/coding/call", include_in_schema=False)
async def coding_call(request: Request) -> StreamingResponse:
    call = await _parsed(request, CodingCall)
    coding = service()
    if coding is None or not coding.ready:
        return StreamingResponse(
            iter([_line(_refusal(TEXT_UNAVAILABLE))]),
            media_type="application/x-ndjson",
        )
    admission = await _admitted(coding, call.token)

    async def run(send: Send) -> None:
        async def on_output(text: str) -> None:
            await send({"type": "output", "data": text})

        try:
            result = await coding.call(
                admission,
                call.tool,
                call.arguments,
                on_output=on_output,
                follows=call.follows,
            )
        except Exception:
            logging_utility.error("Coding call failed")
            result = _refusal(TEXT_UNAVAILABLE)
        await send(dict(result, type="result"))

    return _answer(run)


@coding_router.post("/coding/calls", include_in_schema=False)
async def coding_calls(request: Request) -> StreamingResponse:
    asked = await _parsed(request, CodingCalls)
    waiting = set(range(len(asked.calls)))
    coding = service()
    if coding is None or not coding.ready:
        return StreamingResponse(
            iter([_line(dict(_refusal(TEXT_UNAVAILABLE), call=n)) for n in waiting]),
            media_type="application/x-ndjson",
        )
    admission = await _admitted(coding, asked.token, calls=len(asked.calls))

    async def run(send: Send) -> None:
        async def on_output(call: int, text: str) -> None:
            await send({"type": "output", "call": call, "data": text})

        async def on_result(call: int, result: dict[str, Any]) -> None:
            waiting.discard(call)
            await send(dict(result, type="result", call=call))

        try:
            await coding.call_together(
                admission,
                [call.model_dump() for call in asked.calls],
                on_output,
                on_result,
            )
        except Exception:
            logging_utility.error("Coding calls failed")
        for call in sorted(waiting):
            await on_result(call, _refusal(TEXT_UNAVAILABLE))

    return _answer(run)


# -- Core's own calls -----------------------------------------------------------------------


@coding_router.get("/internal/coding/billing", include_in_schema=False)
async def billed_sessions(x_api_key: str = Header(default="")):
    """The billed sessions whose end Core has not recorded (spec 016, sandbox time)."""
    await _admin(x_api_key)
    coding = service()
    if coding is None or coding.billing is None:
        return {"sessions": []}
    return {"sessions": coding.billing.listing()}


class WorkspaceRef(BaseModel):
    owner_id: str = Field(min_length=1, max_length=256)
    thread_id: str = Field(min_length=1, max_length=256)


class ExportRequest(WorkspaceRef):
    format: Literal["diff", "archive"]


class CloneRequest(WorkspaceRef):
    """A clone (phase 2c): the names and the socket that Core opened for it, never a token."""

    socket: str = Field(pattern=r"^[0-9a-f]{32}$")
    #: The operator's git host (tasks T072), an exact name as Core's setting allows it.
    host: str = Field(default=session_git.DEFAULT_HOST, min_length=3, max_length=64)
    repository: str = Field(pattern=r"^[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}$")
    repository_id: int = Field(gt=0)
    branch: str = Field(pattern=r"^[A-Za-z0-9._/-]{1,255}$")
    base: str = Field(pattern=r"^[A-Za-z0-9._/-]{1,255}$")
    seconds: int = Field(gt=0, le=3600)

    @field_validator("host")
    @classmethod
    def _exact_host(cls, value: str) -> str:
        if not session_git.valid_host(value):
            raise ValueError("not an exact host name")
        return value


class CloseRequest(BaseModel):
    run_id: str = Field(min_length=1, max_length=256)
    attempt_id: str | None = Field(default=None, max_length=256)
    reason: Literal["run_ended", "cancelled", "attempt_superseded"]


def _available(*, sandbox: bool = True) -> CodingService:
    """The service; a status or a deletion needs only the store, a transfer a sandbox."""
    coding = service()
    if coding is None or coding.store is None or (sandbox and not coding.ready):
        raise HTTPException(status_code=503, detail="Coding workspaces unavailable.")
    return coding


def _workspace_error(error: WorkspaceError) -> HTTPException:
    if error.code == "busy":
        return HTTPException(status_code=409, detail="busy")
    if error.code == "missing":
        return HTTPException(status_code=404, detail="missing")
    if error.code == "too_large":
        return HTTPException(status_code=413, detail="too_large")
    if error.code == "limit":
        return HTTPException(status_code=429, detail="limit")
    if error.code == "timeout":
        return HTTPException(status_code=504, detail="timeout")
    if error.code == "clone_failed":
        return HTTPException(status_code=502, detail="clone_failed")
    if error.code == "base_missing":
        return HTTPException(status_code=422, detail="base_missing")
    if error.code in (
        "not_an_archive",
        "member_outside",
        "special_member",
        "link_outside",
    ):
        return HTTPException(status_code=422, detail=error.code)
    return HTTPException(status_code=503, detail="unavailable")


@coding_router.post("/internal/coding/sessions/close", include_in_schema=False)
async def close_sessions(request: CloseRequest, x_api_key: str = Header(default="")):
    await _admin(x_api_key)
    coding = service()
    closed = 0
    if coding is not None:
        closed = await coding.close_run(
            request.run_id, request.reason, attempt_id=request.attempt_id
        )
    return {"closed": closed}


@coding_router.post("/internal/coding/workspace/status", include_in_schema=False)
async def workspace_status(request: WorkspaceRef, x_api_key: str = Header(default="")):
    await _admin(x_api_key)
    coding = _available(sandbox=False)
    assert coding.store is not None
    found = coding.store.status(
        request.owner_id,
        request.thread_id,
        session_live=coding.session_live(request.owner_id, request.thread_id),
    )
    if found is None:
        raise HTTPException(status_code=404, detail="missing")
    return found


@coding_router.post("/internal/coding/workspace/create", include_in_schema=False)
async def workspace_create(request: WorkspaceRef, x_api_key: str = Header(default="")):
    await _admin(x_api_key)
    coding = _available()
    try:
        return await coding.create(request.owner_id, request.thread_id)
    except WorkspaceError as error:
        raise _workspace_error(error) from None


@coding_router.post("/internal/coding/workspace/import", include_in_schema=False)
async def workspace_import(
    request: Request,
    owner_id: str = Query(min_length=1, max_length=256),
    thread_id: str = Query(min_length=1, max_length=256),
    x_api_key: str = Header(default=""),
):
    await _admin(x_api_key)
    coding = _available()
    assert coding.settings is not None
    limit = coding.settings.workspace_bytes
    size = 0
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as archive:
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise HTTPException(status_code=413, detail="too_large")
            archive.write(chunk)
        try:
            return await coding.import_archive(owner_id, thread_id, archive, size)
        except WorkspaceError as error:
            raise _workspace_error(error) from None


@coding_router.post("/internal/coding/workspace/clone", include_in_schema=False)
async def workspace_clone(request: CloneRequest, x_api_key: str = Header(default="")):
    """The workspace cloned from its repository, through the clone's own git socket."""
    await _admin(x_api_key)
    coding = _available()
    try:
        return await coding.clone_workspace(
            request.owner_id,
            request.thread_id,
            socket=request.socket,
            repository=request.repository,
            repository_id=request.repository_id,
            branch=request.branch,
            base=request.base,
            seconds=request.seconds,
            host=request.host,
        )
    except WorkspaceError as error:
        raise _workspace_error(error) from None


@coding_router.post("/internal/coding/workspace/export", include_in_schema=False)
async def workspace_export(request: ExportRequest, x_api_key: str = Header(default="")):
    await _admin(x_api_key)
    coding = _available()
    output = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    try:
        await coding.export(request.owner_id, request.thread_id, request.format, output)
    except WorkspaceError as error:
        output.close()
        raise _workspace_error(error) from None
    output.seek(0)

    def chunks():
        try:
            while True:
                data = output.read(1 << 20)
                if not data:
                    break
                yield data
        finally:
            output.close()

    return StreamingResponse(chunks(), media_type="application/octet-stream")


@coding_router.post("/internal/coding/workspace/delete", include_in_schema=False)
async def workspace_delete(request: WorkspaceRef, x_api_key: str = Header(default="")):
    await _admin(x_api_key)
    coding = _available(sandbox=False)
    try:
        deleted = await coding.delete(request.owner_id, request.thread_id)
    except WorkspaceError as error:
        raise _workspace_error(error) from None
    return {"deleted": bool(deleted)}
