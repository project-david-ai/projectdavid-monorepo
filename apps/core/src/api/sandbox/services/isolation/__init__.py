"""Pluggable isolation for the Code Interpreter and the computer shell.

``code_execution_service`` launches untrusted Python, and ``shell_session``
the computer shell, through a ``SandboxRuntime``; gVisor is the default. See
``specs/013-execution-sandbox`` for the design, the threat model and the
upgrade guide.
"""

from .base import (
    EGRESS_GUEST_PATH,
    GIT_GUEST_PATH,
    HOSTS_GUEST_PATH,
    SHELL_COMMAND,
    Launched,
    LaunchRequest,
    SandboxRuntime,
    SessionLaunchRequest,
    terminate_process,
)
from .environment import CHILD_ENV_ALLOWLIST, build_child_env
from .policy import (
    HARDENED_LIMITS,
    IsolationConfigError,
    IsolationError,
    IsolationUnavailable,
    LimitExceeded,
    ResourceLimits,
    limit_words,
    limits_from_env,
)
from .selection import (
    DEFAULT_RUNTIME,
    RUNTIME_NAMES,
    UNSAFE_ACKNOWLEDGEMENT,
    UNSAFE_ACKNOWLEDGEMENT_VARIABLE,
    UNSAFE_RUNTIMES,
    create_runtime,
    is_unsafe,
    resolve_runtime_name,
    startup_check,
    status,
)
from .watchdog import ResourceWatchdog
from .workspace import remove_tree

__all__ = [
    "CHILD_ENV_ALLOWLIST",
    "DEFAULT_RUNTIME",
    "EGRESS_GUEST_PATH",
    "GIT_GUEST_PATH",
    "HOSTS_GUEST_PATH",
    "HARDENED_LIMITS",
    "IsolationConfigError",
    "IsolationError",
    "IsolationUnavailable",
    "LaunchRequest",
    "Launched",
    "LimitExceeded",
    "RUNTIME_NAMES",
    "ResourceLimits",
    "ResourceWatchdog",
    "SHELL_COMMAND",
    "SandboxRuntime",
    "SessionLaunchRequest",
    "UNSAFE_ACKNOWLEDGEMENT",
    "UNSAFE_ACKNOWLEDGEMENT_VARIABLE",
    "UNSAFE_RUNTIMES",
    "build_child_env",
    "create_runtime",
    "is_unsafe",
    "limit_words",
    "limits_from_env",
    "remove_tree",
    "resolve_runtime_name",
    "startup_check",
    "status",
    "terminate_process",
]
