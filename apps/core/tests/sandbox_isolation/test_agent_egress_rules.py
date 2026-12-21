"""The agent egress plane's network rules on a real kernel (spec 017; INV-GWY-03).

The plane puts the same rules in its namespace as the coding egress proxy (``outbound/wall.py``),
with an exception for each network that the operator listed for a private MCP origin and that a
refusing rule covers (``agentegress/__main__.py::wall_exceptions``). Here the exceptions come from
the operator's setting as the plane reads it when it starts, and the rules are written and checked
in a network namespace of the test's own, as ``test_egress_rules.py`` does:

* the listed private networks are let through, and nothing else that is not public;
* a listed public network needs no exception, and makes none;
* with no private origin listed, every private address is refused;
* when the operator's server sits beside the plane on one network, the plane reads its own
  address from the kernel, and the check after the rules passes over it (the kernel reaches it
  before any rule) and over nothing else.

Without a way to make the namespace the test skips, and it fails under
``SANDBOX_ISOLATION_REQUIRED=1``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest

from .conftest import REQUIRED
from .test_egress_rules import (
    CORE_ROOT,
    EXCEPTIONS,
    INSIDE,
    OUTSIDE,
    REACHED,
    in_namespace,
)

#: The operator's private MCP origins: two private networks for one origin, a private IPv6 one
#: for another, and a public network for a third.
ORIGINS = {
    "http://tools.example.test:8080": ["10.20.0.0/24", "172.20.5.16/28"],
    "https://v6.example.test:443": ["fd12:3456::/64"],
    "https://public.example.test:443": ["203.0.114.0/24"],
}


def exceptions_of(origins: dict) -> tuple[str, ...]:
    # Imported here and not at the top of the module: the image job collects this directory inside
    # the sandbox image, which holds the sandbox service and none of Core's code (it selects the
    # tests that it runs by name), and a module that cannot be imported stops the whole run.
    from src.api.entities_api.agentegress.__main__ import wall_exceptions
    from src.api.entities_api.agentegress.settings import plane_settings_from_env

    settings = plane_settings_from_env(
        {"PROJECT_DAVID_MCP_PRIVATE_ORIGINS": json.dumps(origins)}
    )
    return wall_exceptions(settings)


def test_the_planes_rules_let_through_exactly_the_listed_private_networks():
    exceptions = exceptions_of(ORIGINS)
    # The public network makes no exception: no rule refuses it.
    assert exceptions == EXCEPTIONS
    answer = in_namespace(exceptions)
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


def test_without_a_private_origin_the_plane_refuses_every_private_address():
    exceptions = exceptions_of({"https://public.example.test:443": ["203.0.114.0/24"]})
    assert exceptions == ()
    answer = in_namespace(exceptions)
    assert answer["error"] is None, answer["error"]
    after = answer["after"]
    assert {address: after[address] for address in INSIDE + OUTSIDE} == dict.fromkeys(
        INSIDE + OUTSIDE, "EACCES"
    )
    assert {address: after[address] for address in REACHED} == dict.fromkeys(
        REACHED, "connected"
    )


#: The plane's own address beside the operator's server, which the operator lists alone.
OWN = "10.30.0.3"
BESIDE = ("10.30.0.2/32",)

#: Runs as root of its own user and network namespaces: brings loopback up, gives it the plane's
#: own address, reads the namespace's addresses as the plane does, writes the rules and checks
#: them without and with those addresses.
OWN_CHILD = r"""
import json, socket, struct, sys

request = json.loads(sys.argv[1])
sys.path.insert(0, request["core_root"])
from src.api.entities_api.agentegress.__main__ import own_addresses
from src.api.entities_api.outbound import wall

REQUEST, ACK, EXCL, CREATE = 1, 4, 0x200, 0x400
RTM_NEWLINK, RTM_NEWADDR, IFF_UP, IFA_ADDRESS, IFA_LOCAL = 16, 20, 1, 1, 2


def netlink(kind, body, flags):
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE) as channel:
        channel.bind((0, 0))
        channel.send(struct.pack("=IHHII", 16 + len(body), kind, flags, 1, 0) + body)
        return struct.unpack("=i", channel.recv(65536)[16:20])[0]


def attribute(kind, data):
    return struct.pack("=HH", 4 + len(data), kind) + data


lo = socket.if_nametoindex("lo")
up = struct.pack("=BxHiII", socket.AF_UNSPEC, 0, lo, IFF_UP, IFF_UP)
if netlink(RTM_NEWLINK, up, REQUEST | ACK) != 0:
    print(json.dumps({"namespace": False}))
    sys.exit(0)
own = socket.inet_aton(request["own"])
address = struct.pack("=BBBBI", socket.AF_INET, 32, 0, 0, lo)
address += attribute(IFA_LOCAL, own) + attribute(IFA_ADDRESS, own)
answer = {"namespace": True, "added": netlink(RTM_NEWADDR, address, REQUEST | ACK | CREATE | EXCL)}
answer["own"] = list(own_addresses())
exceptions = tuple(request["exceptions"])
wall.install(exceptions=exceptions)
for name, addresses in (("without", ()), ("with", tuple(answer["own"]))):
    try:
        wall.verify(exceptions=exceptions, own=addresses)
        answer[name] = None
    except wall.WallError as error:
        answer[name] = str(error)
answer["refused"] = {
    probe: wall.refused(probe) for probe in ("10.30.0.1", "10.30.0.4", "10.31.0.1")
}
print(json.dumps(answer))
"""


def test_the_check_after_the_rules_passes_over_the_planes_own_address_beside_an_exception():
    def unavailable(message: str):
        if REQUIRED:
            pytest.fail(message)
        pytest.skip(message)

    unshare = shutil.which("unshare")
    if unshare is None:
        unavailable("unshare is not installed")
    request = {"core_root": str(CORE_ROOT), "own": OWN, "exceptions": list(BESIDE)}
    done = subprocess.run(
        [unshare, "--user", "--map-root-user", "--net", sys.executable, "-c", OWN_CHILD]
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
    assert answer["added"] == 0, answer
    # The plane reads its own address from the kernel, as it does when it starts.
    assert OWN in answer["own"], answer["own"]
    # Without its own addresses the check stops the plane; with them it passes, and every
    # other neighbour still refuses.
    assert answer["without"] == "A refused network is still reachable.", answer
    assert answer["with"] is None, answer
    assert answer["refused"] == {
        "10.30.0.1": True,
        "10.30.0.4": True,
        "10.31.0.1": True,
    }, answer
