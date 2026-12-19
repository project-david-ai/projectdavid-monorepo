"""The computer shell session: how commands reach a real bash and how a session ends.

The shell runs in the development runtime (``none``, a real bash with no isolation) so that what
is under test is the session itself: the line each command travels in, the sentinel that ends it,
the output cap, a shell that exits, a harvest in the middle of a session. Where the shell runs and
what it inherits are proved in ``tests/invariants/test_sandbox.py`` (INV-SBX-10); what a real
gVisor shell can reach is probed in ``tests/sandbox_isolation/test_computer_shell.py``.
"""

import asyncio
import json
import subprocess
import time
from types import SimpleNamespace

import pytest
from sandbox.services import shell_session
from sandbox.services.isolation import (
    HARDENED_LIMITS,
    SHELL_COMMAND,
    LaunchRequest,
    ResourceLimits,
    limit_words,
)
from sandbox.services.isolation.legacy import (
    FirejailRuntime,
    NoIsolationRuntime,
    firejail_argv,
    program_command,
)
from sandbox.services.room_manager import RoomManager

ROOM = "thread_1"
OWNER = "owner-1"


class Socket:
    """The Computer tool's websocket: sends actions, records what the room hears."""

    def __init__(self):
        self.client_state = SimpleNamespace(name="CONNECTED")
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.frames: list[dict] = []
        self.closes = 0

    async def receive_text(self):
        return await self.inbox.get()

    async def send_json(self, frame):
        self.frames.append(frame)

    async def close(self):
        self.closes += 1

    def said(self, kind: str) -> list:
        return [frame.get("content") for frame in self.frames if frame["type"] == kind]

    @property
    def output(self) -> str:
        return "".join(self.said("shell_output"))

    def completions(self) -> int:
        return sum(1 for frame in self.frames if frame["type"] == "command_complete")

    async def send(self, action: dict, seconds: float = 15.0) -> None:
        before = self.completions()
        await self.inbox.put(json.dumps(action))
        deadline = time.monotonic() + seconds
        while self.completions() <= before:
            if time.monotonic() > deadline:
                raise AssertionError(f"{action!r} never completed: {self.frames[-4:]}")
            await asyncio.sleep(0.01)

    async def run(self, command: str) -> str:
        """Run one command and return what it printed (the echo of the command excluded)."""
        start = len(self.frames)
        await self.send({"action": "shell_command", "command": command})
        printed = "".join(
            frame["content"]
            for frame in self.frames[start:]
            if frame["type"] == "shell_output"
        )
        echo = f"{command}\r\n"
        return printed[len(echo) :] if printed.startswith(echo) else printed


@pytest.fixture
def room(monkeypatch, tmp_path):
    monkeypatch.setattr(shell_session, "SESSIONS_BASE_DIR", str(tmp_path / "sessions"))
    uploads = []

    async def upload(owner, filename, path, **kwargs):
        uploads.append((owner, filename))
        return {"id": f"file_{len(uploads)}", "url": f"/files/{len(uploads)}"}

    monkeypatch.setattr(shell_session, "upload_artifact", upload)
    return SimpleNamespace(uploads=uploads)


def session_with(limits=None):
    socket = Socket()
    session = shell_session.PersistentShellSession(
        socket,
        ROOM,
        RoomManager(),
        owner_id=OWNER,
        runtime=NoIsolationRuntime(limits or HARDENED_LIMITS),
    )
    return session, socket


def drive(session, socket, steps, seconds: float = 30.0):
    """Start the session, play ``steps`` against it, and wait for it to end."""

    async def scenario():
        started = asyncio.create_task(session.start())
        results = await steps(socket)
        if not started.done():
            await socket.inbox.put(json.dumps({"action": "disconnect"}))
        await asyncio.wait_for(started, seconds)
        return results

    return asyncio.run(scenario())


# ───────────────────────────── the line a command travels in ─────────────────────────────


def bash(lines: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(SHELL_COMMAND),
        input="".join(lines),
        capture_output=True,
        text=True,
        timeout=20,
    )


@pytest.mark.parametrize(
    "command,printed",
    [
        ("printf '%s|' \"it's\" 'a \"b\"' $'tab\\there'", 'it\'s|a "b"|tab\there|'),
        ("cat <<'EOF'\nline one\n  line two\nEOF", "line one\n  line two\n"),
        ("echo 'zwölf ✓'", "zwölf ✓\n"),
        ("echo one; echo two", "one\ntwo\n"),
    ],
)
def test_a_command_reaches_bash_whole_whatever_it_contains(command, printed):
    result = bash([shell_session.command_line(command, "SENTINEL")])
    assert result.stdout == printed + "SENTINEL\n"


