"""Network credentials of coding sessions (spec 016 tasks T047; contracts/network-credentials.md).

An owner stores a secret for one exact host (a private registry, a private repository's host);
the egress proxy adds it to the requests that a session of the owner's Run makes to that host,
after each request has left the session, so that the session itself never holds it (like Claude
Code's network secrets, research O13, D90). The credential is one request header: ``Authorization``
with a bearer token, ``Authorization`` with basic credentials, or a header of the owner's naming.

Pure functions, standard library only. Core checks what an owner stores and what it hands to the
proxy with them, and the proxy checks the same again before it adds anything (INV-COD-29,
INV-COD-30): a value that HTTP/1.1 could not carry would make a client library print it in an
error, and a header name of the proxy's own would let a credential change a request's framing.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from src.api.entities_api.outbound.hosts import exact_name

BEARER = "bearer"
BASIC = "basic"
HEADER = "header"
KINDS = (BEARER, BASIC, HEADER)

#: What a credential's value may hold: visible ASCII, single spaces between its parts, at most
#: this many characters. No control character, so no header can end inside it.
MAX_VALUE = 4096
MAX_USERNAME = 256
MAX_HEADER_NAME = 64
#: The longest whole header value that Core hands the proxy: the basic form of the longest
#: username and secret (base64 of ``username:secret`` after ``Basic ``).
MAX_WIRE = 6 + 4 * ((MAX_USERNAME + 1 + MAX_VALUE + 2) // 3)
#: The most credentials of one session (the declaration's own bound, too) and the most that the
#: operator may allow one owner to store.
MAX_DECLARED = 8
MAX_STORED = 50

_VALUE = re.compile(r"[\x21-\x7e]+(?: [\x21-\x7e]+)*")
_USERNAME = re.compile(r"[\x21-\x39\x3b-\x7e]+(?: [\x21-\x39\x3b-\x7e]+)*")
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]*")

#: Header names that a credential may not use: the ones that frame, route or tunnel a request,
#: the proxy's own, the guest's cookies and the ones that make a request conditional or partial.
#: ``Authorization`` is allowed: a header credential may carry a scheme of its own.
REFUSED_NAMES = frozenset(
    {
        "host",
        "connection",
        "keep-alive",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "content-length",
        "expect",
        "cookie",
        "set-cookie",
        "range",
        "accept-encoding",
        "via",
        "forwarded",
    }
)
REFUSED_PREFIXES = ("proxy-", "if-", "sec-")


def header_name_valid(name: object) -> bool:
    """A header name that a credential may use (see ``REFUSED_NAMES``)."""
    if not isinstance(name, str) or not 1 <= len(name) <= MAX_HEADER_NAME:
        return False
    if _NAME.fullmatch(name) is None:
        return False
    lowered = name.lower()
    return lowered not in REFUSED_NAMES and not lowered.startswith(REFUSED_PREFIXES)


def value_valid(value: object, limit: int = MAX_VALUE) -> bool:
    """A secret or a header value: visible ASCII with single inner spaces, 1 to ``limit``."""
    return (
        isinstance(value, str)
        and 1 <= len(value) <= limit
        and _VALUE.fullmatch(value) is not None
    )


def username_valid(value: object) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= MAX_USERNAME
        and _USERNAME.fullmatch(value) is not None
    )


def fields_valid(kind: object, username: object, header: object, value: object) -> bool:
    """What an owner may store: a bearer token (``value``), basic credentials (``username`` and
    ``value``) or a header (``header`` and ``value``), and no field that the kind does not use.
    """
    if kind not in KINDS or not value_valid(value):
        return False
    if kind == BEARER:
        return username is None and header is None
    if kind == BASIC:
        return username_valid(username) and header is None
    return username is None and header_name_valid(header)


def wire(
    kind: str, username: Optional[str], header: Optional[str], value: str
) -> tuple[str, str]:
    """The header that the proxy adds: its lower-case name and its whole value. ``fields_valid``
    must hold."""
    if kind == BEARER:
        return "authorization", "Bearer " + value
    if kind == BASIC:
        pair = f"{username}:{value}".encode("ascii")
        return "authorization", "Basic " + base64.b64encode(pair).decode("ascii")
    assert header is not None
    return header.lower(), value


@dataclass(frozen=True)
class SessionCredential:
    """One header for the requests to one host, as the proxy holds it for a session. The value
    never shows in a representation, a log line or an error."""

    host: str
    name: str
    value: str = field(repr=False)


_WIRE_KEYS = frozenset({"host", "header", "value"})


def session_credential(entry: Any) -> Optional[SessionCredential]:
    """A credential as Core hands it to the proxy (``{"host", "header", "value"}``), or None
    when anything about it is not valid. The value is the header's whole value (``Bearer ...``,
    ``Basic ...`` or the owner's)."""
    if not isinstance(entry, Mapping) or set(entry) != _WIRE_KEYS:
        return None
    host, name, value = entry["host"], entry["header"], entry["value"]
    if not exact_name(host) or not header_name_valid(name):
        return None
    # A bearer or basic header's value is longer than the secret it holds.
    if not value_valid(value, MAX_WIRE):
        return None
    return SessionCredential(host, name.lower(), value)


def wire_entry(
    host: str, kind: str, username: Optional[str], header: Optional[str], value: str
) -> dict[str, str]:
    """What Core sends the proxy for one stored credential."""
    name, full = wire(kind, username, header, value)
    return {"host": host, "header": name, "value": full}
