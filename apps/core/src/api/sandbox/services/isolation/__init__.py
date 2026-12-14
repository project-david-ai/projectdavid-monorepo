"""Pluggable isolation for the Code Interpreter sandbox.

``code_execution_service`` launches untrusted Python through a
``SandboxRuntime``. See ``specs/013-execution-sandbox`` for the design, the
threat model and the migration plan.
"""

from .base import Launched, LaunchRequest, SandboxRuntime, terminate_process
from .environment import CHILD_ENV_ALLOWLIST, build_child_env
from .policy import (
    HARDENED_LIMITS,
    LEGACY_LIMITS,
    IsolationConfigError,
    IsolationError,
    IsolationUnavailable,
    LimitExceeded,
    ResourceLimits,
    limit_words,
    limits_from_env,
)
from .selection import (
    RUNTIME_NAMES,
    create_runtime,
    resolve_runtime_name,
    startup_check,
    status,
)
from .watchdog import ResourceWatchdog
from .workspace import remove_tree

__all__ = [
    "CHILD_ENV_ALLOWLIST",
    "HARDENED_LIMITS",
    "IsolationConfigError",
    "IsolationError",
    "IsolationUnavailable",
    "LEGACY_LIMITS",
    "LaunchRequest",
    "Launched",
    "LimitExceeded",
    "RUNTIME_NAMES",
    "ResourceLimits",
    "ResourceWatchdog",
    "SandboxRuntime",
    "build_child_env",
    "create_runtime",
    "limit_words",
    "limits_from_env",
    "remove_tree",
    "resolve_runtime_name",
    "startup_check",
    "status",
    "terminate_process",
]