def test_a_syntax_error_ends_its_command_and_not_the_shell():
    result = bash(
        [
            shell_session.command_line("if then fi", "S1"),
            shell_session.command_line("echo still here", "S2"),
        ]
    )
    assert "syntax error" in result.stderr
    assert result.stdout == "S1\nstill here\nS2\n"


def test_a_command_that_reads_its_input_gets_an_end_of_file_and_not_the_next_command():
    result = bash(
        [
            shell_session.command_line("cat; read -r line; echo read=$?", "S1"),
            shell_session.command_line("echo next", "S2"),
        ]
    )
    assert result.stdout == "read=1\nS1\nnext\nS2\n"


# ───────────────────────────── a session ─────────────────────────────


def test_the_working_directory_and_variables_last_for_the_session(room):
    session, socket = session_with()

    async def steps(socket):
        await socket.run("mkdir -p work && cd work && GREETING=hello")
        return await socket.run('echo "$GREETING from $(basename "$PWD")"')

    assert drive(session, socket, steps) == "hello from work\n"


def test_a_shell_that_exits_ends_the_command_and_every_later_one_in_fixed_words(room):
    session, socket = session_with()

    async def steps(socket):
        await socket.run("exit 3")
        await socket.run("echo too late")

    drive(session, socket, steps)
    assert socket.said("shell_error") == [shell_session.ENDED, shell_session.ENDED]
    assert "too late\n" not in socket.output
    assert socket.closes == 1


def test_output_past_the_cap_stops_the_shell_and_says_which_limit(room):
    limits = ResourceLimits(output_bytes=4096)
    session, socket = session_with(limits)

    async def steps(socket):
        await socket.run("yes x | head -c 200000")

    drive(session, socket, steps)
    assert socket.said("shell_error") == [limit_words("output_bytes", 4096)]
    assert len(socket.output) < 4096 + 512
    assert session.violation is not None and session.violation.limit == "output_bytes"


def test_a_harvest_in_the_middle_of_a_session_hands_the_files_over_and_keeps_the_shell(
    room,
):
    session, socket = session_with()

    async def steps(socket):
        await socket.run("echo data > report.csv && export KEPT=yes")
        await socket.send({"action": "harvest_files"})
        return await socket.run('ls; echo "kept=$KEPT"')

    listing = drive(session, socket, steps)
    assert room.uploads == [(OWNER, "report.csv")]
    files = [frame for frame in socket.frames if frame["type"] == "computer_file"]
    assert [(f["filename"], f["context"]) for f in files] == [
        ("report.csv", "explicit_harvest")
    ]
    assert (
        listing == "kept=yes\n"
    ), "the file was handed over and the shell kept its state"


# ───────────────────────────── the runtimes' side ─────────────────────────────


def request(tmp_path, *, shell):
    return LaunchRequest(
        workspace=str(tmp_path),
        script="" if shell else str(tmp_path / "s.py"),
        env={"PATH": "/usr/bin:/bin"},
        limits=HARDENED_LIMITS,
        shell=shell,
    )


def test_the_development_runtimes_start_the_shell_with_its_input_open(
    tmp_path, monkeypatch
):
    calls = []

    async def exec_(*argv, **kwargs):
        calls.append((list(argv), kwargs))
        return SimpleNamespace(pid=None)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", exec_)
    asyncio.run(
        NoIsolationRuntime(HARDENED_LIMITS).launch(request(tmp_path, shell=True))
    )
    asyncio.run(FirejailRuntime(HARDENED_LIMITS).launch(request(tmp_path, shell=True)))
    asyncio.run(
        NoIsolationRuntime(HARDENED_LIMITS).launch(request(tmp_path, shell=False))
    )
    (none_argv, none_kwargs), (jail_argv, jail_kwargs), (script_argv, script_kwargs) = (
        calls
    )
    assert none_argv == list(SHELL_COMMAND)
    assert jail_argv == firejail_argv(
        str(tmp_path), list(SHELL_COMMAND), HARDENED_LIMITS
    )
    assert "--net=none" in jail_argv
    assert none_kwargs["stdin"] == jail_kwargs["stdin"] == asyncio.subprocess.PIPE
    # A script still gets no input of its own.
    assert script_argv == ["python3", "-u", str(tmp_path / "s.py")]
    assert script_kwargs["stdin"] is None


def test_program_command_is_the_shell_only_for_a_shell(tmp_path):
    assert program_command(request(tmp_path, shell=True)) == list(SHELL_COMMAND)
    assert program_command(request(tmp_path, shell=False))[:2] == ["python3", "-u"]
