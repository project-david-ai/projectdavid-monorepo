"""The outbound gateway on a real Docker engine and the real internet (spec 017, tasks T018).

The invariant suite proves the agent egress plane's decisions offline, against stand-ins, and
``test_agent_egress_rules.py`` proves its rules in a network namespace of the test's own. This
script shows the deployment where it runs: the compose file's plane, SearxNG with its relay, the
browser's and SearxNG's networks, and Core's own clients in a container of the API service, with
the API's networks and mounts. Run it from apps/core on a machine with Docker and internet access,
once the sandbox image exists (the ``image`` job of the sandbox-isolation workflow runs it):

    python tests/sandbox_isolation/agent_egress_network.py --plane-image IMAGE

It checks that

* the plane starts under the compose file's privileges, puts its rules in place with one
  exception (the operator's private MCP network) and serves as an unprivileged user with no
  capability, on a network of its own, resolving no name of the stack;
* Core's MCP client lists the tools of a server on that private network through the plane, the
  origin's name arriving as the Host; Core's web egress reads a public page through it; and the
  plane, on its own, refuses a private address for a web read, the operator's network for another
  origin and the metadata address;
* SearxNG answers Core's query and reaches its engines only through the relay and the plane: its
  container has no route out, the plane refuses a host off its list, and its engines' requests
  are on the plane's record;
* the browser, from its own image, renders the page that Core read through the plane, while its
  container has no route out and reaches no public address;
* the plane's record has a line for each tunnel, with the purpose, the owner's pseudonym, the
  Run, the host and the outcome, and no log line of the plane or the relay holds a path, a query
  or a header's value.

The plane, the relay and the API run Core's API image in a deployment. Building that image is not
part of the image job, so ``--plane-image`` stands the sandbox image in for it, with Core's source
mounted read-only (the plane and the relay need only Python, h11 and certifi, which it has).
Core's side also needs the MCP SDK and httpx2, and the web reader's Playwright client, html2text,
Pillow and Redis client, which the sandbox image lacks: this script fetches their wheels on the
host as the API image installs them (the pins of ``api_reqs_hashed.txt``, and the reader's lines
of ``api_unhashed_reqs.txt`` under those pins), and the throwaway API container installs them
from that directory, never from an index. Playwright's driver needs a few system libraries, which
the sandbox image has through its compilers. The browser is the compose file's own image, driven
by Core's web reader over its control connection. The MCP server is the MCP SDK's own, in a
container on the plane's network. Everything else is the compose file's own. The containers,
networks and volumes that it starts are removed at the end.
Run it in CI or on a test machine, never on a host where the stack serves.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

PLANE = "agent-egress"
RELAY = "searxng-relay"
SEARXNG = "searxng"
BROWSER = "browser"
API = "api"
#: The operator's private MCP server: the MCP SDK's own server, on the plane's network.
MCP = "mcp-probe"
PLANE_NETWORK = "agent_egress_network"
READY = "The agent egress plane is ready."
RELAY_READY = "The relay to the agent egress plane is ready."
MCP_READY = "The MCP probe server is listening."
#: The operator's origin for that server; the API's hosts file names its address.
MCP_NAME = "tools.gateway-probe.test"
MCP_PORT = 8080
MCP_ORIGIN = f"http://{MCP_NAME}:{MCP_PORT}"
OTHER_NAME = "other.gateway-probe.test"
OTHER_ORIGIN = f"https://{OTHER_NAME}:{MCP_PORT}"
OWNER = "owner_gateway_probe"
RUN = "run_GatewayProbe"
#: A value that must never reach a log line (sent as a credential, a header, a path and a query).
CANARY = "gateway-canary-not-a-credential-7d2a"
#: The default search host list (settings.py) and a public host that is not on it.
SEARCH_HOSTS = ("search.yahoo.com", "www.bing.com", "www.youtube.com")
OFF_LIST = "example.org"
PUBLIC_ADDRESS = "1.1.1.1"
#: Packages that Core's side needs beyond the stand-in image's, at the API image's pins.
CORE_PACKAGES = (
    "mcp",
    "mcp-types",
    "httpx2",
    "httpcore2",
    "httpx",
    "httpcore",
    "h11",
    "redis",
)
#: The web reader's packages, from the API image's unhashed requirement lines, under its pins.
READER_PACKAGES = ("playwright", "html2text", "pillow")
#: The browser's control connection (the API's BROWSER_WS_ENDPOINT).
BROWSER_PORT = 3000
WHEEL_PLATFORMS = (
    "manylinux2014_x86_64",
    "manylinux_2_17_x86_64",
    "manylinux_2_28_x86_64",
    "manylinux_2_34_x86_64",
)
#: Where Core's API mounts the plane's socket volume, and the socket for Core.
CORE_SOCKET = "/run/agent-egress/core.sock"

# --- in the operator's MCP server container -------------------------------------------------------

MCP_SERVER = r"""
import socket
import uvicorn
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

