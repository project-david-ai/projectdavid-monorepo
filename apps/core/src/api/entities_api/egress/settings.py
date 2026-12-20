"""The egress proxy's own settings (spec 016, contracts/egress-and-abuse.md, section 4).

Every bound starts from a bounded default; ``0`` does not mean unlimited, and a value that is not
a positive integer is a configuration error that stops the proxy, so that no session ever gets a
network without its bounds.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Mapping

from src.api.entities_api.outbound.private import (
    PrivateOrigins,
    PrivateOriginsError,
    parse_private_origins,
)

from .cache import MAX_CACHE_MB
from .policy import EgressConfigError, switch_from_env

KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB

#: Where the proxy keeps its sockets: a volume that only the proxy and the sandbox mount.
DEFAULT_RUN_DIR = "/run/coding-egress"
#: Where the proxy keeps Core's control socket: a volume that only the proxy and Core's API
#: mount, never the sandbox (tasks T059).
DEFAULT_CONTROL_DIR = "/run/coding-egress-control"
#: Where the proxy keeps the deployment's egress CA, which it creates on its first start with
#: network on: a volume that only the proxy mounts. Guests get the certificate, never the key.
DEFAULT_CA_DIR = "/var/lib/coding-egress-ca"
DEFAULT_CA_CERT_FILE = DEFAULT_CA_DIR + "/ca.pem"
DEFAULT_CA_KEY_FILE = DEFAULT_CA_DIR + "/ca.key"


@dataclass(frozen=True)
class EgressBounds:
    requests_per_minute: int = 600
    max_connections: int = 16
    bytes_in: int = 2 * GIB
    bytes_out: int = 64 * MIB
    request_seconds: int = 300


@dataclass(frozen=True)
class ProxySettings:
    enabled: bool = False
    run_dir: str = DEFAULT_RUN_DIR
    control_dir: str = DEFAULT_CONTROL_DIR
    ca_cert_file: str = DEFAULT_CA_CERT_FILE
    ca_key_file: str = DEFAULT_CA_KEY_FILE
    bounds: EgressBounds = EgressBounds()
    #: The operator's private origins (tasks T058), and the file of the operator's own CA
    #: certificates that their hosts' certificates may also come from, read once at start.
    private: PrivateOrigins = PrivateOrigins()
    private_ca_file: str = ""
    #: The size, in bytes, of the cache of anonymous downloads (tasks T083); 0 is off.
    cache_bytes: int = 0

    @property
    def creates_ca(self) -> bool:
        """The proxy creates the CA only at its own default paths; an operator's own CA files
        must exist."""
        return (self.ca_cert_file, self.ca_key_file) == (
            DEFAULT_CA_CERT_FILE,
            DEFAULT_CA_KEY_FILE,
        )


DEFAULT_BOUNDS = EgressBounds()


def _positive(name: str, raw: str | None, default: int) -> int:
    if raw is None or not raw.strip():
        return default
    value = raw.strip()
    if not value.isdecimal() or int(value) <= 0:
        raise EgressConfigError(f"{name} must be a positive integer.")
    return int(value)


def _megabytes(name: str, raw: str | None, maximum: int) -> int:
    """A size in whole megabytes from none to ``maximum``; none when it is not set."""
    value = (raw or "").strip()
    if not value:
        return 0
    if not value.isdecimal() or len(value) > 6 or int(value) > maximum:
        raise EgressConfigError(f"{name} must be a whole number from 0 to {maximum}.")
    return int(value)


def _absolute(name: str, raw: str | None, default: str) -> str:
    value = (raw or "").strip()
    if not value:
        return default
    if not value.startswith("/"):
        raise EgressConfigError(f"{name} must be an absolute path.")
    return value


def run_dir_from_env(environ: Mapping[str, str]) -> str:
    """The directory of the proxy's sockets, as the proxy and the sandbox service read it."""
    value = (environ.get("CODING_EGRESS_RUN_DIR") or "").strip() or DEFAULT_RUN_DIR
    if not value.startswith("/"):
        raise EgressConfigError("CODING_EGRESS_RUN_DIR must be an absolute path.")
    return value.rstrip("/") or "/"


