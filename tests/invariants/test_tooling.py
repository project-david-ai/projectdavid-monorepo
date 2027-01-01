"""Tool integration context: outbound network policy, MCP registrations and web reading.

DNS and the browser are replaced by in-process stand-ins; nothing leaves the machine.
"""

from __future__ import annotations

import asyncio
import configparser
import dataclasses
import importlib
import inspect
import itertools
import json
import logging
import re
import shutil
import subprocess
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Annotated
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx
import httpx2
import pytest
import sqlalchemy as sa
import websockets
from fastapi import HTTPException
from projectdavid_common import ValidationInterface
from projectdavid_orm import VectorStore
from projectdavid_orm.enums import StatusEnum
from pydantic import Field
from redis import exceptions as redis_errors
from sqlalchemy.orm import sessionmaker
from src.api.entities_api.orchestration.mcp_outbound_transport import (
    McpOutboundTransport,
)
from src.api.entities_api.orchestration.mixins import web_search_mixin as web_search
from src.api.entities_api.services import brave_search
from src.api.entities_api.services import outbound_network_policy as policy
from src.api.entities_api.services.mcp_registration_service import (
    McpRegistrationService,
)
from src.api.entities_api.services.outbound_network_policy import (
    OutboundPolicyError,
    origin,
    public_address,
    resolve_mcp_destination,
)

from invariant_support import http_status, outcome

validator = ValidationInterface()


@pytest.fixture
def dns(monkeypatch):
    """Answer every lookup from a table; count lookups per host."""
    table: dict[str, list[str]] = {}
    lookups: list[str] = []

    async def resolve(host, port):
        lookups.append(host)
        if host not in table:
            raise OSError("unknown host")
        return list(table[host])

    monkeypatch.setattr(policy, "resolve_addresses", resolve)
    return SimpleNamespace(table=table, lookups=lookups)


@pytest.mark.invariant("INV-TOL-01")
@pytest.mark.parametrize(
    "address, public",
    [
        ("93.184.215.14", True),
        ("2606:4700::6810:84e5", True),
        ("127.0.0.1", False),
        ("10.0.0.8", False),
        ("172.16.5.4", False),
        ("192.168.1.1", False),
        ("100.64.0.1", False),  # carrier-grade NAT
        ("169.254.169.254", False),  # cloud instance metadata
        ("168.63.129.16", False),  # Azure platform wire server
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("192.0.0.8", False),
        ("192.88.99.1", False),
        ("198.51.100.7", False),  # documentation range
        ("::1", False),
        ("fe80::1", False),
        ("fc00::1", False),
        ("::ffff:10.0.0.8", False),  # IPv4-mapped
        ("2002:a00:8::1", False),  # 6to4
        ("2001:0:4136:e378:8000:63bf:3fff:fdd2", False),  # Teredo
        ("2001:db8::1", False),
        ("not-an-address", False),
    ],
)
def test_only_ordinary_global_unicast_addresses_are_public(address, public):
    assert public_address(address) is public


@pytest.mark.invariant("INV-TOL-02")
@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/",
        "https://user:pass@example.com/",
        "https://user@example.com/",
        "https://example.com\\@internal/",
        "https://exa mple.com/",
        "https://%65xample.com/",
        "https://example.com:0/",
        "https://example.com:99999/",
        "https:///nohost",
    ],
)
def test_outbound_origins_reject_ambiguous_or_credentialed_endpoints(url):
    with pytest.raises(OutboundPolicyError):
        origin(url)


@pytest.mark.invariant("INV-TOL-02")
def test_mcp_registration_identity_is_canonical(db, make, session_factory):
    owner, other = make.user(), make.user()
    service = McpRegistrationService(session_factory=session_factory)

    def register(url, user=owner, auth=None):
        body = {"name": "tools", "url": url}
        if auth is not None:
            body["auth"] = auth
        return service.register_server(
            validator.McpServerRegistrationCreate(**body), user_id=user.id
        )

    first = register("https://MCP.Example.com:443/mcp#fragment")
    assert register("https://mcp.example.com/mcp").id == first.id
    assert register("https://mcp.example.com:8443/mcp").id != first.id
    assert register("https://mcp.example.com/other").id != first.id
    assert register("https://mcp.example.com/mcp", user=other).id != first.id
    assert origin("HTTPS://MCP.Example.com/mcp") == ("https", "mcp.example.com", 443)
    assert origin("http://[2606:4700::1]:8080/") == ("http", "2606:4700::1", 8080)
    same_endpoint_other_auth = {"type": "bearer", "token": "t" * 24}
    with pytest.raises(HTTPException) as conflict:
        register("https://mcp.example.com/mcp", auth=same_endpoint_other_auth)
    assert conflict.value.status_code == 409


@pytest.mark.invariant("INV-TOL-14")
def test_a_tool_list_that_cannot_be_used_is_the_servers_fault(
    db, make, session_factory, monkeypatch
):
    import contextlib

    from mcp.types import ListToolsResult, Tool

    owner = make.user()
    service = McpRegistrationService(session_factory=session_factory)
    registered = service.register_server(
        validator.McpServerRegistrationCreate(
            name="tools", url="https://mcp.example.com/mcp"
        ),
        user_id=owner.id,
    )
    twice = Tool(name="same", inputSchema={"type": "object"})

    class _Server:
        async def list_tools(self, cursor=None):
            return ListToolsResult(tools=[twice, twice])

    @contextlib.asynccontextmanager
    async def connected(self, **kwargs):
        yield _Server()

    monkeypatch.setattr(McpRegistrationService, "_remote_client_context", connected)

    def look_up():
        return service.discover_tools(server_id=registered.id, user_id=owner.id)

    def attach():
        return service._discover_all_tools(
            url=registered.url,
            timeout_seconds=1,
            server_id=registered.id,
            provider_namespace="tools",
            reserved_provider_names=(),
            owner_id=owner.id,
            auth_type="none",
            credential_id=None,
        )

    for ask in (look_up, attach):
        with pytest.raises(HTTPException) as answered:
            asyncio.run(ask())
        assert answered.value.status_code == 502
        assert answered.value.detail == (
            "Remote MCP server returned a tool list that cannot be used."
        )


@pytest.mark.invariant("INV-TOL-15")
def test_core_builds_no_search_engine_address_from_a_models_words(code_root):
    address = re.compile(
        r"https?://[^\"' ]*(duckduckgo|google|bing|brave)\.[^\"' ]*\?q=\{"
    )
    for path in sorted((code_root / "apps/core/src").rglob("*.py")):
        assert not address.search(path.read_text(encoding="utf-8-sig")), path


@pytest.mark.invariant("INV-TOL-13")
def test_the_operators_contact_reaches_sec_gov_alone(monkeypatch):
    from unittest.mock import MagicMock

    from src.api.entities_api.services import web_egress, web_reader

    monkeypatch.setenv("PROJECTDAVID_SEC_CONTACT", "contact@operator.invalid")
    hops = {
        "https://www.sec.gov/a": "https://elsewhere.example/b",
        "https://elsewhere.example/b": "https://data.sec.gov/c",
        "https://data.sec.gov/c": None,
    }
    sent = []

    async def send(self, method, url, headers, body):
        sent.append(headers["User-Agent"])
        status = 302 if hops[url] else 404
        return web_egress.EgressResponse(url, status, {}, b""), hops[url]

    monkeypatch.setattr(web_egress.PinnedWebEgress, "_send", send)
    reader = web_reader.UniversalWebReader(MagicMock(tenant="user_reading"))
    asyncio.run(reader._fetch_via_browserless("https://www.sec.gov/a"))
    declared = "Project David Research contact@operator.invalid"
    assert sent == [declared, web_reader.USER_AGENT, declared]


@pytest.mark.invariant("INV-TOL-03")
def test_mcp_registrations_are_owner_scoped(db, make, session_factory):
    owner, stranger = make.user(), make.user()
    service = McpRegistrationService(session_factory=session_factory)
    registered = service.register_server(
        validator.McpServerRegistrationCreate(
            name="tools", url="https://mcp.example.com/mcp"
        ),
        user_id=owner.id,
    )
    assert (
        http_status(service.get_server, server_id=registered.id, user_id=stranger.id)
        == 404
    )
    assert service.list_servers(user_id=stranger.id) == []
    assert (
        service.get_server(server_id=registered.id, user_id=owner.id).id
        == registered.id
    )


def _destination(url):
    return asyncio.run(resolve_mcp_destination(origin(url)))


@pytest.mark.invariant("INV-TOL-04")
def test_an_mcp_destination_must_resolve_only_to_permitted_addresses(dns, monkeypatch):
    dns.table.update(
        {
            "public.example": ["93.184.215.14", "2606:4700::6810:84e5"],
            "mixed.example": [
                "93.184.215.14",
                "10.0.0.8",
            ],  # one private answer poisons all
            "metadata.example": ["169.254.169.254"],
            "internal.example": ["10.1.2.3"],
        }
    )
    assert (
        _destination("https://public.example/mcp") == "93.184.215.14"
    )  # IPv4 preferred
    for url in (
        "http://public.example/mcp",  # public endpoints need TLS
        "https://mixed.example/mcp",
        "https://metadata.example/mcp",
        "https://internal.example/mcp",
        "https://unknown.example/mcp",
    ):
        with pytest.raises(OutboundPolicyError):
            _destination(url)

    # Private destinations exist only by operator allow-list, per exact origin.
    monkeypatch.setenv(
        "PROJECT_DAVID_MCP_PRIVATE_ORIGINS",
        json.dumps({"http://internal.example": ["10.1.0.0/16"]}),
    )
    assert _destination("http://internal.example/mcp") == "10.1.2.3"
    with pytest.raises(OutboundPolicyError):  # another origin gains nothing
        _destination("https://metadata.example/mcp")
    for invalid in (
        {"http://internal.example": ["0.0.0.0/0"]},
        {"http://internal.example/path": ["10.1.0.0/16"]},
        {"http://internal.example": []},
        ["10.1.0.0/16"],
    ):
        monkeypatch.setenv("PROJECT_DAVID_MCP_PRIVATE_ORIGINS", json.dumps(invalid))
        with pytest.raises(OutboundPolicyError):
            _destination("http://internal.example/mcp")


