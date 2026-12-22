"""The git proxy of coding sessions (spec 016 phase 2c; contracts/git-push.md).

It listens only on Unix sockets, in two volumes (research D53):

- ``<control dir>/control.sock``, in a volume that only Core's API and the proxy mount: Core opens
  a session's socket with the session's grant (the repository's id, its bound and its current
  full name, the session's branch, ``fetch`` or ``push``, the token and its expiry), replaces the
  token, takes the session's pushes and closes the socket. The sandbox service cannot reach it,
  so it can neither open a git socket nor choose a repository.
- ``<run dir>/sessions/<id>/git.sock``: one per session (or clone), in a volume that the sandbox
  service mounts read-only; the session's directory is mounted alone at ``/run/git`` in its
  sandbox. A connection on it is that session's, whatever the guest sends.

Each request is checked in the order of section 5 (``rules.py``): the repository, the service,
no credential from the guest, then the bounds; a push is read whole and proved a creation or a
fast-forward of the session's branch from its pack (``pack.py``) and, where the chain of parents
leaves the pack, from the host's own answer. Only then does the proxy add the session's token,
resolve the operator's git host (``host.py``) through principle VI's policy (for a server whose
networks the operator listed, inside those networks only), pin the address and forward over TLS
verified against the public roots, and the operator's CA for a server; it follows no redirect.
Each request is one log line without a path, a name, a header value or a body (INV-COD-20,
INV-COD-21, INV-COD-24, INV-COD-26). The tokens live in this process's memory only.
"""

from __future__ import annotations

import asyncio
import base64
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
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

import h11

from src.api.entities_api.outbound.destinations import (
    Unresolved,
    private_destination,
    public_destination,
    upstream_context,
)
from src.api.entities_api.outbound.record import shown_method

from . import pack, rules
from .host import GITHUB_COM, GitHost
from .settings import GitBounds

log = logging.getLogger("coding.git")

CONTROL_SOCKET = "control.sock"
SESSIONS = "sessions"
SESSION_SOCKET = "git.sock"
SESSION_ID = re.compile(r"[0-9a-f]{32}")
OWNER_HASH = re.compile(r"[0-9a-f]{64}")
KEY = re.compile(r"[A-Za-z0-9:_-]{1,160}")
FULL_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}")
BRANCH = re.compile(r"[A-Za-z0-9._/-]{1,255}")
#: GitHub's installation tokens: 40 characters, or a stateless token that is much longer
#: (the format GitHub rolled out from April 2026).
TOKEN = re.compile(r"[\x21-\x7e]{1,8192}")
LEVELS = ("fetch", "push")

HEAD_LIMIT = 64 * 1024
READ_SIZE = 64 * 1024
CONTROL_LIMIT = 1024 * 1024
HEAD_SECONDS = 30
IDLE_SECONDS = 120
CONNECT_SECONDS = 30
CONTROL_SECONDS = 10
SWEEP_SECONDS = 15
#: The answer to ``info/refs?service=git-receive-pack`` that the proxy reads whole to rewrite.
ADVERTISEMENT_LIMIT = 32 * 1024 * 1024
#: The host's answer to one ancestry question, and how many questions a push may ask.
COMPARE_LIMIT = 32 * 1024 * 1024
MAX_QUESTIONS = 8
#: What of a forwarded push's answer the proxy keeps to read the host's result.
REPORT_LIMIT = 1024 * 1024
#: The pushes kept for Core between two of its reads, per session and for closed sessions.
MAX_PUSH_RECORDS = 256
#: Keys whose closed sessions still hold pushes or counts that Core has not read.
MAX_KEPT_KEYS = 4096
#: The longest that a grant's token is used, whatever expiry the host gave it (INV-COD-23).
MAX_GRANT_SECONDS = 3600
REASON_PHRASES = {
    200: b"OK",
    403: b"Forbidden",
    429: b"Too Many Requests",
    502: b"Bad Gateway",
}
RECEIVE_RESULT = "application/x-git-receive-pack-result"

Resolver = Callable[[str], Awaitable[str]]


def host_resolver(host: GitHost) -> Resolver:
    """Principle VI for the operator's git host (INV-COD-26): every address public, or, for a
    server whose networks the operator listed, every address inside those networks."""
    if not host.networks:
        return public_destination
    networks = host.networks

    async def resolve(name: str) -> str:
        return await private_destination(name, networks)

    return resolve


class _Cut(Exception):
    """A request ended early: it passed a bound while it ran. The connection is closed."""

    def __init__(self, outcome: str, status: int = 0):
        super().__init__(outcome)
        self.outcome = outcome
        self.status = status


class _Unreachable(Exception):
    """The host could not be reached, refused by principle VI, or answered with a redirect."""


@dataclass
class Grant:
    level: str
    repository_id: int
    full_name: str
    upstream_name: str
    branch: str
    token: str
    expires_at: float
    issued_at: float


@dataclass
class GitSession:
    session_id: str
    key: str
    owner: str
    grant: Grant
    directory: str
    server: Any = None
    tasks: set = field(default_factory=set)
    window: collections.deque = field(default_factory=collections.deque)
    requests: int = 0
    refused: int = 0
    pushes: int = 0
    bytes_in: int = 0
    bytes_out: int = 0
    records: list = field(default_factory=list)
    pins: dict = field(default_factory=dict)
    pin_locks: dict = field(default_factory=dict)
    closed: bool = False
    throttled_logged_at: float = 0.0
    throttled_unlogged: int = 0

    def totals(self) -> dict[str, int]:
        return {
            "requests": self.requests,
            "refused": self.refused,
            "pushes": self.pushes,
            "bytes_in": self.bytes_in,
            "bytes_out": self.bytes_out,
        }