server = MCPServer(name="gateway-probe", version="1.0.0")


@server.tool()
async def echo(message: str) -> str:
    "Return the supplied message."
    return message


# Only the operator's origin as the Host: the plane changes nothing in the tunnel.
app = server.streamable_http_app(
    json_response=True,
    stateless_http=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=[HOST]
    ),
)
# IPPROTO_TCP, as uvicorn's own listener has it: asyncio then sets TCP_NODELAY on each connection.
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.bind(("0.0.0.0", PORT))
sock.listen()
print(READY, flush=True)
uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="on")).run(sockets=[sock])
"""

# --- in a container of the API service -------------------------------------------------------------

#: Core's own clients, as Core's API uses them: MCP discovery (the registration service's client
#: and transport), a page read (the web reader's egress), Core's query to SearxNG, and heads
#: written to the plane's socket by Core's own helper for what Core's policy would never send.
CORE_SIDE = r"""
import asyncio, json, socket, subprocess, sys, time
from pathlib import Path

import httpx
import httpx2

from src.api.entities_api.orchestration.mcp_outbound_transport import McpOutboundTransport
from src.api.entities_api.orchestration.mcp_remote_client import RemoteMcpClient
from src.api.entities_api.outbound.tunnel import head
from src.api.entities_api.services.agent_egress_client import agent_egress_run, owner_pseudonym
from src.api.entities_api.services.web_egress import PinnedWebEgress

mcp_url, other_url, web_url, search_url, owner, run, canary = sys.argv[1:8]
operator, socket_path, browser = sys.argv[8:11]
pseudonym = owner_pseudonym(owner)
result = {"owner": pseudonym}


def failed(error):
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return f"{type(error).__name__}: {error}"[:300]


async def discover(url):
    transport = McpOutboundTransport(url, owner_id=owner)
    client = httpx2.AsyncClient(
        headers={"Authorization": "Bearer " + canary},
        transport=transport,
        trust_env=False,
        follow_redirects=False,
        timeout=httpx2.Timeout(30.0),
    )
    try:
        async with RemoteMcpClient(url, http_client=client, read_timeout_seconds=30) as remote:
            listed = await remote.list_tools()
            return sorted(tool.name for tool in listed.tools)
    finally:
        await client.aclose()


async def read(url):
    async with PinnedWebEgress(owner_id=owner, run_id=run) as egress:
        response = await egress.fetch("GET", url, {"X-Probe": canary})
        return response.status, len(response.body)


async def search(url):
    async with httpx.AsyncClient(trust_env=False, timeout=60.0) as client:
        deadline = time.monotonic() + 90
        while True:
            try:
                if (await client.get(url.replace("/search", "/healthz"))).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                return "SearxNG did not answer"
            await asyncio.sleep(1)
        response = await client.get(
            url, params={"q": "open source " + canary, "format": "json"}
        )
        return response.status_code


async def render(url):
    # The web reader as the read_web_page tool runs it: Core reads the page through the plane,
    # and the browser renders it, every request of the page answered by Core.
    import playwright
    from src.api.entities_api.services.web_reader import UniversalWebReader

    # Playwright's client drives the browser through its own driver, which needs a few system
    # libraries (the API image installs them; the stand-in image has them through its compilers).
    driver = Path(playwright.__file__).parent / "driver" / "node"
    started = subprocess.run([str(driver), "--version"], capture_output=True, text=True)
    if started.returncode != 0:
        return {"error": "Playwright's driver does not start here: " + started.stderr.strip()[:200]}

    name, port = browser.rsplit(":", 1)
    deadline = time.monotonic() + 120
    while True:
        try:
            socket.create_connection((name, int(port)), timeout=5).close()
            break
        except OSError:
            if time.monotonic() > deadline:
                return {"error": "the browser did not listen"}
            await asyncio.sleep(1)

    class Cache:
        tenant = owner

    text = await UniversalWebReader(Cache())._fetch_via_browserless(url)
    if text.startswith("\u274c"):
        return {"error": text[:200]}
    return {"title": text.split("\n", 1)[0][:120], "length": len(text), "text": text[:400]}


def plane_answer(address, port, purpose, origin):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(30)
        sock.connect(socket_path)
        sock.sendall(head(address, port, purpose, origin, pseudonym, "-"))
        answer = b""
        while b"\r\n\r\n" not in answer:
            chunk = sock.recv(4096)
            if not chunk:
                break
            answer += chunk
    lines = answer.decode("ascii", "replace").split("\r\n")
    refusal = [line.split(":", 1)[1].strip() for line in lines if line.lower().startswith("gateway-refusal:")]
    return [lines[0], refusal[0] if refusal else ""]


for name, step in (
    ("mcp", lambda: discover(mcp_url)),
    ("mcp_other_origin", lambda: discover(other_url)),
    ("web", lambda: read(web_url)),
    ("search", lambda: search(search_url)),
):
    try:
        result[name] = asyncio.run(step())
    except Exception as error:
        result[name] = failed(error)

