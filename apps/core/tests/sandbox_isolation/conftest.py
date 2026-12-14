"""Real-runtime isolation regression suite for the Code Interpreter sandbox.

These tests start real Firejail and gVisor sandboxes and run hostile probes in
them, through the same ``StreamingCodeExecutionHandler`` that serves requests.
They skip when a runtime is not installed. Set ``SANDBOX_ISOLATION_REQUIRED=1``
(the ``sandbox-isolation`` workflow does) and a missing or broken runtime fails
the run instead, so CI cannot pass by skipping.

``none`` and ``firejail`` are the unsafe, development-only runtimes. The service
refuses them without an acknowledgement, so the harness sets it for them: ``none`` is
the negative control (it must leak, which proves that the probes can see a leak at
all) and Firejail documents what the old wrapper leaves open. gVisor is the runtime
that the platform runs.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

REQUIRED = os.getenv("SANDBOX_ISOLATION_REQUIRED") == "1"
RUNTIMES = ("none", "firejail", "gvisor")
#: What an operator sets to be allowed an unsafe runtime (never for gVisor).
UNSAFE = {
    "SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE": "generated-code-can-reach-the-host-and-other-tenants"
}
CANARY_ENV = "CANARY_SANDBOX_SERVICE_SECRET"
CANARY_VALUE = "canary-never-a-real-credential-7f3a"


def _owner_dir(root: Path, owner: str) -> Path:
    digest = hashlib.sha256(owner.encode()).hexdigest()
    return root / "account_executions" / digest


@dataclass
class Outcome:
    frames: list = field(default_factory=list)
    handler: object = None
    workspace: str = ""
    seconds: float = 0.0

    @property
    def stdout(self) -> str:
        return "".join(
            frame.get("content", "")
            for frame in self.frames
            if isinstance(frame, dict) and frame.get("type") == "stdout"
        )

    @property
    def errors(self) -> list[str]:
        return [
            frame["error"]
            for frame in self.frames
            if isinstance(frame, dict) and "error" in frame
        ]

    @property
    def exit_code(self):
        for frame in self.frames:
            if isinstance(frame, dict) and frame.get("status") == "process_complete":
                return frame["exit_code"]
        return None

    def result(self) -> dict:
        """The last line of output that is a JSON object."""
        for line in reversed(self.stdout.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    return json.loads(line)
                except ValueError:
                    continue
        raise AssertionError(
            f"probe printed no JSON result. stdout={self.stdout[-800:]!r} "
            f"errors={self.errors!r}"
        )


class Harness:
    def __init__(self, root: Path, state_dir: Path, monkeypatch):
        self.root = root
        self.state_dir = state_dir
        self.monkeypatch = monkeypatch
        from sandbox.services import code_execution_service as module

        self.module = module
        monkeypatch.chdir(root)
        monkeypatch.setenv("SANDBOX_GVISOR_STATE_DIR", str(state_dir))
        monkeypatch.setenv(CANARY_ENV, CANARY_VALUE)
        monkeypatch.setenv("ADMIN_API_KEY", "canary-admin-key-not-real")
        monkeypatch.setenv("SANDBOX_AUTH_SECRET", "canary-auth-secret-not-real")
        for name in list(os.environ):
            if name.startswith("SANDBOX_LIMIT_"):
                monkeypatch.delenv(name)
        self.uploads: list[tuple[str, str]] = []

        async def fake_upload(owner, filename, path, **kwargs):
            self.uploads.append((owner, filename))
            return {"id": f"file_{len(self.uploads)}", "filename": filename}

        monkeypatch.setattr(module, "upload_artifact", fake_upload)
        # The regex blocklist is not a security boundary. Probes go straight
        # to the runtime so the test measures the sandbox, not the blocklist.
        monkeypatch.setattr(
            module.StreamingCodeExecutionHandler,
            "_validate_code_security",
            lambda self, code: True,
        )

    # ---- environment ----

    def limits(self, **knobs: str) -> None:
        for name, value in knobs.items():
            self.monkeypatch.setenv(f"SANDBOX_LIMIT_{name.upper()}", str(value))

    def tenant_dir(self, owner: str) -> Path:
        path = _owner_dir(self.root, owner)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def plant_victim(self, owner: str = "tenant-b") -> Path:
        """A second tenant's workspace with a file that must stay private."""
        victim = self.tenant_dir(owner) / "execution-victim"
        victim.mkdir(exist_ok=True)
        (victim / "secret.txt").write_text("TENANT-B-SECRET")
        return victim

    # ---- execution ----

    def run(
        self,
        runtime: str,
        code: str,
        *,
        owner: str = "tenant-a",
        run_id: str | None = None,
        env: dict | None = None,
    ) -> Outcome:
        self.monkeypatch.setenv("SANDBOX_RUNTIME", runtime)
        for key, value in ({} if runtime == "gvisor" else UNSAFE).items():
            self.monkeypatch.setenv(key, value)
        for key, value in (env or {}).items():
            self.monkeypatch.setenv(key, value)
        handler = self.module.StreamingCodeExecutionHandler(
            owner, run_id=run_id, framed_stdout=True
        )
        outcome = Outcome(handler=handler, workspace=handler.generated_files_dir)

        class Socket:
            async def send_json(self_inner, frame):
                outcome.frames.append(frame)

            async def send_text(self_inner, text):
                outcome.frames.append({"type": "stdout", "content": text})

            async def close(self_inner):
                return None

        started = time.monotonic()
        asyncio.run(handler.execute_code_streaming(Socket(), code, owner))
        outcome.seconds = time.monotonic() - started
        return outcome


