"""Host-side limits that the sandboxed process cannot enforce on itself.

gVisor has no aggregate memory cap inside the sentry and no disk quota for a
bind-mounted workspace, so the service polls both and kills the sandbox when
a limit is passed. The checks are soft by construction: a spike shorter than
``interval`` is not seen. The address-space and file-size rlimits inside the
sandbox bound such spikes, and an operator with a delegated cgroup can add a
hard memory limit (``SANDBOX_GVISOR_CGROUPS=true``).

What counts as "memory" matters. A gVisor sandbox is a dozen host processes
that map the same memory file, so summing their resident sizes counts guest
pages several times: on the measuring host the heaviest library set read
1363 MiB that way while the guest held 490 MiB. The watchdog therefore charges
the proportional share of anonymous and shared-memory pages (``Pss_Anon`` and
``Pss_Shmem`` of ``smaps_rollup``), which adds up to the memory the sandbox
holds alone. File-backed pages are the host page cache of read-only libraries
and workspace files; they are shared, reclaimable and bounded by the workspace
limit, so they are not charged. Hosts without those fields fall back to the
resident size.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Callable

from .policy import LimitExceeded
from .workspace import tree_usage

PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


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


def charged_bytes(pid: int, proc_root: str | os.PathLike[str] = "/proc") -> int:
    """Memory one process is charged for (see the module docstring)."""
    found: dict[str, int] = {}
    try:
        text = (Path(proc_root) / str(pid) / "smaps_rollup").read_text()
        for line in text.splitlines():
            name, _, rest = line.partition(":")
            if name in ("Pss", "Pss_Anon", "Pss_Shmem"):
                found[name] = int(rest.split()[0]) * 1024
    except (OSError, IndexError, ValueError):
        return resident_bytes(pid, proc_root)
    if "Pss_Anon" in found or "Pss_Shmem" in found:
        return found.get("Pss_Anon", 0) + found.get("Pss_Shmem", 0)
    if "Pss" in found:
        return found["Pss"]
    return resident_bytes(pid, proc_root)


def tree_charged_bytes(
    root_pid: int, proc_root: str | os.PathLike[str] = "/proc"
) -> int:
    """Memory the sandbox process tree is charged for."""
    return sum(
        charged_bytes(pid, proc_root) for pid in process_tree(root_pid, proc_root)
    )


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
        proc_root: str | os.PathLike[str] = "/proc",
    ):
        self.pid = pid
        self.memory_bytes = memory_bytes
        self.workspace = workspace
        self.workspace_bytes = workspace_bytes
        self.interval = interval
        self.proc_root = proc_root
        self.on_violation = on_violation
        self.violation: LimitExceeded | None = None
        self.peak_charged_bytes = 0
        self._task: asyncio.Task | None = None

    @property
    def needed(self) -> bool:
        return self.memory_bytes is not None or (
            self.workspace is not None and self.workspace_bytes is not None
        )

    def check_once(self) -> LimitExceeded | None:
        if self.memory_bytes is not None:
            used = tree_charged_bytes(self.pid, self.proc_root)
            self.peak_charged_bytes = max(self.peak_charged_bytes, used)
            if used > self.memory_bytes:
                return LimitExceeded(
                    "memory_bytes",
                    "Execution stopped: it used more than "
                    f"{self.memory_bytes // (1024 * 1024)} MiB of memory.",
                )
        if self.workspace is not None and self.workspace_bytes is not None:
            used = tree_usage(self.workspace, limit_bytes=self.workspace_bytes)
            if used > self.workspace_bytes:
                return LimitExceeded(
                    "workspace_bytes",
                    "Execution stopped: its files grew past "
                    f"{self.workspace_bytes // (1024 * 1024)} MiB.",
                )
        return None

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            violation = await asyncio.get_running_loop().run_in_executor(
                None, self.check_once
            )
            if violation is not None:
                self.violation = violation
                self.on_violation(violation)
                return

    def start(self) -> None:
        if self.needed and self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
