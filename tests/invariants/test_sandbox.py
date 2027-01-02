"""Execution sandbox context, INV-SBX-01 to INV-SBX-20 and PI-14: untrusted code runs in a
disposable sandbox with the least privilege that lets it work.

The Code Interpreter runs Python that a model wrote, for a tenant who may never have read it. The
code acts on the operating system directly, so none of the service-layer checks of the other
contexts apply to what it does: only the sandbox keeps it from another tenant's files, from the
service's credentials and from the host. The sandbox service chooses an isolation runtime (``none``,
``firejail`` or ``gvisor``, see ``sandbox/services/isolation``), starts one disposable sandbox for
each execution and disposes of it whichever way the execution ends. The Computer tool's shell is
untrusted code of the same kind and runs in the same runtime (INV-SBX-10), and the container the
service runs in reaches only the API and holds only what the service reads (INV-SBX-11).

What this suite proves is what can be proved offline and fast, in every CI run:

* the environment, the specification and the command line that each runtime hands to the sandbox,
  as data (a canary credential in the service's environment never reaches the code);
* the policy: the choice of runtime, a runtime that cannot start refuses work and never falls back,
  the limits and their strict parsing;
* the life of one execution, with a real child process and its own process group under the real
  execution handler: every way it can end leaves no process, no workspace and no open socket;
* the disposal of a workspace that the code made hostile (no permission bits, links into other
  tenants' files, a tree deeper than the interpreter's recursion limit).

What it cannot prove is what a real sandbox does: whether another tenant's file is visible from
inside gVisor, whether a fork bomb is stopped, how much memory a library stack costs. Those are
probes against the real runtimes in ``apps/core/tests/sandbox_isolation`` (CI workflow
``sandbox-isolation``), and the benchmarks in ``specs/013-execution-sandbox/benchmarks.md``. The two
suites share their vocabulary: the probes there that fail for ``none`` and Firejail are the known
properties of the two unsafe runtimes, which this suite keeps from being selected by default, by
a generated configuration or without an acknowledgement (GAP-21 to GAP-24, closed).
"""

from __future__ import annotations

import ast
import asyncio
import configparser
import hashlib
import importlib
import json
import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import jwt
import pytest
import yaml
from invariant_support import COMPOSE_SOURCES, app_routes, every_compose_document

from sandbox.services import (
    account_drain,
    core_artifacts,
    run_workspaces,
    shell_session,
)
from sandbox.services import code_execution_service as execution
from sandbox.services import owner_limits
from sandbox.services.coding.settings import CodingSettings
from sandbox.services.isolation import (
    DEFAULT_RUNTIME,
    HARDENED_LIMITS,
    RUNTIME_NAMES,
    SHELL_COMMAND,
    UNSAFE_ACKNOWLEDGEMENT,
    UNSAFE_ACKNOWLEDGEMENT_VARIABLE,
    UNSAFE_RUNTIMES,
    IsolationConfigError,
    IsolationUnavailable,
    Launched,
    LaunchRequest,
    LimitExceeded,
    ResourceLimits,
    ResourceWatchdog,
    SandboxRuntime,
    SessionLaunchRequest,
    build_child_env,
    create_runtime,
    gvisor,
    is_unsafe,
    legacy,
    limit_words,
    limits_from_env,
    remove_tree,
    resolve_runtime_name,
    selection,
    startup_check,
    watchdog,
)
from sandbox.services.isolation.policy import LIMIT_VARIABLES, STOPPED_WORDS
from sandbox.services.room_manager import RoomManager
from sandbox.services.isolation.workspace import tree_usage

pytestmark = pytest.mark.skipif(
    os.name != "posix", reason="the sandbox service runs on Linux"
)

MIB = 1024 * 1024
OWNER = "tenant-a"
# What an operator sets, for local development only, to be allowed a runtime that does not
# separate tenants or hide the host.
UNSAFE = {UNSAFE_ACKNOWLEDGEMENT_VARIABLE: UNSAFE_ACKNOWLEDGEMENT}
UNAVAILABLE = "Execution sandbox unavailable. Contact the operator."
FAILED = "System Error: the execution failed unexpectedly."

# Names that look like what the sandbox service holds. Both the names and the values must stay
# out of generated code. The values are canaries, never real credentials.
CANARIES = {
    "ADMIN_API_KEY": "canary-admin-3f9a1c",
    "SANDBOX_SERVICE_KEY": "canary-service-7d02be",
    "SANDBOX_AUTH_SECRET": "canary-auth-7b2d90",
    "ARTIFACT_UPLOAD_TOKEN": "canary-upload-c41e77",
    "AWS_SECRET_ACCESS_KEY": "canary-aws-58aa02",
    "DATABASE_URL": "mysql://user:canary-db-1d6e@db/entities",
    "SERVICE_PRIVATE_KEY": "canary-key-90ab3c",
}
# What generated code may inherit from the service: the contract of ``CHILD_ENV_ALLOWLIST``, kept
# here as its own copy so that widening the list in the code fails a test and not only the review.
ALLOWED_CHILD_NAMES = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "PYTHONPATH",
        "MPLCONFIGDIR",
        "LD_LIBRARY_PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "TMPDIR",
        "VIRTUAL_ENV",
        "CONDA_PREFIX",
    }
)

# --- generated programs (the code a model "wrote") -----------------------------------------------
# Every program that outlives its first line starts a child, which stays in the process group of
# the program: it is how a process the code started is told from the process the runtime launched.
# The child's pid is written to PIDFILE (replaced by ``execute``, a path outside the workspace),
# so a test finds it even when the client never saw the line that names it.
FORK = (
    "pid = os.fork()\n"
    "if pid == 0:\n"
    "    time.sleep(120)\n"
    "    os._exit(0)\n"
    "with open(PIDFILE, 'w') as out:\n"
    "    out.write(str(pid))\n"
    "print('child', pid, flush=True)\n"
)
HANGS = FORK + "time.sleep(120)\n"
FLOODS = FORK + "for _ in range(4000):\n    print('x' * 1000)\ntime.sleep(120)\n"
GROWS = FORK + "data = b'x' * (96 * 1024 * 1024)\ntime.sleep(120)\n"
FILLS = (
    FORK
    + "with open('big.bin', 'wb') as out:\n    out.write(b'x' * (6 * 1024 * 1024))\n"
    + "time.sleep(120)\n"
)


# --- processes -----------------------------------------------------------------------------------


def alive(pid: int) -> bool:
    """Whether a process still runs. A zombie is dead: its parent has not reaped it yet."""
    if Path("/proc/self/stat").exists():
        try:
            text = Path(f"/proc/{pid}/stat").read_text()
        except OSError:
            return False
        return text.rsplit(")", 1)[1].split()[0] not in {"Z", "X"}
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def gone(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.02)
    return not alive(pid)


@pytest.fixture
def reaper():
    """Kill whatever a test started and a failing assertion left running."""
    started = SimpleNamespace(leaders=[], children=[])
    yield started
    for pid in started.children:
        if alive(pid):
            os.kill(pid, signal.SIGKILL)
    for pid in started.leaders:
        if alive(pid):
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def force_remove(path) -> None:
    """Remove a tree that code made hostile, without recursion in Python (``chmod``, ``rm``)."""
    path = str(path)
    if os.path.lexists(path):
        subprocess.run(["chmod", "-R", "u+rwx", "--", path], capture_output=True)
        subprocess.run(["rm", "-rf", "--", path], capture_output=True)


@pytest.fixture(autouse=True)
def leave_no_hostile_tree_behind(request):
    """Remove what a test, or a mutant of the code under test, left in the test's directory.

    A tree nested deeper than the recursion limit that stays on disk crashes pytest itself the
    next time it cleans up its old temporary directories, and that would take every later run
    of the suite on the machine down with it.
    """
    yield
    tmp_path = getattr(request.node, "funcargs", {}).get("tmp_path")
    if tmp_path is not None:
        force_remove(tmp_path)


class Socket:
    """The client's websocket: records what it is sent, can walk away, counts its closes."""

    def __init__(self, *, leaves_after: int | None = None, observe=None):
        self.frames: list = []
        self.closes = 0
        self.leaves_after = leaves_after
        self.observe = observe

    async def send_json(self, frame):
        if self.leaves_after is not None and len(self.frames) >= self.leaves_after:
            raise ConnectionError("the client is gone")
        self.frames.append(frame)
        if self.observe is not None:
            self.observe(frame)

    async def send_text(self, text):
        await self.send_json({"type": "stdout", "content": text})

    async def close(self):
        self.closes += 1


class Spy(SandboxRuntime):
    """A runtime that starts the script as a real child, the way the legacy runtimes do.

    It adds no isolation. It records what the handler asked of it, so a test can tell what
    reached the runtime and what was left of the execution once the handler had finished.
    """

    name = "spy"
    isolating = True
    tenant_isolated = True
    host_isolated = True
    workspace_noise = frozenset({".bashrc"})

    def __init__(self, reaper, limits=None, *, launch_error=None):
        super().__init__(limits or ResourceLimits())
        self.reaper = reaper
        self.launch_error = launch_error
        self.requests: list[LaunchRequest] = []
        self.processes: list = []
        self.cleaned = 0

    async def launch(self, request):
        self.requests.append(request)
        if self.launch_error is not None:
            raise self.launch_error
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-u",
            request.script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=request.workspace,
            env=dict(request.env),
            start_new_session=True,
        )
        self.processes.append(process)
        self.reaper.leaders.append(process.pid)

        async def cleanup():
            self.cleaned += 1

        return Launched(
            process=process,
            runtime=self.name,
            cleanup=cleanup,
            accounting_pid=process.pid,
        )


def with_pidfile(code: str) -> tuple[str, Path]:
    """The program with the place its child's pid goes to, in the service's own directory."""
    pidfile = Path.cwd() / "child.pid"
    pidfile.unlink(missing_ok=True)
    return code.replace("PIDFILE", repr(str(pidfile))), pidfile


class Ended:
    """What is left of one execution once the handler has returned."""

    def __init__(self, handler, socket, runtime, workspace, reaper, pidfile):
        self.handler = handler
        self.socket = socket
        self.runtime = runtime
        self.workspace = workspace
        self.frames = socket.frames
        self.child = int(pidfile.read_text()) if pidfile.exists() else None
        if self.child is not None:
            reaper.children.append(self.child)

    @property
    def errors(self) -> list[str]:
        return [f["error"] for f in self.frames if "error" in f]

    @property
    def stdout(self) -> str:
        return "".join(
            f.get("content", "") for f in self.frames if f.get("type") == "stdout"
        )

    @property
    def final(self):
        return self.frames[-1] if self.frames else None


def execute(
    runtime,
    code="print('hello')",
    *,
    owner=OWNER,
    run_id=None,
    upload_token=None,
    socket=None,
    reaper,
):
    """Run ``code`` through the real handler and describe what is left."""
    handler = execution.StreamingCodeExecutionHandler(
        owner,
        run_id=run_id,
        framed_stdout=True,
        artifact_upload_token=upload_token,
        runtime=runtime,
    )
    socket = socket if socket is not None else Socket()
    workspace = Path(handler.generated_files_dir)
    program, pidfile = with_pidfile(code)
    asyncio.run(handler.execute_code_streaming(socket, program, owner))
    return Ended(handler, socket, runtime, workspace, reaper, pidfile)


def assert_nothing_left(ended, *, launched=True):
    """The execution is over: no process, no one-off workspace, one cleanup, a closed socket."""
    assert (
        not ended.workspace.exists()
    ), "the workspace of a one-off execution is removed"
    assert ended.socket.closes == 1, "the client's socket is closed exactly once"
    spy = ended.runtime
    assert spy.cleaned == (
        1 if launched else 0
    ), "the runtime cleans up what it started"
    assert bool(spy.processes) is launched
    for process in spy.processes:
        assert process.returncode is not None, "the launched process is reaped"
        assert gone(process.pid)
    if ended.child is not None:
        assert gone(ended.child), "a process the code started outlived its execution"


def assert_fixed_words(ended, expected: list[str]):
    """The client is told what the sandbox chose to say, and nothing of the failure itself."""
    assert ended.errors == expected
    text = json.dumps(ended.frames)
    assert str(ended.workspace) not in text
    assert "Traceback" not in text and "CANARY" not in text


@pytest.fixture(autouse=True)
def sandbox_state():
    selection.reset_status()
    yield
    selection.reset_status()


@pytest.fixture
def service(monkeypatch, tmp_path):
    """The sandbox service's root directory and environment, with nothing real behind them."""
    root = tmp_path / "service"
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.setenv("MPLCONFIGDIR", str(root / "mpl_cache"))
    for name, value in CANARIES.items():
        monkeypatch.setenv(name, value)
    for name in list(os.environ):
        if name.startswith(("SANDBOX_LIMIT_", "SANDBOX_GVISOR_")):
            monkeypatch.delenv(name)
    monkeypatch.delenv("SANDBOX_RUNTIME", raising=False)
    # The blocklist is not what is under test (it is not a boundary, see INV-SBX-04).
    monkeypatch.setattr(
        execution.StreamingCodeExecutionHandler,
        "_validate_code_security",
        lambda self, code: True,
    )
    uploads: list[tuple[str, str]] = []
    tokens: list[str | None] = []

    async def upload(owner, filename, path, **kwargs):
        uploads.append((owner, filename))
        tokens.append(kwargs.get("upload_token"))
        return {"id": f"file_{len(uploads)}", "filename": filename}

    monkeypatch.setattr(execution, "upload_artifact", upload)
    return SimpleNamespace(root=root, uploads=uploads, tokens=tokens)


# =================================================================================================
# INV-SBX-01  Generated code never inherits the service's credentials
# =================================================================================================


@pytest.mark.invariant("INV-SBX-01")
def test_the_environment_of_generated_code_is_an_allowlist():
    environ = {
        **CANARIES,
        "PATH": "/usr/bin:/bin",
        "HOME": "/home/service",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "MPLCONFIGDIR": "/cache/mpl",
        "PYTHONPATH": "/service/lib",
        # Names that merely contain an allowed name are not allowed.
        "HOME_TOKEN": "canary-home-token",
        "PATH_SECRET": "canary-path-secret",
        "XPATH": "canary-xpath",
    }
    child = build_child_env(environ)
    assert set(child) == {
        "PATH",
        "HOME",
        "LANG",
        "LC_ALL",
        "MPLCONFIGDIR",
        "PYTHONPATH",
    }
    leaked = [name for name, value in child.items() if value.startswith("canary-")]
    assert not leaked, f"credentials reached the child: {leaked}"
    assert child["PATH"] == "/usr/bin:/bin"


@pytest.mark.invariant("INV-SBX-01")
def test_the_handler_hands_the_runtime_only_the_filtered_environment(service, reaper):
    spy = Spy(reaper)
    ended = execute(spy, "print('hello')", reaper=reaper)
    assert ended.errors == []
    env = spy.requests[0].env
    assert set(env) <= ALLOWED_CHILD_NAMES | {n for n in env if n.startswith("LC_")}
    assert not [
        name for name in env if name in CANARIES
    ], "a credential name reached it"
    values = set(CANARIES.values())
    assert not [name for name, value in env.items() if value in values]
    assert env["PATH"] == os.environ["PATH"], "the code still has the PATH it needs"


@pytest.mark.invariant("INV-SBX-01")
@pytest.mark.parametrize("runtime_name", ["none", "firejail"])
def test_the_legacy_runtimes_start_the_code_with_exactly_the_environment_they_were_given(
    runtime_name, tmp_path, monkeypatch
):
    calls = []

    async def exec_(*argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(pid=None)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", exec_)
    runtime = create_runtime({"SANDBOX_RUNTIME": runtime_name, **UNSAFE})
    given = {"PATH": "/usr/bin", "MPLCONFIGDIR": "/cache"}
    request = LaunchRequest(
        workspace=str(tmp_path),
        script=str(tmp_path / "s.py"),
        env=given,
        limits=runtime.limits,
    )
    asyncio.run(runtime.launch(request))
    argv, kwargs = calls[0]
    assert kwargs["env"] == given and kwargs["env"] is not os.environ
    assert kwargs["cwd"] == str(tmp_path)
    assert kwargs["start_new_session"] is True, "one process group per execution"
    assert argv[-3:] == ("python3", "-u", str(tmp_path / "s.py"))


@pytest.mark.invariant("INV-SBX-01")
def test_the_gvisor_guest_environment_adds_nothing_from_the_host(monkeypatch):
    host = {
        **CANARIES,
        "PATH": "/opt/py/bin:/usr/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "LD_LIBRARY_PATH": "/opt/py/lib",
        "VIRTUAL_ENV": "/opt/py",
        "HOME": "/home/service",
        "PYTHONPATH": "/service/lib",
        "MPLCONFIGDIR": "/service/mpl_cache",
        "TMPDIR": "/var/tmp/service",
    }
    guest = gvisor.guest_environment(host)
    assert set(guest) == {
        "PATH",
        "LANG",
        "LC_ALL",
        "LD_LIBRARY_PATH",
        "VIRTUAL_ENV",
        "HOME",
        "PWD",
        "TMPDIR",
        "MPLCONFIGDIR",
        "PYTHONDONTWRITEBYTECODE",
    }
    # The guest's own places, never the host's.
    assert guest["HOME"] == guest["PWD"] == "/workspace"
    assert guest["TMPDIR"] == "/tmp" and guest["MPLCONFIGDIR"] == "/tmp/matplotlib"
    assert not [n for n, v in guest.items() if v.startswith("canary-")]
    assert (
        gvisor.guest_environment(host, pythonpath="/opt/libs")["PYTHONPATH"]
        == "/opt/libs"
    )


@pytest.mark.invariant("INV-SBX-01")
def test_runsc_itself_starts_with_a_small_environment_of_its_own(monkeypatch, tmp_path):
    for name, value in CANARIES.items():
        monkeypatch.setenv(name, value)
    settings = gvisor.GVisorSettings(state_dir=str(tmp_path / "state"))
    env = gvisor.host_environment(settings)
    assert set(env) == {"PATH", "HOME", "TMPDIR"}
    assert env["HOME"] == settings.state_dir
    assert not [name for name in env if name in CANARIES]


# =================================================================================================
# INV-SBX-02  The runtime is chosen explicitly, and an unusable runtime refuses work
# =================================================================================================


@pytest.mark.invariant("INV-SBX-02")
@pytest.mark.parametrize(
    "environ,expected",
    [
        # gVisor is the default, and the only thing that nothing at all can select.
        ({}, ("gvisor", "default")),
        ({"SANDBOX_RUNTIME": ""}, ("gvisor", "default")),
        ({"SANDBOX_RUNTIME": "  "}, ("gvisor", "default")),
        ({"SANDBOX_RUNTIME": "gvisor"}, ("gvisor", "SANDBOX_RUNTIME")),
        ({"SANDBOX_RUNTIME": " GVisor "}, ("gvisor", "SANDBOX_RUNTIME")),
        # The retired switch chooses nothing, in either direction (GAP-21): an installation whose
        # file still says DISABLE_FIREJAIL=true gets the sandbox, not no sandbox.
        ({"DISABLE_FIREJAIL": "true"}, ("gvisor", "default")),
        ({"DISABLE_FIREJAIL": "TRUE"}, ("gvisor", "default")),
        ({"DISABLE_FIREJAIL": "false"}, ("gvisor", "default")),
        (
            {"SANDBOX_RUNTIME": "gvisor", "DISABLE_FIREJAIL": "true"},
            ("gvisor", "SANDBOX_RUNTIME"),
        ),
        # An unsafe runtime is honoured when it is named and acknowledged, and never otherwise.
        ({"SANDBOX_RUNTIME": "none", **UNSAFE}, ("none", "SANDBOX_RUNTIME")),
        ({"SANDBOX_RUNTIME": "firejail", **UNSAFE}, ("firejail", "SANDBOX_RUNTIME")),
        (
            {
                "SANDBOX_RUNTIME": " None ",
                UNSAFE_ACKNOWLEDGEMENT_VARIABLE: f" {UNSAFE_ACKNOWLEDGEMENT.upper()} ",
            },
            ("none", "SANDBOX_RUNTIME"),
        ),
        (
            {"SANDBOX_RUNTIME": "firejail", "DISABLE_FIREJAIL": "true", **UNSAFE},
            ("firejail", "SANDBOX_RUNTIME"),
        ),
        # The acknowledgement chooses nothing by itself.
        (dict(UNSAFE), ("gvisor", "default")),
    ],
)
def test_the_runtime_is_chosen_by_the_documented_table(environ, expected):
    assert resolve_runtime_name(environ) == expected
    runtime = create_runtime(environ)
    assert (runtime.name, runtime.isolating) == (
        expected[0],
        expected[0] != "none",
    )


@pytest.mark.invariant("INV-SBX-02")
def test_the_default_runtime_is_the_one_that_separates_tenants():
    assert DEFAULT_RUNTIME == "gvisor"
    default = create_runtime({})
    assert default.name == DEFAULT_RUNTIME
    assert default.isolating and default.tenant_isolated and default.host_isolated


@pytest.mark.invariant("INV-SBX-02", "INV-SBX-04")
@pytest.mark.parametrize("name", UNSAFE_RUNTIMES)
@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "true",
        "1",
        "yes",
        "i-understand",
        "generated-code-can-reach-the-host",
        UNSAFE_ACKNOWLEDGEMENT + "-and-more",
        UNSAFE_ACKNOWLEDGEMENT[:-1],
        "DISABLE_FIREJAIL",
    ],
)
def test_an_unsafe_runtime_is_refused_without_the_exact_acknowledgement(
    name, value, caplog
):
    # Whatever else is set: the retired switch and a runtime the operator named are no consent.
    environ = {"SANDBOX_RUNTIME": name, "DISABLE_FIREJAIL": "true"}
    if value is not None:
        environ[UNSAFE_ACKNOWLEDGEMENT_VARIABLE] = value
    with pytest.raises(IsolationConfigError, match=UNSAFE_ACKNOWLEDGEMENT_VARIABLE):
        resolve_runtime_name(environ)
    with pytest.raises(IsolationConfigError):
        create_runtime(environ)
    with caplog.at_level("ERROR"):
        state = startup_check(environ)
    # The client-facing status is fixed words; what to set is in the operator's log.
    assert state == {"state": "failed", "reason": selection.FAILED_CONFIGURATION}
    assert UNSAFE_ACKNOWLEDGEMENT_VARIABLE in caplog.text


