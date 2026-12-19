"""Deterministic sandbox subprocess tests; no inference or artifact service."""

import asyncio
import importlib
import os
from pathlib import Path

import pytest


@pytest.fixture
def sandbox_modules(monkeypatch, tmp_path):
    source = Path(__file__).resolve().parents[2] / "src/api"
    monkeypatch.syspath_prepend(str(source))
    monkeypatch.chdir(tmp_path)
    # These tests cover filesystem lifecycle, NOT isolation: the unsafe runtime, acknowledged.
    monkeypatch.setenv("SANDBOX_RUNTIME", "none")
    monkeypatch.setenv(
        "SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE",
        "generated-code-can-reach-the-host-and-other-tenants",
    )
    service = importlib.import_module("sandbox.services.code_execution_service")
    workspaces = importlib.import_module("sandbox.services.run_workspaces")
    return service, workspaces


class Socket:
    def __init__(self):
        self.frames = []
        self.closed = False

    async def send_json(self, frame):
        self.frames.append(frame)

    async def send_text(self, frame):
        self.frames.append(frame)

    async def close(self):
        self.closed = True

    @property
    def artifacts(self):
        return [
            artifact
            for frame in self.frames
            if isinstance(frame, dict) and frame.get("status") == "complete"
            for artifact in frame["uploaded_files"]
        ]

    @property
    def errors(self):
        return [
            frame["error"]
            for frame in self.frames
            if isinstance(frame, dict) and "error" in frame
        ]


async def execute(service, owner, run, code):
    handler = service.StreamingCodeExecutionHandler(owner_id=owner, run_id=run)
    socket = Socket()
    await handler.execute_code_streaming(socket, code, owner)
    assert socket.closed
    return handler, socket


def test_successive_calls_publish_final_artifact_without_regeneration(
    sandbox_modules, monkeypatch
):
    service, _ = sandbox_modules
    uploads = []

    async def upload(owner, name, path):
        uploads.append((owner, name, Path(path).read_bytes()))
        return {"id": f"file_{len(uploads)}", "filename": name, "url": "signed"}

    monkeypatch.setattr(service, "upload_artifact", upload)

    async def scenario():
        first, one = await execute(
            service,
            "tenant_a",
            "run_1",
            "from pathlib import Path\nPath('essay.md').write_text('original')",
        )
        second, two = await execute(
            service,
            "tenant_a",
            "run_1",
            "from pathlib import Path\nassert Path('essay.md').read_text() == 'original'\nPath('final.txt').write_text(Path('essay.md').read_text() + ' final')",
        )
        third, three = await execute(
            service,
            "tenant_a",
            "run_1",
            "from pathlib import Path\nassert Path('final.txt').read_text() == 'original final'",
        )
        assert (
            first.generated_files_dir
            == second.generated_files_dir
            == third.generated_files_dir
        )
        assert not (one.errors or two.errors or three.errors)
        assert [x["filename"] for x in one.artifacts] == ["essay.md"]
        assert [x["filename"] for x in two.artifacts] == ["final.txt"]
        assert three.artifacts == []
        assert uploads == [
            ("tenant_a", "essay.md", b"original"),
            ("tenant_a", "final.txt", b"original final"),
        ]
        assert not list(Path(first.generated_files_dir).glob("*.py"))
        for owner, run in [("tenant_a", "run_2"), ("tenant_b", "run_1")]:
            other, result = await execute(
                service,
                owner,
                run,
                "from pathlib import Path\nassert not Path('essay.md').exists()",
            )
            assert not result.errors
            assert other.generated_files_dir != first.generated_files_dir
        updated, four = await execute(
            service,
            "tenant_a",
            "run_1",
            "from pathlib import Path\nPath('essay.md').write_text('updated')",
        )
        assert not four.errors
        assert uploads[-1] == ("tenant_a", "essay.md", b"updated")

    asyncio.run(scenario())