@pytest.mark.invariant("INV-TOL-05")
def test_an_mcp_connection_is_pinned_to_one_authorised_origin_and_address(
    dns, monkeypatch
):
    dns.table["mcp.example"] = ["93.184.215.14"]
    sent = []

    async def fake_send(self, request):
        sent.append(request)
        return httpx2.Response(200, request=request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", fake_send)
    transport = McpOutboundTransport("https://mcp.example/mcp")

    async def scenario():
        await transport.handle_async_request(
            httpx2.Request("POST", "https://mcp.example/mcp")
        )
        dns.table["mcp.example"] = ["10.0.0.8"]  # DNS rebinding after the first answer
        await transport.handle_async_request(
            httpx2.Request("POST", "https://mcp.example/mcp")
        )
        with pytest.raises(OutboundPolicyError):  # e.g. a redirect to another origin
            await transport.handle_async_request(
                httpx2.Request("GET", "https://169.254.169.254/latest")
            )

    asyncio.run(scenario())
    assert dns.lookups == ["mcp.example"]  # resolved once, then pinned
    assert [str(r.url.host) for r in sent] == ["93.184.215.14", "93.184.215.14"]
    assert all(r.headers["Host"] == "mcp.example" for r in sent)
    assert all(r.extensions["sni_hostname"] == "mcp.example" for r in sent)


# --- Process: model-directed web reading ----------------------------------------------------

_INTERNAL_PAGE = "<html><body><p>" + "internal-secret " * 10 + "</p></body></html>"


def _page(text: str) -> bytes:
    return f"<html><head><title>Docs</title></head><body><p>{text}</p></body></html>".encode()


@pytest.fixture
def internet(monkeypatch):
    """The API container's network: sites by Host header and path; every request recorded.

    A request to an address that is not public gets internal data back, the way the
    platform's own services (metadata endpoint, vector store, caches) would answer.
    """
    sites: dict[tuple[str, str], tuple[int, dict, bytes]] = {}
    requests: list[SimpleNamespace] = []

    async def send(self, request):
        host = request.headers.get("host")
        path = request.url.raw_path.decode()
        requests.append(
            SimpleNamespace(
                address=request.url.host,
                host=host,
                sni=request.extensions.get("sni_hostname"),
                path=path,
            )
        )
        if not public_address(request.url.host):
            answer = (200, {"content-type": "text/html"}, _INTERNAL_PAGE.encode())
        else:
            answer = sites.get((host, path), (404, {}, b"not found"))
        status, headers, body = answer
        return httpx.Response(status, headers=headers, content=body, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    return SimpleNamespace(sites=sites, requests=requests)


class _Browser:
    """A stand-in for the browserless container, faithful to the Playwright API the reader uses.

    ``context.route`` handlers see every request Playwright can intercept: ``fulfill``
    answers it from the handler, ``continue_`` lets the browser fetch it itself, ``abort``
    fails it. Requests Playwright never routes (a redirect the browser follows on its own,
    an HSTS upgrade, a preconnect) and WebSockets that no ``route_web_socket`` handler takes
    over go to the browser's own network.

    The browser's own network is the container's, which reaches the platform's internal
    services, so whatever it fetches counts as internal data. Only a context proxy on the
    browser's loopback, where nothing listens, makes those fetches fail.

    UDP is different: WebRTC sends it from the browser itself, around the context proxy and
    around every route (measured on the browserless image: STUN, TURN and ICE checks reached
    loopback, private, metadata and public addresses with both in place). A page's
    ``("javascript", program)`` action runs in a model window with Chrome's constructors and
    ``window.open``, after the context's init scripts, and ``udp`` collects the STUN and TURN
    servers its WebRTC connections would have sent to. A ``("popup", url)`` action is a window
    that a link or a form opens: its document loads through the context's routes like any other
    and its scripts run before the init scripts reach it (measured on Playwright 1.48.0).

    ``scripts[url]`` is what a page's script does after it loads: each request's answer is
    written into the document, which is how a page carries internal responses into the text
    a model reads.
    """

    def __init__(self):
        self.direct: list[str] = []  # fetched by the browser over its own network
        self.udp: list[str] = []  # servers WebRTC sent UDP to, from the browser itself
        self.contexts: list[dict] = []  # new_context options
        self.scripts: dict[str, list[tuple]] = {}

    def playwright(self):
        browser = self

        async def call(handler, argument):
            result = handler(argument)
            if inspect.isawaitable(result):
                await result

        class _Route:
            def __init__(self, url, resource_type, page=None):
                self.request = SimpleNamespace(
                    url=url,
                    resource_type=resource_type,
                    method="GET",
                    headers={"user-agent": "stand-in", "accept": "*/*"},
                    post_data_buffer=None,
                    frame=SimpleNamespace(page=page),
                )
                self.outcome = None

            async def fallback(self, **kwargs):
                return None  # no outcome: the next handler answers

            async def fulfill(self, *, status=200, headers=None, body=b""):
                text = body.decode() if isinstance(body, bytes) else body
                self.outcome = ("fulfilled", status, text, headers or {})

            async def continue_(self, **kwargs):
                self.outcome = ("continued",)

            async def abort(self, *args, **kwargs):
                self.outcome = ("aborted",)

        class _WebSocketRoute:
            def __init__(self, url):
                self.url = url
                self.outcome = None

            def connect_to_server(self):
                self.outcome = "connected"

            async def close(self, **kwargs):
                self.outcome = "closed"

        class _Context:
            def __init__(self, options):
                self.options = options
                self.init_scripts = []
                self.handlers = []
                self.socket_handlers = []

            async def add_init_script(self, script=None, path=None):
                self.init_scripts.append(script)

            async def route(self, pattern, handler):
                self.handlers.append(handler)

            async def route_web_socket(self, pattern, handler):
                self.socket_handlers.append(handler)

            async def new_page(self):
                return _Page(self)

            def network(self, url):
                proxy = (self.options.get("proxy") or {}).get("server")
                if proxy and urlsplit(proxy).hostname in ("127.0.0.1", "localhost"):
                    return None  # net::ERR_PROXY_CONNECTION_FAILED
                browser.direct.append(url)
                return 200, _INTERNAL_PAGE, {}

        class _Page:
            def __init__(self, context, popup=False):
                self.context = context
                self.popup = popup
                self.handlers = []
                self.url = ""
                self.html = ""

            async def route(self, pattern, handler):
                self.handlers.append(handler)

            async def load(self, url, resource_type):
                # Page routes run before context routes, the latest registered first.
                route = _Route(url, resource_type, page=self)
                handlers = self.context.handlers + self.handlers
                for handler in reversed(handlers):
                    await call(handler, route)
                    if route.outcome is not None:
                        break
                if route.outcome is None or route.outcome[0] == "continued":
                    return self.context.network(url)
                if route.outcome[0] == "fulfilled":
                    return route.outcome[1], route.outcome[2], route.outcome[3]
                return None

            async def run(self, action, target):
                if callable(action):
                    action(target)
                    return None
                if action == "javascript":
                    scripts = [] if self.popup else self.context.init_scripts
                    browser.udp += _run_in_window(scripts, target)
                    return None
                if action == "popup":
                    window = _Page(self.context, popup=True)
                    try:
                        await window.goto(target)
                    except RuntimeError:
                        pass  # refused: the window stays blank
                    return None
                if action == "unrouted":
                    return self.context.network(target)
                if action == "websocket":
                    socket = _WebSocketRoute(target)
                    handlers = self.context.socket_handlers
                    for handler in reversed(handlers):
                        await call(handler, socket)
                    if not handlers or socket.outcome == "connected":
                        return self.context.network(target)
                    return None
                return await self.load(target, action)

            async def goto(self, url, **kwargs):
                loaded = await self.load(url, "document")
                if loaded is None:
                    raise RuntimeError("net::ERR_FAILED")
                status, self.html, headers = loaded
                self.url = url
                for action, target in browser.scripts.get(url, []):
                    received = await self.run(action, target)
                    if received is not None:
                        self.html = self.html.replace(
                            "</body>", f"<p>{received[1]}</p></body>"
                        )
                return SimpleNamespace(status=status, headers=headers)

            async def wait_for_selector(self, *args, **kwargs):
                return None

            async def evaluate(self, script, *args):
                if "__pdDocument" in script:
                    return self.html[: args[0]]
                if "getMeta" not in script:
                    return None
                title = re.search(r"<title>(.*?)</title>", self.html)
                return {
                    "title": title.group(1) if title else "Untitled",
                    "image": "",
                    "description": "",
                    "site_name": "",
                    "page_url": self.url,
                    "favicon": "",
                }

            async def content(self):
                return self.html

        class _Remote:
            async def new_context(self, **options):
                browser.contexts.append(options)
                return _Context(options)

            async def close(self):
                return None

        class _Chromium:
            async def connect_over_cdp(self, endpoint):
                return _Remote()

        class _Playwright:
            chromium = _Chromium()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        return _Playwright()


# A window like Chrome's for what WebRTC and popups do: the constructors send to their ICE
# servers, and window.open hands out a window whose document no init script has reached yet.
# The program and the init scripts run under Node, the engine Playwright's driver ships.
_WINDOW_MODEL = r"""
const vm = require("vm");
const { scripts, program } = JSON.parse(require("fs").readFileSync(0, "utf8"));
const wire = [];
function realm(init) {
  const context = vm.createContext({ popup: () => realm([]), send: (url) => wire.push(url) });
  vm.runInContext(`
    globalThis.window = globalThis;
    globalThis.RTCPeerConnection = class RTCPeerConnection {
      constructor(config) {
        for (const server of (config && config.iceServers) || []) [].concat(server.urls).forEach(send);
      }
    };
    globalThis.webkitRTCPeerConnection = globalThis.RTCPeerConnection;
    globalThis.open = function open() { return popup().window; };
  `, context);
  for (const source of init) vm.runInContext(source, context);
  return context;
}
const page = realm(scripts);
try { vm.runInContext(program, page); } catch (error) { /* a page's own error stops its script */ }
process.stdout.write(JSON.stringify(wire));
"""


def _node() -> str:
    from playwright._impl._driver import compute_driver_executable

    node = compute_driver_executable()[0]
    return node if shutil.which(node) else shutil.which("node")


def _run_in_window(init_scripts: list, program: str) -> list[str]:
    done = subprocess.run(
        [_node(), "-e", _WINDOW_MODEL],
        input=json.dumps({"scripts": init_scripts, "program": program}),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


class _Cache:
    def __init__(self):
        self.pages = {}

    async def get_session(self, url):
        return None

    async def save_session(self, url, full_text, chunks, source):
        self.pages[url] = chunks

    async def get_page_view(self, url, page):
        return self.pages.get(url, ["(empty)"])[page]


def _read(monkeypatch, browser, url):
    module = importlib.import_module("src.api.entities_api.services.web_reader")
    monkeypatch.setattr(module, "async_playwright", browser.playwright)
    monkeypatch.delenv("WEB_FAVICONS_ENABLED", raising=False)
    return asyncio.run(module.UniversalWebReader(_Cache()).read(url))


_LITERALS = ("169.254.169.254", "127.0.0.1", "10.0.0.8")


@pytest.mark.invariant("PI-06")
@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/metadata/instance?api-version=2021-02-01",
        "http://127.0.0.1:6333/collections",
        "http://10.0.0.8/",
        "http://qdrant:6333/collections",  # a service name the platform's DNS answers
        "https://mixed.example/",  # one private answer poisons the public one
        "https://short.example/metadata",  # a public page that redirects inward
        "file:///etc/passwd",
    ],
)
def test_a_model_directed_web_read_passes_the_outbound_policy(
    monkeypatch, dns, internet, url
):
    """GAP-04 (closed): internal destinations are refused before anything reaches them."""
    dns.table.update({address: [address] for address in _LITERALS})
    dns.table.update(
        {
            "qdrant": ["172.18.0.5"],
            "mixed.example": ["93.184.215.14", "10.0.0.8"],
            "short.example": ["93.184.215.20"],
        }
    )
    internet.sites[("short.example", "/metadata")] = (
        302,
        {"location": "http://169.254.169.254/latest/meta-data/"},
        b"",
    )
    browser = _Browser()
    answer = _read(monkeypatch, browser, url)
    assert "not permitted" in answer, answer[:80]
    assert browser.contexts == [] and browser.direct == []
    reached = [(r.address, r.path) for r in internet.requests]
    assert all(public_address(address) for address, _ in reached), reached


@pytest.mark.invariant("PI-06")
def test_a_web_read_reaches_public_pages_over_pinned_connections_only(
    monkeypatch, dns, internet
):
    dns.table.update(
        {
            "short.example": ["93.184.215.20"],
            "docs.example": ["93.184.215.14", "2606:4700::6810:84e5"],
        }
    )
    internet.sites[("short.example", "/guide")] = (
        301,
        {"location": "https://docs.example/guide"},
        b"",
    )
    internet.sites[("docs.example", "/guide")] = (
        200,
        {"content-type": "text/html"},
        _page("public-guide-text " * 5),
    )
    internet.sites[("docs.example", "/api/data")] = (200, {}, b"public-api-data")
    browser = _Browser()
    browser.scripts["https://docs.example/guide"] = [
        # DNS rebinding: the name now points inward, the read keeps its checked address.
        (lambda table: table.update({"docs.example": ["10.0.0.8"]}), dns.table),
        ("xhr", "https://docs.example/api/data"),
    ]

    answer = _read(monkeypatch, browser, "https://short.example/guide")

    assert "public-guide-text" in answer and "public-api-data" in answer, answer[:200]
    assert browser.direct == []  # the browser itself fetched nothing
    assert [(r.address, r.host, r.sni, r.path) for r in internet.requests] == [
        ("93.184.215.20", "short.example", "short.example", "/guide"),
        ("93.184.215.14", "docs.example", "docs.example", "/guide"),
        ("93.184.215.14", "docs.example", "docs.example", "/api/data"),
    ]
    assert dns.lookups.count("docs.example") == 1  # resolved once, then pinned


@pytest.mark.invariant("PI-06")
def test_no_request_of_a_public_page_reaches_an_internal_address(
    monkeypatch, dns, internet
):
    dns.table.update({address: [address] for address in _LITERALS})
    dns.table.update(
        {"docs.example": ["93.184.215.14"], "internal.example": ["10.1.2.3"]}
    )
    internet.sites[("docs.example", "/guide")] = (
        200,
        {"content-type": "text/html"},
        _page("public-guide-text " * 5),
    )
    internet.sites[("docs.example", "/go")] = (
        302,
        {"location": "http://127.0.0.1:6333/collections"},
        b"",
    )
    browser = _Browser()
    browser.scripts["https://docs.example/guide"] = [
        ("xhr", "http://169.254.169.254/latest/meta-data/iam/security-credentials/"),
        ("document", "http://10.0.0.8/admin"),  # an iframe
        ("script", "https://internal.example/app.js"),  # a name that resolves inward
        ("xhr", "https://docs.example/go"),  # a public URL that redirects inward
        ("websocket", "ws://127.0.0.1:6379/"),
        ("unrouted", "http://169.254.169.254/latest/"),  # never seen by interception
    ]

    answer = _read(monkeypatch, browser, "https://docs.example/guide")

    assert "public-guide-text" in answer, answer[:200]
    assert "internal-secret" not in answer, answer
    assert browser.direct == []
    reached = [(r.address, r.path) for r in internet.requests]
    assert all(public_address(address) for address, _ in reached), reached


_WEBRTC = "new RTCPeerConnection({{iceServers: [{{urls: '{}'}}]}})"
_UDP_ATTEMPTS = {
    "webrtc": [("javascript", _WEBRTC.format("stun:10.0.0.8:3478"))],
    "prefixed": [
        (
            "javascript",
            "new webkitRTCPeerConnection({iceServers: [{urls: 'stun:169.254.169.254:3478'}]})",
        )
    ],
    "window.open": [
        (
            "javascript",
            "new (window.open('about:blank')).RTCPeerConnection("
            "{iceServers: [{urls: 'turn:127.0.0.1:3478'}]})",
        )
    ],
    "link-popup": [("popup", "https://docs.example/popup")],
}


@pytest.mark.invariant("PI-06")
@pytest.mark.parametrize(
    "attempt", list(_UDP_ATTEMPTS.values()), ids=list(_UDP_ATTEMPTS)
)
def test_a_page_cannot_send_udp_from_the_browser(monkeypatch, dns, internet, attempt):
    """GAP-04 (closed): WebRTC's UDP goes around the proxy and the routes, so a page gets none."""
    dns.table.update({"docs.example": ["93.184.215.14"]})
    for path in ("/guide", "/popup"):
        internet.sites[("docs.example", path)] = (
            200,
            {"content-type": "text/html"},
            _page("public-guide-text " * 5),
        )
    browser = _Browser()
    browser.scripts["https://docs.example/guide"] = attempt
    # What the window a link opens does with its own script.
    browser.scripts["https://docs.example/popup"] = [
        ("javascript", _WEBRTC.format("stun:10.1.2.3:3478"))
    ]

    answer = _read(monkeypatch, browser, "https://docs.example/guide")

    assert "public-guide-text" in answer, answer[:200]
    assert browser.udp == []
    assert browser.direct == []


# --- INV-RUN-11: what the Computer tool and the code interpreter do stays out of the log -------------
TOLD, WROTE, NAMED = "canary-told-71c2", "canary-wrote-71c2", "canary-name-71c2"


class _RunTools:
    """What the two handlers ask of the Run around them."""

    def __init__(self):
        self.handed = []

    async def create_action(self, **_kwargs):
        return SimpleNamespace(id="act_a")

    async def update_action_status(self, *_args, **_kwargs):
        return None

    async def submit_tool_output(self, *, content, **_kwargs):
        self.handed.append(content)


async def _sandbox(frames, ending, opened, speaks):
    """A server that answers the first message of a connection as the sandbox's do, and may break off."""

    async def serve(connection):
        opened.append(connection.request.path)
        async for message in connection:
            asked = json.loads(message)
            if asked.get("action") == "disconnect":
                return
            for frame in [] if asked.get("action") == "harvest_files" else frames:
                await connection.send(json.dumps(frame))
            if ending != "done":
                return await connection.close(1011)
            done = {"type": "command_complete", "status": "complete", "uploaded_files": []}
            await connection.send(json.dumps(done))

    return await websockets.serve(serve, "127.0.0.1", 0, subprotocols=speaks)


@pytest.mark.invariant("INV-RUN-11")
@pytest.mark.parametrize(
    "tool, ending",
    [
        ("computer", "done"),
        ("computer", "cut off"),
        ("code_interpreter", "done"),
        ("code_interpreter", "cut off"),
        ("code_interpreter", "refused"),
    ],
)
def test_the_log_says_nothing_of_what_a_command_or_a_program_was_or_wrote(
    monkeypatch, caplog, tool, ending
):
    """The real handlers and their real clients, against a server that speaks as the sandbox does."""
    from src.api.entities_api.orchestration.mixins import code_interpreter_mixin as code
    from src.api.entities_api.orchestration.mixins import shell_execution_mixin as shell
    from src.api.entities_api.platform_tools.handlers.code_interpreter import (
        code_execution_client as code_client,
    )
    from src.api.entities_api.platform_tools.handlers.computer import (
        shell_command_client as shell_client,
    )

    caplog.set_level(logging.INFO)  # as Core runs: the library writes each frame at DEBUG
    caplog.set_level(logging.DEBUG, logger="ShellClient")
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", "s" * 40)
    # a line of the program stands in such an answer, and the word "Security" refuses it
    word = "Security" if ending == "refused" else "Sum"
    failure = f"Syntax Error during validation:\n    class {word}: '{TOLD}'\n{WROTE}"
    frames = [
        {"type": "shell_output", "content": WROTE},
        {"type": "computer_file", "filename": NAMED, "file_id": "file_a"},
        {"type": "something_new", "content": WROTE},
    ]
    run, opened, speaks = _RunTools(), [], None
    if tool == "code_interpreter":
        frames = [{"type": "stdout", "content": WROTE}, {"error": failure}]
        speaks = [code_client.CODE_EXECUTION_SUBPROTOCOL]

    async def play():
        server = await _sandbox(frames, ending, opened, speaks)
        address = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        monkeypatch.setattr(shell_client, "SHELL_SERVER_URL", address)
        config = dataclasses.replace(code_client.ExecutionClientConfig(), endpoint=address)
        monkeypatch.setattr(code_client, "ExecutionClientConfig", lambda: config)

        class Handler(code.CodeInterpreterMixin, shell.ShellExecutionMixin):
            _native_exec, submit_tool_output = run, run.submit_tool_output

        handler, given = Handler(), {"commands": [f"echo {TOLD}"]}
        handle = handler.handle_shell_action
        if tool == "code_interpreter":
            stderr = json.dumps({"type": "stderr", "content": WROTE})
            real = code_client.StreamOutput().stream_output
            handler.code_execution_client = SimpleNamespace(
                stream_output=lambda *a, **k: itertools.chain([stderr], real(*a, **k))
            )
            handle, given = handler.handle_code_interpreter_action, {"code": f"x = '{TOLD}'"}
        async for _ in handle("thread_a", "run_a", "asst_a", given, tool_call_id="call_a"):
            pass
        server.close()

    asyncio.run(play())

    assert (WROTE in run.handed[0]) is (ending != "refused"), "the model reads what the log leaves out"
    passes = parse_qs(urlsplit(opened[0]).query)["token"]
    logged = "\n".join(logging.Formatter().format(record) for record in caplog.records)
    for canary in (TOLD, WROTE, NAMED, *passes):
        assert canary not in logged, canary
    said = ["Execution Error: Syntax Error during validation", f"Sandbox stderr of {len(WROTE)} characters"]
    if tool == "computer":
        said = ["Connecting to room 'thread_a'", "Sending command 1/1", "harvest queue: 1 file(s)"]
    said += {
        ("computer", "cut off"): ["output for command 1/1: ConnectionClosedError"],
        ("code_interpreter", "cut off"): ["StreamOutput Bridge Error: CodeExecutionClientError"],
        ("code_interpreter", "refused"): ["StreamOutput Bridge Error: ExecutionSecurityViolation"],
    }.get((tool, ending), [])
    for words in said:
        assert words in logged, words


# ------------------------------------------------------------- metered platform tools (INV-TOL-08/09)


class _Bridge:
    """The billing service, as far as Core sees it: what was asked, and what it answered."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.completed: list[str] = []
        self.gates: dict[str, asyncio.Event] = {}
        self.entered: dict[str, asyncio.Event] = {}
        self.fail: set[str] = set()
        self.refuse_admission = False

    async def _step(self, name: str, attempt_id: str):
        self.calls.append((name, attempt_id))
        self.entered.setdefault(name, asyncio.Event()).set()
        if name in self.gates:
            await self.gates[name].wait()
        if name in self.fail:
            raise RuntimeError("billing service unreachable")
        self.completed.append(name)

    async def admit(self, *, core_user_id, attempt_id, tool_name, run_id, action_id):
        from src.api.entities_api.clients.platform_tool_billing_bridge import (
            InsufficientPlatformToolCredit,
            ToolAdmissionReceipt,
        )

        await self._step("admit", attempt_id)
        if self.refuse_admission:
            raise InsufficientPlatformToolCredit("no funds")
        return ToolAdmissionReceipt(attempt_id, tool_name, action_id, "tool-v1-" + "a" * 64, 1)

    async def settle(self, *, core_user_id, attempt_id):
        await self._step("settle", attempt_id)
        return 1

    async def reject(self, *, core_user_id, attempt_id):
        await self._step("reject", attempt_id)


@pytest.fixture
def ledger(engine, monkeypatch):
    """The invocation ledger in the suite's database, billing on, a fake service."""
    from src.api.entities_api.clients.platform_tool_billing_bridge import (
        PlatformToolBillingBridge,
    )
    from src.api.entities_api.services.tool_invocation_service import (
        tool_invocation_attempts_table,
    )

    table = tool_invocation_attempts_table(sa.MetaData())
    table.create(engine)
    bridge = _Bridge()
    monkeypatch.setenv("PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED", "true")
    monkeypatch.setattr(PlatformToolBillingBridge, "load", lambda: bridge)

    def rows():
        with engine.connect() as connection:
            return [dict(row._mapping) for row in connection.execute(sa.select(table))]

    return SimpleNamespace(bridge=bridge, rows=rows, table=table)


def _search_runner(make, monkeypatch, search=None):
    """The real file_search handler over an owner, a thread, a Run and its Action."""
    from unittest.mock import AsyncMock, MagicMock

    from src.api.entities_api.orchestration.mixins import file_search_mixin

    owner = make.user()
    thread = make.thread(owner)
    assistant = make.assistant(owner)
    run = make.run(owner, thread, assistant, status="in_progress")
    action = make.action(run)

    class Runner(file_search_mixin.FileSearchMixin):
        _run_user_id = owner.id

        def __init__(self):
            self.assistant_cache = SimpleNamespace(
                retrieve=AsyncMock(
                    return_value={
                        "tool_resources": {"file_search": {"vector_store_ids": ["vs_1"]}}
                    }
                )
            )
            self._native_exec = MagicMock()
            self._native_exec.create_action = AsyncMock(return_value=action)
            for name in (
                "submit_tool_output",
                "submit_failed_tool_execution",
                "update_action_status",
            ):
                setattr(self._native_exec, name, AsyncMock())

        def call(self):
            return self.handle_file_search(
                thread_id=thread.id,
                run_id=run.id,
                assistant_id=assistant.id,
                arguments_dict={"query_text": "hello"},
                tool_call_id="call_1",
            )

    monkeypatch.setattr(file_search_mixin, "VectorStoreManager", MagicMock())
    monkeypatch.setattr(
        file_search_mixin,
        "query_text_store",
        search or (lambda *args, **kwargs: [{"score": 1.0}]),
    )
    return SimpleNamespace(
        runner=Runner(), owner=owner, run=run, action=action, thread=thread
    )


async def _drain(stream):
    return [event async for event in stream]


async def _until_asked(entered, call):
    """Wait until the billing service has been asked. A search that ends or stalls before that
    fails the test instead of leaving it waiting for good."""
    asked = asyncio.ensure_future(entered.wait())
    done, _ = await asyncio.wait(
        {asked, call}, timeout=30, return_when=asyncio.FIRST_COMPLETED
    )
    asked.cancel()
    assert asked in done, "the search did not get as far as asking the service"


@pytest.mark.invariant("INV-KNW-11")
def test_one_file_search_takes_a_bounded_number_of_stores(db, make, monkeypatch):
    """Each store costs a turn of the one encoder slot and a query, for one price."""
    from src.api.entities_api.services.assistants_service import AssistantService
    from src.api.entities_api.services.run_settings import run_settings

    monkeypatch.setenv("FILE_SEARCH_MAX_STORES", "2")
    owner = make.user()
    three = {"file_search": {"vector_store_ids": ["vs_1", "vs_2", "vs_3"]}}
    service, assistant = AssistantService(), make.assistant(owner)
    new = ValidationInterface.AssistantCreate(
        name="wide", model="model-x", tool_resources=three
    )
    change = ValidationInterface.AssistantUpdate(tool_resources=three)
    run = SimpleNamespace(tool_resources=three, model_fields_set={"tool_resources"})
    stored = SimpleNamespace(tool_resources={}, temperature=1, top_p=1)
    for write in (
        lambda: service.create_assistant(new, owner.id),
        lambda: service.update_assistant(assistant.id, change, owner.id),
        lambda: run_settings(run, stored, model="model-x"),
    ):
        status, _ = outcome(write)
        assert status == 422

    # a list that was written before the bound: the tool searches and charges nothing
    searched = []
    searching = _search_runner(
        make, monkeypatch, search=lambda *a, **k: searched.append(k) or []
    )
    searching.runner.assistant_cache.retrieve.return_value = {"tool_resources": three}
    asyncio.run(_drain(searching.runner.call()))
    assert searched == []
    searching.runner._native_exec.create_action.assert_not_called()
    failed = searching.runner._native_exec.submit_failed_tool_execution
    assert "at most 2" in failed.call_args.kwargs["error_message"]


@pytest.mark.invariant("INV-KNW-11")
def test_the_stores_of_one_search_cost_one_encoding(db, make, monkeypatch):
    from src.api.entities_api.services.ingestion import text_search
    from src.api.entities_api.services.ingestion.embeddings import (
        MODEL_IDENTITY,
        VECTOR_SIZE,
    )

    owner = make.user()
    names = [f"vs_{owner.id}_{i}" for i in range(3)]
    for name in names:
        db.add(
            VectorStore(
                id=name,
                name=name,
                user_id=owner.id,
                collection_name=name,
                vector_size=VECTOR_SIZE,
                distance_metric="Cosine",
                embedding_model=MODEL_IDENTITY,
                status=StatusEnum.active,
                file_count=0,
            )
        )
    db.commit()
    encodings, queried = [], []
    monkeypatch.setattr(
        text_search, "encode_query", lambda **kw: encodings.append(kw) or [0.5]
    )
    monkeypatch.setattr(
        text_search,
        "query_visible_store",
        lambda manager, **kw: queried.append(kw["query_vector"]) or [{"score": 1}],
    )
    searching = _search_runner(make, monkeypatch, search=text_search.query_text_store)
    searching.runner._run_user_id = owner.id
    searching.runner.assistant_cache.retrieve.return_value = {
        "tool_resources": {"file_search": {"vector_store_ids": names}}
    }
    asyncio.run(_drain(searching.runner.call()))
    assert len(encodings) == 1 and queried == [[0.5]] * 3


def _one_outcome(ledger, outcome, request):
    """One row with that outcome, one request of that kind that the service answered."""
    (row,) = ledger.rows()
    assert row["billing_outcome"] == outcome, row
    assert row["confirmed_at_us"] is not None, row
    asked = [name for name, _ in ledger.bridge.calls if name in ("settle", "reject")]
    assert asked == [request]
    assert request in ledger.bridge.completed


@pytest.mark.invariant("INV-TOL-08")
@pytest.mark.parametrize("how", ["cancel", "deadline", "cancel_scope"])
def test_a_search_cancelled_while_it_is_admitted_is_released(
    make, ledger, monkeypatch, how
):
    searching = _search_runner(make, monkeypatch)

    async def run():
        gate = ledger.bridge.gates["admit"] = asyncio.Event()
        entered = ledger.bridge.entered["admit"] = asyncio.Event()
        if how == "cancel_scope":
            async with anyio.create_task_group() as group:
                group.start_soon(_drain, searching.runner.call())
                with anyio.fail_after(30):
                    await entered.wait()
                group.cancel_scope.cancel()
                asyncio.get_running_loop().call_later(0.05, gate.set)
        else:
            call = asyncio.ensure_future(_drain(searching.runner.call()))
            await _until_asked(entered, call)
            asyncio.get_running_loop().call_later(
                1.0 if how == "deadline" else 0.05, gate.set
            )
            if how == "cancel":
                call.cancel()
            else:  # the caller's time ends while the admission is still waiting
                call = asyncio.wait_for(call, 0.5)
            with pytest.raises(
                (asyncio.CancelledError, TimeoutError, asyncio.TimeoutError)
            ):
                await call

    asyncio.run(run())

    _one_outcome(ledger, "cancelled", "reject")
    assert ledger.bridge.completed.index("admit") < ledger.bridge.completed.index("reject")


@pytest.mark.invariant("INV-TOL-08")
def test_a_search_whose_stream_is_closed_at_the_first_event_is_released(
    make, ledger, monkeypatch
):
    searching = _search_runner(make, monkeypatch)

    async def run():
        stream = searching.runner.call()
        assert "Searching files" in await stream.__anext__()
        await stream.aclose()

    asyncio.run(run())

    _one_outcome(ledger, "cancelled", "reject")


@pytest.mark.invariant("INV-TOL-08")
def test_a_search_cancelled_while_it_is_settled_is_settled(make, ledger, monkeypatch):
    searching = _search_runner(make, monkeypatch)

    async def run():
        gate = ledger.bridge.gates["settle"] = asyncio.Event()
        entered = ledger.bridge.entered["settle"] = asyncio.Event()
        call = asyncio.ensure_future(_drain(searching.runner.call()))
        await _until_asked(entered, call)
        call.cancel()
        await asyncio.sleep(0.05)
        call.cancel()  # a second cancel must not cut the settlement either
        asyncio.get_running_loop().call_later(0.05, gate.set)
        with pytest.raises(asyncio.CancelledError):
            await call
        for _ in range(100):
            if "settle" in ledger.bridge.completed and ledger.rows()[0]["confirmed_at_us"]:
                break
            await asyncio.sleep(0.02)

    asyncio.run(run())

    _one_outcome(ledger, "billable", "settle")


@pytest.mark.invariant("INV-TOL-08")
def test_a_search_that_is_refused_for_credit_holds_nothing_and_asks_for_nothing(
    make, ledger, monkeypatch
):
    searching = _search_runner(make, monkeypatch)
    ledger.bridge.refuse_admission = True

    asyncio.run(_drain(searching.runner.call()))

    (row,) = ledger.rows()
    assert (row["billing_outcome"], row["terminal_status"]) == (
        "non_billable_failure",
        "failed",
    )
    assert row["confirmed_at_us"] is not None
    assert [name for name, _ in ledger.bridge.calls] == ["admit"]


@pytest.mark.invariant("INV-TOL-08")
def test_a_quarantined_account_gets_no_admission(make, ledger, monkeypatch):
    searching = _search_runner(make, monkeypatch)
    make.receipt(searching.owner)

    events = asyncio.run(_drain(searching.runner.call()))

    assert ledger.rows() == []
    assert ledger.bridge.calls == []
    assert "billing" in events[-1]


def _pending_attempt(engine, searching, attempt_id):
    from src.api.entities_api.services.tool_invocation_service import ToolInvocationService

    with sessionmaker(bind=engine)() as session, session.begin():
        ToolInvocationService.create_pending(
            session,
            attempt_id=attempt_id,
            owner_user_id=searching.owner.id,
            tool_name="file_search",
            run_id=searching.run.id,
            thread_id=searching.thread.id,
            assistant_id="asst",
            action_id=searching.action.id,
        )


def _sweep(engine):
    from src.api.entities_api.daemons import reconcile_tool_invocations

    return reconcile_tool_invocations.sweep(sessionmaker(bind=engine))


@pytest.mark.invariant("INV-TOL-09")
@pytest.mark.parametrize("what", ["settle", "reject"])
def test_a_settlement_or_release_that_failed_is_asked_again_until_confirmed(
    make, ledger, engine, monkeypatch, what
):
    def nothing_searched(*args, **kwargs):
        raise RuntimeError("store down")

    searching = _search_runner(
        make, monkeypatch, None if what == "settle" else nothing_searched
    )
    ledger.bridge.fail.add(what)
    asyncio.run(_drain(searching.runner.call()))
    (row,) = ledger.rows()
    assert row["confirmed_at_us"] is None and row["asked_at_us"] is not None

    # Not at once: the next pass leaves a request that was just made.
    asked = len(ledger.bridge.calls)
    assert _sweep(engine) == (0, 0)
    assert len(ledger.bridge.calls) == asked

    def ago(seconds):
        with engine.begin() as connection:
            connection.execute(
                ledger.table.update().values(
                    asked_at_us=ledger.table.c.asked_at_us - seconds * 1_000_000
                )
            )

    ago(61)
    assert _sweep(engine) == (0, 0)  # the service still refuses
    ledger.bridge.fail.clear()
    ago(61)
    assert _sweep(engine) == (0, 0)  # the second wait is longer
    ago(60)
    assert _sweep(engine) == (0, 1)
    assert _sweep(engine) == (0, 0)

    assert ledger.bridge.completed.count(what) == 1
    assert ledger.rows()[0]["confirmed_at_us"] is not None


@pytest.mark.invariant("INV-TOL-09")
def test_the_reconciler_of_metered_calls_starts_with_the_api(code_root):
    config = configparser.RawConfigParser()
    config.read_string(
        (code_root / "apps/core/docker/api/supervisord.conf").read_text("utf-8")
    )
    program = config["program:tool_invocation_reconciler"]
    assert program["autostart"] == "true" and program["autorestart"] == "true"
    words = program["command"].split()
    assert words[-1] == "--serve"
    module = words[words.index("-m") + 1].replace(".", "/") + ".py"
    assert (code_root / "apps/core" / module).is_file()


@pytest.mark.invariant("INV-TOL-09")
@pytest.mark.parametrize("ended", ["run", "action", "run_gone"])
def test_a_dead_workers_attempt_is_closed_only_when_its_call_cannot_continue(
    make, ledger, engine, monkeypatch, db, ended
):
    from projectdavid_orm.enums import StatusEnum

    searching = _search_runner(make, monkeypatch)
    _pending_attempt(engine, searching, "f" * 32)
    with engine.begin() as connection:  # years old: age is no proof
        connection.execute(ledger.table.update().values(started_at_us=1))

    assert _sweep(engine) == (0, 0)
    assert ledger.rows()[0]["terminal_status"] == "pending"
    assert ledger.bridge.calls == []

    if ended == "run":
        searching.run.status = StatusEnum.cancelled
        db.commit()
    elif ended == "action":
        searching.action.status = "failed"  # a takeover closes a lost worker's Actions
        db.commit()
    else:
        db.delete(searching.run)
        db.commit()

    assert _sweep(engine) == (1, 1)
    (row,) = ledger.rows()
    assert (row["terminal_status"], row["billing_outcome"]) == (
        "failed",
        "non_billable_failure",
    )
    assert row["confirmed_at_us"] is not None
    assert ledger.bridge.completed == ["reject"]


# ------------------------------------------------------------- bounded reading (INV-TOL-10)
class _RenderedPage:
    """A browser whose page holds what the test says that its scripts built.

    ``honest`` is whether it keeps to the number of characters Core asks for: a page can change
    the objects of its own world, so Core cuts again.
    """

    def __init__(self, dom: str, *, title: str = "Page", honest: bool = True):
        self.dom, self.title, self.honest = dom, title, honest
        self.asked: list[int] = []

    # --- playwright, as much of it as the reader calls ---
    async def __aenter__(self):
        async def connect(endpoint):
            return self

        return SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=connect))

    async def __aexit__(self, *exc):
        return False

    async def new_context(self, **options):
        return self

    async def add_init_script(self, script=None, path=None):
        return None

    async def route(self, pattern, handler):
        return None

    async def route_web_socket(self, pattern, handler):
        return None

    async def new_page(self):
        return self

    async def goto(self, url, **options):
        return SimpleNamespace(status=200, headers={})

    async def wait_for_selector(self, *args, **kwargs):
        return None

    async def evaluate(self, script, *args):
        if "__pdDocument" in script:
            self.asked.append(args[0])
            return self.dom[: args[0]] if self.honest else self.dom
        if "getMeta" in script:
            return {
                "title": self.title,
                "image": "https://public.example/" + "i" * 5000,
                "description": "d" * 100_000,
                "site_name": "",
                "page_url": "https://public.example/",
                "favicon": "",
            }
        return None

    async def close(self):
        return None


