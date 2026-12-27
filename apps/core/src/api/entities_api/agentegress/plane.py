"""The agent egress plane's tunnels (spec 017, contracts/agent-egress.md, sections 3 to 6).

Core's socket: one ``CONNECT`` head per connection names the numeric address that Core's policy
pinned, the connection's purpose, its origin, its owner's pseudonym and its Run. The plane checks
the address again under principle VI for that purpose and origin (INV-GWY-02), bounds the tunnel
per owner, per Run and in all (INV-GWY-04), connects to exactly that address and forwards bytes
both ways. It resolves no name for Core, reads nothing inside a tunnel and holds no credential
(INV-GWY-03).

SearxNG's socket: the relay in SearxNG's namespace passes the metasearch service's proxy
connections. The plane takes ``CONNECT`` to port 443 of a host on the operator's search list,
resolves the name itself under principle VI, pins one address and forwards bytes; TLS is
SearxNG's, end to end (INV-GWY-05).

One record line per tunnel, when it ends or is refused: never a path, a query, a header value
other than the head's own fields, or a body (INV-GWY-04).
"""

from __future__ import annotations

import asyncio
import collections
import ipaddress
import json
import logging
import os
import re
import socket
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

import h11

from src.api.entities_api.outbound.destinations import Unresolved, public_destination
from src.api.entities_api.outbound.record import shown_host
from src.api.entities_api.outbound.tunnel import (
    BAD_REQUEST,
    BOUND,
    ESTABLISHED,
    HEAD_LIMIT,
    NOT_PERMITTED,
    TIMEOUT,
    UNREACHABLE,
    refusal,
)
from src.api.entities_api.services.outbound_network_policy import (
    OutboundPolicyError,
    operator_address,
    origin,
    public_address,
    wire_origin,
)

from .settings import (
    CORE_SOCKET,
    PURPOSES,
    SEARCH,
    SEARCH_SOCKET,
    SEARCH_TUNNELS_PER_MINUTE,
    TUNNEL_LIMITS,
    PlaneSettings,
    TunnelLimits,
)

log = logging.getLogger("agent.egress")

#: Seconds for a whole head, and for a connection to the destination.
HEAD_SECONDS = 10.0
CONNECT_SECONDS = 10.0
READ_SIZE = 64 * 1024
MINUTE = 60.0
#: Owners whose counts per minute are kept before the stale ones are swept.
SWEEP_OWNERS = 1024

FORWARDED = "forwarded"
CUT = "cut"
PUBLIC = "public"
OPERATOR = "operator"
#: A field that a refused head did not give, and a connection outside a Run.
NONE = "-"

OWNER = re.compile(r"[0-9a-f]{64}")
RUN = re.compile(r"[A-Za-z0-9_-]{1,64}")
PORT = re.compile(r"[1-9][0-9]{0,4}")

#: The headers of Core's head: each exactly once, and no other.
CORE_HEADERS = frozenset(
    {b"host", b"gateway-purpose", b"gateway-origin", b"gateway-owner", b"gateway-run"}
)
#: Headers that would give a head a body.
BODY_HEADERS = frozenset({b"content-length", b"transfer-encoding"})

Connect = Callable[[str, int], Awaitable[tuple[Any, Any]]]
Resolve = Callable[[str], Awaitable[str]]


def parse_target(value: str) -> Optional[tuple[str, int]]:
    """A numeric address and its port, as Core's policy pinned them (``203.0.113.10:443``,
    ``[2001:db8::1]:443``), the address in its canonical form; None for anything else, a name
    included (research D2)."""
    if value.startswith("["):
        text, sep, port = value[1:].partition("]:")
        if not sep or ":" not in text:
            return None
    else:
        text, sep, port = value.rpartition(":")
        if not sep or ":" in text:
            return None
    if not PORT.fullmatch(port) or int(port) > 65535:
        return None
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return None
    if str(address) != text:
        return None
    return text, int(port)


