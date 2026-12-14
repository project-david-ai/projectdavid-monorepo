"""Choose the isolation runtime from configuration.

gVisor is the default: with ``SANDBOX_RUNTIME`` unset, generated code runs in a
gVisor sandbox of its own (GAP-21). ``SANDBOX_RUNTIME`` can name ``gvisor``,
``firejail`` or ``none``, but the last two do not separate tenants from each
other or hide the host (GAP-22, GAP-23), so they are refused unless the
operator states, in a variable whose name and value say so, that generated code
may reach the host and the other tenants: ``SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE``.
That switch is for local development. ``DISABLE_FIREJAIL`` and the operating
system no longer choose a runtime for generated code.

A value that is unknown, an unsafe runtime that was not acknowledged, a limit
that is malformed or a runtime that cannot start here is an error: the sandbox
never falls back to something weaker.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Mapping

from .base import SandboxRuntime
from .legacy import FirejailRuntime, NoIsolationRuntime
from .policy import (
    HARDENED_LIMITS,
    IsolationConfigError,
    IsolationUnavailable,
    limits_from_env,
)

logger = logging.getLogger(__name__)

RUNTIME_NAMES = ("none", "firejail", "gvisor")

#: What runs generated code when nothing is configured.
DEFAULT_RUNTIME = "gvisor"

#: Runtimes that do not separate tenants from each other or hide the host. They
#: are selectable only with the acknowledgement below, never by default and never
#: by a configuration that the platform generates.
UNSAFE_RUNTIMES = ("none", "firejail")

#: The acknowledgement. The name and the value are long on purpose: it cannot be
#: set by accident, by copying a ``true`` from an old file, or without reading what
#: it says.
UNSAFE_ACKNOWLEDGEMENT_VARIABLE = "SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE"
UNSAFE_ACKNOWLEDGEMENT = "generated-code-can-reach-the-host-and-other-tenants"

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


def unsafe_acknowledged(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the operator has stated that generated code may reach the host."""
    environ = os.environ if environ is None else environ
    value = (environ.get(UNSAFE_ACKNOWLEDGEMENT_VARIABLE) or "").strip().lower()
    return value == UNSAFE_ACKNOWLEDGEMENT


def is_unsafe(runtime: SandboxRuntime) -> bool:
    """Whether code in ``runtime`` can reach the host or another tenant."""
    return not (runtime.tenant_isolated and runtime.host_isolated)


def legacy_switch_set(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the retired ``DISABLE_FIREJAIL=true`` is still in the configuration."""
    environ = os.environ if environ is None else environ
    return (environ.get("DISABLE_FIREJAIL") or "").strip().lower() == "true"


def resolve_runtime_name(environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    """Return ``(runtime name, where the choice came from)``."""
    environ = os.environ if environ is None else environ
    explicit = (environ.get("SANDBOX_RUNTIME") or "").strip().lower()
    if not explicit:
        return DEFAULT_RUNTIME, "default"
    if explicit not in RUNTIME_NAMES:
        raise IsolationConfigError(
            "SANDBOX_RUNTIME must be one of: " + ", ".join(RUNTIME_NAMES) + "."
        )
    if explicit in UNSAFE_RUNTIMES and not unsafe_acknowledged(environ):
        raise IsolationConfigError(
            f"SANDBOX_RUNTIME={explicit} does not separate tenants from each other "
            "or hide the host, so generated code is not run in it. Use "
            f"SANDBOX_RUNTIME={DEFAULT_RUNTIME}. For local development only, set "
            f"{UNSAFE_ACKNOWLEDGEMENT_VARIABLE}={UNSAFE_ACKNOWLEDGEMENT}."
        )
    return explicit, "SANDBOX_RUNTIME"


def create_runtime(environ: Mapping[str, str] | None = None) -> SandboxRuntime:
    environ = os.environ if environ is None else environ
    name, _source = resolve_runtime_name(environ)
    limits = limits_from_env(environ, HARDENED_LIMITS)
    if name == "gvisor":
        from .gvisor import GVisorRuntime, gvisor_settings_from_env

        return GVisorRuntime(limits, gvisor_settings_from_env(environ))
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
    environ = os.environ if environ is None else environ
    try:
        runtime = create_runtime(environ)
    except IsolationConfigError as error:
        logger.error("Sandbox runtime configuration is invalid: %s", error)
        _status = {"state": "failed", "reason": FAILED_CONFIGURATION}
        return _status
    if legacy_switch_set(environ):
        logger.warning(
            "DISABLE_FIREJAIL=true no longer turns the sandbox off for generated "
            "code (it only affects the computer shell). Generated code runs in the "
            "%s runtime; SANDBOX_RUNTIME chooses it.",
            runtime.name,
        )
    try:
        report = runtime.preflight()
    except IsolationUnavailable as error:
        logger.error(
            "Sandbox runtime %s is unavailable and every execution is refused: %s. "
            "Run 'python -m sandbox.cli.doctor' in the sandbox container to see why.",
            runtime.name,
            error,
        )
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
    unsafe = is_unsafe(runtime)
    if unsafe:
        logger.warning(
            "UNSAFE SANDBOX: the %s runtime does not separate tenants from each "
            "other or hide the host's files and the service's environment from "
            "generated code. It is running because %s is set. Use it for local "
            "development only, never with users you do not trust.",
            runtime.name,
            UNSAFE_ACKNOWLEDGEMENT_VARIABLE,
        )
    skipped = unenforced_limits(runtime)
    if skipped:
        logger.warning(
            "Sandbox runtime %s cannot enforce: %s", runtime.name, ", ".join(skipped)
        )
    _status = {"state": "ready", **report, "unsafe": unsafe}
    logger.info("Sandbox runtime ready: %s", report)
    return _status


def status() -> dict[str, Any]:
    return dict(_status)


def reset_status() -> None:
    global _status
    _status = {"state": "unchecked"}