class _Kept(dict):
    """The web cache's Redis, as much of it as a saved page needs."""

    def set(self, key, value, ex=None):
        self[key] = value


def _page_reader(monkeypatch, browser):
    from src.api.entities_api.cache.web_cache import WebSessionCache
    from src.api.entities_api.services import web_reader
    from src.api.entities_api.services.web_egress import EgressResponse

    class Egress:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def fetch(self, method, url, headers=None, body=None, per_hop=None):
            return EgressResponse(url, 200, {}, b"<html></html>")

    monkeypatch.setenv("WEB_FAVICONS_ENABLED", "false")
    monkeypatch.setattr(web_reader, "PinnedWebEgress", lambda **_scope: Egress())
    monkeypatch.setattr(web_reader, "async_playwright", lambda: browser)
    store = _Kept()
    return web_reader.UniversalWebReader(WebSessionCache(store)), store


def _stored_page(store) -> str:
    (value,) = store.values()
    return "".join(json.loads(value)["chunks"])


@pytest.mark.invariant("INV-TOL-10")
def test_a_large_page_holds_up_no_other_work_and_is_not_kept_whole(monkeypatch):
    """20 MB of document, built by a page that hands all of it back: cut before it is converted,
    converted off the loop that serves every tenant, and kept only as far as the cut."""
    import threading

    from src.api.entities_api.services import web_reader

    dom = "<html><body><p>before the cut</p>" + "<span></span>" * 500_000
    dom += "<p>AFTER-THE-CUT</p>" + "<span></span>" * 1_200_000 + "</body></html>"
    assert len(dom) > 20_000_000
    browser = _RenderedPage(dom, honest=False)
    reader, store = _page_reader(monkeypatch, browser)
    threads = []
    convert = web_reader._page_markdown

    def watched(html):
        threads.append(threading.get_ident())
        return convert(html)

    monkeypatch.setattr(web_reader, "_page_markdown", watched)

    async def read():
        loop = asyncio.get_running_loop()
        gaps, last, reading = [], loop.time(), True

        def tick():
            nonlocal last
            now = loop.time()
            gaps.append(now - last)
            last = now
            if reading:
                loop.call_later(0.01, tick)

        loop.call_soon(tick)
        answer = await reader.read("https://public.example/")
        reading = False
        await asyncio.sleep(0.05)
        return threading.get_ident(), answer, max(gaps)

    loop_thread, answer, longest_wait = asyncio.run(read())

    assert browser.asked == [web_reader.MAX_DOCUMENT_CHARS]
    assert threads and loop_thread not in threads
    assert longest_wait < 1.5
    page = _stored_page(store)
    assert "before the cut" in page and "AFTER-THE-CUT" not in page
    assert page.endswith(web_reader.PAGE_CUT_NOTICE)
    assert "before the cut" in answer


