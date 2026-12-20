"""A plane's second wall and its privileges (spec 016, contracts/egress-and-abuse.md, 2).

Every outbound plane uses it (spec 017, contracts/shared-core.md). Principle VI's policy is a
plane's first wall: it checks every address before a connection. The second does not depend on
the plane's own code: before it serves anything, the plane puts routing rules in its
container's network namespace that refuse private, shared, link-local (the cloud's metadata
service included), multicast and reserved destinations, checks that they refuse, and then gives
up root, every capability and any way back to them. Loopback stays reachable: the container's
resolver listens there.

Rules are written with netlink directly (``ip rule add to <net> prohibit``), so the image needs
no network tool. A rule is evaluated before the routing tables, so it also covers the network
that the container is attached to, its gateway (the host) included.

The operator's private origins (``private.py``, tasks T058) are the only exception: for each of
their networks, a rule ahead of the refusing ones sends a destination inside it to the main
routing table (``ip rule add to <net> lookup main``). Those networks lie inside the private and
shared ranges, so no exception can reach loopback, link-local (the metadata service), multicast
or reserved addresses, and the check after the rules shows that everything else still refuses.
"""

from __future__ import annotations

import ctypes
import errno
import ipaddress
import os
import socket
import struct

from .private import PRIVATE_RANGES

#: Destinations that no egress request needs (IANA special-purpose registries).
REFUSED_NETWORKS: tuple[str, ...] = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/24",
    "192.0.2.0/24",
    "192.88.99.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "198.51.100.0/24",
    "203.0.113.0/24",
    "224.0.0.0/4",
    "240.0.0.0/4",
    "168.63.129.16/32",
    "::/128",
    "::ffff:0:0/96",
    "64:ff9b::/96",
    "64:ff9b:1::/48",
    "100::/64",
    "2001::/23",
    "2001:db8::/32",
    "2002::/16",
    "fc00::/7",
    "fe80::/10",
    "ff00::/8",
)

UNPRIVILEGED = (65534, 65534)  # nobody, nogroup

_RTM_NEWRULE = 32
_NLM_F_REQUEST = 0x1
_NLM_F_ACK = 0x4
_NLM_F_EXCL = 0x200
_NLM_F_CREATE = 0x400
_NLMSG_ERROR = 2
_FRA_DST = 1
_FRA_PRIORITY = 6
_FR_ACT_TO_TBL = 1
_FR_ACT_PROHIBIT = 8
_RT_TABLE_UNSPEC = 0
_RT_TABLE_MAIN = 254
#: Rules go after the local table's rule (0) and before the main table's (32766).
_FIRST_PRIORITY = 100
#: The operator's exceptions come first, from this priority on, all before the refusing rules.
_FIRST_EXCEPTION = 10
MAX_EXCEPTIONS = _FIRST_PRIORITY - _FIRST_EXCEPTION
_PR_SET_NO_NEW_PRIVS = 38


class WallError(RuntimeError):
    """The rules could not be put in place or do not refuse: the proxy does not start."""


def _attribute(kind: int, data: bytes) -> bytes:
    length = 4 + len(data)
    return struct.pack("=HH", length, kind) + data + b"\0" * ((4 - length % 4) % 4)


def rule_message(
    network: str, priority: int, sequence: int, *, exception: bool = False
) -> bytes:
    """``ip rule add to <network> prohibit priority <priority>`` as one netlink message; with
    ``exception``, ``ip rule add to <network> lookup main priority <priority>``."""
    net = ipaddress.ip_network(network)
    family = socket.AF_INET if net.version == 4 else socket.AF_INET6
    header = struct.pack(
        "=BBBBBBBBI",
        family,
        net.prefixlen,
        0,
        0,
        _RT_TABLE_MAIN if exception else _RT_TABLE_UNSPEC,
        0,
        0,
        _FR_ACT_TO_TBL if exception else _FR_ACT_PROHIBIT,
        0,
    )
    body = (
        header
        + _attribute(_FRA_DST, net.network_address.packed)
        + _attribute(_FRA_PRIORITY, struct.pack("=I", priority))
    )
    flags = _NLM_F_REQUEST | _NLM_F_ACK | _NLM_F_CREATE | _NLM_F_EXCL
    return (
        struct.pack("=IHHII", 16 + len(body), _RTM_NEWRULE, flags, sequence, 0) + body
    )


def exception_networks(exceptions: tuple[str, ...]) -> tuple[str, ...]:
    """The operator's networks that the rules let through: inside the private and shared
    ranges only, at most ``MAX_EXCEPTIONS``; raises ``WallError`` for any other."""
    if len(exceptions) > MAX_EXCEPTIONS:
        raise WallError("Too many private networks for the network rules.")
    for network in exceptions:
        net = ipaddress.ip_network(network)
        if not any(
            net.version == allowed.version and net.subnet_of(allowed)  # type: ignore[arg-type]
            for allowed in PRIVATE_RANGES
        ):
            raise WallError("A private network is outside the private ranges.")
    return tuple(exceptions)