def _grant(value: Any, now: float) -> Optional[Grant]:
    """A grant from Core's request, checked field by field; None when anything is off."""
    if not isinstance(value, dict):
        return None
    level = value.get("level")
    repository_id = value.get("repository_id")
    full_name, upstream_name = value.get("full_name"), value.get("upstream_name")
    branch, token, expires_at = (
        value.get("branch"),
        value.get("token"),
        value.get("expires_at"),
    )
    if (
        level not in LEVELS
        or isinstance(repository_id, bool)
        or not isinstance(repository_id, int)
        or repository_id <= 0
        or not isinstance(full_name, str)
        or not FULL_NAME.fullmatch(full_name)
        or not isinstance(upstream_name, str)
        or not FULL_NAME.fullmatch(upstream_name)
        or not isinstance(branch, str)
        or not BRANCH.fullmatch(branch)
        or not isinstance(token, str)
        or not TOKEN.fullmatch(token)
        or isinstance(expires_at, bool)
        or not isinstance(expires_at, (int, float))
        or expires_at <= now
    ):
        return None
    return Grant(
        level=level,
        repository_id=repository_id,
        full_name=full_name,
        upstream_name=upstream_name,
        branch=branch,
        token=token,
        expires_at=min(float(expires_at), now + MAX_GRANT_SECONDS),
        issued_at=now,
    )