@pytest.mark.invariant("INV-TOL-10")
def test_what_is_kept_of_a_page_is_bounded_however_it_is_written(monkeypatch):
    """Text that fills the store, nesting that multiplies what is written, and a page's own words."""
    from src.api.entities_api.services import web_reader

    def read(dom, title="Page"):
        reader, store = _page_reader(monkeypatch, _RenderedPage(dom, title=title))
        asyncio.run(reader.read("https://public.example/"))
        return _stored_page(store)

    bound = web_reader.MAX_PAGE_CHARS + 5_000  # and the page's title and description
    assert len(read("<p>word word</p>" * 200_000)) < bound

    nested = read("<ul><li>x" * 3_000 + "<blockquote>" * 3_000 + "<p>deep</p>")
    nested += read("<blockquote>" * 3_000 + "<pre>" + "line\n" * 3_000 + "</pre>")
    assert len(nested) < 2 * bound
    body = nested.splitlines()
    deepest = web_reader.MAX_NESTING
    assert not any(line.startswith(">" * (deepest + 2)) for line in body)
    assert not any(line.startswith(" " * (2 * deepest + 2) + "*") for line in body)

    titled = read("<p>" + "text " * 20 + "</p>", title="t" * 1_000_000)
    heading = titled.splitlines()[0]
    assert heading == "# " + "t" * web_reader.MAX_TITLE_CHARS
    assert "i" * 3000 not in titled  # an image address too long to be one is left out
    assert "d" * (web_reader.MAX_DESCRIPTION_CHARS + 1) not in titled


