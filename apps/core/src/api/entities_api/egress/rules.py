"""What the egress proxy forwards (spec 016, contracts/egress-and-abuse.md, sections 3 and 7).

Pure decisions, standard library only: each takes what the guest sent, the session's list and the
repositories that the session's hosts offered it, and answers ``None`` (go on) or the code of the
refusal. The proxy applies them in this order and refuses at the first code (INV-COD-15,
INV-COD-16):

1. the tunnel: ``<host>:443`` where ``<host>`` is a name on the session's list, checked before
   anything is resolved; never an IP literal, another port or plain HTTP (``tunnel_refusal``);
2. inside the tunnel: the request's ``Host`` is the tunnel's name, and nothing asks for an
   upgrade or a tunnel inside the tunnel (``request_refusal``);
3. downloads only: ``GET`` and ``HEAD`` without a body, and git's fetch, the one request that
   sends something: a negotiation (``negotiation``) with a repository whose host has just offered
   it to this session (``discovery``, ``offers``);
4. no credential, in a header or in the query. Of the other headers only those that a download
   uses go upstream (``upstream_headers``), whatever the guest sent. 4b. A host that hands on
   what it is asked learns which download it is and nothing beside it (INV-COD-60): every host is
   told the client by a name of a fixed list, without a version, and a range as one plain range; a
   host that publishes records of its downloads gets no range, no query (``less_query``) and the
   address in one spelling (``as_sent``); and Go's module services are asked only for what they
   hold (``go_modules.py``).

The bounds, the address policy (principle VI) and the upstream's certificate are checked by the
proxy after these (``proxy.py``).
"""

from __future__ import annotations

import re
import zlib
from typing import Container, Iterable, Optional
from urllib.parse import unquote, unquote_plus, urlsplit

from src.api.entities_api.outbound.hosts import HostList, exact_name

from . import go_modules

#: A refusal's code (the log line's outcome) -> its status and its fixed text (section 7).
NOT_LISTED = "not_listed"
NOT_PERMITTED = "not_permitted"
NOT_DOWNLOAD = "not_download"
CREDENTIAL = "credential"
NOT_ALLOWED = "not_allowed"
RELAYED = "relayed"
NOT_PASSED_ON = "not_passed_on"
TOO_MANY = "too_many"
BUDGET = "budget"
UNREACHABLE = "unreachable"

ANSWERS: dict[str, tuple[int, str]] = {
    NOT_LISTED: (403, "This host is not on the coding session's allow-list."),
    NOT_PERMITTED: (403, "This destination is not permitted."),
    NOT_DOWNLOAD: (403, "Only downloads are allowed from a coding session."),
    CREDENTIAL: (403, "Credentials cannot be sent from a coding session."),
    NOT_ALLOWED: (403, "This request is not allowed from a coding session."),
    RELAYED: (403, "This host is asked by a coding session only for what it holds."),
    # No refusal: the answer that sends ``go`` to the checksum database itself.
    NOT_PASSED_ON: (404, "Ask the checksum database itself, under its own name."),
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
    RELAYED: "asked for more than it holds",
    TOO_MANY: "too many requests",
    BUDGET: "network budget spent",
}

PORT = 443

# -- git's fetch over HTTP: ``GET <repository>/info/refs?service=git-upload-pack`` asks what the
# repository has, and ``POST <repository>/git-upload-pack`` says what the client wants and has --
GIT_FETCH = "git-upload-pack"
GIT_PUSH = "git-receive-pack"
DISCOVERY = "/info/refs"
ADVERTISEMENT_TYPE = f"application/x-{GIT_FETCH}-advertisement"
NEGOTIATION_TYPE = f"application/x-{GIT_FETCH}-request"
#: The largest body of a negotiation as it is sent, the most bytes that it unpacks to when it is
#: compressed, and the most lines that it has.
MAX_POST_BYTES = 1024 * 1024
MAX_UNPACKED = 4 * MAX_POST_BYTES
MAX_LINES = 65_536
#: The longest path of a repository.
MAX_REPOSITORY = 1024
#: A repository's path as every host reads it alike: nothing encoded but a space and letters
#: outside ASCII, no parameter and no fragment. ``.`` and ``..`` are refused beside it.
_REPOSITORY = re.compile(
    r"(?:/(?:[A-Za-z0-9._~!$&'()*+,=:@-]|%20|%[89A-Fa-f][0-9A-Fa-f])+)+"
)
_LINE_LENGTH = re.compile(rb"[0-9A-Fa-f]{4}")
_FIRST_LINES = (b"want ", b"command=")

