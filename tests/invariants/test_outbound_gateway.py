"""Outbound gateway context (specs/017-outbound-gateway): the agent egress plane, its tunnels and
where the browser and SearxNG sit, INV-GWY-01 to INV-GWY-06, the outbound planes' one shared core,
INV-ARC-04, and the rules that spec 017 restates (PI-06, INV-TOL-04, INV-TOL-05, INV-AUT-18).

Five kinds of proof, each over production code:

* Core's side (INV-GWY-01): the MCP transport, the web egress and the favicon resolver, given an
  address that Core's policy pinned, open their connections as tunnels of a real plane on a
  scratch socket, with the connection's purpose, origin, owner pseudonym and Run; the plane's
  connections go to stand-ins on loopback. Without the plane each call fails as an unreachable
  destination fails and nothing connects directly; only ``AGENT_EGRESS_UNSAFE_DIRECT=true``
  connects directly, and says so. The modules of Core that open outbound clients are a closed
  list, found by a scan that a scratch module cannot escape.
* The plane (INV-GWY-02, INV-GWY-04, INV-GWY-05): heads written to its sockets by hand, every
  check of contracts/agent-egress.md with what reached the stand-ins and what reached the record.
* The plane's process (INV-GWY-03): its start in order, its settings, its sockets' modes, and its
  rules' exceptions, with the kernel's parts stubbed (the real kernel's check is
  apps/core/tests/sandbox_isolation/test_agent_egress_rules.py, run by the workflow
  `sandbox-isolation`).
* Deployment files (INV-GWY-03, INV-GWY-06, INV-AUT-18): every compose file and generator that
  the repository ships, found by the suite itself, and SearxNG's settings beside them.
* Imports (INV-ARC-04): the three planes and their shared core.
"""

from __future__ import annotations

import ast
import asyncio
import collections
import dataclasses
import datetime
import hashlib
import importlib
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import ssl
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpcore
import httpcore2
import httpx
import httpx2
import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from invariant_support import COMPOSE_SOURCES, every_compose_document
from src.api.entities_api.agentegress import __main__ as entry
from src.api.entities_api.agentegress import plane as plane_module
from src.api.entities_api.agentegress import relay as relay_module
from src.api.entities_api.agentegress import settings as settings_module
from src.api.entities_api.agentegress.plane import AgentEgressPlane, open_destination
from src.api.entities_api.agentegress.settings import (
    DEFAULT_SEARCH_HOSTS,
    PlaneBounds,
    PlaneConfigError,
    TunnelLimits,
    plane_settings_from_env,
)
from src.api.entities_api.orchestration.mcp_outbound_transport import (
    McpOutboundTransport,
)
from src.api.entities_api.orchestration.mcp_remote_client import RemoteMcpClient
from src.api.entities_api.outbound import destinations, wall
from src.api.entities_api.outbound.destinations import public_destination
from src.api.entities_api.outbound.tunnel import (
    BAD_REQUEST,
    BOUND,
    ESTABLISHED,
    NOT_PERMITTED,
    TIMEOUT,
    UNREACHABLE,
    head,
    refusal,
)
from src.api.entities_api.services import agent_egress_client as gateway
from src.api.entities_api.services import favicon_resolver
from src.api.entities_api.services import outbound_network_policy as principle_vi
from src.api.entities_api.services.agent_egress_client import agent_egress_run
from src.api.entities_api.services.web_egress import PinnedWebEgress

#: Public addresses: Core's policy pins them, and the plane's tunnels to them reach stand-ins.
PUBLIC = "93.184.215.14"
PUBLIC6 = "2606:4700:10::6816:1"
WEB_HOST = "docs.gateway.test"
MCP_HOST = "tools.gateway.test"
OTHER_MCP_HOST = "other.gateway.test"
OPERATOR = "10.99.0.7"
OPERATOR_NETWORK = "10.99.0.0/24"
OWNER = "user_GatewayOwnerAAAAAAAA"
OTHER_OWNER = "user_GatewayOtherBBBBBBBB"
THIRD_OWNER = "user_GatewayThirdCCCCCCCC"
FOURTH_OWNER = "user_GatewayFourthDDDDDDD"
RUN = "run_GatewayRunAAAAAAAAAAAAA"
SEARCH_HOST = "search.yahoo.com"

CORE_SOURCE = "apps/core/src/api/entities_api"
PLANE_SERVICE = "agent-egress"
RELAY_SERVICE = "searxng-relay"
PLANE_NETWORK = "agent_egress_network"
RENDER_NETWORK = "web_render_network"
SEARCH_NETWORK = "search_network"
CORE_VOLUME = "agent_egress"
SEARCH_VOLUME = "agent_egress_search"
PLANE_CAPABILITIES = {"NET_ADMIN", "CHOWN", "SETUID", "SETGID"}
ISOLATED = {
    "com.docker.network.bridge.gateway_mode_ipv4": "isolated",
    "com.docker.network.bridge.gateway_mode_ipv6": "isolated",
}
#: The settings file of SearxNG that each shipped compose file mounts (``./docker/searxng``).
SEARXNG_SETTINGS = {
    "apps/core/docker-compose.dev.example.yml": "apps/core/docker/searxng/settings.yml",
    "apps/core/src/api/entities_api/cli/generate_docker_compose.py": (
        "apps/core/docker/searxng/settings.yml"
    ),
    "packages/platform/docker-compose.yml": "packages/platform/docker/searxng/settings.yml",
    "packages/platform/projectdavid_platform/docker-compose.yml": (
        "packages/platform/projectdavid_platform/docker/searxng/settings.yml"
    ),
}

#: The modules of Core's API that open outbound clients, each with the class of its
#: destinations (research E12). ``gateway``: a tenant or a model chooses the destination, and
#: every connection is a tunnel of the plane (INV-GWY-01). ``stack``: a fixed service of the
#: platform's own stack. ``operator``: an endpoint that the operator configured.
OUTBOUND_CLIENTS = {
    "orchestration/mcp_outbound_transport.py": "gateway",
    "orchestration/mcp_remote_client.py": "gateway",  # the MCP SDK's client, always borrowed
    "services/mcp_registration_service.py": "gateway",
    "services/mcp_sign_in.py": "gateway",  # the sign-in service that a server names
    "services/web_egress.py": "gateway",
    "services/favicon_resolver.py": "gateway",
    "services/agent_egress_client.py": "gateway",
    "services/web_reader.py": "stack",  # the browser, over CDP
    "services/brave_search.py": "operator",  # Brave's API, where the deployment chose it
    "orchestration/mixins/web_search_mixin.py": "stack",
    "services/sandbox_drain.py": "stack",
    "services/capacity.py": "stack",  # how much room the sandbox has
    "daemons/reconcile_sandbox_billing.py": "stack",  # the sandbox's list of billed sessions
    "daemons/replay_deletions.py": "stack",  # Core's own routes, inside the process
    "services/coding_tool.py": "stack",
    "services/coding_workspaces.py": "stack",
    "services/ingestion/query_client.py": "stack",
    "clients/vector_storage_bridge.py": "stack",
    "orchestration/mixins/delegation_mixin.py": "stack",  # Core's own API
    "services/coding_explore.py": "stack",  # an explorer's Run, on Core's own completions route
    "platform_tools/handlers/code_interpreter/code_execution_client.py": "stack",  # sandbox
    "platform_tools/handlers/computer/shell_command_client.py": "stack",  # sandbox
    "routers/computer_viewer_router.py": "stack",  # sandbox, the shell's viewer relay
    "clients/managed_billing_bridge.py": "operator",
    "clients/platform_tool_billing_bridge.py": "operator",
    "clients/sandbox_billing_bridge.py": "operator",
    "clients/ollama_client.py": "operator",
    "clients/unified_async_client.py": "operator",
    "clients/vllm_raw_stream.py": "operator",
    "services/github_app.py": "operator",
    "services/aws_account_access.py": "operator",  # AWS's sign-in service (spec 009, FR-022)
}
#: What opens an outbound connection, by the module that defines it: HTTP clients and
#: transports, websocket and browser connections, and the MCP SDK's transports (each opens a
#: client of its own when it is given none).
CLIENT_CONSTRUCTORS = frozenset(
    {
        *(
            f"{library}.{name}"
            for library in ("httpx", "httpx2")
            for name in ("AsyncClient", "Client", "AsyncHTTPTransport", "HTTPTransport")
        ),
        *(
            f"requests.{name}"
            for name in (
                "get",
                "post",
                "put",
                "patch",
                "delete",
                "head",
                "request",
                "Session",
            )
        ),
        "aiohttp.ClientSession",
        "urllib.request.urlopen",
        "http.client.HTTPConnection",
        "http.client.HTTPSConnection",
        "websockets.connect",
        "websockets.client.connect",
        "websockets.legacy.client.connect",
        "mcp.client.streamable_http.streamable_http_client",
        "mcp.client.sse.sse_client",
        "boto3.client",
        "boto3.resource",
        "boto3.Session",
        "boto3.session.Session",
    }
)
#: Methods that open a connection, whatever object they are called on (Playwright's).
CLIENT_METHODS = frozenset({"connect_over_cdp"})

#: Addresses that are not public (principle VI): no purpose reaches them as public ones.
NOT_PUBLIC = (
    "10.0.0.5",
    "172.16.0.1",
    "192.168.1.1",  # private
    "100.64.0.1",  # shared
    "127.0.0.1",
    "::1",  # loopback
    "169.254.169.254",
    "fe80::1",  # link-local, the cloud's metadata service included
    "168.63.129.16",  # the cloud host's wire server
    "224.0.0.1",
    "ff02::1",  # multicast
    "0.0.0.0",  # nosec B104 - an address that the plane must refuse, never one it binds
    "::",  # unspecified
    "fd00::1",  # unique local
    "192.0.2.1",
    "198.51.100.7",
    "203.0.113.9",
    "2001:db8::1",  # documentation
    "240.0.0.1",  # reserved
    "::ffff:10.0.0.5",  # IPv4-mapped
    "64:ff9b::10.0.0.5",  # NAT64
    "2002:a00:5::1",  # 6to4
)

#: What a tunnel carries in the proofs: a path, a query, a header and a body that no record may
#: show.
CANARY = (
    b"GET /canary-path?canary-query=1 HTTP/1.1\r\nHost: docs.gateway.test\r\n"
    b"Authorization: Bearer canary-header\r\n\r\n"
)
ANSWER = (
    b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 11\r\n"
    b"Connection: close\r\n\r\ncanary-body"
)


def pseudonym(owner: str) -> str:
    return hashlib.sha256(owner.encode("utf-8")).hexdigest()


def canonical(address: str) -> str:
    return str(ipaddress.ip_address(address))


