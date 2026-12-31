"""A coding session's egress socket, opened by Core (spec 016 phase 2b, tasks T059).

The egress proxy opens a session's socket only on Core's control socket, in a volume that only
Core's API and the proxy mount (``CODING_EGRESS_CONTROL_DIR``). Core asks for it after the
admission's transaction, never under the Run's row lock, with the host list of the admission's
EgressPolicy and keyed by the attempt: the proxy keeps the attempt's socket while the list is
the same and replaces it when the list changes. The admission's answer names the socket, and the
sandbox service mounts that socket's directory alone into the session. The sandbox service reads
a socket's refusals and closes it with its session; it can never open one, so a process that
escaped into its container cannot choose the hosts (contracts/egress-and-abuse.md, section 2).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import socket
import time
from typing import Any, Callable, Mapping, Optional

log = logging.getLogger(__name__)

DEFAULT_CONTROL_DIR = "/run/coding-egress-control"
CONTROL_SOCKET = "control.sock"
CONTROL_SECONDS = 10
CONTROL_LIMIT = 64 * 1024
SOCKET_NAME = re.compile(r"[0-9a-f]{32}")

#: A credential's removal is asked of the proxy this many times at most, each try waiting this
#: long for an answer and pausing as listed before the next: the proxy answers in moments, so a
#: try that gets no answer is a proxy that is restarting or busy, and the removal is worth
#: another (INV-COD-29). The whole takes about as long as one control request was given before
#: (``CONTROL_SECONDS``): 10.2 seconds at the most.
FORGET_TRIES = 3
FORGET_TRY_SECONDS = 3
FORGET_PAUSES = (0.2, 1.0)
TEXT_FORGET_FAILED = (
    "The egress proxy could not be told to drop a credential; the removal is on record and is "
    "repeated until the proxy confirms it."
)
_sleep = time.sleep

#: The EgressPolicy without network, and with network that the proxy could not give.
NONE = "none"
UNAVAILABLE = "unavailable"


def control_dir(environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """The directory of the proxy's control socket for Core, or None when its setting is not an
    absolute path (then no session has network: it fails closed)."""
    environ = os.environ if environ is None else environ
    value = (environ.get("CODING_EGRESS_CONTROL_DIR") or "").strip()
    value = value or DEFAULT_CONTROL_DIR
    if not value.startswith("/"):
        log.error(
            "Network for coding sessions is off: CODING_EGRESS_CONTROL_DIR must be an "
            "absolute path."
        )
        return None
    return value.rstrip("/") or "/"


def _part(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def run_prefix(run_id: str) -> str:
    return _part(run_id) + ":"


def attempt_key(run_id: str, attempt_id: str) -> str:
    """The proxy's key of an attempt's socket: one socket per key."""
    return run_prefix(run_id) + _part(attempt_id)


def owner_hash(owner_id: str) -> str:
    """The owner as the proxy knows it and logs it: never the id itself."""
    return hashlib.sha256(owner_id.encode("utf-8")).hexdigest()


class EgressControl:
    """One JSON line each way per request, on the socket that only the API and the proxy
    mount. ``ask`` answers None when the proxy cannot be reached or answers nonsense."""

    def __init__(self, directory: str):
        self.path = os.path.join(directory, CONTROL_SOCKET)

    def present(self) -> bool:
        return os.path.exists(self.path)

    def ask(
        self, request: Mapping[str, Any], timeout: float = CONTROL_SECONDS
    ) -> Optional[dict[str, Any]]:
        data = b""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(timeout)
                conn.connect(self.path)
                conn.sendall(
                    (json.dumps(dict(request), separators=(",", ":")) + "\n").encode()
                )
                while not data.endswith(b"\n"):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                    if len(data) > CONTROL_LIMIT:
                        return None
            answer = json.loads(data)
        except (OSError, ValueError):
            return None
        return answer if isinstance(answer, dict) else None


def _control(environ: Optional[Mapping[str, str]] = None) -> Optional[EgressControl]:
    directory = control_dir(environ)
    return EgressControl(directory) if directory is not None else None


def session_egress(
    policy: Mapping[str, Any],
    *,
    owner_id: str,
    run_id: str,
    attempt_id: str,
    environ: Optional[Mapping[str, str]] = None,
    credentials: Optional[Callable[[str, list[str]], list[dict[str, str]]]] = None,
) -> dict[str, Any]:
    """After the admission's transaction: the EgressPolicy that the sandbox service gets, with
    the attempt's socket opened, kept or closed to match it.

    ``{"network": "none"}`` closes the attempt's socket, if it has one. ``allowlist`` comes
    back with the name of the attempt's socket for exactly the policy's hosts, or as
    ``{"network": "unavailable"}`` when the proxy cannot give one: the session then opens
    without network and says so, and nothing is ever sent another way.

    A policy that names ``credentials`` (tasks T047) hands the proxy the owner's stored
    credentials for those hosts, which ``credentials(owner_id, hosts)`` reads: they go to the
    proxy on its control socket and nowhere else, so the answer to the sandbox service names
    no credential, nor a host that has one (INV-COD-29).
    """
    control = _control(environ)
    key = attempt_key(run_id, attempt_id)
    if not isinstance(policy, Mapping) or policy.get("network") != "allowlist":
        if control is not None and control.present():
            control.ask({"op": "close_key", "key": key})
        return {"network": NONE}
    hosts = policy.get("hosts")
    if control is None or not control.present():
        log.warning("A coding session asked for network; no egress proxy answers.")
        return {"network": UNAVAILABLE}
    request: dict[str, Any] = {
        "op": "open",
        "key": key,
        "owner": owner_hash(owner_id),
        "hosts": list(hosts) if isinstance(hosts, (list, tuple)) else hosts,
    }
    private = policy.get("private")
    if private:
        # The operator's private origins on the list (T058): the proxy resolves these, and
        # only these, with their networks.
        request["private"] = (
            list(private) if isinstance(private, (list, tuple)) else private
        )
    named = policy.get("credentials")
    if named and isinstance(named, (list, tuple)) and credentials is not None:
        # The owner's credentials for the hosts that the Run's snapshot names (T047): the
        # proxy adds each to the requests for its own host and to no other.
        request["credentials"] = credentials(owner_id, [str(host) for host in named])
    answer = control.ask(request)
    name = (answer or {}).get("session")
    if (
        answer is None
        or answer.get("ok") is not True
        or not isinstance(name, str)
        or not SOCKET_NAME.fullmatch(name)
    ):
        log.warning("The egress proxy did not open a coding session's socket.")
        return {"network": UNAVAILABLE}
    return {"network": "allowlist", "hosts": list(hosts), "socket": name}


def egress_enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    """Whether coding network egress is enabled in this deployment."""
    from src.api.entities_api.egress import policy as egress_policy

    return egress_policy.egress_config(environ).enabled


def control_present(environ: Optional[Mapping[str, str]] = None) -> bool:
    """Whether the egress proxy control socket exists."""
    control = _control(environ)
    return control is not None and control.present()


def forget_result(
    owner_hash_hex: str,
    host: Optional[str] = None,
    *,
    require_proxy_when_enabled: bool = False,
) -> tuple[bool, Optional[str]]:
    """Ask the proxy to drop ``owner_hash_hex``'s credential for ``host`` (or all hosts).

    Returns ``(ok, error_code)`` with fixed non-sensitive error codes. When the proxy socket
    is absent and ``require_proxy_when_enabled`` is True while egress is enabled, returns
    ``(False, "proxy_missing")`` so a durable revocation stays pending until the proxy returns.
    """
    if not owner_hash_hex:
        return True, None
    control = _control()
    if control is None or not control.present():
        if require_proxy_when_enabled and egress_enabled():
            return False, "proxy_missing"
        return True, None
    request: dict[str, Any] = {"op": "forget", "owner": owner_hash_hex}
    if host is not None:
        request["host"] = host
    refused = False
    for number in range(FORGET_TRIES):
        answer = control.ask(request, timeout=FORGET_TRY_SECONDS)
        if answer is not None:
            if answer.get("ok") is True:
                return True, None
            refused = True
            break
        if number < len(FORGET_PAUSES):
            _sleep(FORGET_PAUSES[number])
    log.warning(TEXT_FORGET_FAILED)
    return False, "proxy_refused" if refused else "proxy_unreachable"


def forget(owner_id: str, host: Optional[str] = None) -> bool:
    """The proxy drops the owner's credential for ``host`` (or every credential of the owner's)
    from the sessions that hold it, at once: a credential that its owner deleted, replaced or
    erased stops being added to requests without waiting for the next call (tasks T047).

    A try that gets no answer (the proxy is restarting or busy) is made again, ``FORGET_TRIES``
    times in all; an answer that refuses the request is final. True when the proxy dropped it
    or there is no proxy for a session to hold one; False, with one fixed log line that names
    no owner and no host, when the proxy could not be told (INV-COD-29).
    """
    if not owner_id:
        return True
    ok, _ = forget_result(owner_hash(owner_id), host, require_proxy_when_enabled=False)
    return ok


def close_attempt(run_id: str, attempt_id: Optional[str] = None) -> None:
    """The attempt (or the whole Run) ended: its egress sockets close with it."""
    control = _control()
    if not run_id or control is None or not control.present():
        return
    if attempt_id is None:
        control.ask({"op": "close_prefix", "prefix": run_prefix(run_id)})
    else:
        control.ask({"op": "close_key", "key": attempt_key(run_id, attempt_id)})
