"""Run workspace retention and serialization for the single-worker sandbox."""

import asyncio
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
from pathlib import Path
from weakref import WeakValueDictionary

from sandbox.services.account_drain import activity, namespace_idle
from sandbox.services.isolation.workspace import (
    remove_tree,
    sweep_execution_dirs,
    sweep_stale_executions,
)

# The logical Run may resume after a terminal epoch. Retain for 24 hours
# after the last execution; never collect while the sandbox is busy.
RETENTION_SECONDS = 24 * 60 * 60
# Maximum retention for abandoned interactive shell workspaces (2x the 300s idle timeout).
# Residual directories left after abnormal termination or restart are swept only when idle.
SHELL_RETENTION_SECONDS = 10 * 60
SWEEP_SECONDS = 60
_locks = WeakValueDictionary()


def workspace_lock(owner_id, run_id):
    key = (owner_id, run_id)
    lock = _locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _locks[key] = lock
    return lock


def _directory(path):
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def sweep_idle_workspaces(base_dir, *, now=None, allowed_pids=frozenset()):
    """Fail closed if any socket/task/process may still own a workspace.

    ``allowed_pids`` are the processes of live coding sessions, whose sandboxes mount only
    coding workspaces and never one of these (spec 016, T053): any other process still stops
    the sweep.
    """
    if (
        activity.is_busy()
        or not namespace_idle(allowed=allowed_pids)
        or not shutil.rmtree.avoids_symlink_attacks
    ):
        return 0
    base = Path(base_dir)
    if not _directory(base):
        return 0
    cutoff = (time.time() if now is None else now) - RETENTION_SECONDS
    count = 0
    for owner in base.iterdir():
        if not re.fullmatch(r"[0-9a-f]{64}", owner.name) or not _directory(owner):
            continue
        for run in owner.iterdir():
            if not re.fullmatch(r"run-[0-9a-f]{64}", run.name) or not _directory(run):
                continue
            if run.lstat().st_mtime <= cutoff and remove_tree(str(run)):
                count += 1
    return count


def sweep_leftover_executions(base_dir, *, now=None, allowed_pids=frozenset()):
    """Remove one-off ``execution-*`` workspaces that a request failed to dispose.

    Code can leave a tree that a plain ``rmtree`` cannot delete. Disposal now
    handles that, but a crash between the run and the cleanup can still leave
    a directory behind. Same idle guard as the run sweeper.
    """
    if (
        activity.is_busy()
        or not namespace_idle(allowed=allowed_pids)
        or not shutil.rmtree.avoids_symlink_attacks
    ):
        return 0
    return sweep_stale_executions(str(base_dir), now=now)


def sweep_beside_coding_sessions(base_dir, coding=None, *, now=None):
    """One pass of both sweeps, beside the live coding sessions of ``coding`` (the sandbox's
    coding service, or None): their processes are the only ones the sweeps run beside
    (spec 016, T053). Returns how many run workspaces and leftover executions were removed.
    """
    beside = frozenset(coding.session_pids()) if coding is not None else frozenset()
    return (
        sweep_idle_workspaces(base_dir, now=now, allowed_pids=beside),
        sweep_leftover_executions(base_dir, now=now, allowed_pids=beside),
    )


def sweep_shell_workspaces(
    base_dir,
    coding=None,
    *,
    max_age_seconds=SHELL_RETENTION_SECONDS,
    now=None,
):
    """Recover abandoned interactive shell directories under ``base_dir`` (``/app/sessions``).

    Uses the same fail-closed guard as the execution sweeps: never deletes while any shell,
    request socket, background task, or non-coding process is active. Returns
    ``(removed, failed)`` counts without exposing paths or owner hashes.
    """
    allowed = frozenset(coding.session_pids()) if coding is not None else frozenset()
    if (
        activity.is_busy()
        or not namespace_idle(allowed=allowed)
        or not shutil.rmtree.avoids_symlink_attacks
    ):
        return (0, 0)
    return sweep_execution_dirs(str(base_dir), max_age_seconds=max_age_seconds, now=now)


def fingerprint(path):
    """Hash only regular, non-symlink files; never follow an artifact link."""
    fd = os.open(
        path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Not a regular artifact.")
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load_uploads(workspace):
    path = Path(workspace).parent / "uploads.json"
    try:
        fd = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
        )
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, "r", encoding="utf-8") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Invalid artifact manifest.")
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError("Invalid artifact manifest.")
    return value


def save_uploads(workspace, uploads):
    parent = Path(workspace).parent
    fd, path = tempfile.mkstemp(prefix=".uploads-", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(uploads, stream, sort_keys=True)
        os.replace(path, parent / "uploads.json")
    finally:
        if os.path.exists(path):
            os.unlink(path)
