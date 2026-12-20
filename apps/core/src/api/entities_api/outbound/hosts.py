"""Host names of a coding session's allow-list (spec 016, contracts/egress-and-abuse.md).

Pure functions, standard library only. Core checks an Assistant's declaration with them and
computes a session's list from them at admission; the egress proxy matches the host of every
tunnel against that list before the name is resolved (INV-COD-15).

An entry is an exact host name: lower case, at least one dot, labels of letters, digits and
hyphens, no wildcard, no IP literal, no port, no user information and no trailing dot. Only the
operator may write a ``*.`` entry, which covers every name under it but not the name itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

#: The operator's default list (contracts/egress-and-abuse.md, section 5; accepted on
#: 2026-12-17, M4): package registries and git hosts, exact names only. Left out on purpose:
#: names on which anyone can create a site or a bucket and read its access logs.
DEFAULT_HOSTS: tuple[str, ...] = (
    # Python
    "pypi.org",
    "files.pythonhosted.org",
    # JavaScript
    "registry.npmjs.org",
    "registry.yarnpkg.com",
    # Rust
    "crates.io",
    "index.crates.io",
    "static.crates.io",
    # Go
    "proxy.golang.org",
    "sum.golang.org",
    # Java
    "repo.maven.apache.org",
    "repo1.maven.org",
    # Ruby
    "rubygems.org",
    "index.rubygems.org",
    # Git hosts
    "github.com",
    "codeload.github.com",
    "raw.githubusercontent.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "gitlab.com",
    "bitbucket.org",
)

MAX_NAME_LENGTH = 253
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
WILDCARD = "*."


def exact_name(value: object) -> bool:
    """An exact host name of the allow-list (never an IP literal, a port or a wildcard)."""
    if not isinstance(value, str) or not 3 <= len(value) <= MAX_NAME_LENGTH:
        return False
    labels = value.split(".")
    if len(labels) < 2:
        return False
    if not all(_LABEL.fullmatch(label) for label in labels):
        return False
    # A numeric last label is an IP literal (``10.0.0.1``, ``0x7f.1``) or no name at all.
    return not labels[-1].isdigit()


def operator_entry(value: object) -> bool:
    """An entry of the operator's lists: an exact name, or ``*.`` before an exact name."""
    if isinstance(value, str) and value.startswith(WILDCARD):
        return exact_name(value[len(WILDCARD) :])
    return exact_name(value)


class HostListError(ValueError):
    """A list of hosts that is not valid. Its text names the setting, never a value."""


def parse_entries(raw: str, setting: str) -> tuple[str, ...]:
    """The entries of a comma or space separated setting, each checked, in their order."""
    entries: list[str] = []
    for item in re.split(r"[\s,]+", raw.strip()):
        if not item:
            continue
        if not operator_entry(item):
            raise HostListError(f"{setting} holds an entry that is not a host name.")
        if item not in entries:
            entries.append(item)
    return tuple(entries)


@dataclass(frozen=True)
class HostList:
    """Exact names, and the suffixes of the operator's ``*.`` entries (``.example.org``)."""

    names: frozenset[str] = frozenset()
    suffixes: tuple[str, ...] = ()

    @classmethod
    def of(cls, entries: Iterable[str]) -> "HostList":
        names: set[str] = set()
        suffixes: list[str] = []
        for entry in entries:
            if entry.startswith(WILDCARD):
                suffix = entry[1:]
                if suffix not in suffixes:
                    suffixes.append(suffix)
            else:
                names.add(entry)
        return cls(frozenset(names), tuple(suffixes))

    def __contains__(self, host: object) -> bool:
        if not isinstance(host, str):
            return False
        return host in self.names or any(
            host.endswith(suffix) for suffix in self.suffixes
        )

    def entries(self) -> list[str]:
        """Every entry, sorted: exact names, then the ``*.`` entries."""
        return sorted(self.names) + sorted("*" + suffix for suffix in self.suffixes)

    def without(self, denied: "HostList") -> "HostList":
        """This list less the names that ``denied`` covers. A ``*.`` entry of this list stays
        unless ``denied`` holds the same entry: the proxy checks each name against the
        session's list only, so a denied name under a kept wildcard is left out by the
        operator writing the deny list with the same wildcard."""
        return HostList(
            frozenset(name for name in self.names if name not in denied),
            tuple(suffix for suffix in self.suffixes if suffix not in denied.suffixes),
        )

    def __bool__(self) -> bool:
        return bool(self.names or self.suffixes)
