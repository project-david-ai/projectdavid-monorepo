"""The egress proxy of coding sessions (spec 016 phase 2b; contracts/egress-and-abuse.md).

It listens only on Unix sockets, so nothing outside the platform can use it as a proxy
(INV-COD-14):

- ``control.sock`` in its control directory, a volume that only the proxy and Core's API
  mount: Core opens an attempt's socket for the host list of its admission, after the
  admission's transaction, and closes it when the attempt ends (tasks T059);
- ``control.sock`` in its run directory, a volume that only the proxy and the sandbox service
  mount: the sandbox service reads the requests that were refused during each call and closes
  a session's socket when the session closes. It never opens one, so a process that escaped
  into the sandbox's container cannot choose the hosts;
- ``sessions/<id>/egress.sock`` in the run directory: one per session, mounted alone into that
  session's sandbox beside the CA's certificate (``ca.pem``). A connection on it is that
  session's, whatever the guest sends: the proxy never trusts a session name from the guest.

Each connection is a ``CONNECT`` tunnel to one listed host on port 443 (``rules.py``, step 1).
The proxy ends the guest's TLS with a certificate of the deployment's CA, checks each request
inside the tunnel (steps 2 to 4b), applies the session's bounds, resolves the name itself and
checks every answer with principle VI's policy, pinning the checked address for the session
(step 5), and forwards the request over TLS verified against public roots (step 6). A host that
Core marked as one of the operator's private origins, and that the proxy's own setting lists too,
is resolved with that origin's networks instead, and its certificate may also come from the
operator's own CA (tasks T058, ``private.py``). A redirect goes back to the client, whose next
request is checked from the start. Each request it decides is one log line, without a path, a
query, a header value or a body (INV-COD-17).

With a cache of the operator's size (tasks T083, ``cache.py``), a download that one owner's
session made anonymously and whose host made it fit to keep is answered, while it is fresh, to the
same owner's later sessions without asking the host again: after the same checks, within the
same bounds, and logged as ``cached`` (INV-COD-31).
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import os
import re
import secrets
import shutil
import ssl
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

import h11

from src.api.entities_api.outbound.destinations import (
    Unresolved,
    private_destination,
    public_destination,
    upstream_context,
)
from src.api.entities_api.outbound.hosts import HostList, exact_name, operator_entry
from src.api.entities_api.outbound.private import IPNetwork, PrivateOrigins
from src.api.entities_api.outbound.record import shown_host, shown_method

from . import go_modules
from .ca import EgressCA
from .cache import Capture, EgressCache, Hit, request_key
from .credentials import MAX_DECLARED, SessionCredential, session_credential
from .rules import (
    ANSWERS,
    BUDGET,
    MAX_POST_BYTES,
    NOT_ALLOWED,
    NOT_DOWNLOAD,
    NOT_PASSED_ON,
    NOT_PERMITTED,
    REASONS,
    RELAYED,
    TOO_MANY,
    UNREACHABLE,
    as_sent,
    discovery,
    fact_line,
    less_query,
    negotiation,
    offers,
    origin_form,
    request_refusal,
    target_host,
    tunnel_refusal,
    upstream_headers,
    withheld,
)
from .settings import EgressBounds

log = logging.getLogger("coding.egress")

CONTROL_SOCKET = "control.sock"
SESSIONS = "sessions"
SESSION_SOCKET = "egress.sock"
CA_FILE = "ca.pem"
SESSION_ID = re.compile(r"[0-9a-f]{32}")
OWNER_HASH = re.compile(r"[0-9a-f]{64}")
#: Core's key of an attempt's socket (a digest of the Run and a digest of the attempt), and
#: the part that names the Run.
ATTEMPT_KEY = re.compile(r"[0-9a-f]{32}:[0-9a-f]{32}")
RUN_PREFIX = re.compile(r"[0-9a-f]{32}:")
#: What the sandbox service may ask on its control socket: never ``open``.
SANDBOX_OPS = frozenset({"status", "take", "close"})

HEAD_LIMIT = 64 * 1024
READ_SIZE = 64 * 1024
CONTROL_LIMIT = 1024 * 1024
#: Seconds for a tunnel's first line, the guest's TLS handshake, a keep-alive gap between two
#: requests and the upstream's connection with its handshake (a name's resolution has its own,
#: in the shared core's ``destinations.py``).
HEAD_SECONDS = 30
HANDSHAKE_SECONDS = 30
IDLE_SECONDS = 120
CONNECT_SECONDS = 30
CONTROL_SECONDS = 10
#: The reason phrases of the proxy's own answers (section 7).
REASON_PHRASES = {
    403: b"Forbidden",
    429: b"Too Many Requests",
    502: b"Bad Gateway",
}
#: The most distinct (host, reason) pairs of refusals kept between two calls of a session.
MAX_PENDING = 64
#: The most repositories that a session remembers as offered by their hosts. The oldest goes
#: first: a git client asks again at the start of every fetch.
MAX_OFFERED = 256
#: The most modules, each with its version, that a session remembers as given by Go's mirror. The
#: oldest goes first: ``go`` asks for a module's sums as soon as it has the module.
MAX_HELD = 1024

# Never handed to the guest: hop-by-hop headers and cookies. The framing headers stay: they
# tell the guest's side how the body that follows is delimited.
RESPONSE_DROPPED = frozenset(
    {
        "alt-svc",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-connection",
        "set-cookie",
        "set-cookie2",
        "te",
        "trailer",
        "upgrade",
    }
)

Resolver = Callable[[str], Awaitable[str]]
PrivateResolver = Callable[[str, tuple[IPNetwork, ...]], Awaitable[str]]


class _Cut(Exception):
    """A request ended early: it passed a bound while it ran (section 4) or its host could not
    be reached. The tunnel is closed."""

    def __init__(self, outcome: str, status: int = 0):
        super().__init__(outcome)
        self.outcome = outcome
        self.status = status


@dataclass
class Session:
    session_id: str
    owner: str
    hosts: HostList
    directory: str
    #: Core's key of the attempt that the socket was opened for, and the list as Core gave it.
    key: str = ""
    listed: tuple = ()
    #: The hosts that Core marked as the operator's private origins, as Core gave them, and those
    #: of them that the proxy's own setting lists too: only these are resolved with an origin's
    #: networks (T058).
    marked: tuple = ()
    private: frozenset = frozenset()
    #: The owner's credentials for hosts of the list, as Core handed them (tasks T047): the
    #: header that the proxy adds to the requests for each host, held in memory for the
    #: session's life and never shown, logged or written.
    credentials: dict = field(default_factory=dict, repr=False)
    server: Any = None
    tasks: set = field(default_factory=set)
    window: collections.deque = field(default_factory=collections.deque)
    requests: int = 0
    refused: int = 0
    bytes_in: int = 0
    bytes_out: int = 0
    pins: dict = field(default_factory=dict)
    pin_locks: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    pending_total: int = 0
    #: The repositories, host and path, that a host of the list offered this session for a git
    #: fetch, the one asked about last at the end: only to these does a request with a body go.
    offered: collections.OrderedDict = field(default_factory=collections.OrderedDict)
    #: The modules, with their versions, that Go's mirror gave this session: for these it may ask
    #: the checksum database, whatever host they come from (INV-COD-60).
    held: collections.OrderedDict = field(default_factory=collections.OrderedDict)
    closed: bool = False
    #: The owner's account is being erased: no download of the session's is kept any more.
    forgotten: bool = False
    #: When the last refusal over the request bound was logged, and how many are unlogged.
    throttled_logged_at: float = 0.0
    throttled_unlogged: int = 0

    def note_offer(self, repository: str) -> None:
        self.offered[repository] = None
        self.offered.move_to_end(repository)
        while len(self.offered) > MAX_OFFERED:
            self.offered.popitem(last=False)

    def note_held(self, module: str) -> None:
        self.held[module] = None
        self.held.move_to_end(module)
        while len(self.held) > MAX_HELD:
            self.held.popitem(last=False)

    def totals(self) -> dict[str, int]:
        return {
            "requests": self.requests,
            "refused": self.refused,
            "bytes_in": self.bytes_in,
            "bytes_out": self.bytes_out,
        }


class EgressProxy:
    def __init__(
        self,
        *,
        run_dir: str,
        control_dir: str,
        bounds: EgressBounds,
        ca: EgressCA,
        resolve: Optional[Resolver] = None,
        upstream: Optional[ssl.SSLContext] = None,
        upstream_port: int = 443,
        clock: Callable[[], float] = time.monotonic,
        private: PrivateOrigins = PrivateOrigins(),
        resolve_private: Optional[PrivateResolver] = None,
        private_upstream: Optional[ssl.SSLContext] = None,
        cache: Optional[EgressCache] = None,
    ):
        self.run_dir = run_dir
        self.control_dir = control_dir
        self.bounds = bounds
        self.ca = ca
        self.resolve = resolve or public_destination
        self.upstream = upstream or upstream_context()
        #: The operator's private origins (its own setting), how their names are resolved, and
        #: the TLS context for them: public roots, and the operator's CA when it gave one.
        self.private = private
        self.resolve_private = resolve_private or private_destination
        self.private_upstream = private_upstream or self.upstream
        #: The cache of anonymous downloads, one owner's answers for that owner's sessions only
        #: (T083); none when the operator left it off.
        self.cache = cache
        #: Always 443 in a deployment (the tunnel's port, section 3); a test's server may differ.
        self.upstream_port = upstream_port
        self.clock = clock
        self.sessions: dict[str, Session] = {}
        self.control_server: Any = None
        self.core_server: Any = None

    # -- the run directory and the control socket ---------------------------------------------

    @property
    def sessions_dir(self) -> str:
        return os.path.join(self.run_dir, SESSIONS)

    async def start(self) -> None:
        """Clear what an earlier run left (its sessions' network ended with it) and listen."""
        # The volume is mounted by the proxy and, read-only, by the sandbox service, which runs
        # as another user: it may pass through the run directory and the sessions' directory to
        # reach a socket, never list them, and nothing else mounts the volume.
        os.makedirs(self.run_dir, mode=0o711, exist_ok=True)
        os.chmod(self.run_dir, 0o711)  # nosec B103 - traversal only, see above
        if os.path.lexists(self.sessions_dir):
            shutil.rmtree(self.sessions_dir, ignore_errors=True)
        os.mkdir(self.sessions_dir, 0o711)
        os.chmod(self.sessions_dir, 0o711)  # nosec B103 - traversal only, see above
        path = os.path.join(self.run_dir, CONTROL_SOCKET)
        if os.path.lexists(path):
            os.unlink(path)
        self.control_server = await asyncio.start_unix_server(
            self._control, path=path, limit=CONTROL_LIMIT
        )
        # Connecting needs write access: the sandbox service's user is not the proxy's.
        os.chmod(
            path, 0o666
        )  # nosec B103 - a socket on a volume that only two services mount
        # Core's control socket, in a volume that only Core's API and the proxy mount: the only
        # place where a session's socket is opened (T059).
        os.makedirs(self.control_dir, mode=0o711, exist_ok=True)
        core_path = os.path.join(self.control_dir, CONTROL_SOCKET)
        if os.path.lexists(core_path):
            os.unlink(core_path)
        self.core_server = await asyncio.start_unix_server(
            self._core_control, path=core_path, limit=CONTROL_LIMIT
        )
        # Connecting needs write access, and Core's API runs as another user.
        os.chmod(
            core_path, 0o666
        )  # nosec B103 - a socket on a volume that only Core's API and the proxy mount

    async def stop(self) -> None:
        for session_id in list(self.sessions):
            await self.close_session(session_id)
        for server in (self.control_server, self.core_server):
            if server is not None:
                server.close()
                await server.wait_closed()
        self.control_server = self.core_server = None
        for directory in (self.run_dir, self.control_dir):
            path = os.path.join(directory, CONTROL_SOCKET)
            if os.path.lexists(path):
                os.unlink(path)

    async def _control(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """The sandbox service's control socket."""
        await self._serve_control(reader, writer, self.command)

    async def _core_control(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Core's control socket."""
        await self._serve_control(reader, writer, self.core_command)

    async def _serve_control(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    ) -> None:
        """One request per connection, one JSON line each way."""
        try:
            line = await asyncio.wait_for(reader.readline(), CONTROL_SECONDS)
            request = json.loads(line)
            answer = await handler(request if isinstance(request, dict) else {})
        except (
            ValueError,
            asyncio.TimeoutError,
            ConnectionError,
            asyncio.LimitOverrunError,
        ):
            answer = {"ok": False, "error": "request"}
        try:
            writer.write((json.dumps(answer, separators=(",", ":")) + "\n").encode())
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()

    async def command(self, request: dict[str, Any]) -> dict[str, Any]:
        """The sandbox service's requests: it reads a session's refusals and closes its
        socket, never opens one (T059)."""
        op = request.get("op")
        if op not in SANDBOX_OPS:
            return {"ok": False, "error": "op"}
        if op == "status":
            return {"ok": True, "sessions": len(self.sessions)}
        session_id = request.get("session")
        if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
            return {"ok": False, "error": "session"}
        session = self.sessions.get(session_id)
        if session is None:
            return {"ok": False, "error": "unknown"}
        if op == "take":
            pending = [
                (host, code, count) for (host, code), count in session.pending.items()
            ]
            fact, hosts = fact_line(pending, session.pending_total)
            session.pending, session.pending_total = {}, 0
            return {
                "ok": True,
                "fact": fact,
                "refused_hosts": hosts,
                **session.totals(),
            }
        if op == "close":
            totals = await self.close_session(session_id)
            return {"ok": True, **(totals or {})}
        return {"ok": False, "error": "op"}

    async def core_command(self, request: dict[str, Any]) -> dict[str, Any]:
        """Core's requests: an attempt's socket for the host list of its admission, opened or
        kept, and the sockets of an attempt or a Run closed when they end (T059)."""
        op = request.get("op")
        if op == "status":
            return {"ok": True, "sessions": len(self.sessions)}
        if op == "open":
            key, owner, hosts, private = (
                request.get("key"),
                request.get("owner"),
                request.get("hosts"),
                request.get("private", []),
            )
            if not isinstance(key, str) or not ATTEMPT_KEY.fullmatch(key):
                return {"ok": False, "error": "key"}
            if not isinstance(owner, str) or not OWNER_HASH.fullmatch(owner):
                return {"ok": False, "error": "owner"}
            if (
                not isinstance(hosts, list)
                or not hosts
                or len(hosts) > 2048
                or not all(operator_entry(host) for host in hosts)
            ):
                return {"ok": False, "error": "hosts"}
            # The operator's private origins on the list, as Core marked them: exact names of
            # the list, never a name that the list does not hold.
            if (
                not isinstance(private, list)
                or len(set(map(str, private))) != len(private)
                or not all(exact_name(host) and host in hosts for host in private)
            ):
                return {"ok": False, "error": "private"}
            # The owner's credentials for hosts of the list, each checked again (T047).
            held = self._held(request.get("credentials", []), hosts)
            if held is None:
                return {"ok": False, "error": "credentials"}
            for session in self._of_key(key):
                if (
                    session.owner == owner
                    and session.listed == tuple(hosts)
                    and session.marked == tuple(private)
                ):
                    # The attempt's socket for the same list: kept, with the credentials of
                    # this call (a replaced one is in effect, a deleted one is gone).
                    session.credentials = held
                    return {"ok": True, "session": session.session_id}
            # Another list, or none yet: the attempt's older socket closes first.
            for session in self._of_key(key):
                await self.close_session(session.session_id)
            session_id = secrets.token_hex(16)
            try:
                await self.open_session(
                    session_id, owner, hosts, key=key, private=private, credentials=held
                )
            except OSError:
                log.error("A coding session's egress socket could not be made.")
                return {"ok": False, "error": "socket"}
            return {"ok": True, "session": session_id}
        if op == "forget":
            return self._forget(request.get("owner"), request.get("host"))
        if op == "close_key":
            key = request.get("key")
            if not isinstance(key, str) or not ATTEMPT_KEY.fullmatch(key):
                return {"ok": False, "error": "key"}
            closed = self._of_key(key)
        elif op == "close_prefix":
            prefix = request.get("prefix")
            if not isinstance(prefix, str) or not RUN_PREFIX.fullmatch(prefix):
                return {"ok": False, "error": "prefix"}
            closed = [s for s in self.sessions.values() if s.key.startswith(prefix)]
        else:
            return {"ok": False, "error": "op"}
        for session in closed:
            await self.close_session(session.session_id)
        return {"ok": True, "closed": len(closed)}

    def _of_key(self, key: str) -> list[Session]:
        return [session for session in self.sessions.values() if session.key == key]

    @staticmethod
    def _held(entries: Any, hosts: list[str]) -> Optional[dict[str, SessionCredential]]:
        """Core's credentials for a session's list, each checked again: at most
        ``MAX_DECLARED``, each for an exact name of the list, none twice. None when any of them
        is not valid (INV-COD-30)."""
        if not isinstance(entries, list) or len(entries) > MAX_DECLARED:
            return None
        names = HostList.of(hosts)
        held: dict[str, SessionCredential] = {}
        for entry in entries:
            credential = session_credential(entry)
            if (
                credential is None
                or credential.host in held
                or credential.host not in names
            ):
                return None
            held[credential.host] = credential
        return held

    def _forget(self, owner: Any, host: Any) -> dict[str, Any]:
        """The credential for ``host`` (or every credential) of an owner's sessions is dropped
        at once: its owner deleted, replaced or erased it. An erased owner's kept downloads go
        with them, and the owner's sessions, which Core cancels next, keep no other."""
        if not isinstance(owner, str) or not OWNER_HASH.fullmatch(owner):
            return {"ok": False, "error": "owner"}
        if host is not None and not exact_name(host):
            return {"ok": False, "error": "host"}
        dropped = 0
        for session in self.sessions.values():
            if session.owner != owner:
                continue
            kept = {
                name: credential
                for name, credential in session.credentials.items()
                if host is not None and name != host
            }
            dropped += len(session.credentials) - len(kept)
            session.credentials = kept
            session.forgotten = session.forgotten or host is None
        if host is None and self.cache is not None:
            self.cache.forget(owner)  # T083, INV-COD-31
        return {"ok": True, "dropped": dropped}

    # -- sessions ------------------------------------------------------------------------------

    async def open_session(
        self,
        session_id: str,
        owner: str,
        hosts: list[str],
        *,
        key: str = "",
        private: list[str] | tuple[str, ...] = (),
        credentials: Optional[dict[str, SessionCredential]] = None,
    ) -> Session:
        directory = os.path.join(self.sessions_dir, session_id)
        # Mounted alone into the session's sandbox, read-only: the runtime's user lists it and
        # reads the CA's certificate; only the proxy writes it.
        os.mkdir(directory, 0o755)
        os.chmod(directory, 0o755)  # nosec B103 - read-only for others, see above
        session = Session(
            session_id,
            owner,
            HostList.of(hosts),
            directory,
            key=key,
            listed=tuple(hosts),
            marked=tuple(private),
            # Core's marks, and only those that this proxy's own setting lists as well.
            private=frozenset(private) & self.private.hosts,
            credentials=dict(credentials or {}),
        )
        try:
            certificate = os.path.join(directory, CA_FILE)
            descriptor = os.open(
                certificate, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644
            )
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(self.ca.cert_pem)
            os.chmod(certificate, 0o644)
            path = os.path.join(directory, SESSION_SOCKET)
            session.server = await asyncio.start_unix_server(
                lambda r, w: self._accept(session, r, w), path=path, limit=HEAD_LIMIT
            )
            # The guest connects through the runtime, whose user is not the proxy's.
            os.chmod(
                path, 0o666
            )  # nosec B103 - reachable only from this session's mount
        except BaseException:
            if session.server is not None:
                session.server.close()
            shutil.rmtree(directory, ignore_errors=True)
            raise
        self.sessions[session_id] = session
        log.info(
            json.dumps(
                {
                    "event": "coding_egress_session_opened",
                    "session": session_id,
                    "owner": owner,
                    "hosts": len(session.hosts.names) + len(session.hosts.suffixes),
                }
            )
        )
        return session

    async def close_session(self, session_id: str) -> Optional[dict[str, int]]:
        """The session's network ends at once: its socket, its tunnels and its directory."""
        session = self.sessions.pop(session_id, None)
        if session is None:
            return None
        session.closed = True
        if session.server is not None:
            session.server.close()
        for task in list(session.tasks):
            task.cancel()
        if session.tasks:
            await asyncio.wait(list(session.tasks), timeout=5)
        shutil.rmtree(session.directory, ignore_errors=True)
        log.info(
            json.dumps(
                {
                    "event": "coding_egress_session_closed",
                    "session": session_id,
                    "owner": session.owner,
                    **session.totals(),
                }
            )
        )
        return session.totals()

    # -- bounds and record ---------------------------------------------------------------------

    def _rate(self, session: Session) -> Optional[str]:
        """The request bound (section 4), checked first: every request that the proxy answers
        counts, a tunnel's ``CONNECT`` and a refused request too, so that a guest that repeats a
        refused request slows itself down and the log with it."""
        now = self.clock()
        window = session.window
        while window and now - window[0] >= 60:
            window.popleft()
        if len(window) >= self.bounds.requests_per_minute:
            return TOO_MANY
        window.append(now)
        return None

    def _budget(self, session: Session) -> Optional[str]:
        """The session's bytes each way (section 4), checked before a request is forwarded."""
        bounds = self.bounds
        if session.bytes_in >= bounds.bytes_in or session.bytes_out >= bounds.bytes_out:
            return BUDGET
        return None

    def _record(
        self,
        session: Session,
        host: str,
        method: str,
        status: int,
        outcome: str,
        bytes_in: int,
        bytes_out: int,
        started: float,
        credential: bool = False,
    ) -> None:
        """One log line per request, and the session's counts (INV-COD-17). ``credential`` is
        true for a request that carried the owner's credential: the line says so, never what it
        was (INV-COD-30)."""
        session.requests += 1
        shown = shown_host(host)
        if outcome in REASONS:
            session.refused += 1
            session.pending_total += 1
            key = (shown, outcome)
            if key in session.pending or len(session.pending) < MAX_PENDING:
                session.pending[key] = session.pending.get(key, 0) + 1
        if outcome == TOO_MANY:
            # Over the request bound, the log keeps one line a second with the count.
            now = self.clock()
            session.throttled_unlogged += 1
            if now - session.throttled_logged_at < 1.0:
                return
            count, session.throttled_unlogged = session.throttled_unlogged, 0
            session.throttled_logged_at = now
        else:
            count = 1
        line = {
            "event": "coding_egress_request",
            "session": session.session_id,
            "owner": session.owner,
            "host": shown,
            "method": shown_method(method),
            "status": status,
            "outcome": outcome,
            "bytes_in": bytes_in,
            "bytes_out": bytes_out,
            "duration_ms": int((self.clock() - started) * 1000),
        }
        if count != 1:
            line["count"] = count
        if credential:
            line["credential"] = True
        log.info(json.dumps(line, separators=(",", ":")))

    # -- a tunnel --------------------------------------------------------------------------------

    async def _accept(
        self,
        session: Session,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        task = asyncio.current_task()
        session.tasks.add(task)
        try:
            if not session.closed:
                await self._tunnel(session, reader, writer)
        except asyncio.CancelledError:
            pass
        except Exception as error:  # a guest's fault ends its tunnel, nothing else
            # The kind of error only: its text may quote what the guest sent (INV-COD-17).
            log.debug(
                "A coding session's tunnel ended with an error (%s).",
                type(error).__name__,
            )
        finally:
            session.tasks.discard(task)
            writer.close()

    @staticmethod
    async def _event(
        conn: h11.Connection, reader: asyncio.StreamReader, seconds: float
    ) -> Any:
        while True:
            event = conn.next_event()
            if event is h11.NEED_DATA:
                data = await asyncio.wait_for(reader.read(READ_SIZE), seconds)
                conn.receive_data(data)
                continue
            return event

    async def _answer(
        self,
        conn: h11.Connection,
        writer: asyncio.StreamWriter,
        code: str,
        *,
        head: bool = False,
    ) -> int:
        """A refusal with its fixed text; the tunnel closes after it."""
        status, text = ANSWERS[code]
        body = (text + "\n").encode("utf-8")
        headers = [
            ("content-type", "text/plain; charset=utf-8"),
            ("content-length", str(len(body))),
            ("connection", "close"),
        ]
        try:
            writer.write(
                conn.send(
                    h11.Response(
                        status_code=status,
                        headers=headers,
                        reason=REASON_PHRASES.get(status, b""),
                    )
                )
            )
            if not head:
                writer.write(conn.send(h11.Data(data=body)))
            writer.write(conn.send(h11.EndOfMessage()))
            await writer.drain()
        except (h11.LocalProtocolError, ConnectionError, ssl.SSLError):
            pass
        return status

    async def _tunnel(
        self,
        session: Session,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        started = self.clock()
        conn = h11.Connection(h11.SERVER, max_incomplete_event_size=HEAD_LIMIT)
        try:
            event = await self._event(conn, reader, HEAD_SECONDS)
        except (asyncio.TimeoutError, h11.RemoteProtocolError, ConnectionError):
            return
        if not isinstance(event, h11.Request):
            return
        method = event.method.decode("ascii", "replace").upper()
        target = event.target.decode("ascii", "replace")
        host = target_host(method, target)
        code = self._rate(session)
        # 1. The list, before anything is resolved (INV-COD-15).
        if code is None:
            code = tunnel_refusal(method, target, session.hosts)
        if code is None and len(session.tasks) > self.bounds.max_connections:
            code = TOO_MANY
        if code is None:
            code = self._budget(session)
        if code is not None:
            status = await self._answer(conn, writer, code)
            self._record(session, host, method, status, code, 0, 0, started)
            return
        try:
            while not isinstance(event, h11.EndOfMessage):
                event = await self._event(conn, reader, HEAD_SECONDS)
            writer.write(
                conn.send(
                    h11.Response(
                        status_code=200, headers=[], reason=b"Connection Established"
                    )
                )
            )
            await writer.drain()
        except (asyncio.TimeoutError, h11.ProtocolError, ConnectionError):
            return
        if conn.our_state is not h11.SWITCHED_PROTOCOL or conn.trailing_data[0]:
            return  # the guest must wait for the tunnel before it speaks TLS
        # 2. The guest's TLS ends here, with a certificate for the tunnel's name.
        try:
            await writer.start_tls(
                self.ca.server_context(host), ssl_handshake_timeout=HANDSHAKE_SECONDS
            )
        except (ssl.SSLError, ConnectionError, asyncio.TimeoutError, OSError):
            return
        await self._requests(session, host, reader, writer)

    async def _requests(
        self,
        session: Session,
        host: str,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        conn = h11.Connection(h11.SERVER, max_incomplete_event_size=HEAD_LIMIT)
        upstream: dict[str, Any] = {}
        try:
            while not session.closed:
                try:
                    event = await self._event(conn, reader, IDLE_SECONDS)
                except h11.RemoteProtocolError:
                    # Not a request as HTTP/1.1 reads it (two Host headers, a bad header line):
                    # refused in fixed words like any request that is not allowed.
                    started = self.clock()
                    code = self._rate(session) or NOT_ALLOWED
                    status = await self._answer(conn, writer, code)
                    self._record(session, host, "", status, code, 0, 0, started)
                    return
                except (asyncio.TimeoutError, ConnectionError, ssl.SSLError):
                    return
                if not isinstance(event, h11.Request):
                    return
                if not await self._exchange(
                    session, host, conn, reader, writer, event, upstream
                ):
                    return
                if conn.our_state is h11.DONE and conn.their_state is h11.DONE:
                    conn.start_next_cycle()
                else:
                    return
        finally:
            await self._drop_upstream(upstream)

    async def _exchange(
        self,
        session: Session,
        host: str,
        conn: h11.Connection,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        event: h11.Request,
        upstream: dict[str, Any],
    ) -> bool:
        """One request inside the tunnel. True when the tunnel may carry another one."""
        started = self.clock()
        method = event.method.decode("ascii", "replace").upper()
        target = event.target.decode("ascii", "replace")
        headers = [
            (name.decode("ascii", "replace").lower(), value.decode("latin-1"))
            for name, value in event.headers
        ]
        has_body = any(name == "transfer-encoding" for name, _ in headers) or any(
            name == "content-length" and value.strip() not in ("", "0")
            for name, value in headers
        )
        head = method == "HEAD"
        # The one form of the target that the rules read and the host is sent.
        path = origin_form(target, host)
        if path is not None:
            path = as_sent(host, path)
        # The repository that git asks about here, before a fetch from it.
        asked = discovery(method, path) if path is not None else None
        code = self._rate(session)
        # 2 to 4: the request itself (INV-COD-16).
        if code is None:
            code = request_refusal(
                method,
                path,
                headers,
                host,
                has_body=has_body,
                offered=session.offered,
            )
        # 4b. A host that fetches for whoever asks it is asked for what it holds (INV-COD-60).
        module = None
        if code is None:
            module = go_modules.module_version(host, path)
            if go_modules.asks_for_sums(host, path):
                code = NOT_PASSED_ON
            elif not go_modules.within(host, path, session.hosts, session.held):
                code = RELAYED
        if code is None:
            path = less_query(host, path)
            code = self._budget(session)
        body = b""
        if code is None and method == "POST":
            body, code = await self._read_body(conn, reader, writer)
            if code is None and not negotiation(headers, body):
                code = NOT_DOWNLOAD
        elif code is None:
            code = await self._end_of_request(conn, reader)
        key = None
        if (
            code is None
            and self.cache is not None
            and asked is None
            and host not in session.credentials
            and host not in session.private
        ):
            # T083: an anonymous download of this owner's that is still fresh is answered here,
            # after every check above and without resolving the name (INV-COD-31).
            key = request_key(session.owner, host, method, path, headers)
            hit = self.cache.get(key) if key is not None else None
            if hit is not None:
                if module is not None:
                    session.note_held(module)
                return await self._serve_cached(
                    session, host, conn, writer, hit, started
                )
        if code is None:
            # 5. Principle VI on every address of the name, pinned for the session.
            try:
                address = await self._pin(session, host)
            except Unresolved:
                # A passing resolver failure is no refusal: the guest is told that the host
                # cannot be reached (502, which clients such as pip retry); nothing is pinned.
                code = UNREACHABLE
            except Exception:
                code = NOT_PERMITTED
        if code is not None:
            status = await self._answer(conn, writer, code, head=head)
            self._record(session, host, method, status, code, 0, 0, started)
            return False
        # Read once: a head may hold thousands of headers, and every session waits meanwhile.
        dropped = _connection_tokens(headers)
        forwarded = upstream_headers(
            headers, dropped, fetch=method == "POST", tunnel_host=host
        )
        forwarded.insert(0, ("host", host))
        credential = session.credentials.get(host)
        if credential is not None:
            # The owner's credential for this tunnel's own host and no other (INV-COD-30), added
            # after every check above: a header of the guest's with the same name goes.
            forwarded = [
                (name, value) for name, value in forwarded if name != credential.name
            ]
            forwarded.append((credential.name, credential.value))
        if method == "POST":
            forwarded.append(("content-length", str(len(body))))
        counted = {"in": 0, "out": 0, "sent": 0}
        # A credential that arrived while the name was resolved: the answer is not anonymous.
        capture = (
            self.cache.begin(key) if key is not None and credential is None else None
        )

        def carried() -> bool:
            """Whether the request was written to the host with the owner's credential."""
            return credential is not None and counted["sent"] > 0

        status = 0
        try:
            async with asyncio.timeout(self.bounds.request_seconds):
                status = await self._forward(
                    session,
                    host,
                    address,
                    conn,
                    writer,
                    upstream,
                    h11.Request(method=method, target=path, headers=forwarded),
                    body,
                    counted,
                    capture,
                    host + asked if asked is not None else None,
                    module,
                )
        except _Cut as cut:
            self._record(
                session,
                host,
                method,
                cut.status or status,
                cut.outcome,
                counted["in"],
                counted["out"],
                started,
                carried(),
            )
            return False
        except TimeoutError:
            self._record(
                session,
                host,
                method,
                status,
                "time",
                counted["in"],
                counted["out"],
                started,
                carried(),
            )
            return False
        except (ConnectionError, ssl.SSLError, h11.ProtocolError, OSError):
            self._record(
                session,
                host,
                method,
                status,
                "aborted",
                counted["in"],
                counted["out"],
                started,
                carried(),
            )
            return False
        finally:
            if capture is not None:
                capture.close()
        self._record(
            session,
            host,
            method,
            status,
            "forwarded",
            counted["in"],
            counted["out"],
            started,
            carried(),
        )
        return True

    async def _serve_cached(
        self,
        session: Session,
        host: str,
        conn: h11.Connection,
        writer: asyncio.StreamWriter,
        hit: Hit,
        started: float,
    ) -> bool:
        """An answer kept for this owner and still fresh (T083, INV-COD-31). It counts against
        the session's bytes as the download did, and is refused as the download would be once
        they are spent; its line says ``cached``."""
        if session.bytes_in + len(hit.body) > self.bounds.bytes_in:
            status = await self._answer(conn, writer, BUDGET)
            self._record(session, host, "GET", status, BUDGET, 0, 0, started)
            return False
        headers = [*hit.headers, ("content-length", str(len(hit.body)))]
        data = (
            conn.send(h11.Response(status_code=200, headers=headers))
            + conn.send(h11.Data(data=hit.body))
            + conn.send(h11.EndOfMessage())
        )
        session.bytes_in += len(data)
        try:
            writer.write(data)
            await writer.drain()
        except (ConnectionError, ssl.SSLError):
            self._record(session, host, "GET", 200, "aborted", len(data), 0, started)
            return False
        self._record(session, host, "GET", 200, "cached", len(data), 0, started)
        return True

    async def _end_of_request(
        self, conn: h11.Connection, reader: asyncio.StreamReader
    ) -> Optional[str]:
        """The end of a download's request, which has no body. Reading it lets the tunnel carry
        the guest's next request, as a client that keeps its connections expects."""
        try:
            event = await self._event(conn, reader, HEAD_SECONDS)
        except (asyncio.TimeoutError, h11.RemoteProtocolError, ConnectionError):
            return NOT_DOWNLOAD
        return None if isinstance(event, h11.EndOfMessage) else NOT_DOWNLOAD

    async def _read_body(
        self,
        conn: h11.Connection,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> tuple[bytes, Optional[str]]:
        """The body of a git fetch, at most 1 MiB, read before anything is sent."""
        if conn.they_are_waiting_for_100_continue:
            writer.write(
                conn.send(h11.InformationalResponse(status_code=100, headers=[]))
            )
            await writer.drain()
        chunks: list[bytes] = []
        size = 0
        try:
            while True:
                event = await self._event(conn, reader, HEAD_SECONDS)
                if isinstance(event, h11.Data):
                    size += len(event.data)
                    if size > MAX_POST_BYTES:
                        return b"", NOT_DOWNLOAD
                    chunks.append(bytes(event.data))
                elif isinstance(event, h11.EndOfMessage):
                    return b"".join(chunks), None
                else:
                    return b"", NOT_DOWNLOAD
        except (asyncio.TimeoutError, h11.RemoteProtocolError, ConnectionError):
            return b"", NOT_DOWNLOAD

    async def _pin(self, session: Session, host: str) -> str:
        lock = session.pin_locks.setdefault(host, asyncio.Lock())
        async with lock:
            address = session.pins.get(host)
            if address is None:
                if host in session.private:
                    # One of the operator's private origins: its own networks (T058).
                    networks = self.private.networks_of(host)
                    address = await self.resolve_private(host, networks)
                else:
                    address = await self.resolve(host)
                session.pins[host] = address
            return address

    def _context(self, session: Session, host: str) -> ssl.SSLContext:
        """Public roots for every host; the operator's CA as well for its private origins only,
        so that it can never vouch for a public host."""
        return self.private_upstream if host in session.private else self.upstream

    @staticmethod
    async def _drop_upstream(upstream: dict[str, Any]) -> None:
        """The upstream connection ends at once: nothing more is read from it or sent."""
        writer = upstream.pop("writer", None)
        upstream.clear()
        if writer is not None:
            writer.transport.abort()

    async def _connect(
        self,
        host: str,
        address: str,
        upstream: dict[str, Any],
        context: ssl.SSLContext,
    ) -> None:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(
                    address,
                    self.upstream_port,
                    ssl=context,
                    server_hostname=host,
                    ssl_handshake_timeout=CONNECT_SECONDS,
                    limit=HEAD_LIMIT,
                ),
                CONNECT_SECONDS,
            )
        except (OSError, ssl.SSLError, asyncio.TimeoutError):
            raise _Unreachable() from None
        upstream.update(
            reader=reader,
            writer=writer,
            conn=h11.Connection(h11.CLIENT, max_incomplete_event_size=HEAD_LIMIT),
        )

    async def _forward(
        self,
        session: Session,
        host: str,
        address: str,
        conn: h11.Connection,
        writer: asyncio.StreamWriter,
        upstream: dict[str, Any],
        request: h11.Request,
        body: bytes,
        counted: dict[str, int],
        capture: Optional[Capture] = None,
        asked: Optional[str] = None,
        module: Optional[str] = None,
    ) -> int:
        """6. The request upstream and its answer back; a redirect goes back as it is. An
        anonymous download that its host made fit to keep is also kept (``capture``, T083), a
        repository that git asked about (``asked``) is noted when its host offers it, and so is
        a ``module`` that Go's mirror holds.
        """
        bounds = self.bounds
        for attempt in (0, 1):
            reused = bool(upstream)
            if not upstream:
                try:
                    await self._connect(
                        host, address, upstream, self._context(session, host)
                    )
                except _Unreachable:
                    return await self._refuse_late(
                        session, conn, writer, request, counted
                    )
            uconn: h11.Connection = upstream["conn"]
            ureader: asyncio.StreamReader = upstream["reader"]
            uwriter: asyncio.StreamWriter = upstream["writer"]
            data = uconn.send(request)
            if body:
                data += uconn.send(h11.Data(data=body))
            data += uconn.send(h11.EndOfMessage())
            if session.bytes_out + len(data) > bounds.bytes_out:
                raise _Cut(BUDGET)
            try:
                counted["sent"] = 1
                uwriter.write(data)
                await uwriter.drain()
                session.bytes_out += len(data)
                counted["out"] += len(data)
                response = await self._upstream_event(session, uconn, ureader, counted)
                while isinstance(response, h11.InformationalResponse):
                    response = await self._upstream_event(
                        session, uconn, ureader, counted
                    )
            except (
                ConnectionError,
                ssl.SSLError,
                h11.RemoteProtocolError,
                OSError,
                asyncio.IncompleteReadError,
            ):
                await self._drop_upstream(upstream)
                if reused and attempt == 0 and counted["in"] == 0:
                    continue  # a kept connection that the host had closed: once more
                return await self._refuse_late(session, conn, writer, request, counted)
            if not isinstance(response, h11.Response):
                await self._drop_upstream(upstream)
                return await self._refuse_late(session, conn, writer, request, counted)
            if capture is not None:
                capture.response(response.status_code, response.headers)
            if asked is not None and offers(
                response.status_code,
                [
                    (name.decode("ascii", "replace").lower(), value.decode("latin-1"))
                    for name, value in response.headers
                ],
            ):
                session.note_offer(asked)
            if module is not None and response.status_code == 200:
                session.note_held(module)
            kept_back = RESPONSE_DROPPED | withheld(host)
            headers = [
                (name, value)
                for name, value in response.headers
                if name.decode("ascii", "replace").lower() not in kept_back
            ]
            writer.write(
                conn.send(
                    h11.Response(
                        status_code=response.status_code,
                        headers=headers,
                        reason=response.reason,
                    )
                )
            )
            while True:
                event = await self._upstream_event(session, uconn, ureader, counted)
                if isinstance(event, h11.Data):
                    if capture is not None:
                        capture.add(event.data)
                    writer.write(conn.send(h11.Data(data=event.data)))
                    await writer.drain()
                elif isinstance(event, h11.EndOfMessage):
                    writer.write(conn.send(h11.EndOfMessage()))
                    await writer.drain()
                    if capture is not None and not session.forgotten:
                        capture.finish()
                    break
                else:
                    raise ConnectionError("upstream")
            if uconn.our_state is h11.DONE and uconn.their_state is h11.DONE:
                uconn.start_next_cycle()
            else:
                await self._drop_upstream(upstream)
            return response.status_code
        return 0  # pragma: no cover - the loop returns or raises

    async def _upstream_event(
        self,
        session: Session,
        uconn: h11.Connection,
        ureader: asyncio.StreamReader,
        counted: dict[str, int],
    ) -> Any:
        while True:
            event = uconn.next_event()
            if event is not h11.NEED_DATA:
                if isinstance(event, h11.ConnectionClosed):
                    raise ConnectionError("upstream closed")
                return event
            data = await ureader.read(READ_SIZE)
            session.bytes_in += len(data)
            counted["in"] += len(data)
            if session.bytes_in > self.bounds.bytes_in:
                raise _Cut(BUDGET)
            uconn.receive_data(data)

    async def _refuse_late(
        self,
        session: Session,
        conn: h11.Connection,
        writer: asyncio.StreamWriter,
        request: h11.Request,
        counted: dict[str, int],
    ) -> int:
        """The host could not be reached: the guest gets the fixed text, the tunnel closes."""
        status = await self._answer(
            conn, writer, UNREACHABLE, head=request.method == b"HEAD"
        )
        raise _Cut(UNREACHABLE, status)


class _Unreachable(Exception):
    pass


def _connection_tokens(headers: list[tuple[str, str]]) -> frozenset[str]:
    tokens: set[str] = set()
    for name, value in headers:
        if name == "connection":
            tokens.update(token.strip().lower() for token in value.split(","))
    return frozenset(tokens)
