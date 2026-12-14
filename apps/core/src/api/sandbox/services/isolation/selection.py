"""Choose the isolation runtime from configuration.

``SANDBOX_RUNTIME`` is ``none``, ``firejail`` or ``gvisor``. When it is unset
the choice is the legacy one: ``none`` where ``DISABLE_FIREJAIL=true`` (the
platform default) or on Windows, otherwise ``firejail``. An explicit value
always wins. A value that is unknown, or a runtime that cannot start here, is
an error: the sandbox never falls back to something weaker.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Mapping

from .base import SandboxRuntime
from .legacy import FirejailRuntime, NoIsolationRuntime
from .policy import (
    HARDENED_LIMITS,
    LEGACY_LIMITS,
    IsolationConfigError,
    IsolationUnavailable,
    limits_from_env,
)

logger = logging.getLogger(__name__)

RUNTIME_NAMES = ("none", "firejail", "gvisor")

#: What each runtime enforces by itself. Wall time and output size are always
#: enforced by the execution service, so they are not listed here.
ENFORCEMENT = {
    "none": {
        "memory_bytes": "host watchdog (soft)",
        "workspace_bytes": "host watchdog (soft)",
    },
    "firejail": {
        "memory_bytes": "address space (RLIMIT_AS) plus host watchdog (soft)",
        "cpu_seconds": "RLIMIT_CPU",
        "processes": "RLIMIT_NPROC",
        "file_size_bytes": "RLIMIT_FSIZE",
        "open_files": "RLIMIT_NOFILE",
        "workspace_bytes": "host watchdog (soft)",
    },
    "gvisor": {
        "memory_bytes": "address space (RLIMIT_AS) plus host watchdog (soft)",
        "cpu_seconds": "RLIMIT_CPU in the sentry",
        "processes": "RLIMIT_NPROC in the sentry",
        "file_size_bytes": "RLIMIT_FSIZE in the sentry",
        "open_files": "RLIMIT_NOFILE in the sentry",
        "tmp_bytes": "tmpfs size",
        "workspace_bytes": "host watchdog (soft)",
    },
}

_LIMIT_FIELDS = {
    "memory_bytes",
    "cpu_seconds",
    "processes",
    "file_size_bytes",
    "open_files",
    "tmp_bytes",
    "workspace_bytes",
}


def resolve_runtime_name(
    environ: Mapping[str, str] | None = None, os_name: str | None = None
) -> tuple[str, str]:
    """Return ``(runtime name, where the choice came from)``."""
    environ = os.environ if environ is None else environ
    os_name = os.name if os_name is None else os_name
    explicit = (environ.get("SANDBOX_RUNTIME") or "").strip().lower()
    if explicit:
        if explicit not in RUNTIME_NAMES:
            raise IsolationConfigError(
                "SANDBOX_RUNTIME must be one of: " + ", ".join(RUNTIME_NAMES) + "."
            )
        return explicit, "SANDBOX_RUNTIME"
    if os_name == "nt" or (environ.get("DISABLE_FIREJAIL") or "").lower() == "true":
        return "none", "DISABLE_FIREJAIL"
    return "firejail", "default"


def create_runtime(
    environ: Mapping[str, str] | None = None, os_name: str | None = None
) -> SandboxRuntime:
    environ = os.environ if environ is None else environ
    name, _source = resolve_runtime_name(environ, os_name)
    if name == "gvisor":
        from .gvisor import GVisorRuntime, gvisor_settings_from_env

        limits = limits_from_env(environ, HARDENED_LIMITS)
        return GVisorRuntime(limits, gvisor_settings_from_env(environ))
    limits = limits_from_env(environ, LEGACY_LIMITS)
    if name == "firejail":
        return FirejailRuntime(limits)
    return NoIsolationRuntime(limits)


def unenforced_limits(runtime: SandboxRuntime) -> list[str]:
    """Configured limits that this runtime cannot enforce itself."""
    enforced = ENFORCEMENT.get(runtime.name, {})
    return sorted(
        field
        for field in _LIMIT_FIELDS
        if getattr(runtime.limits, field) is not None and field not in enforced
    )


# Why the runtime failed, in fixed words. The text of the failure goes to the log,
# where an operator reads it: the status is never built from an exception's text.
FAILED_CONFIGURATION = "invalid configuration"
FAILED_UNAVAILABLE = "runtime unavailable"
FAILED_PREFLIGHT = "preflight failed"

_status: dict[str, Any] = {"state": "unchecked"}


def startup_check(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Select the runtime, run its preflight and remember the outcome.

    Called once when the service starts. It never raises: a runtime that is
    configured but unusable is recorded as ``failed`` and every execution is
    then refused with an explicit error, which is the fail closed outcome.
    """
    global _status
    try:
        runtime = create_runtime(environ)
    except IsolationConfigError as error:
        logger.error("Sandbox runtime configuration is invalid: %s", error)
        _status = {"state": "failed", "reason": FAILED_CONFIGURATION}
        return _status
    try:
        report = runtime.preflight()
    except IsolationUnavailable as error:
        logger.error("Sandbox runtime %s is unavailable: %s", runtime.name, error)
        _status = {
            "state": "failed",
            "runtime": runtime.name,
            "reason": FAILED_UNAVAILABLE,
        }
        return _status
    except Exception as error:  # preflight must never crash startup
        logger.error("Sandbox runtime %s preflight crashed: %s", runtime.name, error)
        _status = {
            "state": "failed",
            "runtime": runtime.name,
            "reason": FAILED_PREFLIGHT,
        }
        return _status
    if not runtime.isolating:
        logger.warning(
            "Sandbox runtime 'none': generated code runs with the sandbox "
            "service's own privileges. This is not isolation."
        )
    elif not (runtime.tenant_isolated and runtime.host_isolated):
        logger.warning(
            "Sandbox runtime %s does not separate tenants from each other or "
            "hide the host's files and the service's environment from the "
            "code; SANDBOX_RUNTIME=gvisor does.",
            runtime.name,
        )
    skipped = unenforced_limits(runtime)
    if skipped:
        logger.warning(
            "Sandbox runtime %s cannot enforce: %s", runtime.name, ", ".join(skipped)
        )
    _status = {"state": "ready", **report}
    logger.info("Sandbox runtime ready: %s", report)
    return _status


def status() -> dict[str, Any]:
    return dict(_status)


def reset_status() -> None:
    global _status
    _status = {"state": "unchecked"}
