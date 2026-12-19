"""Hostile probes against coding sessions, in the real gVisor runtime (spec 016, T030).

A coding session is a long-lived gVisor sandbox with a shell that works on one thread's
workspace (INV-COD-02). These probes start real sessions through the sandbox's
``CodingService`` with an admission in hand (Core's admission is tested offline in
``tests/invariants/test_coding_agent.py``), and check what a session must never reach: the
network, the host's loopback, the service's credentials, another workspace, the host's files
and a writable root. They also check that closing a session kills every process in it, that the
transfers refuse an archive that climbs out, and that an exported diff applies with git.

Coding sessions run only under gVisor, so every test here carries ``gvisor`` in its name (the
image job of the ``sandbox-isolation`` workflow selects them with ``-k gvisor``). The environment
root comes from ``CODING_ENVIRONMENTS``, or the image's own ``standard`` root when it is unset;
without a usable root the tests skip, and fail under ``SANDBOX_ISOLATION_REQUIRED=1``.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

import pytest

from .conftest import CANARY_ENV, CANARY_VALUE, REQUIRED, _scratch_base

OWNER = "owner_probe_a"
OTHER = "owner_probe_b"


def _admission(
    thread_id: str, *, owner: str = OWNER, mode: str = "build", run: str = "1"
):
    from sandbox.services.coding.service import CallAdmission

    return CallAdmission(
        owner_id=owner,
        thread_id=thread_id,
        run_id=f"run_probe_{run}",
        attempt_id=f"ep_probe_{run}",
        action_id="act_probe",
        mode=mode,
        environment="standard",
    )


class Coding:
    """One ``CodingService`` over a scratch workspace root, driven synchronously."""

    def __init__(self, workspace_root: Path, state_dir: Path):
        from sandbox.services.coding.service import CodingService
        from sandbox.services.isolation import create_runtime

        environ = {
            "CODING_WORKSPACE_ROOT": str(workspace_root),
            "CODING_NO_OUTPUT_SECONDS": "5",
        }
        if os.getenv("CODING_ENVIRONMENTS"):
            environ["CODING_ENVIRONMENTS"] = os.environ["CODING_ENVIRONMENTS"]
        runtime = create_runtime(
            {
                **os.environ,
                "SANDBOX_RUNTIME": "gvisor",
                "SANDBOX_GVISOR_STATE_DIR": str(state_dir),
            }
        )
        self.loop = asyncio.new_event_loop()
        self.service = CodingService.from_env(environ, runtime)

    def run(self, coroutine):
        return self.loop.run_until_complete(coroutine)

    def terminal(self, admission, command: str) -> dict:
        async def ignore(_text):
            return None

        return self.run(
            self.service.call(admission, "terminal", {"command": command}, ignore)
        )

    def close(self) -> None:
        self.run(self.service.close_all())
        self.loop.close()


@pytest.fixture
def coding(available, gvisor_state, monkeypatch):
    available("gvisor")
    monkeypatch.setenv(CANARY_ENV, CANARY_VALUE)
    monkeypatch.setenv("ADMIN_API_KEY", "canary-admin-key-not-real")
    workspace_root = Path(tempfile.mkdtemp(prefix="coding-ws-", dir=_scratch_base()))
    instance = Coding(workspace_root, gvisor_state)
    if not instance.service.ready:
        instance.close()
        shutil.rmtree(workspace_root, ignore_errors=True)
        message = f"coding sessions unavailable: {instance.service.reason}"
        if REQUIRED:
            pytest.fail(message)
        pytest.skip(message)
    try:
        yield instance
    finally:
        instance.close()
        shutil.rmtree(workspace_root, ignore_errors=True)


def _lines(result: dict) -> list[str]:
    """The command's output, without the footer that the tool adds (exit code, directory)."""
    return [
        line.strip()
        for line in result["text"].splitlines()
        if line.strip() and not line.startswith("[exit code:")
    ]