class GitProxy:
    def __init__(
        self,
        *,
        control_dir: str,
        run_dir: str,
        bounds: GitBounds,
        host: GitHost = GITHUB_COM,
        resolve: Optional[Resolver] = None,
        upstream: Optional[ssl.SSLContext] = None,
        upstream_port: int = 443,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        pack_limits: pack.PackLimits = pack.DEFAULT_LIMITS,
    ):
        self.control_dir = control_dir
        self.run_dir = run_dir
        self.bounds = bounds
        #: The operator's git host: its name, its API and, for a server, its networks and CA.
        self.host = host
        self.resolve = resolve or host_resolver(host)
        # The operator's CA counts for a server only (``host.ca`` is empty for a public host).
        self.upstream = upstream or upstream_context(host.ca)
        #: Always 443 in a deployment; a test's stand-in host may listen elsewhere.
        self.upstream_port = upstream_port
        self.clock = clock
        self.wall_clock = wall_clock
        self.pack_limits = pack_limits
        self.sessions: dict[str, GitSession] = {}
        #: Pushes of sessions that closed before Core read them, by key.
        self.orphans: dict[str, list] = {}
        #: The counts of sessions that a newer socket of their key replaced, or that expired,
        #: for the closing report of the sandbox session that used them.
        self.finished: collections.OrderedDict[str, tuple[str, dict[str, int]]] = (
            collections.OrderedDict()
        )
        self.control_server: Any = None
        self._sweeper: Optional[asyncio.Task] = None

    # -- the directories and the control socket -------------------------------------------------

    @property
    def sessions_dir(self) -> str:
        return os.path.join(self.run_dir, SESSIONS)

    async def start(self) -> None:
        """Clear what an earlier run left (its tokens died with it) and listen."""
        # The sessions' volume is mounted read-only by the sandbox service, which runs as another
        # user: it may pass through to reach a socket, never list the sessions.
        os.makedirs(self.run_dir, mode=0o711, exist_ok=True)
        os.chmod(self.run_dir, 0o711)  # nosec B103 - traversal only, see above
        if os.path.lexists(self.sessions_dir):
            shutil.rmtree(self.sessions_dir, ignore_errors=True)
        os.mkdir(self.sessions_dir, 0o711)
        os.chmod(self.sessions_dir, 0o711)  # nosec B103 - traversal only, see above
        os.makedirs(self.control_dir, mode=0o711, exist_ok=True)
        path = os.path.join(self.control_dir, CONTROL_SOCKET)
        if os.path.lexists(path):
            os.unlink(path)
        self.control_server = await asyncio.start_unix_server(
            self._control, path=path, limit=CONTROL_LIMIT
        )
        # Connecting needs write access, and Core's API runs as another user.
        os.chmod(
            path, 0o666
        )  # nosec B103 - a socket on a volume that only Core's API and the proxy mount
        self._sweeper = asyncio.create_task(self._sweep())

    async def stop(self) -> None:
        if self._sweeper is not None:
            self._sweeper.cancel()
            self._sweeper = None
        for session_id in list(self.sessions):
            await self.close_session(session_id)
        if self.control_server is not None:
            self.control_server.close()
            await self.control_server.wait_closed()
            self.control_server = None
        path = os.path.join(self.control_dir, CONTROL_SOCKET)
        if os.path.lexists(path):
            os.unlink(path)

    async def _sweep(self) -> None:
        """A token is dropped at its expiry, with its session's socket."""
        while True:
            await asyncio.sleep(SWEEP_SECONDS)
            await self.expire()

    async def expire(self) -> int:
        now = self.wall_clock()
        expired = [
            session_id
            for session_id, session in self.sessions.items()
            if session.grant.expires_at <= now
        ]
        for session_id in expired:
            await self.close_session(session_id, keep_records=True)
        return len(expired)

    async def _control(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """One request per connection, one JSON line each way."""
        try:
            line = await asyncio.wait_for(reader.readline(), CONTROL_SECONDS)
            request = json.loads(line)
            answer = await self.command(request if isinstance(request, dict) else {})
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

    def _of_key(self, key: str) -> list[GitSession]:
        return [session for session in self.sessions.values() if session.key == key]

    async def command(self, request: dict[str, Any]) -> dict[str, Any]:
        """Core's operations. Tokens come back only to be revoked by Core."""
        op = request.get("op")
        if op == "status":
            return {"ok": True, "sessions": len(self.sessions)}
        if op == "close_all":
            revoke = [s.grant.token for s in self.sessions.values()]
            for session_id in list(self.sessions):
                await self.close_session(session_id)
            self.orphans.clear()
            self.finished.clear()
            return {"ok": True, "revoke": revoke}
        if op == "close_owner":
            owner = request.get("owner")
            if not isinstance(owner, str) or not OWNER_HASH.fullmatch(owner):
                return {"ok": False, "error": "owner"}
            closing = [s for s in self.sessions.values() if s.owner == owner]
            for session in closing:
                await self.close_session(session.session_id)
            return {"ok": True, "revoke": [s.grant.token for s in closing]}
        if op == "close_prefix":
            # A Run ended: every socket of its attempts closes.
            prefix = request.get("prefix")
            if not isinstance(prefix, str) or not KEY.fullmatch(prefix):
                return {"ok": False, "error": "prefix"}
            closing = [s for s in self.sessions.values() if s.key.startswith(prefix)]
            for session in closing:
                await self.close_session(session.session_id)
            for kept in [k for k in self.orphans if k.startswith(prefix)]:
                del self.orphans[kept]
            for kept in [
                k for k, v in self.finished.items() if v[0].startswith(prefix)
            ]:
                del self.finished[kept]
            return {"ok": True, "revoke": [s.grant.token for s in closing]}
        key = request.get("key")
        if not isinstance(key, str) or not KEY.fullmatch(key):
            return {"ok": False, "error": "key"}
        if op == "open":
            owner = request.get("owner")
            if not isinstance(owner, str) or not OWNER_HASH.fullmatch(owner):
                return {"ok": False, "error": "owner"}
            grant = _grant(request.get("grant"), self.wall_clock())
            if grant is None:
                return {"ok": False, "error": "grant"}
            # One socket per key: the one it had closes, and Core revokes its token.
            replaced = self._of_key(key)
            for session in replaced:
                await self.close_session(session.session_id, keep_records=True)
            try:
                session = await self.open_session(key, owner, grant)
            except OSError:
                log.error("A coding session's git socket could not be made.")
                return {
                    "ok": False,
                    "error": "socket",
                    "revoke": [s.grant.token for s in replaced],
                }
            return {
                "ok": True,
                "session": session.session_id,
                "revoke": [s.grant.token for s in replaced],
            }
        if op == "find":
            found = self._of_key(key)
            if not found:
                return {"ok": True, "session": None}
            session = found[0]
            return {
                "ok": True,
                "session": session.session_id,
                "level": session.grant.level,
                "repository_id": session.grant.repository_id,
                "branch": session.grant.branch,
                "age": max(self.wall_clock() - session.grant.issued_at, 0.0),
                "expires_at": session.grant.expires_at,
            }
        if op == "take":
            pushes = list(self.orphans.pop(key, []))
            for session in self._of_key(key):
                pushes.extend(session.records)
                session.records = []
            return {"ok": True, "pushes": pushes}
        if op == "close_key":
            closing = self._of_key(key)
            pushes = list(self.orphans.pop(key, []))
            totals: dict[str, int] = {}
            for session in closing:
                pushes.extend(session.records)
                for name, value in (
                    await self.close_session(session.session_id)
                ).items():
                    totals[name] = totals.get(name, 0) + value
            return {
                "ok": True,
                "revoke": [s.grant.token for s in closing],
                "pushes": pushes,
                "totals": totals,
            }
        session_id = request.get("session")
        if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
            return {"ok": False, "error": "session"}
        session = self.sessions.get(session_id)
        if session is None and op == "close":
            # Replaced or expired before the sandbox reported its session's end: its counts
            # were kept for this report; its token is already gone.
            kept = self.finished.get(session_id)
            if kept is not None and kept[0] == key:
                del self.finished[session_id]
                return {"ok": True, "revoke": [], "pushes": [], "totals": kept[1]}
        if session is None or session.key != key:
            return {"ok": False, "error": "unknown"}
        if op == "replace":
            grant = _grant(
                dict(
                    level=session.grant.level,
                    repository_id=session.grant.repository_id,
                    full_name=session.grant.full_name,
                    upstream_name=request.get("upstream_name"),
                    branch=session.grant.branch,
                    token=request.get("token"),
                    expires_at=request.get("expires_at"),
                ),
                self.wall_clock(),
            )
            if grant is None:
                return {"ok": False, "error": "grant"}
            old, session.grant = session.grant.token, grant
            return {"ok": True, "revoke": [old]}
        if op == "close":
            # The pushes stay for the call that made them: Core reads them at its end.
            totals = await self.close_session(session_id, keep_records=True)
            self.finished.pop(session_id, None)
            return {
                "ok": True,
                "revoke": [session.grant.token],
                "pushes": [],
                "totals": totals,
            }
        return {"ok": False, "error": "op"}

    # -- sessions --------------------------------------------------------------------------------

    async def open_session(self, key: str, owner: str, grant: Grant) -> GitSession:
        session_id = secrets.token_hex(16)
        directory = os.path.join(self.sessions_dir, session_id)
        # Mounted alone into the session's sandbox, read-only; only the proxy writes it.
        os.mkdir(directory, 0o755)
        os.chmod(directory, 0o755)  # nosec B103 - read-only for others, see above
        session = GitSession(session_id, key, owner, grant, directory)
        try:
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
                    "event": "coding_git_session_opened",
                    "session": session_id,
                    "owner": owner,
                    "repository": grant.repository_id,
                    "level": grant.level,
                },
                separators=(",", ":"),
            )
        )
        return session

    async def close_session(
        self, session_id: str, *, keep_records: bool = False
    ) -> dict[str, int]:
        """The socket, its connections and the token go at once."""
        session = self.sessions.pop(session_id, None)
        if session is None:
            return {}
        session.closed = True
        if session.server is not None:
            session.server.close()
        for task in list(session.tasks):
            task.cancel()
        if session.tasks:
            await asyncio.wait(list(session.tasks), timeout=5)
        shutil.rmtree(session.directory, ignore_errors=True)
        if keep_records:
            if session.records:
                kept = self.orphans.setdefault(session.key, [])
                kept.extend(session.records)
                del kept[:-MAX_PUSH_RECORDS]
                while len(self.orphans) > MAX_KEPT_KEYS:
                    del self.orphans[next(iter(self.orphans))]
            self.finished[session_id] = (session.key, session.totals())
            while len(self.finished) > MAX_KEPT_KEYS:
                self.finished.popitem(last=False)
        session.records = []
        log.info(
            json.dumps(
                {
                    "event": "coding_git_session_closed",
                    "session": session_id,
                    "owner": session.owner,
                    "repository": session.grant.repository_id,
                    **session.totals(),
                },
                separators=(",", ":"),
            )
        )
        return session.totals()

    # -- bounds and record -----------------------------------------------------------------------

    def _rate(self, session: GitSession) -> Optional[str]:
        """Every request counts, a refused one too (section 6)."""
        now = self.clock()
        window = session.window
        while window and now - window[0] >= 60:
            window.popleft()
        if len(window) >= self.bounds.requests_per_minute:
            return rules.TOO_MANY
        window.append(now)
        return None

    def _record(
        self,
        session: GitSession,
        request: Optional[rules.GitRequest],
        method: str,
        status: int,
        outcome: str,
        counted: dict[str, int],
        started: float,
        push: Optional[dict[str, Any]] = None,
    ) -> None:
        """One log line per request (INV-COD-24): never a token, a header value, a body, a
        path, a repository's or a branch's name."""
        session.requests += 1
        if outcome in rules.REFUSALS:
            session.refused += 1
        if outcome == rules.TOO_MANY:
            now = self.clock()
            session.throttled_unlogged += 1
            if now - session.throttled_logged_at < 1.0:
                return
            count, session.throttled_unlogged = session.throttled_unlogged, 0
            session.throttled_logged_at = now
        else:
            count = 1
        line: dict[str, Any] = {
            "event": "coding_git_request",
            "session": session.session_id,
            "owner": session.owner,
            "repository": session.grant.repository_id,
            "service": (
                request.service.removeprefix("git-") if request is not None else None
            ),
            "discovery": request.discovery if request is not None else None,
            "method": shown_method(method),
            "status": status,
            "outcome": outcome,
            "bytes_in": counted.get("in", 0),
            "bytes_out": counted.get("out", 0),
            "duration_ms": int((self.clock() - started) * 1000),
        }
        if push is not None:
            line["old"] = push.get("old_commit")
            line["new"] = push.get("new_commit")
            line["host_result"] = push.get("host_result")
        if count != 1:
            line["count"] = count
        log.info(json.dumps(line, separators=(",", ":")))

    def _push_record(
        self,
        session: GitSession,
        outcome: str,
        code: Optional[str],
        old: Optional[str],
        new: Optional[str],
        pack_bytes: int,
        started: float,
    ) -> dict[str, Any]:
        record = {
            # The branch is for Core and its client's frame only; the log never names it.
            "branch": session.grant.branch,
            "outcome": outcome,
            "refusal_code": code,
            "old_commit": old,
            "new_commit": new,
            "pack_bytes": pack_bytes,
            "duration_ms": int((self.clock() - started) * 1000),
        }
        session.records.append(record)
        del session.records[:-MAX_PUSH_RECORDS]
        return record

    # -- a connection ----------------------------------------------------------------------------

    async def _accept(
        self,
        session: GitSession,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        task = asyncio.current_task()
        session.tasks.add(task)
        try:
            if not session.closed:
                await self._serve(session, reader, writer)
        except asyncio.CancelledError:
            pass
        except Exception as error:  # a guest's fault ends its connection, nothing else
            log.debug(
                "A coding session's git connection ended with an error (%s).",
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

    async def _serve(
        self,
        session: GitSession,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        conn = h11.Connection(h11.SERVER, max_incomplete_event_size=HEAD_LIMIT)
        upstream: dict[str, dict[str, Any]] = {}
        over = len(session.tasks) > self.bounds.max_connections
        try:
            while not session.closed:
                try:
                    event = await self._event(conn, reader, IDLE_SECONDS)
                except h11.RemoteProtocolError:
                    started = self.clock()
                    code = self._rate(session) or rules.NOT_GIT
                    status = await self._answer(conn, writer, code)
                    self._record(session, None, "", status, code, {}, started)
                    return
                except (asyncio.TimeoutError, ConnectionError):
                    return
                if not isinstance(event, h11.Request):
                    return
                keep = await self._exchange(
                    session, conn, reader, writer, event, upstream, over
                )
                over = False
                if not keep:
                    return
                if conn.our_state is h11.DONE and conn.their_state is h11.DONE:
                    conn.start_next_cycle()
                else:
                    return
        finally:
            for host in list(upstream):
                self._drop(upstream, host)

    async def _answer(
        self,
        conn: h11.Connection,
        writer: asyncio.StreamWriter,
        code: str,
        *,
        head: bool = False,
    ) -> int:
        """A refusal with its fixed text; the connection closes after it."""
        status, text = rules.ANSWERS[code]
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
        except (h11.LocalProtocolError, ConnectionError):
            pass
        return status

    async def _send_body(
        self,
        conn: h11.Connection,
        writer: asyncio.StreamWriter,
        content_type: str,
        body: bytes,
    ) -> int:
        writer.write(
            conn.send(
                h11.Response(
                    status_code=200,
                    headers=[
                        ("content-type", content_type),
                        ("cache-control", "no-cache"),
                        ("content-length", str(len(body))),
                    ],
                    reason=b"OK",
                )
            )
        )
        if body:
            writer.write(conn.send(h11.Data(data=body)))
        writer.write(conn.send(h11.EndOfMessage()))
        await writer.drain()
        return 200

    async def _exchange(
        self,
        session: GitSession,
        conn: h11.Connection,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        event: h11.Request,
        upstream: dict[str, dict[str, Any]],
        over: bool,
    ) -> bool:
        """One request. True when the connection may carry another one."""
        started = self.clock()
        method = event.method.decode("ascii", "replace").upper()
        target = event.target.decode("ascii", "replace")
        headers = [
            (name.decode("ascii", "replace").lower(), value.decode("latin-1"))
            for name, value in event.headers
        ]
        grant = session.grant
        request: Optional[rules.GitRequest] = None
        code = self._rate(session)
        if code is None and over:
            code = rules.TOO_MANY
        # 1 and 2: the repository, then the service (INV-COD-20).
        if code is None:
            request, code = rules.classify(
                method,
                target,
                grant.full_name,
                may_push=grant.level == "push",
                host=self.host.host,
            )
        # 3: never a credential from the guest.
        if code is None:
            code = rules.credential_refusal(headers)
        if code is None and session.bytes_in >= self.bounds.bytes_in:
            code = rules.BUDGET
        if code is not None:
            status = await self._answer(conn, writer, code, head=method == "HEAD")
            self._record(session, request, method, status, code, {}, started)
            return False
        assert request is not None
        counted = {"in": 0, "out": 0}
        status = 0
        try:
            async with asyncio.timeout(self.bounds.request_seconds):
                if request.discovery:
                    status, outcome = await self._discovery(
                        session,
                        request,
                        conn,
                        reader,
                        writer,
                        upstream,
                        headers,
                        counted,
                    )
                    push = None
                elif request.service == rules.UPLOAD_PACK:
                    status, outcome = await self._upload(
                        session,
                        request,
                        conn,
                        reader,
                        writer,
                        upstream,
                        headers,
                        counted,
                    )
                    push = None
                else:
                    status, outcome, push = await self._receive(
                        session,
                        conn,
                        reader,
                        writer,
                        upstream,
                        headers,
                        counted,
                        started,
                    )
        except _Cut as cut:
            self._record(
                session,
                request,
                method,
                cut.status or status,
                cut.outcome,
                counted,
                started,
            )
            return False
        except TimeoutError:
            self._record(session, request, method, status, "time", counted, started)
            return False
        except _Unreachable:
            status = await self._answer(conn, writer, rules.UNREACHABLE)
            self._record(
                session, request, method, status, rules.UNREACHABLE, counted, started
            )
            return False
        except (ConnectionError, ssl.SSLError, h11.ProtocolError, OSError):
            self._record(session, request, method, status, "aborted", counted, started)
            return False
        self._record(session, request, method, status, outcome, counted, started, push)
        return outcome in ("forwarded", "probe") or (
            push is not None and outcome in rules.PUSH_REASONS
        )

    # -- the guest's request body ----------------------------------------------------------------

    async def _end_of_request(
        self, conn: h11.Connection, reader: asyncio.StreamReader
    ) -> bool:
        try:
            event = await self._event(conn, reader, HEAD_SECONDS)
        except (asyncio.TimeoutError, h11.RemoteProtocolError, ConnectionError):
            return False
        return isinstance(event, h11.EndOfMessage)

    async def _read_body(
        self,
        conn: h11.Connection,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        limit: int,
    ) -> tuple[bytes, bool]:
        """The request's body, kept up to ``limit`` bytes and read whole before anything is
        forwarded; past the limit the rest is read and dropped, so that git reads the answer.
        """
        if conn.they_are_waiting_for_100_continue:
            writer.write(
                conn.send(h11.InformationalResponse(status_code=100, headers=[]))
            )
            await writer.drain()
        chunks: list[bytes] = []
        size = 0
        over = False
        while True:
            event = await self._event(conn, reader, HEAD_SECONDS)
            if isinstance(event, h11.Data):
                data = bytes(event.data)
                if size + len(data) > limit:
                    if not over:
                        chunks.append(data[: max(limit - size, 0)])
                    over = True
                else:
                    chunks.append(data)
                size += len(data)
                if size > 4 * limit + READ_SIZE:
                    raise ConnectionError("body")
            elif isinstance(event, h11.EndOfMessage):
                return b"".join(chunks), over
            else:
                raise ConnectionError("body")

    # -- upstream --------------------------------------------------------------------------------

    async def _pin(self, session: GitSession, host: str) -> str:
        lock = session.pin_locks.setdefault(host, asyncio.Lock())
        async with lock:
            address = session.pins.get(host)
            if address is None:
                try:
                    address = await self.resolve(host)
                except Unresolved:
                    raise _Unreachable() from None
                except Exception:
                    # Principle VI refused an address of the name: nothing is sent.
                    raise _Unreachable() from None
                session.pins[host] = address
            return address

    @staticmethod
    def _drop(upstream: dict[str, dict[str, Any]], host: str) -> None:
        entry = upstream.pop(host, None)
        if entry is not None:
            entry["writer"].transport.abort()

    async def _connect(
        self, session: GitSession, host: str, upstream: dict[str, dict[str, Any]]
    ) -> dict[str, Any]:
        entry = upstream.get(host)
        if entry is not None:
            return entry
        address = await self._pin(session, host)
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(
                    address,
                    self.upstream_port,
                    ssl=self.upstream,
                    server_hostname=host,
                    ssl_handshake_timeout=CONNECT_SECONDS,
                    limit=HEAD_LIMIT,
                ),
                CONNECT_SECONDS,
            )
        except (OSError, ssl.SSLError, asyncio.TimeoutError):
            raise _Unreachable() from None
        entry = {
            "reader": reader,
            "writer": writer,
            "conn": h11.Connection(h11.CLIENT, max_incomplete_event_size=HEAD_LIMIT),
        }
        upstream[host] = entry
        return entry

    async def _upstream_event(
        self, session: GitSession, entry: dict[str, Any], counted: dict[str, int]
    ) -> Any:
        uconn: h11.Connection = entry["conn"]
        while True:
            event = uconn.next_event()
            if event is not h11.NEED_DATA:
                if isinstance(event, h11.ConnectionClosed):
                    raise ConnectionError("upstream closed")
                return event
            data = await entry["reader"].read(READ_SIZE)
            session.bytes_in += len(data)
            counted["in"] += len(data)
            if session.bytes_in > self.bounds.bytes_in:
                raise _Cut(rules.BUDGET)
            uconn.receive_data(data)

    async def _send(
        self,
        session: GitSession,
        host: str,
        upstream: dict[str, dict[str, Any]],
        request: h11.Request,
        body: bytes,
        counted: dict[str, int],
    ) -> tuple[h11.Response, dict[str, Any]]:
        """The request upstream, and the head of the host's answer. A redirect is refused."""
        for attempt in (0, 1):
            reused = host in upstream
            entry = await self._connect(session, host, upstream)
            uconn: h11.Connection = entry["conn"]
            data = uconn.send(request)
            if body:
                data += uconn.send(h11.Data(data=body))
            data += uconn.send(h11.EndOfMessage())
            try:
                entry["writer"].write(data)
                await entry["writer"].drain()
                session.bytes_out += len(data)
                counted["out"] += len(data)
                response = await self._upstream_event(session, entry, counted)
                while isinstance(response, h11.InformationalResponse):
                    response = await self._upstream_event(session, entry, counted)
            except (
                ConnectionError,
                ssl.SSLError,
                h11.RemoteProtocolError,
                OSError,
                asyncio.IncompleteReadError,
            ):
                self._drop(upstream, host)
                if reused and attempt == 0 and counted["in"] == 0:
                    continue  # a kept connection that the host had closed: once more
                raise _Unreachable() from None
            if not isinstance(response, h11.Response):
                self._drop(upstream, host)
                raise _Unreachable()
            if 300 <= response.status_code < 400:
                # No redirect is followed or passed on (INV-COD-20).
                self._drop(upstream, host)
                raise _Unreachable()
            return response, entry
        raise _Unreachable()  # pragma: no cover - the loop returns or raises

    async def _body(
        self,
        session: GitSession,
        host: str,
        upstream: dict[str, dict[str, Any]],
        entry: dict[str, Any],
        counted: dict[str, int],
    ) -> AsyncIterator[bytes]:
        while True:
            event = await self._upstream_event(session, entry, counted)
            if isinstance(event, h11.Data):
                yield bytes(event.data)
            elif isinstance(event, h11.EndOfMessage):
                break
            else:
                raise ConnectionError("upstream")
        uconn: h11.Connection = entry["conn"]
        if uconn.our_state is h11.DONE and uconn.their_state is h11.DONE:
            uconn.start_next_cycle()
        else:
            self._drop(upstream, host)

    async def _collect(
        self,
        session: GitSession,
        host: str,
        upstream: dict[str, dict[str, Any]],
        entry: dict[str, Any],
        counted: dict[str, int],
        limit: int,
    ) -> Optional[bytes]:
        """The host's whole answer, or None past ``limit`` bytes (the connection is dropped)."""
        chunks: list[bytes] = []
        size = 0
        async for data in self._body(session, host, upstream, entry, counted):
            size += len(data)
            if size > limit:
                self._drop(upstream, host)
                return None
            chunks.append(data)
        return b"".join(chunks)

    def _authorization(self, session: GitSession) -> str:
        """The form GitHub documents for an installation token over HTTPS (research O25)."""
        pair = f"x-access-token:{session.grant.token}".encode("ascii")
        return "Basic " + base64.b64encode(pair).decode("ascii")

    def _upstream_headers(
        self,
        session: GitSession,
        request: rules.GitRequest,
        headers: list[tuple[str, str]],
        body: Optional[bytes],
    ) -> list[tuple[str, str]]:
        """Only what git's protocol needs; nothing else of the guest's goes upstream."""
        out = [
            ("host", self.host.host),
            ("authorization", self._authorization(session)),
            ("user-agent", rules.user_agent(headers)),
        ]
        protocol = rules.git_protocol(headers)
        if protocol is not None:
            out.append(("git-protocol", protocol))
        if request.discovery:
            out.append(("accept", "*/*"))
        else:
            out.append(("content-type", f"application/x-{request.service}-request"))
            out.append(("accept", f"application/x-{request.service}-result"))
            if request.service == rules.UPLOAD_PACK and rules.gzip_body(headers):
                out.append(("content-encoding", "gzip"))
            out.append(("content-length", str(len(body or b""))))
        return out

    def _target(self, session: GitSession, request: rules.GitRequest) -> str:
        """Built from the grant, never from the request: the current full name."""
        base = f"/{session.grant.upstream_name}.git"
        if request.discovery:
            return f"{base}/info/refs?service={request.service}"
        return f"{base}/{request.service}"

    async def _relay(
        self,
        session: GitSession,
        conn: h11.Connection,
        writer: asyncio.StreamWriter,
        upstream: dict[str, dict[str, Any]],
        entry: dict[str, Any],
        response: h11.Response,
        counted: dict[str, int],
        tee: Optional[bytearray] = None,
    ) -> int:
        """The host's answer back to the guest, as it comes, without a cookie or a challenge."""
        headers: list[tuple[str, str]] = []
        length = None
        chunked = False
        for name, value in response.headers:
            lowered = name.decode("ascii", "replace").lower()
            if lowered in ("content-type", "cache-control", "expires", "pragma"):
                headers.append((lowered, value.decode("latin-1")))
            elif lowered == "content-length":
                length = value.decode("latin-1")
            elif lowered == "transfer-encoding":
                chunked = True
        if length is not None and not chunked:
            headers.append(("content-length", length))
        writer.write(
            conn.send(
                h11.Response(
                    status_code=response.status_code,
                    headers=headers,
                    reason=response.reason,
                )
            )
        )
        async for data in self._body(session, self.host.host, upstream, entry, counted):
            if tee is not None and len(tee) < REPORT_LIMIT:
                tee += data[: REPORT_LIMIT - len(tee)]
            writer.write(conn.send(h11.Data(data=data)))
            await writer.drain()
        writer.write(conn.send(h11.EndOfMessage()))
        await writer.drain()
        return response.status_code

    # -- the three kinds of request --------------------------------------------------------------

    async def _discovery(
        self,
        session: GitSession,
        request: rules.GitRequest,
        conn: h11.Connection,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        upstream: dict[str, dict[str, Any]],
        headers: list[tuple[str, str]],
        counted: dict[str, int],
    ) -> tuple[int, str]:
        if not await self._end_of_request(conn, reader):
            return await self._answer(conn, writer, rules.NOT_GIT), rules.NOT_GIT
        response, entry = await self._send(
            session,
            self.host.host,
            upstream,
            h11.Request(
                method="GET",
                target=self._target(session, request),
                headers=self._upstream_headers(session, request, headers, None),
            ),
            b"",
            counted,
        )
        if request.service != rules.RECEIVE_PACK or response.status_code != 200:
            status = await self._relay(
                session, conn, writer, upstream, entry, response, counted
            )
            return status, "forwarded"
        # 4: the push advertisement, rewritten whole (research O26).
        body = await self._collect(
            session, self.host.host, upstream, entry, counted, ADVERTISEMENT_LIMIT
        )
        try:
            if body is None:
                raise rules.PktError("too long")
            rewritten = rules.rewrite_advertisement(body)
        except rules.PktError:
            return await self._answer(conn, writer, rules.NOT_GIT), rules.NOT_GIT
        status = await self._send_body(
            conn, writer, "application/x-git-receive-pack-advertisement", rewritten
        )
        return status, "forwarded"

    async def _upload(
        self,
        session: GitSession,
        request: rules.GitRequest,
        conn: h11.Connection,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        upstream: dict[str, dict[str, Any]],
        headers: list[tuple[str, str]],
        counted: dict[str, int],
    ) -> tuple[int, str]:
        body, over = await self._read_body(conn, reader, writer, self.bounds.push_bytes)
        if over:
            return await self._answer(conn, writer, rules.NOT_GIT), rules.NOT_GIT
        response, entry = await self._send(
            session,
            self.host.host,
            upstream,
            h11.Request(
                method="POST",
                target=self._target(session, request),
                headers=self._upstream_headers(session, request, headers, body),
            ),
            body,
            counted,
        )
        status = await self._relay(
            session, conn, writer, upstream, entry, response, counted
        )
        return status, "forwarded"

    async def _receive(
        self,
        session: GitSession,
        conn: h11.Connection,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        upstream: dict[str, dict[str, Any]],
        headers: list[tuple[str, str]],
        counted: dict[str, int],
        started: float,
    ) -> tuple[int, str, Optional[dict[str, Any]]]:
        """5: the push, read whole and proved before any byte of it is forwarded."""
        grant = session.grant
        request = rules.GitRequest(rules.RECEIVE_PACK, False)
        body, over = await self._read_body(conn, reader, writer, self.bounds.push_bytes)
        if body == rules.FLUSH and not over:
            # git's probe before a large push: nothing to push, nothing forwarded.
            status = await self._send_body(conn, writer, RECEIVE_RESULT, b"")
            return status, "probe", None
        if session.pushes >= self.bounds.pushes:
            status = await self._answer(conn, writer, rules.BUDGET)
            return status, rules.BUDGET, None
        session.pushes += 1
        try:
            push = rules.parse_push(body)
        except rules.PktError:
            self._push_record(
                session, "refused", rules.PUSH_KIND, None, None, len(body), started
            )
            status = await self._answer(conn, writer, rules.NOT_GIT)
            return status, rules.NOT_GIT, None
        old, new = (
            (push.commands[0][0], push.commands[0][1])
            if push.commands
            else (None, None)
        )
        if not push.commands or not (
            "report-status" in push.capabilities
            or "report-status-v2" in push.capabilities
        ):
            self._push_record(
                session, "refused", rules.PUSH_KIND, old, new, len(body), started
            )
            status = await self._answer(conn, writer, rules.NOT_GIT)
            return status, rules.NOT_GIT, None
        refs = [ref for _old, _new, ref in push.commands]
        pack_bytes = max(len(body) - push.pack_offset, 0)
        code = rules.PUSH_SIZE if over else rules.push_refusal(push, grant.branch)
        commits: dict[str, tuple[str, ...]] = {}
        if code is None:
            try:
                commits = await asyncio.to_thread(
                    pack.read_commits, body[push.pack_offset :], self.pack_limits
                )
            except pack.PackError:
                code = rules.PUSH_KIND
        if code is None and old != rules.ZERO_ID:
            proved, leaves = await asyncio.to_thread(
                pack.fast_forward, new, old, commits
            )
            if not proved:
                proved = await self._ancestor(session, upstream, old, leaves, counted)
            if not proved:
                code = rules.NOT_FAST_FORWARD
        if code is not None:
            record = self._push_record(
                session, "refused", code, old, new, pack_bytes, started
            )
            answer = rules.report(
                refs, rules.push_reason(code, grant.branch), push.capabilities
            )
            status = await self._send_body(conn, writer, RECEIVE_RESULT, answer)
            return status, code, dict(record, host_result=None)
        # A push is sent once, on a connection opened for it: on a kept one that the host has
        # closed, _send would send it again, and a push that the host took before the connection
        # dropped would then reach it twice. Without an answer, git asks again from what the
        # host advertises, where a push that landed shows as already done.
        self._drop(upstream, self.host.host)
        sent = counted["out"]
        tee = bytearray()
        try:
            response, entry = await self._send(
                session,
                self.host.host,
                upstream,
                h11.Request(
                    method="POST",
                    target=self._target(session, request),
                    headers=self._upstream_headers(session, request, headers, body),
                ),
                body,
                counted,
            )
            status = await self._relay(
                session, conn, writer, upstream, entry, response, counted, tee
            )
        except BaseException as failure:
            if counted["out"] == sent:
                raise  # it did not leave whole: the host cannot have taken it
            # It left whole and no whole answer came back (the connection dropped, or the
            # request's time or a bound ran out): the host may hold it, so its result is unknown.
            record = self._push_record(
                session, "failed", None, old, new, pack_bytes, started
            )
            answered = self._answer_lost(conn, writer, refs, push.capabilities)
            if not answered or not isinstance(failure, _Unreachable):
                raise
            await writer.drain()
            return 200, "forwarded", dict(record, host_result="unknown")
        result = (
            rules.host_result(bytes(tee), push.capabilities)
            if status == 200
            else "rejected"
        )
        outcome = {"ok": "pushed", "rejected": "rejected"}.get(result, "failed")
        record = self._push_record(
            session, outcome, None, old, new, pack_bytes, started
        )
        return status, "forwarded", dict(record, host_result=result)

    @staticmethod
    def _answer_lost(
        conn: h11.Connection,
        writer: asyncio.StreamWriter,
        refs: list[str],
        capabilities: list[str],
    ) -> bool:
        """Git's report that the host's answer to its push was lost, written at once, whatever
        ended the request, while nothing of an answer has gone to git: git's HTTP client sends a
        request again on a kept connection that closes without an answer, and the push would
        then reach the host twice. True when it was written."""
        if conn.our_state is not h11.SEND_RESPONSE:
            return False
        body = rules.report(refs, rules.ANSWER_LOST, capabilities)
        try:
            writer.write(
                conn.send(
                    h11.Response(
                        status_code=200,
                        headers=[
                            ("content-type", RECEIVE_RESULT),
                            ("cache-control", "no-cache"),
                            ("content-length", str(len(body))),
                        ],
                        reason=b"OK",
                    )
                )
            )
            writer.write(conn.send(h11.Data(data=body)))
            writer.write(conn.send(h11.EndOfMessage()))
        except (h11.LocalProtocolError, ConnectionError, RuntimeError):
            return False
        return True

    async def _ancestor(
        self,
        session: GitSession,
        upstream: dict[str, dict[str, Any]],
        old: str,
        leaves: list[str],
        counted: dict[str, int],
    ) -> bool:
        """Whether ``old`` is, or is an ancestor of, a commit where the walk left the pack: the
        host's compare answer, ``identical`` or ``ahead``, at most ``MAX_QUESTIONS`` times.
        """
        for commit in leaves[:MAX_QUESTIONS]:
            target = (
                f"{self.host.api_prefix}/repos/{session.grant.upstream_name}"
                f"/compare/{old}...{commit}?per_page=1"
            )
            try:
                response, entry = await self._send(
                    session,
                    self.host.api_host,
                    upstream,
                    h11.Request(
                        method="GET",
                        target=target,
                        headers=[
                            ("host", self.host.api_host),
                            ("authorization", f"Bearer {session.grant.token}"),
                            ("accept", "application/vnd.github+json"),
                            ("x-github-api-version", "2022-11-28"),
                            ("user-agent", "projectdavid-coding-git"),
                        ],
                    ),
                    b"",
                    counted,
                )
                body = await self._collect(
                    session,
                    self.host.api_host,
                    upstream,
                    entry,
                    counted,
                    COMPARE_LIMIT,
                )
            except (
                _Unreachable,
                ConnectionError,
                ssl.SSLError,
                h11.ProtocolError,
                OSError,
            ):
                return False
            if response.status_code != 200 or body is None:
                continue
            try:
                answer = json.loads(body)
            except ValueError:
                continue
            if isinstance(answer, dict) and answer.get("status") in (
                "identical",
                "ahead",
            ):
                return True
        return False
