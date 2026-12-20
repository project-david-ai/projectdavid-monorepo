"""Principle VI's destinations for the outbound planes, and their upstream TLS (spec 017).

Each plane that resolves a name itself (the coding egress proxy, the git proxy, the agent egress
plane's search socket) does it here, through Core's own policy module, so the rule is one
implementation wherever it applies: every address of the name is public, or inside the networks
that the operator listed for that origin, and one checked address is pinned.
"""

from __future__ import annotations

import asyncio
import ssl

from .private import IPNetwork

#: Seconds for a name's resolution.
RESOLVE_SECONDS = 10


class Unresolved(Exception):
    """The name did not resolve, or not in time: no address was found, so none was refused.
    The host cannot be reached now, and the next request resolves the name again."""


async def public_destination(host: str) -> str:
    """Principle VI's policy: every address of the name is public; one is pinned. A lookup that
    fails or does not end in time raises ``Unresolved``."""
    from src.api.entities_api.services.outbound_network_policy import (
        DestinationUnresolved,
        resolve_public_destination,
    )

    try:
        return await asyncio.wait_for(
            resolve_public_destination(("https", host, 443)), RESOLVE_SECONDS
        )
    except (DestinationUnresolved, asyncio.TimeoutError):
        raise Unresolved(host) from None


async def private_destination(host: str, networks: tuple[IPNetwork, ...]) -> str:
    """Principle VI for an operator's private origin: every address of the name lies in the
    networks that the operator listed for it; one is pinned. A lookup that fails or does not end
    in time raises ``Unresolved``, as for any name."""
    from src.api.entities_api.services.outbound_network_policy import (
        DestinationUnresolved,
        resolve_operator_destination,
    )

    lookup = resolve_operator_destination(("https", host, 443), networks)
    try:
        return await asyncio.wait_for(lookup, RESOLVE_SECONDS)
    except (asyncio.TimeoutError, DestinationUnresolved):
        raise Unresolved(host) from None


def upstream_context(operator_ca: bytes = b"") -> ssl.SSLContext:
    """TLS to the allowed host, verified against public roots for the host's name; with
    ``operator_ca``, the context for the operator's private origins, which trusts the operator's
    own CA certificates as well."""
    import certifi

    context = ssl.create_default_context(cafile=certifi.where())
    if operator_ca:
        context.load_verify_locations(cadata=operator_ca.decode("ascii"))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_alpn_protocols(["http/1.1"])
    return context
