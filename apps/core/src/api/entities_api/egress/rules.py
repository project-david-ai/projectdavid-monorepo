"""What the egress proxy forwards (spec 016, contracts/egress-and-abuse.md, sections 3 and 7).

Pure decisions, standard library only: each takes what the guest sent and the session's list,
and answers ``None`` (go on) or the code of the refusal. The proxy applies them in this order
and refuses at the first code (INV-COD-15, INV-COD-16):

1. the tunnel: ``<host>:443`` where ``<host>`` is a name on the session's list, checked before
   anything is resolved; never an IP literal, another port or plain HTTP (``tunnel_refusal``);
2. inside the tunnel: the request's ``Host`` is the tunnel's name, and nothing asks for an
   upgrade or a tunnel inside the tunnel (``request_refusal``);
3. downloads only: ``GET`` and ``HEAD``, and ``POST`` only for a git fetch negotiation;
4. no credential: ``Authorization`` and ``Proxy-Authorization`` are refused.

The bounds, the address policy (principle VI) and the upstream's certificate are checked by the
proxy after these (``proxy.py``).
"""

from __future__ import annotations

from typing import Iterable, Optional
from urllib.parse import urlsplit

from src.api.entities_api.outbound.hosts import HostList, exact_name

#: A refusal's code (the log line's outcome) -> its status and its fixed text (section 7).
NOT_LISTED = "not_listed"
NOT_PERMITTED = "not_permitted"
NOT_DOWNLOAD = "not_download"
CREDENTIAL = "credential"
NOT_ALLOWED = "not_allowed"
TOO_MANY = "too_many"
BUDGET = "budget"
UNREACHABLE = "unreachable"

ANSWERS: dict[str, tuple[int, str]] = {
    NOT_LISTED: (403, "This host is not on the coding session's allow-list."),
    NOT_PERMITTED: (403, "This destination is not permitted."),
    NOT_DOWNLOAD: (403, "Only downloads are allowed from a coding session."),
    CREDENTIAL: (403, "Credentials cannot be sent from a coding session."),
    NOT_ALLOWED: (403, "This request is not allowed from a coding session."),
    TOO_MANY: (429, "Too many requests from this coding session; wait and retry."),
    BUDGET: (403, "The coding session's network budget is spent."),
    UNREACHABLE: (502, "The host could not be reached from the coding session."),
}

#: The words of each refusal in the fact line of a ``terminal`` result (coding-tools.md, 3).
REASONS: dict[str, str] = {
    NOT_LISTED: "not on the allow-list",
    NOT_PERMITTED: "destination not permitted",
    NOT_DOWNLOAD: "not a download",
    CREDENTIAL: "credential refused",
    NOT_ALLOWED: "request not allowed",
    TOO_MANY: "too many requests",
    BUDGET: "network budget spent",
}

PORT = 443
#: The largest body of a git fetch negotiation (``POST .../git-upload-pack``).
MAX_POST_BYTES = 1024 * 1024
GIT_FETCH = "/git-upload-pack"
GIT_PUSH = "git-receive-pack"
CREDENTIAL_HEADERS = frozenset({"authorization", "proxy-authorization"})


def split_target(target: str) -> tuple[str, Optional[int]]:
    """``host:port`` of a CONNECT, lower-cased; the port is None when it is missing or bad."""
    host, separator, port = target.rpartition(":")
    if not separator:
        return target.lower(), None
    if not port.isdecimal() or len(port) > 5:
        return host.lower(), None
    return host.lower(), int(port)


def target_host(method: str, target: str) -> str:
    """The host that a guest's first request names: a tunnel's, or an absolute URL's (plain
    HTTP, which is refused); never a path or a query. Empty when there is none."""
    if method == "CONNECT":
        return split_target(target)[0]
    try:
        return (urlsplit(target).hostname or "").lower()
    except ValueError:
        return ""


def tunnel_refusal(method: str, target: str, hosts: HostList) -> Optional[str]:
    """Step 1: the tunnel's host and port, before any name is resolved."""
    if method != "CONNECT":
        # Plain HTTP (an absolute URL to the proxy) is never forwarded.
        return NOT_LISTED
    host, port = split_target(target)
    if port != PORT or not exact_name(host) or host not in hosts:
        return NOT_LISTED
    return None


def _host_of(value: str) -> str:
    host, _separator, port = value.strip().lower().rpartition(":")
    if _separator and port == str(PORT):
        return host
    return value.strip().lower()


def request_refusal(
    method: str,
    target: str,
    headers: Iterable[tuple[str, str]],
    tunnel_host: str,
    *,
    has_body: bool,
) -> Optional[str]:
    """Steps 2 to 4 for one request inside the tunnel to ``tunnel_host``.

    ``headers`` are (lower-case name, value) pairs; ``has_body`` is whether the request
    declares a body (a ``Content-Length`` above zero or a ``Transfer-Encoding``).
    """
    named = [(name.lower(), value) for name, value in headers]
    hosts = [value for name, value in named if name == "host"]
    # 2. The tunnel's name only (no domain fronting), and nothing that changes the protocol.
    if len(hosts) != 1 or _host_of(hosts[0]) != tunnel_host:
        return NOT_ALLOWED
    if method == "CONNECT" or any(name == "upgrade" for name, _ in named):
        return NOT_ALLOWED
    if any(
        name == "connection"
        and "upgrade" in [token.strip().lower() for token in value.split(",")]
        for name, value in named
    ):
        return NOT_ALLOWED
    path, _question, query = target.partition("?")
    if not path.startswith("/"):
        # The absolute form names its own authority: it must be the tunnel's.
        prefix = f"https://{tunnel_host}"
        lowered = path.lower()
        if lowered == prefix or lowered == prefix + f":{PORT}":
            path = "/"
        elif lowered.startswith(prefix + "/") or lowered.startswith(
            prefix + f":{PORT}/"
        ):
            path = path[path.index("/", len("https://")) :]
        else:
            return NOT_ALLOWED
    # 3. Downloads only: no push, no other method, no other body.
    if path.endswith("/" + GIT_PUSH) or GIT_PUSH in query.lower():
        return NOT_DOWNLOAD
    if method in ("GET", "HEAD"):
        if has_body:
            return NOT_DOWNLOAD
    elif method != "POST" or not path.endswith(GIT_FETCH):
        return NOT_DOWNLOAD
    # 4. No credential from the guest.
    if any(name in CREDENTIAL_HEADERS for name, _ in named):
        return CREDENTIAL
    return None


def fact_line(
    refusals: Iterable[tuple[str, str, int]],
    total: Optional[int] = None,
    limit: int = 5,
) -> tuple[str, list[str]]:
    """``[network: 2 requests refused: example.org (not on the allow-list)]``: what the model
    reads after a call during which the proxy refused requests, and the hosts it names (at
    most ``limit``). ``total`` counts refusals that the list no longer holds."""
    counted: dict[tuple[str, str], int] = {}
    for host, code, count in refusals:
        if code not in REASONS or not isinstance(count, int) or count <= 0:
            continue
        counted[(host, code)] = counted.get((host, code), 0) + count
    if not counted:
        return "", []
    listed = sum(counted.values())
    total = max(total or 0, listed)
    shown = sorted(counted.items(), key=lambda item: (-item[1], item[0]))[:limit]
    parts = ", ".join(f"{host} ({REASONS[code]})" for (host, code), _ in shown)
    if len(counted) > limit or total > listed:
        parts += ", and others"
    noun = "request" if total == 1 else "requests"
    hosts = list(dict.fromkeys(host for (host, _code), _count in shown))
    return f"[network: {total} {noun} refused: {parts}]", hosts
