"""One coding session: a gVisor sandbox with the guest helper, for one attempt of one Run.

The session's first process is the guest helper (``helper.py``), started by the isolation
seam's session launch kind (gVisor only, INV-COD-02). The host speaks to it in JSON lines and
bounds everything that comes back: a line, the output of a call and the time a call may take.
Nothing the guest says is trusted, and the host never opens a path that the guest controls
(INV-COD-03): what an edit replaced comes back as data.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Iterable

from sandbox.services.isolation import Launched, terminate_process
from sandbox.services.isolation.watchdog import process_tree

from . import git as session_git
from . import helper
from .check import CHECK_SOURCE
from .egress import guest_network_environment, relay_config
from .environments import CodingEnvironment
from .settings import CodingSettings

# The texts given to the model (contracts/coding-tools.md, section 5).
TEXT_IN_USE = "The workspace is in use by another run."
TEXT_TOO_MANY = "Too many coding sessions are open for this account."
TEXT_SANDBOX_FULL = "The coding sandbox has no room for another session now."
TEXT_WORKSPACES = (
    "This account has the most coding workspaces that this deployment allows."
)
TEXT_UNAVAILABLE = "The coding session is not available."
#: A billed platform starts no session without a hold for its time (spec 016).
TEXT_NO_CREDIT = (
    "The sandbox cannot start: the account does not have enough credit for sandbox time. "
    "Credit has to be added before the workspace can be used."
)
TEXT_BILLING_UNAVAILABLE = "The sandbox cannot start: billing for sandbox time is not available. Try again shortly."
TEXT_ENDED = "The coding session ended."
#: The answer to a command that was written for a session which is gone (INV-COD-27). Core gives the
#: same text to the calls behind it in the same reply.
TEXT_OTHER_SESSION = (
    "This command was not run: it was written for the session before, and the shell has started "
    "again since. It stands in the workspace's top folder now, without the variables that were "
    "set. Make the call again if it still fits, from the folder that it needs."
)
TEXT_NO_UNDO = "There is no edit of this file to undo."
TEXT_PLAN = helper.TEXT_PLAN
TEXT_PARAMETER = helper.TEXT_PARAMETER

#: The reasons a session closes (data-model.md, WorkspaceSession).
CLOSE_REASONS = frozenset(
    {
        "run_ended",
        "attempt_superseded",
        "cancelled",
        "erasure",
        "idle",
        "lifetime",
        "limit",
        "sandbox_error",
        "network_changed",
        # Phase 2c: the admission gives the session another git (level, binding or socket).
        "git_changed",
    }
)
#: How long the sandbox and the shell in it may take to come up.
START_SECONDS = 60
#: What a call may take beyond its own timeout before the host gives up on the guest.
CALL_GRACE_SECONDS = 30
HELPER_SOURCE = Path(helper.__file__).read_text(encoding="utf-8")
GUEST_TMP = "/tmp"  # nosec B108 - the guest's own private tmpfs
GUEST_HOME = "/tmp/home"  # nosec B108


class SessionFailed(Exception):
    """The sandbox or its helper failed; the session is closed with ``sandbox_error``."""


def guest_environment(
    environment: CodingEnvironment,
    *,
    network: bool = False,
    git: dict[str, str] | None = None,
) -> dict[str, str]:
    """The whole environment of the guest: nothing of the host, no credential. A session with
    network (phase 2b) also gets the proxy and CA variables, which point inside the guest; a
    session with git (phase 2c) gets git's addresses of its one repository, which point at the
    git relay, and the agent identity of its commits (``git.guest_git_environment``).
    """
    values = {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": GUEST_HOME,
        "TERM": "xterm",
        "LANG": "C.UTF-8",
        "PAGER": "cat",
        "GIT_PAGER": "cat",
        "PIP_NO_INPUT": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if network:
        values.update(guest_network_environment())
    if git:
        values.update(git)
    return values


def helper_config(
    environment: CodingEnvironment,
    settings: CodingSettings,
    mode: str,
    *,
    network: bool = False,
    git: dict[str, str] | None = None,
) -> dict[str, Any]:
    config: dict[str, Any] = {
        "workspace": environment.workspace_path,
        "mode": mode,
        "tmp": GUEST_TMP,
        "shell": environment.shell,
        "env": guest_environment(environment, network=network, git=git),
        "max_output_chars": settings.max_output_chars,
        "output_file_bytes": settings.output_file_bytes,
        "output_files_bytes": settings.output_files_bytes,
        "background_commands": settings.background_commands,
        "no_output_seconds": settings.no_output_seconds,
        "call_timeout_seconds": settings.call_timeout_seconds,
        "max_call_timeout_seconds": settings.max_call_timeout_seconds,
        "max_edit_bytes": settings.max_edit_bytes,
    }
    if mode == "build":
        config["check"] = CHECK_SOURCE
    if network:
        config["relay"] = relay_config()
    if git:
        config["git_relay"] = session_git.relay_config()
    return config


def checked_guide(found: Any, limit: int) -> dict[str, Any] | None:
    """What the guest says that the repository tells agents: one of two files, bounded text."""
    if (
        not isinstance(found, dict)
        or found.get("file") not in helper.GUIDE_FILES
        or not isinstance(found.get("text"), str)
    ):
        return None
    text = found["text"]
    cut = found.get("cut") is True or len(text) > limit
    return {"file": found["file"], "text": text[:limit], "cut": cut}


def checked_skills(found: Any) -> list[dict[str, str]]:
    """What the guest says of the workspace's skills: bounded names and descriptions."""
    skills = []
    for skill in (found if isinstance(found, list) else [])[: helper.MOST_SKILLS]:
        if not isinstance(skill, dict):
            continue
        name, description = skill.get("name"), skill.get("description")
        if (
            isinstance(name, str)
            and helper.SKILL_NAME.fullmatch(name)
            and isinstance(description, str)
        ):
            skills.append(
                {
                    "name": name,
                    "description": description[: helper.SKILL_DESCRIPTION_CHARS],
                }
            )
    return skills