#: A pending count waits this long after the last line before a timer writes it, so that the
#: next refusal of a burst carries it where there is one.
_COUNT_WAITS_SECONDS = 1.5


@dataclass
class _Refusals:
    """The refusals over a bound of one owner and Run on one socket."""

    written: float = float("-inf")
    pending: int = 0
    line: Optional[dict] = None
    timer: Optional[asyncio.TimerHandle] = None


@dataclass(frozen=True)
class CoreHead:
    """Core's head, well formed (section 3.1)."""

    address: str
    port: int
    purpose: str
    scheme: str
    origin: str
    host: str
    origin_port: int
    owner: str
    run: str


def parse_core_head(request: h11.Request) -> Optional[CoreHead]:
    """Core's head when it is well formed; None otherwise (``bad_request``)."""
    if request.method != b"CONNECT":
        return None
    names = [name for name, _value in request.headers]
    if len(names) != len(set(names)) or set(names) != CORE_HEADERS:
        return None
    try:
        fields = {name: value.decode("ascii") for name, value in request.headers}
        where = request.target.decode("ascii")
    except UnicodeDecodeError:
        return None
    pinned = parse_target(where)
    if pinned is None or fields[b"host"] != where:
        return None
    purpose = fields[b"gateway-purpose"]
    if purpose not in PURPOSES:
        return None
    try:
        scheme, host, port = origin(fields[b"gateway-origin"])
        written = wire_origin((scheme, host, port))
    except OutboundPolicyError:
        return None
    if written != fields[b"gateway-origin"]:
        # Only Core's own normalised form: no path, no default port left out.
        return None
    owner, run = fields[b"gateway-owner"], fields[b"gateway-run"]
    if not OWNER.fullmatch(owner) or not (run == NONE or RUN.fullmatch(run)):
        return None
    return CoreHead(
        address=pinned[0],
        port=pinned[1],
        purpose=purpose,
        scheme=scheme,
        origin=written,
        host=written.split("://", 1)[1].rsplit(":", 1)[0],
        origin_port=port,
        owner=owner,
        run=run,
    )


def address_class(head: CoreHead, settings: PlaneSettings) -> Optional[str]:
    """``public`` or ``operator`` when the head's purpose allows its address for its origin;
    None otherwise (``not_permitted``; contracts/agent-egress.md, section 3.2; INV-GWY-02).
    """
    if head.port != head.origin_port:
        return None
    if ipaddress.ip_address(head.address).is_loopback:
        return None  # the plane's own loopback holds nothing of any destination's
    if head.purpose == "mcp":
        networks = settings.networks_of(head.origin)
        if networks:
            return OPERATOR if operator_address(head.address, networks) else None
        if head.scheme != "https":
            return None
    return PUBLIC if public_address(head.address) else None


def search_name(request: h11.Request) -> tuple[Optional[str], Optional[str]]:
    """The host name of SearxNG's ``CONNECT`` to port 443, or the refusal of its head."""
    names = [name for name, _value in request.headers]
    if len(names) != len(set(names)) or BODY_HEADERS & set(names):
        return None, BAD_REQUEST
    if request.method != b"CONNECT":
        return None, NOT_PERMITTED  # a plain http:// engine asks the proxy for a URL
    try:
        where = request.target.decode("ascii")
    except UnicodeDecodeError:
        return None, BAD_REQUEST
    name, sep, port = where.rpartition(":")
    if not sep or port != "443":
        return None, NOT_PERMITTED
    return name, None


async def open_destination(address: str, port: int) -> tuple[Any, Any]:
    """A TCP connection to exactly this numeric address: no name is resolved here.

    Without Nagle's algorithm: the plane passes on each write of its client as it comes (a
    request's head, then its body), and with it the kernel would hold the second write until the
    destination acknowledges the first, which a server delays by up to 40 ms. asyncio sets
    ``TCP_NODELAY`` only on a socket made with ``IPPROTO_TCP``, so it is set here."""
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setblocking(False)
        await asyncio.get_running_loop().sock_connect(sock, (address, port))
    except BaseException:
        sock.close()
        raise
    return await asyncio.open_connection(sock=sock)


