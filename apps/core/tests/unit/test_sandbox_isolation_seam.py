"""The isolation seam: runtime selection, limits, Firejail options, handler wiring.

No sandbox runtime is started here. The real-runtime suite is in
``tests/sandbox_isolation``.
"""

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sandbox.services import code_execution_service as module
from sandbox.services.isolation import (
    HARDENED_LIMITS,
    UNSAFE_ACKNOWLEDGEMENT,
    UNSAFE_ACKNOWLEDGEMENT_VARIABLE,
    IsolationConfigError,
    IsolationUnavailable,
    LimitExceeded,
    ResourceLimits,
    build_child_env,
    create_runtime,
    limits_from_env,
    resolve_runtime_name,
    selection,
)
from sandbox.services.isolation.base import Launched, SandboxRuntime
from sandbox.services.isolation.legacy import (
    FirejailRuntime,
    NoIsolationRuntime,
    firejail_options,
)
from sandbox.services.isolation.policy import (
    ADDRESS_SPACE_PER_CPU,
    MIB,
    address_space_bytes,
)

# ───────────────────────────── runtime selection ─────────────────────────────


UNSAFE = {UNSAFE_ACKNOWLEDGEMENT_VARIABLE: UNSAFE_ACKNOWLEDGEMENT}


@pytest.mark.parametrize(
    "environ,expected",
    [
        # gVisor is the default; the retired switch chooses nothing.
        ({}, ("gvisor", "default")),
        ({"DISABLE_FIREJAIL": "true"}, ("gvisor", "default")),
        ({"DISABLE_FIREJAIL": "True"}, ("gvisor", "default")),
        ({"DISABLE_FIREJAIL": "false"}, ("gvisor", "default")),
        ({"SANDBOX_RUNTIME": "gvisor"}, ("gvisor", "SANDBOX_RUNTIME")),
        ({"SANDBOX_RUNTIME": " GVisor "}, ("gvisor", "SANDBOX_RUNTIME")),
        ({"SANDBOX_RUNTIME": ""}, ("gvisor", "default")),
        (
            {"SANDBOX_RUNTIME": "gvisor", "DISABLE_FIREJAIL": "true"},
            ("gvisor", "SANDBOX_RUNTIME"),
        ),
        # An unsafe runtime is honoured only with the acknowledgement.
        ({"SANDBOX_RUNTIME": "none", **UNSAFE}, ("none", "SANDBOX_RUNTIME")),
        (
            {"SANDBOX_RUNTIME": "firejail", "DISABLE_FIREJAIL": "true", **UNSAFE},
            ("firejail", "SANDBOX_RUNTIME"),
        ),
    ],
)
def test_runtime_selection(environ, expected):
    assert resolve_runtime_name(environ) == expected


@pytest.mark.parametrize("name", ["none", "firejail"])
def test_an_unsafe_runtime_is_refused_without_the_acknowledgement(name):
    with pytest.raises(IsolationConfigError, match=UNSAFE_ACKNOWLEDGEMENT_VARIABLE):
        resolve_runtime_name({"SANDBOX_RUNTIME": name})
    with pytest.raises(IsolationConfigError):
        resolve_runtime_name(
            {"SANDBOX_RUNTIME": name, UNSAFE_ACKNOWLEDGEMENT_VARIABLE: "true"}
        )


@pytest.mark.parametrize("value", ["kata", "firecracker", "docker", "gvisor2", "off"])
def test_unknown_runtime_is_a_configuration_error_not_a_fallback(value):
    with pytest.raises(IsolationConfigError):
        resolve_runtime_name({"SANDBOX_RUNTIME": value})
    with pytest.raises(IsolationConfigError):
        create_runtime({"SANDBOX_RUNTIME": value})


def test_runtime_classes_and_default_limits():
    none = create_runtime({"SANDBOX_RUNTIME": "none", **UNSAFE})
    firejail = create_runtime({"SANDBOX_RUNTIME": "firejail", **UNSAFE})
    gvisor = create_runtime({})
    assert isinstance(none, NoIsolationRuntime) and none.isolating is False
    assert isinstance(firejail, FirejailRuntime) and firejail.isolating is True
    assert gvisor.name == "gvisor" and gvisor.isolating is True
    # No runtime starts unlimited: the unsafe ones start from the hardened limits too.
    assert none.limits == firejail.limits == gvisor.limits == HARDENED_LIMITS