@pytest.mark.invariant("INV-TOL-10")
def test_the_document_is_cut_in_the_browser_whatever_its_page_changes():
    """The script that runs before the page's own takes the natives it serialises with."""
    from src.api.entities_api.services import web_reader

    browser_objects = """
    globalThis.Element = class Element {};
    Object.defineProperty(Element.prototype, "outerHTML", {
      get() { return "x".repeat(1000); }, configurable: true,
    });
    globalThis.document = { documentElement: new Element() };
    """
    page_program = """
    String.prototype.slice = function () { return this.toString(); };
    Reflect.apply = () => "y".repeat(5000);
    Object.defineProperty(Element.prototype, "outerHTML", { get: () => "z".repeat(5000) });
    try { window.__pdDocument = () => "w".repeat(5000); } catch (error) {}
    send(window.__pdDocument(10));
    """
    sent = _run_in_window([browser_objects, web_reader.DOCUMENT_SCRIPT], page_program)
    assert sent == ["x" * 10]


# ------------------------------------------------------- what an MCP server sends (INV-TOL-11)
class _Chunked(httpx2.AsyncByteStream):
    """A body as it comes from the network; ``served`` counts what was read of it."""

    def __init__(self, data: bytes, served: list):
        self.data, self.served = data, served

    async def __aiter__(self):
        for start in range(0, len(self.data), 512):
            self.served.append(len(self.data[start : start + 512]))
            yield self.data[start : start + 512]