async def listen(
    directory: str,
    name: str,
    handler: Callable[[Any, Any], Awaitable[None]],
) -> asyncio.AbstractServer:
    """A Unix socket in a volume that only the plane and its one client mount."""
    # The client runs as another user: it may pass through the directory to reach the
    # socket, never list it, and nothing else mounts the volume.
    os.makedirs(directory, mode=0o711, exist_ok=True)
    os.chmod(directory, 0o711)  # nosec B103 - traversal only, see above
    path = os.path.join(directory, name)
    if os.path.lexists(path):
        os.unlink(path)
    server = await asyncio.start_unix_server(handler, path=path)
    # Connecting needs write access, and the client is not the plane's user; the socket lives
    # on a volume that only the plane and that client mount.
    os.chmod(path, 0o666)  # nosec B103 - see above
    return server


class Counts:
    """Open tunnels and tunnels per minute (INV-GWY-04). Nothing survives a restart."""

    def __init__(self, settings: PlaneSettings, clock: Callable[[], float]):
        self.bounds = settings.bounds
        self.clock = clock
        self.open = 0
        self.by_owner: collections.Counter[str] = collections.Counter()
        self.by_run: collections.Counter[str] = collections.Counter()
        self.recent: dict[str, collections.deque[float]] = {}
        self.search_open = 0
        self.search_recent: collections.deque[float] = collections.deque()

    def _fits(self, times: collections.deque[float], limit: int) -> bool:
        """Whether one more tunnel fits in the last minute; counts it when it does."""
        now = self.clock()
        while times and now - times[0] >= MINUTE:
            times.popleft()
        if len(times) >= limit:
            return False
        times.append(now)
        return True

    def _sweep(self) -> None:
        now = self.clock()
        for owner in list(self.recent):
            times = self.recent[owner]
            while times and now - times[0] >= MINUTE:
                times.popleft()
            if not times and not self.by_owner.get(owner):
                del self.recent[owner]

    def admit(self, owner: str, run: str) -> bool:
        """One more of Core's tunnels for this owner and Run, if every bound allows it."""
        bounds = self.bounds
        if self.open >= bounds.tunnels:
            return False
        if self.by_owner[owner] >= bounds.owner_tunnels:
            return False
        if run != NONE and self.by_run[run] >= bounds.run_tunnels:
            return False
        if owner not in self.recent and len(self.recent) >= SWEEP_OWNERS:
            self._sweep()
        times = self.recent.setdefault(owner, collections.deque())
        if not self._fits(times, bounds.owner_tunnels_per_minute):
            return False
        self.open += 1
        self.by_owner[owner] += 1
        if run != NONE:
            self.by_run[run] += 1
        return True

    def release(self, owner: str, run: str) -> None:
        self.open -= 1
        self.by_owner[owner] -= 1
        if self.by_owner[owner] <= 0:
            del self.by_owner[owner]
        if run != NONE:
            self.by_run[run] -= 1
            if self.by_run[run] <= 0:
                del self.by_run[run]

    def admit_search(self) -> bool:
        if self.search_open >= self.bounds.search_tunnels:
            return False
        if not self._fits(self.search_recent, SEARCH_TUNNELS_PER_MINUTE):
            return False
        self.search_open += 1
        return True

    def release_search(self) -> None:
        self.search_open -= 1


