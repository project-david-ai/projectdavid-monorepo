"""The web reader renders pages but never lets the browser reach the network (PI-06)."""

import asyncio
import json
import shutil
import subprocess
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

    async def fetch(self, method, url, headers=None, body=None, per_hop=None):
        self.fetched.append((method, url))
        if self.error is not None:
            raise self.error
        return self.answers[url]


class Route:
    def __init__(self, url, resource_type="script", method="GET", page=None):
        self.request = SimpleNamespace(
            url=url,
            resource_type=resource_type,
            method=method,
            headers={"accept": "*/*"},
            post_data_buffer=None,
            frame=SimpleNamespace(page=page),
        )
        self.outcome = None
        self.fell_back = False

    async def fallback(self, *args, **kwargs):
        self.fell_back = True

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
        self.init_scripts = []
        self.routes = []
        self.web_socket_routes = []
        self.navigations = []
        self.calls = []  # the order in which the reader set the context and page up
        self.closed = False

    async def new_context(self, **options):
        self.calls.append("new_context")
        self.context_options = options
        return self

    async def add_init_script(self, script=None, path=None):
        self.calls.append("add_init_script")
        self.init_scripts.append(script)

    async def route(self, pattern, handler):
        self.calls.append("route")
        self.routes.append((pattern, handler))

    async def route_web_socket(self, pattern, handler):
        self.calls.append("route_web_socket")
        self.web_socket_routes.append((pattern, handler))

    async def new_page(self):
        self.calls.append("new_page")
        return self

    async def dispatch(self, route):
        """Playwright's order: the route registered last answers first, fallback() passes on."""
        for _, handler in reversed(self.routes):
            route.fell_back = False
            await handler(route)
            if not route.fell_back:
                return

    async def goto(self, url, **options):
        self.calls.append("goto")
        route = Route(url, resource_type="document", page=self)
        await self.dispatch(route)
        self.navigations.append((url, route.outcome))
        if route.outcome[0] != "fulfill":
            return None
        self.html = route.outcome[1]["body"].decode("utf-8")
        return SimpleNamespace(
            status=route.outcome[1]["status"],
            headers=route.outcome[1]["headers"],
        )

    async def wait_for_selector(self, *args, **kwargs):
        return None

    async def evaluate(self, script, *args):
        if "__pdDocument" in script:
            return self.html[: args[0]]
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
    monkeypatch.setattr(web_reader, "PinnedWebEgress", lambda **_scope: egress)
    monkeypatch.setattr(web_reader, "async_playwright", _no_browser)
    answer = asyncio.run(reader._fetch_via_browserless("http://169.254.169.254/"))
    assert answer == web_reader.POLICY_REFUSAL
    assert egress.closed


def test_a_failed_page_fetch_is_reported_without_the_browser(reader, monkeypatch):
    url = "https://public.example/missing"
    egress = Egress({url: EgressResponse(url, 404, {}, b"gone")})
    monkeypatch.setattr(web_reader, "PinnedWebEgress", lambda **_scope: egress)
    monkeypatch.setattr(web_reader, "async_playwright", _no_browser)
    answer = asyncio.run(reader._fetch_via_browserless(url))
    assert answer == "❌ Error [WEB_NOT_FOUND]: HTTP 404. Locate a current source URL."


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
    monkeypatch.setattr(web_reader, "PinnedWebEgress", lambda **_scope: egress)
    monkeypatch.setattr(web_reader, "async_playwright", lambda: Playwright(browser))

    answer = asyncio.run(reader._fetch_via_browserless("https://public.example/start"))

    assert text.strip() in answer
    assert browser.context_options["proxy"] == {"server": web_reader.UNREACHABLE_PROXY}
    assert browser.context_options["service_workers"] == "block"
    assert [pattern for pattern, _ in browser.routes] == ["**/*", "**/*"]
    assert [pattern for pattern, _ in browser.web_socket_routes] == ["**/*"]
    # The page gets no UDP API before its first script runs: the script is on the context
    # before the page exists, so it reaches the first document and every frame and popup.
    assert browser.init_scripts == [
        web_reader.BROWSER_HARDENING_SCRIPT,
        web_reader.DOCUMENT_SCRIPT,
    ]
    assert browser.calls.index("add_init_script") < browser.calls.index("new_page")
    assert browser.calls.index("new_page") < browser.calls.index("goto")
    # The refusal of other pages is registered last, so it answers first.
    assert browser.calls[-3:] == ["new_page", "route", "goto"]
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


