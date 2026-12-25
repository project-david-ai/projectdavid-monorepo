"""OpenAI-compatible routes (spec 016, phase 1, and the Responses API of T048).

`POST /v1/chat/completions`, `POST /v1/responses`, `GET /v1/models` and `GET /v1/models/{model}`,
mounted only when the operator sets OPENAI_COMPAT_ENABLED=true. The key comes from
`Authorization: Bearer` or `X-API-Key` and goes through the one key check (INV-IAM-10); a bearer
sent to any other route is ignored. Both completion routes are the same completion in two
dialects: a Responses request is checked into the request that Chat Completions makes, and the
same events are written back as a Response (INV-INF-15).
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import time
import uuid
from dataclasses import dataclass
from functools import partial
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.dependencies import get_api_key, get_redis_sync
from src.api.entities_api.services.inflight_limit import (
    InFlightLimiter,
    InFlightLimitUnavailable,
)
from src.api.entities_api.services.openai_compat_service import (
    CompatError,
    CompletionProducer,
    Observation,
    check_for_model,
    client_closed,
    find_model,
    invalid_api_key,
    keepalive_seconds,
    list_models,
    local_events,
    managed_events,
    max_body_bytes,
    max_in_flight,
    parse_request,
    permission_denied,
    rate_limited,
    request_too_large,
    service_unavailable,
    slot_seconds,
    upstream_error,
)
from src.api.entities_api.services.openai_responses_service import (
    ResponseReply,
    parse_responses_request,
)

LOG = logging.getLogger("projectdavid.openai_compat")

router = APIRouter()


# --------------------------------------------------------------------------- the key
def presented_key(request: Request) -> str:
    """The key from `Authorization: Bearer` or `X-API-Key`; both must be the same key."""
    authorization = request.headers.get("authorization")
    header = request.headers.get("x-api-key")
    bearer = None
    if authorization is not None:
        scheme, _, value = authorization.strip().partition(" ")
        if scheme.lower() != "bearer" or not value.strip():
            raise invalid_api_key()
        bearer = value.strip()
    if (
        bearer is not None
        and header is not None
        and not hmac.compare_digest(bearer.encode("latin-1"), header.encode("latin-1"))
    ):
        raise invalid_api_key()
    key = bearer if bearer is not None else header
    if not key:
        raise invalid_api_key()
    return key


async def authenticate(request: Request) -> str:
    """The key's owner, through the one key check: hash, expiry, the erasure fence and the
    kind of key. Every refusal is the same 401, except a read-only key's 403."""
    key = presented_key(request)
    try:
        with SessionLocal() as db:
            record = await get_api_key(api_key_header=key, db=db, request=request)
            return record.user_id
    except HTTPException as exc:
        if exc.status_code == 403:
            raise permission_denied() from None
        raise invalid_api_key() from None


# --------------------------------------------------------------------------- helpers
@dataclass
class _Line:
    """The one log line of a request: never a text of the request or the reply (INV-INF-10)."""

    request_id: str
    route: str
    owner: str = "-"
    model: str = "-"
    stream: bool = False
    status: int = 200
    code: str = "-"
    observation: Optional[Observation] = None
    started: float = 0.0

    def fail(self, error: CompatError) -> None:
        self.status = error.status
        self.code = error.code

    def emit(self) -> None:
        usage = (self.observation.usage if self.observation else None) or {}
        LOG.info(
            "OPENAI_COMPAT request_id=%s route=%s owner=%s model=%s stream=%s status=%s "
            "code=%s attempt_id=%s prompt_tokens=%s completion_tokens=%s duration_ms=%d",
            self.request_id,
            self.route,
            self.owner,
            self.model,
            self.stream,
            self.status,
            self.code,
            (self.observation.attempt_id if self.observation else None) or "-",
            usage.get("prompt_tokens", "-"),
            usage.get("completion_tokens", "-"),
            int((time.monotonic() - self.started) * 1000),
        )


