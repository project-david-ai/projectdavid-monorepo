"""The web reader's egress: public addresses only, pinned per origin (PI-06, GAP-04)."""

import asyncio

import httpx
import pytest

from src.api.entities_api.services import outbound_network_policy as policy
from src.api.entities_api.services import web_egress
from src.api.entities_api.services.outbound_network_policy import OutboundPolicyError
from src.api.entities_api.services.web_egress import PinnedWebEgress, request_key

PUBLIC = "93.184.215.14"
OTHER = "93.184.215.20"


class Network:
    """DNS answers and a wire that records every request and answers from a handler."""

    def __init__(self):
        self.dns = {
            "public.example": [PUBLIC],
            "other.example": [OTHER],
            "internal.example": ["10.0.0.8"],
            "mixed.example": [PUBLIC, "10.0.0.8"],
            "xn--bcher-kva.example": ["93.184.215.30"],
            "bücher.example": ["93.184.215.30"],
        }
        self.lookups = []
        self.sent = []
        self.handler = lambda request: httpx.Response(200, content=b"ok")

    async def resolve(self, host, port):
        self.lookups.append(host)
        if host not in self.dns:
            raise OSError("no such host")
        return list(self.dns[host])

    async def send(self, request):
        await request.aread()
        self.sent.append(request)
        return self.handler(request)


@pytest.fixture
def network(monkeypatch):
    net = Network()

    async def handle_async_request(transport, request):
        return await net.send(request)

    monkeypatch.setattr(policy, "resolve_addresses", net.resolve)
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", handle_async_request
    )
    return net


def fetch(*calls):
    """Run fetches in one read; return the responses, or the exception of the first."""

    async def scenario():
        async with PinnedWebEgress() as egress:
            return [await egress.fetch(*call) for call in calls]

    return asyncio.run(scenario())


def test_connects_to_the_checked_address_with_the_original_host_name(network):
    (response,) = fetch(("GET", "https://public.example/a?b=1"))
    (wire,) = network.sent
    assert wire.url.host == PUBLIC
    assert wire.url.raw_path == b"/a?b=1"
    assert wire.headers["host"] == "public.example"
    assert wire.extensions["sni_hostname"] == "public.example"
    assert response.url == "https://public.example/a?b=1"
    assert (response.status, response.body) == (200, b"ok")


def test_a_non_default_port_stays_in_the_host_header(network):
    fetch(("GET", "http://public.example:8080/"))
    (wire,) = network.sent
    assert (wire.url.host, wire.url.port) == (PUBLIC, 8080)
    assert wire.headers["host"] == "public.example:8080"


def test_an_idn_host_is_sent_in_its_ascii_form(network):
    fetch(("GET", "https://bücher.example/"))
    (wire,) = network.sent
    assert wire.headers["host"] == "xn--bcher-kva.example"
    assert wire.extensions["sni_hostname"] == "xn--bcher-kva.example"


@pytest.mark.parametrize(
    "url",
    [
        "https://internal.example/",
        "https://mixed.example/",
        "https://unknown.example/",
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:6333/collections",
        "http://[::1]/",
        "file:///etc/passwd",
        "ftp://public.example/",
        "https://user:secret@public.example/",
    ],
)
def test_refuses_anything_but_public_http_before_connecting(network, url):
    with pytest.raises(OutboundPolicyError):
        fetch(("GET", url))
    assert network.sent == []


def test_each_origin_is_resolved_once_per_read(network):
    async def scenario():
        async with PinnedWebEgress() as egress:
            await egress.fetch("GET", "https://public.example/one")
            network.dns["public.example"] = ["10.0.0.8"]  # DNS rebinding
            await egress.fetch("GET", "https://public.example/two")

    asyncio.run(scenario())
    assert [wire.url.host for wire in network.sent] == [PUBLIC, PUBLIC]
    assert network.lookups == ["public.example"]


def test_redirects_are_followed_here_and_each_hop_is_checked(network):
    def handler(request):
        if request.headers["host"] == "public.example":
            return httpx.Response(302, headers={"Location": "https://other.example/b"})
        return httpx.Response(200, content=b"final")

    network.handler = handler
    (response,) = fetch(("GET", "https://public.example/a"))
    assert [wire.url.host for wire in network.sent] == [PUBLIC, OTHER]
    assert (response.url, response.status, response.body) == (
        "https://other.example/b",
        200,
        b"final",
    )
    assert "location" not in {name.lower() for name in response.headers}


@pytest.mark.parametrize(
    "location",
    [
        "http://169.254.169.254/latest/meta-data/",
        "https://internal.example/",
        "file:///etc/passwd",
    ],
)
def test_a_redirect_to_a_refused_destination_is_refused(network, location):
    network.handler = lambda request: httpx.Response(
        302, headers={"Location": location}
    )
    with pytest.raises(OutboundPolicyError):
        fetch(("GET", "https://public.example/a"))
    assert [wire.url.host for wire in network.sent] == [PUBLIC]