@pytest.mark.invariant("INV-SBX-02")
def test_the_retired_switch_is_reported_and_chooses_nothing(caplog, tmp_path):
    environ = {"DISABLE_FIREJAIL": "true", "SANDBOX_RUNTIME": "none", **UNSAFE}
    with caplog.at_level("WARNING"):
        state = startup_check(environ)
    assert (
        "DISABLE_FIREJAIL" in caplog.text
    ), "an operator is told what it no longer does"
    assert state["runtime"] == "none", "the explicit choice is the one that runs"
    caplog.clear()
    # Only the switch: the runtime that is chosen is the default one (a runsc that is not there
    # keeps this offline), and the operator is told which.
    environ = {
        "DISABLE_FIREJAIL": "true",
        "SANDBOX_GVISOR_RUNSC": str(tmp_path / "no-such-runsc"),
        "SANDBOX_GVISOR_STATE_DIR": str(tmp_path / "state"),
    }
    with caplog.at_level("WARNING"):
        state = startup_check(environ)
    assert state["runtime"] == "gvisor", "the switch did not choose no sandbox"
    assert "DISABLE_FIREJAIL" in caplog.text and "gvisor" in caplog.text


@pytest.mark.invariant("INV-SBX-02")
@pytest.mark.parametrize("recorded", [True, False], ids=["recorded", "never-checked"])
@pytest.mark.parametrize(
    "setting",
    [
        {"SANDBOX_RUNTIME": "none"},
        {"SANDBOX_RUNTIME": "firejail", "DISABLE_FIREJAIL": "true"},
        {"SANDBOX_RUNTIME": "kata"},
        {"SANDBOX_LIMIT_MEMORY_MB": "lots"},
    ],
)
def test_a_configuration_the_sandbox_refuses_refuses_every_execution(
    service, monkeypatch, setting, recorded
):
    for name, value in setting.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(UNSAFE_ACKNOWLEDGEMENT_VARIABLE, raising=False)
    if recorded:
        state = startup_check()
        assert state == {"state": "failed", "reason": selection.FAILED_CONFIGURATION}
    else:
        # The handler does not depend on the start-up check having run: with no runtime of its
        # own it has nothing to launch.
        assert selection.status()["state"] == "unchecked"

    async def no_process(*argv, **kwargs):
        raise AssertionError("a process was started although the sandbox refused")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_process)
    socket = Socket()
    handler = execution.StreamingCodeExecutionHandler(OWNER, framed_stdout=True)
    assert handler.runtime is None, "there is no runtime to run the code in"
    asyncio.run(handler.execute_code_streaming(socket, "print('hello')", OWNER))
    assert socket.frames == [{"error": UNAVAILABLE}]
    assert socket.closes == 1
    assert not Path(handler.generated_files_dir).exists()


@pytest.mark.invariant("INV-SBX-02")
@pytest.mark.parametrize("name", ["kata", "firecracker", "docker", "gvisor2", "off"])
def test_an_unknown_runtime_is_an_error_and_not_a_fallback(name):
    with pytest.raises(IsolationConfigError):
        resolve_runtime_name({"SANDBOX_RUNTIME": name, **UNSAFE})
    with pytest.raises(IsolationConfigError):
        create_runtime({"SANDBOX_RUNTIME": name, **UNSAFE})
    state = startup_check({"SANDBOX_RUNTIME": name, **UNSAFE})
    assert state == {"state": "failed", "reason": selection.FAILED_CONFIGURATION}
    assert state["state"] == selection.status()["state"]


@pytest.mark.invariant("INV-SBX-02")
def test_a_runtime_that_cannot_start_refuses_every_execution(
    service, monkeypatch, tmp_path
):
    monkeypatch.setenv("SANDBOX_RUNTIME", "gvisor")
    monkeypatch.setenv("SANDBOX_GVISOR_RUNSC", str(tmp_path / "no-such-runsc"))
    monkeypatch.setenv("SANDBOX_GVISOR_STATE_DIR", str(tmp_path / "state"))
    state = startup_check()
    assert state["state"] == "failed" and state["runtime"] == "gvisor"

    async def no_process(*argv, **kwargs):
        raise AssertionError(
            "a process was started although the sandbox is unavailable"
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_process)
    socket = Socket()
    handler = execution.StreamingCodeExecutionHandler(OWNER, framed_stdout=True)
    assert handler.runtime.name == "gvisor", "the choice is not weakened by the failure"
    asyncio.run(handler.execute_code_streaming(socket, "print('hello')", OWNER))
    assert socket.frames == [{"error": UNAVAILABLE}]
    assert socket.closes == 1
    assert not Path(handler.generated_files_dir).exists()


class Broken(SandboxRuntime):
    """A runtime whose start-up check fails with the error it is given."""

    name = "broken"
    isolating = True

    def __init__(self, error):
        super().__init__(ResourceLimits())
        self.error = error

    def preflight(self):
        raise self.error

    async def launch(self, request):
        raise AssertionError("a start-up check launches nothing")


@pytest.mark.invariant("INV-SBX-02")
def test_a_failed_runtime_is_recorded_in_fixed_words_and_its_text_goes_to_the_log(
    monkeypatch, caplog
):
    # The status is what the rest of the service reads; the text of a failure (a path, what a
    # binary printed, a crash) is the operator's and is in the log, never in the status.
    with caplog.at_level("ERROR"):
        state = startup_check({"SANDBOX_RUNTIME": "CANARY-no-such-runtime"})
    assert state == {"state": "failed", "reason": selection.FAILED_CONFIGURATION}
    assert "SANDBOX_RUNTIME" in caplog.text
    cases = [
        (
            IsolationUnavailable("CANARY the binary said /srv/secret/path"),
            selection.FAILED_UNAVAILABLE,
        ),
        (
            RuntimeError("CANARY crashed at /srv/secret/path"),
            selection.FAILED_PREFLIGHT,
        ),
    ]
    for error, reason in cases:
        monkeypatch.setattr(
            selection, "create_runtime", lambda environ=None, e=error: Broken(e)
        )
        caplog.clear()
        with caplog.at_level("ERROR"):
            state = startup_check()
        assert state == {"state": "failed", "runtime": "broken", "reason": reason}
        assert "CANARY" not in json.dumps(selection.status())
        assert "CANARY" in caplog.text, "the operator reads the failure in the log"


@pytest.mark.invariant("INV-SBX-02")
def test_a_runtime_that_starts_is_ready(monkeypatch, tmp_path):
    state = startup_check({"SANDBOX_RUNTIME": "none", **UNSAFE})
    assert state["state"] == "ready" and state["runtime"] == "none"
    assert selection.status()["state"] == "ready"
    # A binary that is there but is not what it claims to be is not ready either.
    fake = tmp_path / "runsc"
    fake.write_text("#!/bin/sh\nexit 3\n")
    fake.chmod(0o755)
    environ = {
        "SANDBOX_RUNTIME": "gvisor",
        "SANDBOX_GVISOR_RUNSC": str(fake),
        "SANDBOX_GVISOR_STATE_DIR": str(tmp_path / "state"),
    }
    assert startup_check(environ)["state"] == "failed"


# =================================================================================================
# INV-SBX-03  The gVisor sandbox is closed by construction
# =================================================================================================


def specification(**changes):
    """The OCI specification of one execution, as the runtime builds it."""
    arguments = dict(
        rootfs="/state/rootfs/abc",
        workspace="/data/tenant/execution-1",
        script_name="script.py",
        python="/usr/bin/python3",
        guest_env={"PATH": "/usr/bin"},
        limits=HARDENED_LIMITS,
        binds=[
            gvisor.Bind("/usr", "dir"),
            gvisor.Bind("/etc/ld.so.cache", "file"),
            gvisor.Bind("/opt/venv", "dir"),
        ],
    )
    arguments.update(changes)
    return gvisor.build_oci_spec(**arguments)


@pytest.mark.invariant("INV-SBX-03")
def test_the_specification_mounts_only_what_the_code_needs():
    spec = specification()
    mounts = {m["destination"]: m for m in spec["mounts"]}
    assert len(mounts) == len(spec["mounts"]), "a destination is mounted twice"
    # Read-only host files at their own path, plus the one workspace the code may write to.
    binds = {d: m for d, m in mounts.items() if m["type"] == "bind"}
    assert set(binds) == {"/usr", "/etc/ld.so.cache", "/opt/venv", "/workspace"}
    for destination, mount in binds.items():
        if destination == "/workspace":
            assert mount["source"] == "/data/tenant/execution-1"
            assert "rw" in mount["options"] and "ro" not in mount["options"]
        else:
            assert mount["source"] == destination
            assert "ro" in mount["options"] and "rw" not in mount["options"]
        assert {"nosuid", "nodev"} <= set(mount["options"])
    # Everything else is the sandbox's own memory.
    assert mounts["/proc"]["type"] == "proc" and mounts["/proc"]["source"] == "proc"
    for destination in ("/dev", "/dev/shm", "/tmp"):
        assert mounts[destination]["type"] == "tmpfs"
        assert mounts[destination]["source"] == "tmpfs"
    assert "noexec" in mounts["/dev/shm"]["options"]
    assert f"size={HARDENED_LIMITS.tmp_bytes}" in mounts["/tmp"]["options"]
    # No part of the service, the host's configuration or another tenant is mounted.
    for forbidden in gvisor.FORBIDDEN_RO_ROOTS:
        if forbidden not in ("/dev", "/proc", "/tmp", "/workspace"):
            assert forbidden not in mounts
    assert spec["root"] == {"path": "/state/rootfs/abc", "readonly": True}


@pytest.mark.invariant("INV-SBX-03")
def test_the_guest_holds_no_privilege_and_has_no_network():
    spec = specification()
    process = spec["process"]
    assert process["noNewPrivileges"] is True
    assert process["terminal"] is False
    assert process["capabilities"] == {
        kind: []
        for kind in ("bounding", "effective", "inheritable", "permitted", "ambient")
    }
    namespaces = {n["type"] for n in spec["linux"]["namespaces"]}
    assert namespaces == {"pid", "ipc", "uts", "mount", "network"}
    settings = gvisor.GVisorSettings(state_dir="/state")
    for rootless in (False, True):
        command = gvisor.runsc_command(
            settings, bundle="/state/bundles/x", container_id="x", rootless=rootless
        )
        assert command[:2] == ["runsc", "--root"]
        assert "--network=none" in command, "the sandbox has no network"
        assert ("--rootless" in command) is rootless
        assert command[-4:] == ["run", "--bundle", "/state/bundles/x", "x"]
    delete = gvisor.runsc_command(
        settings, bundle="", container_id="x", rootless=True, action="delete"
    )
    assert delete[-3:] == ["delete", "--force", "x"] and "--network=none" in delete


@pytest.mark.invariant("INV-SBX-03")
def test_an_operator_cannot_mount_the_service_or_other_tenants_into_the_guest(tmp_path):
    roots = [
        r
        for r in ("/etc", "/proc", "/var", "/root", "/home", "/sys", "/run")
        if os.path.exists(r)
    ]
    assert len(roots) >= 4, "the host's own directories were not found"
    for root in roots:
        with pytest.raises(IsolationConfigError):
            gvisor.validate_ro_path(root)
        try:
            below = next(
                (e.path for e in os.scandir(root) if e.is_dir(follow_symlinks=False)),
                None,
            )
        except OSError:
            below = None  # a directory this user may not list, such as /root
        if below is not None:
            with pytest.raises(IsolationConfigError):
                gvisor.validate_ro_path(below)
    # A scratch directory under /tmp is forbidden too: it is where other tenants' work may be.
    scratch = tempfile.mkdtemp(dir="/tmp")
    try:
        with pytest.raises(IsolationConfigError):
            gvisor.validate_ro_path(scratch)
    finally:
        os.rmdir(scratch)
    with pytest.raises(IsolationConfigError):
        gvisor.validate_ro_path("/")
    with pytest.raises(IsolationConfigError):
        gvisor.validate_ro_path("usr/share")
    with pytest.raises(IsolationConfigError):
        gvisor.validate_ro_path("/usr/share/no-such-directory-0f3a")
    assert gvisor.validate_ro_path("/usr/share") == "/usr/share"
    with pytest.raises(IsolationConfigError):
        gvisor.gvisor_settings_from_env({"SANDBOX_GVISOR_RO_PATHS": "/usr/share:/etc"})
    with pytest.raises(IsolationConfigError):
        gvisor.gvisor_settings_from_env({"SANDBOX_GVISOR_PLATFORM": "kvmm"})
    assert gvisor.gvisor_settings_from_env(
        {"SANDBOX_GVISOR_RO_PATHS": "/usr/share"}
    ).extra_ro_paths == ("/usr/share",)


