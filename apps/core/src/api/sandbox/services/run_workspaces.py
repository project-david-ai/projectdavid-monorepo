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
from sandbox.services.isolation.workspace import remove_tree, sweep_stale_executions

# The logical Run may resume after a terminal epoch. Retain for 24 hours
# after the last execution; never collect while the sandbox is busy.
RETENTION_SECONDS = 24 * 60 * 60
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


def sweep_idle_workspaces(base_dir, *, now=None):
    """Fail closed if any socket/task/process may still own a workspace."""
    if (
        activity.is_busy()
        or not namespace_idle()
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


def sweep_leftover_executions(base_dir, *, now=None):
    """Remove one-off ``execution-*`` workspaces that a request failed to dispose.

    Code can leave a tree that a plain ``rmtree`` cannot delete. Disposal now
    handles that, but a crash between the run and the cleanup can still leave
    a directory behind. Same idle guard as the run sweeper.
    """
    if (
        activity.is_busy()
        or not namespace_idle()
        or not shutil.rmtree.avoids_symlink_attacks
    ):
        return 0
    return sweep_stale_executions(str(base_dir), now=now)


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
