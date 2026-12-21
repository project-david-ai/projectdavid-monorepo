"""``python -m src.api.entities_api.agentegress``: the agent egress plane (spec 017).

It starts as root in a container of its own, reads its settings, puts its network rules in place
in its own namespace (``outbound/wall.py``: no private, shared, link-local, multicast or reserved
address, with an exception for exactly the networks that the operator listed for private MCP
origins), checks that they refuse, gives its two volumes to the unprivileged user, gives up every
privilege and only then serves, on two Unix sockets only (contracts/agent-egress.md, section 2).
A setting or a rule that is not right stops it with a fixed message before it serves, and then no
connection of Core's that a tenant or a model directs leaves the platform (it fails closed).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import signal
import sys

from src.api.entities_api.outbound.wall import (
    MAX_EXCEPTIONS,
    REFUSED_NETWORKS,
    UNPRIVILEGED,
    WallError,
    drop_privileges,
    exception_networks,
    install,
    verify,
)

from .plane import AgentEgressPlane
from .settings import PlaneConfigError, PlaneSettings, plane_settings_from_env

log = logging.getLogger("agent.egress")

TEXT_EXCEPTIONS = (
    "PROJECT_DAVID_MCP_PRIVATE_ORIGINS lists a network that the plane's rules cannot let "
    "through: a network that a rule refuses must lie inside the private and shared ranges, "
    f"and there may be at most {MAX_EXCEPTIONS} of them."
)
TEXT_OWN = (
    "PROJECT_DAVID_MCP_PRIVATE_ORIGINS lists a network that holds one of the plane's own "
    "addresses (its loopback or its own network)."
)
TEXT_ADDRESSES = "The plane cannot read its own addresses."


def wall_exceptions(settings: PlaneSettings) -> tuple[str, ...]:
    """The operator's MCP networks that the rules must let through: those that a refusing rule
    covers. A listed network that no rule covers (a public one) needs no exception."""
    refusing = [ipaddress.ip_network(network) for network in REFUSED_NETWORKS]
    needed = tuple(
        str(network)
        for network in settings.mcp_networks()
        if any(
            network.version == rule.version and network.overlaps(rule)  # type: ignore[arg-type]
            for rule in refusing
        )
    )
    try:
        return exception_networks(needed)
    except WallError:
        raise PlaneConfigError(TEXT_EXCEPTIONS) from None


def own_addresses(
    fib_trie: str = "/proc/net/fib_trie", if_inet6: str = "/proc/net/if_inet6"
) -> tuple[str, ...]:
    """Every address of this network namespace, loopback included: IPv4 from the kernel's
    routing trie (its local host entries), IPv6 from its interfaces' addresses."""
    found: list[str] = []
    with open(fib_trie, encoding="ascii") as handle:
        leaf = None
        for line in handle:
            text = line.strip()
            if text.startswith("|--"):
                leaf = text[3:].strip()
            elif text.startswith("/32 host LOCAL") and leaf and leaf not in found:
                found.append(leaf)
    try:
        with open(if_inet6, encoding="ascii") as handle:
            for line in handle:
                fields = line.split()
                if fields and len(fields[0]) == 32:
                    address = str(ipaddress.IPv6Address(int(fields[0], 16)))
                    if address not in found:
                        found.append(address)
    except FileNotFoundError:
        pass  # a kernel without IPv6 has no IPv6 address
    return tuple(found)


def refuse_own_addresses(settings: PlaneSettings, addresses: tuple[str, ...]) -> None:
    """A listed network that holds the plane's own address would open its loopback or its
    own network to an MCP origin's tunnels: the plane does not start (research D7)."""
    for network in settings.mcp_networks():
        for value in addresses:
            address = ipaddress.ip_address(value)
            if address.version == network.version and address in network:
                raise PlaneConfigError(TEXT_OWN)


def prepare_dir(path: str, user: int, group: int) -> None:
    """A volume of one of the plane's sockets belongs to the plane's user, who sets its mode
    once it is that user: root here needs only CHOWN, not FOWNER."""
    os.makedirs(path, mode=0o755, exist_ok=True)
    info = os.stat(path)
    if (info.st_uid, info.st_gid) != (user, group):
        os.chown(path, user, group)


async def _wait_for_stop() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stop.set)
    await stop.wait()


async def serve(settings: PlaneSettings) -> None:
    plane = AgentEgressPlane(settings)
    await plane.start()
    log.info("The agent egress plane is ready.")
    try:
        await _wait_for_stop()
    finally:
        await plane.stop()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    try:
        settings = plane_settings_from_env(os.environ)
    except PlaneConfigError as error:
        log.error("The agent egress plane does not start: %s", error)
        return 2
    if os.geteuid() != 0:
        log.error(
            "The agent egress plane does not start: it must start as root to put its "
            "network rules in place, and then gives root up."
        )
        return 2
    try:
        exceptions = wall_exceptions(settings)
        addresses: tuple[str, ...] = ()
        if settings.mcp_origins:
            try:
                addresses = own_addresses()
            except OSError:
                raise PlaneConfigError(TEXT_ADDRESSES) from None
            refuse_own_addresses(settings, addresses)
        install(exceptions=exceptions)
        verify(exceptions=exceptions, own=addresses)
        prepare_dir(settings.run_dir, *UNPRIVILEGED)
        prepare_dir(settings.search_dir, *UNPRIVILEGED)
        drop_privileges(*UNPRIVILEGED)
    except (PlaneConfigError, WallError, OSError) as error:
        log.error("The agent egress plane does not start: %s", error)
        return 2
    log.info(
        "The agent egress plane's rules in place, with %d exception(s) for the operator's "
        "private MCP networks.",
        len(exceptions),
    )
    asyncio.run(serve(settings))
    return 0


if __name__ == "__main__":
    sys.exit(main())
