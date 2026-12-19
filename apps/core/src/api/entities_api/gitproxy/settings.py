"""The git proxy's own settings (spec 016 phase 2c, contracts/git-push.md, section 6).

The proxy reads its switch, its two directories, its bounds and the operator's git host
(``host.py``, tasks T072), nothing else: never the deployment's configuration file, the operator's
app or a credential. Every bound starts from a
bounded default; ``0`` does not mean unlimited, and a value that is not a positive integer is a
configuration error that stops the proxy, so that no session ever pushes without its bounds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .host import GITHUB_COM, GitHost, GitHostError, host_from_env

KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB

#: The control socket's volume: only Core's API and the proxy mount it (research D53).
DEFAULT_CONTROL_DIR = "/run/coding-git-control"
#: The sessions' sockets: the proxy writes them, the sandbox service mounts them read-only.
DEFAULT_RUN_DIR = "/run/coding-git"

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"", "0", "false", "no", "off"})


class GitConfigError(ValueError):
    """A setting that is not valid; the text names the setting, never its value."""


@dataclass(frozen=True)
class GitBounds:
    requests_per_minute: int = 120
    max_connections: int = 4
    bytes_in: int = 2 * GIB
    push_bytes: int = 64 * MIB
    pushes: int = 60
    request_seconds: int = 300


DEFAULT_BOUNDS = GitBounds()

#: Each bound and the setting that changes it.
BOUND_SETTINGS = (
    ("requests_per_minute", "CODING_GIT_REQUESTS_PER_MINUTE"),
    ("max_connections", "CODING_GIT_MAX_CONNECTIONS"),
    ("bytes_in", "CODING_GIT_BYTES_IN"),
    ("push_bytes", "CODING_GIT_PUSH_BYTES"),
    ("pushes", "CODING_GIT_PUSHES_PER_SESSION"),
    ("request_seconds", "CODING_GIT_REQUEST_SECONDS"),
)


@dataclass(frozen=True)
class GitProxySettings:
    enabled: bool = False
    control_dir: str = DEFAULT_CONTROL_DIR
    run_dir: str = DEFAULT_RUN_DIR
    bounds: GitBounds = DEFAULT_BOUNDS
    #: The operator's git host; a server's CA is read by ``__main__`` while it is root.
    host: GitHost = GITHUB_COM


def switch_from_env(environ: Mapping[str, str]) -> bool:
    """``CODING_GIT_ENABLED``: off unless it says true."""
    value = (environ.get("CODING_GIT_ENABLED") or "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise GitConfigError("CODING_GIT_ENABLED must be true or false.")


def positive(name: str, raw: str | None, default: int) -> int:
    if raw is None or not raw.strip():
        return default
    value = raw.strip()
    if not value.isdecimal() or int(value) <= 0:
        raise GitConfigError(f"{name} must be a positive integer.")
    return int(value)


def _directory(environ: Mapping[str, str], name: str, default: str) -> str:
    value = (environ.get(name) or "").strip() or default
    if not value.startswith("/"):
        raise GitConfigError(f"{name} must be an absolute path.")
    return value.rstrip("/") or "/"


def control_dir_from_env(environ: Mapping[str, str]) -> str:
    """Where the control socket is, as the proxy and Core's API read it."""
    return _directory(environ, "CODING_GIT_CONTROL_DIR", DEFAULT_CONTROL_DIR)


def run_dir_from_env(environ: Mapping[str, str]) -> str:
    """Where the sessions' sockets are, as the proxy and the sandbox service read it."""
    return _directory(environ, "CODING_GIT_RUN_DIR", DEFAULT_RUN_DIR)


def bounds_from_env(environ: Mapping[str, str]) -> GitBounds:
    return GitBounds(
        **{
            field: positive(name, environ.get(name), getattr(DEFAULT_BOUNDS, field))
            for field, name in BOUND_SETTINGS
        }
    )


def proxy_settings_from_env(environ: Mapping[str, str]) -> GitProxySettings:
    """Raises ``GitConfigError``; its text names the setting, never a value."""
    try:
        host = host_from_env(environ)
    except GitHostError as error:
        raise GitConfigError(str(error)) from None
    settings = GitProxySettings(
        enabled=switch_from_env(environ),
        control_dir=control_dir_from_env(environ),
        run_dir=run_dir_from_env(environ),
        bounds=bounds_from_env(environ),
        host=host,
    )
    if settings.control_dir == settings.run_dir:
        raise GitConfigError(
            "CODING_GIT_CONTROL_DIR and CODING_GIT_RUN_DIR must be two directories."
        )
    return settings