def test_failed_upload_is_visible_and_retried(sandbox_modules, monkeypatch):
    service, _ = sandbox_modules
    attempts = []

    async def upload(owner, name, path):
        attempts.append(Path(path).read_bytes())
        if len(attempts) == 1:
            raise RuntimeError("mock storage unavailable")
        return {"id": "file_retry", "filename": name}

    monkeypatch.setattr(service, "upload_artifact", upload)

    async def scenario():
        first, one = await execute(
            service,
            "tenant_a",
            "run_1",
            "from pathlib import Path\nPath('result.txt').write_text('recoverable')",
        )
        assert one.errors and one.artifacts == []
        assert (
            Path(first.generated_files_dir) / "result.txt"
        ).read_text() == "recoverable"
        _, two = await execute(
            service, "tenant_a", "run_1", "print('retry publication')"
        )
        assert not two.errors
        assert [x["id"] for x in two.artifacts] == ["file_retry"]
        assert attempts == [b"recoverable", b"recoverable"]

    asyncio.run(scenario())


def test_standalone_execution_stays_ephemeral(sandbox_modules, monkeypatch):
    service, _ = sandbox_modules

    async def upload(owner, name, path):
        return {"id": "file_1", "filename": name}

    monkeypatch.setattr(service, "upload_artifact", upload)

    async def scenario():
        one, result = await execute(
            service,
            "tenant_a",
            None,
            "from pathlib import Path\nPath('scratch.txt').write_text('ephemeral')",
        )
        two, second = await execute(
            service,
            "tenant_a",
            None,
            "from pathlib import Path\nassert not Path('scratch.txt').exists()",
        )
        assert one.generated_files_dir != two.generated_files_dir
        assert not (result.errors or second.errors)
        assert not Path(one.generated_files_dir).exists()
        assert not Path(two.generated_files_dir).exists()

    asyncio.run(scenario())


def test_nonzero_process_exit_is_not_success(sandbox_modules):
    service, _ = sandbox_modules
    _, socket = asyncio.run(
        execute(service, "tenant_a", "run_1", "raise ValueError('failed')")
    )
    assert socket.errors
    assert not any(
        isinstance(frame, dict) and frame.get("status") == "complete"
        for frame in socket.frames
    )


def test_retention_sweep_respects_activity_and_age(
    sandbox_modules, monkeypatch, tmp_path
):
    service, workspaces = sandbox_modules
    base = tmp_path / "account_executions"
    stale = Path(service.create_workspace(str(base), "tenant_a", run_id="old")).parent
    fresh = Path(service.create_workspace(str(base), "tenant_a", run_id="new")).parent
    ephemeral = Path(service.create_workspace(str(base), "tenant_a"))
    os.utime(stale, (100, 100))
    now = 100 + workspaces.RETENTION_SECONDS + 1
    os.utime(fresh, (now, now))
    monkeypatch.setattr(workspaces, "namespace_idle", lambda **_: True)
    monkeypatch.setattr(workspaces.activity, "sockets", 1)
    assert workspaces.sweep_idle_workspaces(base, now=now) == 0
    assert stale.exists()
    monkeypatch.setattr(workspaces.activity, "sockets", 0)
    assert workspaces.sweep_idle_workspaces(base, now=now) == 1
    assert not stale.exists()
    assert fresh.exists() and ephemeral.exists()


def test_account_drain_removes_retained_run_and_manifest(
    sandbox_modules, monkeypatch, tmp_path
):
    service, workspaces = sandbox_modules
    drain = importlib.import_module("sandbox.services.account_drain")
    base = tmp_path / "account_executions"
    owned = Path(service.create_workspace(str(base), "tenant_a", run_id="run_1"))
    other = Path(service.create_workspace(str(base), "tenant_b", run_id="run_1"))
    (owned / "essay.md").write_text("private")
    workspaces.save_uploads(owned, {"essay.md": "digest"})
    monkeypatch.setattr(drain, "namespace_idle", lambda **_: True)
    drain.drain_account("tenant_a", roots=(base,))
    assert not owned.parent.parent.exists()
    assert other.exists()