def _line(route: str) -> _Line:
    return _Line(request_id=uuid.uuid4().hex, route=route, started=time.monotonic())


class JSONReply(JSONResponse):
    """A reply as JSON. It is always written, whatever text the request or the model put into it:
    half of a surrogate pair, which UTF-8 cannot carry, goes out escaped, as in a stream.
    """

    def render(self, content) -> bytes:
        text = json.dumps(
            content, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        )
        return text.encode("utf-8", "backslashreplace")


def _error(error: CompatError, headers: dict) -> JSONReply:
    return JSONReply(
        status_code=error.status,
        content=error.body(),
        headers={**headers, **error.headers},
    )


def _sse(data: dict) -> bytes:
    return b"data: " + json.dumps(data, separators=(",", ":")).encode("utf-8") + b"\n\n"


def _sse_event(data: dict) -> bytes:
    """A Responses or Anthropic Messages stream event, named in its `event:` line as each
    service names it."""
    return b"event: " + data["type"].encode("ascii") + b"\n" + _sse(data)


async def _read_body(request: Request) -> bytes:
    limit = max_body_bytes()
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise request_too_large()
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise request_too_large()
    return bytes(body)


def get_limiter() -> InFlightLimiter:
    return InFlightLimiter(
        get_redis_sync(), limit=max_in_flight(), slot_seconds=slot_seconds()
    )


def _delta(event) -> dict:
    kind, value = event
    if kind == "content":
        return {"content": value}
    if kind == "reasoning":
        return {"reasoning_content": value}
    call = {"index": value["index"]}
    if value["id"] is not None:
        call["id"] = value["id"]
        call["type"] = "function"
    function = {"arguments": value["arguments"]}
    if value["name"]:
        function["name"] = value["name"]
    call["function"] = function
    return {"tool_calls": [call]}


class _Reply:
    """The non-streamed reply, assembled from the same events as the stream."""

    def __init__(self):
        self.content: list = []
        self.reasoning: list = []
        self.calls: dict = {}
        self.finish = "stop"
        self.usage = None

    def add(self, event) -> None:
        kind, value = event
        if kind == "content":
            self.content.append(value)
        elif kind == "reasoning":
            self.reasoning.append(value)
        elif kind == "tool_call":
            call = self.calls.setdefault(
                value["index"], {"id": value["id"], "name": "", "arguments": ""}
            )
            call["name"] += value["name"] or ""
            call["arguments"] += value["arguments"]
        elif kind == "finish":
            self.finish = value
        elif kind == "usage":
            self.usage = value

    def body(self, completion_id: str, created: int, model: str) -> dict:
        message = {"role": "assistant", "content": "".join(self.content)}
        if self.calls:
            message["content"] = message["content"] or None
            message["tool_calls"] = [
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {"name": call["name"], "arguments": call["arguments"]},
                }
                for _, call in sorted(self.calls.items())
            ]
        if self.reasoning:
            message["reasoning_content"] = "".join(self.reasoning)
        body = {
            "id": completion_id,
            "object": "chat.completion",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": self.finish}],
        }
        if self.usage is not None:
            body["usage"] = self.usage
        return body


class _Waiting:
    """A caller who waits for one whole reply, and whether it is still there (INV-INF-14).

    A stream ends when its client leaves, because the server stops it and its generator gives
    the call up. Nothing tells a reply that is sent whole, so the route asks, at least once in
    every keepalive and whether or not events keep coming, while it waits for the call; a caller
    who has left ends the wait with `client_closed`, and the call is abandoned as the wait ends.
    """

    def __init__(self, request: Request):
        self._request = request
        self._asked = time.monotonic()

    async def next(self, producer: CompletionProducer):
        """The call's next event, a CompatError, or None at its end."""
        while True:
            due = self._asked + keepalive_seconds() - time.monotonic()
            if due <= 0:
                self._asked = time.monotonic()
                if await self._request.is_disconnected():
                    raise client_closed()
                continue
            try:
                return await producer.next(timeout=due)
            except asyncio.TimeoutError:
                continue