def wait_for(predicate, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError("the condition did not hold in time")
        time.sleep(0.02)


def records(caplog) -> list[dict]:
    """The plane's record lines, in order."""
    found = []
    for entry_ in list(caplog.records):
        if entry_.name != "agent.egress":
            continue
        message = entry_.getMessage()
        if message.startswith("{"):
            found.append(json.loads(message))
    return found


def wait_records(caplog, count: int) -> list[dict]:
    return wait_for(lambda: len(records(caplog)) >= count and records(caplog))


class Clock:
    """The plane's clock, moved by the test."""

    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def _certificate(directory: Path) -> tuple[str, str]:
    """A certificate that no client trusts: a stand-in with it shows the TLS name asked for."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "stand-in.invalid")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert, private = directory / "cert.pem", directory / "key.pem"
    cert.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return str(cert), str(private)


@pytest.fixture(scope="module")
def untrusted_chain(tmp_path_factory) -> tuple[str, str]:
    return _certificate(tmp_path_factory.mktemp("untrusted"))


# --- the plane in its own loop, with stand-ins for the destinations ------------------------------


class StandIn:
    """One destination on loopback: it notes every byte it receives and every TLS name."""

    def __init__(self, port: int):
        self.port = port
        self.received = bytearray()
        self.connections = 0
        self.names: list[str] = []


class Plane:
    """A real AgentEgressPlane on scratch sockets. Its connections go to stand-ins on loopback:
    ``routes`` maps a pinned address and port to a stand-in's port; anything else is refused,
    as an unreachable destination is. Every connection that it makes is noted, and every name
    that its search socket resolves."""

    def __init__(
        self,
        *,
        bounds: PlaneBounds | None = None,
        mcp_origins: str = "",
        search_hosts: str = "",
        clock=None,
    ):
        self.root = Path(tempfile.mkdtemp(prefix="gw-", dir="/tmp"))
        environ = {
            "AGENT_EGRESS_RUN_DIR": str(self.root / "run"),
            "AGENT_EGRESS_SEARCH_DIR": str(self.root / "search"),
            "PROJECT_DAVID_MCP_PRIVATE_ORIGINS": mcp_origins,
            "AGENT_EGRESS_SEARCH_HOSTS": search_hosts,
        }
        settings = plane_settings_from_env(environ)
        if bounds is not None:
            settings = dataclasses.replace(settings, bounds=bounds)
        self.settings = settings
        self.routes: dict[tuple[str, int], int] = {}
        self.connected: list[tuple[str, int]] = []
        self.resolved: list[str] = []
        #: What the search socket's names resolve to: an address, ``refused`` (an answer that is
        #: not public), or nothing (the name does not resolve).
        self.answers: dict[str, str] = {}
        self.stand_ins: list[StandIn] = []
        self.servers: list[asyncio.AbstractServer] = []
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        options = {"connect": self._connect, "resolve": self._resolve}
        if clock is not None:
            options["clock"] = clock
        self.plane = AgentEgressPlane(settings, **options)
        self.run(self.plane.start())

    @property
    def core_socket(self) -> str:
        return str(self.root / "run" / "core.sock")

    @property
    def search_socket(self) -> str:
        return str(self.root / "search" / "search.sock")

    def run(self, coroutine, timeout: float = 30):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    async def _connect(self, address: str, port: int):
        self.connected.append((address, port))
        target = self.routes.get((address, port))
        if target is None:
            raise ConnectionRefusedError("no stand-in")
        return await asyncio.open_connection("127.0.0.1", target)

    async def _resolve(self, name: str) -> str:
        self.resolved.append(name)
        answer = self.answers.get(name)
        if answer is None:
            raise destinations.Unresolved(name)
        if answer == "refused":
            raise principle_vi.OutboundPolicyError("Destination is not permitted")
        return answer

    def stand_in(
        self,
        address: str,
        port: int,
        *,
        answer: bytes | None = None,
        tls: tuple[str, str] | None = None,
        hold: bool = False,
        linger: float = 0.0,
        flood: int = 0,
    ) -> StandIn:
        """A stand-in for ``address`` and ``port``. By default it reads one request head,
        answers ``answer`` (or a short 200) and closes; with ``tls``, a TLS server that notes the
        name it is asked for; with ``hold``, it echoes what it receives until the tunnel ends;
        with ``linger``, it reads until its client's end and stays open that long; with
        ``flood``, it sends that many bytes at once and then reads until its client's end.
        """

        async def serve(reader, writer):
            stand_in.connections += 1
            try:
                if flood:
                    writer.write(b"x" * flood)
                    await writer.drain()
                if hold or linger or flood:
                    while True:
                        data = await reader.read(65536)
                        if not data:
                            break
                        stand_in.received.extend(data)
                        if hold:
                            writer.write(data)
                            await writer.drain()
                    if linger:
                        await asyncio.sleep(linger)
                    return
                data = await reader.readuntil(b"\r\n\r\n")
                stand_in.received.extend(data)
                writer.write(answer or ANSWER)
                await writer.drain()
            except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError):
                pass
            finally:
                writer.close()

        async def start():
            context = None
            if tls is not None:
                context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
                context.load_cert_chain(*tls)

                def note(_sock, name, _context):
                    stand_in.names.append(name)

                context.sni_callback = note
            server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=context)
            self.servers.append(server)
            return server.sockets[0].getsockname()[1]

        local = self.run(start())
        stand_in = StandIn(local)
        self.routes[(canonical(address), port)] = local
        self.stand_ins.append(stand_in)
        return stand_in

    def stop(self) -> None:
        async def rest():
            for server in self.servers:
                server.close()
            await self.plane.stop()
            tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        try:
            self.run(rest())
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(5)
            if not self.thread.is_alive():
                self.loop.close()
            shutil.rmtree(self.root, ignore_errors=True)


@pytest.fixture
def start_plane():
    started: list[Plane] = []

    def start(**options) -> Plane:
        plane = Plane(**options)
        started.append(plane)
        return plane

    yield start
    for plane in started:
        plane.stop()


@pytest.fixture
def agent_log(caplog):
    caplog.set_level(logging.INFO, logger="agent.egress")
    caplog.set_level(logging.INFO, logger=gateway.__name__)
    return caplog


@pytest.fixture
def dns(monkeypatch):
    """Names that Core's policy resolves, by name: a test says what each answers."""
    answers: dict[str, list[str]] = {}

    async def resolve(host: str, _port: int) -> list[str]:
        if host not in answers:
            raise OSError("no such name")
        return list(answers[host])

    monkeypatch.setattr(principle_vi, "resolve_addresses", resolve)
    monkeypatch.setattr(favicon_resolver, "resolve_addresses", resolve)
    return answers


@pytest.fixture
def no_direct_connection(monkeypatch):
    """Every TCP connection that an HTTP client makes without the plane, noted and refused."""
    made: list[tuple[str, int]] = []

    def spy(core):
        async def connect_tcp(self, host, port, *args, **kwargs):
            made.append((host, port))
            raise core.ConnectError("a direct connection was attempted")

        return connect_tcp

    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", spy(httpcore))
    monkeypatch.setattr(httpcore2.AnyIOBackend, "connect_tcp", spy(httpcore2))
    return made


# --- talking to the plane's sockets by hand -------------------------------------------------------


def core_head(
    address: str,
    port: int = 443,
    *,
    purpose: str = "web",
    origin: str | None = None,
    owner: str = OWNER,
    run: str = RUN,
) -> bytes:
    """Core's head, as Core's client writes it."""
    return head(
        canonical(address),
        port,
        purpose,
        origin or f"https://{WEB_HOST}:{port}",
        pseudonym(owner),
        run,
    )


def raw_head(
    target: str = f"{PUBLIC}:443",
    *,
    method: str = "CONNECT",
    host: str | None = None,
    purpose: str = "web",
    origin: str = f"https://{WEB_HOST}:443",
    owner: str | None = None,
    run: str = RUN,
    drop: str = "",
    extra: bytes = b"",
) -> bytes:
    """A head written field by field, so that one field at a time can be wrong."""
    fields = [
        ("Host", host if host is not None else target),
        ("Gateway-Purpose", purpose),
        ("Gateway-Origin", origin),
        ("Gateway-Owner", owner if owner is not None else pseudonym(OWNER)),
        ("Gateway-Run", run),
    ]
    lines = [f"{method} {target} HTTP/1.1"]
    lines += [f"{name}: {value}" for name, value in fields if name != drop]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8") + extra + b"\r\n"


def search_head(
    target: str = f"{SEARCH_HOST}:443", *, method: str = "CONNECT", extra=b""
):
    """SearxNG's head, as its HTTP client asks a proxy for a tunnel."""
    return (
        f"{method} {target} HTTP/1.1\r\nHost: {target}\r\n".encode() + extra + b"\r\n"
    )


def _read_head(sock: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        try:
            chunk = sock.recv(4096)
        except ConnectionResetError:
            break
        if not chunk:
            break
        data += chunk
    return data


def _read_rest(sock: socket.socket) -> bytes:
    data = b""
    while True:
        try:
            chunk = sock.recv(65536)
        except ConnectionResetError:
            return data
        if not chunk:
            return data
        data += chunk


def open_tunnel(path: str, data: bytes, timeout: float = 10.0):
    """The socket, the plane's answer and any byte that came after it."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    sock.connect(path)
    sock.sendall(data)
    status, sep, early = _read_head(sock).partition(b"\r\n\r\n")
    return sock, status + sep, early


def ask(path: str, data: bytes, payload: bytes = b"", timeout: float = 10.0):
    """One tunnel: the plane's answer, then (once the tunnel is open) ``payload`` written and
    the client's side ended, and everything that came back until the tunnel closed."""
    sock, status, early = open_tunnel(path, data, timeout)
    with sock:
        if status == ESTABLISHED:
            if payload:
                sock.sendall(payload)
            sock.shutdown(socket.SHUT_WR)
        return status, early + _read_rest(sock)


def run_core(coroutine):
    """Core's side, in a loop of its own (the plane has another, in its thread)."""
    return asyncio.run(coroutine)


async def web_read(url: str, *, owner: str | None = OWNER):
    async with PinnedWebEgress(owner_id=owner) as egress:
        return await egress.fetch("GET", url, headers={"Accept": "text/html"})


async def mcp_get(url: str, *, owner: str | None = OWNER):
    transport = McpOutboundTransport(url, owner_id=owner)
    async with httpx2.AsyncClient(transport=transport, timeout=10) as client:
        return await client.get(url)


# ============================================================ INV-GWY-01: Core's side


@pytest.mark.invariant("INV-GWY-01", "INV-TOL-05", "PI-06")
def test_mcp_web_and_favicon_connections_are_tunnels_of_the_plane_to_the_pinned_address(
    start_plane, dns, monkeypatch, agent_log, untrusted_chain
):
    # The operator lists a private MCP origin, for Core and the plane alike.
    origins = json.dumps({f"http://{MCP_HOST}:8080": [OPERATOR_NETWORK]})
    plane = start_plane(mcp_origins=origins)
    web = plane.stand_in(PUBLIC, 80)
    mcp = plane.stand_in(OPERATOR, 8080)
    favicon = plane.stand_in(PUBLIC, 443, tls=untrusted_chain)
    monkeypatch.setenv("PROJECT_DAVID_MCP_PRIVATE_ORIGINS", origins)
    monkeypatch.setenv(gateway.SOCKET_SETTING, plane.core_socket)
    dns[WEB_HOST] = [PUBLIC]
    dns[MCP_HOST] = [OPERATOR]

    async def calls():
        with agent_egress_run(RUN):
            page = await web_read(f"http://{WEB_HOST}/page?q=canary")
            tool = await mcp_get(f"http://{MCP_HOST}:8080/mcp")
            with pytest.raises(httpx.ConnectError) as refused:
                await favicon_resolver._fetch_icon(
                    httpx.URL(f"https://{WEB_HOST}/favicon.ico"), OWNER
                )
        return page, tool, refused.value

    page, tool, refused = run_core(calls())
    assert page.status == 200 and page.body == b"canary-body"
    assert tool.status_code == 200 and tool.text == "canary-body"
    # The original Host, and nothing of the plane's own, reach the stand-ins.
    assert bytes(web.received).startswith(b"GET /page?q=canary HTTP/1.1\r\n")
    assert f"\r\nHost: {WEB_HOST}\r\n".encode() in bytes(web.received)
    assert bytes(mcp.received).startswith(b"GET /mcp HTTP/1.1\r\n")
    assert f"\r\nHost: {MCP_HOST}:8080\r\n".encode() in bytes(mcp.received)
    for stand_in in (web, mcp):
        assert b"CONNECT" not in stand_in.received
        assert b"Gateway-" not in stand_in.received
    # TLS starts on the tunnel with the origin's name, and verifies it: the stand-in's
    # certificate is not trusted, so the favicon is not fetched.
    assert "CERTIFICATE_VERIFY_FAILED" in str(refused)
    assert favicon.names == [WEB_HOST]
    # The plane connected to the pinned addresses, and to nothing else.
    assert sorted(plane.connected) == sorted(
        [(PUBLIC, 80), (OPERATOR, 8080), (PUBLIC, 443)]
    )
    lines = wait_records(agent_log, 3)
    by_purpose = {line["purpose"]: line for line in lines}
    assert set(by_purpose) == {"web", "mcp", "favicon"}
    for purpose, host, kind, port in (
        ("web", WEB_HOST, "public", 80),
        ("mcp", MCP_HOST, "operator", 8080),
        ("favicon", WEB_HOST, "public", 443),
    ):
        line = by_purpose[purpose]
        assert line["owner"] == pseudonym(OWNER) and OWNER not in json.dumps(line)
        assert (line["run"], line["host"], line["address_class"], line["port"]) == (
            RUN,
            host,
            kind,
            port,
        ), line
        assert line["outcome"] == "forwarded" and line["bytes_out"] > 0, line
    assert plane.resolved == []


@pytest.mark.invariant("INV-GWY-01")
def test_without_the_plane_each_call_fails_as_an_unreachable_destination_and_never_connects_directly(
    dns, monkeypatch, agent_log, no_direct_connection
):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    listener.settimeout(0.2)
    port = listener.getsockname()[1]
    # Core's policy pins a loopback address for an operator's origin: a direct connection
    # would reach this listener.
    monkeypatch.setenv(
        "PROJECT_DAVID_MCP_PRIVATE_ORIGINS",
        json.dumps({f"http://{MCP_HOST}:{port}": ["127.0.0.1/32"]}),
    )
    dns[MCP_HOST] = ["127.0.0.1"]
    dns[WEB_HOST] = [PUBLIC]
    monkeypatch.setenv(gateway.SOCKET_SETTING, "/nonexistent/agent-egress/core.sock")
    monkeypatch.setattr(gateway, "_unreachable_logged", [float("-inf")])
    try:
        with pytest.raises(httpx.ConnectError):
            run_core(web_read(f"http://{WEB_HOST}:{port}/"))
        with pytest.raises(httpx2.ConnectError):
            run_core(mcp_get(f"http://{MCP_HOST}:{port}/mcp"))
        with pytest.raises(httpx.ConnectError):
            run_core(
                favicon_resolver._fetch_icon(
                    httpx.URL(f"https://{WEB_HOST}/favicon.ico"), OWNER
                )
            )
        with pytest.raises(socket.timeout):
            listener.accept()
    finally:
        listener.close()
    assert no_direct_connection == []
    # Said once a minute, whatever the number of calls.
    said = [
        r
        for r in agent_log.records
        if r.getMessage() == "agent egress plane unreachable"
    ]
    assert len(said) == 1


@pytest.mark.invariant("INV-GWY-01")
def test_a_connection_without_an_owner_or_to_a_name_is_refused_before_the_plane(
    start_plane, monkeypatch, agent_log
):
    plane = start_plane()
    monkeypatch.setenv(gateway.SOCKET_SETTING, plane.core_socket)

    async def request(client_transport, url):
        async with httpx.AsyncClient(transport=client_transport) as client:
            return await client.get(url)

    transport = gateway.httpx_transport(
        purpose="web", target=("https", WEB_HOST, 443), owner_id=None
    )
    with pytest.raises(
        principle_vi.OutboundPolicyError, match="^Destination is not permitted$"
    ):
        run_core(request(transport, f"https://{PUBLIC}/"))
    # The pool connects to the pinned address, never to a name.
    transport = gateway.httpx_transport(
        purpose="mcp", target=("https", MCP_HOST, 443), owner_id=OWNER
    )
    with pytest.raises(
        principle_vi.OutboundPolicyError, match="^MCP destination is not permitted$"
    ):
        run_core(request(transport, f"https://{MCP_HOST}/"))
    # Nothing reached the plane: no head, no record, no connection.
    time.sleep(0.2)
    assert records(agent_log) == [] and plane.connected == []


@pytest.mark.invariant("INV-GWY-01")
def test_only_the_exact_unsafe_setting_connects_directly_and_core_says_so(
    dns, monkeypatch, caplog
):
    caplog.set_level(logging.INFO, logger=gateway.__name__)
    for value in ("", "1", "yes", "True", "TRUE", "false", "on", "truex"):
        assert gateway.direct_mode({gateway.UNSAFE_SETTING: value}) is False, value
    assert gateway.direct_mode({gateway.UNSAFE_SETTING: "true"}) is True
    gateway.announce_mode({})
    assert gateway.TEXT_DIRECT not in caplog.text

    served = []

    async def answer(reader, writer):
        data = await reader.readuntil(b"\r\n\r\n")
        served.append(data)
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
        )
        await writer.drain()
        writer.close()

    async def direct_call(port):
        server = await asyncio.start_server(answer, "127.0.0.1", port)
        async with server:
            return await mcp_get(f"http://{MCP_HOST}:{port}/mcp")

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    monkeypatch.setenv(
        "PROJECT_DAVID_MCP_PRIVATE_ORIGINS",
        json.dumps({f"http://{MCP_HOST}:{port}": ["127.0.0.1/32"]}),
    )
    dns[MCP_HOST] = ["127.0.0.1"]
    monkeypatch.setenv(gateway.UNSAFE_SETTING, "true")
    gateway.announce_mode()
    assert gateway.TEXT_DIRECT in caplog.text
    response = run_core(direct_call(port))
    assert response.status_code == 200 and len(served) == 1
    assert (
        f"agent egress: a mcp connection to http://{MCP_HOST}:{port} leaves without the plane"
        in caplog.text
    )
    transport = McpOutboundTransport(f"http://{MCP_HOST}:{port}/mcp", owner_id=OWNER)
    assert gateway.is_direct_backend(gateway.backend_of(transport))
    monkeypatch.delenv(gateway.UNSAFE_SETTING)
    transport = McpOutboundTransport(f"http://{MCP_HOST}:{port}/mcp", owner_id=OWNER)
    assert gateway.is_gateway_backend(gateway.backend_of(transport))


def _imported_names(tree: ast.AST) -> dict[str, str]:
    """Each name that a module binds by an import, with the module path it stands for."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    names[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    names[top] = top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _dotted(node: ast.AST) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def client_calls(tree: ast.AST) -> list[tuple[ast.AST, str]]:
    """Every call that opens a client, and every class built on a client's transport, with
    what it stands for: a name that an import gave another name is followed back to it.
    """
    names = _imported_names(tree)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in CLIENT_METHODS
            ):
                found.append((node, node.func.attr))
                continue
            targets = [node.func]
        elif isinstance(node, ast.ClassDef):
            targets = list(node.bases)
        else:
            continue
        for target in targets:
            dotted = _dotted(target)
            if dotted is None:
                continue
            head_, _sep, rest = dotted.partition(".")
            resolved = names.get(head_, head_) + (f".{rest}" if rest else "")
            if resolved in CLIENT_CONSTRUCTORS:
                found.append((node, resolved))
    return found


def outbound_clients(root: Path) -> set[str]:
    """Every module under ``root`` that opens an outbound client, by its path from it."""
    found = set()
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        if relative.split("/")[0] in {
            "egress",
            "gitproxy",
            "agentegress",
            "outbound",
            "cli",
        }:
            continue  # the planes and their core open no client (INV-ARC-04); cli writes files
        if client_calls(ast.parse(path.read_text("utf-8-sig"))):
            found.add(relative)
    return found


@pytest.mark.invariant("INV-GWY-01", "INV-TOL-05", "PI-06")
def test_the_modules_that_open_outbound_clients_are_a_closed_list_and_the_gateway_ones_use_the_plane(
    code_root, tmp_path, monkeypatch
):
    found = outbound_clients(code_root / CORE_SOURCE)
    assert found == set(OUTBOUND_CLIENTS), sorted(found ^ set(OUTBOUND_CLIENTS))
    # The scan cannot be escaped: a module that opens a client anywhere in the tree is found,
    # under any name that an import gives it.
    scratch = tmp_path / "copy"
    (scratch / "services" / "deep").mkdir(parents=True)
    modules = {
        "services/fetcher.py": "import httpx\n\nasync def fetch(url):\n"
        "    async with httpx.AsyncClient() as client:\n"
        "        return await client.get(url)\n",
        "services/renamed.py": "from httpx2 import AsyncClient as Fetcher\n\n"
        "def make():\n    return Fetcher()\n",
        "services/deep/subclass.py": "import httpx as h\n\n"
        "class Transport(h.AsyncHTTPTransport):\n    pass\n",
        "services/sdk.py": "from mcp.client.streamable_http import streamable_http_client\n\n"
        "def open_(url):\n    return streamable_http_client(url)\n",
        "services/plain.py": "import urllib.request\n\n"
        "def get(url):\n    return urllib.request.urlopen(url)\n",
        "services/cloud.py": "import boto3\n\ndef objects():\n    return boto3.client('s3')\n",
        "services/quiet.py": '"""Mentions httpx.AsyncClient() in a docstring only."""\n'
        "import httpx\n\nERRORS = (httpx.HTTPError,)\n",
    }
    for relative, text in modules.items():
        (scratch / relative).write_text(text)
    assert outbound_clients(scratch) == set(modules) - {"services/quiet.py"}
    # In the gateway modules, every client and transport is built through the plane's backend,
    # and the MCP SDK's transport is always given the client that the platform built.
    for relative, kind in OUTBOUND_CLIENTS.items():
        if kind != "gateway":
            continue
        tree = ast.parse((code_root / CORE_SOURCE / relative).read_text("utf-8-sig"))
        for node, called in client_calls(tree):
            if isinstance(node, ast.ClassDef) or called.endswith("HTTPTransport"):
                assert (relative, called) in {
                    ("services/agent_egress_client.py", "httpx.AsyncHTTPTransport"),
                    (
                        "orchestration/mcp_outbound_transport.py",
                        "httpx2.AsyncHTTPTransport",
                    ),
                }, f"{relative}: {called}"
                continue
            assert isinstance(node, ast.Call), relative
            if called.startswith("mcp."):
                given = next(
                    (k.value for k in node.keywords if k.arg == "http_client"), None
                )
                assert (
                    isinstance(given, ast.Name) and given.id == "http_client"
                ), relative
                continue
            assert called in {
                "httpx.AsyncClient",
                "httpx2.AsyncClient",
            }, f"{relative}: {called}"
            transport = next(
                (k.value for k in node.keywords if k.arg == "transport"), None
            )
            assert transport is not None, f"{relative}: a client without the plane"
            built = [transport]
            if isinstance(transport, ast.Name):
                # A transport built before: every value that the module gives that name.
                built = [
                    assigned.value
                    for assigned in ast.walk(tree)
                    if isinstance(assigned, ast.Assign)
                    and any(
                        getattr(t, "id", None) == transport.id for t in assigned.targets
                    )
                ]
                assert built, f"{relative}: {transport.id}"
            for value in built:
                assert isinstance(value, ast.Call) and ast.unparse(value.func) in {
                    "httpx_transport",
                    "McpOutboundTransport",
                }, f"{relative}: {ast.unparse(value)}"
    with pytest.raises(TypeError):
        RemoteMcpClient(f"https://{MCP_HOST}/mcp")  # type: ignore[call-arg]
    # And at run time: the MCP transport's and the web egress's pools use the plane, and a
    # transport whose pool cannot take the plane's backend is refused.
    monkeypatch.delenv(gateway.UNSAFE_SETTING, raising=False)
    transport = McpOutboundTransport(f"https://{MCP_HOST}/mcp", owner_id=OWNER)
    assert gateway.is_gateway_backend(gateway.backend_of(transport))
    egress = PinnedWebEgress(owner_id=OWNER)
    client = egress._client(("https", WEB_HOST, 443))
    assert gateway.is_gateway_backend(gateway.backend_of(client._transport))
    run_core(egress.aclose())
    with pytest.raises(principle_vi.OutboundPolicyError):
        gateway.route(
            SimpleNamespace(_pool=SimpleNamespace(_network_backend=None)),
            purpose="web",
            target=("https", WEB_HOST, 443),
            owner_id=OWNER,
        )


@pytest.mark.invariant("INV-GWY-01")
def test_core_says_at_start_and_at_each_refusal_when_its_clients_cannot_be_routed(
    monkeypatch, caplog
):
    """The routing reads private attributes of httpx and httpcore: when a new version renames
    one, every connection that a tenant or a model directs is refused (it never goes around the
    plane), and Core says why, when it starts and once a minute while it refuses."""
    caplog.set_level(logging.INFO, logger=gateway.__name__)
    monkeypatch.setattr(gateway, "_unroutable_logged", [float("-inf")])

    def said():
        return [r for r in caplog.records if r.getMessage() == gateway.TEXT_UNROUTABLE]

    # As built, both kinds of client take the plane's backend and nothing is said.
    assert gateway.check_routing() is True
    assert said() == []

    def rename_the_backend(core):
        original = core.AsyncConnectionPool.__init__

        def renamed(self, *args, **kwargs):
            original(self, *args, **kwargs)
            self._backend = self.__dict__.pop("_network_backend")

        monkeypatch.setattr(core.AsyncConnectionPool, "__init__", renamed)
        return lambda: monkeypatch.setattr(core.AsyncConnectionPool, "__init__", original)

    # A new httpcore (the web's and the favicons' clients) or a new httpcore2 (MCP's) renames
    # the pool's backend: Core says so at start, once, as an error.
    for core in (httpcore, httpcore2):
        monkeypatch.setattr(gateway, "_unroutable_logged", [float("-inf")])
        caplog.clear()
        restore = rename_the_backend(core)
        assert gateway.check_routing() is False, core.__name__
        (line,) = said()
        assert line.levelno == logging.ERROR and line.name == gateway.__name__
        restore()
        assert gateway.check_routing() is True

    # A new httpx renames the pool of its transport.
    class Renamed(httpx.AsyncHTTPTransport):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._connections = self.__dict__.pop("_pool")

    monkeypatch.setattr(gateway, "_unroutable_logged", [float("-inf")])
    caplog.clear()
    with monkeypatch.context() as broken:
        broken.setattr(httpx, "AsyncHTTPTransport", Renamed)
        assert gateway.check_routing() is False
    assert len(said()) == 1

    # Each refusal keeps today's class and text, says why, and says it once a minute.
    caplog.clear()
    monkeypatch.setattr(gateway, "_unroutable_logged", [float("-inf")])
    cannot = SimpleNamespace(_pool=SimpleNamespace(_network_backend=None))
    for purpose, text in (
        ("web", "Destination is not permitted"),
        ("mcp", "MCP destination is not permitted"),
        ("favicon", "Destination is not permitted"),
    ):
        with pytest.raises(principle_vi.OutboundPolicyError, match=f"^{text}$"):
            gateway.route(
                SimpleNamespace(_pool=SimpleNamespace()),
                purpose=purpose,
                target=("https", WEB_HOST, 443),
                owner_id=OWNER,
            )
    assert len(said()) == 1
    gateway._unroutable_logged[0] = float("-inf")
    with pytest.raises(principle_vi.OutboundPolicyError):
        gateway.route(
            cannot, purpose="web", target=("https", WEB_HOST, 443), owner_id=OWNER
        )
    assert len(said()) == 2


@pytest.mark.invariant("INV-GWY-01")
def test_core_checks_its_routing_when_it_starts():
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    assert gateway.announce_mode in app.router.on_startup
    assert gateway.check_routing in app.router.on_startup


@pytest.mark.invariant("INV-GWY-01")
def test_no_shipped_configuration_sets_the_unsafe_setting(code_root):
    found = every_compose_document(code_root)
    assert found
    for relative, document in found.items():
        assert gateway.UNSAFE_SETTING not in json.dumps(document), relative
    examples = [
        path
        for path in code_root.rglob("*")
        if path.is_file()
        and re.fullmatch(
            r"(\.env|env)(\.[\w-]+)*\.example|[\w-]+\.env\.example", path.name
        )
        and "tests" not in path.relative_to(code_root).parts
    ]
    assert examples
    for path in examples:
        assert gateway.UNSAFE_SETTING not in path.read_text("utf-8"), path


@pytest.mark.invariant("INV-GWY-01", "INV-GWY-04")
def test_core_reports_each_refusal_of_the_plane_with_todays_class_and_text(monkeypatch):
    root = Path(tempfile.mkdtemp(prefix="gw-", dir="/tmp"))
    path = str(root / "core.sock")
    current = {"answer": b""}

    async def fake_plane(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(current["answer"])
        await writer.drain()
        writer.close()

    async def attempt(core, purpose):
        server = await asyncio.start_unix_server(fake_plane, path=path)
        try:
            backend = gateway._BACKENDS[core][0](
                purpose=purpose, origin=f"https://{MCP_HOST}:443", owner=OWNER, run=RUN
            )
            stream = await backend.connect_tcp(PUBLIC, 443, timeout=5)
            await stream.aclose()
        finally:
            server.close()
            await server.wait_closed()

    monkeypatch.setenv(gateway.SOCKET_SETTING, path)
    try:
        for core in (httpcore, httpcore2):
            for purpose in ("mcp", "web", "favicon"):
                refused = principle_vi.OutboundPolicyError
                for outcome, (kind, text) in {
                    BAD_REQUEST: (refused, gateway.REFUSED_TEXT[purpose]),
                    NOT_PERMITTED: (refused, gateway.REFUSED_TEXT[purpose]),
                    BOUND: (refused, gateway.TEXT_BOUND),
                    UNREACHABLE: (core.ConnectError, None),
                    TIMEOUT: (core.ConnectTimeout, None),
                }.items():
                    current["answer"] = refusal(outcome)
                    with pytest.raises(kind) as raised:
                        asyncio.run(attempt(core, purpose))
                    if text is not None:
                        assert str(raised.value) == text, (core, purpose, outcome)
                current["answer"] = b"HTTP/1.1 999 Something else\r\n\r\n"
                with pytest.raises(core.ConnectError):
                    asyncio.run(attempt(core, purpose))
                current["answer"] = ESTABLISHED
                asyncio.run(attempt(core, purpose))
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ============================================================ INV-GWY-02: the plane's checks


@pytest.mark.invariant("INV-GWY-02", "INV-TOL-04")
def test_the_plane_refuses_every_address_that_is_not_public_for_each_purpose(
    start_plane, agent_log
):
    plane = start_plane()
    asked = 0
    for purpose in ("web", "favicon", "mcp"):
        for value in NOT_PUBLIC:
            status, rest = ask(
                plane.core_socket, core_head(value, 443, purpose=purpose)
            )
            asked += 1
            assert (status, rest) == (refusal(NOT_PERMITTED), b""), (purpose, value)
    assert plane.connected == [] and plane.resolved == []
    lines = wait_records(agent_log, asked)
    assert {line["outcome"] for line in lines} == {"not_permitted"}
    assert {line["address_class"] for line in lines} == {"-"}
    assert {line["host"] for line in lines} == {WEB_HOST}


@pytest.mark.invariant("INV-GWY-02", "INV-GWY-04", "INV-TOL-04")
def test_a_public_address_at_the_origins_port_is_forwarded_byte_for_byte(
    start_plane, agent_log
):
    plane = start_plane()
    v4 = plane.stand_in(PUBLIC, 443)
    v6 = plane.stand_in(PUBLIC6, 443)
    plain = plane.stand_in(PUBLIC, 80)
    for purpose in ("web", "favicon", "mcp"):  # MCP over HTTPS to a public address
        assert ask(plane.core_socket, core_head(PUBLIC, purpose=purpose), CANARY) == (
            ESTABLISHED,
            ANSWER,
        ), purpose
    assert ask(plane.core_socket, core_head(PUBLIC6), CANARY) == (ESTABLISHED, ANSWER)
    http = core_head(PUBLIC, 80, origin=f"http://{WEB_HOST}:80")
    assert ask(plane.core_socket, http, CANARY) == (ESTABLISHED, ANSWER)
    # Exactly the client's bytes reached each stand-in: the plane adds nothing and changes
    # nothing, both ways.
    assert bytes(v4.received) == CANARY * 3
    assert bytes(v6.received) == CANARY and bytes(plain.received) == CANARY
    assert sorted(plane.connected) == sorted(
        [(PUBLIC, 443)] * 3 + [(PUBLIC6, 443), (PUBLIC, 80)]
    )
    # Only at the origin's own port.
    for wrong in (
        core_head(PUBLIC, 8443, origin=f"https://{WEB_HOST}:443"),
        core_head(PUBLIC, 443, origin=f"https://{WEB_HOST}:8443"),
        core_head(PUBLIC, 80, origin=f"https://{WEB_HOST}:443"),
    ):
        assert ask(plane.core_socket, wrong) == (refusal(NOT_PERMITTED), b"")
    # MCP to a public address only over HTTPS.
    mcp_http = core_head(PUBLIC, 80, purpose="mcp", origin=f"http://{MCP_HOST}:80")
    assert ask(plane.core_socket, mcp_http) == (refusal(NOT_PERMITTED), b"")
    assert len(plane.connected) == 5 and plane.resolved == []
    lines = wait_records(agent_log, 9)
    forwarded = [line for line in lines if line["outcome"] == "forwarded"]
    assert len(forwarded) == 5
    assert all(line["address_class"] == "public" for line in forwarded)
    # The record holds no path, query, header or body of what the tunnels carried.
    for canary in ("canary-path", "canary-query", "canary-header", "canary-body"):
        assert canary not in agent_log.text


@pytest.mark.invariant("INV-GWY-02", "INV-TOL-04")
def test_an_operators_mcp_origin_reaches_its_own_listed_networks_and_nothing_else(
    start_plane, agent_log
):
    listed = f"http://{MCP_HOST}:8080"
    other = f"https://{OTHER_MCP_HOST}:443"
    plane = start_plane(
        mcp_origins=json.dumps({listed: [OPERATOR_NETWORK], other: ["192.168.50.0/24"]})
    )
    inside = plane.stand_in(OPERATOR, 8080)
    assert ask(
        plane.core_socket,
        core_head(OPERATOR, 8080, purpose="mcp", origin=listed),
        CANARY,
    ) == (ESTABLISHED, ANSWER)
    assert bytes(inside.received) == CANARY
    for refused in (
        # outside the origin's networks, or a public address for a listed origin
        core_head("10.99.1.7", 8080, purpose="mcp", origin=listed),
        core_head(PUBLIC, 8080, purpose="mcp", origin=listed),
        # inside the networks of another origin
        core_head(OPERATOR, 443, purpose="mcp", origin=other),
        core_head(
            OPERATOR, 8080, purpose="mcp", origin=f"http://{OTHER_MCP_HOST}:8080"
        ),
        # at another port than the origin's
        core_head(OPERATOR, 8081, purpose="mcp", origin=listed),
        # for a web read or a favicon, never
        core_head(OPERATOR, 8080, purpose="web", origin=listed),
        core_head(OPERATOR, 8080, purpose="favicon", origin=listed),
    ):
        assert ask(plane.core_socket, refused) == (refusal(NOT_PERMITTED), b""), refused
    assert plane.connected == [(OPERATOR, 8080)]
    lines = wait_records(agent_log, 8)
    assert [
        line["address_class"] for line in lines if line["outcome"] == "forwarded"
    ] == ["operator"]


@pytest.mark.invariant("INV-GWY-02")
def test_loopback_is_refused_even_for_an_origin_whose_listed_networks_hold_it(
    start_plane,
):
    listed = f"http://{MCP_HOST}:8080"
    plane = start_plane(mcp_origins=json.dumps({listed: ["127.0.0.0/8", "::1/128"]}))
    plane.stand_in("127.0.0.1", 8080)
    for address in ("127.0.0.1", "::1"):
        refused = core_head(address, 8080, purpose="mcp", origin=listed)
        assert ask(plane.core_socket, refused) == (refusal(NOT_PERMITTED), b"")
    assert plane.connected == []


@pytest.mark.invariant("INV-GWY-02")
def test_a_head_that_is_not_cores_own_form_is_a_bad_request_and_nothing_is_resolved_or_reached(
    start_plane, agent_log, monkeypatch
):
    plane = start_plane()
    plane.stand_in(PUBLIC, 443)
    owner = pseudonym(OWNER)
    upper6 = "2A00:1450:4001:82A::200E"
    malformed = [
        raw_head(f"{WEB_HOST}:443"),  # a name
        raw_head(f"[{upper6}]:443"),  # an address not in its canonical form
        raw_head("2a00:1450:4001:82a::200e:443"),  # IPv6 without brackets
        raw_head("093.184.215.14:443"),
        raw_head(PUBLIC),  # no port
        raw_head(f"{PUBLIC}:0"),
        raw_head(f"{PUBLIC}:0443"),
        raw_head(f"{PUBLIC}:65536"),
        raw_head(method="GET"),
        raw_head(host=f"{OPERATOR}:443"),  # Host is not the target
        raw_head(drop="Gateway-Run"),
        raw_head(extra=f"Gateway-Owner: {owner}\r\n".encode()),  # twice
        raw_head(
            extra=b"Gateway-Credential: canary-credential\r\n"
        ),  # a header of its own
        raw_head(extra=b"Content-Length: 4\r\n") + b"body",
        raw_head(purpose="search"),
        raw_head(purpose="WEB"),
        raw_head(origin=f"https://{WEB_HOST}:443/canary-path"),
        raw_head(origin=f"https://{WEB_HOST}"),  # the port left out
        raw_head(origin=f"https://user@{WEB_HOST}:443"),
        raw_head(origin="https://DOCS.gateway.test:443"),
        raw_head(origin=f"ftp://{WEB_HOST}:443"),
        raw_head(owner=OWNER),  # the owner's id, not its pseudonym
        raw_head(owner=owner.upper()),
        raw_head(run="run/../canary"),
        raw_head(run="r" * 65),
        raw_head(run=""),
        raw_head() + b"early bytes",  # the client spoke before the answer
        raw_head(extra=b"X-Pad: " + b"a" * 8192 + b"\r\n"),
        "CONNECT 93.184.215.14:443 HTTP/1.1\r\nGateway-Origin: https://d\u00f6cs.test:443\r\n\r\n".encode(),
        b"\x16\x03\x01\x02\x00\x01\x00\x01\xfc\x03\x03\r\n\r\n",  # not HTTP at all
    ]
    for data in malformed:
        assert ask(plane.core_socket, data) == (refusal(BAD_REQUEST), b""), data[:120]
    # A head that does not end in time.
    monkeypatch.setattr(plane_module, "HEAD_SECONDS", 0.3)
    sock, status, early = open_tunnel(
        plane.core_socket, f"CONNECT {PUBLIC}:443 HTTP/1.1\r\n".encode()
    )
    sock.close()
    assert (status, early) == (refusal(BAD_REQUEST), b"")
    assert plane.connected == [] and plane.resolved == []
    lines = wait_records(agent_log, len(malformed) + 1)
    for line in lines:
        assert line["outcome"] == "bad_request"
        assert (
            line["purpose"],
            line["owner"],
            line["run"],
            line["host"],
            line["port"],
        ) == (
            "-",
            "-",
            "-",
            "-",
            None,
        )
    assert "canary" not in agent_log.text


# ============================================================ INV-GWY-03: the plane's process


@pytest.fixture
def start_order(monkeypatch):
    """main() with the kernel's parts stubbed: what it called, in order."""
    calls: list[tuple] = []
    monkeypatch.setattr(entry.logging, "basicConfig", lambda **_kwargs: None)
    monkeypatch.setattr(entry.os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        entry, "install", lambda exceptions=(): calls.append(("install", exceptions))
    )
    monkeypatch.setattr(
        entry,
        "verify",
        lambda exceptions=(), own=(): calls.append(("verify", exceptions, own)),
    )
    monkeypatch.setattr(
        entry,
        "prepare_dir",
        lambda path, user, group: calls.append(("prepare", path, user, group)),
    )
    monkeypatch.setattr(
        entry,
        "drop_privileges",
        lambda user, group: calls.append(("drop", user, group)),
    )
    monkeypatch.setattr(
        entry, "own_addresses", lambda: ("127.0.0.1", "172.18.0.5", "::1")
    )

    async def serve(_settings):
        calls.append(("serve",))

    monkeypatch.setattr(entry, "serve", serve)
    for setting in (
        *settings_module.BOUND_SETTINGS.values(),
        "AGENT_EGRESS_SEARCH_HOSTS",
    ):
        monkeypatch.delenv(setting, raising=False)
    monkeypatch.setenv("AGENT_EGRESS_RUN_DIR", "/run/gw-core")
    monkeypatch.setenv("AGENT_EGRESS_SEARCH_DIR", "/run/gw-search")
    return calls


@pytest.mark.invariant("INV-GWY-03")
def test_the_plane_serves_only_after_its_rules_are_in_place_checked_and_root_given_up(
    start_order, monkeypatch, caplog
):
    monkeypatch.setenv(
        "PROJECT_DAVID_MCP_PRIVATE_ORIGINS",
        json.dumps(
            {
                f"http://{MCP_HOST}:8080": [OPERATOR_NETWORK],
                "https://public.gateway.test:443": ["203.0.114.0/24"],
            }
        ),
    )
    assert entry.main() == 0
    nobody = wall.UNPRIVILEGED
    # Only the private network needs an exception: no rule refuses a public one. The check
    # after the rules knows the plane's own addresses, which no rule can refuse.
    assert start_order == [
        ("install", (OPERATOR_NETWORK,)),
        ("verify", (OPERATOR_NETWORK,), ("127.0.0.1", "172.18.0.5", "::1")),
        ("prepare", "/run/gw-core", *nobody),
        ("prepare", "/run/gw-search", *nobody),
        ("drop", *nobody),
        ("serve",),
    ]
    # Rules that do not check out: it never serves.
    start_order.clear()

    def refuse(exceptions=(), own=()):
        raise wall.WallError("The network rules do not refuse a private destination.")

    monkeypatch.setattr(entry, "verify", refuse)
    assert entry.main() == 2
    assert [call[0] for call in start_order] == ["install"]
    # Not root: nothing is put in place and it never serves.
    start_order.clear()
    monkeypatch.setattr(entry.os, "geteuid", lambda: 1000)
    assert entry.main() == 2 and start_order == []
    assert "must start as root" in caplog.text


@pytest.mark.invariant("INV-GWY-03")
def test_the_check_after_the_rules_passes_over_the_planes_own_addresses_and_nothing_else(
    monkeypatch,
):
    # The operator's MCP server beside the plane on one network (found on a real engine): a
    # neighbour of its exception is the plane's own address, which the kernel's local table
    # reaches before any rule. No packet leaves for it, so it does not stop the plane; any
    # other address that is reached still does.
    own = ("127.0.0.1", "172.18.0.3")
    reached: list = []

    def refused(address: str) -> bool:
        ip = ipaddress.ip_address(address)
        return address not in own and not any(ip in network for network in reached)

    monkeypatch.setattr(wall, "refused", refused)
    exceptions = ("172.18.0.2/32",)
    reached[:] = [ipaddress.ip_network(exceptions[0])]
    with pytest.raises(wall.WallError):
        wall.verify(exceptions=exceptions)
    wall.verify(exceptions=exceptions, own=own)
    # Its own addresses excuse nothing else: the exception's other neighbour, or a refused
    # network's edge, that is reached still stops it.
    for wider in ("172.18.0.1/32", "10.0.0.0/8", "172.18.0.0/16"):
        reached[:] = [ipaddress.ip_network(n) for n in (exceptions[0], wider)]
        with pytest.raises(wall.WallError):
            wall.verify(exceptions=exceptions, own=own)


@pytest.mark.invariant("INV-GWY-03")
def test_the_plane_does_not_start_with_a_network_its_rules_cannot_let_through_or_its_own(
    start_order, monkeypatch, caplog
):
    for networks, text in (
        (["169.254.0.0/16"], entry.TEXT_EXCEPTIONS),  # link-local: never an exception
        (["10.0.0.0/7"], entry.TEXT_EXCEPTIONS),  # wider than the private ranges
        (
            [f"10.{i}.0.0/16" for i in range(wall.MAX_EXCEPTIONS + 1)],
            entry.TEXT_EXCEPTIONS,
        ),
        (["172.18.0.0/16"], entry.TEXT_OWN),  # the plane's own network
        (["127.0.0.0/8"], entry.TEXT_OWN),  # its loopback
        (["::1/128"], entry.TEXT_OWN),
    ):
        caplog.clear()
        start_order.clear()
        monkeypatch.setenv(
            "PROJECT_DAVID_MCP_PRIVATE_ORIGINS",
            json.dumps({f"http://{MCP_HOST}:8080": networks}),
        )
        assert entry.main() == 2, networks
        assert start_order == [], networks
        assert text in caplog.text, networks
    # Its own addresses that it cannot read: it does not start.
    caplog.clear()
    monkeypatch.setenv(
        "PROJECT_DAVID_MCP_PRIVATE_ORIGINS",
        json.dumps({f"http://{MCP_HOST}:8080": [OPERATOR_NETWORK]}),
    )

    def unreadable():
        raise OSError("no /proc")

    monkeypatch.setattr(entry, "own_addresses", unreadable)
    assert entry.main() == 2 and start_order == []
    assert entry.TEXT_ADDRESSES in caplog.text


@pytest.mark.invariant("INV-GWY-03")
def test_the_plane_reads_its_own_addresses_from_the_kernel(tmp_path):
    fib_trie = tmp_path / "fib_trie"
    fib_trie.write_text(
        "Main:\n"
        "  +-- 0.0.0.0/0 3 0 5\n"
        "     |-- 0.0.0.0\n"
        "        /0 universe UNICAST\n"
        "     +-- 127.0.0.0/8 2 0 2\n"
        "        |-- 127.0.0.1\n"
        "           /32 host LOCAL\n"
        "        |-- 127.255.255.255\n"
        "           /32 link BROADCAST\n"
        "     +-- 172.18.0.0/16 2 0 2\n"
        "        |-- 172.18.0.5\n"
        "           /32 host LOCAL\n"
        "Local:\n"
        "  +-- 0.0.0.0/0 3 0 5\n"
        "        |-- 127.0.0.1\n"
        "           /32 host LOCAL\n"
    )
    if_inet6 = tmp_path / "if_inet6"
    if_inet6.write_text(
        "00000000000000000000000000000001 01 80 10 80       lo\n"
        "fd00000000000000004201fffeac1205 02 40 00 80     eth0\n"
    )
    found = entry.own_addresses(str(fib_trie), str(if_inet6))
    assert found == ("127.0.0.1", "172.18.0.5", "::1", "fd00::42:1ff:feac:1205")
    settings = plane_settings_from_env(
        {
            "PROJECT_DAVID_MCP_PRIVATE_ORIGINS": json.dumps(
                {f"http://{MCP_HOST}:8080": ["fd00::/64"]}
            )
        }
    )
    with pytest.raises(PlaneConfigError, match=re.escape(entry.TEXT_OWN)):
        entry.refuse_own_addresses(settings, found)
    entry.refuse_own_addresses(settings, ("127.0.0.1", "172.18.0.5", "::1"))
    # A kernel without IPv6 has no IPv6 address.
    assert entry.own_addresses(str(fib_trie), str(tmp_path / "none")) == (
        "127.0.0.1",
        "172.18.0.5",
    )


@pytest.mark.invariant("INV-GWY-03")
def test_the_plane_serves_only_on_its_two_unix_sockets_which_its_clients_may_use_but_not_list(
    start_plane,
):
    plane = start_plane()
    families = [
        sock.family for server in plane.plane.servers for sock in server.sockets
    ]
    assert families == [socket.AF_UNIX, socket.AF_UNIX]
    for directory, path in (
        (plane.settings.run_dir, plane.core_socket),
        (plane.settings.search_dir, plane.search_socket),
    ):
        assert stat.S_IMODE(os.stat(directory).st_mode) == 0o711
        info = os.stat(path)
        assert stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o666
    # Its defaults: the volumes that the compose files mount.
    defaults = plane_settings_from_env({})
    assert (defaults.run_dir, defaults.search_dir) == (
        "/run/agent-egress",
        "/run/agent-egress-search",
    )
    assert gateway.DEFAULT_SOCKET == "/run/agent-egress/core.sock"
    assert (
        relay_module.search_socket_from_env({})
        == "/run/agent-egress-search/search.sock"
    )
    # And its connections: to the numeric address, with no name resolved.
    assert AgentEgressPlane(defaults).connect is open_destination


@pytest.mark.invariant("INV-GWY-03", "INV-GWY-04")
def test_the_planes_settings_are_its_own_and_a_bad_one_is_named_never_quoted():
    assert plane_settings_from_env({}).bounds == PlaneBounds()
    assert (
        plane_settings_from_env(
            {"AGENT_EGRESS_OWNER_TUNNELS": "7"}
        ).bounds.owner_tunnels
        == 7
    )
    for setting in settings_module.BOUND_SETTINGS.values():
        for value in ("0", "-12345", "abc12345", "1.5", "12345x", "00"):
            with pytest.raises(PlaneConfigError) as raised:
                plane_settings_from_env({setting: value})
            assert setting in str(raised.value), (setting, value)
            assert value.strip("0") == "" or value not in str(raised.value), (
                setting,
                value,
            )
    for environ, setting in (
        ({"AGENT_EGRESS_RUN_DIR": "relative/canary"}, "AGENT_EGRESS_RUN_DIR"),
        ({"AGENT_EGRESS_SEARCH_DIR": "canary"}, "AGENT_EGRESS_SEARCH_DIR"),
        (
            {
                "AGENT_EGRESS_RUN_DIR": "/run/a",
                "AGENT_EGRESS_SEARCH_DIR": "/run/a/canary",
            },
            "AGENT_EGRESS_RUN_DIR",
        ),
        (
            {
                "AGENT_EGRESS_RUN_DIR": "/run/b/canary",
                "AGENT_EGRESS_SEARCH_DIR": "/run/b",
            },
            "AGENT_EGRESS_RUN_DIR",
        ),
        ({"AGENT_EGRESS_SEARCH_HOSTS": "*.canary.test"}, "AGENT_EGRESS_SEARCH_HOSTS"),
        (
            {"AGENT_EGRESS_SEARCH_HOSTS": "https://canary.test"},
            "AGENT_EGRESS_SEARCH_HOSTS",
        ),
        (
            {
                "AGENT_EGRESS_SEARCH_HOSTS": " ".join(
                    f"h{i}.canary.test" for i in range(257)
                )
            },
            "AGENT_EGRESS_SEARCH_HOSTS",
        ),
        (
            {"PROJECT_DAVID_MCP_PRIVATE_ORIGINS": '{"canary": 1}'},
            "PROJECT_DAVID_MCP_PRIVATE_ORIGINS",
        ),
    ):
        with pytest.raises(PlaneConfigError) as raised:
            plane_settings_from_env(environ)
        assert setting in str(raised.value) and "canary" not in str(
            raised.value
        ), environ
    hosts = plane_settings_from_env(
        {"AGENT_EGRESS_SEARCH_HOSTS": "a.test, b.test c.test"}
    )
    assert hosts.search_hosts == {"a.test", "b.test", "c.test"}
    # The last entry of an origin wins, as in Core.
    origins = plane_settings_from_env(
        {
            "PROJECT_DAVID_MCP_PRIVATE_ORIGINS": (
                '{"http://tools.gateway.test:8080": ["10.1.0.0/24"], '
                '"HTTP://TOOLS.gateway.test:8080/": ["10.2.0.0/24"]}'
            )
        }
    )
    assert origins.networks_of(f"http://{MCP_HOST}:8080") == (
        ipaddress.ip_network("10.2.0.0/24"),
    )


def names_the_plane_reads(code_root: Path) -> set[str]:
    """The plane's settings, as its settings module reads them."""
    text = (code_root / CORE_SOURCE / "agentegress" / "settings.py").read_text("utf-8")
    return set(re.findall(r'"(AGENT_EGRESS_[A-Z_]+)"', text)) | set(
        re.findall(r'environ\.get\(\s*"([A-Z_]+)"', text)
    )


def _networks(service: dict) -> list[str]:
    networks = (service or {}).get("networks") or []
    return list(networks) if isinstance(networks, (list, dict)) else []


def _volumes(service: dict) -> list[str]:
    return [str(volume) for volume in (service or {}).get("volumes") or []]


def _environment(service: dict) -> dict[str, str | None]:
    """A service's environment by name: a value, or None for a name passed through."""
    environment = (service or {}).get("environment") or []
    if isinstance(environment, dict):
        return {str(k): (None if v is None else str(v)) for k, v in environment.items()}
    found: dict[str, str | None] = {}
    for item in environment:
        name, sep, value = str(item).partition("=")
        found[name] = value if sep else None
    return found


def members(document: dict, network: str) -> set[str]:
    return {
        name
        for name, service in (document.get("services") or {}).items()
        if network in _networks(service)
    }


def gateway_documents(code_root: Path) -> dict[str, dict]:
    """Every shipped compose file and generator that starts the browser or SearxNG (whole
    stacks only), and the list of files that these checks expect among them."""
    found = {
        relative: document
        for relative, document in every_compose_document(code_root).items()
        if {"browser", "searxng"} & set(document.get("services") or {})
    }
    expected = {
        relative for relative in COMPOSE_SOURCES if (code_root / relative).is_file()
    }
    assert expected and expected <= set(found), sorted(expected - set(found))
    return found


@pytest.mark.invariant("INV-GWY-03")
def test_every_compose_file_runs_the_plane_alone_on_its_own_network_with_its_own_settings(
    code_root,
):
    reads = names_the_plane_reads(code_root)
    assert {
        "AGENT_EGRESS_RUN_DIR",
        "AGENT_EGRESS_SEARCH_DIR",
        "AGENT_EGRESS_SEARCH_HOSTS",
        "AGENT_EGRESS_OWNER_TUNNELS",
        "AGENT_EGRESS_TUNNELS",
        "PROJECT_DAVID_MCP_PRIVATE_ORIGINS",
    } <= reads
    for relative, document in gateway_documents(code_root).items():
        services = document["services"]
        plane = services.get(PLANE_SERVICE)
        assert plane, f"{relative}: no agent egress plane"
        assert plane.get("entrypoint") == [
            "python",
            "-m",
            "src.api.entities_api.agentegress",
        ]
        image = str(plane.get("image") or "")
        build = plane.get("build") or {}
        assert "projectdavid-core-api" in image or build.get("dockerfile") == (
            "docker/api/Dockerfile"
        ), relative
        assert plane.get("user") == "0:0", relative
        assert plane.get("cap_drop") == ["ALL"], relative
        assert set(plane.get("cap_add") or []) == PLANE_CAPABILITIES, relative
        assert "no-new-privileges:true" in (plane.get("security_opt") or []), relative
        assert plane.get("read_only") is True, relative
        for key in ("env_file", "ports", "expose", "network_mode", "extra_hosts", "privileged",
                    "devices", "pid", "ipc"):  # fmt: skip
            assert key not in plane, f"{relative}: {key}"
        environment = _environment(plane)
        assert (
            set(environment) == reads
        ), f"{relative}: {sorted(set(environment) ^ reads)}"
        assert all(value is None for value in environment.values()), relative
        assert _networks(plane) == [PLANE_NETWORK], relative
        network = (document.get("networks") or {}).get(PLANE_NETWORK) or {}
        assert network.get("driver") == "bridge" and not network.get(
            "internal"
        ), relative
        assert "external" not in network and "name" not in network, relative
        assert members(document, PLANE_NETWORK) == {PLANE_SERVICE}, relative
        assert plane.get("dns") and all(
            ipaddress.ip_address(server).is_global for server in plane["dns"]
        ), f"{relative}: the plane resolves with the host's resolver"
        # Its two volumes: each mounted by the plane and its one client, nobody else.
        mounts = {name: _volumes(service) for name, service in services.items()}
        assert mounts[PLANE_SERVICE] == [
            f"{CORE_VOLUME}:/run/agent-egress",
            f"{SEARCH_VOLUME}:/run/agent-egress-search",
        ], relative
        for volume, client, target in (
            (CORE_VOLUME, "api", "/run/agent-egress"),
            (SEARCH_VOLUME, RELAY_SERVICE, "/run/agent-egress-search"),
        ):
            mounted = {
                name: [v for v in found if v.split(":")[0] == volume]
                for name, found in mounts.items()
            }
            assert {name for name, found in mounted.items() if found} == {
                PLANE_SERVICE,
                client,
            }, f"{relative}: {volume}"
            assert mounted[client] == [f"{volume}:{target}"], f"{relative}: {client}"
            assert volume in (document.get("volumes") or {}), relative
        # Core's API starts after the plane and never connects around it.
        api = services["api"]
        assert PLANE_SERVICE in (api.get("depends_on") or {}), relative
        assert gateway.UNSAFE_SETTING not in _environment(api), relative
        # SearxNG's relay: in SearxNG's namespace, unprivileged, with the search volume only.
        relay = services.get(RELAY_SERVICE)
        assert relay, f"{relative}: no relay for SearxNG"
        assert relay.get("network_mode") == "service:searxng", relative
        assert relay.get("entrypoint") == [
            "python",
            "-m",
            "src.api.entities_api.agentegress.relay",
        ], relative
        assert relay.get("user") == "65534:65534", relative
        assert relay.get("cap_drop") == ["ALL"] and not relay.get("cap_add"), relative
        assert "no-new-privileges:true" in (relay.get("security_opt") or []), relative
        assert relay.get("read_only") is True, relative
        assert _environment(relay) == {"AGENT_EGRESS_SEARCH_DIR": None}, relative
        for key in (
            "env_file",
            "ports",
            "expose",
            "networks",
            "extra_hosts",
            "privileged",
        ):
            assert key not in relay, f"{relative}: relay {key}"


@pytest.mark.invariant("INV-GWY-03")
def test_no_other_compose_file_runs_the_plane_or_the_relay_or_touches_their_volumes(
    code_root,
):
    checked = gateway_documents(code_root)
    for relative, document in every_compose_document(code_root).items():
        if relative in checked:
            continue
        services = document.get("services") or {}
        assert PLANE_SERVICE not in services and RELAY_SERVICE not in services, relative
        for name, service in services.items():
            service = service or {}
            command = str(service.get("entrypoint") or "") + str(
                service.get("command") or ""
            )
            assert "agentegress" not in command, f"{relative}: {name}"
            assert PLANE_NETWORK not in _networks(service), f"{relative}: {name}"
            volumes = {volume.split(":")[0] for volume in _volumes(service)}
            assert not {CORE_VOLUME, SEARCH_VOLUME} & volumes, f"{relative}: {name}"


# ============================================================ INV-GWY-04: bounds and the record


@pytest.mark.invariant("INV-GWY-04")
def test_tunnels_are_bounded_per_owner_per_run_and_in_all_before_they_open(
    start_plane, agent_log
):
    clock = Clock()
    plane = start_plane(
        bounds=PlaneBounds(
            owner_tunnels=2,
            owner_tunnels_per_minute=600,
            run_tunnels=2,
            tunnels=4,
            search_tunnels=64,
        ),
        clock=clock,
    )
    plane.stand_in(PUBLIC, 443, hold=True)
    held: list[socket.socket] = []

    def attempt(owner: str, run: str) -> bytes:
        clock.now += 1.0  # a second between refusals: each has its own line
        sock, status, _early = open_tunnel(
            plane.core_socket, core_head(PUBLIC, owner=owner, run=run)
        )
        if status == ESTABLISHED:
            held.append(sock)
        else:
            sock.close()
        return status

    try:
        assert attempt(OWNER, "run_A") == ESTABLISHED
        assert attempt(OWNER, "run_B") == ESTABLISHED
        assert attempt(OWNER, "-") == refusal(BOUND)  # the owner's two are open
        assert attempt(OTHER_OWNER, "run_A") == ESTABLISHED
        assert attempt(THIRD_OWNER, "run_A") == refusal(BOUND)  # the Run's two are open
        assert attempt(THIRD_OWNER, "-") == ESTABLISHED  # outside a Run
        assert attempt(FOURTH_OWNER, "-") == refusal(BOUND)  # four are open in all
        # A tunnel that ends gives its place back.
        held.pop(0).close()
        wait_for(
            lambda: any(line["outcome"] == "forwarded" for line in records(agent_log))
        )
        assert attempt(OWNER, "run_C") == ESTABLISHED
    finally:
        for sock in held:
            sock.close()
    refused = [line for line in records(agent_log) if line["outcome"] == "bound"]
    assert [(line["owner"], line["run"]) for line in refused] == [
        (pseudonym(OWNER), "-"),
        (pseudonym(THIRD_OWNER), "run_A"),
        (pseudonym(FOURTH_OWNER), "-"),
    ]
    assert all(
        line["address_class"] == "public" and "count" not in line for line in refused
    )
    assert plane.connected.count((PUBLIC, 443)) == 5


@pytest.mark.invariant("INV-GWY-04")
def test_an_owners_tunnels_per_minute_are_bounded(start_plane):
    clock = Clock()
    plane = start_plane(
        bounds=dataclasses.replace(PlaneBounds(), owner_tunnels_per_minute=2),
        clock=clock,
    )
    plane.stand_in(PUBLIC, 443)
    for _ in range(2):
        assert ask(plane.core_socket, core_head(PUBLIC), CANARY) == (
            ESTABLISHED,
            ANSWER,
        )
    clock.now += 59.0
    assert ask(plane.core_socket, core_head(PUBLIC), CANARY) == (refusal(BOUND), b"")
    # Another owner is not bounded by this one's minute.
    other = core_head(PUBLIC, owner=OTHER_OWNER)
    assert ask(plane.core_socket, other, CANARY) == (ESTABLISHED, ANSWER)
    clock.now += 1.0
    assert ask(plane.core_socket, core_head(PUBLIC), CANARY) == (ESTABLISHED, ANSWER)


@pytest.mark.invariant("INV-GWY-04")
def test_a_tunnel_past_its_bytes_its_life_or_its_idle_time_is_cut(
    start_plane, agent_log, monkeypatch
):
    plane = start_plane()
    limits = TunnelLimits(bytes_in=1000, bytes_out=200, lifetime=120.0, idle=30.0)
    monkeypatch.setitem(plane_module.TUNNEL_LIMITS, "web", limits)
    # More bytes out than the purpose allows: none of the excess reaches the destination.
    out = plane.stand_in(PUBLIC, 443, hold=True)
    status, back = ask(plane.core_socket, core_head(PUBLIC), b"o" * 300)
    assert status == ESTABLISHED and len(out.received) <= 200 and len(back) <= 200
    # More bytes back than the purpose allows: the client gets no more than the bound.
    plane.stand_in(PUBLIC, 8443, flood=5000)
    status, back = ask(plane.core_socket, core_head(PUBLIC, 8443))
    assert status == ESTABLISHED and len(back) <= 1000
    lines = wait_records(agent_log, 2)
    assert [line["outcome"] for line in lines] == ["cut", "cut"]
    assert lines[0]["bytes_out"] > 200 and lines[1]["bytes_in"] > 1000
    # Its life.
    monkeypatch.setitem(
        plane_module.TUNNEL_LIMITS, "web", dataclasses.replace(limits, lifetime=0.4)
    )
    plane.stand_in(PUBLIC, 9443, hold=True)
    sock, status, _early = open_tunnel(plane.core_socket, core_head(PUBLIC, 9443))
    with sock:
        assert status == ESTABLISHED and _read_rest(sock) == b""
    line = wait_records(agent_log, 3)[2]
    assert line["outcome"] == "cut" and line["seconds"] >= 0.4
    # Idle with both sides open.
    monkeypatch.setitem(
        plane_module.TUNNEL_LIMITS, "web", dataclasses.replace(limits, idle=0.3)
    )
    sock, status, _early = open_tunnel(plane.core_socket, core_head(PUBLIC, 9443))
    with sock:
        assert status == ESTABLISHED and _read_rest(sock) == b""
    assert wait_records(agent_log, 4)[3]["outcome"] == "cut"
    # Idle once one side has ended: the exchange was over, the tunnel was forwarded.
    plane.stand_in(PUBLIC, 10443, linger=3.0)
    status, _back = ask(plane.core_socket, core_head(PUBLIC, 10443), CANARY)
    assert status == ESTABLISHED
    assert wait_records(agent_log, 5)[4]["outcome"] == "forwarded"


@pytest.mark.invariant("INV-GWY-04")
def test_each_tunnel_is_recorded_once_with_its_fields_and_nothing_it_carried(
    start_plane, agent_log
):
    plane = start_plane()
    plane.stand_in(PUBLIC, 443)
    assert ask(plane.core_socket, core_head(PUBLIC), CANARY) == (ESTABLISHED, ANSWER)
    (line,) = wait_records(agent_log, 1)
    seconds = line.pop("seconds")
    assert isinstance(seconds, float) and 0 <= seconds < 10
    assert line == {
        "event": "agent_egress_tunnel",
        "plane": "agent",
        "purpose": "web",
        "owner": pseudonym(OWNER),
        "run": RUN,
        "host": WEB_HOST,
        "address_class": "public",
        "port": 443,
        "outcome": "forwarded",
        "bytes_in": len(ANSWER),
        "bytes_out": len(CANARY),
    }
    time.sleep(0.1)
    assert len(records(agent_log)) == 1
    for canary in (
        "canary-path",
        "canary-query",
        "canary-header",
        "canary-body",
        OWNER,
    ):
        assert canary not in agent_log.text


@pytest.mark.invariant("INV-GWY-04")
def test_refusals_over_a_bound_keep_one_line_a_second_with_their_count(
    start_plane, agent_log
):
    clock = Clock()
    plane = start_plane(
        bounds=dataclasses.replace(PlaneBounds(), tunnels=1), clock=clock
    )
    plane.stand_in(PUBLIC, 443, hold=True)
    sock, status, _early = open_tunnel(plane.core_socket, core_head(PUBLIC))
    with sock:
        assert status == ESTABLISHED
        for _ in range(5):
            assert ask(plane.core_socket, core_head(PUBLIC, owner=OTHER_OWNER)) == (
                refusal(BOUND),
                b"",
            )
        clock.now += 1.0
        assert ask(plane.core_socket, core_head(PUBLIC, owner=OTHER_OWNER)) == (
            refusal(BOUND),
            b"",
        )
    lines = [line for line in wait_records(agent_log, 2) if line["outcome"] == "bound"]
    assert len(lines) == 2
    assert "count" not in lines[0] and lines[1]["count"] == 5


@pytest.mark.invariant("INV-GWY-04")
def test_each_owners_refusals_are_counted_apart_and_none_is_lost(
    start_plane, agent_log
):
    plane = start_plane(
        bounds=dataclasses.replace(PlaneBounds(), tunnels=1), clock=Clock()
    )
    plane.stand_in(PUBLIC, 443, hold=True)
    sock, status, _early = open_tunnel(plane.core_socket, core_head(PUBLIC))
    with sock:
        assert status == ESTABLISHED
        for owner in (OTHER_OWNER, THIRD_OWNER):
            for _ in range(3):
                assert ask(plane.core_socket, core_head(PUBLIC, owner=owner)) == (
                    refusal(BOUND),
                    b"",
                )
    # the second of the fixed clock never ends: the plane writes the rest as it stops
    plane.run(plane.plane.stop())
    counted = collections.Counter()
    for line in records(agent_log):
        if line["outcome"] == "bound":
            counted[line["owner"]] += line.get("count", 1)
    assert counted == {pseudonym(OTHER_OWNER): 3, pseudonym(THIRD_OWNER): 3}


# ============================================================ INV-GWY-05: SearxNG's way out


@pytest.mark.invariant("INV-GWY-05")
def test_the_search_socket_forwards_only_connect_to_port_443_of_a_listed_name_it_resolves_itself(
    start_plane, agent_log
):
    plane = start_plane(search_hosts=f"{SEARCH_HOST} www.bing.com")
    plane.answers.update({SEARCH_HOST: PUBLIC, "www.bing.com": "refused"})
    upstream = plane.stand_in(PUBLIC, 443)
    assert ask(plane.search_socket, search_head(), CANARY) == (ESTABLISHED, ANSWER)
    assert bytes(upstream.received) == CANARY
    assert plane.resolved == [SEARCH_HOST] and plane.connected == [(PUBLIC, 443)]
    for data, outcome in (
        (search_head("evil.gateway.test:443"), NOT_PERMITTED),  # not on the list
        (search_head("SEARCH.YAHOO.COM:443"), NOT_PERMITTED),  # not the exact name
        (search_head(f"{PUBLIC}:443"), NOT_PERMITTED),  # an address, not a listed name
        (search_head(f"{SEARCH_HOST}:80"), NOT_PERMITTED),
        (search_head(f"{SEARCH_HOST}:4443"), NOT_PERMITTED),
        (search_head(f"http://{SEARCH_HOST}/", method="GET"), NOT_PERMITTED),
        (search_head(f"{SEARCH_HOST}:443", method="POST"), NOT_PERMITTED),
        (search_head(extra=f"Host: {SEARCH_HOST}:443\r\n".encode()), BAD_REQUEST),
        (search_head(extra=b"Content-Length: 4\r\n") + b"body", BAD_REQUEST),
        (search_head() + b"early bytes", BAD_REQUEST),
    ):
        assert ask(plane.search_socket, data) == (refusal(outcome), b""), data
    assert plane.resolved == [SEARCH_HOST], "a refused head resolved a name"
    # A listed name whose answer is not public, or that does not resolve.
    assert ask(plane.search_socket, search_head("www.bing.com:443")) == (
        refusal(NOT_PERMITTED),
        b"",
    )
    plane.answers.pop(SEARCH_HOST)
    assert ask(plane.search_socket, search_head()) == (refusal(UNREACHABLE), b"")
    assert plane.connected == [(PUBLIC, 443)]
    lines = wait_records(agent_log, 13)
    first = lines[0]
    first.pop("seconds")
    assert first == {
        "event": "agent_egress_tunnel",
        "plane": "agent",
        "purpose": "search",
        "owner": "-",
        "run": "-",
        "host": SEARCH_HOST,
        "address_class": "public",
        "port": 443,
        "outcome": "forwarded",
        "bytes_in": len(ANSWER),
        "bytes_out": len(CANARY),
    }
    assert [line["outcome"] for line in lines[-2:]] == ["not_permitted", "unreachable"]


@pytest.mark.invariant("INV-GWY-05")
def test_the_search_socket_is_bounded_and_resolves_with_principle_vi(
    start_plane, monkeypatch
):
    plane = start_plane(bounds=dataclasses.replace(PlaneBounds(), search_tunnels=1))
    plane.answers[SEARCH_HOST] = PUBLIC
    plane.stand_in(PUBLIC, 443, hold=True)
    sock, status, _early = open_tunnel(plane.search_socket, search_head())
    with sock:
        assert status == ESTABLISHED
        assert ask(plane.search_socket, search_head()) == (refusal(BOUND), b"")
    # The plane's own resolver: every answer of the name public, or the name is refused.
    assert DEFAULT_SEARCH_HOSTS == (
        "search.yahoo.com",
        "www.bing.com",
        "www.youtube.com",
    )
    assert AgentEgressPlane(plane_settings_from_env({})).resolve is public_destination
    answers = {
        "public.gateway.test": [PUBLIC6, PUBLIC],
        "mixed.gateway.test": [PUBLIC, "10.0.0.5"],
        "metadata.gateway.test": ["169.254.169.254"],
    }

    async def resolve(host, _port):
        if host not in answers:
            raise OSError("no such name")
        return answers[host]

    monkeypatch.setattr(principle_vi, "resolve_addresses", resolve)
    assert asyncio.run(public_destination("public.gateway.test")) == PUBLIC
    for name in ("mixed.gateway.test", "metadata.gateway.test"):
        with pytest.raises(principle_vi.OutboundPolicyError):
            asyncio.run(public_destination(name))
    with pytest.raises(destinations.Unresolved):
        asyncio.run(public_destination("missing.gateway.test"))


@pytest.mark.invariant("INV-GWY-05")
def test_the_relay_passes_searxngs_bytes_to_the_search_socket_and_nothing_else(
    monkeypatch, caplog
):
    caplog.set_level(logging.INFO, logger="agent.egress.relay")
    root = Path(tempfile.mkdtemp(prefix="gw-", dir="/tmp"))
    path = str(root / "search.sock")
    clock = Clock()

    async def scenario():
        received = bytearray()

        async def plane_side(reader, writer):
            received.extend(await reader.readuntil(b"\r\n\r\n"))
            writer.write(ESTABLISHED + b"from the plane")
            await writer.drain()
            writer.close()

        server = await asyncio.start_unix_server(plane_side, path=path)
        relay = relay_module.Relay(path, clock=clock)
        front = await asyncio.start_server(relay.handle, "127.0.0.1", 0)
        port = front.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(search_head())
        await writer.drain()
        answer = await reader.read()
        writer.close()
        server.close()
        # Without the plane: each connection ends at once, and the relay says so once a
        # minute.
        os.unlink(path)
        ended = []
        for step in (0.0, 1.0, 60.0):
            clock.now += step
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            ended.append(await asyncio.wait_for(reader.read(), 5))
            writer.close()
        front.close()
        return bytes(received), answer, ended

    try:
        received, answer, ended = asyncio.run(scenario())
    finally:
        shutil.rmtree(root, ignore_errors=True)
    assert received == search_head()
    assert answer == ESTABLISHED + b"from the plane"
    assert ended == [b"", b"", b""]
    said = [
        r
        for r in caplog.records
        if r.getMessage() == "The relay cannot reach the agent egress plane."
    ]
    assert len(said) == 2
    # It listens where SearxNG's settings send its connections, in SearxNG's namespace only,
    # and it never runs as root.
    assert (relay_module.LISTEN_HOST, relay_module.LISTEN_PORT) == ("127.0.0.1", 3128)
    monkeypatch.setattr(relay_module.logging, "basicConfig", lambda **_kwargs: None)
    served = []

    async def serve(path):
        served.append(path)

    monkeypatch.setattr(relay_module, "serve", serve)
    monkeypatch.delenv("AGENT_EGRESS_SEARCH_DIR", raising=False)
    monkeypatch.setattr(relay_module.os, "geteuid", lambda: 65534)
    assert relay_module.main() == 0 and served == [
        "/run/agent-egress-search/search.sock"
    ]
    monkeypatch.setattr(relay_module.os, "geteuid", lambda: 0)
    assert relay_module.main() == 2 and len(served) == 1
    assert "runs as an unprivileged user only" in caplog.text
    with pytest.raises(PlaneConfigError, match="AGENT_EGRESS_SEARCH_DIR"):
        relay_module.search_socket_from_env({"AGENT_EGRESS_SEARCH_DIR": "relative"})


# ============================================================ INV-GWY-06: where the browser and SearxNG sit


def searxng_settings(code_root: Path, relative: str) -> dict:
    path = code_root / SEARXNG_SETTINGS[relative]
    assert path.is_file(), f"{relative}: SearxNG's settings are not beside it"
    return yaml.safe_load(path.read_text("utf-8")) or {}


@pytest.mark.invariant("INV-GWY-06", "PI-06")
def test_the_browser_and_searxng_each_share_an_internal_network_with_cores_api_only(
    code_root,
):
    for relative, document in gateway_documents(code_root).items():
        services = document["services"]
        declared = document.get("networks") or {}
        for service, network in (
            ("browser", RENDER_NETWORK),
            ("searxng", SEARCH_NETWORK),
        ):
            assert service in services, f"{relative}: no {service}"
            found = services[service] or {}
            assert _networks(found) == [network], f"{relative}: {service}"
            for key in ("ports", "expose", "network_mode", "extra_hosts"):
                assert key not in found, f"{relative}: {service} {key}"
            definition = declared.get(network) or {}
            assert definition.get("driver") == "bridge", f"{relative}: {network}"
            assert definition.get("internal") is True, f"{relative}: {network}"
            assert (
                definition.get("driver_opts") or {}
            ) == ISOLATED, f"{relative}: {network}"
            assert "external" not in definition and "name" not in definition, relative
            assert members(document, network) == {
                "api",
                service,
            }, f"{relative}: {network}"
        # No other service lives in their namespaces but SearxNG's relay.
        shared = {
            name: str((service or {}).get("network_mode") or "")
            for name, service in services.items()
        }
        assert {
            name
            for name, mode in shared.items()
            if mode.startswith(("service:", "container:"))
        } == {RELAY_SERVICE}, relative
        assert shared[RELAY_SERVICE] == "service:searxng", relative
        assert "host" not in shared.values(), relative


@pytest.mark.invariant("INV-GWY-06", "INV-GWY-05")
def test_searxngs_only_way_out_is_its_relay_and_it_keeps_nothing_in_the_platforms_stores(
    code_root,
):
    for relative, document in gateway_documents(code_root).items():
        searxng = document["services"]["searxng"] or {}
        assert _volumes(searxng) == ["./docker/searxng:/etc/searxng"], relative
        depends = searxng.get("depends_on") or []
        assert (
            "redis" not in depends
        ), f"{relative}: SearxNG waits for the platform's Redis"
        environment = _environment(searxng)
        assert not {"SEARXNG_REDIS_URL", "SEARXNG_VALKEY_URL"} & set(
            environment
        ), relative
        settings = searxng_settings(code_root, relative)
        proxy = f"http://{relay_module.LISTEN_HOST}:{relay_module.LISTEN_PORT}"
        assert (settings.get("outgoing") or {}).get("proxies") == {
            "all://": [proxy]
        }, relative
        assert (settings.get("valkey") or {}).get("url", False) is False, relative
        assert (settings.get("redis") or {}).get("url", False) is False, relative
    # The shipped copies are one file.
    texts = {
        (code_root / path).read_text("utf-8")
        for path in SEARXNG_SETTINGS.values()
        if (code_root / path).is_file()
    }
    assert len(texts) == 1


@pytest.mark.invariant("INV-AUT-18", "INV-GWY-06")
def test_searxngs_secret_key_comes_from_the_deployments_settings_never_a_shipped_file(
    code_root,
):
    for relative, document in gateway_documents(code_root).items():
        services = document["services"]
        secret = _environment(services["searxng"]).get("SEARXNG_SECRET")
        assert secret is not None and re.fullmatch(
            r"\$\{SEARXNG_SECRET_KEY:\?[^}]+\}", secret
        ), f"{relative}: SearxNG's key is not the deployment's own"
        for name, service in services.items():
            assert "SEARXNG_SECRET_KEY" not in _environment(
                service
            ), f"{relative}: {name}"
        settings = searxng_settings(code_root, relative)
        assert "secret_key" not in (settings.get("server") or {}), relative
    # The key is generated for each deployment, by both of the tools that write its settings.
    generators = {
        "apps/core/src/api/entities_api/cli/docker_manager.py": "_GENERATED_ENV_VALUES",
        "packages/platform/projectdavid_platform/start_orchestration.py": "_GENERATED_SECRETS",
    }
    for relative, name in generators.items():
        path = code_root / relative
        if not path.is_file():
            continue
        tree = ast.parse(path.read_text("utf-8-sig"))
        values = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, (ast.Assign, ast.AnnAssign))
            and any(
                getattr(target, "id", None) == name
                for target in (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
            )
        ]
        assert values, f"{relative}: {name}"
        generated = {
            item.value
            for value in values
            for item in (value.keys if isinstance(value, ast.Dict) else value.elts)
            if isinstance(item, ast.Constant)
        }
        assert "SEARXNG_SECRET_KEY" in generated, relative
    for path in code_root.rglob("*.example"):
        if "tests" in path.relative_to(code_root).parts:
            continue
        for line in path.read_text("utf-8").splitlines():
            if line.startswith("SEARXNG_SECRET_KEY="):
                assert line == "SEARXNG_SECRET_KEY=__GENERATED__", path


