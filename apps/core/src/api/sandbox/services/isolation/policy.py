"""Resource limits and error types for sandboxed code execution.

The limits are enforced by the isolation runtime that launches the code and by
the host-side stream loop. A value of ``None`` means "the sandbox layer sets no
limit"; the legacy Firejail path keeps every limit unset so that its behaviour
does not change. The gVisor runtime starts from ``HARDENED_LIMITS``.

Every limit can be overridden with a ``SANDBOX_LIMIT_*`` variable. ``0`` or
``unlimited`` removes the limit explicitly; anything else that is not a
positive integer is a configuration error, so a typo never turns into a
silently unlimited sandbox.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Mapping

MIB = 1024 * 1024
GIB = 1024 * MIB


class IsolationError(RuntimeError):
    """Base class for isolation layer failures."""


class IsolationConfigError(IsolationError):
    """The runtime or a limit is configured with an invalid value."""


class IsolationUnavailable(IsolationError):
    """The selected runtime cannot start code here. Never fall back silently."""


#: What a client reads when a limit stops an execution: one sentence per limit
#: and the configured number (seconds, or MiB for the byte limits). The words
#: come from this table and never from a caught exception, so they cannot carry
#: a path, a host or a traceback (INV-ARC-03, INV-SBX-06).
_LIMIT_WORDS = {
    "wall_seconds": "Execution stopped: it ran longer than {} seconds.",
    "output_bytes": "Execution stopped: it printed more than {} MiB.",
    "memory_bytes": "Execution stopped: it used more than {} MiB of memory.",
    "workspace_bytes": "Execution stopped: its files grew past {} MiB.",
}
STOPPED_WORDS = "Execution stopped: it passed a resource limit."


def limit_words(limit: str, value: float) -> str:
    """The fixed words for ``limit``, or a generic sentence for anything else."""
    template = _LIMIT_WORDS.get(limit)
    if template is None or isinstance(value, bool):
        return STOPPED_WORDS
    if not isinstance(value, (int, float)):
        return STOPPED_WORDS
    number = value if limit == "wall_seconds" else int(value) // MIB
    return template.format(number)


class LimitExceeded(IsolationError):
    """A resource limit stopped an execution.

    ``limit`` names it and ``value`` is the configured number. ``message`` is
    what the client reads (see ``limit_words``).
    """

    def __init__(self, limit: str, value: float):
        self.limit = limit
        self.value = value
        self.message = limit_words(limit, value)
        super().__init__(self.message)


@dataclass(frozen=True)
class ResourceLimits:
    """Per execution limits. ``None`` means the sandbox layer sets none."""

    wall_seconds: int | None = None
    cpu_seconds: int | None = None
    memory_bytes: int | None = None
    processes: int | None = None
    file_size_bytes: int | None = None
    open_files: int | None = None
    tmp_bytes: int | None = None
    workspace_bytes: int | None = None
    output_bytes: int | None = None

    def any_set(self) -> bool:
        return any(value is not None for value in self.__dict__.values())

    def describe(self) -> dict[str, int | None]:
        return dict(self.__dict__)


#: ``RLIMIT_AS`` counts reserved address space, not resident memory. Shared
#: libraries and BLAS thread arenas reserve several times what they touch, so
#: the address space cap is a multiple of the memory limit plus an allowance
#: for every CPU (each BLAS thread reserved about 80 MiB on the measuring host;
#: see ``specs/013-execution-sandbox/benchmarks.md``). The real memory cap is
#: the host-side watchdog (see ``watchdog.py``).
ADDRESS_SPACE_FACTOR = 4
ADDRESS_SPACE_PER_CPU = 96 * MIB


def address_space_bytes(
    limits: "ResourceLimits", cpus: int | None = None
) -> int | None:
    if limits.memory_bytes is None:
        return None
    if cpus is None:
        cpus = os.cpu_count() or 1
    return limits.memory_bytes * ADDRESS_SPACE_FACTOR + ADDRESS_SPACE_PER_CPU * cpus


#: Limits applied to the hardened runtime unless an operator overrides them.
HARDENED_LIMITS = ResourceLimits(
    wall_seconds=300,
    cpu_seconds=300,
    memory_bytes=1 * GIB,
    processes=256,
    file_size_bytes=256 * MIB,
    open_files=1024,
    tmp_bytes=256 * MIB,
    workspace_bytes=1 * GIB,
    output_bytes=16 * MIB,
)

#: Legacy runtimes (none, firejail) keep today's behaviour: no limits.
LEGACY_LIMITS = ResourceLimits()

# variable -> (field, multiplier to bytes or 1)
_KNOBS: dict[str, tuple[str, int]] = {
    "SANDBOX_LIMIT_WALL_SECONDS": ("wall_seconds", 1),
    "SANDBOX_LIMIT_CPU_SECONDS": ("cpu_seconds", 1),
    "SANDBOX_LIMIT_MEMORY_MB": ("memory_bytes", MIB),
    "SANDBOX_LIMIT_PROCESSES": ("processes", 1),
    "SANDBOX_LIMIT_FILE_SIZE_MB": ("file_size_bytes", MIB),
    "SANDBOX_LIMIT_OPEN_FILES": ("open_files", 1),
    "SANDBOX_LIMIT_TMP_MB": ("tmp_bytes", MIB),
    "SANDBOX_LIMIT_WORKSPACE_MB": ("workspace_bytes", MIB),
    "SANDBOX_LIMIT_OUTPUT_MB": ("output_bytes", MIB),
}

LIMIT_VARIABLES = tuple(_KNOBS)


def _parse(name: str, raw: str, multiplier: int) -> int | None:
    value = raw.strip().lower()
    if value in {"0", "unlimited", "none"}:
        return None
    if not value.isdecimal():
        raise IsolationConfigError(f"{name} must be a positive integer or 0.")
    return int(value) * multiplier


def limits_from_env(environ: Mapping[str, str], base: ResourceLimits) -> ResourceLimits:
    """Apply ``SANDBOX_LIMIT_*`` overrides on top of ``base``."""
    changes: dict[str, int | None] = {}
    for variable, (field, multiplier) in _KNOBS.items():
        raw = environ.get(variable)
        if raw is None or not raw.strip():
            continue
        changes[field] = _parse(variable, raw, multiplier)
    return replace(base, **changes) if changes else base
