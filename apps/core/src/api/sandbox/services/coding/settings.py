"""The settings of coding sessions and workspaces (spec 016, contracts/workspace-session.md).

Every limit starts from a bounded default. ``0`` does not mean unlimited here, and a value that
is not a positive integer is a configuration error: the coding part of the sandbox then refuses
every session, in fixed words, and the rest of the service carries on.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB


class CodingConfigError(ValueError):
    """A coding setting that is not valid. Its text names the setting, never a value."""


@dataclass(frozen=True)
class CodingSettings:
    workspace_root: str = "/app/coding_workspaces"
    workspace_bytes: int = 1 * GIB
    retention_seconds: int = 72 * 3600
    idle_seconds: int = 600
    lifetime_seconds: int = 14_400
    memory_bytes: int = 2 * GIB
    processes: int = 256
    open_files: int = 1024
    tmp_bytes: int = 512 * MIB
    sessions_per_owner: int = 2
    #: The most live sessions the whole service holds, explorers' included (INV-COD-33).
    sessions_total: int = 8
    #: The most workspaces one owner has at a time, one for each thread (INV-COD-33).
    workspaces_per_owner: int = 10
    cpus: int = 2
    cpu_seconds: int = 7_200
    call_timeout_seconds: int = 120
    max_call_timeout_seconds: int = 600
    no_output_seconds: int = 30
    #: How long the project's whole test suite may run in the check of a Run's work (INV-COD-42).
    check_seconds: int = 600
    max_output_chars: int = 30_000
    max_edit_bytes: int = 1 * MIB
    undo_depth: int = 10
    #: The most commands that one session runs in the background at once (INV-COD-46).
    background_commands: int = 4
    #: How much a session reads of what its repository tells agents (INV-COD-48).
    guide_bytes: int = 64 * KIB

    @property
    def output_files_bytes(self) -> int:
        """What the long outputs of one session may take of its ``/tmp`` (INV-COD-45)."""
        return self.tmp_bytes // 8

    @property
    def output_file_bytes(self) -> int:
        """What the output of one command may take of it."""
        return self.output_files_bytes // 8


DEFAULTS = CodingSettings()


def _positive(name: str, raw: str | None, default: int) -> int:
    if raw is None or not raw.strip():
        return default
    value = raw.strip()
    if not value.isdecimal() or int(value) <= 0:
        raise CodingConfigError(f"{name} must be a positive integer.")
    return int(value)


def workspace_root_from_env(environ: Mapping[str, str]) -> str:
    """Where the workspaces lie, read apart from the limits: an owner's erasure finds what is
    kept there whatever else is wrong with the settings (INV-COD-04)."""
    root = (
        environ.get("CODING_WORKSPACE_ROOT") or ""
    ).strip() or DEFAULTS.workspace_root
    if not root.startswith("/"):
        raise CodingConfigError("CODING_WORKSPACE_ROOT must be an absolute path.")
    return root.rstrip("/") or "/"


def coding_settings_from_env(environ: Mapping[str, str]) -> CodingSettings:
    """The settings, each read by its own name so that the deployment check finds it."""
    settings = CodingSettings(
        workspace_root=workspace_root_from_env(environ),
        workspace_bytes=_positive(
            "CODING_WORKSPACE_BYTES",
            environ.get("CODING_WORKSPACE_BYTES"),
            DEFAULTS.workspace_bytes,
        ),
        retention_seconds=_positive(
            "CODING_WORKSPACE_RETENTION_SECONDS",
            environ.get("CODING_WORKSPACE_RETENTION_SECONDS"),
            DEFAULTS.retention_seconds,
        ),
        idle_seconds=_positive(
            "CODING_SESSION_IDLE_SECONDS",
            environ.get("CODING_SESSION_IDLE_SECONDS"),
            DEFAULTS.idle_seconds,
        ),
        lifetime_seconds=_positive(
            "CODING_SESSION_LIFETIME_SECONDS",
            environ.get("CODING_SESSION_LIFETIME_SECONDS"),
            DEFAULTS.lifetime_seconds,
        ),
        memory_bytes=_positive(
            "CODING_SESSION_MEMORY_BYTES",
            environ.get("CODING_SESSION_MEMORY_BYTES"),
            DEFAULTS.memory_bytes,
        ),
        processes=_positive(
            "CODING_SESSION_PROCESSES",
            environ.get("CODING_SESSION_PROCESSES"),
            DEFAULTS.processes,
        ),
        tmp_bytes=_positive(
            "CODING_SESSION_TMP_BYTES",
            environ.get("CODING_SESSION_TMP_BYTES"),
            DEFAULTS.tmp_bytes,
        ),
        sessions_per_owner=_positive(
            "CODING_SESSIONS_PER_OWNER",
            environ.get("CODING_SESSIONS_PER_OWNER"),
            DEFAULTS.sessions_per_owner,
        ),
        sessions_total=_positive(
            "CODING_SESSIONS_TOTAL",
            environ.get("CODING_SESSIONS_TOTAL"),
            DEFAULTS.sessions_total,
        ),
        workspaces_per_owner=_positive(
            "CODING_WORKSPACES_PER_OWNER",
            environ.get("CODING_WORKSPACES_PER_OWNER"),
            DEFAULTS.workspaces_per_owner,
        ),
        cpus=_positive(
            "CODING_SESSION_CPUS", environ.get("CODING_SESSION_CPUS"), DEFAULTS.cpus
        ),
        cpu_seconds=_positive(
            "CODING_SESSION_CPU_SECONDS",
            environ.get("CODING_SESSION_CPU_SECONDS"),
            DEFAULTS.cpu_seconds,
        ),
        call_timeout_seconds=_positive(
            "CODING_CALL_TIMEOUT_SECONDS",
            environ.get("CODING_CALL_TIMEOUT_SECONDS"),
            DEFAULTS.call_timeout_seconds,
        ),
        max_call_timeout_seconds=_positive(
            "CODING_CALL_MAX_TIMEOUT_SECONDS",
            environ.get("CODING_CALL_MAX_TIMEOUT_SECONDS"),
            DEFAULTS.max_call_timeout_seconds,
        ),
        no_output_seconds=_positive(
            "CODING_NO_OUTPUT_SECONDS",
            environ.get("CODING_NO_OUTPUT_SECONDS"),
            DEFAULTS.no_output_seconds,
        ),
        check_seconds=_positive(
            "CODING_CHECK_SECONDS",
            environ.get("CODING_CHECK_SECONDS"),
            DEFAULTS.check_seconds,
        ),
        max_output_chars=_positive(
            "CODING_MAX_OUTPUT_CHARS",
            environ.get("CODING_MAX_OUTPUT_CHARS"),
            DEFAULTS.max_output_chars,
        ),
        max_edit_bytes=_positive(
            "CODING_MAX_EDIT_BYTES",
            environ.get("CODING_MAX_EDIT_BYTES"),
            DEFAULTS.max_edit_bytes,
        ),
        undo_depth=_positive(
            "CODING_UNDO_DEPTH", environ.get("CODING_UNDO_DEPTH"), DEFAULTS.undo_depth
        ),
    )
    if settings.call_timeout_seconds > settings.max_call_timeout_seconds:
        raise CodingConfigError(
            "CODING_CALL_TIMEOUT_SECONDS must not be larger than "
            "CODING_CALL_MAX_TIMEOUT_SECONDS."
        )
    if settings.max_output_chars < 2:
        raise CodingConfigError("CODING_MAX_OUTPUT_CHARS must be at least 2.")
    return settings
