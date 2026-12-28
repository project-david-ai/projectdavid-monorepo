"""The sandbox container's boundary, checked on a real Docker engine (INV-SBX-11).

The invariant suite proves offline that each compose file gives the sandbox service only
the settings that the service reads, and a network that only the API shares. This script
shows that a real engine does what those files say. Run it from apps/core on a machine
with Docker, once the sandbox image exists (the ``image`` job of the sandbox-isolation
workflow runs it):

    python tests/sandbox_isolation/container_boundary.py environment [--file FILE ...]
    python tests/sandbox_isolation/container_boundary.py network [--file FILE ...]

environment
    The sandbox container holds only the names that the compose file lists for it, and
    of the credentials only the one that the sandbox needs, whatever the configuration
    file holds. Canary values stand in for every credential in that file. The one that
    the sandbox needs must arrive (the control), so an empty container cannot pass.
network
    From the sandbox container nothing answers but its own network: not the stack's
    other services by name or by address, not a port that they publish on the host,
    not a service of the host itself, not the internet and not an outside name. The
    bridge of its network has no IPv4 address on the host, and no IPv6 address but
    the link-local one that a kernel with IPv6 on gives every interface, through which
    nothing answers either. Each target answers, or resolves, from where it should
    (the controls), so a refusal shows the boundary and not a broken setup.

Only Python's standard library and the docker CLI are needed. The containers it starts
are removed again, and the compose project it uses is taken down at the end, so it
refuses to start when that project already has containers. Run it in CI or on a test
machine, never on a host where the stack serves.
"""

from __future__ import annotations

import argparse
import errno
import fcntl
import ipaddress
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

SERVICE = "sandbox"
SANDBOX_NETWORK = "sandbox_network"
STACK_NETWORK = "my_custom_network"
#: A service of the stack that publishes a port on the host (in both compose files).
NEIGHBOUR = "redis"
#: What counts as a credential in a configuration file, and the one the sandbox needs.
CREDENTIAL = re.compile(
    r"KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL|DATABASE_URL|DB_URL|REDIS_URL"
)
SANDBOX_CREDENTIAL = "SANDBOX_SERVICE_KEY"
#: A credential that no service reads, added to the configuration file.
UNREAD = "BOUNDARY_CANARY_UNREAD_SECRET"
#: Set by Docker itself in every container.
SET_BY_DOCKER = frozenset({"HOSTNAME", "HOME"})
#: A name that resolves on the internet, for the outside-name check and its control.
OUTSIDE_NAME = "github.com"

# Runs in the container. The service module comes first, so that a .env file that the
# service would load (python-dotenv) is loaded here too.
DUMP_ENVIRONMENT = """
import json, os
import sandbox.services.code_execution_service
print("ENVIRONMENT:" + json.dumps(dict(os.environ)))
"""

# Runs in a container: tries each target and name, and prints what happened, with the
# container's own IPv6 addresses (None when IPv6 is off in the kernel). A host that ends
# in "%*" is tried on each of the container's interfaces, as a link-local address needs.
PROBE = """
import json, os, socket, sys, time
targets, names = json.loads(sys.argv[1])
result = {"connect": {}, "resolve": {}, "ipv6": None}
if os.path.exists("/proc/net/if_inet6"):
    with open("/proc/net/if_inet6") as rows:
        result["ipv6"] = [row.split()[0] + "%" + row.split()[-1] for row in rows]
interfaces = sorted(set(os.listdir("/sys/class/net")) - {"lo"})
expanded = []
for host, port, attempts in targets:
    scopes = interfaces if host.endswith("%*") else [""]
    expanded += [[host.rstrip("*") + scope, port, attempts] for scope in scopes]
for host, port, attempts in expanded:
    for attempt in range(attempts):
        try:
            with socket.create_connection((host, port), timeout=3):
                outcome = "answered"
            break
        except OSError as exc:
            outcome = type(exc).__name__ + ": " + str(exc)
            time.sleep(0.5)
    result["connect"][host + ":" + str(port)] = outcome
for name in names:
    try:
        result["resolve"][name] = socket.gethostbyname(name)
    except OSError:
        result["resolve"][name] = None
print("PROBE:" + json.dumps(result))
"""


