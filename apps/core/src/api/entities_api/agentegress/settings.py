"""The agent egress plane's settings (spec 017, data-model.md).

Read once, at start. Every bound starts from a bounded default; ``0`` does not mean unlimited, and
a value that is not a positive integer stops the plane, as does a path that is not absolute or a
search host that is not an exact name. Each text names the setting, never its value.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Mapping, Union

from src.api.entities_api.outbound.hosts import exact_name
from src.api.entities_api.services.outbound_network_policy import (
    OutboundPolicyError,
    operator_origins,
    wire_origin,
)

KIB = 1024
MIB = 1024 * KIB

IPNetwork = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]

#: Core's socket: a volume that only Core's API and the plane mount.
DEFAULT_RUN_DIR = "/run/agent-egress"
#: SearxNG's socket: a volume that only the plane and SearxNG's relay mount.
DEFAULT_SEARCH_DIR = "/run/agent-egress-search"
CORE_SOCKET = "core.sock"
SEARCH_SOCKET = "search.sock"

#: The hosts that the engines of the shipped SearxNG settings reach (yahoo, bing images and
#: youtube, in the locale that Core asks for), read from the engine modules of the pinned
#: SearxNG image (2026.4.3-c980fa1ef). An engine that the operator turns on may need another:
#: AGENT_EGRESS_SEARCH_HOSTS replaces this list.
DEFAULT_SEARCH_HOSTS: tuple[str, ...] = (
    "search.yahoo.com",
    "www.bing.com",
    "www.youtube.com",
)
#: The most search hosts that the setting may list.
MAX_SEARCH_HOSTS = 256

#: The purposes of Core's tunnels.
PURPOSES = ("mcp", "web", "favicon")
#: SearxNG's tunnels have one purpose.
SEARCH = "search"


@dataclass(frozen=True)
class PlaneBounds:
    """Bounds on tunnels, checked before one opens (research D11)."""

    owner_tunnels: int = 32
    owner_tunnels_per_minute: int = 600
    run_tunnels: int = 16
    tunnels: int = 1024
    search_tunnels: int = 64


#: Each bound's setting.
BOUND_SETTINGS: dict[str, str] = {
    "owner_tunnels": "AGENT_EGRESS_OWNER_TUNNELS",
    "owner_tunnels_per_minute": "AGENT_EGRESS_OWNER_TUNNELS_PER_MINUTE",
    "run_tunnels": "AGENT_EGRESS_RUN_TUNNELS",
    "tunnels": "AGENT_EGRESS_TUNNELS",
    "search_tunnels": "AGENT_EGRESS_SEARCH_TUNNELS",
}

#: SearxNG's tunnels per minute, in all.
SEARCH_TUNNELS_PER_MINUTE = 600


@dataclass(frozen=True)
class TunnelLimits:
    """Bounds on one tunnel while it lasts: bytes each way, its life and its idle time."""

    bytes_in: int
    bytes_out: int
    lifetime: float
    idle: float


#: Per purpose (research D11). ``bytes_in`` is what the destination sends back.
TUNNEL_LIMITS: dict[str, TunnelLimits] = {
    "web": TunnelLimits(64 * MIB, 4 * MIB, 120.0, 30.0),
    "favicon": TunnelLimits(64 * MIB, 4 * MIB, 120.0, 30.0),
    "mcp": TunnelLimits(256 * MIB, 64 * MIB, 3600.0, 300.0),
    SEARCH: TunnelLimits(16 * MIB, 1 * MIB, 60.0, 30.0),
}


@dataclass(frozen=True)
class PlaneSettings:
    run_dir: str = DEFAULT_RUN_DIR
    search_dir: str = DEFAULT_SEARCH_DIR
    search_hosts: frozenset[str] = frozenset(DEFAULT_SEARCH_HOSTS)
    bounds: PlaneBounds = PlaneBounds()
    #: The operator's private MCP origins, by their wire form (``scheme://host:port``), each
    #: with the networks listed for it; the last entry of one origin wins, as in Core.
    mcp_origins: tuple[tuple[str, tuple[IPNetwork, ...]], ...] = ()

    def networks_of(self, origin: str) -> tuple[IPNetwork, ...]:
        """The networks that the operator listed for this exact origin; none for any other."""
        for listed, networks in self.mcp_origins:
            if listed == origin:
                return networks
        return ()

    def mcp_networks(self) -> tuple[IPNetwork, ...]:
        """Every listed network, once, in a fixed order."""
        found: list[IPNetwork] = []
        for _origin, networks in self.mcp_origins:
            for network in networks:
                if network not in found:
                    found.append(network)
        found.sort(key=lambda network: (network.version, network))
        return tuple(found)


class PlaneConfigError(ValueError):
    """A setting that is not valid. Its text names the setting, never a value."""


def _positive(name: str, raw: str | None, default: int) -> int:
    if raw is None or not raw.strip():
        return default
    value = raw.strip()
    if not value.isdecimal() or int(value) <= 0:
        raise PlaneConfigError(f"{name} must be a positive integer.")
    return int(value)


def _absolute(name: str, raw: str | None, default: str) -> str:
    value = (raw or "").strip() or default
    if not value.startswith("/"):
        raise PlaneConfigError(f"{name} must be an absolute path.")
    return value.rstrip("/") or "/"


def _within(path: str, directory: str) -> bool:
    return path == directory or path.startswith(directory.rstrip("/") + "/")


def search_hosts_from_env(raw: str | None) -> frozenset[str]:
    """Exact host names, comma or space separated; the default list when nothing is set."""
    value = (raw or "").strip()
    if not value:
        return frozenset(DEFAULT_SEARCH_HOSTS)
    hosts: set[str] = set()
    for item in value.replace(",", " ").split():
        if not exact_name(item):
            raise PlaneConfigError(
                "AGENT_EGRESS_SEARCH_HOSTS holds an entry that is not an exact host name."
            )
        hosts.add(item)
    if len(hosts) > MAX_SEARCH_HOSTS:
        raise PlaneConfigError("AGENT_EGRESS_SEARCH_HOSTS holds too many hosts.")
    return frozenset(hosts)


def mcp_origins_from_env(
    raw: str | None,
) -> tuple[tuple[str, tuple[IPNetwork, ...]], ...]:
    """The operator's private MCP origins, read with Core's own rules."""
    try:
        listed = operator_origins(raw if raw and raw.strip() else "{}")
        found: dict[str, tuple[IPNetwork, ...]] = {}
        for target, networks in listed:
            found.pop(wire_origin(target), None)
            found[wire_origin(target)] = networks  # the last entry wins, as in Core
    except OutboundPolicyError:
        raise PlaneConfigError(
            "PROJECT_DAVID_MCP_PRIVATE_ORIGINS is not a valid list of origins and networks."
        ) from None
    return tuple(found.items())


def plane_settings_from_env(environ: Mapping[str, str]) -> PlaneSettings:
    """Raises ``PlaneConfigError``; its text names the setting, never a value."""
    run_dir = _absolute(
        "AGENT_EGRESS_RUN_DIR", environ.get("AGENT_EGRESS_RUN_DIR"), DEFAULT_RUN_DIR
    )
    search_dir = _absolute(
        "AGENT_EGRESS_SEARCH_DIR",
        environ.get("AGENT_EGRESS_SEARCH_DIR"),
        DEFAULT_SEARCH_DIR,
    )
    if _within(run_dir, search_dir) or _within(search_dir, run_dir):
        # The relay mounts the search directory: Core's socket may never be in it.
        raise PlaneConfigError(
            "AGENT_EGRESS_RUN_DIR and AGENT_EGRESS_SEARCH_DIR must be two directories, "
            "neither inside the other."
        )
    defaults = PlaneBounds()
    bounds = PlaneBounds(
        **{
            field: _positive(setting, environ.get(setting), getattr(defaults, field))
            for field, setting in BOUND_SETTINGS.items()
        }
    )
    return PlaneSettings(
        run_dir=run_dir,
        search_dir=search_dir,
        search_hosts=search_hosts_from_env(environ.get("AGENT_EGRESS_SEARCH_HOSTS")),
        bounds=bounds,
        mcp_origins=mcp_origins_from_env(
            environ.get("PROJECT_DAVID_MCP_PRIVATE_ORIGINS")
        ),
    )