try:
    with agent_egress_run(run):
        result["render"] = asyncio.run(render(web_url))
except Exception as error:
    result["render"] = {"error": failed(error)}

for name, (address, port, purpose, origin) in {
    "plane_web_private": (operator, 8080, "web", "http://" + operator + ":8080"),
    "plane_mcp_other_origin": (operator, 8080, "mcp", other_url.rsplit("/", 1)[0]),
    "plane_metadata": ("169.254.169.254", 80, "web", "http://169.254.169.254:80"),
}.items():
    try:
        result[name] = plane_answer(address, port, purpose, origin)
    except Exception as error:
        result[name] = failed(error)
print(json.dumps(result))
"""

# --- in the network namespace of SearxNG (and of its relay), and of the browser ------------------

#: Whether a namespace has a route out, and what a direct connection and the relay answer.
NAMESPACE_SIDE = r"""
import json, socket, sys, time

relay = sys.argv[1] == "relay"
result = {}
routes = [line.split() for line in open("/proc/net/route").read().splitlines()[1:]]
result["default_route"] = any(fields[1] == "00000000" for fields in routes if len(fields) > 1)
probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
probe.settimeout(5)
try:
    probe.connect((sys.argv[2], 443))
    result["public_address"] = "connected"
except OSError as error:
    result["public_address"] = type(error).__name__
finally:
    probe.close()
try:
    socket.getaddrinfo(sys.argv[3], 443)
    result["public_name"] = "resolved"
except OSError as error:
    result["public_name"] = "unresolved"
if relay:
    # A public name gets a few tries, as in the other probes: a resolver's passing failure (the
    # plane's 502, or its 504 when a connection hangs) says nothing of the relay or the wall. An
    # answer of any other kind ends the tries, and the count is reported.
    for name in sys.argv[3:]:
        for attempt in range(1, 6):
            with socket.create_connection(("127.0.0.1", 3128), timeout=30) as sock:
                sock.sendall(f"CONNECT {name}:443 HTTP/1.1\r\nHost: {name}:443\r\n\r\n".encode())
                answer = b""
                while b"\r\n\r\n" not in answer:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    answer += chunk
            line = answer.split(b"\r\n", 1)[0].decode("ascii", "replace")
            if line and not line.startswith(("HTTP/1.1 502", "HTTP/1.1 504")):
                break
            time.sleep(1)
        result["relay " + name] = line
        result["relay tries " + name] = attempt
print(json.dumps(result))
"""

#: What a process finds by itself in the plane's namespace, for the engines' hosts: the
#: resolver's lines and the namespace's own addresses and routes; for each name what each resolver
#: (Docker's, then the two public ones) answers to a query of its own and how fast, what the
#: lookup gives and how long it takes, whether each address is reached, and what the plane's own
#: functions (its resolution, then its connection) make of the name. It runs only when the relay's
#: check fails, so that a failure on a machine that this probe has not met says where it stopped
#: (the plane's record has the same tunnels from its side).
DIAGNOSE_SIDE = r"""
import asyncio, json, socket, struct, sys, time

KINDS = {1: "A", 5: "CNAME", 28: "AAAA"}


def lines(path):
    try:
        return [text.strip() for text in open(path) if text.strip() and not text.startswith("#")]
    except OSError as error:
        return type(error).__name__


def skip(data, offset):
    while True:
        size = data[offset]
        if size & 0xC0 == 0xC0:
            return offset + 2
        if size == 0:
            return offset + 1
        offset += size + 1


def ask(server, name, kind):
    query = struct.pack("!HHHHHH", 0x5151, 0x0100, 1, 0, 0, 0)
    query += b"".join(bytes([len(part)]) + part.encode() for part in name.split("."))
    query += b"\x00" + struct.pack("!HH", kind, 1)
    started = time.time()
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.settimeout(4)
    try:
        probe.sendto(query, (server, 53))
        data = probe.recv(4096)
        flags, questions, answers = struct.unpack("!HHH", data[2:8])
        offset = 12
        for _ in range(questions):
            offset = skip(data, offset) + 4
        found = {}
        for _ in range(answers):
            offset = skip(data, offset)
            record, _class, _ttl, size = struct.unpack("!HHIH", data[offset : offset + 10])
            offset += 10 + size
            label = KINDS.get(record, record)
            found[label] = found.get(label, 0) + 1
        text = "%d bytes, rcode %d%s, %s" % (len(data), flags & 15, ", truncated" if flags & 0x200 else "", found)
    except (OSError, struct.error, IndexError) as error:
        text = type(error).__name__
    finally:
        probe.close()
    return "%s in %.2f s" % (text, time.time() - started)