@pytest.mark.invariant("INV-SBX-03")
def test_the_root_skeleton_holds_no_host_data(tmp_path):
    root = tmp_path / "rootfs"
    root.mkdir()
    binds = [gvisor.Bind("/usr", "dir"), gvisor.Bind("/etc/ld.so.cache", "file")]
    gvisor.create_rootfs(str(root), binds, {"bin": "usr/bin"})
    files = sorted(
        str(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file() and not p.is_symlink()
    )
    assert files == [
        "etc/group",
        "etc/hosts",
        "etc/ld.so.cache",
        "etc/nsswitch.conf",
        "etc/passwd",
    ]
    assert (
        root / "etc" / "ld.so.cache"
    ).stat().st_size == 0, "a mount point, not a copy"
    users = {
        line.split(":")[0]
        for line in (root / "etc" / "passwd").read_text().splitlines()
    }
    assert users == {"root", "nobody"}
    assert os.readlink(root / "bin") == "usr/bin"


@pytest.mark.invariant("INV-SBX-03")
def test_the_default_mounts_are_the_interpreter_and_its_libraries_and_none_of_the_host(
    tmp_path,
):
    # A host with a merged /usr (bin and sbin are links), a real /lib, no /lib64, a fonts
    # directory and a linker cache in /etc, next to files that must never become visible.
    base = tmp_path.resolve()
    host = base / "host"
    (host / "usr").mkdir(parents=True)
    (host / "bin").symlink_to("usr/bin")
    (host / "sbin").symlink_to("usr/sbin")
    (host / "lib").mkdir()
    (host / "etc" / "fonts").mkdir(parents=True)
    (host / "etc" / "ld.so.cache").write_text("")
    for name in ("shadow", "passwd", "ssl"):
        (host / "etc" / name).write_text("host data")
    # A virtualenv whose interpreter lives in a base installation, and an operator's path.
    install = base / "install"
    (install / "bin").mkdir(parents=True)
    interpreter = install / "bin" / "python3"
    interpreter.write_text("#!/bin/sh\n")
    venv = base / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = install\n")
    (venv / "bin" / "python3").symlink_to(interpreter)
    wheels = base / "wheelhouse"
    wheels.mkdir()
    settings = gvisor.GVisorSettings(
        state_dir=str(base / "state"), extra_ro_paths=(str(wheels),)
    )

    binds = gvisor.read_only_binds(
        settings, str(venv / "bin" / "python3"), {}, host_root=str(host)
    )

    assert {(bind.path, bind.kind) for bind in binds} == {
        ("/usr", "dir"),
        ("/lib", "dir"),
        ("/etc/fonts", "dir"),
        ("/etc/ld.so.cache", "file"),
        (str(venv), "dir"),
        (str(install), "dir"),
        (str(wheels), "dir"),
    }
    paths = [bind.path for bind in binds]
    assert len(paths) == len(set(paths)), "a path is mounted twice"
    assert not set(paths) & set(gvisor.FORBIDDEN_RO_ROOTS)


class GVisorRig:
    """The gVisor runtime with ``runsc`` replaced by a recorder.

    Everything the runtime prepares on disk is real (the root skeleton, the bundle, the
    specification); only the process it would start is not.
    """

    def __init__(self, tmp_path, monkeypatch, limits=None):
        self.tmp_path = tmp_path
        self.prefix = (tmp_path / "python-prefix").resolve()
        (self.prefix / "bin").mkdir(parents=True)
        python = self.prefix / "bin" / "python3"
        python.write_text("#!/bin/sh\n")
        python.chmod(0o755)
        monkeypatch.setattr(gvisor, "find_python", lambda env: str(python))
        self.calls = []

        async def exec_(*argv, **kwargs):
            self.calls.append((list(argv), kwargs))

            async def wait():
                return 0

            return SimpleNamespace(pid=4242, stdout=None, wait=wait, returncode=0)

        monkeypatch.setattr(asyncio, "create_subprocess_exec", exec_)
        settings = gvisor.GVisorSettings(state_dir=str(tmp_path / "gvisor-state"))
        self.runtime = gvisor.GVisorRuntime(limits or HARDENED_LIMITS, settings)

    def launch(self, workspace_name="execution-1", *, shell=False, env=None):
        workspace = self.tmp_path / "tenants" / workspace_name
        workspace.mkdir(parents=True)
        script = workspace / "script.py"
        if not shell:
            script.write_text("print(1)\n")
        request = LaunchRequest(
            workspace=str(workspace),
            script="" if shell else str(script),
            env=env if env is not None else {"PATH": str(self.prefix / "bin")},
            limits=self.runtime.limits,
            shell=shell,
        )
        launched = asyncio.run(self.runtime.launch(request))
        argv, kwargs = self.calls[-1]
        bundle = Path(argv[argv.index("--bundle") + 1])
        return SimpleNamespace(
            launched=launched,
            argv=argv,
            kwargs=kwargs,
            bundle=bundle,
            spec=json.loads((bundle / "config.json").read_text()),
            workspace=workspace.resolve(),
        )


@pytest.mark.invariant("INV-SBX-01", "INV-SBX-03", "INV-SBX-04")
def test_a_launch_gives_runsc_a_private_bundle_and_a_small_environment(
    tmp_path, monkeypatch
):
    for name, value in CANARIES.items():
        monkeypatch.setenv(name, value)
    rig = GVisorRig(tmp_path, monkeypatch)
    run = rig.launch()
    # runsc's own environment and process group.
    assert run.kwargs["env"] == gvisor.host_environment(rig.runtime.settings)
    assert run.kwargs["start_new_session"] is True
    assert run.kwargs["cwd"] == str(run.bundle)
    assert run.launched.accounting_pid == 4242
    # The bundle and the specification are private to the service user.
    assert stat.S_IMODE(run.bundle.stat().st_mode) & 0o077 == 0
    assert stat.S_IMODE((run.bundle / "config.json").stat().st_mode) == 0o600
    # The specification mounts this execution's workspace and nothing of the host's data.
    writable = [
        m for m in run.spec["mounts"] if m["type"] == "bind" and "rw" in m["options"]
    ]
    assert [(m["destination"], m["source"]) for m in writable] == [
        ("/workspace", str(run.workspace))
    ]
    guest_env = dict(item.split("=", 1) for item in run.spec["process"]["env"])
    assert not [name for name in guest_env if name in CANARIES]
    assert guest_env["HOME"] == "/workspace"
    assert str(rig.prefix) in {
        m["source"] for m in run.spec["mounts"]
    }, "the interpreter's files"
    # Ending it deletes the sandbox and removes everything the runtime wrote for it.
    asyncio.run(run.launched.cleanup())
    assert not run.bundle.exists()
    assert rig.calls[1][0][-3:] == [
        "delete",
        "--force",
        run.launched.notes["container_id"],
    ]


@pytest.mark.invariant("INV-SBX-03")
def test_a_script_outside_the_workspace_is_not_started(tmp_path, monkeypatch):
    prefix = tmp_path / "python-prefix"
    (prefix / "bin").mkdir(parents=True)
    python = prefix / "bin" / "python3"
    python.write_text("#!/bin/sh\n")
    python.chmod(0o755)
    monkeypatch.setattr(gvisor, "find_python", lambda env: str(python))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    elsewhere = tmp_path / "elsewhere.py"
    elsewhere.write_text("print(1)\n")
    runtime = gvisor.GVisorRuntime(
        HARDENED_LIMITS, gvisor.GVisorSettings(state_dir=str(tmp_path / "state"))
    )
    request = LaunchRequest(
        workspace=str(workspace),
        script=str(elsewhere),
        env={"PATH": "/usr/bin"},
        limits=HARDENED_LIMITS,
    )
    with pytest.raises(IsolationUnavailable):
        asyncio.run(runtime.launch(request))
    bundles = tmp_path / "state" / "bundles"
    assert not bundles.exists() or list(bundles.iterdir()) == []


# =================================================================================================
# INV-SBX-04  Tenants are separated from each other and from the host
# =================================================================================================


@pytest.mark.invariant("INV-SBX-04")
def test_two_executions_share_no_writable_path(tmp_path, monkeypatch):
    rig = GVisorRig(tmp_path, monkeypatch)
    first = rig.launch("tenant-a-execution")
    second = rig.launch("tenant-b-execution")

    def writable(run):
        return {
            m["source"]
            for m in run.spec["mounts"]
            if m["type"] == "bind" and "rw" in m["options"]
        }

    assert writable(first) == {str(first.workspace)}
    assert writable(second) == {str(second.workspace)}
    assert not writable(first) & writable(second)
    # Scratch space is each sandbox's own memory, and the root is read-only for both.
    for run in (first, second):
        scratch = [
            m for m in run.spec["mounts"] if m["destination"] in ("/tmp", "/dev/shm")
        ]
        assert {m["type"] for m in scratch} == {"tmpfs"}
        assert run.spec["root"]["readonly"] is True
    assert first.bundle != second.bundle
    assert first.launched.notes["container_id"] != second.launched.notes["container_id"]


@pytest.mark.invariant("INV-SBX-04")
def test_the_workspaces_of_different_owners_and_runs_are_disjoint(tmp_path):
    base = tmp_path / "account_executions"
    one_off_a = Path(core_artifacts.create_workspace(str(base), "tenant-a"))
    one_off_a2 = Path(core_artifacts.create_workspace(str(base), "tenant-a"))
    one_off_b = Path(core_artifacts.create_workspace(str(base), "tenant-b"))
    run_a1 = Path(
        core_artifacts.create_workspace(str(base), "tenant-a", run_id="run-1")
    )
    run_a2 = Path(
        core_artifacts.create_workspace(str(base), "tenant-a", run_id="run-2")
    )
    run_b1 = Path(
        core_artifacts.create_workspace(str(base), "tenant-b", run_id="run-1")
    )
    paths = [one_off_a, one_off_a2, one_off_b, run_a1, run_a2, run_b1]
    assert len(set(paths)) == len(paths)
    for left in paths:
        for right in paths:
            if left != right:
                assert right not in left.parents, f"{right} is inside {left}"
    owner_a = hashlib.sha256(b"tenant-a").hexdigest()
    owner_b = hashlib.sha256(b"tenant-b").hexdigest()
    assert one_off_a.parent == base / owner_a and one_off_b.parent == base / owner_b
    assert run_a1.parent.parent == base / owner_a and run_a1.name == "files"
    assert run_a1.parent.name != run_a2.parent.name
    assert run_a1.parent.parent != run_b1.parent.parent, "the same run id of two owners"
    for path in paths + [base / owner_a, base / owner_b]:
        assert "tenant-" not in str(
            path.relative_to(base)
        ), "the owner's id is in the path"
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, f"{path} is not private"
    with pytest.raises(RuntimeError):
        core_artifacts.create_workspace(str(base), "")


@pytest.mark.invariant("INV-SBX-04")
def test_a_runtime_never_claims_more_isolation_than_it_has():
    flags = {
        name: (
            runtime.isolating,
            runtime.tenant_isolated,
            runtime.host_isolated,
        )
        for name in RUNTIME_NAMES
        for runtime in [create_runtime({"SANDBOX_RUNTIME": name, **UNSAFE})]
    }
    # ``none`` is the development mode. Firejail as it is used here applies a seccomp filter and
    # drops capabilities, but runs every tenant as the service user, in the host's filesystem
    # view (measured, specs/013-execution-sandbox/threat-model.md). gVisor is the only runtime
    # that gives a tenant a sandbox of its own.
    assert flags == {
        "none": (False, False, False),
        "firejail": (True, False, False),
        "gvisor": (True, True, True),
    }


@pytest.mark.invariant("INV-SBX-04")
def test_every_runtime_an_operator_can_select_separates_tenants():
    # GAP-22 (closed): what can be selected without the acknowledgement separates tenants. The
    # runtimes that do not are reachable only with it (see the test after the next one).
    selectable = {}
    for name in RUNTIME_NAMES:
        try:
            selectable[name] = create_runtime({"SANDBOX_RUNTIME": name})
        except IsolationConfigError:
            continue
    assert selectable, "something must be selectable without the acknowledgement"
    shared = [name for name, r in selectable.items() if not r.tenant_isolated]
    assert (
        not shared
    ), f"these runtimes let one tenant's code read another's files: {shared}"


@pytest.mark.invariant("INV-SBX-04")
def test_every_runtime_an_operator_can_select_hides_the_host_from_the_code():
    # GAP-23 (closed), the same rule for the host's files, processes and environment.
    open_host = []
    for name in RUNTIME_NAMES:
        try:
            runtime = create_runtime({"SANDBOX_RUNTIME": name})
        except IsolationConfigError:
            continue
        if not runtime.host_isolated:
            open_host.append(name)
    assert not open_host, f"these runtimes show the host to the code: {open_host}"


@pytest.mark.invariant("INV-SBX-04", "INV-SBX-02")
def test_the_runtimes_that_need_the_acknowledgement_are_exactly_the_unsafe_ones():
    # ``UNSAFE_RUNTIMES`` is written down, so this test is what keeps it equal to what each
    # runtime says about itself: a new runtime that does not separate tenants cannot be selected
    # without the acknowledgement, and one that does is not locked away behind it.
    unsafe = {
        name
        for name in RUNTIME_NAMES
        if is_unsafe(create_runtime({"SANDBOX_RUNTIME": name, **UNSAFE}))
    }
    assert unsafe == set(UNSAFE_RUNTIMES) == {"none", "firejail"}
    for name in RUNTIME_NAMES:
        needs = name in UNSAFE_RUNTIMES
        try:
            resolve_runtime_name({"SANDBOX_RUNTIME": name})
            refused = False
        except IsolationConfigError:
            refused = True
        assert refused is needs, name


@pytest.mark.invariant("INV-SBX-04")
def test_an_unsafe_runtime_says_so_when_it_starts_and_for_every_execution(
    service, reaper, caplog
):
    with caplog.at_level("WARNING"):
        state = startup_check({"SANDBOX_RUNTIME": "none", **UNSAFE})
    assert state["state"] == "ready" and state["unsafe"] is True
    assert "UNSAFE SANDBOX" in caplog.text
    assert UNSAFE_ACKNOWLEDGEMENT_VARIABLE in caplog.text

    class Unsafe(Spy):
        name = "spy-unsafe"
        tenant_isolated = False
        host_isolated = False

    caplog.clear()
    with caplog.at_level("WARNING"):
        ended = execute(Unsafe(reaper), "print('hello')", reaper=reaper)
        execute(Unsafe(reaper), "print('hello')", reaper=reaper)
    assert ended.errors == [], "an unsafe runtime still runs the code it was asked to"
    assert caplog.text.count("UNSAFE SANDBOX") == 2, "once for every execution"
    # An isolating runtime has nothing to warn about.
    caplog.clear()
    with caplog.at_level("WARNING"):
        execute(Spy(reaper), "print('hello')", reaper=reaper)
    assert "UNSAFE SANDBOX" not in caplog.text


# =================================================================================================
# INV-SBX-05  Limits are explicit, strict and hardened by default where the runtime is
# =================================================================================================

KNOBS = {
    "SANDBOX_LIMIT_WALL_SECONDS": ("wall_seconds", 1),
    "SANDBOX_LIMIT_CPU_SECONDS": ("cpu_seconds", 1),
    "SANDBOX_LIMIT_MEMORY_MB": ("memory_bytes", MIB),
    "SANDBOX_LIMIT_PROCESSES": ("processes", 1),
    "SANDBOX_LIMIT_FILE_SIZE_MB": ("file_size_bytes", MIB),
    "SANDBOX_LIMIT_OPEN_FILES": ("open_files", 1),
    "SANDBOX_LIMIT_TMP_MB": ("tmp_bytes", MIB),
    "SANDBOX_LIMIT_WORKSPACE_MB": ("workspace_bytes", MIB),
    "SANDBOX_LIMIT_OUTPUT_MB": ("output_bytes", MIB),
}


@pytest.mark.invariant("INV-SBX-05")
def test_the_hardened_runtime_starts_from_the_hardened_limits():
    limits = create_runtime({}).limits
    assert limits == create_runtime({"SANDBOX_RUNTIME": "gvisor"}).limits
    assert limits == HARDENED_LIMITS
    assert limits.describe() == {
        "wall_seconds": 300,
        "cpu_seconds": 300,
        "memory_bytes": 1024 * MIB,
        "processes": 256,
        "file_size_bytes": 256 * MIB,
        "open_files": 1024,
        "tmp_bytes": 256 * MIB,
        "workspace_bytes": 1024 * MIB,
        "output_bytes": 16 * MIB,
    }


@pytest.mark.invariant("INV-SBX-05")
@pytest.mark.parametrize("variable", sorted(KNOBS))
def test_a_limit_variable_replaces_its_limit_and_zero_removes_it(variable):
    field, factor = KNOBS[variable]
    others = {k: v for k, v in HARDENED_LIMITS.describe().items() if k != field}
    for raw, expected in (
        ("7", 7 * factor),
        (" 12 ", 12 * factor),
        ("0", None),
        ("unlimited", None),
        ("NONE", None),
    ):
        limits = limits_from_env({variable: raw}, HARDENED_LIMITS)
        assert getattr(limits, field) == expected, f"{variable}={raw!r}"
        assert {k: v for k, v in limits.describe().items() if k != field} == others
    # A blank value is no value: the default stays.
    assert limits_from_env({variable: "  "}, HARDENED_LIMITS) == HARDENED_LIMITS


@pytest.mark.invariant("INV-SBX-05", "INV-SBX-02")
@pytest.mark.parametrize("raw", ["abc", "-5", "1.5", "10MB", "1e3", "0x10", "512 MB"])
def test_a_malformed_limit_is_an_error_and_never_an_unlimited_sandbox(raw):
    for variable in KNOBS:
        with pytest.raises(IsolationConfigError):
            limits_from_env({variable: raw}, HARDENED_LIMITS)
    environ = {"SANDBOX_RUNTIME": "gvisor", "SANDBOX_LIMIT_MEMORY_MB": raw}
    with pytest.raises(IsolationConfigError):
        create_runtime(environ)
    assert (
        startup_check(environ)["state"] == "failed"
    ), "a typo must not start an open sandbox"


@pytest.mark.invariant("INV-SBX-05")
def test_a_limit_the_runtime_cannot_enforce_itself_is_reported():
    # Every runtime starts from the hardened limits, so what a runtime cannot set itself is
    # listed whatever the operator configured: ``none`` has no rlimit support at all and
    # Firejail has no size limit for /tmp (it has none of its own).
    assert selection.unenforced_limits(
        create_runtime({"SANDBOX_RUNTIME": "none", **UNSAFE})
    ) == [
        "cpu_seconds",
        "file_size_bytes",
        "open_files",
        "processes",
        "tmp_bytes",
    ]
    firejail = create_runtime({"SANDBOX_RUNTIME": "firejail", **UNSAFE})
    assert selection.unenforced_limits(firejail) == ["tmp_bytes"]
    assert selection.unenforced_limits(create_runtime({})) == []
    # A limit that the operator removes on purpose is not reported: it is not configured.
    off = create_runtime(
        {
            "SANDBOX_RUNTIME": "firejail",
            "SANDBOX_LIMIT_TMP_MB": "0",
            **UNSAFE,
        }
    )
    assert selection.unenforced_limits(off) == []


@pytest.mark.invariant("INV-SBX-05")
def test_the_limits_reach_the_sandbox_the_runtime_starts():
    spec = specification()
    rlimits = {r["type"]: (r["soft"], r["hard"]) for r in spec["process"]["rlimits"]}
    assert rlimits["RLIMIT_CORE"] == (0, 0), "no core dumps"
    for kind, value in (
        ("RLIMIT_NOFILE", HARDENED_LIMITS.open_files),
        ("RLIMIT_NPROC", HARDENED_LIMITS.processes),
        ("RLIMIT_FSIZE", HARDENED_LIMITS.file_size_bytes),
        ("RLIMIT_CPU", HARDENED_LIMITS.cpu_seconds),
    ):
        assert rlimits[kind] == (value, value)
    assert (
        rlimits["RLIMIT_AS"][0] >= HARDENED_LIMITS.memory_bytes
    ), "room for what is allowed"
    # A limit that is not set is not made up.
    bare = {
        r["type"] for r in specification(limits=ResourceLimits())["process"]["rlimits"]
    }
    assert bare == {"RLIMIT_CORE"}
    small = specification(limits=ResourceLimits(tmp_bytes=4 * MIB))
    sizes = {m["destination"]: m.get("options", []) for m in small["mounts"]}
    assert f"size={4 * MIB}" in sizes["/tmp"]


@pytest.mark.invariant("INV-SBX-05")
def test_the_limits_reach_firejail_and_none_is_made_up():
    limits = ResourceLimits(
        memory_bytes=512 * MIB,
        cpu_seconds=7,
        processes=8,
        file_size_bytes=4096,
        open_files=16,
    )

    def rlimits(options):
        return {
            option.split("=")[0]: int(option.split("=")[1])
            for option in options
            if option.startswith("--rlimit-")
        }

    set_by_firejail = rlimits(legacy.firejail_options("/workspace", limits))
    assert set_by_firejail["--rlimit-cpu"] == 7
    assert set_by_firejail["--rlimit-nproc"] == 8
    assert set_by_firejail["--rlimit-fsize"] == 4096
    assert set_by_firejail["--rlimit-nofile"] == 16
    assert set_by_firejail["--rlimit-as"] >= 512 * MIB, "room for what is allowed"
    assert not rlimits(
        legacy.firejail_options("/workspace", ResourceLimits())
    ), "a limit that is not set is not made up"


@pytest.mark.invariant("INV-SBX-05")
def test_the_default_configuration_of_every_runtime_is_limited():
    # GAP-24 (closed): no runtime starts unlimited, the unsafe ones included.
    unlimited = {}
    for name in RUNTIME_NAMES:
        limits = create_runtime({"SANDBOX_RUNTIME": name, **UNSAFE}).limits
        missing = [k for k, v in limits.describe().items() if v is None]
        if missing:
            unlimited[name] = missing
        assert limits == HARDENED_LIMITS, name
    assert not unlimited, f"limits that nothing sets by default: {unlimited}"


@pytest.mark.invariant("INV-SBX-05")
@pytest.mark.parametrize("name", RUNTIME_NAMES)
def test_an_operator_can_still_raise_or_remove_a_limit_of_any_runtime(name):
    environ = {
        "SANDBOX_RUNTIME": name,
        "SANDBOX_LIMIT_WALL_SECONDS": "30",
        "SANDBOX_LIMIT_OUTPUT_MB": "unlimited",
        **UNSAFE,
    }
    limits = create_runtime(environ).limits
    assert limits.wall_seconds == 30 and limits.output_bytes is None
    assert limits.memory_bytes == HARDENED_LIMITS.memory_bytes


# =================================================================================================
# INV-SBX-06  An execution that passes a limit is stopped, and the client is told in fixed words
# =================================================================================================


def streaming(limits, readline):
    """The handler's output loop over a fake process, without a workspace or a sandbox."""
    handler = execution.StreamingCodeExecutionHandler.__new__(
        execution.StreamingCodeExecutionHandler
    )
    handler.framed_stdout = True
    handler.active_processes = {}
    handler.limits = limits
    sent = []

    async def wait():
        return 0

    async def send_json(frame):
        sent.append(frame)

    async def send_text(text):
        sent.append(text)

    stdout = SimpleNamespace(read=lambda size: readline())
    process = SimpleNamespace(stdout=stdout, wait=wait)
    socket = SimpleNamespace(send_json=send_json, send_text=send_text)
    return handler, process, socket, sent


def stream(handler, process, socket, seconds=10):
    async def run():
        return await asyncio.wait_for(
            handler._stream_process_output(process, socket, "execution"), seconds
        )

    return asyncio.run(run())


@pytest.mark.invariant("INV-SBX-06")
def test_output_past_the_cap_stops_the_stream():
    # Ten lines of 600 kB: a stream with no cap delivers all of them and ends, and the test
    # fails on that instead of running out of memory.
    lines = iter([b"x" * 600_000 + b"\n"] * 10 + [b""])

    async def flood():
        return next(lines)

    handler, process, socket, sent = streaming(ResourceLimits(output_bytes=MIB), flood)
    with pytest.raises(LimitExceeded) as stopped:
        stream(handler, process, socket)
    assert stopped.value.limit == "output_bytes"
    assert stopped.value.message == "Execution stopped: it printed more than 1 MiB."
    delivered = "".join(frame["content"] for frame in sent)
    assert (
        delivered == "x" * 600_000 + "\n"
    ), "the output under the cap, nothing past it"
    # Exactly at the cap is allowed.
    lines = iter([b"x" * (MIB // 2 - 1) + b"\n"] * 2 + [b""])

    async def exact():
        return next(lines)

    handler, process, socket, sent = streaming(ResourceLimits(output_bytes=MIB), exact)
    assert stream(handler, process, socket) == 0
    assert sent[-1]["status"] == "process_complete"
    assert (
        "".join(frame["content"] for frame in sent[:-1])
        == ("x" * (MIB // 2 - 1) + "\n") * 2
    )


@pytest.mark.invariant("INV-SBX-06")
@pytest.mark.parametrize("behaviour", ["chatty", "silent"])
def test_a_run_past_its_wall_time_is_stopped_whatever_it_prints(behaviour):
    async def readline():
        await asyncio.sleep(0.05 if behaviour == "chatty" else 3600)
        return b"tick\n"

    handler, process, socket, sent = streaming(
        ResourceLimits(wall_seconds=0.3), readline
    )
    started = time.monotonic()
    with pytest.raises(LimitExceeded) as stopped:
        stream(handler, process, socket, seconds=5)
    assert stopped.value.limit == "wall_seconds"
    assert stopped.value.message == "Execution stopped: it ran longer than 0.3 seconds."
    assert time.monotonic() - started < 3, "the wall time is not the 30 s idle limit"


@pytest.mark.invariant("INV-SBX-06")
def test_the_words_of_a_limit_come_from_a_fixed_table():
    assert limit_words("wall_seconds", 300) == (
        "Execution stopped: it ran longer than 300 seconds."
    )
    assert limit_words("wall_seconds", 0.3) == (
        "Execution stopped: it ran longer than 0.3 seconds."
    )
    assert limit_words("output_bytes", 16 * MIB) == (
        "Execution stopped: it printed more than 16 MiB."
    )
    assert limit_words("memory_bytes", 1024 * MIB) == (
        "Execution stopped: it used more than 1024 MiB of memory."
    )
    assert limit_words("workspace_bytes", 2 * MIB) == (
        "Execution stopped: its files grew past 2 MiB."
    )
    # A name or a number that is not the sandbox's own gets the generic sentence and none of
    # the text it came with.
    for limit, value in (
        ("/srv/secret/path", 1),
        ("memory_bytes", "CANARY /srv/secret"),
        ("wall_seconds", "CANARY /srv/secret"),
        ("memory_bytes", True),
        ("memory_bytes", None),
    ):
        assert limit_words(limit, value) == STOPPED_WORDS
    stopped = LimitExceeded("workspace_bytes", 2 * MIB)
    assert (stopped.limit, stopped.value) == ("workspace_bytes", 2 * MIB)
    assert stopped.message == str(stopped) == limit_words("workspace_bytes", 2 * MIB)


@pytest.mark.invariant("INV-SBX-06", "PI-14")
def test_the_client_reads_the_words_of_the_limit_and_never_the_text_of_the_exception(
    service, reaper, monkeypatch
):
    class Forged(LimitExceeded):
        def __init__(self):
            super().__init__("memory_bytes", 2 * MIB)
            self.message = "CANARY detail at /srv/secret/path"
            self.args = (self.message,)

    async def stopped(self, process, websocket, execution_id):
        raise Forged()

    monkeypatch.setattr(
        execution.StreamingCodeExecutionHandler, "_stream_process_output", stopped
    )
    ended = execute(Spy(reaper), "print('hello')", reaper=reaper)
    assert_fixed_words(ended, [limit_words("memory_bytes", 2 * MIB)])
    assert "secret" not in json.dumps(ended.frames)
    assert_nothing_left(ended)


def write_proc(root: Path, pid: int, *, children=(), smaps=None, statm=None):
    task = root / str(pid) / "task" / str(pid)
    task.mkdir(parents=True)
    (task / "children").write_text(" ".join(str(c) for c in children))
    if smaps is not None:
        (root / str(pid) / "smaps_rollup").write_text(smaps)
    if statm is not None:
        (root / str(pid) / "statm").write_text(statm)


def rollup(rss, pss, anon=None, shmem=None):
    """A ``smaps_rollup`` file; sizes in MiB."""
    lines = ["00400000-7ffc00000000 ---p 00000000 00:00 0   [rollup]"]
    lines.append(f"Rss:            {rss * 1024} kB")
    lines.append(f"Pss:            {pss * 1024} kB")
    if anon is not None:
        lines.append(f"Pss_Anon:       {anon * 1024} kB")
    if shmem is not None:
        lines.append(f"Pss_Shmem:      {shmem * 1024} kB")
    return "\n".join(lines) + "\n"


def pages(mib):
    return f"0 {mib * MIB // watchdog.PAGE_SIZE} 0 0 0 0 0\n"


@pytest.mark.invariant("INV-SBX-06")
def test_memory_shared_between_the_processes_of_one_sandbox_is_charged_once(tmp_path):
    # A program may be several host processes that map the same 600 MiB: each one reports them
    # as resident, and each one's proportional share is a quarter of them.
    proc = tmp_path / "proc"
    tree = {100: (101, 102), 101: (103,), 102: (), 103: ()}
    for pid, children in tree.items():
        write_proc(
            proc,
            pid,
            children=children,
            smaps=rollup(rss=610, pss=170, anon=10, shmem=150),
            statm=pages(610),
        )
    assert sorted(watchdog.process_tree(100, proc)) == [100, 101, 102, 103]
    assert watchdog.tree_charged_bytes(100, proc) == 4 * 160 * MIB
    assert (
        watchdog.tree_resident_bytes(100, proc) == 4 * 610 * MIB
    ), "what would be wrongly summed"
    # Hosts without the anonymous and shared fields charge the proportional size, and hosts
    # without smaps_rollup charge what is resident.
    write_proc(proc, 200, smaps=rollup(rss=300, pss=120), statm=pages(300))
    assert watchdog.tree_charged_bytes(200, proc) == 120 * MIB
    write_proc(proc, 300, statm=pages(300))
    assert watchdog.charged_bytes(300, proc) == 300 * MIB
    assert (
        watchdog.charged_bytes(999, proc) == 0
    ), "a process that is gone is charged nothing"

    # The watchdog stops a sandbox for what it is charged, not for what its processes show.
    def watch(limit):
        return ResourceWatchdog(
            pid=100,
            on_violation=lambda violation: None,
            memory_bytes=limit,
            proc_root=proc,
        ).check_once()

    assert watch(4 * 160 * MIB) is None, "a sandbox within its limit is left alone"
    assert watch(4 * 160 * MIB - 1).limit == "memory_bytes"


@pytest.mark.invariant("INV-SBX-06")
def test_what_gvisor_keeps_for_its_guest_is_charged_by_the_size_of_its_file(tmp_path):
    """Two processes run each address space of the guest and both show all of it, and what a
    program shares may stand in none of them. The file has each page once."""
    proc = tmp_path / "proc"
    write_proc(proc, 100, children=(101, 102), smaps=rollup(20, 9, 4, 5))
    write_proc(proc, 101, children=(), smaps=rollup(20, 9, 4, 5))
    write_proc(proc, 102, children=(103,), smaps=rollup(210, 203, 3, 200))
    write_proc(proc, 103, children=(), smaps=rollup(210, 203, 3, 200))
    (proc / "100" / "fd").mkdir()
    (proc / "100" / "fd" / "0").write_text("no link: a file that was closed meanwhile")
    assert watchdog.tree_charged_bytes(100, proc) == (4 + 5 + 4 + 5 + 2 * 203) * MIB
    # a real file in memory of this process, as the one of gVisor's; 102 has ended meanwhile
    (proc / "103" / "fd").symlink_to(f"/proc/{os.getpid()}/fd")
    ordinary, guest = os.memfd_create("ordinary"), os.memfd_create("runsc-memory")
    try:
        os.write(ordinary, b"x" * MIB)
        os.write(guest, b"x" * (6 * MIB))
        os.ftruncate(
            guest, 900 * MIB
        )  # what the guest may address is not what it holds
        held = os.fstat(guest).st_blocks * 512
        assert 6 * MIB <= held < 9 * MIB
        charged = watchdog.tree_charged_bytes(100, proc)
        assert charged == held + (4 + 4 + 3 + 3) * MIB
    finally:
        os.close(ordinary)
        os.close(guest)


@pytest.mark.invariant("INV-SBX-06")
def test_the_watchdog_stops_a_sandbox_past_its_memory_or_its_workspace_limit(tmp_path):
    proc = tmp_path / "proc"
    write_proc(proc, 100, smaps=rollup(rss=700, pss=700, anon=640, shmem=0))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "data.bin").write_bytes(b"x" * (3 * MIB))

    def watch(memory=None, files=None):
        return ResourceWatchdog(
            pid=100,
            on_violation=lambda violation: None,
            memory_bytes=memory,
            workspace=str(workspace),
            workspace_bytes=files,
            proc_root=proc,
        ).check_once()

    assert watch() is None
    assert watch(memory=640 * MIB) is None, "exactly at the limit is within it"
    over = watch(memory=640 * MIB - 1)
    assert over.limit == "memory_bytes"
    assert over.message == "Execution stopped: it used more than 639 MiB of memory."
    assert watch(files=3 * MIB + 4096) is None
    over = watch(files=2 * MIB)
    assert over.limit == "workspace_bytes"
    assert over.message == "Execution stopped: its files grew past 2 MiB."
    assert tree_usage(str(workspace)) >= 3 * MIB


@pytest.mark.invariant("INV-SBX-06")
def test_a_long_walk_through_a_workspace_does_not_hold_up_the_look_at_the_memory(
    tmp_path, monkeypatch
):
    proc = tmp_path / "proc"
    write_proc(proc, 100, smaps=rollup(rss=64, pss=64, anon=64, shmem=0))
    told = threading.Event()
    seen: list = []

    def long_walk(path, limit_bytes):
        # the memory passes its limit after the walk has begun, and is seen before it ends
        (proc / "100" / "smaps_rollup").write_text(
            rollup(rss=700, pss=700, anon=700, shmem=0)
        )
        told.wait(5)
        return limit_bytes + 1

    monkeypatch.setattr(watchdog, "tree_usage", long_walk)

    async def play():
        def on_violation(violation):
            seen.append(violation.limit)
            told.set()

        check = ResourceWatchdog(
            pid=100,
            on_violation=on_violation,
            memory_bytes=640 * MIB,
            workspace=str(tmp_path),
            workspace_bytes=MIB,
            interval=0.02,
            workspace_interval=0.01,
            proc_root=proc,
        )
        check.start()
        # Both looks end by themselves once a limit is passed, and one limit is told, not two.
        await asyncio.wait_for(asyncio.gather(*check._tasks), 30)
        return check

    check = asyncio.run(play())
    assert (check.violation.limit, seen) == ("memory_bytes", ["memory_bytes"])


@pytest.mark.invariant("INV-SBX-06", "INV-SBX-07")
def test_a_link_in_the_workspace_is_never_followed_when_its_size_is_measured(tmp_path):
    big = tmp_path / "elsewhere"
    big.mkdir()
    (big / "data.bin").write_bytes(b"x" * (3 * MIB))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "to-big-dir").symlink_to(big, target_is_directory=True)
    (workspace / "to-big-file").symlink_to(big / "data.bin")
    (workspace / "loop").symlink_to(".")
    assert tree_usage(str(workspace)) < MIB
    check = ResourceWatchdog(
        pid=os.getpid(),
        on_violation=lambda violation: None,
        workspace=str(workspace),
        workspace_bytes=MIB,
    )
    assert check.check_once() is None


# =================================================================================================
# INV-SBX-07  A workspace is disposed of completely, whatever the code left in it
# =================================================================================================


def hostile_tree(root: Path, victim: Path):
    """What code can leave behind: a directory with no permission bits, links into another
    tenant's files, a link loop, and a tree deeper than the interpreter's recursion limit.
    """
    root.mkdir(parents=True)
    locked = root / "locked"
    locked.mkdir()
    (locked / "inner.txt").write_text("x")
    locked.chmod(0)
    (root / "to-victim-dir").symlink_to(victim, target_is_directory=True)
    (root / "to-victim-file").symlink_to(victim / "secret.txt")
    (root / "dangling").symlink_to("missing-target")
    (root / "loop").symlink_to(".")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for _ in range(sys.getrecursionlimit() + 200):
            os.mkdir("d", dir_fd=fd)
            deeper = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = deeper
    finally:
        os.close(fd)


@pytest.fixture
def victim(tmp_path):
    """Another tenant's workspace, which nothing that is removed may touch."""
    path = tmp_path / "other-tenant" / "execution-victim"
    path.mkdir(parents=True)
    (path / "secret.txt").write_text("TENANT-B-SECRET")
    return path


def assert_untouched(victim: Path):
    assert victim.is_dir()
    assert (victim / "secret.txt").read_text() == "TENANT-B-SECRET"


@pytest.mark.invariant("INV-SBX-07")
def test_a_hostile_tree_is_removed_completely_and_nothing_it_links_to_is_touched(
    tmp_path, victim
):
    tree = tmp_path / "workspace"
    hostile_tree(tree, victim)
    assert remove_tree(tree) is True
    assert not tree.exists() and not os.path.lexists(tree)
    assert_untouched(victim)


@pytest.mark.invariant("INV-SBX-07")
def test_a_link_in_place_of_a_workspace_is_removed_and_not_followed(tmp_path, victim):
    link = tmp_path / "workspace-link"
    link.symlink_to(victim, target_is_directory=True)
    assert remove_tree(link) is True
    assert not os.path.lexists(link)
    assert_untouched(victim)
    assert remove_tree(tmp_path / "never-existed") is True, "gone is gone"


@pytest.mark.invariant("INV-SBX-07")
def test_a_workspace_that_cannot_be_removed_is_reported_and_not_raised(
    tmp_path, monkeypatch
):
    tree = tmp_path / "workspace"
    (tree / "stuck").mkdir(parents=True)
    (tree / "stuck" / "inner.txt").write_text("x")
    real_rmdir = os.rmdir

    def refusing(path, *args, **kwargs):
        if os.fspath(path) == "stuck":
            raise PermissionError(1, "the directory cannot be removed")
        return real_rmdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "rmdir", refusing)
    assert remove_tree(tree) is False
    assert (tree / "stuck").is_dir(), "what could not be removed is still there"


@pytest.mark.invariant("INV-SBX-07")
def test_the_sweepers_remove_what_a_request_could_not_and_leave_the_rest(
    tmp_path, monkeypatch, victim
):
    monkeypatch.setattr(run_workspaces, "namespace_idle", lambda **_: True)
    if not shutil.rmtree.avoids_symlink_attacks:
        pytest.skip("this platform cannot remove trees without following links")
    base = tmp_path / "account_executions"
    owner = base / hashlib.sha256(b"tenant-a").hexdigest()
    old_run = owner / ("run-" + hashlib.sha256(b"old").hexdigest())
    new_run = owner / ("run-" + hashlib.sha256(b"new").hexdigest())
    old_execution = owner / "execution-old"
    new_execution = owner / "execution-new"
    hostile_tree(old_run / "files", victim)
    hostile_tree(old_execution, victim)
    (new_run / "files").mkdir(parents=True)
    new_execution.mkdir()
    now = time.time()
    long_ago = now - run_workspaces.RETENTION_SECONDS - 3600
    os.utime(old_run, (long_ago, long_ago), follow_symlinks=False)
    os.utime(old_execution, (now - 7200, now - 7200), follow_symlinks=False)
    assert run_workspaces.sweep_idle_workspaces(base, now=now) == 1
    assert not old_run.exists() and new_run.exists()
    assert run_workspaces.sweep_leftover_executions(base, now=now) == 1
    assert not old_execution.exists() and new_execution.exists()
    assert_untouched(victim)
    # A removal that fails is not counted, and what is left is found again by the next sweep.
    stuck = owner / "execution-stuck"
    (stuck / "locked").mkdir(parents=True)
    os.utime(stuck, (now - 7200, now - 7200), follow_symlinks=False)
    real_rmdir = os.rmdir

    def refusing(path, *args, **kwargs):
        if os.fspath(path) == "locked":
            raise PermissionError(1, "refused")
        return real_rmdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "rmdir", refusing)
    assert run_workspaces.sweep_leftover_executions(base, now=now) == 0
    assert stuck.exists()
    monkeypatch.setattr(os, "rmdir", real_rmdir)
    os.utime(stuck, (now - 7200, now - 7200), follow_symlinks=False)
    assert run_workspaces.sweep_leftover_executions(base, now=now) == 1
    assert not stuck.exists()


@pytest.mark.invariant("INV-SBX-07")
def test_a_shells_leftover_directory_goes_once_no_shell_can_still_use_it(
    tmp_path, monkeypatch, victim, caplog
):
    """A crash or a restart leaves a shell's directory behind, and nothing else removes it: the
    service's own sweep does, at its start and then each minute, and its log only counts."""
    from sandbox import main

    if not shutil.rmtree.avoids_symlink_attacks:
        pytest.skip("this platform cannot remove trees without following links")
    monkeypatch.setattr(run_workspaces, "namespace_idle", lambda **_: True)
    # twice the time after which a shell that nobody uses ends
    kept = run_workspaces.SHELL_RETENTION_SECONDS
    assert kept == 2 * shell_session.IDLE_TIMEOUT_SECONDS
    sessions = tmp_path / "sessions"
    owner = sessions / hashlib.sha256(b"tenant-a").hexdigest()
    left, fresh, file_of = (
        owner / name for name in ("execution-left", "execution-fresh", "kept-files")
    )
    hostile_tree(left, victim)
    fresh.mkdir()
    file_of.mkdir()
    now = time.time()
    for path, age in ((left, kept + 5), (fresh, kept - 60), (file_of, kept + 5)):
        os.utime(path, (now - age, now - age), follow_symlinks=False)

    async def one_pass(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(main, "SESSIONS_BASE_DIR", str(sessions))
    monkeypatch.setattr(main.asyncio, "sleep", one_pass)
    monkeypatch.chdir(tmp_path)

    def swept():
        caplog.clear()
        with caplog.at_level("INFO", logger=main.logger.name):
            with pytest.raises(asyncio.CancelledError):
                asyncio.run(main._workspace_sweeper())
        return [
            (record.levelname, record.getMessage())
            for record in caplog.records
            if record.name == main.logger.name
        ]

    words = "Residual shell workspace sweep: removed={} failed={}"
    # A removal that fails is counted as one, and what it leaves is found again.
    real_rmdir = os.rmdir

    def refusing(path, *args, **kwargs):
        if os.fspath(path) == "locked":
            raise PermissionError(1, "refused")
        return real_rmdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "rmdir", refusing)
    assert swept() == [("WARNING", words.format(0, 1))]
    assert left.exists()
    monkeypatch.setattr(os, "rmdir", real_rmdir)
    os.utime(left, (now - kept - 5, now - kept - 5), follow_symlinks=False)
    assert swept() == [("INFO", words.format(1, 0))]
    assert not left.exists() and fresh.is_dir() and file_of.is_dir()
    assert_untouched(victim)
    assert swept() == []


@pytest.mark.invariant("INV-SBX-07")
def test_the_erasure_drain_removes_a_hostile_tree_and_refuses_when_it_cannot(
    tmp_path, monkeypatch, victim
):
    monkeypatch.setattr(account_drain, "namespace_idle", lambda *a, **k: True)
    if not shutil.rmtree.avoids_symlink_attacks:
        pytest.skip("this platform cannot remove trees without following links")
    digest = hashlib.sha256(b"tenant-a").hexdigest()
    executions, sessions = tmp_path / "account_executions", tmp_path / "sessions"
    hostile_tree(executions / digest / "run-x" / "files", victim)
    hostile_tree(sessions / digest, victim)
    unrelated = executions / hashlib.sha256(b"tenant-b").hexdigest()
    unrelated.mkdir()
    account_drain.drain_account("tenant-a", roots=(executions, sessions))
    assert not (executions / digest).exists() and not (sessions / digest).exists()
    assert unrelated.is_dir(), "another account's workspace is not drained"
    assert_untouched(victim)
    # An account whose workspace cannot be removed is not reported as drained.
    (executions / digest / "stuck").mkdir(parents=True)
    real_rmdir = os.rmdir

    def refusing(path, *args, **kwargs):
        if os.fspath(path) == "stuck":
            raise PermissionError(1, "refused")
        return real_rmdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "rmdir", refusing)
    with pytest.raises(account_drain.DrainBlocked):
        account_drain.drain_account("tenant-a", roots=(executions, sessions))


# =================================================================================================
# INV-SBX-08  Firejail starts only with options the installed Firejail accepts
# =================================================================================================


@pytest.mark.invariant("INV-SBX-08")
def test_the_firejail_options_never_use_the_forms_firejail_rejects(tmp_path):
    options = legacy.firejail_options(str(tmp_path), ResourceLimits())
    # Firejail 0.9.72 answers a bare `--net` with "invalid --net command line option" and a bare
    # `--env=NAME` with "invalid --env setting": the argument list of GAP-20 could not start code.
    assert "--net" not in options
    assert not [option for option in options if re.fullmatch(r"--env=[^=]*", option)]
    assert "--net=none" in options, "no network"
    assert options[:3] == ["--quiet", f"--private={tmp_path}", "--noprofile"]
    assert {"--seccomp", "--caps.drop=all", "--nogroups"} <= set(options)
    assert not [option for option in options if option.startswith("--rlimit")]
    limited = legacy.firejail_options(
        str(tmp_path),
        ResourceLimits(
            memory_bytes=100,
            cpu_seconds=7,
            processes=9,
            file_size_bytes=11,
            open_files=13,
        ),
    )
    assert "--rlimit-cpu=7" in limited and "--rlimit-nproc=9" in limited
    assert "--rlimit-fsize=11" in limited and "--rlimit-nofile=13" in limited
    assert any(option.startswith("--rlimit-as=") for option in limited)
    argv = legacy.firejail_argv(
        str(tmp_path), ["python3", "-u", "s.py"], ResourceLimits()
    )
    assert argv[0] == "firejail" and argv[-3:] == ["python3", "-u", "s.py"]


@pytest.mark.invariant("INV-SBX-08")
def test_a_firejail_that_rejects_its_options_makes_the_runtime_unavailable(monkeypatch):
    runs = []

    def run(argv, **kwargs):
        runs.append((list(argv), kwargs))
        if "--version" in argv:
            return SimpleNamespace(
                stdout="firejail version 0.9.72\n", stderr="", returncode=0
            )
        return SimpleNamespace(
            stdout="", stderr="Error: invalid --net command line option\n", returncode=1
        )

    monkeypatch.setattr(legacy.shutil, "which", lambda name: "/usr/bin/firejail")
    monkeypatch.setattr(legacy.subprocess, "run", run)
    runtime = create_runtime({"SANDBOX_RUNTIME": "firejail", **UNSAFE})
    with pytest.raises(IsolationUnavailable, match="rejected its launch options"):
        runtime.preflight()
    launch_options = runs[1][0]
    assert "--net=none" in launch_options and launch_options[-1] == "true"
    # The same check, at startup, refuses the executions instead of running them unsandboxed.
    assert startup_check({"SANDBOX_RUNTIME": "firejail", **UNSAFE})["state"] == "failed"

    def accepting(argv, **kwargs):
        return SimpleNamespace(
            stdout="firejail version 0.9.72\n", stderr="", returncode=0
        )

    monkeypatch.setattr(legacy.subprocess, "run", accepting)
    report = runtime.preflight()
    assert (
        report["runtime"] == "firejail"
        and report["version"] == "firejail version 0.9.72"
    )
    assert startup_check({"SANDBOX_RUNTIME": "firejail", **UNSAFE})["state"] == "ready"
    monkeypatch.setattr(legacy.shutil, "which", lambda name: None)
    with pytest.raises(IsolationUnavailable):
        runtime.preflight()
    assert startup_check({"SANDBOX_RUNTIME": "firejail", **UNSAFE})["state"] == "failed"


@pytest.mark.invariant("INV-SBX-08")
def test_the_firejail_runtime_starts_the_code_through_the_checked_argument_list(
    tmp_path, monkeypatch
):
    calls = []

    async def exec_(*argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(pid=None)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", exec_)
    runtime = create_runtime({"SANDBOX_RUNTIME": "firejail", **UNSAFE})
    request = LaunchRequest(
        workspace=str(tmp_path),
        script=str(tmp_path / "s.py"),
        env={},
        limits=runtime.limits,
    )
    asyncio.run(runtime.launch(request))
    assert list(calls[0]) == legacy.firejail_argv(
        str(tmp_path), ["python3", "-u", str(tmp_path / "s.py")], runtime.limits
    )


# =================================================================================================
# INV-SBX-09  The configuration and the image the platform ships run gVisor
# =================================================================================================

SANDBOX_SETTINGS = (
    "DISABLE_FIREJAIL",
    "SANDBOX_RUNTIME",
    UNSAFE_ACKNOWLEDGEMENT_VARIABLE,
)
GENERATED = {
    "apps/core/.env.example": "env",
    "apps/core/env.example": "env",
    "packages/platform/projectdavid_platform/.env.example": "env",
    "apps/core/src/api/entities_api/cli/docker_manager.py": "python",
    "packages/platform/projectdavid_platform/start_orchestration.py": "python",
}


def env_assignments(path: Path) -> dict[str, str]:
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, _, value = line.partition("=")
            if name.strip() in SANDBOX_SETTINGS:
                found[name.strip()] = value.split("#")[0].strip().strip("\"'")
    return found


def python_defaults(path: Path) -> dict[str, str]:
    found = {}
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values):
            if (
                isinstance(key, ast.Constant)
                and key.value in SANDBOX_SETTINGS
                and isinstance(value, ast.Constant)
                and isinstance(value.value, str)
            ):
                found[key.value] = value.value
    return found


@pytest.mark.invariant("INV-SBX-09")
def test_the_configuration_the_platform_generates_selects_an_isolating_runtime(
    code_root,
):
    # GAP-21 (closed): every configuration a new installation gets names gVisor, never an unsafe
    # runtime and never the acknowledgement that unlocks one.
    checked, weak = [], []
    for relative, kind in GENERATED.items():
        path = code_root / relative
        if not path.is_file():
            continue  # a mutant copy carries only the code trees, not the example files
        settings = (env_assignments if kind == "env" else python_defaults)(path)
        checked.append(relative)
        if settings.get("SANDBOX_RUNTIME") != DEFAULT_RUNTIME:
            weak.append(f"{relative} does not name {DEFAULT_RUNTIME}: {settings}")
            continue
        if UNSAFE_ACKNOWLEDGEMENT_VARIABLE in settings:
            weak.append(f"{relative} carries the acknowledgement of an unsafe runtime")
        if "DISABLE_FIREJAIL" in settings:  # retired: it chooses nothing any more
            weak.append(f"{relative} still writes the retired DISABLE_FIREJAIL")
        try:
            runtime = create_runtime(settings)
        except IsolationConfigError as error:
            weak.append(f"{relative} is refused by the sandbox: {error}")
            continue
        if not (
            runtime.isolating and runtime.tenant_isolated and runtime.host_isolated
        ):
            weak.append(f"{relative} selects {runtime.name}")
    if len(checked) < 3:
        pytest.fail(f"the generated configurations were not found: {checked}")
    assert not weak, "; ".join(weak)


def dockerfile_args(text: str) -> dict[str, str]:
    return dict(re.findall(r"^ARG (\w+)=(\S+)$", text, flags=re.MULTILINE))


@pytest.mark.invariant("INV-SBX-09")
def test_the_sandbox_image_installs_the_runtime_that_the_default_selects(code_root):
    text = (code_root / "apps/core/docker/sandbox/Dockerfile").read_text(
        encoding="utf-8"
    )
    args = dockerfile_args(text)
    assert args.get("INSTALL_GVISOR") == "true", "the default image has no gVisor in it"
    assert re.fullmatch(
        r"\d{8}\.\d+", args.get("GVISOR_RELEASE", "")
    ), "a pinned release"
    for arch in ("X86_64", "AARCH64"):
        digest = args.get(f"GVISOR_SHA512_{arch}", "")
        assert re.fullmatch(r"[0-9a-f]{128}", digest), f"{arch} bundle is not pinned"
    # The bundle is checked against its digest before anything from it is unpacked or run, and
    # what the install leaves must be a runsc that starts.
    install = text[text.index('if [ "${INSTALL_GVISOR}" = "true" ]') :]
    install = install[: install.index("fi\n")]
    assert install.index("sha512sum -c") < install.index("tar -x"), "check, then unpack"
    assert "ln -s /opt/gvisor/runsc /usr/local/bin/runsc" in install
    assert "runsc --version" in install
    # The workflow that runs the real runtimes installs the same bundle.
    workflow = code_root / ".github/workflows/sandbox-isolation.yml"
    if workflow.is_file():
        pins = dict(
            re.findall(
                r"^\s+(GVISOR_\w+): \"?([0-9a-z.]+)\"?$",
                workflow.read_text(encoding="utf-8"),
                flags=re.MULTILINE,
            )
        )
        assert pins["GVISOR_RELEASE"] == args["GVISOR_RELEASE"]
        assert pins["GVISOR_SHA512_X86_64"] == args["GVISOR_SHA512_X86_64"]


@pytest.mark.invariant("INV-SBX-09")
def test_no_release_build_leaves_gvisor_out_of_the_image(code_root):
    # FR-014: the release and CI workflows once passed INSTALL_GVISOR=false, and the released
    # image had no runtime (1f9fd12). The image's own defaults decide what it holds: no workflow
    # or action names either argument.
    files = sorted(
        path
        for path in (code_root / ".github").rglob("*")
        if path.suffix in (".yml", ".yaml")
    )
    found = {path.relative_to(code_root).as_posix() for path in files}
    assert {".github/workflows/release.yml", ".github/workflows/_core.yml"} <= found
    passing = [
        f"{path.relative_to(code_root)}:{number}: {line.strip()}"
        for path in files
        for number, line in enumerate(path.read_text("utf-8").splitlines(), 1)
        if not line.lstrip().startswith("#")
        and re.search(r"\bINSTALL_(?:GVISOR|FIREJAIL)\b", line.split(" #")[0])
    ]
    assert not passing, "\n".join(passing)


def compose_document(path: Path, kind: str) -> dict:
    text = path.read_text(encoding="utf-8")
    if kind == "python":
        for node in ast.walk(ast.parse(text)):
            if (
                isinstance(node, ast.Assign)
                and any(getattr(t, "id", "") == "compose_yaml" for t in node.targets)
                and isinstance(node.value, ast.Constant)
            ):
                text = node.value.value
                break
        else:
            pytest.fail(f"no compose_yaml in {path}")
    return yaml.safe_load(text)


def sandbox_service(path: Path, kind: str) -> dict:
    return compose_document(path, kind)["services"]["sandbox"]


def compose_files(code_root: Path) -> dict[str, dict]:
    """Every compose file that the platform ships and this copy of the code holds, parsed."""
    found = {
        relative: compose_document(code_root / relative, kind)
        for relative, kind in COMPOSE_SOURCES.items()
        if (code_root / relative).is_file()
    }
    if not found:
        pytest.fail("no compose file was found")
    return found


#: What the sandbox container is given, and what the real-image job of the workflow
#: ``sandbox-isolation`` runs the image with. gVisor runs rootless inside it, as the service
#: user, which needs user namespaces and mounts: Docker's default seccomp filter refuses the
#: first and its default AppArmor profile (``deny mount``) the second, measured on a runner
#: (the job prints the failing runsc stage for each setting that was tried). It needs no
#: device, and no capability of the service or of runsc, measured too: SYS_ADMIN and /dev/fuse
#: served only the computer shell's own Firejail call, which the shell no longer makes
#: (INV-SBX-10). The four that stay are the image's supervisor's, which runs as root: it writes
#: its log in a folder of the service user, starts the service as that user and stops it.
SANDBOX_PRIVILEGES = {
    "cap_drop": {"ALL"},
    "cap_add": {"DAC_OVERRIDE", "KILL", "SETGID", "SETUID"},
    "security_opt": {"seccomp:unconfined", "apparmor:unconfined"},
    "devices": set(),
}


@pytest.mark.invariant("INV-SBX-09")
def test_every_compose_file_gives_the_sandbox_container_the_privileges_that_were_measured(
    code_root,
):
    found = {}
    for relative, kind in COMPOSE_SOURCES.items():
        path = code_root / relative
        if path.is_file():
            found[relative] = sandbox_service(path, kind)
    if not found:
        pytest.fail("no compose file was found")
    for relative, service in found.items():
        granted = {key: set(service.get(key) or []) for key in SANDBOX_PRIVILEGES}
        assert granted == SANDBOX_PRIVILEGES, relative
        # Nothing wider than that: not privileged, not in the host's namespaces, no way to
        # reach the container engine or the host's root.
        assert not service.get("privileged"), relative
        for key in ("network_mode", "pid", "ipc", "userns_mode"):
            assert service.get(key) != "host", f"{relative}: {key}"
        sources = [str(v).split(":")[0] for v in service.get("volumes") or []]
        assert not [v for v in sources if v in {"/", "/var/run/docker.sock"}], relative


@pytest.mark.invariant("INV-SBX-09")
@pytest.mark.parametrize("profiles", [["seccomp"], ["seccomp", "apparmor"]], ids=len)
def test_an_upgrade_takes_the_container_of_an_earlier_release_to_these_privileges(
    code_root, tmp_path, profiles
):
    """What the releases until 2026-12-18 wrote into an operator's file is replaced as a whole."""
    reconcile = importlib.import_module("projectdavid_platform.runtime_reconcile")
    packaged = (code_root / "packages/platform/docker-compose.yml").read_text("utf-8")
    shipped = {
        "image": "sandbox:1",
        "cap_add": ["SYS_ADMIN"],
        "devices": ["/dev/fuse"],
        "security_opt": [f"{profile}:unconfined" for profile in profiles],
    }

    def upgraded(service, compose_overrides=True):
        local = tmp_path / "docker-compose.yml"
        local.write_text(yaml.safe_dump({"services": {"sandbox": service}}), "utf-8")
        additions, warnings = reconcile.runtime_additions(
            packaged_compose=packaged,
            local_compose=local,
            supports_override=lambda: compose_overrides,
        )
        said = [text for text in warnings if text.startswith("sandbox keeps Docker's default")]
        return additions["services"]["sandbox"], said

    added, said = upgraded(shipped)
    assert {key: set(added[key]) for key in SANDBOX_PRIVILEGES} == SANDBOX_PRIVILEGES
    assert said == []
    # Compose puts two lists together: each has to take the place of the local one.
    for key in ("cap_add", "devices", "security_opt"):
        assert type(added[key]).__name__ == "Override", key
    # Without them, cap_drop alone would take from the supervisor what it starts with.
    own = shipped | {"cap_add": ["SYS_ADMIN", "NET_ADMIN"]}
    for service, compose_overrides in ((own, True), (shipped, False)):
        added, said = upgraded(service, compose_overrides)
        assert not set(SANDBOX_PRIVILEGES) & set(added) and len(said) == 1


APPARMOR_PROFILE = "apps/core/docker/sandbox/apparmor/sandbox-runsc"


@pytest.mark.invariant("INV-SBX-09")
def test_the_apparmor_profile_for_runsc_names_the_binary_that_the_image_installs(
    code_root,
):
    # A host that restricts user namespaces (Ubuntu 24.04 and later) starts gVisor in the
    # container only for a program that has a profile allowing them. AppArmor attaches a profile
    # by the real path of the executable: the image links /usr/local/bin/runsc to the binary, and
    # a profile that names the link never applies (measured, then fixed).
    dockerfile = (code_root / "apps/core/docker/sandbox/Dockerfile").read_text("utf-8")
    link = re.search(r"ln -s (\S+/runsc) /usr/local/bin/runsc", dockerfile)
    assert link, "the image no longer links runsc into the PATH"
    lines = [
        line.strip()
        for line in (code_root / APPARMOR_PROFILE).read_text("utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    headers = [line for line in lines if line.startswith("profile ")]
    assert len(headers) == 1, "one profile, for one binary"
    parts = headers[0].split()
    assert parts[2] == link.group(1), "the profile must attach to the real binary"
    assert "flags=(unconfined)" in parts and parts[-1] == "{"
    # It allows what runsc needs and nothing else: no capability, file or network rule.
    inside = [line for line in lines[lines.index(headers[0]) + 1 :] if line != "}"]
    assert inside == ["userns,"]


# =================================================================================================
# INV-SBX-10  The computer shell runs in the sandbox, like generated code
# =================================================================================================

SHELL_UNAVAILABLE = "Computer shell unavailable. Contact the operator."
SHELL_NOT_ELEVATED = "Elevated computer shells are not available."
ROOM = "thread_1"


class ShellSpy(legacy.NoIsolationRuntime):
    """The development runtime, a real bash with no isolation, recording what a session asks.

    Its launch is the real one of ``legacy`` (``program_command`` and ``_spawn``). A test hands it
    to the session in place of the configured runtime: the shell is real and nothing isolates it,
    because what is under test is what the session asks of a runtime.
    """

    name = "shell-spy"
    isolating = True
    tenant_isolated = True
    host_isolated = True

    def __init__(self, reaper, limits=None):
        super().__init__(limits or HARDENED_LIMITS)
        self.reaper = reaper
        self.requests: list[LaunchRequest] = []
        self.processes: list = []
        self.cleaned = 0

    async def launch(self, request):
        self.requests.append(request)
        launched = await super().launch(request)
        self.processes.append(launched.process)
        self.reaper.leaders.append(launched.process.pid)

        async def cleanup():
            self.cleaned += 1

        launched.cleanup = cleanup
        return launched


class ShellSocket:
    """The Computer tool's websocket: sends the session its actions, records what the room hears."""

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

    @property
    def output(self) -> str:
        return "".join(
            frame["content"] for frame in self.frames if frame["type"] == "shell_output"
        )

    def completions(self) -> int:
        return sum(1 for frame in self.frames if frame["type"] == "command_complete")

    async def run(self, command: str, seconds: float = 15.0) -> None:
        """Send one command and wait until the session says that it is complete."""
        before = self.completions()
        await self.inbox.put(
            json.dumps({"action": "shell_command", "command": command})
        )
        deadline = time.monotonic() + seconds
        while self.completions() <= before:
            if time.monotonic() > deadline:
                raise AssertionError(f"{command!r} never completed: {self.frames[-4:]}")
            await asyncio.sleep(0.01)

    async def leave(self) -> None:
        await self.inbox.put(json.dumps({"action": "disconnect"}))


@pytest.fixture
def shell_room(monkeypatch, tmp_path, reaper):
    """What a computer shell session runs among: its sessions directory and the service's
    environment (canary credentials in it), with uploads recorded instead of sent."""
    base = tmp_path / "sessions"
    monkeypatch.setattr(shell_session, "SESSIONS_BASE_DIR", str(base))
    for name, value in CANARIES.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("SANDBOX_RUNTIME", raising=False)
    monkeypatch.delenv(UNSAFE_ACKNOWLEDGEMENT_VARIABLE, raising=False)
    uploads: list[tuple[str, str]] = []

    async def upload(owner, filename, path, **kwargs):
        uploads.append((owner, filename))
        return {"id": f"file_{len(uploads)}", "url": f"/files/{len(uploads)}"}

    monkeypatch.setattr(shell_session, "upload_artifact", upload)
    return SimpleNamespace(base=base, uploads=uploads, reaper=reaper)


def open_shell(room, *, runtime=None, elevated=False):
    socket = ShellSocket()
    session = shell_session.PersistentShellSession(
        socket, ROOM, RoomManager(), elevated, owner_id=OWNER, runtime=runtime
    )
    return session, socket


@pytest.mark.invariant("INV-SBX-10")
def test_the_computer_shell_runs_in_the_configured_runtime_with_the_allowlisted_environment(
    shell_room,
):
    # With nothing configured, a session gets the runtime of generated code: gVisor.
    session, _ = open_shell(shell_room)
    assert session.runtime is not None and session.runtime.name == DEFAULT_RUNTIME
    remove_tree(session.session_dir)

    spy = ShellSpy(shell_room.reaper)
    session, socket = open_shell(shell_room, runtime=spy)

    async def scenario():
        started = asyncio.create_task(session.start())
        await socket.run("env")
        await socket.leave()
        await asyncio.wait_for(started, 15)

    asyncio.run(scenario())
    [request] = spy.requests
    assert request.shell is True and request.script == ""
    assert request.limits == spy.limits
    # The session's own workspace, under its owner's directory, is the shell's home.
    owner_dir = shell_room.base / hashlib.sha256(OWNER.encode()).hexdigest()
    assert Path(request.workspace).parent == owner_dir
    assert request.workspace == session.session_dir
    # The environment of generated code and nothing else of the service's.
    assert dict(request.env) == {
        **build_child_env(os.environ),
        "HOME": session.session_dir,
    }
    assert {n for n in request.env if not n.startswith("LC_")} <= ALLOWED_CHILD_NAMES
    assert f"HOME={session.session_dir}" in socket.output, "the shell ran with it"
    for name, value in CANARIES.items():
        assert name not in socket.output and value not in socket.output


@pytest.mark.invariant("INV-SBX-10")
def test_the_gvisor_shell_is_bash_in_the_closed_sandbox_of_generated_code(
    tmp_path, monkeypatch
):
    for name, value in CANARIES.items():
        monkeypatch.setenv(name, value)
    rig = GVisorRig(tmp_path, monkeypatch)
    workspace = tmp_path / "tenants" / "session-1"
    env = shell_session.shell_environment(os.environ, str(workspace))
    run = rig.launch("session-1", shell=True, env=env)
    process = run.spec["process"]
    # bash and nothing else, started the way a script is: its errors on its output.
    assert process["args"] == ["/bin/sh", "-c", 'exec "$@" 2>&1', "sh", *SHELL_COMMAND]
    # The sandbox a script gets: a read-only root, no privilege, a network namespace of its own
    # with nothing in it, and the session's workspace as the only writable host path.
    assert run.spec["root"]["readonly"] is True
    assert process["noNewPrivileges"] is True
    assert not any(process["capabilities"].values())
    assert {"type": "network"} in run.spec["linux"]["namespaces"]
    assert "--network=none" in run.argv
    writable = [
        m for m in run.spec["mounts"] if m["type"] == "bind" and "rw" in m["options"]
    ]
    assert [(m["destination"], m["source"]) for m in writable] == [
        ("/workspace", str(run.workspace))
    ]
    # Its commands reach it on its standard input; nothing of the service's environment does.
    assert run.kwargs["stdin"] == asyncio.subprocess.PIPE
    text = json.dumps(run.spec)
    for name, value in CANARIES.items():
        assert name not in text and value not in text
    asyncio.run(run.launched.cleanup())


@pytest.mark.invariant("INV-SBX-10")
@pytest.mark.parametrize(
    "case", ["elevated", "refused-configuration", "runtime-failed-its-check"]
)
def test_a_computer_shell_is_refused_rather_than_started_outside_the_sandbox(
    case, shell_room, monkeypatch, tmp_path
):
    spy = ShellSpy(shell_room.reaper)
    runtime, elevated, words = spy, False, SHELL_UNAVAILABLE
    if case == "elevated":
        elevated, words = True, SHELL_NOT_ELEVATED
    elif case == "refused-configuration":
        # The session builds its runtime from a configuration the sandbox refuses: an unsafe
        # runtime without the acknowledgement.
        monkeypatch.setenv("SANDBOX_RUNTIME", "none")
        runtime = None
    else:
        # The start-up check found the runtime unusable: gVisor with no runsc.
        state = startup_check(
            {
                "SANDBOX_GVISOR_RUNSC": str(tmp_path / "no-such-runsc"),
                "SANDBOX_GVISOR_STATE_DIR": str(tmp_path / "state"),
            }
        )
        assert state["state"] == "failed"
    session, socket = open_shell(shell_room, runtime=runtime, elevated=elevated)
    workspace = Path(session.session_dir)

    asyncio.run(asyncio.wait_for(session.start(), 5))
    # Fixed words, then the end of the command, so the tool never waits; nothing started.
    assert socket.frames == [
        {"type": "shell_error", "thread_id": ROOM, "content": words},
        {"type": "command_complete", "thread_id": ROOM},
    ]
    assert spy.requests == []
    assert not workspace.exists()
    assert socket.closes == 1


@pytest.mark.invariant("INV-SBX-10")
def test_a_computer_shell_session_leaves_no_shell_and_no_workspace_behind(shell_room):
    spy = ShellSpy(shell_room.reaper)
    session, socket = open_shell(shell_room, runtime=spy)

    async def scenario():
        started = asyncio.create_task(session.start())
        await socket.run("sleep 300 & echo child=$!")
        await socket.run("echo report > report.txt")
        await socket.leave()
        await asyncio.wait_for(started, 20)

    asyncio.run(scenario())
    [shell] = spy.processes
    child = int(re.search(r"child=(\d+)", socket.output).group(1))
    shell_room.reaper.children.append(child)
    # The shell and what it started are killed, the runtime is cleaned up once, the files are
    # handed over as the owner's and the workspace is removed.
    assert gone(shell.pid) and gone(child)
    assert spy.cleaned == 1
    assert shell_room.uploads == [(OWNER, "report.txt")]
    assert not Path(session.session_dir).exists()
    assert socket.closes == 1


@pytest.mark.invariant("INV-SBX-10")
def test_the_sandbox_image_gives_its_user_no_way_to_root(code_root):
    docker = code_root / "apps/core/docker/sandbox"
    text = "\n".join(
        line
        for line in (docker / "Dockerfile").read_text("utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    # Every stage of the image: the service's runtime and the root that coding sessions see.
    stages = re.split(r"^FROM\s+\S+\s+AS\s+(\S+)\s*$", text, flags=re.M)
    bodies = dict(zip(stages[1::2], stages[2::2]))
    install = re.compile(
        r"apt-get install -y --no-install-recommends \\\n(.*?)&& apt-get clean", re.S
    )
    assert install.search(
        bodies.get("sandbox-runtime", "")
    ), "the package list of the image moved"
    for name, body in bodies.items():
        for packages in install.findall(body):
            assert "sudo" not in packages.split(), name
    assert "sudoers" not in text and "NOPASSWD" not in text
    # The service, and so every shell it starts, runs as the unprivileged user.
    assert "user=sandboxuser" in (docker / "supervisord.conf").read_text("utf-8")


#: Programs that nothing in the service runs (network tools, which have no network in a sandbox
#: and serve whoever escapes one) and programs that run with more rights than their user.
UNUSED_PACKAGES = frozenset(
    (
        "firejail sudo wget nmap netcat netcat-openbsd netcat-traditional ncat dnsutils"
        " bind9-dnsutils tcpdump whois traceroute iputils-ping net-tools iproute2"
    ).split()
)
STRIP_PRIVILEGE_BITS = "find / -xdev -type f -perm /6000 -exec chmod a-s {} +"


def dockerfile_instructions(text: str) -> list[str]:
    """The instructions of a Dockerfile, continuation lines joined and comments left out."""
    joined, part = [], ""
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        part += line.strip()
        if part.endswith("\\"):
            part = part[:-1] + " "
            continue
        if part:
            joined.append(part)
        part = ""
    return joined


def installed_packages(command: str) -> list[str]:
    names = []
    for step in re.split(r"&&|\|\||[;|]", command):
        words = step.split()
        if "apt-get" in words and "install" in words:
            after = words[words.index("install") + 1 :]
            names += [word for word in after if not word.startswith("-")]
    return names


@pytest.mark.invariant("INV-SBX-10")
def test_the_sandbox_image_holds_no_program_with_more_rights_than_its_user(code_root):
    # FR-012: no network tool and no setuid Firejail by default, and no program of any stage
    # that keeps a setuid or setgid bit. The image job of the workflow sandbox-isolation reads
    # the built image for the same (bits, file capabilities and the tools themselves).
    text = (code_root / "apps/core/docker/sandbox/Dockerfile").read_text("utf-8")
    assert dockerfile_args(text).get("INSTALL_FIREJAIL") == "false"
    stage, installs, strips, opted_in = None, {}, {}, []
    for position, instruction in enumerate(dockerfile_instructions(text)):
        keyword, _, body = instruction.partition(" ")
        if keyword == "FROM":
            stage = body.split()[-1]
        elif keyword != "RUN":
            continue
        elif "INSTALL_FIREJAIL" in body:  # opt-in, for the unsafe development runtime
            assert 'if [ "${INSTALL_FIREJAIL}" = "true" ]' in body
            assert installed_packages(body) == ["firejail"]
            opted_in.append(position)
        else:
            assert not UNUSED_PACKAGES & set(installed_packages(body)), stage
            if installed_packages(body):
                installs[stage] = position
            if STRIP_PRIVILEGE_BITS in body:
                strips[stage] = position
    assert set(installs) == {"coding-standard", "sandbox-runtime"}, installs
    for name, last_install in installs.items():
        assert strips.get(name, -1) > last_install, f"{name} keeps setuid programs"
    # Firejail needs its bit, so it is installed after the step that takes them away.
    assert len(opted_in) == 1 and opted_in[0] > strips["sandbox-runtime"]


# =================================================================================================
# INV-SBX-11  The sandbox container reaches only the API and holds only what the sandbox reads
# =================================================================================================

SANDBOX_SOURCE = "apps/core/src/api/sandbox"
#: Read by the service, and set by the image, not by a deployment.
SET_BY_THE_IMAGE = frozenset({"PATH"})
#: Read only to tell an operator that it no longer chooses anything (INV-SBX-02).
RETIRED = frozenset({"DISABLE_FIREJAIL"})
#: The credentials among them: the service's own key, and the administrator's key, which the
#: code still reads for a deployment whose compose file is older and which no shipped compose
#: file hands to the container (INV-SBX-17).
SANDBOX_CREDENTIALS = frozenset({"ADMIN_API_KEY", "SANDBOX_SERVICE_KEY"})
SANDBOX_NETWORK = "sandbox_network"
#: Docker gives an internal network's bridge an address on the host, and through it a container on
#: the network reaches every host service that listens on all addresses. This mode gives the bridge
#: no gateway address (Docker Engine 28.0 or later).
ISOLATED_GATEWAY = {
    "com.docker.network.bridge.gateway_mode_ipv4": "isolated",
    "com.docker.network.bridge.gateway_mode_ipv6": "isolated",
}


def names_the_sandbox_reads(code_root: Path) -> set[str]:
    """Every environment variable that the sandbox service reads, found in its source."""
    names = set(LIMIT_VARIABLES)  # read in a loop over the table of limits
    for path in sorted((code_root / SANDBOX_SOURCE).rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        constants = {
            target.id: node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        for node in ast.walk(tree):
            argument = None
            if isinstance(node, ast.Call) and node.args:
                func = node.func
                if isinstance(func, ast.Attribute):
                    called, owner = func.attr, ast.unparse(func.value)
                else:
                    called, owner = getattr(func, "id", ""), ""
                if called == "getenv" or (
                    called == "get" and owner.split(".")[-1] == "environ"
                ):
                    argument = node.args[0]
            elif (
                isinstance(node, ast.Subscript)
                and isinstance(node.ctx, ast.Load)
                and ast.unparse(node.value).split(".")[-1] == "environ"
            ):
                argument = node.slice
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                names.add(argument.value)
            elif isinstance(argument, ast.Name) and argument.id in constants:
                names.add(constants[argument.id])
    return names


@pytest.mark.invariant("INV-SBX-11")
@pytest.mark.invariant("INV-SBX-17")
def test_the_sandbox_container_gets_only_the_settings_that_the_sandbox_reads(code_root):
    expected = names_the_sandbox_reads(code_root) - SET_BY_THE_IMAGE - RETIRED
    # The search finds what the service is known to read.
    assert {
        "ADMIN_API_KEY",
        "SANDBOX_API_BASE_URL",
        "SANDBOX_RUNTIME",
        UNSAFE_ACKNOWLEDGEMENT_VARIABLE,
        "SANDBOX_GVISOR_RUNSC",
        "SANDBOX_LIMIT_MEMORY_MB",
    } <= expected
    for relative, document in compose_files(code_root).items():
        service = document["services"]["sandbox"]
        assert (
            "env_file" not in service
        ), f"{relative}: the whole .env reaches the sandbox"
        environment = service.get("environment")
        assert isinstance(
            environment, list
        ), f"{relative}: list the names, without values"
        assert not [item for item in environment if "=" in str(item)], relative
        assert len(environment) == len(set(environment)), relative
        wanted = expected - {"ADMIN_API_KEY"}
        assert (
            set(environment) == wanted
        ), f"{relative}: {sorted(set(environment) ^ wanted)}"
    credentials = {
        name
        for name in expected
        if re.search(r"KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL|DATABASE", name)
    }
    assert credentials == SANDBOX_CREDENTIALS


@pytest.mark.invariant("INV-SBX-11")
def test_the_doctor_knows_every_setting_that_the_sandbox_reads(code_root):
    from sandbox.cli import doctor

    assert doctor.LISTED_SETTINGS == names_the_sandbox_reads(code_root) - (
        SET_BY_THE_IMAGE | RETIRED
    )


@pytest.mark.invariant("INV-SBX-11")
def test_the_sandbox_network_is_shared_only_with_the_api_and_has_no_way_out(code_root):
    for relative, document in compose_files(code_root).items():
        services = document["services"]
        sandbox = services["sandbox"]
        assert list(sandbox.get("networks") or []) == [SANDBOX_NETWORK], relative
        for key in ("network_mode", "ports", "expose", "extra_hosts"):
            assert key not in sandbox, f"{relative}: {key}"
        network = (document.get("networks") or {}).get(SANDBOX_NETWORK) or {}
        assert network.get("driver") == "bridge", relative
        assert network.get("internal") is True, f"{relative}: the network has a way out"
        options = network.get("driver_opts") or {}
        assert {
            key: options.get(key) for key in ISOLATED_GATEWAY
        } == ISOLATED_GATEWAY, (
            f"{relative}: the network's bridge has an address on the host"
        )
        assert "external" not in network and "name" not in network, relative
        members = {
            name
            for name, service in services.items()
            if SANDBOX_NETWORK in ((service or {}).get("networks") or [])
        }
        assert members == {"api", "sandbox"}, f"{relative}: {sorted(members)}"
    # The overlays that the platform adds on top start nothing on that network.
    platform = code_root / "packages/platform/projectdavid_platform"
    for overlay in sorted(platform.glob("docker-compose.*.yml")):
        services = (yaml.safe_load(overlay.read_text("utf-8")) or {}).get(
            "services"
        ) or {}
        assert "sandbox" not in services, overlay.name
        assert not [
            name
            for name, service in services.items()
            if SANDBOX_NETWORK in ((service or {}).get("networks") or [])
        ], overlay.name


#: What the sandbox service may take of the host for its runs together: a share of the CPU half
#: that of another service, a score that the out-of-memory killer takes first, and caps on
#: processes, memory and CPUs. Without a word from the deployment, the last two are half of the
#: smallest machine that the platform supports.
SANDBOX_SERVICE_BOUNDS = {
    "cpu_shares": 512,
    "oom_score_adj": 500,
    "pids_limit": "${SANDBOX_SERVICE_PIDS_LIMIT:-8192}",
    "mem_limit": "${SANDBOX_SERVICE_MEMORY_LIMIT:-8g}",
    "cpus": "${SANDBOX_SERVICE_CPUS:-2}",
}


@pytest.mark.invariant("INV-SBX-20")
def test_every_compose_file_bounds_what_the_sandbox_service_takes_of_the_host(code_root):
    default_pids = int(
        SANDBOX_SERVICE_BOUNDS["pids_limit"].rsplit(":-", 1)[1].rstrip("}")
    )
    # The cap must leave room for what the limits of each run allow together: every coding
    # session of the service at its own process limit, twice over.
    assert default_pids >= 2 * CodingSettings().sessions_total * CodingSettings().processes
    for relative, document in compose_files(code_root).items():
        services = document["services"]
        sandbox = services["sandbox"]
        assert {
            key: sandbox.get(key) for key in SANDBOX_SERVICE_BOUNDS
        } == SANDBOX_SERVICE_BOUNDS, relative
        # Every other service weighs more at the CPU and is killed after the sandbox.
        for name, other in services.items():
            if name == "sandbox":
                continue
            settings = other or {}
            assert settings.get("cpu_shares", 1024) > sandbox["cpu_shares"], (relative, name)
            assert settings.get("oom_score_adj", 0) < sandbox["oom_score_adj"], (
                relative,
                name,
            )


@pytest.mark.invariant("INV-SBX-20")
def test_the_platform_caps_the_sandbox_service_by_the_machine(monkeypatch, tmp_path):
    """A fixed number fits no two machines, and Docker starts no container that may use more CPUs
    than there are: the start of the stack works out the caps that ``.env`` does not set."""
    from projectdavid_platform import start_orchestration

    names = ("SANDBOX_SERVICE_MEMORY_LIMIT", "SANDBOX_SERVICE_CPUS")
    monkeypatch.setattr(
        start_orchestration, "validate_existing_billing_secrets", lambda folder: None
    )

    def caps(docker, env=""):
        """The caps with which the stack starts, where ``docker info`` answers ``docker``."""
        for name in names:
            monkeypatch.setenv(name, "so that it is put back after the test")
            monkeypatch.delenv(name)
        (tmp_path / ".env").write_text(env)

        def run(command, **options):
            assert command[:2] == ["docker", "info"], command
            if docker is None:
                raise FileNotFoundError("docker")
            return SimpleNamespace(stdout=docker)

        started = []
        tool = start_orchestration.Orchestrator.__new__(
            start_orchestration.Orchestrator
        )
        tool._ENV_FILE = str(tmp_path / ".env")
        tool.args, tool.log = SimpleNamespace(), logging.getLogger(__name__)
        tool._validate_secrets = tool._check_version_upgrade = lambda: None
        tool._refresh_profile_clients = lambda: None
        tool._emit_progress = lambda stage: None
        tool._compose_files = lambda: []
        tool._run_command = run
        # Compose reads the values from the environment, before the .env.
        tool._run_compose_up_with_progress = lambda command, services: started.extend(
            os.environ.get(name) for name in names
        )
        tool._handle_up()
        return started

    # The smallest machine that the platform supports, a small one and a large one.
    supported = f"4 {16 * 1024 * MIB - 700 * MIB}\n"
    assert caps(supported) == ["7680m", "3"]
    assert caps(f"1 {4 * 1024 * MIB - 100 * MIB}\n") == ["1792m", "0.75"]
    assert caps(f"64 {256 * 1024 * MIB}\n") == ["131072m", "48"]
    # What the operator set stays, none (0) included; a name without a value sets nothing.
    assert caps(
        supported, "SANDBOX_SERVICE_MEMORY_LIMIT=0\nSANDBOX_SERVICE_CPUS=\n"
    ) == ["0", "3"]
    assert caps(supported, "SANDBOX_SERVICE_CPUS=1.5\n") == ["7680m", "1.5"]
    # Without an answer that can be used, the compose file's own numbers stay.
    for silent in (None, "", "Cannot connect to the daemon\n", "0 0\n"):
        assert caps(silent) == [None, None], silent


def order_of(proc, *pids):
    return [int((proc / str(pid) / "oom_score_adj").read_text()) for pid in pids]


@pytest.mark.invariant("INV-SBX-20")
def test_every_run_goes_before_the_service_where_memory_runs_out(tmp_path, monkeypatch):
    """At the service's memory cap, or on a host that has none left, the kernel ends processes
    until there is enough, those with the highest ``oom_score_adj`` first."""
    service = SANDBOX_SERVICE_BOUNDS["oom_score_adj"]
    own = tmp_path / "proc" / "self" / "oom_score_adj"
    own.parent.mkdir(parents=True)
    own.write_text(f"{service}\n")
    start = watchdog.first_to_go(tmp_path / "proc")
    assert service < start < 1000, "a run starts ahead of the service, with room to move up"
    assert watchdog.first_to_go(tmp_path / "none") == start
    # The kernel refuses a process a lower place than its container has.
    own.write_text("1000\n")
    assert watchdog.first_to_go(tmp_path / "proc") == 1000

    monkeypatch.setattr(gvisor, "first_to_go", lambda: 811)
    rig = GVisorRig(tmp_path, monkeypatch)
    session = SessionLaunchRequest(
        root=str(rig.prefix),
        workspace=str(tmp_path),
        workspace_path="/workspace",
        read_only=False,
        command=("/bin/true",),
        env={},
        limits=HARDENED_LIMITS,
    )
    for launch in (
        lambda: rig.launch("execution"),
        lambda: rig.launch("shell", shell=True),
        lambda: asyncio.run(rig.runtime.launch_session(session)),
    ):
        launch()
        argv, _ = rig.calls[-1]
        bundle = Path(argv[argv.index("--bundle") + 1])
        spec = json.loads((bundle / "config.json").read_text())
        assert spec["process"]["oomScoreAdj"] == 811


@pytest.mark.invariant("INV-SBX-20")
def test_the_run_that_holds_the_most_of_its_limit_goes_first(tmp_path):
    """The kernel cannot tell: a guest's memory stands in a file, and not in the process whose end
    frees it. So the watchdog, which knows what each run holds, keeps the order."""
    proc = tmp_path / "proc"
    service = SANDBOX_SERVICE_BOUNDS["oom_score_adj"]
    start = watchdog.FIRST_TO_GO

    def run(pid, limit):
        """runsc, its gofer, the sentry and a process that only runs the guest's code."""
        for member, children, place in (
            (pid, (pid + 1, pid + 2), service),
            (pid + 1, (), start),
            (pid + 2, (pid + 3, pid + 4), start),
            (pid + 3, (), service),
        ):
            write_proc(proc, member, children=children)
            (proc / str(member) / "oom_score_adj").write_text(f"{place}\n")
        # The last one has ended meanwhile: nothing of it is there.

        def poll(held):
            (proc / str(pid + 2) / "smaps_rollup").write_text(
                rollup(rss=held, pss=held, anon=held, shmem=0)
            )
            watch = ResourceWatchdog(
                pid=pid,
                on_violation=lambda violation: None,
                memory_bytes=limit * MIB,
                proc_root=proc,
            )
            assert watch.check_once() is None
            places = order_of(proc, *range(pid, pid + 4))
            # Only the processes that hold the guest move. The end of one that runs its code
            # frees nothing, so the kernel must not start with those.
            assert places[0] == places[3] == service and places[1] == places[2]
            assert service < start <= places[2] <= 1000
            return places[2]

        return poll

    small, big, session = run(100, 1024), run(200, 1024), run(300, 2048)
    assert small(20) < session(900) < big(900) < big(1024) == 1000
    assert small(600) > small(20), "a run that gives memory back moves back"


@pytest.mark.invariant("INV-SBX-20")
def test_the_service_is_started_again_however_often_it_ends(code_root):
    """supervisord gives a program up for good after ``startretries`` quick ends in a row, and its
    container, which Docker sees running, then goes on without the service."""
    settings = configparser.ConfigParser(interpolation=None)
    settings.read(code_root / "apps/core/docker/sandbox/supervisord.conf")
    program = settings["program:fastapi"]
    assert program.getboolean("autostart") and program["autorestart"] == "true"
    # Each quick end adds a second to the wait before the next start: so many take a year.
    assert program.getint("startretries") >= 10_000


SANDBOX_IMAGE = "projectdavid-core-sandbox"
SANDBOX_BUILD = "docker/sandbox"


@pytest.mark.invariant("INV-SBX-11")
def test_every_compose_file_of_the_repository_is_checked_or_leaves_the_sandbox_alone(
    code_root,
):
    # The checks above read a list of files. A compose file or a generator that someone adds
    # later must not escape them: the search finds every one, and a file that the list does not
    # name may not start the sandbox, run its image or touch its network (constitution v1.7.0,
    # development workflow).
    found = every_compose_document(code_root)
    checked = {
        relative for relative in COMPOSE_SOURCES if (code_root / relative).is_file()
    }
    assert checked, "no compose file was found"
    assert checked <= set(found), f"the search misses {sorted(checked - set(found))}"
    for relative, document in found.items():
        if relative in checked:
            continue
        services = document.get("services") or {}
        assert (
            "sandbox" not in services
        ), f"{relative}: defines the sandbox service, which no check of INV-SBX-11 reads"
        runs_it = [
            name
            for name, service in services.items()
            if SANDBOX_IMAGE in str((service or {}).get("image") or "")
            or SANDBOX_BUILD in str((service or {}).get("build") or "")
        ]
        assert not runs_it, f"{relative}: {runs_it} run the sandbox's image"
        assert SANDBOX_NETWORK not in (
            document.get("networks") or {}
        ), f"{relative}: defines {SANDBOX_NETWORK} again"
        joined = [
            name
            for name, service in services.items()
            if name != "api"
            and SANDBOX_NETWORK in ((service or {}).get("networks") or [])
        ]
        assert not joined, f"{relative}: {joined} join {SANDBOX_NETWORK}"


# =================================================================================================
# PI-14  One execution is one disposable sandbox, whichever way it ends
# =================================================================================================


@pytest.mark.invariant("PI-14")
def test_an_execution_that_finishes_leaves_nothing_behind(service, reaper):
    spy = Spy(reaper)
    ended = execute(spy, "print('hello')", reaper=reaper)
    assert_fixed_words(ended, [])
    assert "hello" in ended.stdout
    assert [f.get("status") for f in ended.frames if "status" in f] == [
        "process_complete",
        "complete",
    ]
    assert ended.final["uploaded_files"] == []
    assert spy.processes[0].returncode == 0
    assert_nothing_left(ended)


@pytest.mark.invariant("PI-14")
def test_an_execution_that_fails_answers_in_fixed_words_and_leaves_nothing_behind(
    service, reaper
):
    spy = Spy(reaper)
    ended = execute(spy, "raise SystemExit(3)", reaper=reaper)
    assert_fixed_words(ended, [FAILED])
    assert spy.processes[0].returncode == 3
    assert_nothing_left(ended)


LIMIT_CASES = {
    "output": (
        ResourceLimits(output_bytes=1 * MIB),
        FLOODS,
        "Execution stopped: it printed more than 1 MiB.",
    ),
    "wall": (
        ResourceLimits(wall_seconds=1),
        HANGS,
        "Execution stopped: it ran longer than 1 seconds.",
    ),
    "memory": (
        ResourceLimits(memory_bytes=32 * MIB),
        GROWS,
        "Execution stopped: it used more than 32 MiB of memory.",
    ),
    "workspace": (
        ResourceLimits(workspace_bytes=2 * MIB),
        FILLS,
        "Execution stopped: its files grew past 2 MiB.",
    ),
}


@pytest.mark.invariant("PI-14", "INV-SBX-06")
@pytest.mark.parametrize(
    "case",
    [
        "output",
        "wall",
        pytest.param(
            "memory",
            marks=pytest.mark.skipif(
                not Path("/proc/self/smaps_rollup").exists(),
                reason="the memory of a process tree is read from /proc",
            ),
        ),
        "workspace",
    ],
)
def test_an_execution_stopped_by_a_limit_is_killed_with_everything_it_started(
    case, service, reaper
):
    limits, code, says = LIMIT_CASES[case]
    spy = Spy(reaper, limits)
    ended = execute(spy, code, reaper=reaper)
    assert_fixed_words(ended, [says])
    assert ended.child is not None, "the program started a child before it was stopped"
    assert_nothing_left(ended)
    assert [f for f in ended.frames if f.get("status") == "complete"] == []


@pytest.mark.invariant("PI-14")
def test_an_execution_the_client_walks_away_from_is_killed_with_everything_it_started(
    service, reaper
):
    spy = Spy(reaper)
    ended = execute(spy, HANGS, socket=Socket(leaves_after=0), reaper=reaper)
    assert ended.frames == [], "nothing reached the client that had left"
    assert ended.child is not None, "the program had started its child"
    assert_nothing_left(ended)


@pytest.mark.invariant("PI-14")
def test_an_execution_that_is_cancelled_is_killed_with_everything_it_started(
    service, reaper
):
    spy = Spy(reaper)
    handler = execution.StreamingCodeExecutionHandler(
        OWNER, framed_stdout=True, runtime=spy
    )
    socket = Socket()
    workspace = Path(handler.generated_files_dir)
    program, pidfile = with_pidfile(HANGS)

    async def scenario():
        started = asyncio.Event()
        socket.observe = lambda frame: (
            started.set() if frame.get("type") == "stdout" else None
        )
        task = asyncio.ensure_future(
            handler.execute_code_streaming(socket, program, OWNER)
        )
        await asyncio.wait_for(started.wait(), 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    ended = Ended(handler, socket, spy, workspace, reaper, pidfile)
    assert ended.child is not None
    assert_nothing_left(ended)
    assert ended.errors == []


@pytest.mark.invariant("PI-14")
def test_an_execution_that_cannot_start_tells_the_client_nothing_about_why(
    service, reaper
):
    spy = Spy(
        reaper, launch_error=RuntimeError("CANARY internal detail at /srv/secret/path")
    )
    ended = execute(spy, "print('hello')", reaper=reaper)
    assert_fixed_words(ended, [FAILED])
    assert "secret" not in json.dumps(ended.frames)
    assert_nothing_left(ended, launched=False)


@pytest.mark.invariant("PI-14", "INV-SBX-02")
def test_an_execution_refused_by_an_unavailable_sandbox_leaves_nothing_behind(
    service, reaper, monkeypatch
):
    monkeypatch.setattr(
        selection,
        "_status",
        {"state": "failed", "runtime": "spy", "reason": "no runsc"},
    )
    spy = Spy(reaper)
    ended = execute(spy, "print('hello')", reaper=reaper)
    assert_fixed_words(ended, [UNAVAILABLE])
    assert ended.frames == [
        {"error": UNAVAILABLE}
    ], "the reason is the operator's, not the client's"
    assert_nothing_left(ended, launched=False)
    assert spy.requests == []


@pytest.mark.invariant("PI-14")
def test_the_workspace_of_a_run_is_kept_for_its_run_and_nothing_else_is(
    service, reaper
):
    spy = Spy(reaper)
    first = execute(
        spy,
        "with open('state.txt', 'w') as out:\n    out.write('kept')\n",
        run_id="run-1",
        reaper=reaper,
    )
    assert first.errors == []
    assert (
        first.workspace.is_dir()
        and (first.workspace / "state.txt").read_text() == "kept"
    )
    assert [
        p.name for p in first.workspace.iterdir() if p.suffix == ".py"
    ] == [], "the script goes"
    assert first.socket.closes == 1 and spy.cleaned == 1
    # The same run finds its files again; another owner's run does not.
    second = execute(
        spy, "print(open('state.txt').read())", run_id="run-1", reaper=reaper
    )
    assert second.workspace == first.workspace and "kept" in second.stdout
    other = execute(
        Spy(reaper), "print('x')", owner="tenant-b", run_id="run-1", reaper=reaper
    )
    assert other.workspace != first.workspace
    assert not (other.workspace / "state.txt").exists()


@pytest.mark.invariant("PI-14", "INV-SBX-07")
def test_a_workspace_a_hostile_program_leaves_is_disposed_of(service, reaper, victim):
    program = (
        "os.mkdir('locked')\n"
        "open('locked/inner.txt', 'w').write('x')\n"
        "os.chmod('locked', 0)\n"
        f"os.symlink({str(victim)!r}, 'to-victim-dir')\n"
        f"os.symlink({str(victim / 'secret.txt')!r}, 'to-victim-file')\n"
        "os.symlink('.', 'loop')\n"
        "fd = os.open('.', os.O_RDONLY)\n"
        "for _ in range(1200):\n"
        "    os.mkdir('d', dir_fd=fd)\n"
        "    deeper = os.open('d', os.O_RDONLY, dir_fd=fd)\n"
        "    os.close(fd)\n"
        "    fd = deeper\n"
        "print('done')\n"
    )
    spy = Spy(reaper)
    ended = execute(spy, program, reaper=reaper)
    assert ended.errors == [] and "done" in ended.stdout
    assert_nothing_left(ended)
    assert_untouched(victim)


@pytest.mark.invariant("PI-14", "INV-SBX-07")
def test_a_workspace_that_cannot_be_removed_does_not_break_the_execution(
    service, reaper, monkeypatch
):
    real_rmdir = os.rmdir

    def refusing(path, *args, **kwargs):
        if os.fspath(path).startswith("execution-"):
            raise PermissionError(1, "refused")
        return real_rmdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "rmdir", refusing)
    spy = Spy(reaper)
    ended = execute(spy, "print('hello')", reaper=reaper)
    assert_fixed_words(ended, [])
    assert ended.final["status"] == "complete" and ended.socket.closes == 1
    assert ended.workspace.is_dir(), "what could not be removed is left to the sweeper"
    monkeypatch.setattr(os, "rmdir", real_rmdir)
    monkeypatch.setattr(run_workspaces, "namespace_idle", lambda **_: True)
    base = service.root / "account_executions"
    assert run_workspaces.sweep_leftover_executions(base, now=time.time() + 3600) == 1
    assert not ended.workspace.exists()


@pytest.mark.invariant("PI-14")
def test_only_regular_files_of_the_workspace_are_uploaded_and_as_the_owner(
    service, reaper, tmp_path
):
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("not the tenant's")
    program = (
        "open('result.csv', 'w').write('a,b\\n1,2\\n')\n"
        f"os.symlink({str(outside)!r}, 'link.txt')\n"
        "os.mkdir('sub')\n"
        "open('sub/inner.txt', 'w').write('x')\n"
        "os.mkfifo('pipe')\n"
        "open('.bashrc', 'w').write('written by the runtime')\n"
    )
    spy = Spy(reaper)
    ended = execute(spy, program, reaper=reaper)
    assert ended.errors == []
    assert service.uploads == [(OWNER, "result.csv")]
    assert [f["filename"] for f in ended.final["uploaded_files"]] == ["result.csv"]
    assert_nothing_left(ended)
    # An execution of a run uploads for the same owner, with the scoped token it was given.
    scoped = execute(
        Spy(reaper),
        "open('result.csv', 'w').write('a,b\\n1,2\\n')\n",
        run_id="run-1",
        upload_token="canary-scoped-token",
        reaper=reaper,
    )
    assert scoped.errors == []
    assert service.uploads[-1] == (OWNER, "result.csv")
    assert service.tokens == [None, "canary-scoped-token"]


# =================================================================================================
# INV-SBX-12  An account's drain waits for that account's work only
# =================================================================================================

OTHER = "tenant-b"
ADMIN = CANARIES["ADMIN_API_KEY"]


class Route:
    """A client's websocket at a route of the sandbox: what it sends, what it is sent."""

    def __init__(self, *messages: str):
        self.scope = {"subprotocols": ["projectdavid.code.v2"]}
        self.client_state = SimpleNamespace(name="CONNECTED")
        self.inbox: asyncio.Queue = asyncio.Queue()
        for message in messages:
            self.inbox.put_nowait(message)
        self.frames: list = []
        self.closed: list = []

    async def accept(self, subprotocol=None):
        pass

    async def receive_text(self):
        return await self.inbox.get()

    async def send_json(self, frame):
        self.frames.append(frame)

    async def send_text(self, text):
        self.frames.append({"type": "stdout", "content": text})

    async def close(self, code=1000):
        self.closed.append(code)


@pytest.fixture
def routes(service, monkeypatch, tmp_path, reaper):
    """The sandbox's own routes and drain, with Core's answers and the processes stood in for.

    Tokens are ``<owner>``, or ``late:<owner>`` for an admission that Core answers once
    ``release`` is set. The process namespace check asks what the real one asks: every running
    sandbox of this test is one that is allowed beside the drain.
    """
    from sandbox.routers import v1
    from sandbox.services.coding import installed

    release = asyncio.Event()

    async def admit(token, *, mode, room=None, role="executor"):
        owner = token.removeprefix("late:")
        if token.startswith("late:"):
            await release.wait()
        return core_artifacts.SandboxAdmission(owner_id=owner)

    async def admit_owner(token, **kwargs):
        return (await admit(token, **kwargs)).owner_id

    async def pending(owner):
        return None

    async def upload(owner, filename, path, **kwargs):
        return {"id": "file_1", "url": "/files/1", "filename": filename}

    monkeypatch.setattr(v1, "admit_session_context", admit)
    monkeypatch.setattr(v1, "admit_session", admit_owner)
    monkeypatch.setattr(v1, "verify_pending_erasure", pending)
    monkeypatch.setattr(v1, "room_manager", RoomManager())
    monkeypatch.setenv("ADMIN_API_KEY", ADMIN)
    monkeypatch.setitem(installed.state, "service", None)
    monkeypatch.setattr(execution, "upload_artifact", upload)
    monkeypatch.setattr(shell_session, "upload_artifact", upload)
    spy = Spy(reaper)
    monkeypatch.setattr(execution, "create_runtime", lambda: spy)
    shell = ShellSpy(reaper)
    monkeypatch.setattr(shell_session, "create_runtime", lambda: shell)
    monkeypatch.setattr(shell_session, "SESSIONS_BASE_DIR", str(tmp_path / "sessions"))
    roots = (service.root / "account_executions", tmp_path / "sessions")
    monkeypatch.setattr(account_drain, "DEFAULT_ROOTS", roots)

    #: Sandboxes that no socket holds, such as the one of a workspace transfer.
    transfers: list = []

    def running():
        return {
            process.pid
            for process in [*spy.processes, *shell.processes, *transfers]
            if process.returncode is None
        }

    monkeypatch.setattr(
        account_drain,
        "namespace_idle",
        lambda proc_root=None, allowed=frozenset(): running() <= set(allowed),
    )
    for name in ("work", "processes", "erasing"):
        getattr(account_drain.activity, name).clear()

    async def drain(owner):
        return await v1.account_drain_endpoint(
            v1.AccountDrainRequest(owner_id=owner), x_api_key=ADMIN
        )

    def files(owner):
        digest = hashlib.sha256(owner.encode()).hexdigest()
        return [root / digest for root in roots if (root / digest).exists()]

    yield SimpleNamespace(
        v1=v1,
        spy=spy,
        shell=shell,
        drain=drain,
        files=files,
        release=release,
        running=running,
        transfers=transfers,
    )
    for name in ("work", "processes", "erasing"):
        getattr(account_drain.activity, name).clear()


async def _wait(condition, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "the condition never held"
        await asyncio.sleep(0.01)


def _execute_message(code: str) -> str:
    return json.dumps({"code": code})


def _refused(response: Exception) -> int:
    return response.value.status_code


SLEEPS = "open('mine.txt', 'w').write('x')\nimport time\ntime.sleep(30)\n"


@pytest.mark.invariant("INV-SBX-12")
def test_an_accounts_drain_waits_for_that_accounts_work_only(routes):
    async def scenario():
        v1 = routes.v1
        # B watches a shell room and runs code; A watches one too and has finished files.
        b_viewer, a_viewer = Route(), Route()
        watching = [
            asyncio.create_task(
                v1.websocket_endpoint(b_viewer, "room-b", False, OTHER, "viewer")
            ),
            asyncio.create_task(
                v1.websocket_endpoint(a_viewer, "room-a", False, OWNER, "viewer")
            ),
        ]
        b_run = Route(_execute_message(SLEEPS))
        b_task = asyncio.create_task(v1.websocket_execute(b_run, OTHER))
        await _wait(lambda: routes.files(OTHER) and routes.running())
        digest = hashlib.sha256(OWNER.encode()).hexdigest()
        finished = Path.cwd() / "account_executions" / digest / "execution-old"
        finished.mkdir(parents=True)
        (finished / "result.txt").write_text("mine")

        answer = await routes.drain(OWNER)

        assert answer == {"owner_id": OWNER, "drained": True}
        assert not routes.files(OWNER), "the drained account keeps nothing"
        assert a_viewer.closed and not b_viewer.closed
        assert routes.running() and routes.files(OTHER), "B's work goes on untouched"
        assert not b_task.done()

        # While B's own work runs, its drain waits.
        with pytest.raises(Exception) as blocked:
            await routes.drain(OTHER)
        assert _refused(blocked) == 409 and routes.files(OTHER) and routes.running()
        for process in routes.spy.processes:
            process.kill()
        await asyncio.wait_for(b_task, 10)
        assert await routes.drain(OTHER) == {"owner_id": OTHER, "drained": True}
        assert not routes.files(OTHER)
        for task in watching:
            task.cancel()
        await asyncio.gather(*watching, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.invariant("INV-SBX-12")
def test_a_shell_of_the_drained_account_is_waited_for_and_another_ones_is_not(routes):
    async def scenario():
        v1 = routes.v1
        a_shell, b_shell = Route(), Route()
        tasks = []
        for socket, owner, room in (
            (a_shell, OWNER, "room-a"),
            (b_shell, OTHER, "room-b"),
        ):
            tasks.append(
                asyncio.create_task(
                    v1.websocket_endpoint(socket, room, False, owner, "executor")
                )
            )
        await _wait(lambda: len(routes.shell.processes) == 2)
        with pytest.raises(Exception) as blocked:
            await routes.drain(OWNER)
        assert _refused(blocked) == 409 and routes.running()
        a_shell.inbox.put_nowait(json.dumps({"action": "disconnect"}))
        await asyncio.wait_for(tasks[0], 10)
        assert await routes.drain(OWNER) == {"owner_id": OWNER, "drained": True}
        assert routes.running(), "B's shell goes on"
        b_shell.inbox.put_nowait(json.dumps({"action": "disconnect"}))
        await asyncio.wait_for(tasks[1], 10)

    asyncio.run(scenario())


@pytest.mark.invariant("INV-SBX-12")
def test_work_that_was_admitted_before_the_drain_holds_it_until_it_ends(routes, reaper):
    async def scenario():
        v1 = routes.v1
        # Admitted, and its code not sent yet: the account's own work all the same.
        waiting = Route()
        task = asyncio.create_task(v1.websocket_execute(waiting, OWNER))
        await _wait(lambda: account_drain.activity.work[OWNER] == 1)
        with pytest.raises(Exception) as blocked:
            await routes.drain(OWNER)
        assert _refused(blocked) == 409
        waiting.inbox.put_nowait(_execute_message("print(1)"))
        await asyncio.wait_for(task, 10)
        # The sandbox of a transfer, which no socket holds, is its owner's too.
        transfer = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "import time; time.sleep(30)", start_new_session=True
        )
        reaper.leaders.append(transfer.pid)
        routes.transfers.append(transfer)
        account_drain.activity.register_process(OTHER, transfer)
        with pytest.raises(Exception) as blocked:
            await routes.drain(OTHER)
        assert _refused(blocked) == 409
        assert await routes.drain(OWNER) == {"owner_id": OWNER, "drained": True}
        transfer.kill()
        await transfer.wait()
        assert await routes.drain(OTHER) == {"owner_id": OTHER, "drained": True}

    asyncio.run(scenario())


@pytest.mark.invariant("INV-SBX-12")
def test_an_admission_answered_after_the_drain_began_starts_nothing(routes):
    async def scenario():
        v1 = routes.v1
        late_run, late_shell, late_viewer = (
            Route(_execute_message("print(1)")),
            Route(),
            Route(),
        )
        tasks = [
            asyncio.create_task(v1.websocket_execute(late_run, f"late:{OWNER}")),
            asyncio.create_task(
                v1.websocket_endpoint(
                    late_shell, "room-a", False, f"late:{OWNER}", "executor"
                )
            ),
            asyncio.create_task(
                v1.websocket_endpoint(
                    late_viewer, "room-a", False, f"late:{OWNER}", "viewer"
                )
            ),
        ]
        await asyncio.sleep(0.05)
        # Core has not answered yet: the account is drained all the same.
        assert await routes.drain(OWNER) == {"owner_id": OWNER, "drained": True}
        routes.release.set()
        await asyncio.wait_for(asyncio.gather(*tasks), 10)
        assert not routes.spy.processes and not routes.shell.processes
        assert not routes.files(OWNER)
        for socket in (late_run, late_shell, late_viewer):
            assert socket.closed == [1008]

    asyncio.run(scenario())


@pytest.mark.invariant("INV-SBX-12")
def test_a_socket_that_sends_no_code_is_closed_and_holds_nothing(routes, monkeypatch):
    monkeypatch.setattr(routes.v1, "FIRST_FRAME_SECONDS", 0.2)

    async def scenario():
        silent = Route()
        await asyncio.wait_for(routes.v1.websocket_execute(silent, OTHER), 5)
        assert silent.closed == [1008] and not routes.spy.processes
        assert not account_drain.activity.work

    asyncio.run(scenario())


# =================================================================================================
# INV-SBX-13  The program that runs is the program that was sent
# =================================================================================================


@pytest.mark.invariant("INV-SBX-13")
@pytest.mark.parametrize(
    "sent,printed",
    [
        ("print(5 ^ 3)", "6\n"),
        (
            'print("caf\u00e9 \u6771\u4eac \u00d7\u00b2\u00f7")',
            "caf\u00e9 \u6771\u4eac \u00d7\u00b2\u00f7\n",
        ),
        ('import re\nprint(re.sub(r"^ab", "X", "abab"))', "Xab\n"),
        ('print("""```\nfenced\n```""")', "```\nfenced\n```\n"),
        ('print("it\u2019s \u201cquoted\u201d")', "it\u2019s \u201cquoted\u201d\n"),
        ("total = 5 - 3", ""),
        (
            '"""doc"""\nfrom __future__ import annotations\nprint(__doc__, os.sep)',
            "doc /\n",
        ),
    ],
)
def test_a_program_runs_as_it_was_sent(service, reaper, sent, printed):
    ended = execute(Spy(reaper), sent, reaper=reaper)
    assert ended.errors == []
    assert ended.stdout == printed


@pytest.mark.invariant("INV-SBX-13")
@pytest.mark.parametrize(
    "sent,printed",
    [
        ("```python\nprint('a')\n```", "a\n"),
        ("```\nprint('a')```\n", "a\n"),
        ("    total = 1\n    print(total)\n", "1\n"),
        ("print(\u201cx\u201d)", "x\n"),
    ],
)
def test_only_a_program_that_does_not_parse_is_repaired(service, reaper, sent, printed):
    ended = execute(Spy(reaper), sent, reaper=reaper)
    assert ended.errors == []
    assert ended.stdout == printed


@pytest.mark.invariant("INV-SBX-13")
def test_a_program_that_does_not_parse_is_refused_with_its_own_line_numbers(
    service, reaper
):
    spy = Spy(reaper)
    ended = execute(spy, "x = 1\ny = (\n", reaper=reaper)
    assert len(ended.errors) == 1 and "line 2" in ended.errors[0]
    assert not spy.processes


# =================================================================================================
# INV-SBX-14  An execution or a shell command ends at its limits, whatever its client does
# =================================================================================================


def shell_errors(socket) -> list[str]:
    return [f["content"] for f in socket.frames if f["type"] == "shell_error"]


@pytest.mark.invariant("INV-SBX-14")
def test_what_a_background_process_prints_after_its_command_counts_too(shell_room):
    spy = ShellSpy(shell_room.reaper, ResourceLimits(output_bytes=MIB))
    session, socket = open_shell(shell_room, runtime=spy)
    command = "(sleep 0.3; head -c 8000000 /dev/zero | tr '\\0' x) & echo started"

    async def scenario():
        started = asyncio.create_task(session.start())
        await socket.run(command)
        await _wait(lambda: shell_errors(socket))
        await socket.leave()
        await asyncio.wait_for(started, 20)

    asyncio.run(scenario())
    assert shell_errors(socket) == ["Execution stopped: it printed more than 1 MiB."]
    assert len(socket.output) <= MIB + len(command) + 2
    assert gone(spy.processes[0].pid)


@pytest.mark.invariant("INV-SBX-14")
def test_a_shell_command_ends_at_its_wall_time(shell_room):
    spy = ShellSpy(shell_room.reaper, ResourceLimits(wall_seconds=1))
    session, socket = open_shell(shell_room, runtime=spy)

    async def scenario():
        started = asyncio.create_task(session.start())
        # A command that ends in time takes its limit with it.
        await socket.run("true")
        await asyncio.sleep(1.3)
        await socket.run("echo still here")
        assert not shell_errors(socket) and "still here" in socket.output
        began = time.monotonic()
        await socket.run("sleep 30")
        assert time.monotonic() - began < 8
        await socket.leave()
        await asyncio.wait_for(started, 20)

    asyncio.run(scenario())
    assert shell_errors(socket) == ["Execution stopped: it ran longer than 1 seconds."]
    assert gone(spy.processes[0].pid)


class Stalls(ShellSocket):
    """A client that stops reading the shell's output."""

    async def send_json(self, frame):
        if frame["type"] == "shell_output" and len(frame["content"]) > 100:
            await asyncio.sleep(3600)
        await super().send_json(frame)


@pytest.mark.invariant("INV-SBX-14")
def test_a_shell_whose_client_does_not_read_ends_and_holds_no_output(
    shell_room, monkeypatch
):
    from sandbox.services import room_manager

    monkeypatch.setattr(room_manager, "SEND_SECONDS", 0.3)
    spy = ShellSpy(shell_room.reaper)
    socket = Stalls()
    session = shell_session.PersistentShellSession(
        socket, ROOM, RoomManager(), owner_id=OWNER, runtime=spy
    )

    async def scenario():
        started = asyncio.create_task(session.start())
        await socket.inbox.put(
            json.dumps({"action": "shell_command", "command": "yes"})
        )
        await _wait(lambda: spy.processes and spy.processes[0].returncode is not None)
        assert len(account_drain.activity.tasks) < 5, "output piled up in the service"
        await socket.leave()
        await asyncio.wait_for(started, 20)

    asyncio.run(scenario())
    assert gone(spy.processes[0].pid)


@pytest.mark.invariant("INV-SBX-14")
def test_an_idle_shell_is_stopped_before_its_files_are_read(shell_room, monkeypatch):
    monkeypatch.setattr(shell_session, "IDLE_TIMEOUT_SECONDS", 1)
    spy = ShellSpy(shell_room.reaper)
    running_at_upload = []

    async def upload(owner, filename, path, **kwargs):
        running_at_upload.append(spy.processes[0].returncode is None)
        return {"id": "file_1", "url": "/files/1"}

    monkeypatch.setattr(shell_session, "upload_artifact", upload)
    session, socket = open_shell(shell_room, runtime=spy)

    async def scenario():
        started = asyncio.create_task(session.start())
        await socket.run("(while true; do echo x >> grow.txt; sleep 0.05; done) &")
        await _wait(lambda: running_at_upload)
        await socket.leave()
        await asyncio.wait_for(started, 20)

    asyncio.run(scenario())
    assert running_at_upload == [False]
    assert [f["context"] for f in socket.frames if f["type"] == "computer_file"] == [
        "idle_timeout"
    ]


class Silent(Socket):
    """A client that stops reading: every send to it waits for ever."""

    async def send_json(self, frame):
        await asyncio.sleep(3600)

    async def send_text(self, text):
        await asyncio.sleep(3600)

    async def close(self):
        self.closes += 1


@pytest.mark.invariant("INV-SBX-14")
def test_an_execution_ends_at_its_wall_time_although_its_client_does_not_read(
    service, reaper, monkeypatch
):
    monkeypatch.setattr(execution, "SEND_SECONDS", 0.5)
    spy = Spy(reaper, ResourceLimits(wall_seconds=1))
    handler = execution.StreamingCodeExecutionHandler(
        OWNER, framed_stdout=True, runtime=spy
    )
    socket, workspace = Silent(), Path(handler.generated_files_dir)
    program, pidfile = with_pidfile(FORK + "print('x', flush=True)\ntime.sleep(30)\n")

    async def run():
        await asyncio.wait_for(
            handler.execute_code_streaming(socket, program, OWNER), 15
        )

    asyncio.run(run())
    assert_nothing_left(Ended(handler, socket, spy, workspace, reaper, pidfile))


@pytest.mark.invariant("INV-SBX-14")
def test_a_line_longer_than_a_pipe_buffer_arrives_whole(service, reaper):
    size = 100 * 1024
    ended = execute(Spy(reaper), f"print('x' * {size}, end='')", reaper=reaper)
    assert ended.errors == []
    frames = [f["content"] for f in ended.frames if f.get("type") == "stdout"]
    assert frames == ["x" * size]


@pytest.mark.invariant("INV-SBX-14")
def test_a_quiet_program_is_given_the_rest_of_its_wall_time(monkeypatch):
    async def quiet():
        await asyncio.sleep(0.01)
        return b""

    handler, process, socket, sent = streaming(ResourceLimits(wall_seconds=300), quiet)
    given = []
    original = asyncio.wait_for

    async def recording(awaitable, timeout):
        given.append(timeout)
        return await original(awaitable, timeout=timeout)

    monkeypatch.setattr(execution.asyncio, "wait_for", recording)
    asyncio.run(handler._stream_process_output(process, socket, "execution"))
    assert given and min(given) > 200, "no shorter silent limit than the wall time"


# =================================================================================================
# INV-SBX-15  What a harvest does not return is named to the client, and its number is bounded
# =================================================================================================


@pytest.mark.invariant("INV-SBX-15", "INV-RUN-11")
def test_a_shell_names_every_file_that_it_does_not_return(
    shell_room, monkeypatch, caplog
):
    monkeypatch.setattr(shell_session, "MAX_HARVEST_FILE_SIZE_MB", 1)
    caplog.set_level("DEBUG", logger=shell_session.logger.name)

    async def upload(owner, filename, path, **kwargs):
        if filename == "fails.txt":
            raise RuntimeError("canary-secret")
        return {"id": f"file_{filename}", "url": "/files/1"}

    monkeypatch.setattr(shell_session, "upload_artifact", upload)
    session, socket = open_shell(
        shell_room, runtime=ShellSpy(shell_room.reaper, ResourceLimits())
    )

    async def scenario():
        started = asyncio.create_task(session.start())
        await socket.run(
            "head -c 2000000 /dev/zero > big.bin; mkdir -p sub/deeper; "
            "echo x > sub/deeper/inner.txt; echo y > ok.txt; echo z > fails.txt; "
            "ln -s ok.txt link.txt"
        )
        await socket.leave()
        await asyncio.wait_for(started, 20)

    asyncio.run(scenario())
    words = socket.frames[-1]
    assert words["type"] == "shell_output"
    for named in (
        "big.bin (larger than 1 MB)",
        "sub/deeper/inner.txt (in a subfolder)",
        "fails.txt (the upload failed)",
        "link.txt (not a regular file)",
    ):
        assert named in words["content"]
    assert "ok.txt" not in words["content"].replace("ok.txt)", "")
    assert [f["filename"] for f in socket.frames if f["type"] == "computer_file"] == [
        "ok.txt"
    ]
    assert "canary-secret" not in json.dumps(socket.frames)
    # The client is told which files they were. The log says that an upload failed, and how.
    assert "an upload failed (RuntimeError)" in caplog.text
    for unsaid in ("fails.txt", "ok.txt", "big.bin", "inner.txt", "canary-secret"):
        assert unsaid not in caplog.text


@pytest.mark.invariant("INV-SBX-15")
def test_a_shell_returns_a_bounded_number_of_files_a_few_at_a_time(
    shell_room, monkeypatch
):
    running, peak, uploaded = [0], [0], []

    async def upload(owner, filename, path, **kwargs):
        running[0] += 1
        peak[0] = max(peak[0], running[0])
        await asyncio.sleep(0.01)
        running[0] -= 1
        uploaded.append(filename)
        return {"id": f"file_{filename}", "url": "/files/1"}

    monkeypatch.setattr(shell_session, "upload_artifact", upload)
    session, socket = open_shell(shell_room, runtime=ShellSpy(shell_room.reaper))

    async def scenario():
        started = asyncio.create_task(session.start())
        await socket.run("for i in $(seq 100 249); do echo $i > f$i.txt; done")
        await socket.leave()
        await asyncio.wait_for(started, 30)

    asyncio.run(scenario())
    assert len(uploaded) == 100 and peak[0] <= 4
    words = socket.frames[-1]["content"]
    assert "(more than 100 files)" in words and "and 30 more" in words


@pytest.mark.invariant("INV-SBX-15")
def test_an_execution_names_what_it_does_not_return(service, reaper, monkeypatch):
    from sandbox.services import harvest

    monkeypatch.setattr(harvest, "MAX_FILES", 2)
    program = (
        "for i in range(4):\n    open(f'f{i}.txt', 'w').write('x')\n"
        "os.makedirs('sub')\nopen('sub/inner.txt', 'w').write('x')\n"
    )
    ended = execute(Spy(reaper), program, reaper=reaper)
    assert ended.errors == []
    assert [name for _, name in service.uploads] == ["f0.txt", "f1.txt"]
    assert ended.stdout == (
        "Files not returned: sub/inner.txt (in a subfolder); f2.txt (more than 2 files); "
        "f3.txt (more than 2 files).\n"
    )
    assert ended.final["status"] == "complete"


# =================================================================================================
# INV-SBX-16  One account holds a bounded number of sandboxes and bytes, and another is served
# =================================================================================================


@pytest.mark.invariant("INV-SBX-16")
def test_an_account_runs_a_bounded_number_of_programs_and_another_is_served(
    routes, monkeypatch
):
    monkeypatch.setenv("SANDBOX_EXECUTIONS_PER_OWNER", "1")

    async def scenario():
        v1 = routes.v1
        running = asyncio.create_task(
            v1.websocket_execute(Route(_execute_message(SLEEPS)), OWNER)
        )
        await _wait(lambda: len(routes.spy.processes) == 1 and routes.running())

        second = Route(_execute_message("print(1)"))
        await asyncio.wait_for(v1.websocket_execute(second, OWNER), 10)
        assert second.closed == [1013] and len(routes.spy.processes) == 1
        assert second.frames == [
            {"error": owner_limits.TOO_MANY_EXECUTIONS.format(most=1)}
        ]

        other = Route(_execute_message("print(2)"))
        await asyncio.wait_for(v1.websocket_execute(other, OTHER), 30)
        assert len(routes.spy.processes) == 2
        assert other.frames[-1]["status"] == "complete"

        routes.spy.processes[0].kill()
        await asyncio.wait_for(running, 10)
        # the program that ended gives its place back
        third = Route(_execute_message("print(3)"))
        await asyncio.wait_for(v1.websocket_execute(third, OWNER), 30)
        assert third.frames[-1]["status"] == "complete"
        assert not owner_limits.held.counts

    asyncio.run(scenario())


@pytest.mark.invariant("INV-SBX-16")
def test_an_account_opens_a_bounded_number_of_shells_and_another_is_served(
    routes, monkeypatch
):
    monkeypatch.setenv("SANDBOX_SHELLS_PER_OWNER", "1")

    async def scenario():
        v1 = routes.v1

        def open_shell(socket, owner, room, role="executor"):
            return asyncio.create_task(
                v1.websocket_endpoint(socket, room, False, owner, role)
            )

        mine, more, theirs, watcher = Route(), Route(), Route(), Route()
        first = open_shell(mine, OWNER, "room-a")
        await _wait(lambda: len(routes.shell.processes) == 1)

        await asyncio.wait_for(open_shell(more, OWNER, "room-a2"), 10)
        assert more.closed == [1013] and len(routes.shell.processes) == 1
        assert [frame["type"] for frame in more.frames] == [
            "shell_error",
            "command_complete",
        ]
        # watching a shell holds no sandbox
        watching = open_shell(watcher, OWNER, "room-a", "viewer")
        other = open_shell(theirs, OTHER, "room-b")
        await _wait(lambda: len(routes.shell.processes) == 2)
        assert not watcher.closed

        for socket in (mine, theirs):
            socket.inbox.put_nowait(json.dumps({"action": "disconnect"}))
        await asyncio.wait_for(asyncio.gather(first, other), 10)
        again = Route()
        reopened = open_shell(again, OWNER, "room-a")
        await _wait(lambda: len(routes.shell.processes) == 3)
        again.inbox.put_nowait(json.dumps({"action": "disconnect"}))
        await asyncio.wait_for(reopened, 10)
        watching.cancel()
        await asyncio.gather(watching, return_exceptions=True)
        assert not owner_limits.held.counts

    asyncio.run(scenario())


@pytest.mark.invariant("INV-SBX-16")
def test_an_accounts_saved_run_workspaces_are_bounded_on_disk(routes, monkeypatch):
    monkeypatch.setenv("SANDBOX_RUN_WORKSPACE_BYTES_PER_OWNER", str(2 * 1024 * 1024))

    async def admit(token, *, mode, room=None, role="executor"):
        return core_artifacts.SandboxAdmission(owner_id=token, run_id=f"run-{token}")

    monkeypatch.setattr(routes.v1, "admit_session_context", admit)
    # what an earlier Run of the account left behind
    kept = core_artifacts.create_workspace(
        str(Path.cwd() / "account_executions"), OWNER, run_id="an-earlier-run"
    )
    (Path(kept) / "big.bin").write_bytes(os.urandom(3 * 1024 * 1024))

    async def scenario():
        mine = Route(_execute_message("print(1)"))
        await asyncio.wait_for(routes.v1.websocket_execute(mine, OWNER), 10)
        assert mine.closed == [1013] and routes.spy.processes == []
        assert mine.frames == [
            {"error": owner_limits.WORKSPACES_FULL.format(megabytes=2)}
        ]
        theirs = Route(_execute_message("print(2)"))
        await asyncio.wait_for(routes.v1.websocket_execute(theirs, OTHER), 30)
        assert theirs.frames[-1]["status"] == "complete"

    asyncio.run(scenario())


@pytest.mark.invariant("INV-SBX-16")
@pytest.mark.parametrize("value", ["", "0", "-1", "many", "1.5"])
def test_a_setting_that_is_no_bound_leaves_the_default_bound(monkeypatch, value):
    for name in (
        "SANDBOX_EXECUTIONS_PER_OWNER",
        "SANDBOX_SHELLS_PER_OWNER",
        "SANDBOX_RUN_WORKSPACE_BYTES_PER_OWNER",
    ):
        monkeypatch.setenv(name, value)
    assert (
        owner_limits.executions_per_owner(),
        owner_limits.shells_per_owner(),
        owner_limits.run_workspace_bytes_per_owner(),
    ) == (8, 4, 10 * 1024**3)


# =================================================================================================
# INV-SBX-17  The sandbox needs one key of its own, which the API takes on its sandbox routes only
# =================================================================================================

SERVICE_KEY = "5e" * 32
ADMIN_KEY = "ad_" + "c4" * 20


class _NoKeys:
    """A database that holds no API key and no user."""

    def query(self, *args):
        return self

    def filter(self, *args):
        return self

    def first(self):
        return None

    def get(self, model, key):
        return SimpleNamespace(is_admin=False)


@pytest.mark.invariant("INV-SBX-17")
def test_the_api_takes_the_sandboxes_key_on_its_sandbox_routes_and_nowhere_else(
    monkeypatch,
):
    from fastapi import HTTPException

    from src.api.entities_api import dependencies

    # The package of the routers gives these two names to their routers.
    files_router = importlib.import_module("src.api.entities_api.routers.files_router")
    sandbox_auth_router = importlib.import_module(
        "src.api.entities_api.routers.sandbox_auth_router"
    )

    monkeypatch.setenv("SANDBOX_SERVICE_KEY", SERVICE_KEY)

    async def caller(key):
        return await dependencies.get_sandbox_caller(key, db=_NoKeys(), request=None)

    assert asyncio.run(caller(SERVICE_KEY)) is dependencies.SANDBOX_SERVICE
    assert dependencies.is_sandbox_or_admin(None, dependencies.SANDBOX_SERVICE)
    # A key of a user who is no administrator opens no sandbox route.
    assert not dependencies.is_sandbox_or_admin(
        _NoKeys(), SimpleNamespace(user_id="u1")
    )
    # Every other route asks for an API key, and the sandbox's key is none.
    with pytest.raises(HTTPException) as refused:
        asyncio.run(dependencies.get_api_key(SERVICE_KEY, db=_NoKeys(), request=None))
    assert refused.value.status_code == 401
    with pytest.raises(HTTPException):
        asyncio.run(caller("9b" * 32))
    # A key that could be guessed through the public port is not taken.
    monkeypatch.setenv("SANDBOX_SERVICE_KEY", "short-service-key")
    with pytest.raises(HTTPException):
        asyncio.run(caller("short-service-key"))

    asks = {
        route.path: any(
            need.call is dependencies.get_sandbox_caller
            for need in route.dependant.dependencies
        )
        for router in (sandbox_auth_router.router, files_router.router)
        for route in router.routes
    }
    assert sum(asks.values()) == 6
    assert asks == {path: "/internal/sandbox/" in path for path in asks}


@pytest.mark.invariant("INV-SBX-17")
def test_the_api_presents_the_sandboxes_key_and_confirms_only_what_it_presents(
    monkeypatch,
):
    from fastapi import HTTPException

    from src.api.entities_api import dependencies
    from src.api.entities_api.services import coding_workspaces, sandbox_drain

    auth = importlib.import_module("src.api.entities_api.routers.sandbox_auth_router")

    monkeypatch.setenv("ADMIN_API_KEY", ADMIN_KEY)
    monkeypatch.setenv("SANDBOX_SERVER_URL", "http://sandbox:8000")
    monkeypatch.setenv("SANDBOX_SERVICE_KEY", SERVICE_KEY)
    sent = []

    def answer(request):
        sent.append(request.headers["X-API-Key"])
        return httpx.Response(200, json={"owner_id": OWNER, "drained": True})

    real = httpx.Client
    monkeypatch.setattr(
        sandbox_drain.httpx,
        "Client",
        lambda **kwargs: real(transport=httpx.MockTransport(answer), **kwargs),
    )
    sandbox_drain.require_sandbox_drain(OWNER)
    assert sent == [SERVICE_KEY]
    assert coding_workspaces._endpoint("status")[1] == {"X-API-Key": SERVICE_KEY}

    def confirm(key):
        return auth.confirm_sandbox_caller(
            auth.SandboxCallerRequest(key=key),
            db=_NoKeys(),
            auth_key=dependencies.SANDBOX_SERVICE,
        )

    assert confirm(SERVICE_KEY) == confirm(ADMIN_KEY) == {"confirmed": True}
    with pytest.raises(HTTPException):
        confirm("9b" * 32)
    monkeypatch.delenv("SANDBOX_SERVICE_KEY")
    assert coding_workspaces._endpoint("status")[1] == {"X-API-Key": ADMIN_KEY}


@pytest.mark.invariant("INV-SBX-17")
def test_the_sandbox_needs_no_other_key_than_its_own(monkeypatch):
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    monkeypatch.setenv("SANDBOX_SERVICE_KEY", SERVICE_KEY)
    monkeypatch.setattr(core_artifacts, "_confirmed", set())
    asked = []

    def api(request):
        asked.append((request.headers["X-API-Key"], request.url.path, request.content))
        right = (
            json.loads(request.content or b"{}").get("key") == "other-" + SERVICE_KEY
        )
        return httpx.Response(200 if right else 403, json={"confirmed": right})

    real = httpx.AsyncClient

    def client(**kwargs):
        kwargs.pop("verify", None)
        return real(transport=httpx.MockTransport(api), **kwargs)

    monkeypatch.setattr(core_artifacts.httpx, "AsyncClient", client)

    assert asyncio.run(core_artifacts.from_the_api(SERVICE_KEY))
    assert not asked, "the key that the service holds needs no question"
    assert not asyncio.run(core_artifacts.from_the_api("9b" * 32))
    assert not asyncio.run(core_artifacts.from_the_api(""))
    assert [(key, path) for key, path, _ in asked] == [
        (SERVICE_KEY, "/v1/internal/sandbox/caller")
    ]


@pytest.mark.invariant("INV-SBX-17")
def test_a_container_that_holds_the_administrators_key_still_serves_the_api(
    monkeypatch,
):
    # An older compose file passes ADMIN_API_KEY only; the API may have been given a key of the
    # sandbox's own meanwhile, and presents it.
    monkeypatch.delenv("SANDBOX_SERVICE_KEY", raising=False)
    monkeypatch.setenv("ADMIN_API_KEY", ADMIN_KEY)
    monkeypatch.setattr(core_artifacts, "_confirmed", set())
    asked = []

    def api(request):
        asked.append((request.headers["X-API-Key"], json.loads(request.content)["key"]))
        return httpx.Response(200, json={"confirmed": True})

    real = httpx.AsyncClient

    def client(**kwargs):
        kwargs.pop("verify", None)
        return real(transport=httpx.MockTransport(api), **kwargs)

    monkeypatch.setattr(core_artifacts.httpx, "AsyncClient", client)
    assert core_artifacts.own_key() == ADMIN_KEY
    assert asyncio.run(core_artifacts.from_the_api(ADMIN_KEY)) and not asked
    assert asyncio.run(core_artifacts.from_the_api(SERVICE_KEY))
    assert asyncio.run(core_artifacts.from_the_api(SERVICE_KEY))
    assert asked == [(ADMIN_KEY, SERVICE_KEY)], "the answer is remembered"


# =================================================================================================
# INV-SBX-18  A browser watches a computer shell through the API, and only watches
# =================================================================================================


class _RelayedSandbox:
    """What the relay connects to: it records the address and whatever it is sent."""

    def __init__(self):
        self.addresses: list = []
        self.sent: list = []

    def __call__(self, address, **kwargs):
        self.addresses.append(address)
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def send(self, message):
        self.sent.append(message)

    async def __aiter__(self):
        yield '{"type": "shell_output", "content": "mine"}'
        await asyncio.Event().wait()


@pytest.fixture
def viewers(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    viewer = importlib.import_module(
        "src.api.entities_api.routers.computer_viewer_router"
    )
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", "s" * 40)
    monkeypatch.setenv("SHELL_SERVER_URL", "ws://sandbox:8000/ws/computer")
    monkeypatch.delenv("SHELL_VIEWERS_PER_OWNER", raising=False)
    sandbox = _RelayedSandbox()
    monkeypatch.setattr(viewer.websockets, "connect", sandbox)
    app = FastAPI()
    app.include_router(viewer.router)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, sandbox=sandbox, module=viewer)


def _ticket(owner, room, **kwargs):
    from src.api.entities_api.utilities.mint_computer_ticket import mint_computer_ticket

    return mint_computer_ticket(user_id=owner, room_id=room, **kwargs)


@pytest.mark.invariant("INV-SBX-18")
def test_a_viewer_is_relayed_to_its_room_as_a_viewer_and_passes_nothing_on(viewers):
    from urllib.parse import parse_qs, urlsplit

    from fastapi import WebSocketDisconnect

    ticket = _ticket(OWNER, "room-a")
    address = f"/ws/computer?room=room-a&token={ticket}&role=executor&elevated=true"
    with viewers.client.websocket_connect(address) as socket:
        assert "mine" in socket.receive_text()
        socket.send_text('{"action": "shell_command", "command": "id"}')
    (asked,) = viewers.sandbox.addresses
    assert asked.startswith("ws://sandbox:8000/ws/computer?")
    assert parse_qs(urlsplit(asked).query) == {
        "room": ["room-a"],
        "role": ["viewer"],
        "token": [ticket],
    }
    assert viewers.sandbox.sent == []

    # Another room's ticket, a ticket that does not let its holder watch, a token of another
    # kind and no ticket at all reach no sandbox.
    run_token = jwt.encode(
        {"sub": "run_1", "iat": time.time(), "exp": time.time() + 30, "room": "room-a"},
        "s" * 40,
        algorithm="HS256",
    )
    for bad in (
        _ticket(OWNER, "room-b"),
        _ticket(OWNER, "room-a", scopes=[]),
        run_token,
        "x",
    ):
        with pytest.raises(WebSocketDisconnect):
            with viewers.client.websocket_connect(
                f"/ws/computer?room=room-a&token={bad}"
            ) as socket:
                socket.receive_text()
    assert len(viewers.sandbox.addresses) == 1


@pytest.mark.invariant("INV-SBX-18")
def test_an_owner_relays_a_bounded_number_of_viewers(viewers, monkeypatch):
    from fastapi import WebSocketDisconnect

    monkeypatch.setenv("SHELL_VIEWERS_PER_OWNER", "1")
    address = "/ws/computer?room=room-a&token={}"
    with viewers.client.websocket_connect(
        address.format(_ticket(OWNER, "room-a"))
    ) as first:
        first.receive_text()
        with pytest.raises(WebSocketDisconnect) as turned_away:
            with viewers.client.websocket_connect(
                address.format(_ticket(OWNER, "room-a"))
            ) as second:
                second.receive_text()
        assert turned_away.value.code == 1013
        with viewers.client.websocket_connect(
            address.format(_ticket(OTHER, "room-a"))
        ) as other:
            assert "mine" in other.receive_text()
    # A viewer's handler may end a moment after its client has left.
    deadline = time.monotonic() + 5
    while viewers.module._watching and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not viewers.module._watching


@pytest.mark.invariant("INV-SBX-18")
def test_the_api_serves_the_viewers_way_to_a_shell():
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    assert "/ws/computer" in [route.path for route in app_routes(app)]


@pytest.mark.invariant("INV-SBX-18")
def test_no_shipped_default_sends_a_browser_to_the_sandboxes_port(code_root):
    # The sandbox publishes none: a viewer goes to the API, or to the proxy in front of it.
    for relative in (
        "apps/core/env.example",
        "apps/core/.env.example",
        "packages/platform/projectdavid_platform/.env.example",
        "packages/platform/projectdavid_platform/start_orchestration.py",
        "apps/core/src/api/entities_api/cli/docker_manager.py",
        "apps/core/src/api/entities_api/routers/sandbox_auth_router.py",
    ):
        text = (code_root / relative).read_text(encoding="utf-8")
        urls = re.findall(r"SHELL_SERVER_EXTERNAL_URL\W{1,4}(ws://[^\s\"',)]+)", text)
        assert urls and not [
            url for url in urls if ":8000/" in url
        ], f"{relative}: {urls}"
    proxy = (
        code_root / "packages/platform/projectdavid_platform/docker/nginx/nginx.conf"
    )
    assert "location /ws/ {" in proxy.read_text(encoding="utf-8")


# --- INV-SBX-19: what the model reads of an execution's output is bounded ----------------------

_LONG = "FIRST " + "x" * 200_000 + " LAST"


def _sandbox_handler(monkeypatch, module):
    """A real handler with a stand-in for the Run's records; returns it and what the model got."""
    answered = {}

    async def done(*args, **kwargs):
        if "content" in kwargs:
            answered.update(kwargs)
        return SimpleNamespace(id="action_1")

    async def at_once(function, *args, **kwargs):
        return function(*args, **kwargs)

    mixin = (
        module.CodeInterpreterMixin
        if hasattr(module, "CodeInterpreterMixin")
        else module.ShellExecutionMixin
    )
    service = mixin()
    service._native_exec = SimpleNamespace(
        create_action=done, submit_tool_output=done, update_action_status=done
    )
    service.submit_tool_output = done
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", "s" * 40)
    if hasattr(module, "run_tracked_sync"):  # the shell's handler has no blocking call
        monkeypatch.setattr(module, "run_tracked_sync", at_once)
    return service, answered


def _is_clipped(told: str) -> bool:
    return len(told) < 33_000 and "FIRST" in told and "LAST" in told and "left out" in told


@pytest.mark.invariant("INV-SBX-19")
@pytest.mark.parametrize(
    "frame", [{"type": "stdout"}, {"type": "error"}], ids=["ran", "failed"]
)
def test_the_model_reads_a_bounded_part_of_what_a_program_wrote(monkeypatch, frame):
    from src.api.entities_api.orchestration.mixins import code_interpreter_mixin as code

    service, answered = _sandbox_handler(monkeypatch, code)
    frames = [{**frame, "content": _LONG}, {"type": "status", "content": "complete"}]
    service.code_execution_client = SimpleNamespace(
        stream_output=lambda code, token: map(json.dumps, frames)
    )

    async def go():
        call = service.handle_code_interpreter_action(
            "thread_1", "run_1", "asst_1", {"code": "print(1)"}, tool_call_id="call_1"
        )
        return [json.loads(item) async for item in call]

    shown = asyncio.run(go())

    assert _is_clipped(answered["content"])
    # the client still receives all of it
    assert any(
        item.get("chunk", {}).get("type") == "content"
        and _LONG in item["chunk"]["content"]
        for item in shown
    )


@pytest.mark.invariant("INV-SBX-19")
@pytest.mark.parametrize("word", ["done", "error: it broke"], ids=["ran", "failed"])
def test_the_model_reads_a_bounded_part_of_what_a_command_wrote(monkeypatch, word):
    from src.api.entities_api.orchestration.mixins import shell_execution_mixin as shell

    service, answered = _sandbox_handler(monkeypatch, shell)
    printed = f"{_LONG[:-5]} {word} LAST"

    async def commands(*args, **kwargs):
        yield printed

    monkeypatch.setattr(shell, "run_shell_commands_async", commands)

    async def go():
        call = service.handle_shell_action(
            "thread_1", "run_1", "asst_1", {"commands": ["ls"]}, tool_call_id="call_1"
        )
        return [json.loads(item) async for item in call]

    shown = asyncio.run(go())

    assert _is_clipped(answered["content"])
    assert any(item.get("chunk", {}).get("content") == printed for item in shown)


@pytest.mark.invariant("INV-SBX-19")
def test_a_short_output_reaches_the_model_as_it_is():
    from src.api.entities_api.services.tool_output import MODEL_OUTPUT_CHARS, for_model

    text = "a" * MODEL_OUTPUT_CHARS
    assert for_model(text) is text
    assert len(for_model(text + "b")) < MODEL_OUTPUT_CHARS + 200
