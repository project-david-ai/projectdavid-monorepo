"""The egress proxy's network rules on a real kernel, with the operator's private networks
(spec 016, tasks T058; INV-COD-15).

The invariant suite proves the rules' table and their netlink messages offline, and the image job
of the sandbox-isolation workflow proves the rules of the proxy's own container on a real engine
(``coding_network.py``). Here ``wall.install`` writes the rules, with and without the exceptions
that an operator's private origins make, in a network namespace of the test's own (``unshare``:
a user namespace maps the runner's user to root, which holds NET_ADMIN over that namespace alone),
``wall.verify`` checks them, and a connection is tried to each address of a table:

* inside an exception, its first and last address and one between are let through;
* the addresses next to an exception, the rest of the private ranges, link-local (the metadata
  service) and the wire server are still refused before a packet leaves;
* with no exception, the same private addresses are refused;
* a public address and loopback (the container's resolver) are reached either way.

The namespace gets a loopback that is up and a default route through it, so an address that the
rules let through is connectable (``connect()`` of a UDP socket sends nothing) and one that they
refuse fails with ``EACCES``. Linux turns an IPv6 route through loopback into a refusing route,
so the table's addresses are IPv4; the IPv6 exception is still written and acknowledged by the
kernel, and checked by ``wall.verify``. Without a way to make the namespace the test skips, and
it fails under ``SANDBOX_ISOLATION_REQUIRED=1``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from .conftest import REQUIRED

CORE_ROOT = Path(__file__).resolve().parents[2]

#: The operator's private networks of the run with exceptions (what ``PrivateOrigins.networks()``
#: hands to the rules), IPv4 first.
EXCEPTIONS = ("10.20.0.0/24", "172.20.5.16/28", "fd12:3456::/64")
#: Let through with the exceptions, refused without them.
INSIDE = ("10.20.0.0", "10.20.0.77", "10.20.0.255", "172.20.5.16", "172.20.5.31")
#: Refused either way: the neighbours of each exception, the rest of the private and shared
#: ranges, link-local with the metadata address, and the wire server.
OUTSIDE = (
    "10.19.255.255",
    "10.20.1.0",
    "172.20.5.15",
    "172.20.5.32",
    "10.0.0.1",
    "172.16.0.1",
    "192.168.1.1",
    "100.64.0.1",
    "169.254.169.254",
    "168.63.129.16",
)
#: Reached either way: a public address, and loopback, where the container's resolver listens.
REACHED = ("1.1.1.1", "127.0.0.1")

#: Runs as root of its own user and network namespaces: brings loopback up with a default route
#: through it, notes what connects before any rule, writes and checks the rules, notes it again.
CHILD = r"""
import errno, json, socket, struct, sys

request = json.loads(sys.argv[1])
sys.path.insert(0, request["core_root"])
from src.api.entities_api.outbound import wall

REQUEST, ACK, EXCL, CREATE = 1, 4, 0x200, 0x400
RTM_NEWLINK, RTM_NEWROUTE, IFF_UP, RTA_OIF = 16, 24, 1, 4


def netlink(kind, body, flags):
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE) as channel:
        channel.bind((0, 0))
        channel.send(struct.pack("=IHHII", 16 + len(body), kind, flags, 1, 0) + body)
        return struct.unpack("=i", channel.recv(65536)[16:20])[0]


def outcome(address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect((address, 9))
        except OSError as error:
            return errno.errorcode.get(error.errno, str(error.errno))
    return "connected"


lo = socket.if_nametoindex("lo")
up = struct.pack("=BxHiII", socket.AF_UNSPEC, 0, lo, IFF_UP, IFF_UP)
if netlink(RTM_NEWLINK, up, REQUEST | ACK) != 0:
    print(json.dumps({"namespace": False}))
    sys.exit(0)
# ip route add default dev lo
route = struct.pack("=BBBBBBBBI", socket.AF_INET, 0, 0, 0, 254, 3, 253, 1, 0)
netlink(RTM_NEWROUTE, route + struct.pack("=HHi", 8, RTA_OIF, lo), REQUEST | ACK | CREATE | EXCL)
addresses = request["addresses"]
answer = {"namespace": True, "before": {address: outcome(address) for address in addresses}}
try:
    wall.install(exceptions=tuple(request["exceptions"]))
    wall.verify(exceptions=tuple(request["exceptions"]))
    answer["error"] = None
except wall.WallError as error:
    answer["error"] = str(error)
answer["after"] = {address: outcome(address) for address in addresses}
print(json.dumps(answer))
"""


def in_namespace(exceptions: tuple[str, ...]) -> dict:
    """The child's answer from a namespace of its own, or a skip (a failure when required)."""

    def unavailable(message: str):
        if REQUIRED:
            pytest.fail(message)
        pytest.skip(message)

    unshare = shutil.which("unshare")
    if unshare is None:
        unavailable("unshare is not installed")
    request = {
        "core_root": str(CORE_ROOT),
        "exceptions": list(exceptions),
        "addresses": list(INSIDE + OUTSIDE + REACHED),
    }
    done = subprocess.run(
        [unshare, "--user", "--map-root-user", "--net", sys.executable, "-c", CHILD]
        + [json.dumps(request)],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=str(CORE_ROOT),
    )
    lines = done.stdout.strip().splitlines()
    if done.returncode != 0 or not lines:
        if "unshare" in done.stderr and not lines:
            unavailable(f"no network namespace here: {done.stderr.strip()[-300:]}")
        pytest.fail(f"the child failed: {done.stderr.strip()[-2000:]}")
    answer = json.loads(lines[-1])
    if not answer["namespace"]:
        unavailable("the namespace's loopback cannot be brought up here")
    # Before any rule, every address of the table connects: the namespace can tell a rule's
    # refusal from a missing route.
    assert set(answer["before"].values()) == {"connected"}, answer["before"]
    return answer


def test_the_rules_let_through_exactly_the_operators_private_networks():
    answer = in_namespace(EXCEPTIONS)
    assert answer["error"] is None, answer["error"]
    after = answer["after"]
    assert {address: after[address] for address in INSIDE} == dict.fromkeys(
        INSIDE, "connected"
    )
    assert {address: after[address] for address in OUTSIDE} == dict.fromkeys(
        OUTSIDE, "EACCES"
    )
    assert {address: after[address] for address in REACHED} == dict.fromkeys(
        REACHED, "connected"
    )


def test_without_an_exception_every_private_address_is_refused():
    answer = in_namespace(())
    assert answer["error"] is None, answer["error"]
    after = answer["after"]
    assert {address: after[address] for address in INSIDE + OUTSIDE} == dict.fromkeys(
        INSIDE + OUTSIDE, "EACCES"
    )
    assert {address: after[address] for address in REACHED} == dict.fromkeys(
        REACHED, "connected"
    )