async def plane_path(name):
    try:
        from src.api.entities_api.agentegress.plane import open_destination
        from src.api.entities_api.outbound.destinations import public_destination
    except ImportError as error:
        return ["not run: " + str(error)]
    started = time.time()
    try:
        address = await public_destination(name)
    except BaseException as error:
        return ["resolution: %s %s after %.2f s" % (type(error).__name__, error, time.time() - started)]
    steps = ["resolution: pinned %s in %.2f s" % (address, time.time() - started)]
    started = time.time()
    try:
        _reader, writer = await asyncio.wait_for(open_destination(address, 443), 10)
        writer.close()
        steps.append("connection: opened in %.2f s" % (time.time() - started))
    except BaseException as error:
        steps.append("connection: %s %s after %.2f s" % (type(error).__name__, error.args[:2], time.time() - started))
    return steps


result = {
    "resolv.conf": lines("/etc/resolv.conf"),
    "ipv6 addresses": lines("/proc/net/if_inet6"),
    "ipv4 routes": lines("/proc/net/route"),
}
for name in sys.argv[1:]:
    entry = {"resolvers": {}, "lookups": []}
    for server in ("127.0.0.11", "1.1.1.1", "8.8.8.8"):
        for kind in (1, 28):
            entry["resolvers"]["%s %s" % (server, KINDS[kind])] = ask(server, name, kind)
    addresses = []
    for attempt in range(3):
        started = time.time()
        try:
            found = socket.getaddrinfo(name, 443, socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP)
            addresses = sorted({record[4][0] for record in found})
            text = "answered %d records" % len(found)
        except OSError as error:
            text = type(error).__name__ + " " + str(error.args[:1])
        entry["lookups"].append("%s in %.2f s" % (text, time.time() - started))
    for label, family in (("A", socket.AF_INET), ("AAAA", socket.AF_INET6)):
        started = time.time()
        try:
            found = sorted({record[4][0] for record in socket.getaddrinfo(name, 443, family, socket.SOCK_STREAM)})
            text = "%d, %s" % (len(found), found[:3])
        except OSError as error:
            text = type(error).__name__ + " " + str(error.args[:1])
        entry[label] = "%s in %.2f s" % (text, time.time() - started)
    for address in [a for a in addresses if ":" not in a][:3] + [a for a in addresses if ":" in a][:2]:
        started = time.time()
        try:
            probe = socket.socket(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM)
            probe.settimeout(6)
            try:
                probe.connect((address, 443))
                outcome = "connected"
            finally:
                probe.close()
        except OSError as error:
            outcome = type(error).__name__ + " " + str(error.errno)
        entry[address] = "%s in %.2f s" % (outcome, time.time() - started)
    entry["the plane's own path"] = asyncio.run(plane_path(name))
    result[name] = entry
print(json.dumps(result))
"""

#: The plane's own state, read in its container: its user, capabilities and rules, and what it
#: can resolve.
PLANE_SIDE = r"""
import json, socket, sys, time

from src.api.entities_api.agentegress.__main__ import own_addresses
from src.api.entities_api.outbound.wall import refused, verify

exceptions = tuple(json.loads(sys.argv[1]))
status = dict(line.split(":", 1) for line in open("/proc/1/status") if ":" in line)
result = {
    "uid": status["Uid"].split(),
    "capabilities": status["CapEff"].strip(),
    "no_new_privileges": status.get("NoNewPrivs", "").strip(),
}
try:
    verify(exceptions=exceptions, own=own_addresses())
    result["wall"] = "ok"
except Exception as error:
    result["wall"] = str(error)
result["public_reachable"] = not refused("1.1.1.1")
names = {}
for name, tries in (("www.bing.com", 5), ("api", 1), ("searxng", 1), ("browser", 1), ("db", 1)):
    for attempt in range(1, tries + 1):
        try:
            socket.getaddrinfo(name, 443)
            names[name] = "resolved"
            break
        except OSError as error:
            names[name] = f"unresolved ({error})"
            if attempt < tries:
                time.sleep(1)
result["names"] = names
print(json.dumps(result))
"""


# --- on the host -----------------------------------------------------------------------------------


def core_pins(lock_file: Path) -> list[str]:
    """The API image's pins of the packages that Core's side needs, from its lock file."""
    pins = {}
    for line in lock_file.read_text("utf-8").splitlines():
        text = line.strip().rstrip("\\").strip()
        if "==" in text and not text.startswith("#"):
            name, version = text.split("==", 1)
            if name.lower() in CORE_PACKAGES:
                pins[name.lower()] = f"{name.lower()}=={version.split(';')[0].strip()}"
    missing = sorted(set(CORE_PACKAGES) - set(pins))
    if missing:
        raise SystemExit(f"{lock_file} pins none of {', '.join(missing)}")
    return [pins[name] for name in CORE_PACKAGES]


def reader_requirements(requirements: Path) -> list[str]:
    """The web reader's lines of the API image's unhashed requirements, as written there."""
    found = {}
    for line in requirements.read_text("utf-8").splitlines():
        text = line.split("#", 1)[0].strip()
        name = text
        for mark in "<>=!~;[ ":
            name = name.split(mark, 1)[0]
        if name.lower() in READER_PACKAGES:
            found[name.lower()] = text
    missing = sorted(set(READER_PACKAGES) - set(found))
    if missing:
        raise SystemExit(f"{requirements} names none of {', '.join(missing)}")
    return [found[name] for name in READER_PACKAGES]


def constraints(lock_file: Path, destination: Path) -> Path:
    """The API image's pins as constraints, made the way its Dockerfile makes them."""
    lines = [
        line.rstrip().removesuffix("\\").rstrip()
        for line in lock_file.read_text("utf-8").splitlines()
        if line and not line[0].isspace() and not line.startswith("#")
    ]
    path = destination / "constraints.txt"
    path.write_text("\n".join(lines) + "\n", "utf-8")
    return path


