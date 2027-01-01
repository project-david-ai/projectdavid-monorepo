"""Origin-bound HTTP transport for tenant-managed remote MCP connections.

Every connection is a tunnel of the agent egress plane (spec 017): the plane checks the pinned
address again for the origin, bounds the connections per owner and per Run, and records each.
What the server sends is bounded while it is read (specs/009-tool-integration, FR-017)."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

import httpx2

from src.api.entities_api.services.agent_egress_client import route
from src.api.entities_api.services.outbound_network_policy import (
    BOUND_TEXT,
    OutboundBoundReached,
    OutboundPolicyError,
    origin,
    resolve_mcp_destination,
)

# The most that one response of a server may hold, and the most that the tools it lists may hold
# together. A server that sends events has each of them bounded at 1 MiB by the HTTP library too.
DEFAULT_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
DEFAULT_MAX_TOOL_LIST_BYTES = 4 * 1024 * 1024
#: How long a server may take to end a session (a DELETE). Some call may be waiting for it.
GOODBYE_SECONDS = 5.0
TOO_LARGE = "The MCP server sent more than the platform accepts"
SESSION_ENDED = (
    "The MCP server no longer knows the session, and the next call opens a new one"
)


def _limit(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else default


def max_response_bytes() -> int:
    return _limit("MCP_MAX_RESPONSE_BYTES", DEFAULT_MAX_RESPONSE_BYTES)


def max_tool_list_bytes() -> int:
    return _limit("MCP_MAX_TOOL_LIST_BYTES", DEFAULT_MAX_TOOL_LIST_BYTES)


class McpResponseRefused(httpx2.StreamError):
    """A response that the platform does not read to its end."""


class McpSessionEnded(RuntimeError):
    """The server no longer knows the session of a connection, which is of no more use."""


class McpNotOpened(RuntimeError):
    """A connection that did not open, for a reason that the platform can tell."""


# The request and the reading of its response run in the context of the call that asked for them,
# not in its frames: this is how the call learns why it got nothing.
_REFUSED: ContextVar[list | None] = ContextVar("mcp_refused_responses", default=None)


@contextmanager
def refused_responses() -> Iterator[list]:
    """The reasons for which the calls made inside got no response."""
    reasons: list[str] = []
    token = _REFUSED.set(reasons)
    try:
        yield reasons
    finally:
        _REFUSED.reset(token)


@dataclass
class Reading:
    """How many bytes a server has sent in answer to some calls."""

    size: int = 0


_READING: ContextVar[Reading | None] = ContextVar("mcp_reading", default=None)


@contextmanager
def reading() -> Iterator[Reading]:
    """What the calls made inside read, also of what the MCP SDK then drops."""
    counted = Reading()
    token = _READING.set(counted)
    try:
        yield counted
    finally:
        _READING.reset(token)


def note(reason: str) -> None:
    """Give the call that is being served the reason for which it gets no response."""
    reasons = _REFUSED.get()
    if reasons is not None:
        reasons.append(reason)


class _BoundedStream(httpx2.AsyncByteStream):
    """A response body that ends in ``McpResponseRefused`` when it is past its bound."""

    def __init__(self, stream, limit: int, refusal: str = TOO_LARGE) -> None:
        self._stream = stream
        self._limit = limit
        self._refusal = refusal

    async def __aiter__(self) -> AsyncIterator[bytes]:
        read = 0
        counted = _READING.get() or Reading()
        async for chunk in self._stream:
            read += len(chunk)
            counted.size += len(chunk)
            if read > self._limit:
                note(self._refusal)
                raise McpResponseRefused(self._refusal)
            yield chunk

    async def aclose(self) -> None:
        await self._stream.aclose()


class McpOutboundTransport(httpx2.AsyncHTTPTransport):
    """Pin one authorized IP per MCP connection context, including redirects.

    Keep the SDK-facing URL unchanged. Only the HTTP transport sees the
    numeric destination. The original authority remains the Host and TLS name.
    Each registration context owns a separate pool.
    """

    def __init__(
        self,
        endpoint: str,
        *,
        resolution_timeout: float = 10.0,
        owner_id: str | None = None,
        max_bytes: int | None = None,
    ) -> None:
        self._allowed_origin = origin(endpoint)
        self._resolution_timeout = resolution_timeout
        self._pinned_address: str | None = None
        self._pin_lock = asyncio.Lock()
        self._max_response_bytes = max_bytes or max_response_bytes()
        super().__init__(verify=True, trust_env=False, retries=0)
        # The Run is the one whose tool call opens this connection context, if any.
        route(self, purpose="mcp", target=self._allowed_origin, owner_id=owner_id)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if origin(str(request.url)) != self._allowed_origin:
            raise OutboundPolicyError("MCP cross-origin request blocked")
        async with self._pin_lock:
            if self._pinned_address is None:
                self._pinned_address = await asyncio.wait_for(
                    resolve_mcp_destination(self._allowed_origin),
                    timeout=self._resolution_timeout,
                )
            address = self._pinned_address
        scheme, host, port = self._allowed_origin
        authority = f"[{host}]" if ":" in host else host
        if port != (443 if scheme == "https" else 80):
            authority = f"{authority}:{port}"
        headers = httpx2.Headers(request.headers)
        headers["Host"] = authority
        # The bytes that are bounded are the bytes that are kept: nothing is decompressed.
        headers["Accept-Encoding"] = "identity"
        pinned = httpx2.Request(
            method=request.method,
            url=request.url.copy_with(host=address),
            headers=headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": host},
        )
        goodbye = request.method == "DELETE"
        try:
            async with asyncio.timeout(GOODBYE_SECONDS if goodbye else None):
                response = await super().handle_async_request(pinned)
                if goodbye:
                    # What the server says to it changes nothing, and is not read.
                    await response.aclose()
                    response.stream = httpx2.ByteStream(b"")
        except OutboundBoundReached:
            note(BOUND_TEXT)
            raise
        if (
            response.status_code == 404
            and request.method == "POST"
            and "mcp-session-id" in request.headers
        ):
            note(SESSION_ENDED)
        encoding = response.headers.get("content-encoding", "").strip().lower()
        if encoding in ("", "identity"):
            response.stream = _BoundedStream(response.stream, self._max_response_bytes)
        else:
            del response.headers["content-encoding"]
            response.stream = _BoundedStream(
                response.stream,
                0,
                "The MCP server compressed a response that it was asked not to",
            )
        return response
