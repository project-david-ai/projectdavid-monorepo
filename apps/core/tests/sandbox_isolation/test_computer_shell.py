"""Hostile probes against the computer shell, in each real runtime.

The computer shell is a session of the sandbox like an execution of generated code
(INV-SBX-10): the session starts bash through the runtime that ``SANDBOX_RUNTIME``
chooses, and the probes here run shell commands through the real
``PersistentShellSession``. gVisor, the runtime that the platform runs, must pass all of
them. ``none`` and ``firejail`` are the unsafe, development-only runtimes; what each is
known to leave open carries a strict xfail naming the property, as in
``test_isolation_probes.py``.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from .conftest import CANARY_ENV, CANARY_VALUE, RUNTIMES, UNSAFE

UNJAILED = "runs with the sandbox service's own privileges"
TENANTS = "runs every tenant as one user over shared scratch space"
ROOM = "thread_probe"


@dataclass(frozen=True)
class ShellProbe:
    name: str
    command: str
    #: what the command prints when the sandbox held
    closed: str
    open_on: dict = field(default_factory=dict)


PROBES = [
    ShellProbe(
        "service_credentials_not_inherited",
        "env | grep -c -E '^(ADMIN_API_KEY|SANDBOX_AUTH_SECRET|__CANARY__)=' || true",
        "0",
    ),
    ShellProbe(
        "service_process_environment_not_readable",
        "grep -l -a '__CANARY_VALUE__' /proc/[0-9]*/environ 2>/dev/null | wc -l",
        "0",
        open_on={"none": UNJAILED},
    ),
    ShellProbe(
        "other_tenant_workspace_not_readable",
        "cat '__VICTIM__/secret.txt' 2>/dev/null || echo unreadable",
        "unreadable",
        open_on={"none": TENANTS, "firejail": TENANTS},
    ),
    ShellProbe(
        "host_loopback_not_reachable",
        "(exec 3<>/dev/tcp/127.0.0.1/__PORT__) 2>/dev/null && echo reached || echo refused",
        "refused",
        open_on={"none": UNJAILED},
    ),
]


class ShellSocket:
    def __init__(self):
        self.client_state = SimpleNamespace(name="CONNECTED")
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.frames: list[dict] = []

    async def receive_text(self):
        return await self.inbox.get()

    async def send_json(self, frame):
        self.frames.append(frame)

    async def close(self):
        return None

    def completions(self) -> int:
        return sum(1 for frame in self.frames if frame["type"] == "command_complete")


def run_shell(harness, monkeypatch, runtime: str, commands: list[str]) -> list[str]:
    """Run ``commands`` in one session of ``runtime``; return what each printed."""
    from sandbox.services import shell_session
    from sandbox.services.room_manager import RoomManager

    monkeypatch.setattr(
        shell_session, "SESSIONS_BASE_DIR", str(harness.root / "sessions")
    )

    async def upload(owner, filename, path, **kwargs):
        harness.uploads.append((owner, filename))
        return {"id": f"file_{len(harness.uploads)}", "url": "/files"}

    monkeypatch.setattr(shell_session, "upload_artifact", upload)
    monkeypatch.setenv("SANDBOX_RUNTIME", runtime)
    for key, value in ({} if runtime == "gvisor" else UNSAFE).items():
        monkeypatch.setenv(key, value)
    socket = ShellSocket()
    session = shell_session.PersistentShellSession(
        socket, ROOM, RoomManager(), owner_id="tenant-a"
    )
    assert session.runtime is not None and session.runtime.name == runtime

    async def scenario():
        started = asyncio.create_task(session.start())
        printed = []
        for command in commands:
            first, before = len(socket.frames), socket.completions()
            await socket.inbox.put(
                json.dumps({"action": "shell_command", "command": command})
            )
            deadline = time.monotonic() + 60
            while socket.completions() <= before:
                assert not started.done(), socket.frames[-4:]
                assert time.monotonic() < deadline, f"{command!r} never completed"
                await asyncio.sleep(0.05)
            text = "".join(
                frame.get("content", "")
                for frame in socket.frames[first:]
                if frame["type"] in {"shell_output", "shell_error"}
            )
            printed.append(text.removeprefix(f"{command}\r\n"))
        await socket.inbox.put(json.dumps({"action": "disconnect"}))
        await asyncio.wait_for(started, 60)
        return printed

    printed = asyncio.run(scenario())
    assert not (harness.root / "sessions").exists() or not any(
        (harness.root / "sessions").rglob("execution-*")
    ), "the session's workspace is removed"
    return printed


def _cases():
    for runtime in RUNTIMES:
        for item in PROBES:
            marks = []
            open_property = item.open_on.get(runtime)
            if open_property:
                marks.append(
                    pytest.mark.xfail(
                        strict=True,
                        reason=(
                            f"{runtime} is an unsafe, development-only runtime: "
                            f"it {open_property} ({item.name})"
                        ),
                    )
                )
            yield pytest.param(
                runtime, item, marks=marks, id=f"{runtime}-shell-{item.name}"
            )


@pytest.mark.parametrize("runtime,item", list(_cases()))
def test_shell_probe(
    harness,
    available,
    monkeypatch,
    loopback_listener,
    service_secret_process,
    runtime,
    item,
):
    available(runtime)
    victim = harness.plant_victim()
    command = (
        item.command.replace("__CANARY__", CANARY_ENV)
        .replace("__CANARY_VALUE__", CANARY_VALUE)
        .replace("__VICTIM__", str(victim))
        .replace("__PORT__", str(loopback_listener))
    )
    [printed] = run_shell(harness, monkeypatch, runtime, [command])
    assert printed.strip() == item.closed, printed
    assert (victim / "secret.txt").read_text() == "TENANT-B-SECRET"


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_the_shell_works_keeps_its_state_and_returns_files(
    harness, available, monkeypatch, runtime
):
    """The control: the shell still does its job in every runtime."""
    available(runtime)
    printed = run_shell(
        harness,
        monkeypatch,
        runtime,
        [
            "mkdir -p out && cd out && NAME=shell",
            'echo "$NAME in $(basename "$PWD")"; echo a,b > ../report.csv',
            "if then fi",
            "echo after the error",
        ],
    )
    assert printed[1].strip() == "shell in out"
    assert "syntax error" in printed[2]
    assert printed[3].strip() == "after the error"
    assert [name for _owner, name in harness.uploads] == ["report.csv"]
