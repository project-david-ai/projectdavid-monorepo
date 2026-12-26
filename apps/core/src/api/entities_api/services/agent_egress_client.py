"""Core's side of the agent egress plane (spec 017, contracts/agent-egress.md, section 7).

Every connection of Core whose destination a tenant or a model chooses (an MCP call or discovery,
a web read and every request of its page, a favicon) leaves through the plane. The HTTP clients
keep their policy, pinning, TLS name, Host header, redirects and limits; only the connection is
made differently: their pool's network backend opens the plane's socket, sends the tunnel's head
(the pinned address, the purpose, the origin, the owner's pseudonym and the Run) and hands the
stream back once the plane answers, and TLS then starts on it with the origin's name (research D5).

Gateway mode is what happens when nothing is set. Without the plane, a connection fails as an
unreachable destination does, and Core never connects directly (research D6). Only
``AGENT_EGRESS_UNSAFE_DIRECT=true`` connects directly, and then Core says so when it starts and
for each connection. A refusal of the plane keeps today's classes and texts (research D16).

The routing reads two private attributes: the pool of an ``httpx`` transport and the network
backend of that pool. A new version of either may rename them, and every connection that a tenant
or a model directs would then be refused, as an unreachable destination is, with nobody told why.
Core therefore builds one client of each kind when it starts (``check_routing``) and says so in
its log, at start and then at most once a minute while a client is refused for it.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Mapping, Optional

import httpcore
import httpcore2
import httpx

from src.api.entities_api.outbound.tunnel import ESTABLISHED, HEAD_LIMIT, head
from src.api.entities_api.services.outbound_network_policy import (
    OutboundBoundReached,
    OutboundPolicyError,
    wire_origin,
)

log = logging.getLogger(__name__)

SOCKET_SETTING = "AGENT_EGRESS_SOCKET"
UNSAFE_SETTING = "AGENT_EGRESS_UNSAFE_DIRECT"
DEFAULT_SOCKET = "/run/agent-egress/core.sock"

#: The purposes of Core's tunnels, and the text of a refused destination for each, as Core's
#: own policy gives it today.
REFUSED_TEXT = {
    "mcp": "MCP destination is not permitted",
    "web": "Destination is not permitted",
    "favicon": "Destination is not permitted",
}
#: The one new text: a bound of the plane was reached.
TEXT_BOUND = "The outbound gateway's limits were reached."
TEXT_DIRECT = (
    "Model- and tenant-directed connections leave without the agent egress plane "
    "(AGENT_EGRESS_UNSAFE_DIRECT)"
)
#: Said when a client's pool cannot take the plane's network backend: Core reads it from
#: private attributes of httpx and httpcore, and a new version of either may rename them.
TEXT_UNROUTABLE = (
    "agent egress: an HTTP client's connection pool does not take the plane's network backend "
    "(httpx or httpcore changed), so the connections that a tenant or a model directs are refused"
)
#: The destination and owner of the clients that ``check_routing`` builds: nothing connects.
PROBE_ORIGIN = ("https", "routing-check.invalid", 443)
PROBE_OWNER = "agent-egress-routing-check"
#: Seconds between two lines that say the plane cannot be reached, or cannot be routed to.
UNREACHABLE_LOG_SECONDS = 60.0
#: A Run id as the head carries it (``run_`` and 22 letters or digits); any other goes as its
#: pseudonym, so that the plane still bounds its connections per Run.
RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

_unreachable_logged = [float("-inf")]
_unroutable_logged = [float("-inf")]
_run: ContextVar[Optional[str]] = ContextVar(
    "projectdavid_agent_egress_run", default=None
)


@contextmanager
def agent_egress_run(run_id: Optional[str]) -> Iterator[None]:
    """The Run whose tool calls open the connections made inside this block (and the tasks it
    starts): the plane bounds them per Run."""
    token = _run.set(run_id)
    try:
        yield
    finally:
        _run.reset(token)


def current_run() -> Optional[str]:
    return _run.get()


def direct_mode(environ: Mapping[str, str] = os.environ) -> bool:
    """Only the exact value ``true`` connects directly; anything else is gateway mode."""
    return (environ.get(UNSAFE_SETTING) or "").strip() == "true"


def announce_mode(environ: Mapping[str, str] = os.environ) -> None:
    """Core's line at start when the plane is off: it never passes in silence."""
    if direct_mode(environ):
        log.warning(TEXT_DIRECT)


def owner_pseudonym(owner_id: str) -> str:
    """The owner as the plane knows it and logs it: never the id itself."""
    return hashlib.sha256(owner_id.encode("utf-8")).hexdigest()


