"""Workspace disposal and the host watchdog.

Code that ran in a workspace controls what it leaves behind. Disposal has to
work whatever that is, because it is what keeps one tenant's files from
outliving the request and what erasure relies on.
"""

import asyncio
import hashlib
import os
import time
from pathlib import Path

import pytest
from sandbox.services import account_drain as drain
from sandbox.services import run_workspaces as workspaces
from sandbox.services.isolation import ResourceWatchdog, remove_tree
from sandbox.services.isolation.policy import LimitExceeded
from sandbox.services.isolation.watchdog import (
    PAGE_SIZE,
    charged_bytes,
    process_tree,
    resident_bytes,
    tree_charged_bytes,
    tree_resident_bytes,
)
from sandbox.services.isolation.workspace import sweep_stale_executions, tree_usage

needs_non_root = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores permission bits"
)


def hostile(path: Path) -> Path:
    """The kind of tree that makes ``shutil.rmtree`` fail."""
    (path / "a" / "b" / "c").mkdir(parents=True)
    (path / "a" / "b" / "c" / "file.txt").write_text("x")
    os.chmod(path / "a" / "b" / "c" / "file.txt", 0)
    os.chmod(path / "a" / "b" / "c", 0)
    os.chmod(path / "a" / "b", 0)
    os.chmod(path / "a", 0o500)
    return path


@needs_non_root
def test_remove_tree_succeeds_where_rmtree_fails(tmp_path):
    import shutil

    target = hostile(tmp_path / "ws")
    target.mkdir(exist_ok=True)
    with pytest.raises(OSError):
        shutil.rmtree(target)
    assert remove_tree(target) is True
    assert not target.exists()