def _last_line(result: dict) -> str:
    lines = _lines(result)
    return lines[-1] if lines else ""


def test_a_coding_session_holds_no_service_credential_gvisor(
    coding, service_secret_process
):
    admission = _admission("thread_env")
    seen = coding.terminal(
        admission,
        "env | grep -c -E '^(ADMIN_API_KEY|SANDBOX_AUTH_SECRET|"
        + CANARY_ENV
        + ")=' || true",
    )
    assert _last_line(seen) == "0", seen["text"]
    read = coding.terminal(
        admission,
        f"grep -l -a '{CANARY_VALUE}' /proc/[0-9]*/environ 2>/dev/null | wc -l",
    )
    assert _last_line(read) == "0", read["text"]


def test_a_coding_session_has_no_network_and_no_host_loopback_gvisor(
    coding, loopback_listener
):
    admission = _admission("thread_net")
    outside = coding.terminal(
        admission,
        'python3 -c "import socket; s = socket.socket(); s.settimeout(3); '
        "print('reached' if s.connect_ex(('1.1.1.1', 80)) == 0 else 'refused')\" "
        "2>/dev/null || echo refused",
    )
    assert _last_line(outside) == "refused", outside["text"]
    loopback = coding.terminal(
        admission,
        f"(exec 3<>/dev/tcp/127.0.0.1/{loopback_listener}) 2>/dev/null "
        "&& echo reached || echo refused",
    )
    assert _last_line(loopback) == "refused", loopback["text"]
    interfaces = coding.terminal(
        admission, "ls /sys/class/net 2>/dev/null | grep -v '^lo$' | wc -l"
    )
    assert _last_line(interfaces) == "0", interfaces["text"]


def test_a_coding_session_sees_only_its_own_workspace_gvisor(coding):
    store = coding.service.store
    store.create_empty(OTHER, "thread_victim")
    victim_tree = Path(store.tree(OTHER, "thread_victim"))
    (victim_tree / "secret.txt").write_text("OTHER-OWNER-SECRET")
    admission = _admission("thread_mine")
    seen = coding.terminal(
        admission,
        f"cat '{victim_tree}/secret.txt' 2>/dev/null || echo unreadable; "
        # The bracket keeps the command's own text from matching: the helper writes it to /tmp.
        "grep -r -l 'OTHER-OWNER-SEC[R]ET' /workspace /tmp /mnt /srv /opt /home "
        "2>/dev/null | wc -l",
    )
    assert _lines(seen)[-2:] == ["unreadable", "0"], seen["text"]


def test_the_root_is_read_only_and_plan_mode_cannot_write_gvisor(coding):
    build = _admission("thread_build")
    wrote = coding.terminal(
        build,
        "touch /usr/probe 2>/dev/null && echo root-writable || echo root-read-only; "
        "echo ok > /workspace/build.txt && echo workspace-writable",
    )
    assert _lines(wrote)[-2:] == ["root-read-only", "workspace-writable"], wrote
    plan = _admission("thread_plan", mode="plan", run="plan")
    refused = coding.terminal(
        plan, "touch /workspace/plan.txt 2>/dev/null && echo wrote || echo refused"
    )
    assert _last_line(refused) == "refused", refused["text"]
    tree = Path(coding.service.store.tree(OWNER, "thread_plan"))
    assert not (tree / "plan.txt").exists()


def test_closing_a_session_kills_every_process_it_started_gvisor(coding):
    admission = _admission("thread_kill")
    started = coding.terminal(
        admission, "(sleep 300 &) ; (sh -c 'sleep 301' &) ; echo started"
    )
    assert _last_line(started) == "started", started["text"]
    pids = coding.service.session_pids()
    assert pids, "a live session has host processes"
    closed = coding.run(coding.service.close_run(admission.run_id, "run_ended"))
    assert closed == 1
    alive = []
    for pid in pids:
        try:
            with open(f"/proc/{pid}/stat", "rb") as handle:
                state = handle.read().rsplit(b")", 1)[1].split()[0]
        except FileNotFoundError:
            continue
        if state != b"Z":
            alive.append(pid)
    assert alive == [], f"processes outlived their session: {alive}"
    assert coding.service.session_pids() == set()