# -- the guest's headers --------------------------------------------------------------------------

#: The headers that a download uses, and the only ones of the guest's that go upstream. ``Host``
#: is the tunnel's name and the framing is the proxy's own.
DOWNLOAD_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "accept-language",
        "cache-control",
        "cargo-protocol",
        "git-protocol",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-range",
        "if-unmodified-since",
        "pragma",
        "range",
        "user-agent",
    }
)
#: What describes a body: only a git fetch has one.
BODY_HEADERS = frozenset({"content-encoding", "content-type"})
#: Headers and query fields that carry a credential, as git hosts and registries name them: a
#: request with one is refused, so that whoever sent it reads why. A credential under another
#: name goes nowhere either: its header is none of the above.
CREDENTIAL_HEADERS = frozenset(
    {
        "authorization",
        "deploy-token",
        "job-token",
        "private-token",
        "proxy-authorization",
        "x-access-token",
        "x-api-key",
        "x-auth-token",
    }
)
_CREDENTIAL_FIELD = re.compile(
    r"(?:^|[&;])\s*(?:access_token|job_token|private_token)\s*(?:$|[&;=\[])",
    re.IGNORECASE,
)
#: A client's name at the head of a ``User-Agent``.
_CLIENT = re.compile(r"[A-Za-z][A-Za-z0-9._-]{0,31}(?![A-Za-z0-9._-])")
#: The clients that a host is told of, each as it writes its name. Some hosts answer one client in
#: another way than the next, none by its version, so none goes upstream (INV-COD-60).
CLIENTS = (
    "Apache-HttpClient",
    "Apache-Maven",
    "Composer",
    "Deno",
    "Go-http-client",
    "GoCommand",
    "Gradle",
    "JGit",
    "Java",
    "Java-http-client",
    "Python-urllib",
    "Ruby",
    "RubyGems",
    "Wget",
    "aria2",
    "axios",
    "bun",
    "bundler",
    "cargo",
    "conda",
    "coursier",
    "curl",
    "git",
    "go-getter",
    "got",
    "mamba",
    "node",
    "node-fetch",
    "npm",
    "nuget",
    "pdm",
    "pip",
    "pipenv",
    "pnpm",
    "poetry",
    "python-httpx",
    "python-requests",
    "rustup",
    "undici",
    "uv",
    "yarn",
)
_CLIENTS = {name.lower(): name for name in CLIENTS}
#: git hosts tell git by ``git/``, so it is the one client that is named with a number, always the
#: same one.
GIT_CLIENT = "git/2"
#: Every other client.
OTHER_CLIENT = "coding-session"

# -- hosts that hand on what they are asked (INV-COD-60) ------------------------------------------

#: The hosts of the default list that publish records of their downloads. A session tells them which
#: file it asks for, and nothing beside it.
OPEN_RECORDS = frozenset({"files.pythonhosted.org", "pypi.org"})
#: A character of a path that is written as its number, and the characters that need not be: an
#: address with one of these so written is the same address (RFC 3986, section 6.2.2.2).
_ENCODED = re.compile(r"%([0-9A-Fa-f]{2})")
_PLAIN = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
#: One range of bytes, as a client writes it.
_RANGE = re.compile(r"\s*bytes\s*=\s*([0-9]{0,15})\s*-\s*([0-9]{0,15})\s*", re.I)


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


def _repository(path: str, service: str) -> Optional[str]:
    """The repository of ``<repository><service>``; None for any other path, and for one that is
    not written as every host reads it."""
    if not path.endswith(service):
        return None
    repository = path[: -len(service)]
    if len(repository) > MAX_REPOSITORY or not _REPOSITORY.fullmatch(repository):
        return None
    if any(part in (".", "..") for part in repository.split("/")):
        return None
    return repository