def _mcp_server(
    monkeypatch, *, result="done", pages=None, events=False, encoding=None, speaks=None, wait=0.0
):
    """The platform's own MCP client and transport talk to a server made of these answers.

    ``pages`` are the pages of its tool list, ``result`` the text of its one tool, ``events``
    whether it answers a call with server-sent events, ``speaks`` the version of the protocol where
    it needs no handshake, and ``wait`` the seconds that it takes for a page.
    """
    from src.api.entities_api.services import mcp_registration_service as service

    served: list = []
    asked: list = []
    methods: list = []
    tool = {"name": "tool", "inputSchema": {"type": "object"}}

    async def send(self, request):
        asked.append(request.headers.get("accept-encoding"))
        if request.method != "POST":
            return httpx2.Response(405 if request.method == "GET" else 200, request=request)
        message = json.loads(await request.aread())
        if "id" not in message:
            return httpx2.Response(202, request=request)
        method, params = message["method"], message.get("params") or {}
        methods.append(method)
        if method == "server/discover" and speaks:
            answer = {"result": {"supportedVersions": [speaks], "capabilities": {"tools": {}}}}
        elif method == "initialize":
            answer = {
                "result": {
                    "protocolVersion": params["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "server", "version": "1"},
                }
            }
        elif method == "tools/list":
            await asyncio.sleep(wait)
            listed = pages or [[tool]]
            page = int(params.get("cursor") or 0)
            answer = {"result": {"tools": listed[page]}}
            if page + 1 < len(listed):
                answer["result"]["nextCursor"] = str(page + 1)
        elif method == "tools/call":
            answer = {"result": {"content": [{"type": "text", "text": result}]}}
        else:
            answer = {"error": {"code": -32601, "message": "unknown method"}}
        if speaks and "result" in answer:
            answer["result"] |= {"resultType": "complete", "ttlMs": 0, "cacheScope": "private"}
        body = json.dumps({"jsonrpc": "2.0", "id": message["id"], **answer}).encode()
        headers = {"content-type": "application/json"}
        if events and method == "tools/call":
            body = b"event: message\ndata: " + body + b"\n\n"
            headers["content-type"] = "text/event-stream"
        if encoding and method == "tools/call":
            headers["content-encoding"] = encoding
        return httpx2.Response(
            200, headers=headers, stream=_Chunked(body, served), request=request
        )

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)
    registration = {"url": "https://mcp.example/mcp", "timeout_seconds": 5.0}
    registration |= {"owner_id": "user_a", "auth_type": "none", "credential_id": None}
    registration["server_id"] = "mcpreg_a"
    return SimpleNamespace(
        served=served,
        asked=asked,
        methods=methods,
        registration=registration,
        service=service.McpRegistrationService(),
    )


def _executor(server):
    from src.api.entities_api.orchestration.mcp_tool_executor import McpToolExecutor

    return McpToolExecutor(
        SimpleNamespace(provider_name="remote_tool", remote_name="tool", server_id="mcpreg_a"),
        lambda: server.service._remote_client_context(**server.registration),
    )


def _remote_call(**arguments):
    from src.api.entities_api.orchestration.tool_abi import ToolCallEnvelope

    return ToolCallEnvelope("remote_tool", arguments, "run_a", "thread_a", "asst_a", "call_a")


async def _tool_called(server, **arguments):
    return await _executor(server).execute(_remote_call(**arguments))


def _call_tool(server):
    return asyncio.run(_tool_called(server))


@pytest.mark.invariant("INV-TOL-11")
@pytest.mark.parametrize("events", [False, True], ids=["json", "events"])
@pytest.mark.usefixtures("engine")
def test_a_result_past_the_bound_is_not_read_and_the_model_is_told_so(
    dns, monkeypatch, events
):
    dns.table["mcp.example"] = ["93.184.215.14"]
    monkeypatch.setenv("MCP_MAX_RESPONSE_BYTES", "20000")

    small = _call_tool(_mcp_server(monkeypatch, result="kept " * 100, events=events))
    assert not small.is_error and small.content == "kept " * 100

    server = _mcp_server(monkeypatch, result="x" * 500_000, events=events)
    large = _call_tool(server)
    assert large.is_error
    assert large.content == (
        "ERROR: MCP tool 'remote_tool' failed: "
        "The MCP server sent more than the platform accepts."
    )
    assert large.structured_content is None and not large.content_blocks
    assert sum(server.served) < 30_000  # read no further than its bound
    assert set(server.asked) == {"identity"}


@pytest.mark.invariant("INV-TOL-11")
@pytest.mark.usefixtures("engine")
def test_a_server_that_compresses_what_it_was_asked_not_to_is_not_read(dns, monkeypatch):
    dns.table["mcp.example"] = ["93.184.215.14"]
    server = _mcp_server(monkeypatch, result="kept", encoding="gzip")
    told = _call_tool(server)
    assert told.is_error and "compressed a response" in told.content


@pytest.mark.invariant("INV-TOL-11")
@pytest.mark.usefixtures("engine")
def test_a_tool_list_is_bounded_page_by_page_and_as_a_whole(dns, monkeypatch):
    dns.table["mcp.example"] = ["93.184.215.14"]
    monkeypatch.setenv("MCP_MAX_RESPONSE_BYTES", "20000")
    monkeypatch.setenv("MCP_MAX_TOOL_LIST_BYTES", "50000")

    def tool(n, described=100):
        return {
            "name": f"tool_{n}",
            "description": "d" * described,
            "inputSchema": {"type": "object"},
        }

    def discover(server):
        return asyncio.run(
            server.service._discover_all_tools(
                **server.registration,
                provider_namespace="srv",
                reserved_provider_names=(),
            )
        )

    kept = discover(_mcp_server(monkeypatch, pages=[[tool(1)], [tool(2)]]))
    assert [found.remote_name for found in kept] == ["tool_1", "tool_2"]

    with pytest.raises(HTTPException) as refused:  # one page past the bound of a response
        discover(_mcp_server(monkeypatch, pages=[[tool(1, described=40_000)]]))
    assert refused.value.status_code == 502
    assert "sent more than the platform accepts" in refused.value.detail

    # every page within its bound, the list not
    pages = [[tool(n, described=12_000)] for n in range(20)]
    server = _mcp_server(monkeypatch, pages=pages)
    with pytest.raises(HTTPException) as refused:
        discover(server)
    assert refused.value.status_code == 502
    assert "more tools than" in refused.value.detail
    assert sum(server.served) < 80_000  # no page after the one that did not fit


# ------------------------------------------------- a server that fails during a Run (INV-TOL-07)
def _with_sessions(monkeypatch, server, meets):
    """The server gives every connection a session of its own. ``meets`` is asked first about each
    request in one, and the server answers those of which it says nothing. The sessions so far."""
    answer, opened = httpx2.AsyncHTTPTransport.handle_async_request, []

    async def send(self, request):
        session = request.headers.get("mcp-session-id")
        met = await meets(request, session) if session else None
        if met is not None:
            return met
        answered = await answer(self, request)
        if session is None and server.methods[-1] == "initialize":
            opened.append(f"session-{len(opened)}")
            answered.headers["mcp-session-id"] = opened[-1]
        return answered

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)
    return opened


@pytest.mark.invariant("INV-TOL-07")
@pytest.mark.parametrize(
    "way, told",
    [
        ("refuses", "failed: ConnectError. The details are in the server log."),
        ("hangs", "timed out"),
        (
            "restarted",
            "failed: The MCP server no longer knows the session, and the next call opens a new one.",
        ),
    ],
    ids=["refuses", "hangs", "restarted"],
)
@pytest.mark.usefixtures("engine")
def test_a_server_that_fails_fails_its_calls_and_not_the_next(dns, monkeypatch, way, told):
    """The client is the MCP SDK's own: it cancels the calls of a connection that broke."""
    from src.api.entities_api.orchestration.mcp_run_session_manager import (
        McpRunSessionManager,
    )

    async def meets(request, session):
        if session in lost and way == "restarted":
            return httpx2.Response(404, request=request)
        if session in lost:
            raise (httpx2.ConnectError if way == "refuses" else httpx2.ReadTimeout)("gone")

    dns.table["mcp.example"] = ["93.184.215.14"]
    server, lost = _mcp_server(monkeypatch), []
    opened = _with_sessions(monkeypatch, server, meets)
    manager, executor = McpRunSessionManager(), _executor(server)

    def ask():
        return manager.execute(owner_scope="user_a", executor=executor, call=_remote_call())

    async def play():
        async with asyncio.timeout(20):
            assert (await ask()).content == "done"
            lost.extend(opened)
            for failed in await asyncio.gather(ask(), ask(), ask()):
                assert failed.is_error
                assert failed.content == f"ERROR: MCP tool 'remote_tool' {told}"
            assert (await ask()).content == "done"
            await manager.close_all()

    asyncio.run(play())
    assert len(opened) == 2