def fetch_wheels(destination: Path, pins: list[str], pinned: Path) -> None:
    """Wheels for the containers' Python (3.11, x86_64), fetched by the host."""
    destination.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--quiet",
        "--disable-pip-version-check",
        "--only-binary=:all:",
        "--implementation",
        "cp",
        "--python-version",
        "3.11",
        *[part for tag in WHEEL_PLATFORMS for part in ("--platform", tag)],
        "--dest",
        str(destination),
        "--constraint",
        str(pinned),
        *pins,
    ]
    subprocess.run(command, check=True)


class Stack:
    def __init__(self, arguments: argparse.Namespace):
        self.project = arguments.project_name
        self.image = arguments.plane_image
        self.scratch = Path(tempfile.mkdtemp(prefix="agent-egress-network-"))
        self.base = ["-f", arguments.file]
        for extra in arguments.override:
            self.base += ["-f", str(Path(extra).resolve())]
        self.files = list(self.base)
        self.source = (Path.cwd() / "src").resolve()
        self.wheels = Path(arguments.wheels).resolve() if arguments.wheels else None
        (self.scratch / "mcp_server.py").write_text(
            MCP_SERVER.replace("HOST", repr(f"{MCP_NAME}:{MCP_PORT}"))
            .replace("PORT", str(MCP_PORT))
            .replace("READY", repr(MCP_READY)),
            "utf-8",
        )
        self.environment = dict(os.environ)

    def stand_in(self, name: str, *, entrypoint: list[str] | None = None) -> list[str]:
        """A service of the compose file run from the stand-in image, with Core's source."""
        lines = [
            f"  {name}:",
            f"    image: {self.image}",
            "    build: !reset null",
            "    pull_policy: never",
            "    working_dir: /egress",
            "    volumes:",
            f"      - {self.source}:/egress/src:ro",
        ]
        if entrypoint is not None:
            lines.append(f"    entrypoint: {json.dumps(entrypoint)}")
        return lines

    def write_override(self, operator: str | None) -> None:
        wheels = str(self.wheels) if self.wheels else ""
        lines = ["services:"]
        lines += self.stand_in(PLANE)
        lines += self.stand_in(RELAY)
        # The operator's private MCP server, on the plane's network only.
        lines += [
            f"  {MCP}:",
            f"    image: {self.image}",
            "    pull_policy: never",
            "    user: '65534:65534'",
            "    working_dir: /tmp",
            "    entrypoint: [sh, -c]",
            "    command:",
            "      - >-",
            "        pip install --quiet --no-cache-dir --disable-pip-version-check --no-index",
            "        --find-links /probe-wheels --target /tmp/probe-deps mcp uvicorn",
            "        && PYTHONPATH=/tmp/probe-deps exec python /probe/mcp_server.py",
            "    volumes:",
            f"      - {wheels}:/probe-wheels:ro",
            f"      - {self.scratch / 'mcp_server.py'}:/probe/mcp_server.py:ro",
            "    networks:",
            f"      - {PLANE_NETWORK}",
        ]
        # Core's API: the stand-in image with the source that the compose file mounts already.
        lines += [
            f"  {API}:",
            f"    image: {self.image}",
            "    build: !reset null",
            "    pull_policy: never",
            "    working_dir: /app",
            "    volumes:",
            f"      - {wheels}:/probe-wheels:ro",
        ]
        if operator:
            lines += [
                "    extra_hosts:",
                f"      - {MCP_NAME}:{operator}",
                f"      - {OTHER_NAME}:{operator}",
            ]
        path = self.scratch / "gateway.override.yml"
        path.write_text("\n".join(lines) + "\n", "utf-8")
        self.files = [*self.base, "-f", str(path)]

    def compose(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        command = ["docker", "compose", "-p", self.project, *self.files, *args]
        result = subprocess.run(
            command, capture_output=True, text=True, env=self.environment
        )
        if check and result.returncode != 0:
            raise SystemExit(
                f"{' '.join(args[:2])} failed:\n{result.stdout}{result.stderr}"
            )
        return result

    def logs(self, service: str) -> str:
        return self.compose(
            "logs", "--no-color", "--no-log-prefix", service, check=False
        ).stdout

    def wait_for(self, service: str, line: str, seconds: float = 120) -> None:
        deadline = time.monotonic() + seconds
        while line not in self.logs(service):
            state = self.compose("ps", "--all", "--format", "json", service).stdout
            if '"exited"' in state or time.monotonic() > deadline:
                print(self.logs(service))
                raise SystemExit(f"{service} did not start")
            time.sleep(1)
        print(f"{service} is ready")

    def container(self, service: str) -> str:
        found = self.compose("ps", "--quiet", service).stdout.split()
        if not found:
            raise SystemExit(f"{service} is not running")
        return found[0]

    def inspect(self, service: str, template: str) -> object:
        return json.loads(
            subprocess.run(
                ["docker", "inspect", "--format", template, self.container(service)],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        )

    def in_namespace(self, service: str, *arguments: str) -> dict:
        """Python of the stand-in image, in the network namespace of a service's container."""
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                f"container:{self.container(service)}",
                "--user",
                "65534:65534",
                "--entrypoint",
                "python",
                self.image,
                "-c",
                NAMESPACE_SIDE,
                *arguments,
            ],
            capture_output=True,
            text=True,
        )
        lines = result.stdout.strip().splitlines()
        if result.returncode != 0 or not lines:
            return {"error": (result.stdout + result.stderr).strip()[-600:]}
        return json.loads(lines[-1])

    def in_container(
        self, service: str, script: str, *arguments: str, seconds: float
    ) -> dict:
        """Python in the service's own container, as the unprivileged user that the plane is: its
        files, its resolver and its network namespace, and its code in the working directory.
        """
        try:
            result = subprocess.run(
                [
                    "docker",
                    "exec",
                    "--user",
                    "65534:65534",
                    self.container(service),
                    "python",
                    "-c",
                    script,
                    *arguments,
                ],
                capture_output=True,
                text=True,
                timeout=seconds,
            )
        except subprocess.TimeoutExpired:
            return {"error": f"no answer within {seconds} seconds"}
        lines = result.stdout.strip().splitlines()
        if result.returncode != 0 or not lines:
            return {"error": (result.stdout + result.stderr).strip()[-600:]}
        return json.loads(lines[-1])

    def close(self) -> None:
        self.compose(
            "down", "--volumes", "--remove-orphans", "--timeout", "5", check=False
        )