def run_field(run_id: Optional[str]) -> str:
    """The Run in a tunnel's head: its id, ``-`` outside a Run, or the pseudonym of an id that
    the head could not carry as it is."""
    if not run_id:
        return "-"
    if run_id != "-" and RUN_ID.fullmatch(run_id):
        return run_id
    return hashlib.sha256(run_id.encode("utf-8")).hexdigest()


def _socket_path(environ: Mapping[str, str]) -> Optional[str]:
    value = (environ.get(SOCKET_SETTING) or "").strip() or DEFAULT_SOCKET
    return value if value.startswith("/") else None


def _unreachable() -> None:
    now = time.monotonic()
    if now - _unreachable_logged[0] >= UNREACHABLE_LOG_SECONDS:
        _unreachable_logged[0] = now
        log.error("agent egress plane unreachable")


def _unroutable() -> None:
    now = time.monotonic()
    if now - _unroutable_logged[0] >= UNREACHABLE_LOG_SECONDS:
        _unroutable_logged[0] = now
        log.error(TEXT_UNROUTABLE)


async def _read_exactly(stream: Any, size: int, timeout: Optional[float]) -> bytes:
    data = b""
    while len(data) < size:
        chunk = await stream.read(size - len(data), timeout=timeout)
        if not chunk:
            break
        data += chunk
    return data


async def _read_rest(stream: Any, timeout: Optional[float]) -> None:
    """The rest of a refusal's head, read and dropped; the plane closes after it."""
    data = b""
    while b"\r\n\r\n" not in data and len(data) < HEAD_LIMIT:
        chunk = await stream.read(HEAD_LIMIT - len(data), timeout=timeout)
        if not chunk:
            return
        data += chunk


def _backend_class(core: Any) -> tuple[type, type]:
    """A network backend over ``core`` (``httpcore`` for httpx, ``httpcore2`` for httpx2)."""

    class AgentEgressBackend(core.AsyncNetworkBackend):
        """Every TCP connection of the pool is a tunnel of the plane, or none at all."""

        def __init__(
            self, *, purpose: str, origin: str, owner: Optional[str], run: Optional[str]
        ):
            self.purpose = purpose
            self.origin = origin
            self.owner = owner_pseudonym(owner) if owner else None
            self.run = run_field(run)
            self.inner = core.AnyIOBackend()

        async def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: Optional[float] = None,
            local_address: Optional[str] = None,
            socket_options: Any = None,
        ) -> Any:
            try:
                address = str(ipaddress.ip_address(host))
            except ValueError:
                # The pool connects to the address that Core's policy pinned, never a name.
                raise OutboundPolicyError(REFUSED_TEXT[self.purpose]) from None
            if self.owner is None:
                log.error("agent egress: a connection without an owner is refused")
                raise OutboundPolicyError(REFUSED_TEXT[self.purpose])
            path = _socket_path(os.environ)
            if path is None:
                log.error("agent egress: %s is not an absolute path", SOCKET_SETTING)
                raise core.ConnectError("The agent egress plane is not configured.")
            try:
                stream = await self.inner.connect_unix_socket(path, timeout=timeout)
            except (core.ConnectError, core.ConnectTimeout):
                _unreachable()
                raise
            try:
                await stream.write(
                    head(
                        address, port, self.purpose, self.origin, self.owner, self.run
                    ),
                    timeout=timeout,
                )
                status = await _read_exactly(stream, 12, timeout)
                rest = b""
                if status == ESTABLISHED[:12]:
                    rest = await _read_exactly(stream, len(ESTABLISHED) - 12, timeout)
                else:
                    await _read_rest(stream, timeout)
            except (core.ReadTimeout, core.WriteTimeout):
                await stream.aclose()
                raise core.ConnectTimeout(
                    "The agent egress plane did not answer."
                ) from None
            except core.NetworkError:
                await stream.aclose()
                _unreachable()
                raise core.ConnectError(
                    "The agent egress plane did not answer."
                ) from None
            except BaseException:
                await stream.aclose()
                raise
            if status == ESTABLISHED[:12] and rest == ESTABLISHED[12:]:
                return stream  # TLS starts on it with the origin's name
            await stream.aclose()
            code = status[9:12] if status.startswith(b"HTTP/1.1 ") else b""
            if code in (b"400", b"403"):
                raise OutboundPolicyError(REFUSED_TEXT[self.purpose])
            if code == b"429":
                raise OutboundBoundReached(TEXT_BOUND)
            if code == b"504":
                raise core.ConnectTimeout("The destination did not answer in time.")
            raise core.ConnectError("The destination could not be reached.")

        async def connect_unix_socket(
            self,
            path: str,
            timeout: Optional[float] = None,
            socket_options: Any = None,
        ) -> Any:
            raise core.ConnectError(
                "The agent egress plane takes TCP destinations only."
            )

        async def sleep(self, seconds: float) -> None:
            await self.inner.sleep(seconds)

    class DirectBackend(core.AsyncNetworkBackend):
        """``AGENT_EGRESS_UNSAFE_DIRECT``: direct connections, each one said in the log."""

        def __init__(self, *, purpose: str, origin: str):
            self.purpose = purpose
            self.origin = origin
            self.inner = core.AnyIOBackend()

        async def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: Optional[float] = None,
            local_address: Optional[str] = None,
            socket_options: Any = None,
        ) -> Any:
            log.warning(
                "agent egress: a %s connection to %s leaves without the plane (%s)",
                self.purpose,
                self.origin,
                UNSAFE_SETTING,
            )
            return await self.inner.connect_tcp(
                host,
                port,
                timeout=timeout,
                local_address=local_address,
                socket_options=socket_options,
            )

        async def connect_unix_socket(
            self,
            path: str,
            timeout: Optional[float] = None,
            socket_options: Any = None,
        ) -> Any:
            return await self.inner.connect_unix_socket(path, timeout=timeout)

        async def sleep(self, seconds: float) -> None:
            await self.inner.sleep(seconds)

    return AgentEgressBackend, DirectBackend


