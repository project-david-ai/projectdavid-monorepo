"""Anthropic's Messages API on the route (spec 016, T076).

`POST /anthropic/v1/messages`, mounted only when the operator sets ANTHROPIC_COMPAT_ENABLED=true:
the route's completion in Anthropic's dialect, for clients that speak nothing else, such as Claude
Code (`ANTHROPIC_BASE_URL=https://<core>/anthropic`). It is the same completion as
`POST /v1/chat/completions` (INV-INF-16): the key from `x-api-key` or `Authorization: Bearer`
through the one key check (INV-IAM-10), the request checked whole into the request Chat
Completions makes, then the same catalogue, checks, slot and accounted attempt (`_begin`).
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from src.api.entities_api.routers.openai_compat_router import (
    _begin,
    _line,
    _read_body,
    _sse_event,
    _Waiting,
    authenticate,
)
from src.api.entities_api.services.anthropic_messages_service import (
    MessageReply,
    error_body,
    parse_messages_request,
)
from src.api.entities_api.services.openai_compat_service import (
    CompatError,
    client_closed,
    keepalive_seconds,
    upstream_error,
)

router = APIRouter()


def _error(error: CompatError, headers: dict, request_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=error.status,
        content=error_body(error, request_id),
        headers={**headers, **error.headers},
    )


@router.post("/messages")
async def create_message(request: Request):
    """Anthropic's Messages API: the same completion in a third dialect (INV-INF-16)."""
    line = _line("anthropic.messages")
    headers = {"X-Request-Id": line.request_id, "request-id": line.request_id}
    try:
        line.owner = await authenticate(request)
        asked = parse_messages_request(await _read_body(request))
        line.stream = asked.chat.stream
        entry, producer, first = await _begin(request, asked.chat, line, headers)
    except CompatError as exc:
        line.fail(exc)
        line.emit()
        return _error(exc, headers, line.request_id)

    reply = MessageReply(asked, entry.id)
    if asked.chat.stream:
        return StreamingResponse(
            _message_stream(producer, first, reply, line),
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
        return _error(exc, headers, line.request_id)
    except asyncio.CancelledError:
        line.fail(client_closed())
        raise
    finally:
        # However the request ends, a local call is not left to run for nobody (INV-INF-14).
        producer.abandon()
        line.emit()
    # Sent only now: after the provider's final usage and, for a managed model, settlement.
    return JSONResponse(reply.body(), headers=headers)


async def _message_stream(producer, first, reply, line):
    keepalive = keepalive_seconds()
    item = first
    try:
        for event in reply.start():
            yield _sse_event(event)
        while True:
            if item is None:
                item = upstream_error()
            if not isinstance(item, CompatError):
                try:
                    events = reply.add(item)
                except CompatError as exc:
                    item = exc
            if isinstance(item, CompatError):
                # After the stream began: one `error` event, then the stream ends without
                # `message_delta` or `message_stop`.
                line.fail(item)
                yield _sse_event(reply.failed(item))
                return
            for event in events:
                yield _sse_event(event)
            if item[0] == "done":
                # `message_stop` was the last event: after the final usage and, for a managed
                # model, after settlement (INV-INF-09).
                return
            while True:
                try:
                    item = await producer.next(timeout=keepalive)
                    break
                except asyncio.TimeoutError:
                    # Anthropic's own keepalive, which its clients read as a sign of life.
                    yield _sse_event({"type": "ping"})
    finally:
        producer.abandon()
        line.emit()
