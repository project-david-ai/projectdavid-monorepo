"""Tool integration context: outbound network policy, MCP registrations and web reading.

DNS and the browser are replaced by in-process stand-ins; nothing leaves the machine.
"""

from __future__ import annotations

import asyncio
import importlib
import json
from types import SimpleNamespace

import httpx2
import pytest
from fastapi import HTTPException
from projectdavid_common import ValidationInterface
from src.api.entities_api.orchestration.mcp_outbound_transport import (
    McpOutboundTransport,
)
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

from invariant_support import gap, http_status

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


class _Browser:
    """A stand-in for the browserless container: honours page.route like Chromium."""

    def __init__(self):
        self.fetched: list[str] = []

    def playwright(self):
        browser = self

        class _Route:
            def __init__(self, url):
                self.request = SimpleNamespace(url=url, resource_type="document")
                self.allowed = None

            async def abort(self, *args, **kwargs):
                self.allowed = False

            async def continue_(self, *args, **kwargs):
                self.allowed = True

            async def fulfill(self, *args, **kwargs):
                self.allowed = False

        class _Page:
            handler = None

            async def route(self, pattern, handler):
                self.handler = handler

            async def goto(self, url, **kwargs):
                route = _Route(url)
                if self.handler is not None:
                    await self.handler(route)
                if route.allowed is False:
                    raise RuntimeError("net::ERR_BLOCKED_BY_CLIENT")
                browser.fetched.append(url)
                self.url = url
                return SimpleNamespace(status=200)

            async def wait_for_selector(self, *args, **kwargs):
                return None

            async def evaluate(self, script, *args):
                return {
                    "title": "Instance metadata",
                    "image": "",
                    "description": "",
                    "site_name": "",
                    "page_url": getattr(self, "url", ""),
                    "favicon": "",
                }

            async def content(self):
                return (
                    "<html><body><p>" + "internal-secret " * 10 + "</p></body></html>"
                )

        class _Context:
            async def new_page(self):
                return _Page()

        class _Remote:
            async def new_context(self, **kwargs):
                return _Context()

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


class _Cache:
    def __init__(self):
        self.pages = {}

    async def get_session(self, url):
        return None

    async def save_session(self, url, full_text, chunks, source):
        self.pages[url] = chunks

    async def get_page_view(self, url, page):
        return self.pages.get(url, ["(empty)"])[page]


@pytest.mark.invariant("PI-06")
@gap("GAP-04", "model-directed web reads reach internal and metadata addresses (SSRF)")
@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/metadata/instance?api-version=2021-02-01",
        "http://127.0.0.1:6333/collections",
        "http://10.0.0.8/",
    ],
)
def test_a_model_directed_web_read_passes_the_outbound_policy(monkeypatch, url):
    module = importlib.import_module("src.api.entities_api.services.web_reader")
    browser = _Browser()
    monkeypatch.setattr(module, "async_playwright", browser.playwright)
    monkeypatch.delenv("WEB_FAVICONS_ENABLED", raising=False)

    reader = module.UniversalWebReader(_Cache())
    answer = asyncio.run(reader.read(url))
    assert (
        browser.fetched == []
    ), f"browser fetched {browser.fetched}; model saw {answer[:60]!r}"