_BACKENDS = {httpcore: _backend_class(httpcore), httpcore2: _backend_class(httpcore2)}


def route(
    transport: Any,
    *,
    purpose: str,
    target: tuple[str, str, int],
    owner_id: Optional[str],
    run_id: Optional[str] = None,
) -> Any:
    """Make every connection of ``transport``'s pool a tunnel of the plane (gateway mode), or
    a direct connection with its log line (direct mode). A transport whose pool cannot take
    the backend is refused, so no client of this kind connects around the plane."""
    if purpose not in REFUSED_TEXT:
        raise ValueError("unknown purpose")
    pool = getattr(transport, "_pool", None)
    core = next(
        (core for core in _BACKENDS if type(pool) is core.AsyncConnectionPool), None
    )
    if core is None or not hasattr(pool, "_network_backend"):
        _unroutable()
        raise OutboundPolicyError(REFUSED_TEXT[purpose])
    gateway, direct = _BACKENDS[core]
    origin = wire_origin(target)
    if direct_mode():
        pool._network_backend = direct(purpose=purpose, origin=origin)
    else:
        pool._network_backend = gateway(
            purpose=purpose,
            origin=origin,
            owner=owner_id,
            run=run_id if run_id is not None else current_run(),
        )
    return transport


def httpx_transport(
    *,
    purpose: str,
    target: tuple[str, str, int],
    owner_id: Optional[str],
    run_id: Optional[str] = None,
) -> httpx.AsyncHTTPTransport:
    """An ``httpx`` transport whose every connection goes through the plane."""
    return route(
        httpx.AsyncHTTPTransport(verify=True, trust_env=False, retries=0),
        purpose=purpose,
        target=target,
        owner_id=owner_id,
        run_id=run_id,
    )


def check_routing() -> bool:
    """Core's check at start that each kind of client it builds can be routed through the plane.

    Core builds one client of each kind, as it does for a call (an ``httpx`` transport for the web
    and the favicons, an ``httpx2`` transport for MCP), and routes it; nothing connects. When a
    pool cannot take the plane's backend, ``route`` says so in the log and this returns False;
    every connection of that kind is refused until Core is updated (it never connects around the
    plane)."""
    # Imported here: the MCP transport imports this module.
    from src.api.entities_api.orchestration.mcp_outbound_transport import (
        McpOutboundTransport,
    )

    try:
        httpx_transport(purpose="web", target=PROBE_ORIGIN, owner_id=PROBE_OWNER)
        McpOutboundTransport("https://routing-check.invalid/mcp", owner_id=PROBE_OWNER)
    except OutboundPolicyError:
        return False
    return True


def backend_of(transport: Any) -> Any:
    """The network backend of ``transport``'s pool (the suite's check of INV-GWY-01)."""
    return getattr(getattr(transport, "_pool", None), "_network_backend", None)


def is_gateway_backend(backend: Any) -> bool:
    return any(type(backend) is classes[0] for classes in _BACKENDS.values())


def is_direct_backend(backend: Any) -> bool:
    return any(type(backend) is classes[1] for classes in _BACKENDS.values())