# --------------------------------------------------------------------------- the routes
@router.get("/models")
async def list_compatible_models(request: Request):
    line = _line("models")
    headers = {"X-Request-Id": line.request_id}
    try:
        line.owner = await authenticate(request)
        with SessionLocal() as db:
            entries = list_models(db, line.owner)
    except CompatError as exc:
        line.fail(exc)
        return _error(exc, headers)
    finally:
        line.emit()
    return JSONResponse(
        {"object": "list", "data": [entry.describe() for entry in entries]},
        headers=headers,
    )


@router.get("/models/{model:path}")
async def retrieve_compatible_model(model: str, request: Request):
    line = _line("model")
    headers = {"X-Request-Id": line.request_id}
    try:
        line.owner = await authenticate(request)
        with SessionLocal() as db:
            entry = find_model(db, line.owner, model)
        line.model = entry.id
    except CompatError as exc:
        line.fail(exc)
        return _error(exc, headers)
    finally:
        line.emit()
    return JSONResponse(entry.describe(), headers=headers)


async def _begin(request: Request, chat, line: _Line, headers: dict):
    """The model, its checks and a slot of the owner, then the call in a task of its own.

    Nothing is spent before the call (steps 4 to 8 of chat-completions.md, section 4); its first
    event, or its refusal, decides the status of the answer, and a caller who leaves while it is
    awaited ends the call. Return (entry, producer, first).
    """
    with SessionLocal() as db:
        entry = find_model(db, line.owner, chat.model)
    line.model = entry.id
    budget = check_for_model(chat, entry)
    if chat.ignored:
        headers["X-ProjectDavid-Ignored-Params"] = ",".join(chat.ignored)
    limiter = get_limiter()
    try:
        token = await limiter.acquire(line.owner)
    except InFlightLimitUnavailable:
        raise service_unavailable() from None
    if token is None:
        raise rate_limited()
    release = partial(limiter.release, line.owner, token)
    try:
        line.observation = Observation()
        if entry.source == "managed":
            source = managed_events(entry, chat, budget, line.owner, line.observation)
        else:
            source = local_events(
                entry, chat, budget, line.owner, line.request_id, SessionLocal
            )
        producer = CompletionProducer(
            source, on_end=release, managed=entry.source == "managed"
        )
    except BaseException:
        await release()
        raise
    try:
        first = await _Waiting(request).next(producer)
    except BaseException:
        producer.abandon()
        raise
    if isinstance(first, CompatError):
        raise first
    if first is None:
        raise upstream_error()
    return entry, producer, first


@router.post("/chat/completions")
async def chat_completions(request: Request):
    line = _line("chat.completions")
    headers = {"X-Request-Id": line.request_id}
    try:
        # 1. the key; 2. the request, checked whole; 3. a slot. Nothing is spent before 4.
        line.owner = await authenticate(request)
        chat = parse_request(await _read_body(request))
        line.stream = chat.stream
        entry, producer, first = await _begin(request, chat, line, headers)
    except CompatError as exc:
        line.fail(exc)
        line.emit()
        return _error(exc, headers)

    completion_id = f"chatcmpl-{secrets.token_hex(12)}"
    created = int(time.time())
    if chat.stream:
        return StreamingResponse(
            _stream(producer, first, chat, line, completion_id, created, entry.id),
            media_type="text/event-stream",
            headers={**headers, "Cache-Control": "no-cache"},
        )

    reply = _Reply()
    waiting = _Waiting(request)
    item = first
    try:
        while True:
            if item is None:
                raise upstream_error()
            if isinstance(item, CompatError):
                raise item
            if item[0] == "done":
                break
            reply.add(item)
            item = await waiting.next(producer)
    except CompatError as exc:
        line.fail(exc)
        return _error(exc, headers)
    except asyncio.CancelledError:
        line.fail(client_closed())
        raise
    finally:
        # However the request ends, a local call is not left to run for nobody (INV-INF-14).
        producer.abandon()
        line.emit()
    # Sent only now: after the provider's final usage and, for a managed model, settlement.
    return JSONReply(reply.body(completion_id, created, entry.id), headers=headers)


