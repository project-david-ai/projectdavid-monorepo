"""Go's module mirror and checksum database in a coding session (spec 016,
contracts/egress-and-abuse.md, section 3, step 4b; INV-COD-60).

Both answer for modules that live on other hosts. For one that they do not hold yet they ask the
host that the module's name begins with, whoever wants it, and that host is chosen by whoever writes
the request. A session chooses among the hosts of its list and no others (INV-COD-15), so the proxy
asks both only for what they hold already:

- the mirror at its own address for that, ``/cached-only`` (https://proxy.golang.org), wherever the
  guest's ``go`` asked, and only in the form of the module proxy protocol
  (https://go.dev/ref/mod#goproxy-protocol). A module that it does not hold gets a 404, and ``go``
  then asks the module's own host, if that is on the list;
- the checksum database for its tree, and for a module's sums only when the mirror gave that very
  version to this session, or when the module's host is on the session's list.

The mirror also passes the checksum database on, and ``go`` asks for that first. It is told that there
is none, by the 404 that the protocol has for it, and asks the database itself.

Pure decisions, standard library only.
"""

from __future__ import annotations

import re
from typing import Container, Optional

MIRROR = "proxy.golang.org"
CHECKSUMS = "sum.golang.org"
HOSTS = frozenset({MIRROR, CHECKSUMS})
#: The mirror's address for what it holds.
CACHED_ONLY = "/cached-only"
#: Where the mirror passes a checksum database on, by the database's name
#: (https://go.dev/ref/mod#checksum-database).
PASSED_ON = "/sumdb/"
#: The longest name of a module with its version.
MAX_NAME = 512

# A module's name as the protocol writes it: a host name, then elements; a capital letter is an
# exclamation mark and the small one. Nothing is percent-encoded.
_ELEMENT = r"(?:[a-z0-9_~-]|![a-z])(?:\.?(?:[a-z0-9_~-]|![a-z]))*"
_MODULE = rf"[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/{_ELEMENT})*"
_VERSION = r"(?:[A-Za-z0-9._~+-]|![a-z])+"
_ASKED = re.compile(
    rf"/(?P<module>{_MODULE})/"
    rf"(?:@latest|@v/list|@v/(?P<version>{_VERSION})\.(?:info|mod|zip))"
)
_SUMS = re.compile(rf"/lookup/(?P<module>{_MODULE})@(?P<version>{_VERSION})")
#: What the database shows of its tree: the newest head, and pieces of it by their number.
_TREE = re.compile(
    r"/latest|/supported"
    r"|/tile/[0-9]{1,2}/(?:[0-9]{1,2}|data)/(?:x[0-9]{3}/){0,6}[0-9]{3}(?:\.p/[0-9]{1,3})?"
)


def held_only(path: str) -> str:
    """The mirror's address for what it holds, of a ``path`` that asks for a module anywhere."""
    if path.startswith(CACHED_ONLY + "/"):
        return path
    return CACHED_ONLY + path


def asks_for_sums(host: str, form: str) -> bool:
    """Whether a request asks the mirror for a checksum database."""
    return host == MIRROR and form.startswith(CACHED_ONLY + PASSED_ON)


def _asked(form: str) -> Optional[re.Match[str]]:
    if len(form) > MAX_NAME + len(CACHED_ONLY):
        return None
    if not form.startswith(CACHED_ONLY + "/"):
        return None
    return _ASKED.fullmatch(form[len(CACHED_ONLY) :])


def module_version(host: str, form: str) -> Optional[str]:
    """The module and version, ``<module>@<version>``, that a request to the mirror asks for; None
    for a list of versions, for the newest one and for every other host."""
    match = _asked(form) if host == MIRROR else None
    if match is None or match["version"] is None:
        return None
    return f"{match['module']}@{match['version']}"


def within(host: str, form: str, hosts: Container[str], held: Container[str]) -> bool:
    """Whether a request to ``host`` with the path and query ``form`` asks for nothing that the host
    would fetch from another one. ``hosts`` is the session's list, and ``held`` the modules with
    their versions that the mirror has given the session. Every other host fetches for nobody.
    """
    if host == MIRROR:
        return _asked(form) is not None
    if host != CHECKSUMS:
        return True
    if _TREE.fullmatch(form):
        return True
    match = _SUMS.fullmatch(form) if len(form) <= MAX_NAME else None
    if match is None:
        return False
    if f"{match['module']}@{match['version']}" in held:
        return True
    return match["module"].partition("/")[0] in hosts