def run(argv: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    done = subprocess.run(argv, text=True, capture_output=True, timeout=900)
    if check and done.returncode != 0:
        raise SystemExit(
            f"command failed ({done.returncode}): {' '.join(argv[:10])} ...\n"
            f"{done.stdout[-2000:]}\n{done.stderr[-2000:]}"
        )
    return done


def marked(output: str, marker: str):
    """The JSON that a container printed after ``marker``, whatever else it printed."""
    for line in output.splitlines():
        if line.startswith(marker):
            return json.loads(line[len(marker) :])
    raise SystemExit(f"no {marker} line in the container's output:\n{output[-2000:]}")


def canary_configuration(source: Path, target: Path) -> dict[str, str]:
    """Copy ``source`` with a canary for each credential, and one that nothing reads."""
    canaries: dict[str, str] = {}
    lines = []
    for line in source.read_text(encoding="utf-8").splitlines():
        match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)=", line)
        if match and CREDENTIAL.search(match.group(1)):
            name = match.group(1)
            canaries[name] = f"canary-{name.lower()}-{secrets.token_hex(8)}"
            line = f"{name}={canaries[name]}"
        lines.append(line)
    canaries[UNREAD] = f"canary-unread-{secrets.token_hex(8)}"
    lines.append(f"{UNREAD}={canaries[UNREAD]}")
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return canaries