class AgentEgressPlane:
    """Core's socket and SearxNG's socket, their checks, bounds, tunnels and record."""

    def __init__(
        self,
        settings: PlaneSettings,
        *,
        clock: Callable[[], float] = time.monotonic,
        connect: Connect = open_destination,
        resolve: Resolve = public_destination,
    ):
        self.settings = settings
        self.clock = clock
        self.connect = connect
        self.resolve = resolve
        self.counts = Counts(settings, clock)
        self.servers: list[asyncio.AbstractServer] = []
        self.tasks: set[asyncio.Task] = set()
        #: Bound refusals per (socket, owner, Run): those not yet logged, and the last line.
        self.throttled: dict[tuple[str, str, str], _Refusals] = {}

    async def start(self) -> None:
        self.servers.append(
            await listen(self.settings.run_dir, CORE_SOCKET, self._serve_core)
        )
        self.servers.append(
            await listen(self.settings.search_dir, SEARCH_SOCKET, self._serve_search)
        )

    async def stop(self) -> None:
        for server in self.servers:
            server.close()
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.servers.clear()
        # what was counted and not yet written
        for state in self.throttled.values():
            if state.timer is not None:
                state.timer.cancel()
            self._flush(state)
        self.throttled.clear()

    async def _serve_core(self, reader: Any, writer: Any) -> None:
        await self._guard(self._core_tunnel(reader, writer), writer)

    async def _serve_search(self, reader: Any, writer: Any) -> None:
        await self._guard(self._search_tunnel(reader, writer), writer)

    async def _guard(self, work: Awaitable[None], writer: Any) -> None:
        task = asyncio.current_task()
        if task is not None:
            self.tasks.add(task)
        try:
            await work
        except asyncio.CancelledError:
            pass
        except Exception as error:  # one tunnel's fault ends that tunnel, nothing else
            # The kind of error only: its text may quote what a destination sent.
            log.debug(
                "An agent egress tunnel ended with an error (%s).",
                type(error).__name__,
            )
        finally:
            if task is not None:
                self.tasks.discard(task)
            writer.close()

    async def _head(self, reader: Any) -> Optional[h11.Request]:
        """One request head and its end, within ``HEAD_SECONDS`` and ``HEAD_LIMIT``; None for
        anything else. Nothing may follow the head before the plane answers it."""
        conn = h11.Connection(h11.SERVER, max_incomplete_event_size=HEAD_LIMIT)

        async def read() -> Optional[h11.Request]:
            request = None
            while True:
                event = conn.next_event()
                if event is h11.NEED_DATA:
                    conn.receive_data(await reader.read(READ_SIZE))
                    continue
                if isinstance(event, h11.Request) and request is None:
                    request = event
                    continue
                if isinstance(event, h11.EndOfMessage) and request is not None:
                    return request
                return None  # a body, a closed connection, or a second message

        try:
            request = await asyncio.wait_for(read(), HEAD_SECONDS)
        except (asyncio.TimeoutError, h11.RemoteProtocolError, ConnectionError):
            return None
        if request is not None and conn.trailing_data[0]:
            return None  # the client waits for the answer before it speaks
        return request

    async def _refuse(self, writer: Any, outcome: str) -> None:
        try:
            writer.write(refusal(outcome))
            await writer.drain()
        except (ConnectionError, OSError):
            pass

    async def _core_tunnel(self, reader: Any, writer: Any) -> None:
        started = self.clock()
        counted = {"in": 0, "out": 0}
        request = await self._head(reader)
        head = parse_core_head(request) if request is not None else None
        if head is None:
            await self._refuse(writer, BAD_REQUEST)
            self._record(CORE_SOCKET, None, NONE, BAD_REQUEST, counted, started)
            return
        kind = address_class(head, self.settings)
        if kind is None:
            await self._refuse(writer, NOT_PERMITTED)
            self._record(CORE_SOCKET, head, NONE, NOT_PERMITTED, counted, started)
            return
        if not self.counts.admit(head.owner, head.run):
            await self._refuse(writer, BOUND)
            self._record(CORE_SOCKET, head, kind, BOUND, counted, started)
            return
        # Unless the tunnel ends by itself: the plane's stop cuts it.
        outcome = CUT
        try:
            outcome = await self._tunnel(
                reader,
                writer,
                head.address,
                head.port,
                TUNNEL_LIMITS[head.purpose],
                counted,
            )
        finally:
            self.counts.release(head.owner, head.run)
            self._record(CORE_SOCKET, head, kind, outcome, counted, started)

    async def _search_tunnel(self, reader: Any, writer: Any) -> None:
        started = self.clock()
        counted = {"in": 0, "out": 0}
        request = await self._head(reader)
        name, outcome = (None, BAD_REQUEST)
        if request is not None:
            name, outcome = search_name(request)
        if outcome is None and name not in self.settings.search_hosts:
            outcome = NOT_PERMITTED
        if outcome is not None:
            await self._refuse(writer, outcome)
            self._record_search(name, NONE, outcome, counted, started)
            return
        if not self.counts.admit_search():
            await self._refuse(writer, BOUND)
            self._record_search(name, NONE, BOUND, counted, started)
            return
        # Unless the tunnel ends by itself: the plane's stop cuts it.
        kind, ended = NONE, CUT
        try:
            try:
                address = await self.resolve(name)
            except Unresolved:
                outcome = UNREACHABLE
            except OutboundPolicyError:
                outcome = NOT_PERMITTED  # an answer that is not public refuses the name
            if outcome is not None:
                ended = outcome
                await self._refuse(writer, outcome)
            else:
                kind = PUBLIC
                ended = await self._tunnel(
                    reader, writer, address, 443, TUNNEL_LIMITS[SEARCH], counted
                )
        finally:
            self.counts.release_search()
            self._record_search(name, kind, ended, counted, started)

    async def _tunnel(
        self,
        reader: Any,
        writer: Any,
        address: str,
        port: int,
        limits: TunnelLimits,
        counted: dict[str, int],
    ) -> str:
        """Connect to exactly ``address``, answer, and forward until the tunnel ends."""
        try:
            upstream = await asyncio.wait_for(
                self.connect(address, port), CONNECT_SECONDS
            )
        except asyncio.TimeoutError:
            await self._refuse(writer, TIMEOUT)
            return TIMEOUT
        except OSError:
            await self._refuse(writer, UNREACHABLE)
            return UNREACHABLE
        upstream_reader, upstream_writer = upstream
        try:
            writer.write(ESTABLISHED)
            await writer.drain()
            return await self._splice(
                reader, writer, upstream_reader, upstream_writer, limits, counted
            )
        finally:
            upstream_writer.close()

    async def _splice(
        self,
        reader: Any,
        writer: Any,
        upstream_reader: Any,
        upstream_writer: Any,
        limits: TunnelLimits,
        counted: dict[str, int],
    ) -> str:
        """Bytes both ways until both sides end (``forwarded``), or until a bound of the
        tunnel is reached (``cut``): bytes each way, its life, its idle time. A side that ends
        passes its end on; when the other side then stays idle, the plane closes it and the
        tunnel still counts as ``forwarded``: the exchange was over."""
        started = self.clock()
        last = [started]
        over = asyncio.Event()
        broken = asyncio.Event()

        async def pump(source: Any, sink: Any, key: str, limit: int) -> None:
            try:
                while True:
                    data = await source.read(READ_SIZE)
                    if not data:
                        if sink.can_write_eof():
                            sink.write_eof()
                        return
                    counted[key] += len(data)
                    if counted[key] > limit:
                        over.set()
                        return
                    last[0] = self.clock()
                    sink.write(data)
                    await sink.drain()
            except (ConnectionError, OSError):
                broken.set()

        pumps = [
            asyncio.ensure_future(
                pump(reader, upstream_writer, "out", limits.bytes_out)
            ),
            asyncio.ensure_future(pump(upstream_reader, writer, "in", limits.bytes_in)),
        ]
        signals = [
            asyncio.ensure_future(over.wait()),
            asyncio.ensure_future(broken.wait()),
        ]
        outcome = FORWARDED
        try:
            while True:
                now = self.clock()
                if now >= started + limits.lifetime:
                    outcome = CUT
                    break
                if now >= last[0] + limits.idle:
                    # A pump that is done here met its side's end (a bound or a broken side
                    # leaves the loop below at once).
                    ended = any(task.done() for task in pumps)
                    outcome = FORWARDED if ended else CUT
                    break
                deadline = min(started + limits.lifetime, last[0] + limits.idle)
                waiting = [task for task in pumps if not task.done()]
                if not waiting:
                    break
                await asyncio.wait(
                    waiting + signals,
                    timeout=deadline - now,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if over.is_set():
                    outcome = CUT
                    break
                if broken.is_set():
                    break
        finally:
            for task in pumps + signals:
                task.cancel()
            await asyncio.gather(*pumps, *signals, return_exceptions=True)
        return outcome

    def _emit(self, socket_name: str, line: dict[str, Any]) -> None:
        """Write a tunnel's line. Refusals over a bound are counted for each owner and Run,
        and each of those writes at most one line a second, with its count."""
        if line["outcome"] != BOUND:
            self._write(line, 1)
            return
        key = (socket_name, line["owner"], line["run"])
        state = self.throttled.get(key)
        if state is None:
            state = self.throttled[key] = _Refusals()
            self._later(key, state)
        state.pending += 1
        state.line = line
        if self.clock() - state.written >= 1.0:
            self._flush(state)

    def _flush(self, state: _Refusals) -> None:
        if state.pending:
            self._write(state.line, state.pending)
            state.pending, state.written = 0, self.clock()

    def _later(self, key: tuple[str, str, str], state: _Refusals) -> None:
        state.timer = asyncio.get_running_loop().call_later(
            _COUNT_WAITS_SECONDS, self._settle, key
        )

    def _settle(self, key: tuple[str, str, str]) -> None:
        """The second of a count has ended: write what is pending, or forget the counter."""
        state = self.throttled.get(key)
        if state is None:
            return
        if self.clock() - state.written >= _COUNT_WAITS_SECONDS:
            if not state.pending:
                del self.throttled[key]
                return
            self._flush(state)
        self._later(key, state)

    def _write(self, line: dict[str, Any], count: int) -> None:
        if count != 1:
            line["count"] = count
        log.info(json.dumps(line, separators=(",", ":")))

    def _record(
        self,
        socket_name: str,
        head: Optional[CoreHead],
        kind: str,
        outcome: str,
        counted: dict[str, int],
        started: float,
    ) -> None:
        self._emit(
            socket_name,
            {
                "event": "agent_egress_tunnel",
                "plane": "agent",
                "purpose": head.purpose if head else NONE,
                "owner": head.owner if head else NONE,
                "run": head.run if head else NONE,
                "host": shown_host(head.host) if head else NONE,
                "address_class": kind,
                "port": head.port if head else None,
                "outcome": outcome,
                "bytes_in": counted["in"],
                "bytes_out": counted["out"],
                "seconds": round(self.clock() - started, 3),
            },
        )

    def _record_search(
        self,
        name: Optional[str],
        kind: str,
        outcome: str,
        counted: dict[str, int],
        started: float,
    ) -> None:
        self._emit(
            SEARCH_SOCKET,
            {
                "event": "agent_egress_tunnel",
                "plane": "agent",
                "purpose": SEARCH,
                "owner": NONE,
                "run": NONE,
                "host": shown_host(name) if name else NONE,
                "address_class": kind,
                "port": 443 if name else None,
                "outcome": outcome,
                "bytes_in": counted["in"],
                "bytes_out": counted["out"],
                "seconds": round(self.clock() - started, 3),
            },
        )