# ──────────────────────────────── limits ────────────────────────────────


def test_limit_overrides_replace_and_remove_limits():
    limits = limits_from_env(
        {
            "SANDBOX_LIMIT_MEMORY_MB": "512",
            "SANDBOX_LIMIT_WALL_SECONDS": "0",
            "SANDBOX_LIMIT_PROCESSES": "unlimited",
            "SANDBOX_LIMIT_OUTPUT_MB": " 2 ",
        },
        HARDENED_LIMITS,
    )
    assert limits.memory_bytes == 512 * MIB
    assert limits.wall_seconds is None and limits.processes is None
    assert limits.output_bytes == 2 * MIB
    assert limits.cpu_seconds == HARDENED_LIMITS.cpu_seconds


@pytest.mark.parametrize("value", ["abc", "-5", "1.5", "10MB", "1e3"])
def test_a_malformed_limit_is_an_error_not_unlimited(value):
    with pytest.raises(IsolationConfigError):
        limits_from_env({"SANDBOX_LIMIT_MEMORY_MB": value}, HARDENED_LIMITS)


def test_address_space_is_a_multiple_of_memory_plus_a_share_per_cpu():
    assert address_space_bytes(ResourceLimits()) is None
    assert address_space_bytes(ResourceLimits(memory_bytes=100), cpus=0) == 400
    assert (
        address_space_bytes(ResourceLimits(memory_bytes=100), cpus=8)
        == 400 + 8 * ADDRESS_SPACE_PER_CPU
    )
    assert address_space_bytes(ResourceLimits(memory_bytes=100)) >= 400 + (
        ADDRESS_SPACE_PER_CPU
    )


def test_unenforced_limits_are_reported_not_ignored():
    runtime = create_runtime(
        {"SANDBOX_RUNTIME": "none", "SANDBOX_LIMIT_PROCESSES": "8", **UNSAFE}
    )
    # Memory and the workspace are judged by the host watchdog even without a
    # runtime to help; the rlimits need a runtime that can set them.
    assert selection.unenforced_limits(runtime) == [
        "cpu_seconds",
        "file_size_bytes",
        "open_files",
        "processes",
        "tmp_bytes",
    ]
    firejail = create_runtime({"SANDBOX_RUNTIME": "firejail", **UNSAFE})
    assert selection.unenforced_limits(firejail) == ["tmp_bytes"]
    assert selection.unenforced_limits(create_runtime({})) == []


# ───────────────────── Firejail options (regression for GAP-20) ─────────────────────


def test_firejail_options_are_accepted_by_firejail_0_9_72():
    options = firejail_options("/ws", ResourceLimits())
    # Firejail 0.9.72 rejects a bare --net and a bare --env=NAME, so the old
    # argument list could not start any code.
    assert "--net" not in options
    assert "--net=none" in options
    assert not any(option.startswith("--env") for option in options)
    assert options[:3] == ["--quiet", "--private=/ws", "--noprofile"]
    assert {"--seccomp", "--caps.drop=all", "--nogroups"} <= set(options)


def test_firejail_applies_rlimits_only_for_limits_that_are_set():
    assert not any(
        option.startswith("--rlimit")
        for option in firejail_options("/ws", ResourceLimits())
    )
    options = firejail_options(
        "/ws",
        ResourceLimits(
            memory_bytes=100,
            cpu_seconds=7,
            processes=9,
            file_size_bytes=11,
            open_files=13,
        ),
    )
    assert (
        f"--rlimit-as={address_space_bytes(ResourceLimits(memory_bytes=100))}"
        in options
    )
    assert "--rlimit-cpu=7" in options
    assert "--rlimit-nproc=9" in options
    assert "--rlimit-fsize=11" in options
    assert "--rlimit-nofile=13" in options


def test_child_environment_never_carries_service_credentials():
    environ = {
        "PATH": "/usr/bin",
        "LC_ALL": "C",
        "MPLCONFIGDIR": "/cache",
        "ADMIN_API_KEY": "secret",
        "SANDBOX_AUTH_SECRET": "secret",
        "DATABASE_URL": "mysql://user:pw@host/db",
        "AWS_SECRET_ACCESS_KEY": "secret",
        "UPLOAD_TOKEN": "secret",
    }
    assert build_child_env(environ) == {
        "PATH": "/usr/bin",
        "LC_ALL": "C",
        "MPLCONFIGDIR": "/cache",
    }


