"""The coding service of the sandbox: sessions, their limits and the workspaces' transfers.

A session belongs to one attempt of one Run and mounts its thread's workspace (INV-COD-05):

- one live session per workspace; a newer attempt's first call closes the older session first
  (``attempt_superseded``); another Run's call is refused while a session holds the workspace;
- at most ``CODING_SESSIONS_PER_OWNER`` live sessions per owner;
- a session closes at the first of: its Run ends or is cancelled (Core asks, best effort), its
  attempt is superseded, its owner is erased, it is idle or old past its limits, it passes its
  memory, disk or CPU-time limit, or its sandbox fails. Closing kills every process in it.

Sessions start only under gVisor (INV-COD-02): a runtime that does not separate tenants and hide
the host gets no session, and nothing falls back. Every call has been admitted by Core for the
attempt it names before it reaches this service (``routers/coding.py``).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import tempfile
import time
from dataclasses import dataclass, replace
from typing import Any, Awaitable, Callable, Collection, Mapping, Sequence

from sandbox.services.account_drain import activity
from sandbox.services.isolation import (
    HARDENED_LIMITS,
    IsolationError,
    ResourceWatchdog,
    SandboxRuntime,
    SessionLaunchRequest,
    terminate_process,
)

from . import check as work_check
from . import git as session_git
from . import helper, transfer_guest
from .billing import BilledSession, BillingUnavailable, NoCredit, SessionTime
from .egress import (
    SOCKET_NAME,
    TEXT_NOT_AVAILABLE,
    EgressClient,
    EgressConfigError,
    network_fact,
    run_dir_from_env,
    totals,
)
from .environments import CodingEnvironment, check_environment, parse_environments
from .measures import Measures
from .session import (
    TEXT_BILLING_UNAVAILABLE,
    TEXT_ENDED,
    TEXT_IN_USE,
    TEXT_NO_CREDIT,
    TEXT_NO_UNDO,
    TEXT_OTHER_SESSION,
    TEXT_PARAMETER,
    TEXT_PLAN,
    TEXT_SANDBOX_FULL,
    TEXT_TOO_MANY,
    TEXT_UNAVAILABLE,
    TEXT_WORKSPACES,
    CodingSession,
    HelperChannel,
    SessionFailed,
    guest_environment,
    helper_config,
)
from .settings import CodingConfigError, CodingSettings, coding_settings_from_env
from .workspaces import WorkspaceError, WorkspaceStore

log = logging.getLogger("sandbox.coding")

TRANSFER_SOURCE = open(transfer_guest.__file__, encoding="utf-8").read()
TRANSFER_SECONDS = 600
EDITOR_COMMANDS = ("view", "create", "str_replace", "insert", "undo_edit")
#: How often the watchdog measures the memory of a session or a transfer, and how often the size
#: of a session's workspace, which is a walk through all of its files. A session has no limit of
#: its address space, which Node.js reserves by the gigabyte, so only the watchdog holds it.
WATCH_SECONDS = 0.5
WATCH_WORKSPACE_SECONDS = 5.0
#: What a background command can be, as the guest says it, and the most that one answer tells
#: of: an end is told once, so an honest guest never comes near it (INV-COD-46).
BACKGROUND_STATES = ("running", "ended", "stopped")
MOST_TOLD = 32

EventSink = Callable[[str, "CodingSession", dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True)
class CallAdmission:
    """What Core's admission answered for one call, or once for calls that run at the same time
    (``action_ids`` has the Action of each then, and ``action_id`` the first one's): none of it
    comes from the caller.

    ``network``, ``hosts`` and ``egress_socket`` are the session's EgressPolicy (phase 2b):
    ``allowlist`` with the host list after the operator's switch, owner gates and deny list and
    the name of the socket that Core opened for it on the egress proxy (T059), ``unavailable``
    when Core could not open one, or ``none``. The ``git``
    fields are its GitPolicy (phase 2c): the level, the repository, the branch and the name of
    the socket that Core opened for the attempt on the git proxy, never a token.
    """

    owner_id: str
    thread_id: str
    run_id: str
    attempt_id: str
    action_id: str
    mode: str
    environment: str
    network: str = "none"
    hosts: tuple[str, ...] = ()
    egress_socket: str = ""
    git: str = "none"
    git_host: str = session_git.DEFAULT_HOST
    git_repository: str = ""
    git_repository_id: int = 0
    git_branch: str = ""
    git_socket: str = ""
    git_author_name: str = ""
    git_author_email: str = ""
    #: An explorer's (tasks T081): the Run whose workspace it reads, in plan mode only.
    parent_run_id: str = ""
    action_ids: tuple[str, ...] = ()

    @property
    def key(self) -> tuple[str, ...]:
        """The key of the call's session: its workspace's, or an explorer's own beside it."""
        if self.parent_run_id:
            return (self.owner_id, self.thread_id, self.run_id)
        return (self.owner_id, self.thread_id)


#: The most explorer sessions that one Run's explorers hold at once (``CODING_EXPLORERS`` is
#: at most this in Core): the service's own bound, whatever an admission says.
EXPLORERS_PER_RUN = 8


@dataclass(frozen=True)
class Opening:
    """A session that is being opened: the bounds count it as if it were live (INV-COD-33)."""

    owner_id: str
    #: The Run that the session counts under in its owner's limit (an explorer's parent).
    group: str
    parent_run_id: str
    key: tuple[str, ...]


def egress_policy(admission: CallAdmission) -> tuple:
    """The EgressPolicy of an admission, in one comparable value (phase 2b): a session whose
    policy differs from the one it opened with closes with ``network_changed``. The socket's
    name is part of it, so a session never keeps a socket that Core has replaced (T059).
    """
    if admission.network == "unavailable":
        return "unavailable", ()
    if admission.network != "allowlist" or not admission.hosts:
        return "none", ()
    return "allowlist", tuple(admission.hosts), admission.egress_socket


def refused(text: str, operation: str, outcome: str = "refused") -> dict[str, Any]:
    return {
        "outcome": outcome,
        "operation": operation,
        "text": text,
        "exit_code": None,
        "output_chars": 0,
        "truncated": False,
        "duration_ms": 0,
        "still_running": False,
        "edit": None,
        "rest": "",
        "background": [],
    }


def _with_opening(result: dict[str, Any], session: CodingSession) -> dict[str, Any]:
    """The answer to a call; a session's first one says that the session is new, and has what the
    repository tells agents (INV-COD-48) and which skills it has (INV-COD-52)."""
    result["session_opened"], session.fresh = session.fresh, False
    if result["session_opened"] and session.guide is not None:
        result["guide"] = session.guide
    if result["session_opened"] and session.skills:
        result["skills"] = session.skills
    return result


def checked_skill(found: Any) -> dict[str, Any] | None:
    """What the guest says of the skill that a call read: its name, folder and other files."""
    if not isinstance(found, dict):
        return None
    name, folder = found.get("name"), found.get("folder")
    if not (
        isinstance(name, str)
        and helper.SKILL_NAME.fullmatch(name)
        and isinstance(folder, str)
    ):
        return None
    files = found.get("files")
    return {
        "name": name,
        "folder": folder[:4096],
        "files": [
            item[:4096]
            for item in (files if isinstance(files, list) else [])
            if isinstance(item, str)
        ][: helper.SKILL_OTHER_FILES],
        "cut": found.get("cut") is True,
    }


def operation_of(tool: str, arguments: Mapping[str, Any]) -> str:
    if tool == "check":
        return "check"
    if tool == "invoke_skill":
        return "skill"
    if tool == "terminal":
        if arguments.get("reset"):
            return "reset"
        return "input" if arguments.get("is_input") else "command"
    command = arguments.get("command")
    return command if command in EDITOR_COMMANDS else "view"


class CodingService:
    def __init__(
        self,
        *,
        settings: CodingSettings | None,
        environments: Mapping[str, CodingEnvironment],
        runtime: SandboxRuntime | None,
        reason: str | None = None,
        events: EventSink | None = None,
        egress: EgressClient | None = None,
        git: session_git.GitRunDir | None = None,
        billing: SessionTime | None = None,
    ):
        self.settings = settings
        self.environments = dict(environments)
        self.runtime = runtime
        self.reason = reason
        self.events = events
        self.egress = egress
        self.git = git
        #: Holds and reports the time of sessions where the platform bills it (spec 016).
        self.billing = billing
        #: What is asked of the service, in numbers alone (INV-COD-62).
        self.measures = Measures()
        self.store = (
            WorkspaceStore(settings, self.measures) if settings is not None else None
        )
        self.sessions: dict[tuple[str, ...], CodingSession] = {}
        self.busy: set[tuple[str, str]] = set()
        #: The sessions that are being opened: they count against ``sessions_total``, the
        #: owner's Runs and a Run's explorers before they are live, so that no number of calls
        #: at once passes a bound (INV-COD-05, INV-COD-33).
        self._opening: set[Opening] = set()
        self._locks: dict[tuple[str, ...], asyncio.Lock] = {}

    # -- start-up ---------------------------------------------------------------------------

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str],
        runtime: SandboxRuntime | None,
        *,
        events: EventSink | None = None,
        billing: SessionTime | None = None,
        euid: int | None = None,
    ) -> "CodingService":
        """The service as the deployment configures it; a refusal is in fixed words. One that
        starts no session still deletes the workspaces that are kept, as long as its limits
        can be read (INV-COD-04)."""
        settings = None
        try:
            settings = coding_settings_from_env(environ)
            declared = parse_environments(environ)
            egress = EgressClient(run_dir_from_env(environ))
            git = session_git.GitRunDir(session_git.run_dir_from_env(environ))
        except (
            CodingConfigError,
            EgressConfigError,
            session_git.GitConfigError,
        ) as error:
            log.error("Coding sessions are off: %s", error)
            return cls(
                settings=settings,
                environments={},
                runtime=None,
                reason="the coding settings are not valid",
                events=events,
            )
        if runtime is None or not (runtime.tenant_isolated and runtime.host_isolated):
            return cls(
                settings=settings,
                environments={},
                runtime=None,
                reason="coding sessions need the gVisor runtime",
                events=events,
            )
        ready: dict[str, CodingEnvironment] = {}
        for name, environment in declared.items():
            checked, refusal = check_environment(environment, euid=euid)
            if checked is None:
                log.error("Coding environment %s refused: %s", name, refusal)
                continue
            if checked.hosts is None:
                log.warning(
                    "Coding environment %s has no /etc/hosts: no program or test in its sessions "
                    "can use the name localhost.",
                    name,
                )
            ready[name] = checked
        reason = None if ready else "no coding environment is usable"
        if not egress.present():
            # A stack without the egress proxy (phase 2b) fails closed: a session whose Run
            # asks for network opens without it, and each terminal result says so.
            log.info(
                "Coding sessions have no network: no egress proxy answers in its run "
                "directory (CODING_EGRESS_RUN_DIR)."
            )
        return cls(
            settings=settings,
            environments=ready,
            runtime=runtime,
            reason=reason,
            events=events,
            egress=egress,
            git=git,
            billing=billing,
        )

    @property
    def ready(self) -> bool:
        return (
            self.settings is not None
            and self.runtime is not None
            and bool(self.environments)
        )

    def status(self) -> dict[str, Any]:
        return {
            "state": "ready" if self.ready else "unavailable",
            "reason": None if self.ready else self.reason,
            "environments": sorted(self.environments),
            "live_sessions": len(self.live_sessions()),
            "network": (
                "ready"
                if self.egress is not None and self.egress.present()
                else "unavailable"
            ),
            "git": (
                "ready"
                if self.git is not None
                and os.path.isdir(os.path.join(self.git.run_dir, session_git.SESSIONS))
                else "unavailable"
            ),
        }

    async def capacity(self) -> dict[str, Any]:
        """What is asked of this service and what it may hold, in numbers alone (INV-COD-62)."""
        asked = self.measures.read()
        kept = {"count": 0, "owners": 0, "most_per_owner": 0, "bytes": 0}
        if self.store is not None:
            kept = await asyncio.get_running_loop().run_in_executor(
                None, self.store.kept
            )
        asked["workspaces"].update(kept)
        settings = self.settings
        return {
            "state": "ready" if self.ready else "unavailable",
            "started_at": self.measures.started_at,
            "limits": settings
            and {
                "sessions_total": settings.sessions_total,
                "sessions_per_owner": settings.sessions_per_owner,
                "session_memory_bytes": settings.memory_bytes,
                "session_cpus": settings.cpus,
                "workspaces_per_owner": settings.workspaces_per_owner,
                "workspace_bytes": settings.workspace_bytes,
                "idle_seconds": settings.idle_seconds,
                "lifetime_seconds": settings.lifetime_seconds,
                "retention_seconds": settings.retention_seconds,
            },
            **asked,
        }

    # -- sessions ---------------------------------------------------------------------------

    def live_sessions(self) -> list[CodingSession]:
        return [s for s in self.sessions.values() if s.closed_reason is None]

    def live_count(self, owner_id: str) -> int:
        return sum(1 for s in self.live_sessions() if s.owner_id == owner_id)

    def held_groups(self, owner_id: str) -> set[str]:
        """The Runs whose sessions an owner holds, or is opening: a Run's explorers count
        under it."""
        return {s.group for s in self.live_sessions() if s.owner_id == owner_id} | {
            o.group for o in self._opening if o.owner_id == owner_id
        }

    def explorer_count(self, parent_run_id: str) -> int:
        """The explorer sessions of a Run, the ones being opened included."""
        return sum(
            1 for s in self.live_sessions() if s.parent_run_id == parent_run_id
        ) + sum(1 for o in self._opening if o.parent_run_id == parent_run_id)

    def session_live(self, owner_id: str, thread_id: str) -> bool:
        """Whether a session mounts the workspace, or is being opened on it: its Run's own or an
        explorer's."""
        return any(
            s.owner_id == owner_id and s.thread_id == thread_id
            for s in self.live_sessions()
        ) or any(o.key[:2] == (owner_id, thread_id) for o in self._opening)

    def _lock(self, key: tuple[str, ...]) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = self._locks[key] = asyncio.Lock()
        return lock

    def session_pids(self, *, except_owner: str | None = None) -> set[int]:
        """The host processes of the live sessions, for the account drain's check."""
        from sandbox.services.isolation.watchdog import process_tree

        pids: set[int] = set()
        for session in self.live_sessions():
            if session.owner_id == except_owner:
                continue
            pid = session.launched.accounting_pid
            if pid:
                pids.update(process_tree(pid))
        return pids

    async def _emit(
        self, kind: str, session: CodingSession, details: dict[str, Any]
    ) -> None:
        if self.events is None:
            return
        try:
            await self.events(kind, session, details)
        except Exception:  # the record is best effort; the session goes on
            log.warning("Coding event %s was not recorded.", kind)

    async def _open(
        self, admission: CallAdmission, environment: CodingEnvironment
    ) -> CodingSession:
        """A new session. Where the platform bills session time, the time is held before
        anything runs, and a session that does not come up is told to Core as never started.
        """
        assert self.settings is not None
        if self.billing is None:
            return await self._launch(admission, environment)
        billed = await self.billing.hold(
            admission.run_id,
            admission.attempt_id,
            int(self.settings.lifetime_seconds),
        )
        if billed is None:  # this platform does not bill sandbox time
            return await self._launch(admission, environment)
        try:
            return await self._launch(admission, environment, billed)
        except BaseException:
            await self.billing.end(billed)
            raise

    async def _launch(
        self,
        admission: CallAdmission,
        environment: CodingEnvironment,
        billed: BilledSession | None = None,
    ) -> CodingSession:
        assert self.settings is not None and self.runtime is not None
        assert self.store is not None
        settings = self.settings
        self.store.ensure(admission.owner_id, admission.thread_id)
        tree = self.store.tree(admission.owner_id, admission.thread_id)
        changes = admission.mode == "build"
        start = (
            self.store.baseline(admission.owner_id, admission.thread_id)
            if changes
            else None
        )
        limits = replace(
            HARDENED_LIMITS,
            wall_seconds=None,
            cpu_seconds=None,
            memory_bytes=settings.memory_bytes,
            processes=settings.processes,
            open_files=settings.open_files,
            file_size_bytes=settings.workspace_bytes,
            tmp_bytes=settings.tmp_bytes,
            workspace_bytes=settings.workspace_bytes,
            output_bytes=None,
        )
        git, git_dir, git_env = self._open_git(admission, environment)
        network, egress_id = await self._open_network(admission, environment)
        request = SessionLaunchRequest(
            root=environment.root,
            workspace=tree,
            workspace_path=environment.workspace_path,
            read_only=not changes,
            command=(environment.python, "-u", "-c", helper.BOOTSTRAP),
            env=guest_environment(
                environment, network=egress_id is not None, git=git_env
            ),
            start_dir=start,
            start_path=environment.start_path if changes else None,
            hosts=environment.hosts or None,
            limits=limits,
            cpus=settings.cpus,
            egress_dir=(
                self.egress.directory(egress_id)
                if self.egress is not None and egress_id is not None
                else None
            ),
            git_dir=git_dir,
        )
        try:
            launched = await self.runtime.launch_session(request)
        except BaseException:
            await self._close_network(egress_id)
            raise
        session = CodingSession(
            owner_id=admission.owner_id,
            thread_id=admission.thread_id,
            run_id=admission.run_id,
            attempt_id=admission.attempt_id,
            mode=admission.mode,
            environment=environment.name,
            workspace_dir=tree,
            launched=launched,
            channel=HelperChannel(launched.process),
            network=network,
            egress_id=egress_id,
            policy=egress_policy(admission),
            git=git,
            git_socket=admission.git_socket if git_dir is not None else None,
            git_policy=session_git.policy(admission),
            parent_run_id=admission.parent_run_id,
            start_path=environment.start_path,
        )
        config = helper_config(
            environment,
            settings,
            admission.mode,
            network=egress_id is not None,
            git=git_env,
        )
        if not admission.parent_run_id:
            # An explorer answers one question of the Run that sent it, which knows the guide.
            config["guide_bytes"] = settings.guide_bytes
            config["skills"] = True
        try:
            session.guide, session.skills = await session.channel.start(config)
        except SessionFailed:
            session.closed_reason = "sandbox_error"
            await session.kill()
            await self._close_network(egress_id)
            raise
        if billed is not None and self.billing is not None:
            # Set before anything can close the session, so that whatever closes it, the
            # watchdog too, tells Core how long it lasted.
            self.billing.started(billed)
            session.billed = billed
        if launched.accounting_pid:
            session.watchdog = ResourceWatchdog(
                pid=launched.accounting_pid,
                memory_bytes=settings.memory_bytes,
                workspace=tree,
                workspace_bytes=settings.workspace_bytes,
                interval=WATCH_SECONDS,
                workspace_interval=WATCH_WORKSPACE_SECONDS,
                on_violation=lambda _violation, s=session: asyncio.ensure_future(
                    self.close(s, "limit")
                ),
            )
            session.watchdog.start()
        opened: dict[str, Any] = {
            "mode": session.mode,
            "environment": session.environment,
            "network": session.network,
        }
        if session.git != "none":
            opened["git"] = session.git
        await self._emit("coding_session_opened", session, opened)
        return session

    def _open_git(
        self, admission: CallAdmission, environment: CodingEnvironment
    ) -> tuple[str, str | None, dict[str, str] | None]:
        """The session's git (phase 2c): ``none`` when the Run does not ask for it; its own
        socket of the git proxy, mounted alone, when Core opened one for the attempt and the
        workspace is the clone of that repository; otherwise ``unavailable``. Nothing is ever
        sent another way (INV-COD-19)."""
        level = admission.git
        if level not in ("fetch", "push"):
            return ("unavailable" if level == "unavailable" else "none"), None, None
        assert self.store is not None
        mount_point = os.path.join(environment.root, "run", "git")
        directory = (
            self.git.directory(admission.git_socket) if self.git is not None else None
        )
        if directory is None or not os.path.isdir(mount_point):
            log.warning("A coding session asked for git; its socket is not there.")
            return "unavailable", None, None
        meta = self.store.meta(admission.owner_id, admission.thread_id) or {}
        if meta.get("repository_id") != admission.git_repository_id:
            log.warning(
                "A coding session asked for git; its workspace is not that repository's clone."
            )
            return "unavailable", None, None
        return (
            level,
            directory,
            session_git.guest_git_environment(
                admission.git_repository,
                admission.git_author_name,
                admission.git_author_email,
                admission.git_host,
            ),
        )

    async def _open_network(
        self, admission: CallAdmission, environment: CodingEnvironment
    ) -> tuple[str, str | None]:
        """The session's network (phase 2b): ``none`` without the allow-list; otherwise the
        socket that Core opened for it on the egress proxy (``allowlist``), or ``unavailable``
        when Core, the proxy or the environment cannot give it one. This service never opens a
        socket itself (T059), and nothing is ever sent another way."""
        policy = egress_policy(admission)
        if policy[0] == "none":
            return "none", None
        mount_point = os.path.join(environment.root, "run", "egress")
        if (
            policy[0] != "allowlist"
            or self.egress is None
            or not os.path.isdir(mount_point)
        ):
            log.warning("A coding session asked for network; it has none now.")
            return "unavailable", None
        egress_id = admission.egress_socket
        # A name, never a path: the directory of that one socket, or no network.
        if not SOCKET_NAME.fullmatch(egress_id) or not os.path.isdir(
            self.egress.directory(egress_id)
        ):
            log.warning(
                "A coding session asked for network and the socket that Core opened for it "
                "is gone; the session has no network."
            )
            return "unavailable", None
        log.info(
            "Coding session of run %s has network through egress session %s.",
            admission.run_id,
            egress_id,
        )
        return "allowlist", egress_id

    async def _close_network(self, egress_id: str | None) -> dict[str, Any] | None:
        if egress_id is None or self.egress is None:
            return None
        return await self.egress.close(egress_id)

    async def close(self, session: CodingSession, reason: str) -> None:
        if session.closed_reason is not None:
            return
        session.closed_reason = reason
        self.measures.closed(reason)
        self.measures.live(len(self.live_sessions()))
        try:
            await self._tear_down(session, reason)
        finally:
            # Also when the teardown fails: Core would otherwise keep the record of its time
            # open, and the time held for it, for good.
            await self._report_time(session)

    async def _report_time(self, session: CodingSession) -> None:
        if session.billed is not None and self.billing is not None:
            await self.billing.end(session.billed)

    async def _tear_down(self, session: CodingSession, reason: str) -> None:
        session.measure_cpu()
        await session.kill()
        # The session's network ends with it: its socket, its tunnels and their counts.
        closed = await self._close_network(session.egress_id)
        if self.sessions.get(session.key) is session:
            del self.sessions[session.key]
        if self.store is not None:
            try:
                self.store.touch(session.owner_id, session.thread_id)
            except (OSError, WorkspaceError):
                pass
        details: dict[str, Any] = {
            "reason_code": reason,
            "calls": session.calls,
            "duration_ms": int((time.monotonic() - session.opened_at) * 1000),
            "cpu_seconds": int(round(session.cpu_seconds)),
            "network": session.network,
        }
        if session.egress_id is not None:
            details.update(totals(closed))
        if session.git != "none":
            # Core closes the git socket on this report, revokes its token and adds the git
            # proxy's counts (phase 2c); the sandbox service never holds either.
            details["git"] = session.git
            if session.git_socket is not None:
                details["git_socket"] = session.git_socket
        await self._emit("coding_session_closed", session, details)

    async def close_run(
        self, run_id: str, reason: str, *, attempt_id: str | None = None
    ) -> int:
        """Close the sessions of a Run (of one of its attempts, when one is named)."""
        closed = 0
        for session in list(self.live_sessions()):
            if session.run_id != run_id:
                continue
            if attempt_id is not None and session.attempt_id != attempt_id:
                continue
            await self.close(session, reason)
            closed += 1
        return closed

    async def close_owner(self, owner_id: str, reason: str = "erasure") -> int:
        closed = 0
        for session in list(self.live_sessions()):
            if session.owner_id == owner_id:
                await self.close(session, reason)
                closed += 1
        return closed

    async def close_all(self) -> None:
        for session in list(self.live_sessions()):
            await self.close(session, "sandbox_error")

    async def sweep(self, now: float | None = None) -> None:
        """Idle and over-age sessions, CPU time past the budget, expired workspaces."""
        if self.settings is None:
            return
        settings = self.settings
        now = time.monotonic() if now is None else now
        loop = asyncio.get_running_loop()
        for session in list(self.live_sessions()):
            lifetime = settings.lifetime_seconds
            if session.billed is not None and session.billed.max_seconds is not None:
                # It never outlives the time that its hold covers.
                lifetime = min(lifetime, session.billed.max_seconds)
            if session.lock.locked():
                if now - session.opened_at >= lifetime:
                    await self.close(session, "lifetime")
                continue
            if now - session.last_call_at >= settings.idle_seconds:
                await self.close(session, "idle")
            elif now - session.opened_at >= lifetime:
                await self.close(session, "lifetime")
            else:
                used = await loop.run_in_executor(None, session.measure_cpu)
                if used > settings.cpu_seconds:
                    await self.close(session, "limit")
        if self.store is not None:
            for _account, directory in await loop.run_in_executor(
                None, self.store.expired
            ):
                if any(
                    s.workspace_dir.startswith(directory + os.sep)
                    for s in self.live_sessions()
                ) or any(
                    self.store.paths(*key).directory == directory
                    for key in {o.key[:2] for o in self._opening} | self.busy
                ):
                    continue
                await loop.run_in_executor(None, _remove, directory)
                if os.path.basename(directory).startswith("thread-"):
                    self.measures.removed()
        if self.billing is not None:
            await self.billing.retry()

    # -- calls --------------------------------------------------------------------------------

    async def call(
        self,
        admission: CallAdmission,
        tool: str,
        arguments: Mapping[str, Any],
        on_output: Callable[[str], Awaitable[None]] | None = None,
        *,
        follows: str | None = None,
    ) -> dict[str, Any]:
        """One coding call of an admitted attempt. Every outcome is a result, never a raise.

        A call that ``follows`` another one was written for the session in which that one ran, and
        its owner has said yes to it for the shell that they saw there (INV-COD-27). Another
        session refuses it, once: then the model knows, whatever its next call names. Within the
        session, the guest refuses it when the shell has been replaced since.
        """
        operation = operation_of(tool, arguments)
        if not self._serves(admission):
            return refused(TEXT_UNAVAILABLE, operation, "failed")
        request = self._request(tool, arguments, admission)
        if "text" in request:  # refused before the guest is involved
            return request
        session = await self._session(admission, operation)
        if isinstance(session, dict):
            return session
        if follows is not None and request.get("op") == "terminal":
            request["approved"] = True
        if follows is None or follows in session.actions or session.refused_once:
            result = await self._run(session, tool, request, operation, on_output)
            return _with_opening(result, session)
        session.refused_once = True
        result = _with_opening(refused(TEXT_OTHER_SESSION, operation), session)
        # Said again when a view has opened the session: Core knows by it that the calls behind
        # this one in the same reply were written for the other session too.
        return {**result, "session_opened": True, "rest": TEXT_OTHER_SESSION}

    async def call_together(
        self,
        admission: CallAdmission,
        calls: Sequence[Mapping[str, Any]],
        on_output: Callable[[int, str], Awaitable[None]],
        on_result: Callable[[int, dict[str, Any]], Awaitable[None]],
    ) -> None:
        """Calls of one reply that only read, at the same time (INV-COD-44), for one admission
        and in one request to the guest. Both callbacks hear the place of the call first, and
        every call gets one result, which says nothing of the network or of git's remote: such
        a call uses neither.
        """
        waiting = {
            place: operation_of(call["tool"], call["arguments"])
            for place, call in enumerate(calls)
        }

        async def refuse(refusal: dict[str, Any]) -> None:
            for place, operation in waiting.items():
                await on_result(place, dict(refusal, operation=operation))

        if not self._serves(admission):
            return await refuse(refused(TEXT_UNAVAILABLE, "command", "failed"))
        requests = [
            self._request(
                call["tool"], call["arguments"], replace(admission, action_id=action_id)
            )
            for call, action_id in zip(calls, admission.action_ids, strict=True)
        ]
        if not {"view", "command"}.issuperset(waiting.values()) or any(
            "text" in request or request.get("background") or "background_id" in request
            for request in requests
        ):
            return await refuse(refused(TEXT_PARAMETER, "command"))
        for request, call in zip(requests, calls):
            request["directory"] = call.get("directory")
        session = await self._session(admission, "command")
        if isinstance(session, dict):
            return await refuse(session)
        assert self.settings is not None
        async with session.lock:
            if session.closed_reason is not None:
                return await refuse(refused(TEXT_ENDED, "command", "failed"))
            session.last_call_at = time.monotonic()
            session.actions.update(admission.action_ids)
            try:
                await self._note_state(session)
                async for place, message in session.channel.exchange(
                    {"op": "together", "calls": requests},
                    calls=tuple(waiting),
                    timeout=max(self._timeout(request) for request in requests),
                    limit=self.settings.max_output_chars,
                ):
                    if message["type"] == "output":
                        await on_output(place, message["data"])
                        continue
                    session.calls += 1
                    result = self._normalise(
                        message, waiting.pop(place), session.actions
                    )
                    if place == 0:  # what a single call would say of a new session
                        result = _with_opening(result, session)
                    await on_result(place, result)
            except SessionFailed:
                await refuse(await self._failed(session, "command"))
            finally:
                session.last_call_at = time.monotonic()

    def _serves(self, admission: CallAdmission) -> bool:
        """Whether the service can take the call at all."""
        if (
            not self.ready
            or admission.environment not in self.environments
            or admission.mode not in ("plan", "build")
        ):
            return False
        # An explorer reads its parent's workspace and nothing more (INV-COD-28).
        return not admission.parent_run_id or (
            admission.mode == "plan"
            and admission.network == "none"
            and admission.git == "none"
        )

    async def _session(
        self, admission: CallAdmission, operation: str
    ) -> CodingSession | dict[str, Any]:
        """The admitted attempt's session, opened when it has none yet, or the refusal."""
        assert self.settings is not None and self.store is not None
        environment = self.environments[admission.environment]
        key = admission.key
        if (admission.owner_id, admission.thread_id) in self.busy:
            return refused(TEXT_IN_USE, operation)
        async with self._lock(key):
            session = self.sessions.get(key)
            if session is not None and not session.alive:
                await self.close(session, "sandbox_error")
                session = None
            if session is not None and session.run_id != admission.run_id:
                return refused(TEXT_IN_USE, operation)
            if session is not None and session.attempt_id != admission.attempt_id:
                await self.close(session, "attempt_superseded")
                session = None
            if session is not None and session.policy != egress_policy(admission):
                # A session never keeps more network than its current admission gives
                # (INV-COD-14); the workspace stays, the shell starts again.
                await self.close(session, "network_changed")
                session = None
            if session is not None and session.git_policy != session_git.policy(
                admission
            ):
                # Nor other git than its current admission gives (INV-COD-19): another
                # level, binding or socket opens a new session.
                await self.close(session, "git_changed")
                session = None
            if session is None:
                # The owner's limit counts Runs: a Run's explorers count under it, and a Run
                # holds at most EXPLORERS_PER_RUN of them (T081); the sessions that are being
                # opened count too, so that no number of calls at once passes either.
                group = admission.parent_run_id or admission.run_id
                groups = self.held_groups(admission.owner_id)
                if (
                    group not in groups
                    and len(groups) >= self.settings.sessions_per_owner
                ):
                    self.measures.refused("owner", admission.run_id)
                    return refused(TEXT_TOO_MANY, operation)
                if (
                    admission.parent_run_id
                    and self.explorer_count(admission.parent_run_id)
                    >= EXPLORERS_PER_RUN
                ):
                    return refused(TEXT_TOO_MANY, operation)
                # The service's own limit counts every live session, explorers' too, and the
                # ones that are being opened (INV-COD-33).
                if (
                    len(self.live_sessions()) + len(self._opening)
                    >= self.settings.sessions_total
                ):
                    self.measures.refused("total", admission.run_id)
                    return refused(TEXT_SANDBOX_FULL, operation)
                opening = Opening(
                    admission.owner_id, group, admission.parent_run_id, key
                )
                self._opening.add(opening)
                asked = time.monotonic()
                try:
                    session = await self._open(admission, environment)
                except NoCredit:
                    return refused(TEXT_NO_CREDIT, operation)
                except BillingUnavailable:
                    return refused(TEXT_BILLING_UNAVAILABLE, operation, "failed")
                except WorkspaceError as error:
                    if error.code == "limit":
                        return refused(TEXT_WORKSPACES, operation)
                    log.warning("Coding session did not start: WorkspaceError")
                    self.measures.refused("failed", admission.run_id)
                    return refused(TEXT_UNAVAILABLE, operation, "failed")
                except (IsolationError, SessionFailed, OSError) as error:
                    log.warning(
                        "Coding session did not start: %s", type(error).__name__
                    )
                    self.measures.refused("failed", admission.run_id)
                    return refused(TEXT_UNAVAILABLE, operation, "failed")
                finally:
                    self._opening.discard(opening)
                self.sessions[key] = session
                self.measures.opened(time.monotonic() - asked)
                self.measures.live(len(self.live_sessions()))
            return session

    def _request(
        self, tool: str, arguments: Mapping[str, Any], admission: CallAdmission
    ) -> dict[str, Any]:
        operation = operation_of(tool, arguments)
        if tool == "terminal":
            command = arguments.get("command")
            if command is None and (
                arguments.get("reset") is True or arguments.get("background_id")
            ):  # it waits for, stops or restarts something, and has no command to give
                command = ""
            if not isinstance(command, str):
                return refused(TEXT_PARAMETER, operation)
            request: dict[str, Any] = {
                "op": "terminal",
                "command": command,
                "call": admission.action_id,
            }
            for name in ("is_input", "reset", "background"):
                value = arguments.get(name, False)
                if not isinstance(value, bool):
                    return refused(TEXT_PARAMETER, operation)
                request[name] = value
            number = arguments.get("background_id")
            if (
                number is not None and number != 0
            ):  # 0 names none, as leaving it out does
                if (
                    isinstance(number, bool)
                    or not isinstance(number, int)
                    or number < 1
                ):
                    return refused(TEXT_PARAMETER, operation)
                request["background_id"] = number
            timeout = arguments.get("timeout")
            if timeout is not None:
                if (
                    isinstance(timeout, bool)
                    or not isinstance(timeout, (int, float))
                    or timeout != timeout  # NaN: no clock would ever reach it
                ):
                    return refused(TEXT_PARAMETER, operation)
                request["timeout"] = timeout
            return request
        if tool == "invoke_skill":
            name = arguments.get("name")
            if not isinstance(name, str) or not 0 < len(name) <= 64:
                return refused(TEXT_PARAMETER, operation)
            return {"op": "skill", "name": name}
        if tool == "check":
            check = work_check.request_of(arguments)
            if check is None or admission.mode != "build" or admission.parent_run_id:
                return refused(TEXT_PARAMETER, operation)
            return check
        if tool != "file_editor":
            return refused(TEXT_PARAMETER, operation)
        command = arguments.get("command")
        if command not in EDITOR_COMMANDS or not isinstance(arguments.get("path"), str):
            return refused(TEXT_PARAMETER, operation)
        if command != "view" and admission.mode != "build":
            return refused(TEXT_PLAN, operation)
        request = {"op": "file_editor"}
        for name in (
            "command",
            "path",
            "file_text",
            "old_str",
            "new_str",
            "insert_line",
            "view_range",
        ):
            if name in arguments:
                request[name] = arguments[name]
        return request

    async def _run(
        self,
        session: CodingSession,
        tool: str,
        request: dict[str, Any],
        operation: str,
        on_output: Callable[[str], Awaitable[None]] | None,
    ) -> dict[str, Any]:
        assert self.settings is not None and self.store is not None
        settings = self.settings
        async with session.lock:
            if session.closed_reason is not None:
                return refused(TEXT_ENDED, operation, "failed")
            undo_path = None
            if request.get("command") == "undo_edit":
                undo_path = request["path"]
                previous = self.store.peek_undo(
                    session.owner_id, session.thread_id, undo_path
                )
                if previous is None:
                    return refused(TEXT_NO_UNDO, operation)
                request = {
                    "op": "file_editor",
                    "command": "restore",
                    "path": undo_path,
                    "previous": previous,
                }
            timeout = self._timeout(request)
            session.last_call_at = time.monotonic()
            if request.get("call"):
                session.actions.add(request["call"])
            try:
                await self._note_state(session)
                if tool == "check":
                    request = self._with_limits(session, request)
                    timeout = request["seconds"]
                result = await session.channel.call(
                    request,
                    timeout=timeout,
                    limit=settings.max_output_chars,
                    on_output=on_output,
                )
            except SessionFailed:
                return await self._failed(session, operation)
            finally:
                session.last_call_at = time.monotonic()
            session.calls += 1
            network = await self._network_fact(session, request)
        normal = self._normalise(result, operation, session.actions)
        if normal.get("check", {}).get("unavailable"):
            log.warning("what a Run changed could not be read")
        if network is not None:
            fact, hosts = network
            if fact:
                text = normal["text"]
                normal["text"] = (
                    text + ("\n" if text and not text.endswith("\n") else "") + fact
                )
            normal["refused_hosts"] = hosts
        if request.get("op") == "terminal" and session.git == "unavailable":
            # The Run asks for git and the session has none (phase 2c): said after each
            # terminal result, so that the model does not retry blindly.
            text = normal["text"]
            normal["text"] = (
                text
                + ("\n" if text and not text.endswith("\n") else "")
                + session_git.TEXT_NOT_AVAILABLE
            )
        if normal["outcome"] == "ok":
            previous = result.get("previous")
            if undo_path is not None:
                self.store.pop_undo(session.owner_id, session.thread_id, undo_path)
            elif isinstance(previous, dict) and isinstance(request.get("path"), str):
                self.store.push_undo(
                    session.owner_id, session.thread_id, request["path"], previous
                )
        return normal

    async def _note_state(self, session: CodingSession) -> None:
        """Before the first call of a Run that can change the workspace: in which state the Run
        found it, so that the check at its end knows what the Run itself changed."""
        if session.mode != "build" or session.noted:
            return
        assert self.store is not None
        key = session.owner_id, session.thread_id, session.run_id
        state, held = self.store.found_state(*key), None
        if state is None:
            request = self._with_limits(session, dict(op="check", action="state"))
            answer = await session.channel.call(
                request, timeout=request["seconds"], limit=0
            )
            state = work_check.state_of(answer.get("check"))
            held = work_check.held_of(answer.get("check"))
        self.store.keep_state(*key, state, held)
        session.noted = True

    def _with_limits(
        self, session: CodingSession, request: dict[str, Any]
    ) -> dict[str, Any]:
        assert self.settings is not None and self.store is not None
        key = session.owner_id, session.thread_id
        found = self.store.found_state(*key, session.run_id) or {}
        # Without the state that the named Run found, the whole difference is to be proved.
        first = request.pop("from_run", None)
        before = self.store.found_state(*key, first) or {} if first else found
        return work_check.with_limits(
            request,
            start=session.start_path,
            since=self.store.started(*key),
            before=before,
            found=found,
            held=self.store.held_files(*key, first or session.run_id),
        )

    def _timeout(self, request: Mapping[str, Any]) -> float:
        """How long the guest may take for a call, within the operator's limits."""
        assert self.settings is not None
        asked = float(request.get("timeout") or self.settings.call_timeout_seconds)
        return float(min(max(asked, 1), self.settings.max_call_timeout_seconds))

    async def _failed(self, session: CodingSession, operation: str) -> dict[str, Any]:
        """The guest did not answer: its session is over, and so is the call."""
        reason = session.closed_reason
        await self.close(session, reason or "sandbox_error")
        return refused(TEXT_ENDED if reason else TEXT_UNAVAILABLE, operation, "failed")

    async def _network_fact(
        self, session: CodingSession, request: Mapping[str, Any]
    ) -> tuple[str, list[str]] | None:
        """What a ``terminal`` result says of the session's network (phase 2b): the requests
        that the proxy refused during the call, or that the network is not available. None
        for a session without network and for the file editor."""
        if request.get("op") != "terminal" or session.network == "none":
            return None
        if (
            session.network == "unavailable"
            or session.egress_id is None
            or self.egress is None
        ):
            return TEXT_NOT_AVAILABLE, []
        return network_fact(await self.egress.take(session.egress_id))

    def _normalise(
        self, result: Mapping[str, Any], operation: str, actions: Collection[str] = ()
    ) -> dict[str, Any]:
        """The guest's answer, checked and bounded: it is data, never trusted. A background
        command that it tells of belongs to one of ``actions``, the calls of its session.
        """
        assert self.settings is not None
        limit = 2 * self.settings.max_output_chars + 4096

        def text_of(value: Any) -> str:
            return value[:limit] if isinstance(value, str) else ""

        def number(value: Any) -> int | None:
            if isinstance(value, bool) or not isinstance(value, int):
                return None
            return value

        outcome = result.get("outcome")
        edit = result.get("edit")
        if isinstance(edit, dict) and isinstance(edit.get("diff"), str):
            edit = {
                "path": text_of(edit.get("path"))[:4096],
                "diff": text_of(edit["diff"]),
            }
        else:
            edit = None
        background = []
        told = result.get("background")
        for command in (told if isinstance(told, list) else [])[:MOST_TOLD]:
            if (
                isinstance(command, dict)
                and isinstance(command.get("call"), str)
                and command["call"] in actions
                and command.get("state") in BACKGROUND_STATES
                and (number(command.get("id")) or 0) > 0
            ):
                ended = command["state"] == "ended"
                background.append(
                    {
                        "action_id": command["call"],
                        "number": command["id"],
                        "state": command["state"],
                        "exit_code": (
                            number(command.get("exit_code")) if ended else None
                        ),
                        "duration_ms": max(number(command.get("duration_ms")) or 0, 0),
                    }
                )
        return {
            "outcome": outcome if outcome in ("ok", "refused") else "failed",
            "operation": operation,
            "text": text_of(result.get("text")),
            "rest": text_of(result.get("rest")),
            "exit_code": number(result.get("exit_code")),
            "output_chars": max(number(result.get("output_chars")) or 0, 0),
            "truncated": result.get("truncated") is True,
            "duration_ms": max(number(result.get("duration_ms")) or 0, 0),
            "still_running": result.get("still_running") is True,
            "edit": edit,
            "background": background,
            **({"new_shell": True} if result.get("new_shell") is True else {}),
            **(
                {"skill": skill}
                if operation == "skill"
                and outcome == "ok"
                and (skill := checked_skill(result.get("skill")))
                else {}
            ),
            **(
                {"check": work_check.clean(result.get("check"))}
                if operation == "check" and outcome != "refused"
                else {}
            ),
        }

    # -- workspace transfers ----------------------------------------------------------------

    def transfer_environment(self) -> CodingEnvironment | None:
        return self.environments.get("standard") or next(
            iter(self.environments.values()), None
        )

    async def _transfer(
        self,
        environment: CodingEnvironment,
        workspace: str,
        *,
        read_only: bool,
        config: dict[str, Any],
        output_limit: int,
        sink: Any,
        git_dir: str | None = None,
        seconds: float = TRANSFER_SECONDS,
        owner_id: str | None = None,
    ) -> int:
        """Run the transfer program in a sandbox of its own; its output goes to ``sink``. A
        clone (phase 2c) also gets its own git socket, mounted alone: its only way out.
        """
        assert self.settings is not None and self.runtime is not None
        limits = replace(
            HARDENED_LIMITS,
            wall_seconds=None,
            cpu_seconds=None,
            memory_bytes=self.settings.memory_bytes,
            processes=64,
            file_size_bytes=self.settings.workspace_bytes,
            tmp_bytes=64 * 1024 * 1024,
            output_bytes=None,
        )
        launched = await self.runtime.launch_session(
            SessionLaunchRequest(
                root=environment.root,
                workspace=workspace,
                workspace_path=environment.workspace_path,
                read_only=read_only,
                command=(environment.python, "-u", "-c", helper.BOOTSTRAP),
                env=guest_environment(environment),
                limits=limits,
                cpus=self.settings.cpus,
                git_dir=git_dir,
            )
        )
        process = launched.process
        # Whose sandbox this is, so that another account's drain can run beside it.
        activity.register_process(owner_id, process)
        watchdog = None
        if launched.accounting_pid:
            watchdog = ResourceWatchdog(
                pid=launched.accounting_pid,
                memory_bytes=limits.memory_bytes,
                interval=WATCH_SECONDS,
                on_violation=lambda _violation: terminate_process(process),
            )
            watchdog.start()
        try:
            config = dict(config, base=environment.workspace_path)
            process.stdin.write(helper.bootstrap_message(TRANSFER_SOURCE, config))
            await process.stdin.drain()
            process.stdin.close()
            written = 0
            deadline = time.monotonic() + seconds
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SessionFailed("timeout")
                chunk = await asyncio.wait_for(process.stdout.read(1 << 16), remaining)
                if not chunk:
                    break
                written += len(chunk)
                if written > output_limit:
                    raise WorkspaceError("too_large")
                sink.write(chunk)
            status = await asyncio.wait_for(process.wait(), 30)
            if watchdog is not None and watchdog.violation is not None:
                raise WorkspaceError("too_large")
            return status
        except asyncio.TimeoutError as error:
            raise SessionFailed("timeout") from error
        finally:
            if watchdog is not None:
                await watchdog.stop()
            terminate_process(process)
            try:
                await asyncio.wait_for(process.wait(), 15)
            except (asyncio.TimeoutError, ProcessLookupError):
                pass
            if launched.cleanup is not None:
                await launched.cleanup()

    async def import_archive(
        self, owner_id: str, thread_id: str, archive: Any, size: int
    ) -> dict[str, Any]:
        """Replace the workspace with an archive, unpacked in a sandbox (INV-COD-03)."""
        if not self.ready:
            raise WorkspaceError("unavailable")
        assert self.settings is not None and self.store is not None
        key = (owner_id, thread_id)
        if size > self.settings.workspace_bytes:
            raise WorkspaceError("too_large")
        environment = self.transfer_environment()
        assert environment is not None
        async with self._lock(key):
            if self.session_live(owner_id, thread_id) or key in self.busy:
                raise WorkspaceError("busy")
            self.busy.add(key)
            staging = None
            try:
                staging = self.store.staging(owner_id, thread_id)
                digest = hashlib.sha256()
                descriptor = os.open(
                    os.path.join(staging, "archive"),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                )
                with os.fdopen(descriptor, "wb") as handle:
                    archive.seek(0)
                    while True:
                        chunk = archive.read(1 << 20)
                        if not chunk:
                            break
                        digest.update(chunk)
                        handle.write(chunk)
                output = tempfile.SpooledTemporaryFile(max_size=65536)
                with output:
                    status = await self._transfer(
                        environment,
                        staging,
                        owner_id=owner_id,
                        read_only=False,
                        config={
                            "action": "import",
                            "limit_bytes": self.settings.workspace_bytes,
                        },
                        output_limit=65536,
                        sink=output,
                    )
                    output.seek(0)
                    answer = _last_json(output.read())
                if status != 0 or answer is None:
                    raise WorkspaceError("unavailable")
                if answer.get("outcome") != "ok":
                    code = answer.get("code")
                    raise WorkspaceError(
                        code if code in _IMPORT_CODES else "not_an_archive"
                    )
                os.unlink(os.path.join(staging, "archive"))
                files = answer.get("files")
                status_answer = self.store.install_import(
                    owner_id,
                    thread_id,
                    staging,
                    source_sha256=digest.hexdigest(),
                    files=files if isinstance(files, int) and files >= 0 else 0,
                )
                staging = None
                return status_answer
            except (IsolationError, SessionFailed) as error:
                raise WorkspaceError("unavailable") from error
            finally:
                self.busy.discard(key)
                if staging is not None:
                    _remove(staging)

    async def export(self, owner_id: str, thread_id: str, fmt: str, sink: Any) -> None:
        """A diff or an archive of the workspace, made in a sandbox of its own."""
        if not self.ready:
            raise WorkspaceError("unavailable")
        assert self.settings is not None and self.store is not None
        if fmt not in ("diff", "archive"):
            raise WorkspaceError("format")
        key = (owner_id, thread_id)
        environment = self.transfer_environment()
        assert environment is not None
        async with self._lock(key):
            if self.session_live(owner_id, thread_id) or key in self.busy:
                raise WorkspaceError("busy")
            self.store.tree(owner_id, thread_id)  # exists and is ready
            directory = self.store.paths(owner_id, thread_id).directory
            self.busy.add(key)
            try:
                status = await self._transfer(
                    environment,
                    directory,
                    owner_id=owner_id,
                    read_only=True,
                    config={
                        "action": "export",
                        "format": fmt,
                        "limit_bytes": self.settings.workspace_bytes,
                    },
                    output_limit=self.settings.workspace_bytes,
                    sink=sink,
                )
            except (IsolationError, SessionFailed) as error:
                raise WorkspaceError("unavailable") from error
            finally:
                self.busy.discard(key)
            if status == transfer_guest.EXIT_TOO_LARGE:
                raise WorkspaceError("too_large")
            if status != 0:
                raise WorkspaceError("unavailable")
            self.store.touch(owner_id, thread_id, measure=False)

    async def clone_workspace(
        self,
        owner_id: str,
        thread_id: str,
        *,
        socket: str,
        repository: str,
        repository_id: int,
        branch: str,
        base: str,
        seconds: int,
        host: str = session_git.DEFAULT_HOST,
    ) -> dict[str, Any]:
        """Replace the workspace with a clone of its repository (phase 2c), made in a sandbox
        of its own whose only way out is the clone's git socket: the whole history, the
        session's branch checked out (or made from ``base``) with its upstream set, and a
        baseline without ``.git``. Over the workspace limit or ``seconds``, nothing is kept.
        """
        if not self.ready:
            raise WorkspaceError("unavailable")
        assert self.settings is not None and self.store is not None
        environment = self.transfer_environment()
        assert environment is not None
        git_dir = self.git.directory(socket) if self.git is not None else None
        if git_dir is None or not os.path.isdir(
            os.path.join(environment.root, "run", "git")
        ):
            raise WorkspaceError("unavailable")
        key = (owner_id, thread_id)
        async with self._lock(key):
            if self.session_live(owner_id, thread_id) or key in self.busy:
                raise WorkspaceError("busy")
            self.busy.add(key)
            staging = None
            try:
                staging = self.store.staging(owner_id, thread_id)
                output = tempfile.SpooledTemporaryFile(max_size=65536)
                with output:
                    status = await self._transfer(
                        environment,
                        staging,
                        owner_id=owner_id,
                        read_only=False,
                        config={
                            "action": "clone",
                            "host": host,
                            "repository": repository,
                            "branch": branch,
                            "start": base,
                            "limit_bytes": self.settings.workspace_bytes,
                            "seconds": seconds,
                            "relay_port": session_git.RELAY_PORT,
                            "socket": session_git.GUEST_SOCKET,
                        },
                        output_limit=65536,
                        sink=output,
                        git_dir=git_dir,
                        seconds=seconds + 30,
                    )
                    output.seek(0)
                    answer = _last_json(output.read())
                if status != 0 or answer is None:
                    raise WorkspaceError("clone_failed")
                if answer.get("outcome") != "ok":
                    code = answer.get("code")
                    raise WorkspaceError(
                        code if code in _CLONE_CODES else "clone_failed"
                    )
                base_commit = answer.get("base_commit")
                if not isinstance(base_commit, str) or not _COMMIT.fullmatch(
                    base_commit
                ):
                    raise WorkspaceError("clone_failed")
                files = answer.get("files")
                installed = self.store.install_import(
                    owner_id,
                    thread_id,
                    staging,
                    source_sha256=None,
                    files=files if isinstance(files, int) and files >= 0 else 0,
                    repository_id=repository_id,
                )
                staging = None
                return dict(installed, base_commit=base_commit)
            except SessionFailed as error:
                raise WorkspaceError(
                    "timeout" if str(error) == "timeout" else "clone_failed"
                ) from error
            except IsolationError as error:
                raise WorkspaceError("unavailable") from error
            finally:
                self.busy.discard(key)
                if staging is not None:
                    _remove(staging)

    async def create(self, owner_id: str, thread_id: str) -> dict[str, Any]:
        """An empty workspace for the thread, in place of the one it had."""
        if not self.ready or self.store is None:
            raise WorkspaceError("unavailable")
        key = (owner_id, thread_id)
        async with self._lock(key):
            if self.session_live(owner_id, thread_id) or key in self.busy:
                raise WorkspaceError("busy")
            return await asyncio.get_running_loop().run_in_executor(
                None, self.store.create_empty, owner_id, thread_id
            )

    async def delete(self, owner_id: str, thread_id: str) -> bool:
        if self.store is None:
            raise WorkspaceError("unavailable")
        key = (owner_id, thread_id)
        async with self._lock(key):
            if self.session_live(owner_id, thread_id) or key in self.busy:
                raise WorkspaceError("busy")
            return await asyncio.get_running_loop().run_in_executor(
                None, self.store.delete, owner_id, thread_id
            )


_IMPORT_CODES = frozenset(
    {"not_an_archive", "member_outside", "special_member", "link_outside", "too_large"}
)
_CLONE_CODES = frozenset({"clone_failed", "base_missing", "too_large", "timeout"})
_COMMIT = re.compile(r"[0-9a-f]{40}")


def _last_json(data: bytes) -> dict[str, Any] | None:
    import json

    for line in reversed(data.splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        return value if isinstance(value, dict) else None
    return None


def _remove(path: str) -> None:
    from sandbox.services.isolation.workspace import remove_tree

    remove_tree(path)
