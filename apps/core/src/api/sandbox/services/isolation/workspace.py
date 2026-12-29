"""Workspace measurement and disposal that untrusted code cannot block.

Code that ran in a workspace controls the tree it leaves behind. It can create
directories without any permission bits, symlinks to other tenants'
workspaces, or trees nested deeper than the interpreter's recursion limit.
``shutil.rmtree`` fails on the first kind and the old handler swallowed the
error, so the files stayed on disk. ``remove_tree`` handles all three and
never follows a link.
"""

from __future__ import annotations

import os
import stat
import time

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _chmod_directory(name: str, dir_fd: int) -> None:
    """Make a directory owner-accessible without following a symlink."""
    flag = getattr(os, "O_PATH", None)
    if flag is not None and os.path.isdir("/proc/self/fd"):
        handle = os.open(name, flag | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
        try:
            os.chmod(f"/proc/self/fd/{handle}", 0o700)
        finally:
            os.close(handle)
        return
    info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    if stat.S_ISDIR(info.st_mode):
        os.chmod(name, 0o700, dir_fd=dir_fd)


def _open_directory(name: str, dir_fd: int) -> int:
    try:
        return os.open(name, _DIR_FLAGS, dir_fd=dir_fd)
    except PermissionError:
        _chmod_directory(name, dir_fd)
        return os.open(name, _DIR_FLAGS, dir_fd=dir_fd)


def _empty_files(fd: int) -> list[str]:
    """Unlink every non-directory entry and return the subdirectory names."""
    try:
        os.fchmod(fd, 0o700)
    except PermissionError:
        pass  # not the owner: removal may still work through the parent
    with os.scandir(fd) as entries:
        listing = list(entries)
    subdirectories = []
    for entry in listing:
        if entry.is_dir(follow_symlinks=False):
            subdirectories.append(entry.name)
        else:
            os.unlink(entry.name, dir_fd=fd)
    return subdirectories


def _remove_directory(parent_fd: int, name: str) -> None:
    """Remove ``name`` below ``parent_fd`` with no recursion and no open fd per level."""
    fd = _open_directory(name, parent_fd)
    try:
        pending = [_empty_files(fd)]
        entered: list[str] = []
        while True:
            if pending[-1]:
                child = pending[-1].pop()
                deeper = _open_directory(child, fd)
                os.close(fd)
                fd = deeper
                entered.append(child)
                pending.append(_empty_files(fd))
                continue
            pending.pop()
            if not entered:
                break
            child = entered.pop()
            above = os.open("..", _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = above
            os.rmdir(child, dir_fd=fd)
    finally:
        os.close(fd)
    os.rmdir(name, dir_fd=parent_fd)


def remove_tree(path: str | os.PathLike[str]) -> bool:
    """Delete ``path`` and everything below it. Return whether it is gone.

    Links are unlinked, never followed. Directories that code made unreadable
    are made accessible first. Failures are reported, not raised, so the caller
    can log the path and leave the leftover to the sweeper.
    """
    text = os.fspath(path).rstrip(os.sep) or os.sep
    parent, name = os.path.split(text)
    try:
        parent_fd = os.open(parent or ".", _DIR_FLAGS)
    except OSError:
        return not os.path.lexists(text)
    try:
        try:
            info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return True
        if not stat.S_ISDIR(info.st_mode):
            os.unlink(name, dir_fd=parent_fd)
        else:
            _remove_directory(parent_fd, name)
        return True
    except OSError:
        return False
    finally:
        os.close(parent_fd)


def tree_usage(path: str, *, limit_bytes: int | None = None) -> int:
    """Disk bytes used below ``path``, counting a sparse file by its blocks.

    Links are not followed. With ``limit_bytes`` the walk stops as soon as the
    total passes it, so a huge tree costs no more than the cap allows.
    """
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    total += info.st_blocks * 512
                    if stat.S_ISDIR(info.st_mode):
                        stack.append(entry.path)
                    if limit_bytes is not None and total > limit_bytes:
                        return total
        except OSError:
            continue
    return total


def sweep_execution_dirs(
    base_dir: str, *, max_age_seconds: float = 600.0, now: float | None = None
) -> tuple[int, int]:
    """Remove ``execution-*`` workspaces older than ``max_age_seconds``.

    Returns ``(removed, failed)`` without raising or logging paths, so callers
    can emit sanitised counts. The caller must only run this while idle.
    """
    cutoff = (time.time() if now is None else now) - max_age_seconds
    removed = 0
    failed = 0
    try:
        with os.scandir(base_dir) as listing:
            owners = list(listing)
    except OSError:
        return 0, 0
    for owner in owners:
        if len(owner.name) != 64 or not owner.is_dir(follow_symlinks=False):
            continue
        try:
            with os.scandir(owner.path) as listing:
                entries = list(listing)
        except OSError:
            continue
        for entry in entries:
            if not entry.name.startswith("execution-"):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISDIR(info.st_mode) or info.st_mtime > cutoff:
                continue
            if remove_tree(entry.path):
                removed += 1
            else:
                failed += 1
    return removed, failed


def sweep_stale_executions(
    base_dir: str, *, max_age_seconds: float = 600.0, now: float | None = None
) -> int:
    """Remove ``execution-*`` workspaces that a finished request left behind.

    The caller must only run this while the sandbox is idle.
    """
    return sweep_execution_dirs(base_dir, max_age_seconds=max_age_seconds, now=now)[0]