# ───────────────────────── startup check fails closed ─────────────────────────


class Stub(SandboxRuntime):
    name = "stub"
    isolating = True

    def __init__(self, limits=None, *, fail=None):
        super().__init__(limits or ResourceLimits())
        self.fail = fail
        self.requests = []

    def preflight(self):
        if self.fail:
            raise IsolationUnavailable(self.fail)
        return {"runtime": "stub"}

    async def launch(self, request):
        self.requests.append(request)
        proc = SimpleNamespace(
            stdout=SimpleNamespace(read=AsyncMock(side_effect=[b"hi\n", b""])),
            wait=AsyncMock(return_value=0),
            returncode=0,
            pid=None,
        )
        return Launched(process=proc, runtime="stub", cleanup=self.cleanup)

    async def cleanup(self):
        self.cleaned = True


def test_startup_check_records_ready_and_failed(monkeypatch, caplog):
    monkeypatch.setattr(selection, "create_runtime", lambda environ=None: Stub())
    assert selection.startup_check()["state"] == "ready"
    monkeypatch.setattr(
        selection, "create_runtime", lambda environ=None: Stub(fail="no runsc")
    )
    with caplog.at_level("ERROR"):
        state = selection.startup_check()
    # The status says why in fixed words; the text of the failure is the operator's, in the log.
    assert state == {
        "state": "failed",
        "runtime": "stub",
        "reason": selection.FAILED_UNAVAILABLE,
    }
    assert "no runsc" in caplog.text
    assert selection.status()["state"] == "failed"
    selection.reset_status()


def test_startup_check_records_a_bad_configuration(monkeypatch, caplog):
    def broken(environ=None):
        raise IsolationConfigError("SANDBOX_RUNTIME must be one of")

    monkeypatch.setattr(selection, "create_runtime", broken)
    with caplog.at_level("ERROR"):
        state = selection.startup_check()
    assert state == {"state": "failed", "reason": selection.FAILED_CONFIGURATION}
    assert "SANDBOX_RUNTIME must be one of" in caplog.text
    selection.reset_status()


def test_startup_check_never_keeps_the_text_of_an_unexpected_failure(
    monkeypatch, caplog
):
    class Crashing(Stub):
        def preflight(self):
            raise RuntimeError("/srv/secret-path exploded")

    monkeypatch.setattr(selection, "create_runtime", lambda environ=None: Crashing())
    with caplog.at_level("ERROR"):
        state = selection.startup_check()
    assert state["state"] == "failed"
    assert state["reason"] == selection.FAILED_PREFLIGHT
    assert "secret-path" not in str(state)
    assert "secret-path" in caplog.text
    selection.reset_status()


# ───────────────────────── the handler launches through the seam ─────────────────────────