def install(
    networks: tuple[str, ...] = REFUSED_NETWORKS, exceptions: tuple[str, ...] = ()
) -> None:
    """Put a ``prohibit`` rule for each network in this network namespace, after a rule for
    each of the operator's private networks (``exceptions``) that lets it through."""
    rules = [
        (network, _FIRST_EXCEPTION + index, True)
        for index, network in enumerate(exception_networks(exceptions))
    ] + [
        (network, _FIRST_PRIORITY + index, False)
        for index, network in enumerate(networks)
    ]
    try:
        channel = socket.socket(
            socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE
        )
    except OSError as error:
        raise WallError("The network rules cannot be written here.") from error
    with channel:
        channel.bind((0, 0))
        for index, (network, priority, exception) in enumerate(rules):
            sequence = index + 1
            channel.send(rule_message(network, priority, sequence, exception=exception))
            answer = channel.recv(65536)
            if len(answer) < 20:
                raise WallError("The network rules were not acknowledged.")
            _length, kind, _flags, answered, _pid = struct.unpack("=IHHII", answer[:16])
            if kind != _NLMSG_ERROR or answered != sequence:
                raise WallError("The network rules were not acknowledged.")
            (code,) = struct.unpack("=i", answer[16:20])
            if code == -errno.EAFNOSUPPORT and ":" in network:
                continue  # a kernel without IPv6 has no IPv6 destination to refuse
            if code not in (0, -errno.EEXIST):
                raise WallError("A network rule was refused by the kernel.")


def refused(address: str) -> bool:
    """Whether this namespace refuses a connection to ``address`` before any packet leaves."""
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        probe = socket.socket(family, socket.SOCK_DGRAM)
    except OSError:
        return family == socket.AF_INET6  # no IPv6 at all
    with probe:
        try:
            probe.connect((address, 9))
        except PermissionError:
            return True
        except OSError as error:
            # No route at all (a namespace without that family's network) refuses too, and so
            # does a destination that the kernel will not connect to without an interface.
            return error.errno in (
                errno.ENETUNREACH,
                errno.EHOSTUNREACH,
                errno.EADDRNOTAVAIL,
                errno.EINVAL,
            )
        return False


def verify(
    networks: tuple[str, ...] = REFUSED_NETWORKS,
    exceptions: tuple[str, ...] = (),
    own: tuple[str, ...] = (),
) -> None:
    """Each refused network refuses its first and last address outside the operator's private
    networks, and the addresses next to each of those still refuse, so no exception is wider
    than the operator's network; raises ``WallError``.

    Whether a private network is reached also depends on a route to it, which the rules do not
    give (a rule that sends an address to the main table falls through to the refusing rules
    when that table has no route for it), so it is not checked here: an exception that does not
    work refuses, it never opens more.

    ``own`` are the namespace's own addresses. The kernel's local table reaches them before any
    rule, and no packet leaves for them, so they are not checked: one of them is the neighbour of
    an exception when the operator's server sits beside the plane on one network (spec 017).
    """
    allowed = [ipaddress.ip_network(network) for network in exceptions]
    refusing = [ipaddress.ip_network(network) for network in networks]
    local = {ipaddress.ip_address(value) for value in own}

    def excepted(address) -> bool:
        return address in local or any(address in network for network in allowed)

    for network in networks:
        net = ipaddress.ip_network(network)
        for address in {net.network_address, net.broadcast_address}:
            if address.is_unspecified:
                continue  # connect() reads it as this host; its network is refused
            if excepted(address):
                continue  # inside one of the operator's private networks
            if not refused(str(address)):
                raise WallError("A refused network is still reachable.")
    for net in allowed:
        # The exception is no wider than the operator's network: its neighbours still refuse.
        for step in (-1, 1):
            edge = net.network_address if step < 0 else net.broadcast_address
            try:
                neighbour = edge + step
            except ipaddress.AddressValueError:
                continue
            inside = any(neighbour in network for network in refusing)
            if inside and not excepted(neighbour) and not refused(str(neighbour)):
                raise WallError("A refused network is still reachable.")


def drop_privileges(user: int = UNPRIVILEGED[0], group: int = UNPRIVILEGED[1]) -> None:
    """Root, every capability and every way back to them, given up for good."""
    os.setgroups([])
    os.setgid(group)
    os.setuid(user)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise WallError("The proxy could not give up new privileges.")
    if os.geteuid() == 0 or os.getegid() == 0 or effective_capabilities() != 0:
        raise WallError("The proxy still holds a privilege.")


def effective_capabilities(status: str = "/proc/self/status") -> int:
    with open(status, encoding="ascii") as handle:
        for line in handle:
            if line.startswith("CapEff:"):
                return int(line.split()[1], 16)
    raise WallError("The proxy's capabilities cannot be read.")