def records(log: str) -> list[dict]:
    found = []
    for line in log.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("event") == "agent_egress_tunnel":
            found.append(record)
    return found


def explain_engines(stack: Stack) -> None:
    """On a machine that this probe has not met, say where the engines' tunnels stopped: the
    plane's record of them, its container's settings, and what its own user finds by itself in
    its container, name by name (the plane's own resolution and connection included)."""
    tunnels = [
        {
            key: record.get(key)
            for key in ("host", "address_class", "outcome", "seconds", "bytes_out")
        }
        for record in records(stack.logs(PLANE))
        if record.get("purpose") == "search" and record.get("host") in SEARCH_HOSTS
    ]
    print("the plane's record of those tunnels:", json.dumps(tunnels, sort_keys=True))
    networks = stack.inspect(PLANE, "{{json .NetworkSettings.Networks}}")
    docker = subprocess.run(
        ["docker", "version", "--format", "{{.Server.Version}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    settings = {
        "docker": docker.stdout.strip(),
        "dns": stack.inspect(PLANE, "{{json .HostConfig.Dns}}"),
        "networks": {
            name: {
                key: found.get(key)
                for key in ("IPAddress", "Gateway", "GlobalIPv6Address", "IPv6Gateway")
            }
            for name, found in networks.items()
        },
    }
    print("the plane's container settings:", json.dumps(settings, sort_keys=True))
    found = stack.in_container(PLANE, DIAGNOSE_SIDE, *SEARCH_HOSTS, seconds=400)
    print("the plane's container, name by name:", json.dumps(found, sort_keys=True))


def host(arguments: argparse.Namespace) -> int:
    if (sys.version_info[:2], platform.machine()) != ((3, 11), "x86_64"):
        print(
            "note: the containers run Python 3.11 on x86_64; the wheels are fetched for it"
        )
    stack = Stack(arguments)
    failures: list[str] = []
    skipped: list[str] = []

    def verdict(
        name: str, good: bool, detail: object = "", *, internet: bool = False
    ) -> None:
        if internet and arguments.no_internet:
            print("skip " + name + " (no internet access here)")
            skipped.append(name)
            return
        print(
            ("ok   " if good else "FAIL ") + name + (f": {detail}" if not good else "")
        )
        if not good:
            failures.append(name)

    pins = core_pins(Path("api_reqs_hashed.txt"))
    if stack.wheels is None:
        stack.wheels = stack.scratch / "wheels"
        fetch_wheels(
            stack.wheels,
            pins + reader_requirements(Path("api_unhashed_reqs.txt")),
            constraints(Path("api_reqs_hashed.txt"), stack.scratch),
        )
    try:
        # The operator's server first: its address is the private network that the operator
        # lists for its origin, which the plane reads when it starts, as Core does.
        stack.write_override(operator=None)
        stack.compose("up", "--detach", "--no-deps", MCP)
        stack.wait_for(MCP, MCP_READY)
        operator = next(
            iter(stack.inspect(MCP, "{{json .NetworkSettings.Networks}}").values())
        )["IPAddress"]
        origins = json.dumps({MCP_ORIGIN: [f"{operator}/32"]})
        stack.environment["PROJECT_DAVID_MCP_PRIVATE_ORIGINS"] = origins
        stack.write_override(operator=operator)

        stack.compose("up", "--detach", "--no-deps", PLANE)
        stack.wait_for(PLANE, READY)
        stack.compose("up", "--detach", "--no-deps", SEARXNG, RELAY, BROWSER)
        stack.wait_for(RELAY, RELAY_READY)

        # The plane in its container.
        side = stack.compose(
            "exec",
            "-T",
            PLANE,
            "python",
            "-c",
            PLANE_SIDE,
            json.dumps([f"{operator}/32"]),
            check=False,
        )
        found = (
            json.loads(side.stdout.strip().splitlines()[-1])
            if side.returncode == 0 and side.stdout.strip()
            else {"error": (side.stdout + side.stderr).strip()[-600:]}
        )
        print("the plane's container:", json.dumps(found, sort_keys=True))
        verdict(
            "the plane serves as an unprivileged user with no capability",
            found.get("uid", [None])[0] == "65534"
            and found.get("capabilities") == "0000000000000000"
            and found.get("no_new_privileges") == "1",
            found,
        )
        verdict(
            "its rules refuse every private, link-local and metadata range but the operator's",
            found.get("wall") == "ok",
            found.get("wall"),
        )
        verdict(
            "a public address stays reachable (the control)",
            found.get("public_reachable") is True,
            found,
        )
        names = found.get("names") or {}
        verdict(
            "it resolves none of the stack's names",
            all(
                str(names.get(name)).startswith("unresolved")
                for name in ("api", "searxng", "browser", "db")
            ),
            names,
        )
        verdict(
            "it resolves a public name for SearxNG's engines",
            names.get("www.bing.com") == "resolved",
            names,
            internet=True,
        )
        networks = stack.inspect(PLANE, "{{json .NetworkSettings.Networks}}")
        verdict(
            "it is on its own network only",
            sorted(networks) == [f"{stack.project}_{PLANE_NETWORK}"],
            sorted(networks),
        )

        # Core's own clients, in a container of the API service: its networks and mounts.
        scheme_host = urlsplit(arguments.web_url)
        core = stack.compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--env",
            f"PROJECT_DAVID_MCP_PRIVATE_ORIGINS={origins}",
            "--entrypoint",
            "sh",
            API,
            "-c",
            "pip install --quiet --no-cache-dir --disable-pip-version-check --no-index "
            "--find-links /probe-wheels --target /tmp/probe-deps "
            + " ".join(pins + list(READER_PACKAGES))
            + ' && PYTHONPATH=/tmp/probe-deps:/app exec python -c "$0" "$@"',
            CORE_SIDE,
            f"{MCP_ORIGIN}/mcp",
            f"{OTHER_ORIGIN}/mcp",
            arguments.web_url,
            "http://searxng:8080/search",
            OWNER,
            RUN,
            CANARY,
            operator,
            CORE_SOCKET,
            f"{BROWSER}:{BROWSER_PORT}",
            check=False,
        )
        lines = core.stdout.strip().splitlines()
        answers = json.loads(lines[-1]) if core.returncode == 0 and lines else {}
        print("Core's side:", json.dumps(answers, sort_keys=True))
        if not answers:
            print((core.stdout + core.stderr).strip()[-3000:])
        verdict(
            "Core's MCP client lists the operator's server's tools through the plane",
            answers.get("mcp") == ["echo"],
            answers.get("mcp"),
        )
        verdict(
            "Core's own policy refuses that address for an origin that is not listed",
            "not permitted" in str(answers.get("mcp_other_origin")),
            answers.get("mcp_other_origin"),
        )
        web = answers.get("web")
        verdict(
            "Core's web egress reads a public page through the plane",
            isinstance(web, list) and web[0] == 200 and web[1] > 0,
            web,
            internet=True,
        )
        render = answers.get("render") or {}
        verdict(
            "the browser renders that page, every request of it answered by Core",
            str(render.get("title", "")).startswith("# ")
            and render.get("length", 0) > 0,
            render,
            internet=True,
        )
        verdict(
            "SearxNG answers Core's query on its own network",
            answers.get("search") == 200,
            answers.get("search"),
        )
        for name, wanted in (
            ("plane_web_private", "not_permitted"),
            ("plane_mcp_other_origin", "not_permitted"),
            ("plane_metadata", "not_permitted"),
        ):
            answer = answers.get(name)
            verdict(
                f"the plane itself refuses {name[6:].replace('_', ' ')}",
                isinstance(answer, list)
                and answer[0].startswith("HTTP/1.1 403")
                and answer[1] == wanted,
                answer,
            )

        # SearxNG and its relay share a namespace; the browser has its own.
        searx = stack.in_namespace(
            SEARXNG, "relay", PUBLIC_ADDRESS, OFF_LIST, *SEARCH_HOSTS
        )
        print("SearxNG's namespace:", json.dumps(searx, sort_keys=True))
        verdict(
            "SearxNG's container has no route out and reaches no public address itself",
            searx.get("default_route") is False
            and searx.get("public_address") not in (None, "connected"),
            searx,
        )
        verdict(
            "the plane refuses SearxNG a host off its list",
            str(searx.get(f"relay {OFF_LIST}")).startswith("HTTP/1.1 403"),
            searx.get(f"relay {OFF_LIST}"),
        )
        engines_open = all(
            str(searx.get(f"relay {name}")).startswith("HTTP/1.1 200")
            for name in SEARCH_HOSTS
        )
        if not engines_open and not arguments.no_internet:
            explain_engines(stack)
        verdict(
            "the plane opens the engines' hosts for SearxNG through the relay",
            engines_open,
            {name: searx.get(f"relay {name}") for name in SEARCH_HOSTS},
            internet=True,
        )
        browser = stack.in_namespace(BROWSER, "direct", PUBLIC_ADDRESS, OFF_LIST)
        print("the browser's namespace:", json.dumps(browser, sort_keys=True))
        verdict(
            "the browser's container has no route out and reaches no public address",
            browser.get("default_route") is False
            and browser.get("public_address") not in (None, "connected")
            and browser.get("public_name") == "unresolved",
            browser,
        )

        # The record, and what never reaches a log line.
        log = stack.logs(PLANE)
        tunnels = records(log)
        mcp = [
            r
            for r in tunnels
            if r.get("purpose") == "mcp" and r.get("outcome") == "forwarded"
        ]
        verdict(
            "the plane's record has the MCP tunnels, with the owner's pseudonym and the origin",
            bool(mcp)
            and all(
                r.get("owner") == answers.get("owner")
                and r.get("host") == MCP_NAME
                and r.get("address_class") == "operator"
                and r.get("port") == MCP_PORT
                for r in mcp
            ),
            mcp,
        )
        web_host = scheme_host.hostname
        reads = [
            r
            for r in tunnels
            if r.get("purpose") == "web" and r.get("host") == web_host
        ]
        verdict(
            "the plane's record has the page read, with its Run",
            bool(reads)
            and all(
                r.get("run") == RUN
                and r.get("owner") == answers.get("owner")
                and r.get("outcome") == "forwarded"
                and r.get("address_class") == "public"
                for r in reads
            ),
            reads,
            internet=True,
        )
        refusals = [r for r in tunnels if r.get("outcome") == "not_permitted"]
        verdict(
            "the plane's record has its refusals",
            sum(1 for r in refusals if r.get("purpose") in ("web", "mcp")) >= 3
            and any(r.get("purpose") == "search" for r in refusals),
            refusals,
        )
        searches = [
            r
            for r in tunnels
            if r.get("purpose") == "search" and r.get("host") in SEARCH_HOSTS
        ]
        verdict(
            "SearxNG's requests to its engines are on the plane's record",
            bool(searches) and all(r.get("owner") == "-" for r in searches),
            searches,
        )
        relay_log = stack.logs(RELAY)
        leaked = [
            text
            for text in (CANARY, "/mcp", "/search", "Bearer", "X-Probe", "open source")
            if text in log or text in relay_log
        ]
        verdict(
            "no line of the plane or the relay holds a path, a query or a header's value",
            not leaked,
            leaked,
        )
    finally:
        stack.close()
    if skipped:
        print(f"{len(skipped)} skipped without internet access")
    print(f"{len(failures)} failed" if failures else "every check passed")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--file", default="docker-compose.dev.example.yml")
    parser.add_argument(
        "--project-name",
        default=(os.environ.get("COMPOSE_PROJECT_NAME") or "gateway") + "-gateway",
    )
    parser.add_argument(
        "--plane-image",
        required=True,
        help="an image to run the plane, the relay and the API from (with the source mounted)",
    )
    parser.add_argument(
        "--wheels",
        help="a directory of wheels for Core's side (fetched from the index when left out)",
    )
    parser.add_argument("--web-url", default=f"https://example.com/?probe={CANARY}")
    parser.add_argument(
        "--override",
        action="append",
        default=[],
        help="another compose file for this machine, applied before the script's own",
    )
    parser.add_argument(
        "--no-internet",
        action="store_true",
        help="skip the checks that need the internet (a test machine without it)",
    )
    return host(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
