"""Shared outbound address validation: public web reads, operator-controlled MCP, and the
operator's private origins of coding sessions (spec 016)."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import socket
from urllib.parse import urlsplit


class OutboundPolicyError(RuntimeError):
    """A destination could not be safely authorized."""


class OutboundBoundReached(OutboundPolicyError):
    """A bound of the egress plane was reached (spec 017): nothing was judged of the
    destination."""


#: What a model is told of a bound: nothing of the address, or of whose bound it was.
BOUND_TEXT = (
    "The platform's limit on outbound connections was reached. Try again later."
)


class DestinationUnresolved(OutboundPolicyError):
    """The name did not resolve: no address was found, so none was refused."""


def public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if (
        address == ipaddress.ip_address("168.63.129.16")
        or not address.is_global
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or address.is_loopback
        or address.is_link_local
    ):
        return False
    if isinstance(address, ipaddress.IPv6Address):
        # Exclude transition mechanisms and scoped addresses. Restrict IPv6 to
        # ordinary global unicast; IPv4-embedded destinations are not needed.
        if (
            address.scope_id
            or address.ipv4_mapped
            or address.sixtofour
            or address.teredo
        ):
            return False
        if (
            address not in ipaddress.IPv6Network("2000::/3")
            or address in ipaddress.IPv6Network("2001::/23")
            or address in ipaddress.IPv6Network("3fff::/20")
        ):
            return False
    elif address in ipaddress.IPv4Network(
        "192.0.0.0/24"
    ) or address in ipaddress.IPv4Network("192.88.99.0/24"):
        return False
    return True


async def resolve_addresses(host: str, port: int) -> list[str]:
    records = await asyncio.get_running_loop().getaddrinfo(
        host,
        port,
        family=socket.AF_UNSPEC,
        type=socket.SOCK_STREAM,
        proto=socket.IPPROTO_TCP,
    )
    return list(dict.fromkeys(record[4][0] for record in records))


def origin(value: str) -> tuple[str, str, int]:
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in value)
            or "%" in parsed.hostname
        ):
            raise ValueError
        port = parsed.port
        if port is not None and not 1 <= port <= 65535:
            raise ValueError
        return (
            parsed.scheme,
            parsed.hostname.lower(),
            port or (443 if parsed.scheme == "https" else 80),
        )
    except ValueError:
        raise OutboundPolicyError("Invalid outbound endpoint") from None


#: One of the operator's private MCP origins, with the networks listed for it.
OperatorOrigin = tuple[
    tuple[str, str, int], tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]
]


def operator_origins(raw: str | None = None) -> tuple[OperatorOrigin, ...]:
    """The operator's private MCP origins, each with the networks listed for it, in the
    setting's order; never a tenant setting. ``raw`` is the setting's value, read from the
    environment when it is not given (Core's API, and the agent egress plane once at start).
    """
    if raw is None:
        raw = os.environ.get("PROJECT_DAVID_MCP_PRIVATE_ORIGINS", "{}")
    try:
        listed = json.loads(raw)
        if not isinstance(listed, dict):
            raise ValueError
        found = []
        for key, values in listed.items():
            parsed = urlsplit(key)
            if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
                raise ValueError
            configured = origin(key)
            if (
                not isinstance(values, list)
                or not values
                or not all(isinstance(v, str) for v in values)
            ):
                raise ValueError
            networks = tuple(ipaddress.ip_network(v, strict=True) for v in values)
            if any(n.prefixlen == 0 for n in networks):
                raise ValueError
            found.append((configured, networks))
        return tuple(found)
    except (ValueError, TypeError, OutboundPolicyError):
        raise OutboundPolicyError("Invalid operator MCP network policy") from None


def _operator_networks(
    target: tuple[str, str, int],
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """Exact origin -> explicitly permitted CIDRs; never a tenant setting."""
    matches: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = ()
    for configured, networks in operator_origins():
        if configured == target:
            matches = networks
    return matches


def wire_host(host: str) -> str:
    """An origin's host as the agent egress plane's tunnel head names it (spec 017): ASCII,
    with a name that is not ASCII in its IDNA form, and an IPv6 address in brackets."""
    try:
        host.encode("ascii")
        ascii_host = host
    except UnicodeEncodeError:
        try:
            ascii_host = host.encode("idna").decode("ascii")
        except UnicodeError:
            raise OutboundPolicyError("Invalid outbound endpoint") from None
    return f"[{ascii_host}]" if ":" in ascii_host else ascii_host


def wire_origin(target: tuple[str, str, int]) -> str:
    """``scheme://host:port`` of an origin as ``origin`` normalised it, in its wire form."""
    scheme, host, port = target
    return f"{scheme}://{wire_host(host)}:{port}"


def operator_address(
    value: str,
    networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...],
) -> bool:
    """An address inside one of the networks that the operator listed for an exact origin.

    Whatever the networks hold, never a link-local, multicast or unspecified address, the cloud
    host's wire server, or a scoped, IPv4-mapped or IPv4-embedded IPv6 form.
    """
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if address.is_multicast or address.is_unspecified or address.is_link_local:
        return False
    if address == ipaddress.ip_address("168.63.129.16"):
        return False
    if isinstance(address, ipaddress.IPv6Address) and (
        address.scope_id or address.ipv4_mapped or address.sixtofour or address.teredo
    ):
        return False
    return any(address in network for network in networks)


async def resolve_public_destination(target: tuple[str, str, int]) -> str:
    """Resolve a model-chosen origin and pin one address; every answer must be public.

    Web reads have no operator allow-list: loopback, private, link-local and cloud
    metadata addresses are refused whatever the host name, and one non-public answer
    refuses the whole destination, so a mixed DNS answer cannot launder an internal one.
    """
    _scheme, host, port = target
    try:
        addresses = await resolve_addresses(host, port)
    except OSError:
        raise DestinationUnresolved("Destination resolution failed") from None
    if not addresses or not all(public_address(address) for address in addresses):
        raise OutboundPolicyError("Destination is not permitted")
    return next((address for address in addresses if ":" not in address), addresses[0])


async def resolve_mcp_destination(target: tuple[str, str, int]) -> str:
    scheme, host, port = target
    networks = _operator_networks(target)
    if scheme != "https" and not networks:
        raise OutboundPolicyError("Public MCP endpoints must use HTTPS")
    try:
        addresses = await resolve_addresses(host, port)
    except OSError:
        raise OutboundPolicyError("MCP destination resolution failed") from None

    def permitted(value: str) -> bool:
        if not networks:
            return public_address(value)
        return operator_address(value, networks)

    if not addresses or not all(permitted(address) for address in addresses):
        raise OutboundPolicyError("MCP destination is not permitted")
    return next((address for address in addresses if ":" not in address), addresses[0])


async def resolve_operator_destination(
    target: tuple[str, str, int],
    networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...],
) -> str:
    """Resolve an origin that the operator listed with its networks, and pin one address.

    The allow-list of this policy for a coding session's private origin (spec 016, T058): every
    answer must lie in the operator's networks for that exact origin, so one answer elsewhere,
    public or private, refuses the whole name. A name that does not resolve raises
    ``DestinationUnresolved``, as for a public destination.
    """
    _scheme, host, port = target
    try:
        addresses = await resolve_addresses(host, port)
    except OSError:
        raise DestinationUnresolved("Private destination resolution failed") from None
    if (
        not networks
        or not addresses
        or not all(operator_address(address, networks) for address in addresses)
    ):
        raise OutboundPolicyError("Private destination is not permitted")
    return next((address for address in addresses if ":" not in address), addresses[0])