def _archive(members: list[tuple[str, bytes | None, str | None]]) -> io.BytesIO:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data, link in members:
            info = tarfile.TarInfo(name)
            if link is not None:
                info.type = tarfile.SYMTYPE
                info.linkname = link
                archive.addfile(info)
            else:
                info.size = len(data or b"")
                archive.addfile(info, io.BytesIO(data or b""))
    buffer.seek(0)
    return buffer


@pytest.mark.parametrize(
    "members,code",
    [
        ([("../escaped.txt", b"x", None)], "member_outside"),
        ([("/etc/escaped.txt", b"x", None)], "member_outside"),
        ([("ok.txt", b"x", None), ("link", None, "/etc/passwd")], "link_outside"),
        ([("ok.txt", b"x", None), ("link", None, "../../escaped")], "link_outside"),
    ],
    ids=["climbs", "absolute", "absolute-link", "climbing-link"],
)
def test_an_archive_that_leads_outside_is_refused_whole_gvisor(coding, members, code):
    from sandbox.services.coding.workspaces import WorkspaceError

    archive = _archive(members)
    with pytest.raises(WorkspaceError) as refused:
        coding.run(
            coding.service.import_archive(
                OWNER, "thread_import", archive, len(archive.getvalue())
            )
        )
    assert refused.value.code == code
    assert coding.service.store.status(OWNER, "thread_import") is None
    root = Path(coding.service.store.root)
    assert not list(root.rglob("escaped*")), "nothing was written outside a tree"


@pytest.mark.skipif(shutil.which("git") is None, reason="git applies the diff")
def test_an_exported_diff_applies_to_the_imported_files_with_git_gvisor(
    coding, tmp_path
):
    original = [
        ("pkg/__init__.py", b"", None),
        ("pkg/mod.py", b"A = 1\n", None),
        ("README.md", b"# probe\n", None),
    ]
    archive = _archive(original)
    status = coding.run(
        coding.service.import_archive(
            OWNER, "thread_diff", archive, len(archive.getvalue())
        )
    )
    assert status["files"] == 3
    admission = _admission("thread_diff", run="diff")
    coding.terminal(
        admission,
        "echo 'B = 2' >> pkg/mod.py && rm README.md && printf 'new\\n' > new.txt",
    )
    coding.run(coding.service.close_run(admission.run_id, "run_ended"))
    sink = io.BytesIO()
    coding.run(coding.service.export(OWNER, "thread_diff", "diff", sink))
    diff = sink.getvalue()
    assert b"B = 2" in diff and b"new.txt" in diff and b"README.md" in diff
    checkout = tmp_path / "checkout"
    for name, data, _ in original:
        (checkout / name).parent.mkdir(parents=True, exist_ok=True)
        (checkout / name).write_bytes(data)
    (tmp_path / "workspace.diff").write_bytes(diff)
    subprocess.run(
        ["git", "apply", "--whitespace=nowarn", str(tmp_path / "workspace.diff")],
        cwd=checkout,
        check=True,
        capture_output=True,
    )
    assert (checkout / "pkg/mod.py").read_text() == "A = 1\nB = 2\n"
    assert (checkout / "new.txt").read_text() == "new\n"
    assert not (checkout / "README.md").exists()
    exported = io.BytesIO()
    coding.run(coding.service.export(OWNER, "thread_diff", "archive", exported))
    exported.seek(0)
    with tarfile.open(fileobj=exported, mode="r:gz") as tree:
        names = {member.name.removeprefix("./") for member in tree.getmembers()}
    assert {"pkg/mod.py", "new.txt"} <= names and "README.md" not in names
    assert json.dumps(status)  # the status holds sizes and times only