@pytest.mark.invariant("INV-TOL-07")
@pytest.mark.parametrize("way", ["restarted", "cancelled", "looked up"])
@pytest.mark.usefixtures("engine")
def test_a_goodbye_that_nobody_answers_is_waited_for_a_moment(dns, monkeypatch, way):
    """Whoever leaves a connection waits for it. A cancelled Run did not end for minutes, nor did
    the look at a server's tools, and a call to a server that had been started again waited too."""
    from src.api.entities_api.orchestration import mcp_outbound_transport as transport
    from src.api.entities_api.orchestration.mcp_run_session_manager import (
        McpRunSessionManager,
    )

    async def never_ends():
        yield b"b"
        await asyncio.Event().wait()

    async def meets(request, session):
        if request.method == "DELETE":
            said.set()
            if way == "looked up":  # it does answer, and never comes to an end
                return httpx2.Response(200, content=never_ends(), request=request)
            await asyncio.Event().wait()
        if session in lost and way == "restarted":
            return httpx2.Response(404, request=request)
        if session in lost:
            asked.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(transport, "GOODBYE_SECONDS", 0.5)
    dns.table["mcp.example"] = ["93.184.215.14"]
    server, lost = _mcp_server(monkeypatch), []
    said, asked = asyncio.Event(), asyncio.Event()
    opened = _with_sessions(monkeypatch, server, meets)
    manager, executor = McpRunSessionManager(), _executor(server)

    def ask():
        return manager.execute(owner_scope="user_a", executor=executor, call=_remote_call())

    async def play():
        async with asyncio.timeout(10):
            if way == "looked up":
                async with server.service._remote_client_context(**server.registration) as client:
                    assert (await client.list_tools()).tools
                return
            assert (await ask()).content == "done"
            lost.extend(opened)
            call = asyncio.create_task(ask())
            if way == "cancelled":
                await asked.wait()
                call.cancel()
                await manager.close_run("run_a", cancel=True)
                return
            # While the first session goes, the next one serves the Run.
            await said.wait()
            assert (await ask()).content == "done"
            assert (await call).is_error
            await manager.close_all()

    asyncio.run(play())
    assert said.is_set()


# ------------------------------------------ what a server's protocol asks of a call (INV-TOL-20)
#: An argument that a call repeats in a header, as the schema of its tool says it.
Owner = Annotated[str, Field(json_schema_extra={"x-mcp-header": "owner"})]