async def _stream(producer, first, chat, line, completion_id, created, model):
    def chunk(delta, finish=None):
        return _sse(
            {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
        )

    keepalive = keepalive_seconds()
    item = first
    try:
        yield chunk({"role": "assistant", "content": ""})
        while True:
            if item is None:
                item = upstream_error()
            if isinstance(item, CompatError):
                # After the stream began: one error frame, then the stream ends without [DONE].
                line.fail(item)
                yield _sse(item.body())
                return
            kind, value = item
            if kind == "finish":
                yield chunk({}, value)
            elif kind == "usage":
                if chat.include_usage:
                    yield _sse(
                        {
                            "id": completion_id,
                            "object": "chat.completion.chunk",
                            "created": created,
                            "model": model,
                            "choices": [],
                            "usage": value,
                        }
                    )
            elif kind == "done":
                # The terminal marker: after the final usage and, for a managed model, after
                # settlement (INV-INF-09).
                yield b"data: [DONE]\n\n"
                return
            else:
                yield chunk(_delta(item))
            while True:
                try:
                    item = await producer.next(timeout=keepalive)
                    break
                except asyncio.TimeoutError:
                    yield b": keepalive\n\n"
    finally:
        producer.abandon()
        line.emit()


@router.post("/responses")
async def create_response(request: Request):
    """OpenAI's Responses API: the same completion in the other dialect (INV-INF-15)."""
    line = _line("responses")
    headers = {"X-Request-Id": line.request_id}
    try:
        line.owner = await authenticate(request)
        asked = parse_responses_request(await _read_body(request))
        line.stream = asked.chat.stream
        entry, producer, first = await _begin(request, asked.chat, line, headers)
    except CompatError as exc:
        line.fail(exc)
        line.emit()
        return _error(exc, headers)

    reply = ResponseReply(asked, entry.id)
    if asked.chat.stream:
        return StreamingResponse(
            _response_stream(producer, first, reply, line),
            media_type="text/event-stream",
            headers={**headers, "Cache-Control": "no-cache"},
        )

    waiting = _Waiting(request)
    item = first
    try:
        while True:
            if item is None:
                raise upstream_error()
            if isinstance(item, CompatError):
                raise item
            reply.add(item)
            if item[0] == "done":
                break
            item = await waiting.next(producer)
    except CompatError as exc:
        line.fail(exc)
        return _error(exc, headers)
    except asyncio.CancelledError:
        line.fail(client_closed())
        raise
    finally:
        producer.abandon()
        line.emit()
    # Sent only now: after the provider's final usage and, for a managed model, settlement.
    return JSONReply(reply.body(), headers=headers)


async def _response_stream(producer, first, reply, line):
    keepalive = keepalive_seconds()
    item = first
    try:
        for event in reply.start():
            yield _sse_event(event)
        while True:
            if item is None:
                item = upstream_error()
            if isinstance(item, CompatError):
                # After the stream began: one `response.failed` event, then the stream ends
                # without a terminal event.
                line.fail(item)
                yield _sse_event(reply.failed(item))
                return
            for event in reply.add(item):
                yield _sse_event(event)
            if item[0] == "done":
                # The terminal event was the last one: after the final usage and, for a
                # managed model, after settlement (INV-INF-09).
                return
            while True:
                try:
                    item = await producer.next(timeout=keepalive)
                    break
                except asyncio.TimeoutError:
                    yield b": keepalive\n\n"
    finally:
        producer.abandon()
        line.emit()