@pytest.fixture
def service(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl_cache"))
    monkeypatch.setenv("ADMIN_API_KEY", "never-in-child")
    selection.reset_status()
    sent = []
    socket = SimpleNamespace(
        send_json=AsyncMock(side_effect=lambda frame: sent.append(frame)),
        send_text=AsyncMock(),
        close=AsyncMock(),
    )
    return SimpleNamespace(socket=socket, sent=sent, root=tmp_path)


def test_handler_hands_the_runtime_a_filtered_environment_and_cleans_up(service):
    runtime = Stub()
    handler = module.StreamingCodeExecutionHandler(
        "owner", framed_stdout=True, runtime=runtime
    )
    workspace = Path(handler.generated_files_dir)
    asyncio.run(handler.execute_code_streaming(service.socket, "print(1)", "owner"))
    request = runtime.requests[0]
    assert Path(request.workspace) == workspace
    assert Path(request.script).parent == workspace
    assert "ADMIN_API_KEY" not in request.env
    assert request.limits == runtime.limits
    assert runtime.cleaned is True
    assert not workspace.exists()
    assert service.sent[-1]["status"] == "complete"


def test_handler_refuses_to_run_when_the_runtime_failed_its_startup_check(
    service, monkeypatch
):
    runtime = Stub()
    monkeypatch.setattr(
        selection,
        "_status",
        {"state": "failed", "runtime": "stub", "reason": "no runsc"},
    )
    handler = module.StreamingCodeExecutionHandler(
        "owner", framed_stdout=True, runtime=runtime
    )
    asyncio.run(handler.execute_code_streaming(service.socket, "print(1)", "owner"))
    assert runtime.requests == []
    assert service.sent == [
        {"error": "Execution sandbox unavailable. Contact the operator."}
    ]
    assert not Path(handler.generated_files_dir).exists()


def _stream(limits, readline):
    handler = module.StreamingCodeExecutionHandler.__new__(
        module.StreamingCodeExecutionHandler
    )
    handler.framed_stdout = True
    handler.active_processes = {}
    handler.limits = limits
    proc = SimpleNamespace(
        stdout=SimpleNamespace(read=lambda size: readline()),
        wait=AsyncMock(return_value=0),
    )
    socket = SimpleNamespace(send_json=AsyncMock(), send_text=AsyncMock())
    return handler, proc, socket


def test_output_cap_raises_a_limit_with_a_safe_message():
    handler, proc, socket = _stream(
        ResourceLimits(output_bytes=10), AsyncMock(return_value=b"x" * 11 + b"\n")
    )
    with pytest.raises(LimitExceeded) as excinfo:
        asyncio.run(handler._stream_process_output(proc, socket, "run"))
    assert excinfo.value.limit == "output_bytes"
    socket.send_json.assert_not_awaited()


def test_wall_clock_limit_applies_even_while_output_keeps_coming():
    async def chatty():
        await asyncio.sleep(0.05)
        return b"tick\n"

    handler, proc, socket = _stream(ResourceLimits(wall_seconds=0.2), chatty)
    with pytest.raises(LimitExceeded) as excinfo:
        asyncio.run(handler._stream_process_output(proc, socket, "run"))
    assert excinfo.value.limit == "wall_seconds"


def test_a_quiet_program_is_bounded_by_its_wall_limit_alone(monkeypatch):
    """There is no idle limit (spec 013 T049): with no wall limit a quiet read is awaited
    with no timeout at all."""

    async def silent():
        await asyncio.sleep(0.05)
        return b""

    async def no_timeout(*args, **kwargs):
        raise AssertionError("a quiet program was given a timeout")

    handler, proc, socket = _stream(ResourceLimits(), silent)
    monkeypatch.setattr(module.asyncio, "wait_for", no_timeout)
    assert asyncio.run(handler._stream_process_output(proc, socket, "run")) == 0


def test_limit_message_reaches_the_client_and_the_process_is_killed(
    service, monkeypatch
):
    class Hanging(Stub):
        async def launch(self, request):
            launched = await super().launch(request)

            async def hang():
                await asyncio.sleep(60)

            launched.process.stdout.read = lambda size: hang()
            launched.process.returncode = None
            launched.process.communicate = AsyncMock()
            return launched

    killed = []
    monkeypatch.setattr(module, "terminate_process", lambda proc: killed.append(proc))
    runtime = Hanging(ResourceLimits(wall_seconds=1))
    handler = module.StreamingCodeExecutionHandler(
        "owner", framed_stdout=True, runtime=runtime
    )
    asyncio.run(handler.execute_code_streaming(service.socket, "print(1)", "owner"))
    assert {"error": "Execution stopped: it ran longer than 1 seconds."} in service.sent
    assert killed, "the process group must be killed when a limit stops the run"
    assert runtime.cleaned is True
    assert not Path(handler.generated_files_dir).exists()


def test_default_handler_selects_gvisor_and_the_retired_switch_chooses_nothing(
    monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl_cache"))
    monkeypatch.delenv("SANDBOX_RUNTIME", raising=False)
    monkeypatch.delenv(UNSAFE_ACKNOWLEDGEMENT_VARIABLE, raising=False)
    assert module.StreamingCodeExecutionHandler("owner").runtime.name == "gvisor"
    monkeypatch.setenv("DISABLE_FIREJAIL", "true")
    assert module.StreamingCodeExecutionHandler("owner").runtime.name == "gvisor"
    monkeypatch.setenv("SANDBOX_RUNTIME", "none")
    handler = module.StreamingCodeExecutionHandler("owner")
    assert handler.runtime is None, "an unacknowledged unsafe runtime is not started"
    monkeypatch.setenv(UNSAFE_ACKNOWLEDGEMENT_VARIABLE, UNSAFE_ACKNOWLEDGEMENT)
    assert module.StreamingCodeExecutionHandler("owner").runtime.name == "none"
    assert os.environ["DISABLE_FIREJAIL"] == "true"