def discovery(method: str, target: str) -> Optional[str]:
    """The path of the repository that a git client asks about before it fetches from it, or None
    for every other request. ``target`` is the origin form."""
    path, _question, query = target.partition("?")
    if method != "GET" or query != f"service={GIT_FETCH}":
        return None
    return _repository(path, DISCOVERY)


def offers(status: int, headers: Iterable[tuple[str, str]]) -> bool:
    """Whether the answer to a discovery offers the fetch, as a git host answers it. A server that
    only has the repository's files answers with a plain list, and is read with ``GET`` alone.
    """
    types = [value for name, value in headers if name == "content-type"]
    return (
        status == 200
        and len(types) == 1
        and types[0].partition(";")[0].strip().lower() == ADVERTISEMENT_TYPE
    )


def _values(headers: Iterable[tuple[str, str]], wanted: str) -> list[str]:
    return [value.strip().lower() for name, value in headers if name == wanted]


def negotiation(headers: Iterable[tuple[str, str]], body: bytes) -> bool:
    """Whether the body of a ``POST`` is a git fetch negotiation: whole lines of git's framing
    (four hexadecimal digits that count the line, or a marker), the first of which says what the
    client wants (protocol versions 0 and 1) or names a command (version 2). The lone marker
    ``0000`` is git's own question whether it may send a long one. git compresses what is longer
    than a kilobyte, so a compressed body is read unpacked, and goes on as it came."""
    if "gzip" in _values(headers, "content-encoding"):
        unpacking = zlib.decompressobj(wbits=31)
        try:
            body = unpacking.decompress(body, MAX_UNPACKED)
        except zlib.error:
            return False
        if not unpacking.eof or unpacking.unused_data:
            return False
    if body == b"0000":
        return True
    if not body.startswith(_FIRST_LINES, 4):
        return False
    offset = 0
    for _ in range(MAX_LINES):
        if offset == len(body):
            return True
        digits = body[offset : offset + 4]
        if not _LINE_LENGTH.fullmatch(digits):
            return False
        length = int(digits, 16)
        if length == 3:  # neither a line nor one of git's markers
            return False
        # A line counts its own four digits; the markers 0, 1 and 2 are four digits alone. Behind
        # a line that was cut no other one begins, and the body has not ended either.
        offset += max(length, 4)
    return False


def client_name(user_agent: str) -> str:
    """All that goes upstream of a ``User-Agent``: the client's name when it is one of ``CLIENTS``,
    in the client's own spelling, and one name for every other client. No version, nothing about the
    machine, and nothing that the guest could have made up."""
    match = _CLIENT.match(user_agent.strip())
    name = _CLIENTS.get(match.group().lower(), "") if match is not None else ""
    if name == "git":
        return GIT_CLIENT
    return name or OTHER_CLIENT


def one_range(value: str) -> Optional[str]:
    """A ``Range`` of one range of bytes in its one spelling. None for anything else: a host may
    answer a request for a range with the whole file (RFC 9110, section 14.2), so a request goes on
    without it."""
    match = _RANGE.fullmatch(value)
    if match is None:
        return None
    first, last = (int(number) if number else None for number in match.groups())
    if first is None:
        return f"bytes=-{last}" if last else None
    if last is None:
        return f"bytes={first}-"
    return f"bytes={first}-{last}" if first <= last else None


def one_spelling(path: str) -> str:
    """A path in the one spelling that RFC 3986 calls its normal form (section 6.2.2): no plain
    character written as its number, and the numbers in capital letters."""

    def spelled(match: re.Match[str]) -> str:
        character = chr(int(match[1], 16))
        return character if character in _PLAIN else match[0].upper()

    return _ENCODED.sub(spelled, path)


def as_sent(tunnel_host: str, form: str) -> str:
    """The path and the query as ``tunnel_host`` is sent them, and as every later step reads them.

    One file has many addresses that differ in their spelling alone. A host that publishes records
    of its downloads is sent one of them. Go's module mirror is asked at its address for what it
    holds."""
    path, question, query = form.partition("?")
    if tunnel_host in OPEN_RECORDS:
        path = one_spelling(path)
    if tunnel_host == go_modules.MIRROR:
        path = go_modules.held_only(path)
    return path + question + query


