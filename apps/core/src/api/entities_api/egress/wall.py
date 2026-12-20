"""The proxy's second wall and its privileges (spec 016, contracts/egress-and-abuse.md, 2).

Principle VI's policy is the proxy's first wall: it checks every address before a connection.
The second does not depend on the proxy's own code: before it serves anything, the proxy puts
routing rules in its container's network namespace that refuse private, shared, link-local
(the cloud's metadata service included), multicast and reserved destinations, checks that they
refuse, and then gives up root, every capability and any way back to them. Loopback stays
reachable: the container's resolver listens there.

Rules are written with netlink directly (``ip rule add to <net> prohibit``), so the image needs
no network tool. A rule is evaluated before the routing tables, so it also covers the network
that the container is attached to, its gateway (the host) included.
"""

from __future__ import annotations

import ctypes
import errno
import ipaddress
import os
import socket
import struct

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
_FR_ACT_PROHIBIT = 8
_RT_TABLE_UNSPEC = 0
#: Rules go after the local table's rule (0) and before the main table's (32766).
_FIRST_PRIORITY = 100
_PR_SET_NO_NEW_PRIVS = 38


class WallError(RuntimeError):
    """The rules could not be put in place or do not refuse: the proxy does not start."""


def _attribute(kind: int, data: bytes) -> bytes:
    length = 4 + len(data)
    return struct.pack("=HH", length, kind) + data + b"\0" * ((4 - length % 4) % 4)


def rule_message(network: str, priority: int, sequence: int) -> bytes:
    """``ip rule add to <network> prohibit priority <priority>`` as one netlink message."""
    net = ipaddress.ip_network(network)
    family = socket.AF_INET if net.version == 4 else socket.AF_INET6
    header = struct.pack(
        "=BBBBBBBBI",
        family,
        net.prefixlen,
        0,
        0,
        _RT_TABLE_UNSPEC,
        0,
        0,
        _FR_ACT_PROHIBIT,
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


def install(networks: tuple[str, ...] = REFUSED_NETWORKS) -> None:
    """Put a ``prohibit`` rule for each network in this network namespace."""
    try:
        channel = socket.socket(
            socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE
        )
    except OSError as error:
        raise WallError("The network rules cannot be written here.") from error
    with channel:
        channel.bind((0, 0))
        for index, network in enumerate(networks):
            sequence = index + 1
            channel.send(rule_message(network, _FIRST_PRIORITY + index, sequence))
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


def verify(networks: tuple[str, ...] = REFUSED_NETWORKS) -> None:
    """Each refused network refuses its first and last address; raises ``WallError``."""
    for network in networks:
        net = ipaddress.ip_network(network)
        for address in {net.network_address, net.broadcast_address}:
            if address.is_unspecified:
                continue  # connect() reads it as this host; its network is refused
            if not refused(str(address)):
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
