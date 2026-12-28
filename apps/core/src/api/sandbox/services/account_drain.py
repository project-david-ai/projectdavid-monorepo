"""Fail-closed drain for the dedicated, single-worker sandbox container.

All admission and background task registration happens on its event loop.
The synchronous drain has no await points; no socket can start in the gap
between checking for activity and removing an account's workspace.

A drain waits for the drained account's work only (spec 013 FR-018): what is counted is who
each execution, shell, background task and sandbox process works for. A socket whose admission
is not answered yet works for nobody: from the moment a drain starts for an account, the
account is refused at admission (``admits``), so an answer that arrives later starts nothing.
Whatever cannot be told apart by owner blocks every drain.
"""

import asyncio
import contextlib
import hashlib
import os
import shutil
import stat
from collections import Counter
from functools import wraps
from pathlib import Path

from sandbox.services.isolation.watchdog import process_tree
from sandbox.services.isolation.workspace import remove_tree


class DrainBlocked(RuntimeError):
    pass


class SandboxActivity:
    def __init__(self):
        self.sockets = 0
        self.tasks = set()
        #: Who each background task works for; a task without an owner blocks every drain.
        self.task_owners = {}
        #: Running executions and shells by owner.
        self.work = Counter()
        #: The root process of each sandbox that runs: pid -> (owner, process).
        self.processes = {}
        #: Accounts whose erasure has reached the sandbox: nothing new starts for them.
        self.erasing = set()

    def track_socket(self, handler):
        @wraps(handler)
        async def wrapped(*args, **kwargs):
            # Count before the first await, including pending Core admission.
            self.sockets += 1
            try:
                return await handler(*args, **kwargs)
            finally:
                self.sockets -= 1

        return wrapped

    def admits(self, owner_id):
        return owner_id not in self.erasing

    def begin_erasure(self, owner_id):
        self.erasing.add(owner_id)

    @contextlib.contextmanager
    def working(self, owner_id):
        """Count one execution or shell of ``owner_id`` for as long as it runs."""
        self.work[owner_id] += 1
        try:
            yield
        finally:
            self.work[owner_id] -= 1
            if not self.work[owner_id]:
                del self.work[owner_id]

    def register_process(self, owner_id, process):
        pid = getattr(process, "pid", None)
        if pid:
            self.processes[pid] = (owner_id, process)

    def other_pids(self, owner_id, proc_root="/proc"):
        """The processes of other owners' running sandboxes. A process that has ended is
        forgotten; what it left behind is nobody's and blocks a drain."""
        pids = set()
        for pid, (owner, process) in list(self.processes.items()):
            if process.returncode is not None:
                del self.processes[pid]
            elif owner is not None and owner != owner_id:
                pids.update(process_tree(pid, proc_root))
        return pids

    def create_task(self, coroutine, owner_id=None):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        if owner_id is not None:
            self.task_owners[task] = owner_id

        def done(finished):
            self.tasks.discard(finished)
            self.task_owners.pop(finished, None)

        task.add_done_callback(done)
        return task

    def is_busy(self):
        return bool(self.sockets or self.tasks)

    def busy_for(self, owner_id):
        return bool(self.work[owner_id]) or any(
            self.task_owners.get(task) in (None, owner_id) for task in self.tasks
        )


activity = SandboxActivity()

#: The directories under which a drain finds an owner's files, unless the caller names others.
DEFAULT_ROOTS = (Path("/app/account_executions"), Path("/app/sessions"))


def namespace_idle(proc_root=Path("/proc"), allowed=frozenset()):
    """Only accept the verified deployment shape: supervisor + one worker.

    Any extra PID, unreadable procfs, or different supervisor layout blocks
    erasure. This is not proof of isolation against a compromised host.
    ``allowed`` names the processes of other owners' live sandboxes (their
    coding sessions, spec 016, and their executions and shells): they mount only
    their own workspaces, so they need not end before another account is drained.
    """
    try:
        pid = os.getpid()
        if pid == 1 or os.getppid() != 1:
            return False
        if (proc_root / "1" / "comm").read_text().strip() != "supervisord":
            return False
        pids = {
            int(entry.name) for entry in proc_root.iterdir() if entry.name.isdecimal()
        }
        return pids - set(allowed) == {1, pid}
    except (OSError, ValueError):
        return False


def _directory(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(mode):
        raise DrainBlocked("Unexpected workspace path type.")
    return True


def drain_account(owner_id, *, rooms_busy=False, roots=None, allowed_pids=frozenset()):
    if not isinstance(owner_id, str) or not owner_id:
        raise DrainBlocked("Missing account owner.")

    def beside():
        return frozenset(allowed_pids) | activity.other_pids(owner_id)

    if (
        activity.busy_for(owner_id)
        or rooms_busy
        or not namespace_idle(allowed=beside())
    ):
        raise DrainBlocked("Sandbox is not quiescent.")
    if roots is None:
        roots = DEFAULT_ROOTS
    if not shutil.rmtree.avoids_symlink_attacks:
        raise DrainBlocked("Safe workspace removal is unavailable.")
    digest = hashlib.sha256(owner_id.encode("utf-8")).hexdigest()
    paths = []
    # Validate all paths before mutating any of them. Roots are fixed by
    # the deployment, never supplied by a client.
    for base in roots:
        base = Path(base)
        if _directory(base):
            target = base / digest
            if _directory(target):
                paths.append(target)
    for target in paths:
        # Generated code controls the modes in its tree; erasure must not
        # depend on them, so a plain rmtree is not enough.
        remove_tree(str(target))
        if _directory(target):
            raise DrainBlocked("Workspace removal is incomplete.")
    if not namespace_idle(allowed=beside()):
        raise DrainBlocked("Sandbox quiescence changed during cleanup.")