def test_too_many_redirects_are_refused(network):
    network.handler = lambda request: httpx.Response(
        302, headers={"Location": "/again"}
    )
    with pytest.raises(OutboundPolicyError, match="Too many redirects"):
        fetch(("GET", "https://public.example/a"))
    assert len(network.sent) == web_egress.MAX_REDIRECTS + 1


@pytest.mark.parametrize(
    "status, method, body",
    [
        (302, "GET", b""),
        (303, "GET", b""),
        (307, "POST", b"a=1"),
        (308, "POST", b"a=1"),
    ],
)
def test_redirect_methods_follow_the_browser_rules(network, status, method, body):
    def handler(request):
        if request.url.raw_path == b"/form":
            return httpx.Response(status, headers={"Location": "/done"})
        return httpx.Response(200)

    network.handler = handler
    fetch(
        (
            "POST",
            "https://public.example/form",
            {"Content-Type": "application/x-www-form-urlencoded"},
            b"a=1",
        )
    )
    first, second = network.sent
    assert (first.method, first.content) == ("POST", b"a=1")
    assert (second.method, second.content) == (method, body)
    assert ("content-type" in second.headers) == bool(body)


def test_authorization_does_not_cross_origins(network):
    def handler(request):
        if request.url.raw_path == b"/a":
            return httpx.Response(302, headers={"Location": "/b"})
        if request.url.raw_path == b"/b":
            return httpx.Response(302, headers={"Location": "https://other.example/c"})
        return httpx.Response(200)

    network.handler = handler
    fetch(("GET", "https://public.example/a", {"Authorization": "Bearer t"}))
    assert [wire.headers.get("authorization") for wire in network.sent] == [
        "Bearer t",
        "Bearer t",
        None,
    ]


def test_browser_cookies_and_hop_headers_are_not_forwarded(network):
    fetch(
        (
            "GET",
            "https://public.example/",
            {
                "Cookie": "from=browser",
                "Host": "internal.example",
                "Proxy-Authorization": "Basic x",
                "Accept-Encoding": "br",
                "X-Kept": "yes",
            },
        )
    )
    (wire,) = network.sent
    assert "cookie" not in wire.headers
    assert "proxy-authorization" not in wire.headers
    assert wire.headers["host"] == "public.example"
    assert wire.headers["accept-encoding"] == "gzip, deflate"
    assert wire.headers["x-kept"] == "yes"


def test_cookies_live_in_the_read_and_follow_the_site(network):
    def handler(request):
        if request.url.raw_path == b"/login":
            return httpx.Response(200, headers={"Set-Cookie": "sid=1; Path=/"})
        return httpx.Response(200)

    network.handler = handler
    login, _same, _other = fetch(
        ("GET", "https://public.example/login"),
        ("GET", "https://public.example/next"),
        ("GET", "https://other.example/"),
    )
    assert "set-cookie" not in {name.lower() for name in login.headers}
    assert [wire.headers.get("cookie") for wire in network.sent] == [
        None,
        "sid=1",
        None,
    ]
    fetch(("GET", "https://public.example/next"))  # a new read starts with no cookies
    assert network.sent[-1].headers.get("cookie") is None


def test_responses_and_reads_are_bounded(network, monkeypatch):
    network.handler = lambda request: httpx.Response(200, content=b"x" * 64)
    monkeypatch.setattr(web_egress, "MAX_RESPONSE_BYTES", 63)
    with pytest.raises(OutboundPolicyError, match="too large"):
        fetch(("GET", "https://public.example/"))

    monkeypatch.setattr(web_egress, "MAX_RESPONSE_BYTES", 64)
    monkeypatch.setattr(web_egress, "MAX_READ_BYTES", 100)
    with pytest.raises(OutboundPolicyError, match="too large"):
        fetch(("GET", "https://public.example/1"), ("GET", "https://public.example/2"))

    monkeypatch.setattr(web_egress, "MAX_READ_BYTES", 1000)
    monkeypatch.setattr(web_egress, "MAX_REQUESTS", 2)
    with pytest.raises(OutboundPolicyError, match="budget"):
        fetch(
            ("GET", "https://other.example/1"),
            ("GET", "https://other.example/2"),
            ("GET", "https://other.example/3"),
        )


def test_a_finished_read_sends_nothing(network):
    async def scenario():
        egress = PinnedWebEgress()
        await egress.aclose()
        await egress.fetch("GET", "https://public.example/")

    with pytest.raises(OutboundPolicyError):
        asyncio.run(scenario())
    assert network.sent == []


def test_request_keys_match_the_way_browsers_send_urls():
    assert request_key("https://Public.Example:443/a#top") == request_key(
        "https://public.example/a"
    )
    assert request_key("https://public.example") == request_key(
        "https://public.example/"
    )
    assert request_key("https://public.example/a") != request_key(
        "http://public.example/a"
    )
