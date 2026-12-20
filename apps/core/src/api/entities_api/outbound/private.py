"""The operator's private origins for coding sessions (spec 016, tasks T058; principle VI).

Principle VI lets an operator name, for one exact origin, the private networks where its addresses
may lie, as it does for MCP servers. A coding session reaches such an origin because the operator
listed it here, never because its owner named the host: Core puts each origin's host on the
session's list as an entry of the operator's and marks it, and the egress proxy resolves a host
that Core marked and that its own setting lists with that origin's networks, and every other host
with the public check alone (INV-COD-15).

An origin is ``https://<exact host name>`` (port 443, no path); its networks must lie inside the
private and shared ranges, so no entry can open loopback, link-local (the cloud's metadata
service), multicast, reserved or public addresses, and the proxy's own rules (``wall.py``) make an
exception for exactly those networks.

Standard library only: Core's API and the egress proxy both read the setting, each by its name.
A setting that is not valid names itself in the error, never its value.
"""

from __future__ import annotations

import ipaddress
import json
from dataclasses import dataclass
from typing import Optional, Union
from urllib.parse import urlsplit

from .hosts import exact_name

IPNetwork = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]

SETTING = "CODING_EGRESS_PRIVATE_ORIGINS"
#: Where an origin's networks may lie: the private ranges and the shared one (RFC 1918,
#: RFC 6598 and the unique local IPv6 addresses of RFC 4193).
PRIVATE_RANGES: tuple[IPNetwork, ...] = tuple(
    ipaddress.ip_network(network)
    for network in (
        "10.0.0.0/8",
        "100.64.0.0/10",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "fc00::/7",
    )
)
#: The most origins, and the most networks in all: the proxy writes one rule for each network.
MAX_ORIGINS = 64
MAX_NETWORKS = 64
#: The most networks that one origin may list.
MAX_NETWORKS_PER_ORIGIN = 16

TEXT_SHAPE = f"{SETTING} must be a JSON object that maps origins to lists of networks."
TEXT_ORIGIN = f"{SETTING} holds an origin that is not https:// and an exact host name."
TEXT_NETWORK = (
    f"{SETTING} holds a network outside the private and shared address ranges."
)
TEXT_COUNT = f"{SETTING} holds too many origins or networks."


class PrivateOriginsError(ValueError):
    """The setting is not valid. Its text names the setting, never a value."""


@dataclass(frozen=True)
class PrivateOrigins:
    """Each private origin's host with its networks, as the operator listed them."""

    origins: tuple[tuple[str, tuple[IPNetwork, ...]], ...] = ()

    @property
    def hosts(self) -> frozenset[str]:
        return frozenset(host for host, _networks in self.origins)

    def networks_of(self, host: object) -> tuple[IPNetwork, ...]:
        """The networks of the origin whose host is ``host``; none for any other name."""
        for listed, networks in self.origins:
            if listed == host:
                return networks
        return ()

    def networks(self) -> tuple[str, ...]:
        """Every network of every origin, once, in a fixed order (the proxy's exceptions)."""
        found: list[IPNetwork] = []
        for _host, networks in self.origins:
            for network in networks:
                if network not in found:
                    found.append(network)
        found.sort(key=lambda network: (network.version, network))
        return tuple(str(network) for network in found)

    def __bool__(self) -> bool:
        return bool(self.origins)


def _host(origin: object) -> str:
    """The exact host name of ``https://<host>`` (``:443`` and one ``/`` allowed), or raise."""
    if not isinstance(origin, str) or not origin.isprintable():
        raise PrivateOriginsError(TEXT_ORIGIN)
    try:
        parsed = urlsplit(origin)
        port = parsed.port
    except ValueError:
        raise PrivateOriginsError(TEXT_ORIGIN) from None
    host = parsed.hostname or ""
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or port not in (None, 443)
        or parsed.netloc.lower() not in (host, f"{host}:443")
        or not exact_name(host)
    ):
        raise PrivateOriginsError(TEXT_ORIGIN)
    return host


def _network(value: object) -> IPNetwork:
    if not isinstance(value, str):
        raise PrivateOriginsError(TEXT_NETWORK)
    try:
        network = ipaddress.ip_network(value, strict=True)
    except ValueError:
        raise PrivateOriginsError(TEXT_NETWORK) from None
    if not any(
        network.version == allowed.version and network.subnet_of(allowed)  # type: ignore[arg-type]
        for allowed in PRIVATE_RANGES
    ):
        raise PrivateOriginsError(TEXT_NETWORK)
    return network


def parse_private_origins(raw: str | None) -> PrivateOrigins:
    """The setting's value (a JSON object, or nothing), checked; raises ``PrivateOriginsError``.

    ``{"https://pypi.internal.example": ["10.20.0.0/24"]}``: each key an exact HTTPS origin,
    each value a list of networks inside the private and shared ranges.
    """
    value = (raw or "").strip()
    if not value:
        return PrivateOrigins()
    try:
        loaded = json.loads(value)
    except ValueError:
        raise PrivateOriginsError(TEXT_SHAPE) from None
    if not isinstance(loaded, dict):
        raise PrivateOriginsError(TEXT_SHAPE)
    if len(loaded) > MAX_ORIGINS:
        raise PrivateOriginsError(TEXT_COUNT)
    origins: list[tuple[str, tuple[IPNetwork, ...]]] = []
    for origin, networks in loaded.items():
        host = _host(origin)
        if host in {listed for listed, _networks in origins}:
            raise PrivateOriginsError(TEXT_ORIGIN)
        if not isinstance(networks, list) or not networks:
            raise PrivateOriginsError(TEXT_SHAPE)
        if len(networks) > MAX_NETWORKS_PER_ORIGIN:
            raise PrivateOriginsError(TEXT_COUNT)
        checked: list[IPNetwork] = []
        for item in networks:
            network = _network(item)
            if network not in checked:
                checked.append(network)
        origins.append((host, tuple(checked)))
    origins.sort()
    parsed = PrivateOrigins(tuple(origins))
    if len(parsed.networks()) > MAX_NETWORKS:
        raise PrivateOriginsError(TEXT_COUNT)
    return parsed


def origin_host(origin: object) -> Optional[str]:
    """The exact host name of an origin as this setting reads one, or None. The git host's
    setting (``gitproxy/host.py``, tasks T072) reads its origin the same way."""
    try:
        return _host(origin)
    except PrivateOriginsError:
        return None


def private_network(value: object) -> Optional[IPNetwork]:
    """A network inside the private and shared ranges as this setting reads one, or None."""
    try:
        return _network(value)
    except PrivateOriginsError:
        return None