def cpu_seconds(pid: int, proc_root: str = "/proc") -> float:
    """CPU time of the sandbox's host processes, measured on the host (research E24)."""
    ticks = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
    total = 0
    for member in process_tree(pid, proc_root):
        try:
            data = Path(proc_root, str(member), "stat").read_bytes()
            fields = data.rsplit(b")", 1)[1].split()
            # utime, stime, cutime, cstime: fields 14 to 17 of stat(5).
            total += sum(int(value) for value in fields[11:15])
        except (OSError, IndexError, ValueError):
            continue
    return total / ticks


class HelperChannel:
    """JSON lines to and from the guest helper, with a bound on every line and call."""

    def __init__(self, process: Any):
        self.process = process
        self.next_id = 0

    async def _write(self, data: bytes) -> None:
        stdin = self.process.stdin
        if stdin is None:
            raise SessionFailed("no input")
        try:
            stdin.write(data)
            await stdin.drain()
        except (ConnectionError, RuntimeError, OSError) as error:
            raise SessionFailed("input") from error

    async def _read(self, deadline: float) -> dict[str, Any]:
        stdout = self.process.stdout
        remaining = deadline - time.monotonic()
        if stdout is None or remaining <= 0:
            raise SessionFailed("timeout")
        try:
            line = await asyncio.wait_for(stdout.readline(), timeout=remaining)
        except asyncio.TimeoutError as error:
            raise SessionFailed("timeout") from error
        except (ValueError, asyncio.LimitOverrunError) as error:
            raise SessionFailed("line") from error
        if not line:
            raise SessionFailed("closed")
        try:
            message = json.loads(line)
        except ValueError as error:
            raise SessionFailed("message") from error
        if not isinstance(message, dict):
            raise SessionFailed("message")
        return message

    async def start(
        self, config: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
        """Start the helper. What it found that the repository tells agents, if anything, and
        the workspace's skills."""
        await self._write(helper.bootstrap_message(HELPER_SOURCE, config))
        deadline = time.monotonic() + START_SECONDS
        message = await self._read(deadline)
        if message.get("type") != "ready":
            raise SessionFailed("start")
        return (
            checked_guide(message.get("guide"), config.get("guide_bytes") or 0),
            checked_skills(message.get("skills")) if config.get("skills") else [],
        )

    async def call(
        self,
        request: dict[str, Any],
        *,
        timeout: float,
        limit: int,
        on_output: Callable[[str], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {}
        async for _call, message in self.exchange(
            request, timeout=timeout, limit=limit
        ):
            if message.get("type") == "result":
                result = message
            elif on_output is not None:
                await on_output(message["data"])
        return result

    async def exchange(
        self,
        request: dict[str, Any],
        *,
        timeout: float,
        limit: int,
        calls: Iterable[int | None] = (None,),
    ) -> AsyncIterator[tuple[int | None, dict[str, Any]]]:
        """The guest's messages to a request until each of its calls has a result: pieces of
        output, at most ``limit`` characters of a call, and the results, each with the place of
        its call (``calls``; None for a request that is one call)."""
        self.next_id += 1
        ident = self.next_id
        payload = dict(request, id=ident)
        await self._write(
            (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        )
        deadline = time.monotonic() + timeout + CALL_GRACE_SECONDS
        room = dict.fromkeys(calls, limit)
        while room:
            message = await self._read(deadline)
            call = message.get("call")
            named = isinstance(call, int) and not isinstance(call, bool)
            if (
                message.get("id") != ident
                or not (call is None or named)
                or call not in room
            ):
                continue
            kind = message.get("type")
            if kind == "output":
                data = message.get("data")
                data = data[: room[call]] if isinstance(data, str) else ""
                room[call] -= len(data)
                if data:
                    yield call, dict(message, data=data)
            elif kind == "result":
                del room[call]
                yield call, message


@dataclass
class CodingSession:
    owner_id: str
    thread_id: str
    run_id: str
    attempt_id: str
    mode: str
    environment: str
    workspace_dir: str
    launched: Launched
    channel: HelperChannel
    opened_at: float = field(default_factory=time.monotonic)
    last_call_at: float = field(default_factory=time.monotonic)
    #: ``none``, ``allowlist`` (its socket is open) or ``unavailable`` (the Run asks for
    #: network and the proxy could not open the socket): phase 2b.
    network: str = "none"
    egress_id: str | None = None
    #: The EgressPolicy that the session was opened under: a later admission that gives
    #: another one closes the session (``network_changed``) before its call runs.
    policy: tuple[str, tuple[str, ...]] = ("none", ())
    #: ``none``, ``fetch`` or ``push`` (its socket is mounted) or ``unavailable`` (the Run
    #: asks for git and has none): phase 2c. ``git_policy`` is the GitPolicy it opened under.
    git: str = "none"
    git_socket: str | None = None
    git_policy: tuple = ("none",)
    calls: int = 0
    #: The Actions of its calls: the only ones that a background command can belong to.
    actions: set[str] = field(default_factory=set)
    #: What the repository tells agents, as the session read it when it opened (INV-COD-48).
    guide: dict[str, Any] | None = None
    #: The names and descriptions of the workspace's skills, read then too (INV-COD-52).
    skills: list[dict[str, str]] = field(default_factory=list)
    #: No answer has said yet that the session is new.
    fresh: bool = True
    #: A command that was written for another session has been refused here (INV-COD-27).
    refused_once: bool = False
    #: The state in which the Run found the workspace is recorded (INV-COD-42).
    noted: bool = False
    #: The hold of the session's time, where the platform bills it (spec 016).
    billed: Any = None
    #: Where the guest finds the state that the thread began with.
    start_path: str = ""
    cpu_seconds: float = 0.0
    closed_reason: str | None = None
    watchdog: Any = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: For an explorer of another Run (spec 016 T081): that Run, whose workspace the session
    #: mounts read-only beside the Run's own session, and under which it counts.
    parent_run_id: str = ""

    @property
    def key(self) -> tuple[str, ...]:
        """The session's place among the service's: the workspace's, or an explorer's own."""
        if self.parent_run_id:
            return (self.owner_id, self.thread_id, self.run_id)
        return (self.owner_id, self.thread_id)

    @property
    def group(self) -> str:
        """The Run that the session counts under in its owner's limit."""
        return self.parent_run_id or self.run_id

    @property
    def alive(self) -> bool:
        return (
            self.closed_reason is None
            and getattr(self.launched.process, "returncode", None) is None
        )

    def measure_cpu(self) -> float:
        pid = self.launched.accounting_pid
        if pid:
            self.cpu_seconds = max(self.cpu_seconds, cpu_seconds(pid))
        return self.cpu_seconds

    async def kill(self) -> None:
        """Every process of the sandbox, then the runtime's own state."""
        if self.watchdog is not None:
            await self.watchdog.stop()
        process = self.launched.process
        terminate_process(process)
        try:
            await asyncio.wait_for(process.wait(), timeout=15)
        except (asyncio.TimeoutError, ProcessLookupError):
            pass
        if self.launched.cleanup is not None:
            await self.launched.cleanup()
