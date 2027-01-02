"""How much room the platform has, and what is asked of it (001 FR-038, INV-ARC-19).

For whoever runs the platform: an operator's own monitoring reads it every few minutes, keeps what
it wants to compare, and sends the alarms. Numbers alone: no account, thread, Run or file is named
(INV-COD-62). Nothing is kept here, and nothing is reset by a reader.
"""

from __future__ import annotations

import logging
import os
import time
from collections import Counter

import httpx
from projectdavid_orm.projectdavid_orm.execution_ledger import ExecutionEvent
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from src.api.entities_api.harness.vocabulary import CODING_SESSION_OPENED
from src.api.entities_api.models.models import Run
from src.api.entities_api.services import coding_explore
from src.api.entities_api.services.sandbox_key import key_for_sandbox

log = logging.getLogger(__name__)

KIB = 1024
DAY = 24 * 3600


class DiskCapacity(BaseModel):
    used_bytes: int
    free_bytes: int
    used_inodes: int
    free_inodes: int


class MemoryCapacity(BaseModel):
    total_bytes: int
    available_bytes: int
    swap_total_bytes: int
    swap_free_bytes: int


class ProcessorCapacity(BaseModel):
    count: int
    busy_seconds: float
    idle_seconds: float
    stolen_seconds: float


class MachineCapacity(BaseModel):
    disk: DiskCapacity
    memory: MemoryCapacity
    processors: ProcessorCapacity


class CodingCapacityLimits(BaseModel):
    sessions_total: int
    sessions_per_owner: int
    session_memory_bytes: int
    session_cpus: int
    workspaces_per_owner: int
    workspace_bytes: int
    idle_seconds: int
    lifetime_seconds: int
    retention_seconds: int


class CodingSessions(BaseModel):
    live: int
    opened: int
    closed: dict[str, int]
    seconds_at: dict[str, float]
    start_seconds: list[float]


class CodingRefusals(BaseModel):
    owner: int
    total: int
    workspaces: int
    failed: int


class CodingWorkspacesKept(BaseModel):
    count: int
    owners: int
    most_per_owner: int
    bytes: int
    removed: int


class CodingCapacity(BaseModel):
    state: str
    started_at: int
    limits: CodingCapacityLimits | None
    sessions: CodingSessions
    refused: CodingRefusals
    workspaces: CodingWorkspacesKept


class SandboxCapacity(BaseModel):
    executions: int
    shells: int
    coding: CodingCapacity | None


class CodingTasks(BaseModel):
    since: int
    by_status: dict[str, int]


class PlatformCapacity(BaseModel):
    read_at: int
    machine: MachineCapacity | None
    sandbox: SandboxCapacity | None
    coding_tasks: CodingTasks


def _disk(path: str) -> DiskCapacity:
    """The disk below ``path``, counted as ``df`` counts it."""
    found = os.statvfs(path)
    return DiskCapacity(
        used_bytes=(found.f_blocks - found.f_bfree) * found.f_frsize,
        free_bytes=found.f_bavail * found.f_frsize,
        used_inodes=found.f_files - found.f_ffree,
        free_inodes=found.f_favail,
    )


def _memory(text: str) -> MemoryCapacity:
    held = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        value = rest.split()
        if value and value[0].isdecimal():
            held[name] = int(value[0]) * KIB
    return MemoryCapacity(
        total_bytes=held["MemTotal"],
        available_bytes=held["MemAvailable"],
        swap_total_bytes=held["SwapTotal"],
        swap_free_bytes=held["SwapFree"],
    )


def _processors(text: str) -> ProcessorCapacity:
    """The first line of ``/proc/stat``: user, nice, system, idle, iowait, irq, softirq, steal."""
    tick = os.sysconf("SC_CLK_TCK")
    times = [int(value) / tick for value in text.splitlines()[0].split()[1:9]]
    user, nice, system, idle, waiting, irq, softirq, stolen = times
    return ProcessorCapacity(
        count=os.cpu_count() or 1,
        busy_seconds=round(user + nice + system + irq + softirq, 1),
        idle_seconds=round(idle + waiting, 1),
        stolen_seconds=round(stolen, 1),
    )


def machine(root: str = "/", proc: str = "/proc") -> MachineCapacity | None:
    """The machine under the API. A container sees its host's memory and processors, and the disk
    that holds the containers; where it cannot read them, there is no answer and no failure.
    """
    try:
        with open(os.path.join(proc, "meminfo"), encoding="ascii") as handle:
            memory = _memory(handle.read())
        with open(os.path.join(proc, "stat"), encoding="ascii") as handle:
            processors = _processors(handle.readline())
        return MachineCapacity(disk=_disk(root), memory=memory, processors=processors)
    except (OSError, KeyError, ValueError, IndexError):
        log.warning("The machine's capacity could not be read.")
        return None


def sandbox() -> SandboxCapacity | None:
    """What the sandbox answers about itself, or None where it does not answer."""
    url, key = os.getenv("SANDBOX_SERVER_URL"), key_for_sandbox()
    if not url or not key:
        return None
    try:
        with httpx.Client(
            timeout=httpx.Timeout(10, connect=5),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = client.get(
                url.rstrip("/") + "/ws/internal/capacity", headers={"X-API-Key": key}
            )
            response.raise_for_status()
            return SandboxCapacity.model_validate_json(response.content)
    except (httpx.HTTPError, ValidationError):
        log.warning("The sandbox's capacity could not be read.")
        return None


def coding_tasks(db: Session) -> CodingTasks:
    """The coding tasks that had a session in the last day, by the status that each has now.

    A Run that explores for another one is a part of that one's task.
    """
    since = int(time.time()) - DAY
    worked = select(ExecutionEvent.origin_run_id).where(
        ExecutionEvent.event_type == CODING_SESSION_OPENED,
        ExecutionEvent.occurred_at_us >= since * 1_000_000,
    )
    runs = db.scalars(
        select(Run)
        .options(load_only(Run.status, Run.meta_data))
        .where(Run.id.in_(worked))
    )
    ends = Counter(
        run.status.value for run in runs if coding_explore.binding(run) is None
    )
    return CodingTasks(since=since, by_status=dict(ends))


def read(db: Session) -> PlatformCapacity:
    tasks = coding_tasks(db)
    db.close()  # no connection to the database is held while the sandbox is asked
    return PlatformCapacity(
        read_at=int(time.time()),
        machine=machine(),
        sandbox=sandbox(),
        coding_tasks=tasks,
    )