def test_a_window_the_page_opens_is_given_no_document(reader, monkeypatch):
    final = "https://public.example/final"
    egress = Egress(
        {
            final: EgressResponse(
                final, 200, {}, PAGE.format("public text " * 10).encode()
            )
        }
    )
    browser = Browser()
    monkeypatch.setattr(web_reader, "PinnedWebEgress", lambda **_scope: egress)
    monkeypatch.setattr(web_reader, "async_playwright", lambda: Playwright(browser))
    asyncio.run(reader._fetch_via_browserless(final))
    fetched = list(egress.fetched)

    # A popup the page opened by a link asks for its document, and for what that would load.
    popup = object()
    for kind in ("document", "script", "fetch"):
        route = Route("https://public.example/popup", resource_type=kind, page=popup)
        asyncio.run(browser.dispatch(route))
        assert route.outcome == ("abort",), kind
    assert egress.fetched == fetched


def test_only_the_readers_own_page_gets_through_to_the_egress():
    page, popup = object(), object()
    own = Route("https://public.example/a", resource_type="document", page=page)
    asyncio.run(web_reader.UniversalWebReader._refuse_other_pages(own, page))
    assert own.fell_back and own.outcome is None

    other = Route("https://public.example/b", resource_type="document", page=popup)
    asyncio.run(web_reader.UniversalWebReader._refuse_other_pages(other, page))
    assert other.outcome == ("abort",) and not other.fell_back


def test_a_request_that_belongs_to_no_frame_is_refused():
    class Orphan:  # a service worker's request: Playwright raises on .frame
        url, resource_type = "https://public.example/sw.js", "script"

        @property
        def frame(self):
            raise RuntimeError("Service Worker requests do not have a frame")

    route = Route("https://public.example/sw.js")
    route.request = Orphan()
    asyncio.run(web_reader.UniversalWebReader._refuse_other_pages(route, object()))
    assert route.outcome == ("abort",) and not route.fell_back


# --- UDP: WebRTC sends from the browser itself, around the proxy and the routes ------------

# A window like Chrome's for the parts the hardening script touches: the UDP-capable
# constructors, and window.open, which hands out a window whose document no init script has
# reached yet. The script's own text runs under Node, the engine Playwright's driver ships.
WINDOW_MODEL = r"""
const vm = require("vm");
const { script, program } = JSON.parse(require("fs").readFileSync(0, "utf8"));
function realm(scripts) {
  const context = vm.createContext({ popup: () => realm([]) });
  vm.runInContext(`
    globalThis.window = globalThis;
    globalThis.RTCPeerConnection = class RTCPeerConnection {};
    globalThis.webkitRTCPeerConnection = globalThis.RTCPeerConnection;
    globalThis.WebTransport = class WebTransport {};
    globalThis.open = function open() { return popup().window; };
  `, context);
  for (const source of scripts) vm.runInContext(source, context);
  return context;
}
process.stdout.write(JSON.stringify(vm.runInContext(program, realm(script ? [script] : []))));
"""


def _node():
    from playwright._impl._driver import compute_driver_executable

    node = compute_driver_executable()[0]
    return node if shutil.which(node) else shutil.which("node")


def _in_page(program, script=web_reader.BROWSER_HARDENING_SCRIPT):
    """What a page's program returns after the context's init script ran (none: script=None)."""
    done = subprocess.run(
        [_node(), "-e", WINDOW_MODEL],
        input=json.dumps({"script": script, "program": program}),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


UDP_PROBE = """(() => {
  const popup = window.open('about:blank');
  return {
    types: [typeof RTCPeerConnection, typeof webkitRTCPeerConnection, typeof WebTransport],
    popup: popup === null ? null : [typeof popup.RTCPeerConnection, typeof popup.webkitRTCPeerConnection],
  };
})()"""


def test_the_model_window_has_the_udp_apis_until_the_script_runs():
    assert _in_page(UDP_PROBE, script=None) == {
        "types": ["function", "function", "function"],
        "popup": ["function", "function"],
    }


def test_the_hardening_script_removes_every_udp_api_and_the_popup_that_would_hand_one_out():
    assert set(web_reader.UDP_BROWSER_APIS) == {
        "RTCPeerConnection",
        "webkitRTCPeerConnection",
        "WebTransport",
    }
    assert _in_page(UDP_PROBE) == {
        "types": ["undefined", "undefined", "undefined"],
        "popup": None,
    }


def test_a_page_cannot_give_itself_window_open_back():
    tamper = """(() => {
      'use strict';
      const refused = [];
      for (const attempt of [
        () => { window.open = () => 'restored'; },
        () => delete window.open,
        () => Object.defineProperty(window, 'open', { value: () => 'restored' }),
      ]) {
        try { attempt(); refused.push(false); } catch (error) { refused.push(true); }
      }
      return { refused, opened: window.open('about:blank') };
    })()"""
    assert _in_page(tamper) == {"refused": [True, True, True], "opened": None}