def upstream_headers(
    headers: Iterable[tuple[str, str]],
    dropped: Container[str],
    *,
    fetch: bool,
    tunnel_host: str = "",
) -> list[tuple[str, str]]:
    """What goes upstream of the guest's headers: those that a download uses, with what describes
    the body of a ``fetch``, less the ones that the request's ``Connection`` names (``dropped``).
    The client's name and a range are written anew, each once at most, and a host that publishes
    records of its downloads gets no range (INV-COD-60)."""
    allowed = DOWNLOAD_HEADERS | BODY_HEADERS if fetch else DOWNLOAD_HEADERS
    forwarded: list[tuple[str, str]] = []
    rewritten: set[str] = set()
    for name, value in headers:
        if name not in allowed or name in dropped or name in rewritten:
            continue
        kept: Optional[str] = value
        if name == "user-agent":
            rewritten.add(name)
            kept = client_name(value)
        elif name == "range":
            rewritten.add(name)
            kept = None if tunnel_host in OPEN_RECORDS else one_range(value)
        if kept is not None:
            forwarded.append((name, kept))
    return forwarded


def less_query(tunnel_host: str, form: str) -> str:
    """What goes out of a ``form`` that the rules let through: a host that publishes records of its
    downloads gets no query, which none of its files needs (INV-COD-60)."""
    return form.partition("?")[0] if tunnel_host in OPEN_RECORDS else form


def withheld(tunnel_host: str) -> frozenset[str]:
    """The headers of ``tunnel_host``'s answers that the guest is not shown: one that is sent no
    range is not said to answer one, and a client then takes the whole file."""
    return frozenset({"accept-ranges"} if tunnel_host in OPEN_RECORDS else ())


def origin_form(target: str, tunnel_host: str) -> Optional[str]:
    """The path and the query of a request's ``target``, or None when it is not the tunnel's.

    The rules read this form and the proxy sends it, so nothing goes out that was not checked. The
    absolute form names its own authority, which must be the tunnel's and ends before the path or,
    without one, before the query.
    """
    if target.startswith("/"):
        return target
    authority = f"https://{tunnel_host}"
    for prefix in (f"{authority}:{PORT}", authority):
        rest = target[len(prefix) :]
        if target.lower().startswith(prefix) and rest[:1] in ("", "/", "?"):
            return rest if rest.startswith("/") else f"/{rest}"
    return None


def request_refusal(
    method: str,
    form: Optional[str],
    headers: Iterable[tuple[str, str]],
    tunnel_host: str,
    *,
    has_body: bool,
    offered: Container[str] = (),
) -> Optional[str]:
    """Steps 2 to 4 for one request inside the tunnel to ``tunnel_host``.

    ``form`` is its target as it is sent (``origin_form``);
    ``headers`` are (lower-case name, value) pairs; ``has_body`` is whether the request
    declares a body (a ``Content-Length`` above zero or a ``Transfer-Encoding``); ``offered`` are
    the repositories, host and path, that their hosts offered to this session. The body of a
    ``POST`` is checked once it is read (``negotiation``).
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
    if form is None:
        return NOT_ALLOWED
    path, question, query = form.partition("?")
    # 3. Downloads only: no push, no other method, and no body but a git fetch's.
    if unquote(path).endswith("/" + GIT_PUSH) or GIT_PUSH in unquote(query).lower():
        return NOT_DOWNLOAD
    if method == "POST":
        repository = _repository(path, "/" + GIT_FETCH)
        if (
            repository is None
            or question
            or _values(named, "content-type") != [NEGOTIATION_TYPE]
            or _values(named, "content-encoding") not in ([], ["gzip"])
            or tunnel_host + repository not in offered
        ):
            return NOT_DOWNLOAD
    elif method not in ("GET", "HEAD") or has_body:
        return NOT_DOWNLOAD
    # 4. No credential from the guest, in a header or in the query.
    if any(name in CREDENTIAL_HEADERS for name, _ in named):
        return CREDENTIAL
    if _CREDENTIAL_FIELD.search(unquote_plus(query)):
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
