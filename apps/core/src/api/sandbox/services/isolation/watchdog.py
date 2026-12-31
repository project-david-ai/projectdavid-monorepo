"""Host-side limits that the sandboxed process cannot enforce on itself.

gVisor has no aggregate memory cap inside the sentry and no disk quota for a
bind-mounted workspace, so the service polls both and kills the sandbox when
a limit is passed. The checks are soft by construction: a spike shorter than
``interval`` is not seen. The size of a workspace is a walk through all of its
files, so it may have a longer interval of its own, and memory is polled
meanwhile. The address-space and file-size rlimits inside the sandbox bound such
spikes, and an operator with a delegated cgroup can add a hard memory limit
(``SANDBOX_GVISOR_CGROUPS=true``).

What counts as "memory" matters. gVisor keeps all memory of a sandbox's programs
in one file in memory, which a dozen or more host processes map, so the watchdog
charges the size of that file and what each process holds for itself
(``Pss_Anon`` of ``smaps_rollup``). The processes' own figures cannot say what
the file holds: two processes run each address space of the guest and both show
all of it, and pages that a program shares may stand in no process at all.

A runtime without such a file runs the programs as host processes. They are
charged their proportional share of anonymous and shared-memory pages
(``Pss_Anon`` and ``Pss_Shmem``), which counts a page once however many of them
map it. File-backed pages are the host page cache of read-only libraries and
workspace files; they are shared, reclaimable and bounded by the workspace
limit, so they are not charged. Hosts without those fields fall back to the
resident size.

All sandboxes together may still reach the memory cap of the service's container,
or find the host without memory. The kernel then ends one process after another
until there is enough, and by its own count neither the service nor a small
sandbox is safe: what a guest holds stands in the file, not in the process whose
end frees it. So the processes that hold a guest start ahead of the service
(``first_to_go``), and the watchdog moves them up by how much of its limit their
guest holds.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Callable

from .policy import LimitExceeded
from .workspace import tree_usage

PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096

#: What the link of an open file shows for the file in which gVisor keeps its guest's memory.
GUEST_MEMORY = "/memfd:runsc-memory"

#: Where a sandbox starts in the kernel's order when memory runs out (``oom_score_adj``), and the
#: end of that order. The compose files give the service's container 500, every other service 0.
FIRST_TO_GO = 800
FIRST_OF_ALL = 1000


def _children(pid: int, proc_root: Path) -> list[int]:
    found: list[int] = []
    try:
        for task in (proc_root / str(pid) / "task").iterdir():
            try:
                found.extend(
                    int(item) for item in (task / "children").read_text().split()
                )
            except (OSError, ValueError):
                continue
    except OSError:
        pass
    return found


def process_tree(
    root_pid: int, proc_root: str | os.PathLike[str] = "/proc"
) -> list[int]:
    """``root_pid`` and all its descendants, as far as procfs shows them."""
    proc_root = Path(proc_root)
    seen: list[int] = []
    queue = [root_pid]
    while queue:
        pid = queue.pop()
        if pid in seen:
            continue
        seen.append(pid)
        queue.extend(_children(pid, proc_root))
    return seen


def resident_bytes(pid: int, proc_root: str | os.PathLike[str] = "/proc") -> int:
    try:
        fields = (Path(proc_root) / str(pid) / "statm").read_text().split()
        return int(fields[1]) * PAGE_SIZE
    except (OSError, IndexError, ValueError):
        return 0


def tree_resident_bytes(
    root_pid: int, proc_root: str | os.PathLike[str] = "/proc"
) -> int:
    """Resident memory of the sandbox process tree, shared pages included."""
    return sum(
        resident_bytes(pid, proc_root) for pid in process_tree(root_pid, proc_root)
    )


def guest_bytes(
    pids: list[int], proc_root: str | os.PathLike[str] = "/proc"
) -> int | None:
    """What the file holds in which gVisor keeps the memory of a sandbox's programs, or ``None``
    when no process has such a file open. The file is made when the sandbox starts, so it is among
    the first that its process has open."""
    for pid in pids:
        opened = Path(proc_root) / str(pid) / "fd"
        try:
            names = os.listdir(opened)
        except OSError:
            continue
        for name in names:
            try:
                if os.readlink(opened / name).startswith(GUEST_MEMORY):
                    return os.stat(opened / name).st_blocks * 512
            except OSError:
                continue  # closed since the folder was read
    return None


def charged_bytes(
    pid: int, proc_root: str | os.PathLike[str] = "/proc", *, shared: bool = True
) -> int:
    """Memory one process is charged for (see the module docstring); without ``shared`` only what
    it holds for itself."""
    found: dict[str, int] = {}
    try:
        text = (Path(proc_root) / str(pid) / "smaps_rollup").read_text()
        for line in text.splitlines():
            name, _, rest = line.partition(":")
            if name in ("Pss", "Pss_Anon", "Pss_Shmem"):
                found[name] = int(rest.split()[0]) * 1024
    except (OSError, IndexError, ValueError):
        return resident_bytes(pid, proc_root)
    if not shared and "Pss_Anon" in found:
        return found["Pss_Anon"]
    if "Pss_Anon" in found or "Pss_Shmem" in found:
        return found.get("Pss_Anon", 0) + found.get("Pss_Shmem", 0)
    if "Pss" in found:
        return found["Pss"]
    return resident_bytes(pid, proc_root)


def tree_charged_bytes(
    root_pid: int, proc_root: str | os.PathLike[str] = "/proc"
) -> int:
    """Memory the sandbox process tree is charged for."""
    return charged_together(process_tree(root_pid, proc_root), proc_root)


def charged_together(
    pids: list[int], proc_root: str | os.PathLike[str] = "/proc"
) -> int:
    """Memory that the processes of one sandbox are charged for."""
    guest = guest_bytes(pids, proc_root)
    return (guest or 0) + sum(
        charged_bytes(pid, proc_root, shared=guest is None) for pid in pids
    )


def first_to_go(proc_root: str | os.PathLike[str] = "/proc") -> int:
    """Where a new sandbox starts in the kernel's order: ahead of the service. A container that
    stands higher keeps its place, since the kernel refuses a lower one to its processes.
    """
    try:
        own = int((Path(proc_root) / "self" / "oom_score_adj").read_text())
    except (OSError, ValueError):
        own = 0
    return max(FIRST_TO_GO, own)


def put_in_order(
    pids: list[int], share: float, proc_root: str | os.PathLike[str] = "/proc"
) -> None:
    """Move the processes that hold a sandbox up in the kernel's order by the share of its limit
    that it holds, so that the one that holds the most of what it may ends first."""
    place = FIRST_TO_GO + int((FIRST_OF_ALL - FIRST_TO_GO) * min(share, 1))
    for pid in pids:
        order = Path(proc_root) / str(pid) / "oom_score_adj"
        try:
            if int(order.read_text()) >= FIRST_TO_GO:
                order.write_text(str(place))
        except (OSError, ValueError):
            continue  # ended meanwhile


class ResourceWatchdog:
    """Poll memory and workspace size of one execution."""

    def __init__(
        self,
        *,
        pid: int,
        on_violation: Callable[[LimitExceeded], None],
        memory_bytes: int | None = None,
        workspace: str | None = None,
        workspace_bytes: int | None = None,
        interval: float = 0.5,
        workspace_interval: float | None = None,
        proc_root: str | os.PathLike[str] = "/proc",
    ):
        self.pid = pid
        self.memory_bytes = memory_bytes
        self.workspace = workspace
        self.workspace_bytes = workspace_bytes
        self.interval = interval
        self.workspace_interval = workspace_interval or interval
        self.proc_root = proc_root
        self.on_violation = on_violation
        self.violation: LimitExceeded | None = None
        self.peak_charged_bytes = 0
        self._tasks: list[asyncio.Task] = []

    @property
    def _watched(
        self,
    ) -> list[tuple[float, Callable[[], LimitExceeded | None]]]:
        watched: list[tuple[float, Callable[[], LimitExceeded | None]]] = []
        if self.memory_bytes is not None:
            watched.append((self.interval, self._memory))
        if self.workspace is not None and self.workspace_bytes is not None:
            watched.append((self.workspace_interval, self._workspace))
        return watched

    @property
    def needed(self) -> bool:
        return bool(self._watched)

    def _memory(self) -> LimitExceeded | None:
        assert self.memory_bytes is not None
        pids = process_tree(self.pid, self.proc_root)
        used = charged_together(pids, self.proc_root)
        self.peak_charged_bytes = max(self.peak_charged_bytes, used)
        if used > self.memory_bytes:
            return LimitExceeded("memory_bytes", self.memory_bytes)
        put_in_order(pids, used / self.memory_bytes, self.proc_root)
        return None

    def _workspace(self) -> LimitExceeded | None:
        assert self.workspace is not None and self.workspace_bytes is not None
        used = tree_usage(self.workspace, limit_bytes=self.workspace_bytes)
        if used > self.workspace_bytes:
            return LimitExceeded("workspace_bytes", self.workspace_bytes)
        return None

    def check_once(self) -> LimitExceeded | None:
        found = (check() for _, check in self._watched)
        return next((violation for violation in found if violation is not None), None)

    async def _poll(
        self, interval: float, check: Callable[[], LimitExceeded | None]
    ) -> None:
        while self.violation is None:
            await asyncio.sleep(interval)
            violation = await asyncio.get_running_loop().run_in_executor(None, check)
            if violation is not None and self.violation is None:
                self.violation = violation
                self.on_violation(violation)

    def start(self) -> None:
        if not self._tasks:
            self._tasks = [
                asyncio.create_task(self._poll(interval, check))
                for interval, check in self._watched
            ]

    async def stop(self) -> None:
        tasks, self._tasks = self._tasks, []
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