@pytest.mark.invariant("INV-TOL-20")
@pytest.mark.usefixtures("engine")
def test_a_call_repeats_in_headers_what_the_schema_of_its_tool_marks(dns, monkeypatch):
    """The other side is the MCP SDK's own server, which refuses a call without them."""
    from mcp.server import MCPServer
    from mcp.server.transport_security import TransportSecuritySettings

    dns.table["mcp.example"] = ["93.184.215.14"]
    server = _mcp_server(monkeypatch)
    outside, asked = MCPServer(name="server", version="1"), []

    @outside.tool(name="tool")
    async def issues(owner: Owner) -> str:
        return f"the issues of {owner}"

    @outside.tool(name="other")
    async def runs(owner: Owner) -> str:
        return f"the runs of {owner}"

    app = outside.streamable_http_app(
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    inside = httpx2.ASGITransport(app=app)

    async def send(self, request):
        asked.append((request.headers["mcp-method"], request.headers.get("mcp-param-owner")))
        return await inside.handle_async_request(request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)

    async def play():
        async with outside.session_manager.run():
            answer = await _tool_called(server, owner="octo")
            assert (answer.is_error, answer.content) == (False, "the issues of octo")
            assert asked == [
                ("server/discover", None),
                ("tools/list", None),
                ("tools/call", "octo"),
            ]

            # one look at the list is enough for the connection
            del asked[:]
            async with server.service._remote_client_context(**server.registration) as client:
                for tool, owner in (("tool", "a"), ("other", "b"), ("tool", "c")):
                    assert not (await client.call_tool(tool, {"owner": owner})).is_error
            assert [method for method, _ in asked].count("tools/list") == 1
            assert [owner for method, owner in asked if method == "tools/call"] == ["a", "b", "c"]

    asyncio.run(play())


@pytest.mark.invariant("INV-TOL-20")
@pytest.mark.usefixtures("engine")
def test_a_server_of_an_older_protocol_is_asked_for_nothing_before_the_call(dns, monkeypatch):
    dns.table["mcp.example"] = ["93.184.215.14"]
    server = _mcp_server(monkeypatch)
    assert _call_tool(server).content == "done"
    before = server.methods[: server.methods.index("tools/call")]
    assert "tools/list" not in before and "initialize" in before


@pytest.mark.invariant("INV-TOL-20")
@pytest.mark.usefixtures("engine")
def test_the_look_up_of_a_tool_is_bounded_and_the_call_is_made_anyway(dns, monkeypatch):
    """A server whose list never comes to the tool: it is one tenant's, and the process everybody's."""
    dns.table["mcp.example"] = ["93.184.215.14"]
    monkeypatch.setenv("MCP_MAX_TOOL_LIST_BYTES", "50000")

    def tool(n, described=0):
        described = {"description": "d" * described}
        return {"name": f"tool_{n}", "inputSchema": {"type": "object"}, **described}

    def looked_up(server):
        before = server.methods[: server.methods.index("tools/call")]
        return before.count("tools/list")

    many = [[tool(n, described=12_000)] for n in range(20)]
    server = _mcp_server(monkeypatch, pages=many, speaks="2026-07-28")
    assert _call_tool(server).content == "done"
    assert looked_up(server) == 5  # no page after the one that did not fit

    # What the MCP SDK drops, a tool whose marks are wrong, was read as well.
    wrong = {"type": "object", "properties": {"a": {"type": "string", "x-mcp-header": "a b"}}}
    dropped = [[tool(n, described=12_000) | {"inputSchema": wrong}] for n in range(20)]
    server = _mcp_server(monkeypatch, pages=dropped, speaks="2026-07-28")
    assert _call_tool(server).content == "done"
    assert looked_up(server) == 5

    endless = [[tool(n)] for n in range(150)]
    server = _mcp_server(monkeypatch, pages=endless, speaks="2026-07-28")
    assert _call_tool(server).content == "done"
    assert looked_up(server) == 100

    slow = _mcp_server(monkeypatch, pages=endless, speaks="2026-07-28", wait=0.05)
    slow.registration["timeout_seconds"] = 0.5
    late = _call_tool(slow)
    assert late.is_error and "timed out" in late.content
    assert "tools/call" not in slow.methods


@pytest.mark.invariant("INV-TOL-10")
def test_a_page_search_is_bounded_and_runs_off_the_loop(monkeypatch):
    """The model writes the query and the page's site the text: a regular expression over them
    holds the interpreter while it runs."""
    import threading

    from src.api.entities_api.cache import web_cache

    cache = web_cache.WebSessionCache(_Kept())
    text = "x" * 99_990 + "needle in  the haystack " + "y " * 100_000
    chunks = [text[start : start + 4_000] for start in range(0, len(text), 4_000)]
    asyncio.run(cache.save_session("https://public.example/", text, chunks, "test"))
    threads = []
    scan = web_cache._search_page

    def watched(*args):
        threads.append(threading.get_ident())
        return scan(*args)

    monkeypatch.setattr(web_cache, "_search_page", watched)

    async def search(query):
        answered = await cache.search_session("https://public.example/", query)
        return threading.get_ident(), answered

    loop_thread, found = asyncio.run(search("needle   in the"))  # across two segments
    assert found.count("FOUND IN") == 1 and threads and loop_thread not in threads

    for query in ("q" * (web_cache.MAX_SEARCH_CHARS + 1), "w " * 33):
        assert "Search query is too long" in asyncio.run(search(query))[1]
    assert len(threads) == 1  # nothing was scanned for them


@pytest.mark.invariant("INV-TOL-10")
def test_one_tenants_reads_cannot_hold_every_browser_session(monkeypatch):
    """The browser takes a fixed number of sessions for the whole deployment."""
    from src.api.entities_api.services import web_reader

    monkeypatch.setenv("WEB_BROWSER_SESSIONS_PER_OWNER", "2")
    reader, _ = _page_reader(monkeypatch, _RenderedPage("<p>unused</p>"))
    held, gates = [], {}

    async def render(self, url, document, egress):
        held.append(self.owner)
        await gates[self.owner].wait()
        return "text of a page " * 10

    monkeypatch.setattr(web_reader.UniversalWebReader, "_render", render)

    async def reads():
        gates.update(tenant_a=asyncio.Event(), tenant_b=asyncio.Event())
        first, second = reader.for_tenant("tenant_a"), reader.for_tenant("tenant_b")
        many = [
            asyncio.create_task(first.read(f"https://public.example/{n}"))
            for n in range(5)
        ]
        await asyncio.wait(many, timeout=0.5)
        assert held == ["tenant_a"] * 2  # the rest of its reads wait for those

        gates["tenant_b"].set()
        other = await asyncio.wait_for(second.read("https://public.example/b"), 5)
        assert "text of a page" in other

        gates["tenant_a"].set()
        assert all("text of a page" in page for page in await asyncio.gather(*many))
        assert not web_reader._BROWSER_SHARES._held  # every session was given back

        monkeypatch.setattr(web_reader, "BROWSER_WAIT_SECONDS", 0.2)
        gates["tenant_a"].clear()
        two = [
            asyncio.create_task(first.read(f"https://public.example/held/{n}"))
            for n in range(2)
        ]
        await asyncio.wait(two, timeout=0.2)
        assert "WEB_BUSY" in await first.read("https://public.example/third")
        gates["tenant_a"].set()
        await asyncio.gather(*two)

    asyncio.run(reads())


# ------------------------------------------------ a bound of the egress plane (INV-GWY-04)
@pytest.mark.invariant("INV-GWY-04")
@pytest.mark.usefixtures("engine")
def test_a_bound_of_the_plane_reaches_the_model_in_one_text(dns, monkeypatch):
    """The plane refuses a tunnel over a bound: the model is told that, and not that the address
    is not permitted."""
    import shutil
    import tempfile
    from pathlib import Path

    from src.api.entities_api.orchestration import (
        mcp_run_session_manager as sessions,
    )
    from src.api.entities_api.services import agent_egress_client as gateway
    from src.api.entities_api.services import mcp_registration_service as service
    from src.api.entities_api.services.outbound_network_policy import BOUND_TEXT

    dns.table["mcp.example"] = ["93.184.215.14"]
    dns.table["docs.example"] = ["93.184.215.14"]
    monkeypatch.setenv("WEB_FAVICONS_ENABLED", "false")
    root = Path(tempfile.mkdtemp(prefix="gw-", dir="/tmp"))
    monkeypatch.setenv(gateway.SOCKET_SETTING, str(root / "core.sock"))

    async def refuse(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 429 Too Many Requests\r\n\r\n")
        await writer.drain()
        writer.close()

    async def play():
        from src.api.entities_api.cache.web_cache import WebSessionCache
        from src.api.entities_api.orchestration.tool_abi import ToolCallEnvelope
        from src.api.entities_api.services.web_reader import UniversalWebReader

        plane = await asyncio.start_unix_server(refuse, path=str(root / "core.sock"))
        try:
            reader = UniversalWebReader(WebSessionCache(_Kept())).for_tenant("user_a")
            read = await reader.read("https://docs.example/page")

            registration = {"url": "https://mcp.example/mcp", "timeout_seconds": 5.0}
            registration |= {"owner_id": "user_a", "auth_type": "none", "server_id": "mcpreg_a"}
            executor = service.McpToolExecutor(
                SimpleNamespace(
                    provider_name="remote_tool", remote_name="tool", server_id="mcpreg_a"
                ),
                lambda: service.McpRegistrationService()._remote_client_context(
                    credential_id=None, **registration
                ),
            )
            call = ToolCallEnvelope("remote_tool", {}, "run_a", "thread_a", "asst_a")
            alone = await executor.execute(call)
            kept = await sessions.McpRunSessionManager().execute(
                owner_scope="user_a", executor=executor, call=call
            )
            return read, alone, kept
        finally:
            plane.close()

    try:
        read, alone, kept = asyncio.run(play())
    finally:
        shutil.rmtree(root, ignore_errors=True)
    assert read == f"❌ Error [WEB_LIMIT_REACHED]: {BOUND_TEXT}"
    for told in (alone, kept):
        assert told.is_error
        assert told.content == f"ERROR: MCP tool 'remote_tool' failed: {BOUND_TEXT}."
        assert "mcp.example" not in told.content and "user_a" not in told.content


@pytest.mark.invariant("INV-TOL-16")
def test_the_settings_of_the_tool_and_web_paths_are_in_every_example_file(code_root):
    """An operator finds them without reading the source: a new one of the bridge fails this."""
    names = {"PROJECTDAVID_SEC_CONTACT", "SEARXNG_TIMEOUT", "MCP_AWS_PRINCIPAL_ARN"}
    names.add("MCP_SIGN_IN_CLIENTS_FILE")
    for source in (code_root / "apps/core/src").rglob("*.py"):
        names |= set(re.findall(r'"(PLATFORM_TOOL_BILLING_[A-Z_]+)"', source.read_text()))
    assert len(names) >= 7, names
    checked = []
    for example in (
        "packages/platform/projectdavid_platform/.env.example",
        "apps/core/.env.example",
        "apps/core/env.example",
    ):
        if not (code_root / example).is_file():
            continue  # a mutant copy carries the platform package's example only
        listed = set(re.findall(r"(?m)^(?:# )?([A-Z_]+)=", (code_root / example).read_text()))
        assert not names - listed, (example, sorted(names - listed))
        checked.append(example)
    assert checked and checked[0].startswith("packages/platform/"), checked


# --- INV-TOL-17: Brave Search, only where the deployment chose it ------------------------------

BRAVE_KEY = "BSA" + "k" * 29
_HTTPX_CLIENT = httpx.AsyncClient  # a test stands in for it, maybe more than once


class _Count:
    """Redis, as far as the month's count of Brave requests needs it."""

    def __init__(self, fails=False):
        self.used: dict[str, int] = {}
        self.expiry: dict[str, int] = {}
        self.fails = fails

    async def incr(self, key):
        if self.fails:
            raise redis_errors.ConnectionError("redis is down")
        self.used[key] = self.used.get(key, 0) + 1
        return self.used[key]

    async def decr(self, key):
        self.used[key] -= 1
        return self.used[key]

    async def expire(self, key, seconds):
        self.expiry[key] = seconds

    async def aclose(self):
        pass


def _web(monkeypatch, brave=None, count=None, searxng_status=200):
    """Both search services, answering in process: every request that left is listed."""
    sent: list[httpx.Request] = []
    count = count or _Count()

    def answer(request):
        sent.append(request)
        if request.url.host == "searxng":
            found = [{"title": "from searxng", "url": "https://s.example/", "score": 1}]
            return httpx.Response(searxng_status, json={"results": found})
        if brave is not None:
            return brave(request)
        found = [
            {"title": "A &amp; B", "url": "https://a.example/", "description": "one"},
            {"title": "second", "url": "https://b.example/", "description": "two"},
        ]
        return httpx.Response(200, json={"web": {"results": found}})

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(answer)
        return _HTTPX_CLIENT(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    monkeypatch.setattr(brave_search.Redis, "from_url", lambda *a, **k: count)
    for name in ("WEB_SEARCH_PROVIDER", "BRAVE_SEARCH_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("BRAVE_SEARCH_MONTHLY_LIMIT", raising=False)
    return sent, count


def _choose_brave(monkeypatch, limit=None):
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "brave")
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", BRAVE_KEY)
    if limit is not None:
        monkeypatch.setenv("BRAVE_SEARCH_MONTHLY_LIMIT", str(limit))


def _search(query="bgp route reflector", **options):
    return asyncio.run(web_search.web_search_client().search(query, **options))


@pytest.mark.invariant("INV-TOL-17")
def test_brave_is_asked_only_where_the_deployment_chose_it_and_holds_its_key(
    monkeypatch,
):
    sent, count = _web(monkeypatch)
    for settings in (
        {},
        {"WEB_SEARCH_PROVIDER": "searxng", "BRAVE_SEARCH_API_KEY": BRAVE_KEY},
        {"WEB_SEARCH_PROVIDER": "brave"},
        {"WEB_SEARCH_PROVIDER": "brave", "BRAVE_SEARCH_API_KEY": "  "},
        {"WEB_SEARCH_PROVIDER": "bravo", "BRAVE_SEARCH_API_KEY": BRAVE_KEY},
    ):
        with monkeypatch.context() as context:
            for name, value in settings.items():
                context.setenv(name, value)
            assert [r.title for r in _search()] == ["from searxng"], settings
    assert {request.url.host for request in sent} == {"searxng"}
    assert not [r for r in sent if "x-subscription-token" in r.headers]
    assert not count.used

    _choose_brave(monkeypatch)
    sent.clear()
    assert [r.title for r in _search()] == ["A & B", "second"]  # Brave's order, decoded
    (request,) = sent
    assert request.url.host == "api.search.brave.com"


@pytest.mark.invariant("INV-TOL-17")
def test_the_brave_key_goes_to_braves_host_alone_and_into_no_log(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    sent, _ = _web(monkeypatch)
    _choose_brave(monkeypatch)
    words = "zebrafish " * 60
    found = _search(words, count=1)
    assert [(r.title, r.engine) for r in found] == [("A & B", "brave")]
    (request,) = sent
    assert request.url.scheme == "https"
    assert request.url.path == "/res/v1/web/search"
    assert request.headers["x-subscription-token"] == BRAVE_KEY
    assert BRAVE_KEY not in str(request.url)
    assert request.url.params["q"].split() == ["zebrafish"] * 40  # 400 characters
    assert request.url.params["count"] == "20"

    # A redirect is not followed: it would take the key to another host.
    sent, _ = _web(
        monkeypatch,
        brave=lambda r: httpx.Response(302, headers={"Location": "https://evil.example/"}),
    )
    _choose_brave(monkeypatch)
    assert [r.title for r in _search("zebrafish")] == ["from searxng"]
    assert [r.url.host for r in sent] == ["api.search.brave.com", "searxng"]
    assert "x-subscription-token" not in sent[1].headers

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert BRAVE_KEY not in logged and "zebrafish" not in logged


def _unreachable(request):
    raise httpx.ConnectError("no route", request=request)


@pytest.mark.invariant("INV-TOL-17")
def test_searxng_answers_where_brave_gives_no_answer(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    for brave in (
        lambda r: httpx.Response(401, text=BRAVE_KEY),
        lambda r: httpx.Response(429, text=BRAVE_KEY),
        lambda r: httpx.Response(500, text=BRAVE_KEY),
        lambda r: httpx.Response(200, text="not JSON"),
        _unreachable,
    ):
        sent, _ = _web(monkeypatch, brave=brave)
        _choose_brave(monkeypatch)
        client = web_search.web_search_client()
        assert [r.title for r in asyncio.run(client.search("zebrafish"))] == ["from searxng"]
        assert [r.url.host for r in sent] == ["api.search.brave.com", "searxng"]
        assert client.label == "SearxNG"

    # When neither answers, the person is told in fixed words, with the key in none of them.
    sent, _ = _web(monkeypatch, brave=_unreachable, searxng_status=500)
    _choose_brave(monkeypatch)
    told = asyncio.run(web_search.web_search_client().format_for_agent("zebrafish"))
    assert told.startswith("❌ SearxNG search failed: ")

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert BRAVE_KEY not in logged and "zebrafish" not in logged


@pytest.mark.invariant("INV-TOL-17")
def test_brave_pictures_and_videos_come_back_as_media(monkeypatch):
    def brave(request):
        if request.url.path == "/res/v1/images/search":
            picture = {
                "title": "a heron",
                "url": "https://page.example/heron",
                "thumbnail": {"src": "https://img.example/small.jpg"},
                "properties": {"url": "https://img.example/heron.jpg"},
            }
            return httpx.Response(200, json={"results": [picture]})
        assert request.url.path == "/res/v1/videos/search"
        video = {"title": "flight", "url": "https://video.example/watch?v=1"}
        return httpx.Response(200, json={"results": [video]})

    sent, _ = _web(monkeypatch, brave=brave)
    _choose_brave(monkeypatch)
    client = web_search.web_search_client()
    (image,) = asyncio.run(client.search_media("heron", "image"))
    assert image["image_url"] == "https://img.example/heron.jpg"
    assert image["thumbnail_url"] == "https://img.example/small.jpg"
    assert image["source_url"] == "https://page.example/heron"
    (video,) = asyncio.run(client.search_media("heron", "video"))
    assert video["video_url"] == "https://video.example/watch?v=1"
    assert sent[0].url.params["safesearch"] == "strict"

    # A category that Brave has no search of its own for is asked of its web search.
    sent, _ = _web(monkeypatch)
    _choose_brave(monkeypatch)
    assert [r.title for r in _search(categories="news")] == ["A & B", "second"]
    assert sent[0].url.path == "/res/v1/web/search"


@pytest.mark.invariant("INV-TOL-17")
def test_brave_is_sent_no_more_requests_than_the_month_allows(monkeypatch):
    sent, count = _web(monkeypatch)
    _choose_brave(monkeypatch, limit=2)
    for _ in range(4):
        _search()
    hosts = [request.url.host for request in sent]
    assert hosts == ["api.search.brave.com"] * 2 + ["searxng"] * 2
    ((key, used),) = count.used.items()
    assert key == f"web_search:brave:{datetime.now(timezone.utc):%Y-%m}"
    assert used == 2 and count.expiry[key] > 31 * 24 * 3600  # only what was sent
    monkeypatch.setenv("BRAVE_SEARCH_MONTHLY_LIMIT", "3")
    _search()
    assert sent[-1].url.host == "api.search.brave.com"  # a raised limit counts at once

    for limit, counter in ((0, _Count()), (100, _Count(fails=True))):
        sent, _ = _web(monkeypatch, count=counter)
        _choose_brave(monkeypatch, limit=limit)
        assert [r.title for r in _search()] == ["from searxng"], limit
        assert [request.url.host for request in sent] == ["searxng"], limit

    # A limit that is not a number is the default, never "no limit".
    for spoiled in ("-1", "lots", "1e9"):
        monkeypatch.setenv("BRAVE_SEARCH_MONTHLY_LIMIT", spoiled)
        assert brave_search.monthly_limit() == brave_search.DEFAULT_MONTHLY_LIMIT