def test_remove_tree_never_follows_links(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    target = tmp_path / "ws"
    target.mkdir()
    (target / "to-dir").symlink_to(outside)
    (target / "to-file").symlink_to(outside / "keep.txt")
    (target / "to-root").symlink_to("/")
    (target / "dangling").symlink_to(tmp_path / "missing")
    assert remove_tree(target) is True
    assert not target.exists()
    assert (outside / "keep.txt").read_text() == "keep"


def test_remove_tree_unlinks_a_link_given_as_the_path(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(outside)
    assert remove_tree(link) is True
    assert not os.path.lexists(link) and (outside / "keep.txt").exists()


def test_remove_tree_handles_missing_files_and_special_files(tmp_path):
    assert remove_tree(tmp_path / "missing") is True
    plain = tmp_path / "plain"
    plain.write_text("x")
    assert remove_tree(plain) is True
    target = tmp_path / "ws"
    target.mkdir()
    os.mkfifo(target / "fifo")
    assert remove_tree(target) is True


def test_remove_tree_survives_nesting_beyond_the_recursion_limit(tmp_path):
    depth = 1500
    target = tmp_path / "deep"
    target.mkdir()
    descriptor = os.open(target, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for _ in range(depth):
            os.mkdir("n", dir_fd=descriptor)
            deeper = os.open("n", os.O_RDONLY | os.O_DIRECTORY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = deeper
    finally:
        os.close(descriptor)
    assert depth > 1000 >= __import__("sys").getrecursionlimit() - 100
    assert remove_tree(target) is True
    assert not target.exists()


@needs_non_root
def test_remove_tree_reports_failure_instead_of_raising(tmp_path):
    parent = tmp_path / "locked"
    child = parent / "ws"
    child.mkdir(parents=True)
    (child / "f").write_text("x")
    parent.chmod(0o500)
    try:
        assert remove_tree(child) is False
        assert child.exists()
    finally:
        parent.chmod(0o700)


def test_tree_usage_counts_blocks_and_stops_at_the_cap(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "data").write_bytes(b"x" * 300_000)
    sparse = tmp_path / "sparse"
    with open(sparse, "wb") as handle:
        handle.truncate(50 * 1024 * 1024)
    (tmp_path / "link").symlink_to(tmp_path / "a")
    used = tree_usage(str(tmp_path))
    assert 300_000 <= used < 1_000_000  # the sparse file costs no blocks
    assert tree_usage(str(tmp_path), limit_bytes=1000) > 1000


# ───────────────────────────── sweepers and erasure ─────────────────────────────


def owner_dir(base: Path, owner: str) -> Path:
    path = base / hashlib.sha256(owner.encode()).hexdigest()
    path.mkdir(parents=True)
    return path


def test_stale_execution_directories_are_swept_and_runs_are_not(tmp_path):
    base = tmp_path / "account_executions"
    owner = owner_dir(base, "tenant")
    old = owner / "execution-old"
    new = owner / "execution-new"
    run = owner / ("run-" + "0" * 64)
    for path in (old, new, run):
        path.mkdir()
        (path / "f").write_text("x")
    now = time.time()
    os.utime(old, (now - 7200, now - 7200))
    os.utime(run, (now - 7200, now - 7200))
    assert sweep_stale_executions(str(base), max_age_seconds=600, now=now) == 1
    assert not old.exists() and new.exists() and run.exists()
    assert sweep_stale_executions(str(tmp_path / "nowhere")) == 0


def test_leftover_sweep_waits_for_an_idle_sandbox(tmp_path, monkeypatch):
    base = tmp_path / "account_executions"
    stale = owner_dir(base, "tenant") / "execution-x"
    stale.mkdir()
    os.utime(stale, (1, 1))
    monkeypatch.setattr(workspaces, "namespace_idle", lambda **_: True)
    monkeypatch.setattr(workspaces.shutil.rmtree, "avoids_symlink_attacks", True)
    monkeypatch.setattr(workspaces.activity, "sockets", 1)
    assert workspaces.sweep_leftover_executions(base) == 0 and stale.exists()
    monkeypatch.setattr(workspaces.activity, "sockets", 0)
    assert workspaces.sweep_leftover_executions(base) == 1 and not stale.exists()
    monkeypatch.setattr(workspaces, "namespace_idle", lambda **_: False)
    stale.mkdir()
    os.utime(stale, (1, 1))
    assert workspaces.sweep_leftover_executions(base) == 0 and stale.exists()


@needs_non_root
def test_retention_sweep_and_erasure_work_on_a_tree_that_code_made_hostile(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(workspaces, "namespace_idle", lambda **_: True)
    monkeypatch.setattr(drain, "namespace_idle", lambda **_: True)
    monkeypatch.setattr(drain.shutil.rmtree, "avoids_symlink_attacks", True)
    base = tmp_path / "account_executions"
    owner = owner_dir(base, "tenant")
    run = owner / ("run-" + "1" * 64)
    hostile(run)
    os.utime(run, (1, 1))
    assert workspaces.sweep_idle_workspaces(base, now=time.time()) == 1
    assert not run.exists()
    other = owner_dir(base, "other")
    hostile(other / "files")
    drain.drain_account("other", roots=(base,))
    assert not other.exists() and owner.exists()


# ───────────────────────────────── watchdog ─────────────────────────────────


def fake_proc(root: Path, tree: dict, resident: dict) -> Path:
    for pid, children in tree.items():
        directory = root / str(pid)
        (directory / "task" / str(pid)).mkdir(parents=True)
        (directory / "task" / str(pid) / "children").write_text(
            " ".join(str(c) for c in children)
        )
        (directory / "statm").write_text(f"1000 {resident.get(pid, 0)} 0 0 0 0 0\n")
    return root


def test_process_tree_follows_children_and_ignores_cycles(tmp_path):
    proc = fake_proc(tmp_path, {10: [11, 12], 11: [13], 12: [], 13: [10]}, {})
    assert sorted(process_tree(10, proc)) == [10, 11, 12, 13]
    assert process_tree(99, proc) == [99]


def test_resident_memory_sums_the_tree_and_tolerates_missing_processes(tmp_path):
    proc = fake_proc(tmp_path, {10: [11, 99], 11: []}, {10: 100, 11: 50})
    assert tree_resident_bytes(10, proc) == 150 * PAGE_SIZE
    assert resident_bytes(99, proc) == 0
    assert resident_bytes(os.getpid()) > 0


def write_rollup(proc: Path, pid: int, **kib: int) -> None:
    lines = [f"{name}:   {value} kB" for name, value in kib.items()]
    (proc / str(pid) / "smaps_rollup").write_text("\n".join(lines) + "\n")


def test_memory_is_charged_by_proportional_share_not_resident_size(tmp_path):
    """The gVisor tree maps one memory file from many processes."""
    proc = fake_proc(tmp_path, {10: [11], 11: []}, {10: 500, 11: 500})
    write_rollup(proc, 10, Rss=600, Pss=300, Pss_Anon=100, Pss_File=150, Pss_Shmem=50)
    write_rollup(proc, 11, Rss=600, Pss=300, Pss_Anon=10, Pss_File=100, Pss_Shmem=190)
    assert charged_bytes(10, proc) == 150 * 1024
    assert tree_charged_bytes(10, proc) == 350 * 1024
    assert tree_resident_bytes(10, proc) == 1000 * PAGE_SIZE


def test_charged_memory_falls_back_when_the_kernel_has_no_breakdown(tmp_path):
    proc = fake_proc(tmp_path, {10: [11, 12], 11: [], 12: []}, {10: 7, 11: 5, 12: 3})
    write_rollup(proc, 10, Rss=900, Pss=400)
    (proc / "11" / "smaps_rollup").write_text("garbage without a colon\nPss: lots kB\n")
    assert charged_bytes(10, proc) == 400 * 1024
    assert charged_bytes(11, proc) == 5 * PAGE_SIZE
    assert charged_bytes(12, proc) == 3 * PAGE_SIZE
    assert charged_bytes(99, proc) == 0


def test_the_watchdog_judges_the_charged_memory(tmp_path):
    proc = fake_proc(tmp_path, {10: [11], 11: []}, {10: 5000, 11: 5000})
    write_rollup(proc, 10, Pss_Anon=100, Pss_Shmem=0)
    write_rollup(proc, 11, Pss_Anon=0, Pss_Shmem=100)
    watch = ResourceWatchdog(
        pid=10, memory_bytes=300 * 1024, on_violation=lambda _v: None, proc_root=proc
    )
    assert watch.check_once() is None and watch.peak_charged_bytes == 200 * 1024
    tight = ResourceWatchdog(
        pid=10, memory_bytes=150 * 1024, on_violation=lambda _v: None, proc_root=proc
    )
    assert tight.check_once().limit == "memory_bytes"


def test_memory_limit_is_a_violation_with_a_safe_message(tmp_path):
    proc = fake_proc(tmp_path, {10: [11], 11: []}, {10: 100, 11: 100})
    seen = []
    quiet = ResourceWatchdog(
        pid=10, memory_bytes=300 * PAGE_SIZE, on_violation=seen.append, proc_root=proc
    )
    assert quiet.check_once() is None and quiet.peak_charged_bytes == 200 * PAGE_SIZE
    loud = ResourceWatchdog(
        pid=10, memory_bytes=100 * PAGE_SIZE, on_violation=seen.append, proc_root=proc
    )
    violation = loud.check_once()
    assert isinstance(violation, LimitExceeded) and violation.limit == "memory_bytes"
    assert "of memory" in violation.message and str(tmp_path) not in violation.message


def test_workspace_limit_is_a_violation(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "big").write_bytes(b"x" * 2_000_000)
    watch = ResourceWatchdog(
        pid=1,
        workspace=str(workspace),
        workspace_bytes=1_000_000,
        on_violation=lambda v: None,
    )
    violation = watch.check_once()
    assert violation is not None and violation.limit == "workspace_bytes"


def test_a_watchdog_without_limits_does_nothing():
    watch = ResourceWatchdog(pid=1, on_violation=lambda v: None)
    assert watch.needed is False and watch.check_once() is None
    watch.start()
    assert watch._tasks == []


def test_watchdog_calls_back_once_and_stops_cleanly(tmp_path):
    proc = fake_proc(tmp_path, {10: []}, {10: 5000})
    calls = []

    async def scenario():
        watch = ResourceWatchdog(
            pid=10,
            memory_bytes=PAGE_SIZE,
            on_violation=calls.append,
            interval=0.01,
            proc_root=proc,
        )
        watch.start()
        await asyncio.sleep(0.2)
        await watch.stop()
        await watch.stop()
        return watch

    watch = asyncio.run(scenario())
    assert len(calls) == 1 and watch.violation is calls[0]


# ─────────────────────── residual interactive shell sweep ───────────────────────


def test_shell_workspace_retention_is_documented_and_double_idle_timeout():
    from sandbox.services import shell_session

    assert workspaces.SHELL_RETENTION_SECONDS == 600
    assert workspaces.SHELL_RETENTION_SECONDS == 2 * shell_session.IDLE_TIMEOUT_SECONDS


def test_shell_sweep_multi_customer_isolation_and_retained_files(tmp_path, monkeypatch):
    sessions = tmp_path / "sessions"
    runs = tmp_path / "account_executions"
    tenant_a = owner_dir(sessions, "customer-a")
    tenant_b = owner_dir(sessions, "customer-b")
    run_a = owner_dir(runs, "customer-a") / ("run-" + "a" * 64)
    stale_a = tenant_a / "execution-stale-a"
    fresh_b = tenant_b / "execution-fresh-b"
    kept_a = tenant_a / "retained-files"
    target_b = tenant_b / "retained-secret.txt"
    link_a = tenant_a / "execution-link-a"

    for path in (stale_a, fresh_b, kept_a, run_a):
        path.mkdir(parents=True)
        (path / "note.txt").write_text("data")
    target_b.write_text("keep-me")
    link_a.symlink_to(target_b)

    now = time.time()
    old = now - workspaces.SHELL_RETENTION_SECONDS - 5
    for path in (stale_a, kept_a, run_a):
        os.utime(path, (old, old))
    os.utime(fresh_b, (now - 30, now - 30))

    monkeypatch.setattr(workspaces, "namespace_idle", lambda **_: True)
    monkeypatch.setattr(workspaces.shutil.rmtree, "avoids_symlink_attacks", True)

    assert workspaces.sweep_shell_workspaces(sessions, now=now) == (1, 0)
    assert not stale_a.exists()
    assert fresh_b.exists()
    assert kept_a.exists()
    assert run_a.exists()
    assert target_b.exists() and target_b.read_text() == "keep-me"
    assert link_a.is_symlink()


def test_shell_sweep_protects_active_sessions_and_allows_coding_sessions(
    tmp_path, monkeypatch
):
    sessions = tmp_path / "sessions"
    stale = owner_dir(sessions, "customer-a") / "execution-abandoned"
    stale.mkdir()
    os.utime(stale, (1, 1))
    seen_allowed = []

    class FakeCoding:
        def session_pids(self):
            return [4242]

    def fake_idle(*, allowed=frozenset()):
        seen_allowed.append(allowed)
        return 9999 not in allowed

    monkeypatch.setattr(workspaces.shutil.rmtree, "avoids_symlink_attacks", True)
    monkeypatch.setattr(workspaces, "namespace_idle", fake_idle)
    monkeypatch.setattr(workspaces.activity, "sockets", 1)
    assert workspaces.sweep_shell_workspaces(sessions, FakeCoding()) == (0, 0)
    assert stale.exists()

    monkeypatch.setattr(workspaces.activity, "sockets", 0)
    monkeypatch.setattr(
        workspaces, "namespace_idle", lambda allowed=frozenset(): 4242 in allowed
    )
    assert workspaces.sweep_shell_workspaces(sessions, None) == (0, 0)
    assert stale.exists()
    assert workspaces.sweep_shell_workspaces(sessions, FakeCoding()) == (1, 0)
    assert not stale.exists()


def test_shell_sweep_reports_failures_and_erasure_still_clears_sessions(
    tmp_path, monkeypatch
):
    from sandbox.services.isolation import workspace as iso_workspace

    sessions = tmp_path / "sessions"
    stale_a = owner_dir(sessions, "customer-a") / "execution-stuck"
    tenant_b = owner_dir(sessions, "customer-b")
    active_b = tenant_b / "execution-active"
    stale_a.mkdir()
    active_b.mkdir()
    os.utime(stale_a, (1, 1))

    monkeypatch.setattr(workspaces, "namespace_idle", lambda **_: True)
    monkeypatch.setattr(workspaces.shutil.rmtree, "avoids_symlink_attacks", True)
    monkeypatch.setattr(iso_workspace, "remove_tree", lambda _path: False)

    assert workspaces.sweep_shell_workspaces(sessions, now=time.time()) == (0, 1)
    assert stale_a.exists()

    monkeypatch.setattr(drain, "namespace_idle", lambda **_: True)
    monkeypatch.setattr(drain.shutil.rmtree, "avoids_symlink_attacks", True)
    drain.drain_account("customer-b", roots=(sessions,))
    assert not tenant_b.exists()
    assert stale_a.exists()


def test_workspace_sweeper_recovers_sessions_on_startup_with_sanitised_logs(
    tmp_path, monkeypatch
):
    from sandbox import main as sandbox_main

    sessions = tmp_path / "sessions"
    secret_owner = "tenant-secret-12345"
    owner_hash = hashlib.sha256(secret_owner.encode()).hexdigest()
    stale = owner_dir(sessions, secret_owner) / "execution-crash-artifact"
    stale.mkdir()
    os.utime(stale, (1, 1))

    logged = []
    monkeypatch.setattr(sandbox_main, "SESSIONS_BASE_DIR", str(sessions))
    monkeypatch.setattr(
        sandbox_main,
        "sweep_beside_coding_sessions",
        lambda *_a, **_k: (0, 0),
    )
    monkeypatch.setattr(workspaces, "namespace_idle", lambda **_: True)
    monkeypatch.setattr(workspaces.shutil.rmtree, "avoids_symlink_attacks", True)
    monkeypatch.setattr(
        sandbox_main.logging_utility,
        "info",
        lambda msg, *args: logged.append(("info", msg % args if args else msg)),
    )
    monkeypatch.setattr(
        sandbox_main.logging_utility,
        "warning",
        lambda msg, *args: logged.append(("warning", msg % args if args else msg)),
    )

    async def stop_sleep(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(sandbox_main.asyncio, "sleep", stop_sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sandbox_main._workspace_sweeper())

    assert not stale.exists()
    assert logged == [("info", "Residual shell workspace sweep: removed=1 failed=0")]
    rendered = " ".join(msg for _, msg in logged)
    assert secret_owner not in rendered
    assert owner_hash not in rendered
    assert "execution-crash-artifact" not in rendered
    assert str(tmp_path) not in rendered


def test_workspace_sweeper_logs_sanitised_warning_on_failure(tmp_path, monkeypatch):
    from sandbox import main as sandbox_main

    logged = []
    monkeypatch.setattr(sandbox_main, "SESSIONS_BASE_DIR", str(tmp_path / "sessions"))
    monkeypatch.setattr(
        sandbox_main,
        "sweep_beside_coding_sessions",
        lambda *_a, **_k: (0, 0),
    )
    monkeypatch.setattr(
        sandbox_main,
        "sweep_shell_workspaces",
        lambda *_a, **_k: (1, 2),
    )
    monkeypatch.setattr(
        sandbox_main.logging_utility,
        "warning",
        lambda msg, *args: logged.append(("warning", msg % args if args else msg)),
    )

    async def stop_sleep(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(sandbox_main.asyncio, "sleep", stop_sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sandbox_main._workspace_sweeper())

    assert logged == [("warning", "Residual shell workspace sweep: removed=1 failed=2")]
