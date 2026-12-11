"""The web reader renders pages but never lets the browser reach the network (PI-06)."""

import asyncio
from types import SimpleNamespace

import pytest

from src.api.entities_api.services import web_reader
from src.api.entities_api.services.outbound_network_policy import OutboundPolicyError
from src.api.entities_api.services.web_egress import EgressResponse

PAGE = "<html><head><title>Public page</title></head><body><p>{}</p></body></html>"


class Egress:
    """Stands in for PinnedWebEgress: answers from a table, or fails."""

    def __init__(self, answers=None, error=None):
        self.answers = answers or {}
        self.error = error
        self.fetched = []
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        self.closed = True

    async def fetch(self, method, url, headers=None, body=None):
        self.fetched.append((method, url))
        if self.error is not None:
            raise self.error
        return self.answers[url]


class Route:
    def __init__(self, url, resource_type="script", method="GET"):
        self.request = SimpleNamespace(
            url=url,
            resource_type=resource_type,
            method=method,
            headers={"accept": "*/*"},
            post_data_buffer=None,
        )
        self.outcome = None

    async def abort(self, *args):
        self.outcome = ("abort",)

    async def fulfill(self, **kwargs):
        self.outcome = ("fulfill", kwargs)

    async def continue_(self, *args, **kwargs):
        self.outcome = ("continue",)


class Browser:
    """A CDP browser whose page asks the context's route for its navigation."""

    def __init__(self):
        self.context_options = None
        self.routes = []
        self.web_socket_routes = []
        self.navigations = []
        self.closed = False

    async def new_context(self, **options):
        self.context_options = options
        return self

    async def route(self, pattern, handler):
        self.routes.append((pattern, handler))

    async def route_web_socket(self, pattern, handler):
        self.web_socket_routes.append((pattern, handler))

    async def new_page(self):
        return self

    async def goto(self, url, **options):
        route = Route(url, resource_type="document")
        await self.routes[-1][1](route)
        self.navigations.append((url, route.outcome))
        if route.outcome[0] != "fulfill":
            return None
        self.html = route.outcome[1]["body"].decode("utf-8")
        return SimpleNamespace(status=route.outcome[1]["status"])

    async def wait_for_selector(self, *args, **kwargs):
        return None

    async def evaluate(self, script):
        url = self.navigations[-1][0]
        return {
            "title": "Public page",
            "image": "",
            "description": "",
            "site_name": "",
            "page_url": url,
            "favicon": "",
        }

    async def content(self):
        return self.html

    async def close(self):
        self.closed = True


class Playwright:
    def __init__(self, browser):
        self.chromium = SimpleNamespace(connect_over_cdp=self._connect)
        self.browser = browser

    async def _connect(self, endpoint):
        return self.browser

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


@pytest.fixture
def reader(monkeypatch):
    monkeypatch.setenv("WEB_FAVICONS_ENABLED", "false")
    return web_reader.UniversalWebReader(SimpleNamespace())


def _no_browser():
    raise AssertionError("the browser must not be opened")


def test_a_refused_url_never_reaches_the_browser(reader, monkeypatch):
    egress = Egress(error=OutboundPolicyError("Destination is not permitted"))
    monkeypatch.setattr(web_reader, "PinnedWebEgress", lambda: egress)
    monkeypatch.setattr(web_reader, "async_playwright", _no_browser)
    answer = asyncio.run(reader._fetch_via_browserless("http://169.254.169.254/"))
    assert answer == web_reader.POLICY_REFUSAL
    assert egress.closed


def test_a_failed_page_fetch_is_reported_without_the_browser(reader, monkeypatch):
    url = "https://public.example/missing"
    egress = Egress({url: EgressResponse(url, 404, {}, b"gone")})
    monkeypatch.setattr(web_reader, "PinnedWebEgress", lambda: egress)
    monkeypatch.setattr(web_reader, "async_playwright", _no_browser)
    answer = asyncio.run(reader._fetch_via_browserless(url))
    assert answer == "❌ Error: Page navigation returned HTTP 404."


def test_the_browser_renders_the_fetched_page_without_a_network(reader, monkeypatch):
    final = "https://public.example/final"
    text = "public text " * 10
    egress = Egress(
        {
            "https://public.example/start": EgressResponse(
                final, 200, {"content-type": "text/html"}, PAGE.format(text).encode()
            )
        }
    )
    browser = Browser()
    monkeypatch.setattr(web_reader, "PinnedWebEgress", lambda: egress)
    monkeypatch.setattr(web_reader, "async_playwright", lambda: Playwright(browser))

    answer = asyncio.run(reader._fetch_via_browserless("https://public.example/start"))

    assert text.strip() in answer
    assert browser.context_options["proxy"] == {"server": web_reader.UNREACHABLE_PROXY}
    assert browser.context_options["service_workers"] == "block"
    assert [pattern for pattern, _ in browser.routes] == ["**/*"]
    assert [pattern for pattern, _ in browser.web_socket_routes] == ["**/*"]
    # The browser opens the final URL and its navigation is the page Core fetched.
    ((url, outcome),) = browser.navigations
    assert url == final and outcome[0] == "fulfill"
    assert egress.fetched == [("GET", "https://public.example/start")]
    assert browser.closed and egress.closed


@pytest.mark.parametrize("resource_type", sorted(web_reader.BLOCKED_RESOURCE_TYPES))
def test_heavy_resources_are_refused_without_fetching(reader, resource_type):
    egress = Egress()
    route = Route("https://cdn.example/asset", resource_type=resource_type)
    asyncio.run(reader._handle_route(route, egress, {}))
    assert route.outcome == ("abort",)
    assert egress.fetched == []


def test_page_requests_are_answered_by_the_egress(reader):
    url = "https://public.example/api"
    egress = Egress({url: EgressResponse(url, 200, {"x-a": "1"}, b"data")})
    route = Route(url, resource_type="xhr")
    asyncio.run(reader._handle_route(route, egress, {}))
    assert route.outcome == (
        "fulfill",
        {"status": 200, "headers": {"x-a": "1"}, "body": b"data"},
    )
    assert egress.fetched == [("GET", url)]


@pytest.mark.parametrize(
    "error",
    [OutboundPolicyError("Destination is not permitted"), RuntimeError("network")],
)
def test_a_refused_or_failed_request_is_aborted_never_continued(reader, error):
    route = Route("http://10.0.0.8/secret", resource_type="fetch")
    asyncio.run(reader._handle_route(route, Egress(error=error), {}))
    assert route.outcome == ("abort",)


def test_web_sockets_are_closed():
    closed = []

    class WebSocket:
        async def close(self, *args, **kwargs):
            closed.append(True)

    asyncio.run(web_reader.UniversalWebReader._refuse_web_socket(WebSocket()))
    assert closed == [True]