class Stack:
    """The compose project, from the given files and the canary configuration."""

    def __init__(self, args: argparse.Namespace, workdir: Path):
        self.project = args.project_name
        self.env_file = workdir / "boundary.env"
        self.canaries = canary_configuration(Path(args.env_file), self.env_file)
        self.base = ["docker", "compose", "--project-name", self.project]
        self.base += ["--env-file", str(self.env_file)]
        for name in args.file or []:
            self.base += ["--file", name]
        if args.sandbox_image:
            override = workdir / "sandbox-image.yml"
            image = {"image": args.sandbox_image, "pull_policy": "never"}
            override.write_text(json.dumps({"services": {SERVICE: image}}), "utf-8")
            self.base += ["--file", str(override)]
        # As the files say it, with env files named and not read in.
        config = self.compose("config", "--format", "json", "--no-env-resolution")
        self.config = json.loads(config.stdout)
        existing = self.compose("ps", "--all", "--quiet").stdout.split()
        if existing:
            raise SystemExit(
                f"the compose project {self.project!r} already has containers; run "
                "this where the stack does not run, or choose another --project-name"
            )
        service = self.config["services"][SERVICE]
        self.image = service.get("image") or f"{self.project}-{SERVICE}"

    def compose(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return run([*self.base, *args], check=check)

    def network(self, key: str) -> dict:
        declared = (self.config.get("networks") or {}).get(key) or {}
        name = declared.get("name") or f"{self.project}_{key}"
        return json.loads(run(["docker", "network", "inspect", name]).stdout)[0]

    def in_sandbox(self, code: str, *argv: str) -> str:
        start = ["run", "--rm", "--no-deps", "-T", "--entrypoint", "python", SERVICE]
        return self.compose(*start, "-c", code, *argv).stdout

    def down(self) -> None:
        # Never --volumes: a volume of the project may hold data this did not create.
        self.compose("down", "--remove-orphans", "--timeout", "5", check=False)


# --------------------------------------------------------------------------------------
# environment
# --------------------------------------------------------------------------------------


def check_environment(stack: Stack) -> list[str]:
    service = stack.config["services"][SERVICE]
    listed = set(service.get("environment") or {})
    inspect = ["docker", "image", "inspect", "--format", "{{json .Config.Env}}"]
    image_env = json.loads(run([*inspect, stack.image]).stdout) or []
    set_by_image = {item.split("=", 1)[0] for item in image_env}
    received = marked(stack.in_sandbox(DUMP_ENVIRONMENT), "ENVIRONMENT:")
    print(f"listed for the container: {sorted(listed)}")
    print(f"set by the image: {sorted(set_by_image)}")
    print(f"in the container: {sorted(received)}")
    print(f"canaries: {len(stack.canaries)} credentials of the configuration file")

    problems = []
    if service.get("env_file"):
        problems.append(
            "the compose file hands the sandbox a whole env file (env_file)"
        )
    extra = sorted(set(received) - listed - set_by_image - SET_BY_DOCKER)
    if extra:
        problems.append(f"names that the compose file does not list arrived: {extra}")
    for name, value in sorted(stack.canaries.items()):
        holders = sorted(key for key, held in received.items() if value in held)
        if name == SANDBOX_CREDENTIAL:
            if received.get(name) != value:
                problems.append(
                    f"control: {name}, the sandbox's credential, is missing"
                )
        elif holders:
            problems.append(f"the value of {name} reached the container as {holders}")
    if SANDBOX_CREDENTIAL not in stack.canaries:
        problems.append(f"control: the configuration file has no {SANDBOX_CREDENTIAL}")
    return problems


# --------------------------------------------------------------------------------------
# network
# --------------------------------------------------------------------------------------


def ipv4_address(interface: str) -> str | None:
    """The interface's IPv4 address, or None when it has none."""
    request = struct.pack("256s", interface[:15].encode())
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            packed = fcntl.ioctl(sock.fileno(), 0x8915, request)  # SIOCGIFADDR
        except OSError as exc:
            if exc.errno == errno.EADDRNOTAVAIL:
                return None
            raise
    return socket.inet_ntoa(packed[20:24])


def ipv6_addresses(interface: str) -> list[ipaddress.IPv6Address]:
    path = Path("/proc/net/if_inet6")
    if not path.exists():  # IPv6 is off in this kernel
        return []
    rows = [line.split() for line in path.read_text().splitlines()]
    return [
        ipaddress.IPv6Address(int(row[0], 16)) for row in rows if row[-1] == interface
    ]


def bridge_of(network: dict) -> str:
    named = (network.get("Options") or {}).get("com.docker.network.bridge.name")
    return named or "br-" + network["Id"][:12]


def primary_address() -> str:
    """The host's own address on its way out (no packet is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("192.0.2.1", 9))
        return sock.getsockname()[0]


def host_service() -> tuple[socket.socket, int]:
    """A service of the host itself that listens on every address, as sshd would."""
    if socket.has_dualstack_ipv6():  # IPv4 and IPv6, link-local addresses included
        server = socket.create_server(
            ("::", 0), family=socket.AF_INET6, dualstack_ipv6=True
        )
    else:  # IPv6 is off in this kernel
        server = socket.create_server(("0.0.0.0", 0))

    def serve() -> None:
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            connection.close()

    threading.Thread(target=serve, daemon=True).start()
    return server, server.getsockname()[1]


def answers(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False


def check_network(stack: Stack) -> list[str]:
    neighbour = stack.config["services"].get(NEIGHBOUR) or {}
    published = [p for p in neighbour.get("ports") or [] if p.get("published")]
    if not published:
        return [f"the compose file has no {NEIGHBOUR} service that publishes a port"]
    published_port, neighbour_port = (
        int(published[0]["published"]),
        published[0]["target"],
    )

    problems = []
    server, host_port = host_service()
    stand_in = f"{stack.project}-boundary-api"
    try:
        stack.compose("up", "--detach", "--no-deps", NEIGHBOUR)
        # The API's place on the sandbox's network: a listener from the sandbox image.
        listener = ["--entrypoint", "python", SERVICE, "-m", "http.server", "9000"]
        stack.compose("run", "--detach", "--no-deps", "--name", stand_in, *listener)
        container = stack.compose("ps", "--quiet", NEIGHBOUR).stdout.split()[0]
        details = json.loads(run(["docker", "inspect", container]).stdout)[0]
        stack_network = stack.network(STACK_NETWORK)
        sandbox_network = stack.network(SANDBOX_NETWORK)
        attached = details["NetworkSettings"]["Networks"][stack_network["Name"]]
        neighbour_ip = attached["IPAddress"]
        stack_gateway = stack_network["IPAM"]["Config"][0]["Gateway"]
        docker0 = json.loads(run(["docker", "network", "inspect", "bridge"]).stdout)[0]
        default_gateway = docker0["IPAM"]["Config"][0]["Gateway"]
        host = primary_address()
        print(
            f"{NEIGHBOUR}: {neighbour_ip}:{neighbour_port}, published {published_port}"
        )
        print(f"host service: port {host_port}; host addresses: {stack_gateway} (stack")
        print(f"network), {default_gateway} (default bridge), {host} (primary)")

        # Controls on the host: the published port and the host service answer.
        for target in [("127.0.0.1", published_port), (host, host_port)]:
            if not any(answers(*target) or time.sleep(1) for _ in range(30)):
                problems.append(f"control: {target} does not answer on the host")

        # The sandbox network's bridge has no IPv4 address on the host (the stack's has
        # one) and no IPv6 address but the link-local one that a kernel with IPv6 on
        # gives every interface. The host service answers there on the host (a control);
        # from the sandbox it must not (below).
        bridge, stack_bridge = bridge_of(sandbox_network), bridge_of(stack_network)
        socket.if_nametoindex(bridge)  # it exists
        ipv4, ipv6 = ipv4_address(bridge), ipv6_addresses(bridge)
        link_local = [str(address) for address in ipv6 if address.is_link_local]
        shown = [str(address) for address in ipv6]
        print(f"bridge {bridge} of {SANDBOX_NETWORK}: IPv4 {ipv4}, IPv6 {shown}")
        if ipv4:
            problems.append(f"the bridge of {SANDBOX_NETWORK} has an IPv4 address")
        if len(link_local) != len(ipv6):
            problems.append(
                f"the bridge of {SANDBOX_NETWORK} has an IPv6 address beyond link-local"
            )
        for address in link_local:
            target = (f"{address}%{bridge}", host_port)
            if not any(answers(*target) or time.sleep(1) for _ in range(30)):
                problems.append(f"control: {target} does not answer on the host")
        if ipv4_address(stack_bridge) != stack_gateway:
            problems.append(f"control: the bridge {stack_bridge} shows no address")

        # From the sandbox container nothing outside its own network answers.
        refused = [
            (NEIGHBOUR, neighbour_port),
            (neighbour_ip, neighbour_port),
            (stack_gateway, published_port),
            (stack_gateway, host_port),
            (default_gateway, published_port),
            (default_gateway, host_port),
            (host, published_port),
            (host, host_port),
            ("1.1.1.1", 443),
            ("8.8.8.8", 53),
        ]
        # A bridge with an address on the host is the sandbox's gateway to the host.
        own_gateway = (sandbox_network["IPAM"]["Config"] or [{}])[0].get("Gateway")
        if own_gateway:
            refused += [(own_gateway, published_port), (own_gateway, host_port)]
        # The bridge's link-local addresses, on each of the container's interfaces.
        on_link = [(a, p) for a in link_local for p in (published_port, host_port)]
        unresolved = [NEIGHBOUR, "db", OUTSIDE_NAME]
        targets = [[stand_in, 9000, 30]] + [[h, p, 1] for h, p in refused]
        targets += [[f"{a}%*", p, 1] for a, p in on_link]
        output = stack.in_sandbox(PROBE, json.dumps([targets, unresolved]))
        seen = marked(output, "PROBE:")
        print("from the sandbox container: " + json.dumps(seen, indent=1))
        if seen["connect"][f"{stand_in}:9000"] != "answered":
            problems.append(
                "control: the sandbox container cannot reach its own network"
            )
        for h, p in refused:
            if seen["connect"][f"{h}:{p}"] == "answered":
                problems.append(f"the sandbox container reaches {h}:{p}")
        for a, p in on_link:
            tried = {
                target: outcome
                for target, outcome in seen["connect"].items()
                if target.startswith(f"{a}%") and target.endswith(f":{p}")
            }
            if not tried:
                problems.append(f"control: the sandbox container did not try {a}:{p}")
            for target, outcome in tried.items():
                if outcome == "answered":
                    problems.append(f"the sandbox container reaches {target}")
                elif outcome.startswith("gaierror"):  # a literal address, never a name
                    problems.append(f"control: the probe could not form {target}")
        for name in unresolved:
            if seen["resolve"][name] is not None:
                problems.append(f"the sandbox container resolves {name}")

        # Controls from the stack's network: the same targets answer there.
        answering = [(NEIGHBOUR, neighbour_port), (neighbour_ip, neighbour_port)]
        answering.append((stack_gateway, host_port))
        plan = [[[h, p, 10] for h, p in answering], [NEIGHBOUR, OUTSIDE_NAME]]
        outsider = ["docker", "run", "--rm", "--network", stack_network["Name"]]
        outsider += [
            "--entrypoint",
            "python",
            stack.image,
            "-c",
            PROBE,
            json.dumps(plan),
        ]
        controls = marked(run(outsider).stdout, "PROBE:")
        print("from the stack's network: " + json.dumps(controls, indent=1))
        for target, outcome in controls["connect"].items():
            if outcome != "answered":
                problems.append(f"control: {target} does not answer from the stack")
        for name, address in controls["resolve"].items():
            if address is None:
                problems.append(f"control: {name} does not resolve from the stack")
    finally:
        server.close()
        run(["docker", "rm", "--force", stand_in], check=False)
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("check", choices=["environment", "network"])
    parser.add_argument("--file", "-f", action="append", help="a compose file")
    parser.add_argument("--env-file", default=".env", help="the configuration")
    parser.add_argument("--sandbox-image", help="run this image as the sandbox")
    parser.add_argument(
        "--project-name", default=os.environ.get("COMPOSE_PROJECT_NAME") or "boundary"
    )
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as workdir:
        stack = Stack(args, Path(workdir))
        check = check_environment if args.check == "environment" else check_network
        try:
            problems = check(stack)
        finally:
            stack.down()
    for problem in problems:
        print(f"::error::{args.check}: {problem}")
    print(
        f"{args.check}: {'FAILED' if problems else 'held'} ({len(problems)} problems)"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