def _availability(runtime: str, state_dir: Path) -> str | None:
    """None when usable, otherwise the reason it is not."""
    if runtime == "none":
        return None
    os.environ["SANDBOX_GVISOR_STATE_DIR"] = str(state_dir)
    from sandbox.services.isolation import create_runtime
    from sandbox.services.isolation.policy import IsolationError

    try:
        unsafe = {} if runtime == "gvisor" else UNSAFE
        create_runtime({**os.environ, "SANDBOX_RUNTIME": runtime, **unsafe}).preflight()
    except IsolationError as error:
        return str(error)
    except Exception as error:  # noqa: BLE001 - report, do not crash collection
        return f"{type(error).__name__}: {error}"
    return None


def _scratch_base() -> str:
    """Scratch space for the service root and the gVisor state.

    It must not be /tmp: gVisor mounts its own tmpfs there, which would hide a
    leak by accident instead of by isolation. It must not be below a home
    directory or /var either: Firejail's ``--private`` replaces the home
    directory and refuses these. ``SANDBOX_ISOLATION_BASE`` overrides.
    """
    candidates = [os.getenv("SANDBOX_ISOLATION_BASE")] + [
        f"{root}/sandbox-isolation-{os.getuid()}" for root in ("/srv", "/opt", "/mnt")
    ]
    for candidate in candidates:
        if not candidate:
            continue
        try:
            os.makedirs(candidate, mode=0o700, exist_ok=True)
        except OSError:
            continue
        if os.access(candidate, os.W_OK):
            return candidate
    reason = "no writable scratch directory outside /tmp, /var and home; set SANDBOX_ISOLATION_BASE"
    if REQUIRED:
        pytest.fail(reason)
    pytest.skip(reason)


def _release_state(path: Path) -> None:
    """Root mode runsc leaves one nsfs mount in its state directory."""
    from sandbox.services.isolation import remove_tree

    for mount in path.glob("runsc/null-netns"):
        subprocess.run(["umount", "-l", str(mount)], capture_output=True)
    remove_tree(path)


@pytest.fixture(scope="session")
def gvisor_state() -> Path:
    path = Path(tempfile.mkdtemp(prefix="sbx-state-", dir=_scratch_base()))
    path.chmod(0o700)
    yield path
    _release_state(path)


@pytest.fixture(scope="session")
def available(gvisor_state):
    cache: dict[str, str | None] = {}

    def check(runtime: str):
        if runtime not in cache:
            cache[runtime] = _availability(runtime, gvisor_state)
        reason = cache[runtime]
        if reason is not None:
            message = f"{runtime} runtime unavailable: {reason}"
            if REQUIRED:
                pytest.fail(message)
            pytest.skip(message)

    return check


@pytest.fixture
def harness(gvisor_state, monkeypatch):
    from sandbox.services.isolation import remove_tree

    root = Path(tempfile.mkdtemp(prefix="sbx-service-", dir=_scratch_base()))
    try:
        yield Harness(root, gvisor_state, monkeypatch)
    finally:
        remove_tree(root)


@pytest.fixture
def loopback_listener():
    """A host TCP listener on loopback. Sandboxed code must not reach it."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        yield listener.getsockname()[1]


@pytest.fixture
def service_secret_process():
    """A host process whose environment holds a credential, as the service's does."""
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        env={**os.environ, CANARY_ENV: CANARY_VALUE},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.2)
    try:
        yield process
    finally:
        process.kill()
        process.wait()


def probe(source: str, **tokens: str) -> str:
    """Source of a probe: dedented, with ``__NAME__`` tokens replaced."""
    code = textwrap.dedent(source)
    for name, value in tokens.items():
        code = code.replace(f"__{name.upper()}__", value)
    return code


__all__ = ["Harness", "Outcome", "RUNTIMES", "UNSAFE", "probe", "shutil"]