def control_dir_from_env(environ: Mapping[str, str]) -> str:
    """The directory of Core's control socket, as the proxy and Core's API read it."""
    value = (environ.get("CODING_EGRESS_CONTROL_DIR") or "").strip()
    value = value or DEFAULT_CONTROL_DIR
    if not value.startswith("/"):
        raise EgressConfigError("CODING_EGRESS_CONTROL_DIR must be an absolute path.")
    return value.rstrip("/") or "/"


def _within(path: str, directory: str) -> bool:
    return path == directory or path.startswith(directory.rstrip("/") + "/")


def proxy_settings_from_env(environ: Mapping[str, str]) -> ProxySettings:
    """Raises ``EgressConfigError``; its text names the setting, never a value."""
    enabled = switch_from_env(environ)
    run_dir, control_dir = run_dir_from_env(environ), control_dir_from_env(environ)
    if _within(control_dir, run_dir) or _within(run_dir, control_dir):
        # The sandbox mounts the run directory: Core's control socket may never be in it.
        raise EgressConfigError(
            "CODING_EGRESS_CONTROL_DIR and CODING_EGRESS_RUN_DIR must be two directories, "
            "neither inside the other."
        )
    settings = ProxySettings(
        enabled=enabled,
        run_dir=run_dir,
        control_dir=control_dir,
        ca_cert_file=_absolute(
            "CODING_EGRESS_CA_CERT_FILE",
            environ.get("CODING_EGRESS_CA_CERT_FILE"),
            DEFAULT_CA_CERT_FILE,
        ),
        ca_key_file=_absolute(
            "CODING_EGRESS_CA_KEY_FILE",
            environ.get("CODING_EGRESS_CA_KEY_FILE"),
            DEFAULT_CA_KEY_FILE,
        ),
        bounds=EgressBounds(
            requests_per_minute=_positive(
                "CODING_EGRESS_REQUESTS_PER_MINUTE",
                environ.get("CODING_EGRESS_REQUESTS_PER_MINUTE"),
                DEFAULT_BOUNDS.requests_per_minute,
            ),
            max_connections=_positive(
                "CODING_EGRESS_MAX_CONNECTIONS",
                environ.get("CODING_EGRESS_MAX_CONNECTIONS"),
                DEFAULT_BOUNDS.max_connections,
            ),
            bytes_in=_positive(
                "CODING_EGRESS_BYTES_IN",
                environ.get("CODING_EGRESS_BYTES_IN"),
                DEFAULT_BOUNDS.bytes_in,
            ),
            bytes_out=_positive(
                "CODING_EGRESS_BYTES_OUT",
                environ.get("CODING_EGRESS_BYTES_OUT"),
                DEFAULT_BOUNDS.bytes_out,
            ),
            request_seconds=_positive(
                "CODING_EGRESS_REQUEST_SECONDS",
                environ.get("CODING_EGRESS_REQUEST_SECONDS"),
                DEFAULT_BOUNDS.request_seconds,
            ),
        ),
    )
    try:
        private = parse_private_origins(environ.get("CODING_EGRESS_PRIVATE_ORIGINS"))
    except PrivateOriginsError as error:
        raise EgressConfigError(str(error)) from None
    private_ca_file = _absolute(
        "CODING_EGRESS_PRIVATE_CA_FILE",
        environ.get("CODING_EGRESS_PRIVATE_CA_FILE"),
        "",
    )
    cache_mb = _megabytes(
        "CODING_EGRESS_CACHE_MB", environ.get("CODING_EGRESS_CACHE_MB"), MAX_CACHE_MB
    )
    settings = replace(
        settings,
        private=private,
        private_ca_file=private_ca_file,
        cache_bytes=cache_mb * MIB,
    )
    if (settings.ca_cert_file == DEFAULT_CA_CERT_FILE) != (
        settings.ca_key_file == DEFAULT_CA_KEY_FILE
    ):
        raise EgressConfigError(
            "CODING_EGRESS_CA_CERT_FILE and CODING_EGRESS_CA_KEY_FILE are given together or "
            "not at all."
        )
    return settings