# ============================================================ INV-ARC-04: one core, separate planes

PLANE_PACKAGES = ("egress", "gitproxy", "agentegress")
SHARED_CORE = "outbound"
POLICY = "src.api.entities_api.services.outbound_network_policy"
#: Each plane's third-party imports, and the shared core's.
THIRD_PARTY = {
    "egress": {
        "cryptography",
        "h11",
    },  # its CA signs the certificates of the hosts it serves
    "gitproxy": {"h11"},
    "agentegress": {"h11"},
    "outbound": {"certifi"},  # the public roots for upstream TLS
}


def imports_of(code_root: Path, package: str) -> list[tuple[str, str]]:
    """Every import of a package of Core's API, as (file, absolute module), relative ones
    resolved."""
    directory = code_root / CORE_SOURCE / package
    found = []
    for path in sorted(directory.rglob("*.py")):
        parts = ["src", "api", "entities_api", package]
        parts += list(path.relative_to(directory).with_suffix("").parts)
        is_package = parts[-1] == "__init__"
        here = parts[:-1] if is_package else parts[:-1]
        for node in ast.walk(ast.parse(path.read_text("utf-8-sig"))):
            if isinstance(node, ast.Import):
                found += [(path.name, alias.name) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = here[: len(here) - (node.level - 1)]
                    module = ".".join(base + ([node.module] if node.module else []))
                else:
                    module = node.module or ""
                found.append((f"{package}/{path.name}", module))
    return found


def _within(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


@pytest.mark.invariant("INV-ARC-04")
def test_the_outbound_planes_share_one_core_and_import_nothing_of_one_another(
    code_root,
):
    core = f"src.api.entities_api.{SHARED_CORE}"
    for package in PLANE_PACKAGES + (SHARED_CORE,):
        own = f"src.api.entities_api.{package}"
        third_party = set()
        for where, module in imports_of(code_root, package):
            top = module.split(".")[0]
            if top in sys.stdlib_module_names:
                continue
            if top == "src":
                allowed = _within(module, own) or module == POLICY
                if package != SHARED_CORE:
                    allowed = allowed or _within(module, core)
                assert allowed, f"{where} imports {module}"
                continue
            third_party.add(top)
        assert third_party <= THIRD_PARTY[package], f"{package}: {sorted(third_party)}"
    # The shared rules that every plane imports are the standard library's alone, so a plane
    # imports nothing else of Core through them.
    policy = code_root / CORE_SOURCE / "services" / "outbound_network_policy.py"
    for node in ast.walk(ast.parse(policy.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        for name in names:
            assert name.split(".")[0] in sys.stdlib_module_names, name
