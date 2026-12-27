# src/api/entities_api/services/web_reader.py
import asyncio
import contextlib
import copy
import json
import logging
import os
import re
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional
from urllib.parse import urlsplit

import html2text
import httpx
from playwright.async_api import TimeoutError as BrowserTimeoutError
from playwright.async_api import async_playwright

# Import your cache class
from src.api.entities_api.cache.web_cache import WebSessionCache
from src.api.entities_api.services.favicon_resolver import (
    favicon_enabled,
    favicon_origin,
    resolve_favicon,
)
from src.api.entities_api.services.outbound_network_policy import (
    BOUND_TEXT,
    OutboundBoundReached,
    OutboundPolicyError,
)
from src.api.entities_api.services.web_egress import (
    EgressResponse,
    PinnedWebEgress,
    request_key,
)

logger = logging.getLogger("UniversalWebReader")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
)
NAVIGATION_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
# Downloads the reader never needs; the HTML keeps their tags.
BLOCKED_RESOURCE_TYPES = frozenset({"image", "media", "font", "stylesheet"})
# The browser context's own network: a proxy on the browser's loopback where nothing
# listens. Playwright proxies loopback traffic of Chromium contexts too, so a request that
# escapes interception (a redirect the browser follows itself, an HSTS upgrade, a
# preconnect, a WebSocket) fails here instead of reaching an internal address.
UNREACHABLE_PROXY = "http://127.0.0.1:9"
# Web APIs that open UDP sockets. The proxy stops every TCP and QUIC request of the page, but
# WebRTC sends its UDP from the browser itself, around both the proxy and the routes: a page
# script could probe any address the browser container reaches (measured on the browserless
# image: STUN, TURN and ICE checks to loopback, private, metadata and public addresses). No
# launch flag or Content-Security-Policy directive of Chrome closes that, so the page is not
# given the APIs.
UDP_BROWSER_APIS = ("RTCPeerConnection", "webkitRTCPeerConnection", "WebTransport")
# Runs in every document and frame of the context before the page's own scripts, and refuses
# window.open: a window the page opens hands its opener a document that this script has not
# reached yet, and that document has the native constructors for as long as the opener holds it.
# Windows that links and forms open are refused their documents instead (_refuse_other_pages).
BROWSER_HARDENING_SCRIPT = """
(() => {
  for (const name of __UDP_APIS__) {
    try { delete window[name]; } catch (error) {}
    if (name in window) {
      try {
        Object.defineProperty(window, name, { value: undefined, writable: false, configurable: false });
      } catch (error) {}
    }
  }
  const refuse = function open() { return null; };
  try {
    Object.defineProperty(window, "open", { value: refuse, writable: false, configurable: false });
  } catch (error) {}
})();
""".replace(
    "__UDP_APIS__", json.dumps(list(UDP_BROWSER_APIS))
)
# How much of one page the reader takes, converts and keeps (specs/009-tool-integration, FR-016,
# INV-TOL-10). The document is cut in the browser, so that a page whose scripts build a larger one
# never reaches Core whole, and again in Core, because a page can change its own objects. The
# conversion stops when its output is full: nested lists and quotes make it far larger than the
# document, which is also why they are followed only this deep.
MAX_DOCUMENT_CHARS = 4_000_000
MAX_PAGE_CHARS = 1_000_000
MAX_NESTING = 8
# The page's own words about itself.
MAX_TITLE_CHARS = 500
MAX_DESCRIPTION_CHARS = 2_000
MAX_ADDRESS_CHARS = 2_048
PAGE_CUT_NOTICE = "\n\n[The page was cut here: the rest of it was not kept.]"
# Conversions run on threads of their own: they never hold the event loop, and they never take the
# threads of the default pool, which other work of the process waits for.
_CONVERSIONS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="web-convert")
# Runs in every document before the page's own scripts. It serialises the document with natives
# taken then, and hands back no more than it is asked for.
DOCUMENT_SCRIPT = """
(() => {
  if (typeof Element !== "function") return;
  const serialise = Object.getOwnPropertyDescriptor(Element.prototype, "outerHTML").get;
  const apply = Reflect.apply;
  const cut = String.prototype.slice;
  Object.defineProperty(window, "__pdDocument", {
    value: (limit) => {
      const root = document.documentElement;
      return root ? apply(cut, apply(serialise, root, []), [0, limit]) : "";
    },
    writable: false,
    configurable: false,
  });
})();
"""
POLICY_REFUSAL = (
    "❌ Error: The web reader only fetches public internet addresses; "
    "this URL is not permitted."
)


SEC_CONTACT_ENV = "PROJECTDAVID_SEC_CONTACT"


def _navigation_headers(url: str) -> Optional[Dict[str, str]]:
    """Declare automated traffic to SEC; never invent a contact identity."""
    headers = dict(NAVIGATION_HEADERS)
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        # The outbound policy remains authoritative for malformed URLs.
        return headers
    if host == "sec.gov" or host.endswith(".sec.gov"):
        contact = os.getenv(SEC_CONTACT_ENV, "").strip()
        if not (
            re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", contact)
            and all(33 <= ord(char) <= 126 for char in contact)
        ):
            return None
        headers["User-Agent"] = f"Project David Research {contact}"
    return headers


def _hop_headers(url: str) -> Dict[str, str]:
    """What is chosen again for each hop: the operator's contact goes to sec.gov alone."""
    headers = _navigation_headers(url) or NAVIGATION_HEADERS
    return {"User-Agent": headers["User-Agent"]}


def _http_failure(status: int, headers: Dict[str, str]) -> Optional[str]:
    """Return bounded, trusted diagnostics, never remote error-page instructions."""
    if any(
        name.lower() == "cf-mitigated" and value.strip().lower() == "challenge"
        for name, value in headers.items()
    ):
        return "❌ Error [WEB_ACCESS_CHALLENGE]: Site requires a browser challenge. Use an accessible alternative source."
    if 200 <= status < 300:
        return None
    if status in (401, 403, 451):
        return f"❌ Error [WEB_ACCESS_DENIED]: HTTP {status}. Use an accessible alternative source."
    if status in (404, 410):
        return f"❌ Error [WEB_NOT_FOUND]: HTTP {status}. Locate a current source URL."
    if status == 429:
        return "❌ Error [WEB_RATE_LIMITED]: HTTP 429. Do not retry immediately; use another source."
    if status in (408, 504):
        return f"❌ Error [WEB_TIMEOUT]: HTTP {status}. Use another source."
    return f"❌ Error [WEB_HTTP_FAILURE]: HTTP {status}. Use another source."


# The browser takes a fixed number of sessions for the whole deployment (10 in the shipped
# compose files): one tenant's reads wait for their own, not for every other tenant's (FR-016).
DEFAULT_BROWSER_SESSIONS_PER_OWNER = 4
BROWSER_WAIT_SECONDS = 60.0


def _sessions_per_owner() -> int:
    value = os.getenv("WEB_BROWSER_SESSIONS_PER_OWNER", "").strip()
    if value.isdigit() and int(value) > 0:
        return int(value)
    return DEFAULT_BROWSER_SESSIONS_PER_OWNER


class _Shares:
    """How many reads of each owner hold a browser session now, in this process."""

    def __init__(self) -> None:
        self._held: Counter = Counter()
        self._lock = threading.Lock()

    def _take(self, owner: str) -> bool:
        with self._lock:
            if self._held[owner] >= _sessions_per_owner():
                return False
            self._held[owner] += 1
            return True

    @contextlib.asynccontextmanager
    async def of(self, owner: str):
        """One of the owner's sessions, waited for; False when none came free in time."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + BROWSER_WAIT_SECONDS
        taken = self._take(owner)
        while not taken and loop.time() < deadline:
            await asyncio.sleep(0.05)
            taken = self._take(owner)
        try:
            yield taken
        finally:
            if taken:
                with self._lock:
                    self._held[owner] -= 1
                    if not self._held[owner]:
                        del self._held[owner]


_BROWSER_SHARES = _Shares()


class _Full(Exception):
    """The conversion has written all that is kept of a page."""


class _PageMarkdown(html2text.HTML2Text):
    """HTML to Markdown, bounded in what it writes. One for each page: it keeps the state of the
    page that it reads."""

    def __init__(self, room: int) -> None:
        super().__init__()
        self.ignore_links = False
        self.ignore_images = False  # ALLOW images (rendered as markdown links)
        self.images_to_alt = True  # Use alt text for accessibility
        self.ignore_tables = False
        self.body_width = 0
        self._room = room
        self._deeper = {"ul": 0, "ol": 0, "blockquote": 0}

    def handle_tag(self, tag, attrs, start):
        # An abbreviation's text is collected by appending to one string, in quadratic time.
        if tag == "abbr":
            return
        if tag in self._deeper:
            depth = self.blockquote if tag == "blockquote" else len(self.list)
            if start and depth >= MAX_NESTING:
                self._deeper[tag] += 1
                return
            if not start and self._deeper[tag]:
                self._deeper[tag] -= 1
                return
        super().handle_tag(tag, attrs, start)

    def o(self, data, puredata=False, force=False):
        # One call writes a prefix before every line of its data: it is given only what fits.
        super().o(data[: self._room], puredata, force)

    def outtextf(self, s: str) -> None:
        super().outtextf(s[: self._room])
        self._room -= len(s)
        if self._room <= 0:
            raise _Full

    def written(self) -> str:
        """What was written when the conversion stopped."""
        return "".join(self.outtextlist).replace("&nbsp_place_holder;", " ")


def _page_markdown(html: str) -> str:
    """The Markdown of a document, cut to what is kept of a page. Pure Python: run it off the
    event loop."""
    converter = _PageMarkdown(MAX_PAGE_CHARS)
    cut = len(html) >= MAX_DOCUMENT_CHARS
    try:
        text = converter.handle(html[:MAX_DOCUMENT_CHARS])
    except _Full:
        cut = True
        text = converter.written()
    return text + PAGE_CUT_NOTICE if cut else text


def _short_address(value: object) -> str:
    """An address that a page declares, or nothing where it is too long to be one."""
    address = value if isinstance(value, str) else ""
    return address if len(address) <= MAX_ADDRESS_CHARS else ""


class UniversalWebReader:
    """
    The 'Eyes' of the agent.

    ARCHITECTURE:
    Pages are rendered by the 'browserless/chromium' container, driven over
    CDP, but the browser never touches the network itself: every request it
    makes is fetched by Core under the outbound policy (PI-06) and handed back
    (see web_egress.py). Optional favicon metadata is retrieved separately by
    the bounded resolver.
    """

    def __init__(self, cache_service: WebSessionCache):
        self.cache = cache_service

        # Config
        self.CHUNK_SIZE = 4000
        # This matches your docker-compose environment variable
        self.browser_ws = os.getenv("BROWSER_WS_ENDPOINT", "ws://browser:3000")

        self.garbage_triggers = [
            "enable javascript",
            "please wait",
            "loading...",
            "javascript is required",
            "checking your browser",
            "turn on js",
        ]

    @property
    def owner(self) -> Optional[str]:
        """The tenant whose reader this is (its cache view's): the agent egress plane bounds
        and records its reads per owner (spec 017)."""
        return getattr(self.cache, "tenant", None)

    def for_tenant(self, tenant: str) -> "UniversalWebReader":
        """
        The same reader, with the cache of one tenant only (INV-AUT-16).

        What the reader loaded for one tenant is not what another tenant scrolls or
        searches. The copy shares the settings; only its cache view differs, so every
        method below keeps its signature.
        """
        view = copy.copy(self)
        view.cache = self.cache.for_tenant(tenant)
        return view

    async def read(self, url: str, force_refresh: bool = False) -> str:
        """
        Action: Scrape a URL.
        1. Checks Redis.
        2. If missing, offloads fetch to 'browser' container.
        3. Returns Page 0.
        """
        # 1. Check Cache
        if not force_refresh:
            cached_session = await self.cache.get_session(url)
            if cached_session:
                logger.info("⚡ Cache Hit")
                return await self.cache.get_page_view(url, 0)

        # 2. Fetch Content (Strictly Remote)
        logger.info("🌐 Offloading fetch to Browser Service")
        content = await self._fetch_via_browserless(url)

        # 3. Process & Chunk
        clean_text = content.strip()
        if clean_text.startswith("❌ "):
            return clean_text
        if not clean_text or len(clean_text) < 50:
            # Fallback check for empty responses
            return "❌ Error [WEB_EMPTY_CONTENT]: No readable page content. Use another source."

        chunks = self._chunk_text(clean_text)

        # 4. Save to Redis
        await self.cache.save_session(
            url=url, full_text=clean_text, chunks=chunks, source="Remote Browserless"
        )

        # 5. Return Page 0
        return await self.cache.get_page_view(url, 0)

    async def scroll(self, url: str, page: int) -> str:
        return await self.cache.get_page_view(url, page)

    async def search(self, url: str, query: str) -> str:
        logger.info("🔍 Searching the cached page")
        return await self.cache.search_session(url, query)

    async def get_favicon(self, url: str) -> Optional[str]:
        """Return cached presentation metadata without fetching a page or icon."""
        if not favicon_enabled() or favicon_origin(url) is None:
            return None
        try:
            return await asyncio.wait_for(self.cache.get_favicon(url), timeout=0.25)
        except Exception:
            return None

    async def _cache_page_favicon(
        self, requested_url: str, final_url: str, declared_icon: Optional[str]
    ) -> None:
        """Best-effort side channel; never alter the agent-facing content."""
        if not favicon_enabled():
            return
        try:
            origin = favicon_origin(requested_url)
            if origin is None:
                return
            if favicon_origin(final_url) != origin:
                # Do not label the requested host with a different site's icon.
                await asyncio.wait_for(
                    self.cache.save_favicon(requested_url, None), timeout=0.25
                )
                return
            if await self.get_favicon(requested_url) is not None:
                return
            icon = await resolve_favicon(final_url, declared_icon, owner_id=self.owner)
            if icon is not None:
                await asyncio.wait_for(
                    self.cache.save_favicon(requested_url, icon), timeout=0.25
                )
        except Exception:
            # Metadata/cache failures cannot fail the web reader.
            return

    # --- INTERNAL HELPERS ---

    def _chunk_text(self, text: str) -> List[str]:
        return [
            text[i : i + self.CHUNK_SIZE] for i in range(0, len(text), self.CHUNK_SIZE)
        ]

    async def perform_serp_search(self, query: str) -> str:
        """
        Action: Search the Web (DuckDuckGo).
        Returns a numbered list of results with URLs for the Agent to select from.
        """
        # We use the HTML-only version of DDG which is lighter and easier to parse
        search_url = f"https://html.duckduckgo.com/html/?q={query}"

        logger.info("🔎 Performing SERP Search")

        # Reuse your existing browser infrastructure!
        raw_markdown = await self.read(search_url, force_refresh=True)

        # --- PARSE THE MARKDOWN TO CLEAN LIST ---
        lines = raw_markdown.split("\n")
        results = []
        count = 0

        # Simple parser logic: look for links that look like external results
        for i, line in enumerate(lines):
            if count >= 5:
                break  # Top 5 results

            # DDG HTML results usually look like: [Title](url) \n Snippet
            # We filter out internal DDG links
            if "](" in line and "duckduckgo.com" not in line:
                # Extract URL using regex
                match = re.search(r"\((https?://[^)]+)\)", line)
                if match:
                    url = match.group(1)
                    title = line.split("](")[0].strip("[")

                    # Create a clean entry
                    results.append(f"{count+1}. **{title}**\n   LINK: {url}")
                    count += 1

        if not results:
            return "❌ No search results found. Try a broader query."

        header = f"--- 🔎 SEARCH RESULTS FOR: '{query}' ---\n"
        instructions = "\n\n👉 SYSTEM HINT: To read a result, use `read_web_page(url='...')` on one of the links above."
        return header + "\n".join(results) + instructions

    # --- NETWORK LAYER (Remote Only) ---

    async def _fetch_via_browserless(self, url: str) -> str:
        """
        Render a page in the `browser` container without letting it reach the network.

        The page is fetched first by Core's policy-checked egress, which follows its
        redirects; the browser then opens the final URL and every request it makes,
        including that navigation, is answered by the same egress or refused. Images,
        fonts, media and stylesheets are still blocked for speed, but the HTML keeps
        their tags and the Open Graph metadata is injected so the LLM sees rich content.
        """
        headers = _navigation_headers(url)
        if headers is None:
            return "❌ Error [WEB_CLIENT_IDENTITY_REQUIRED]: SEC automated-client contact is not configured. Use an accessible alternative source."
        async with _BROWSER_SHARES.of(self.owner or "") as admitted:
            if not admitted:
                return "❌ Error [WEB_BUSY]: Too many pages of yours are being read at once. Read this one after another has finished."
            async with PinnedWebEgress(owner_id=self.owner) as egress:
                try:
                    document = await egress.fetch(
                        "GET", url, headers=headers, per_hop=_hop_headers
                    )
                except OutboundBoundReached:
                    logger.warning(
                        "Web read refused: a bound of the gateway was reached"
                    )
                    return f"❌ Error [WEB_LIMIT_REACHED]: {BOUND_TEXT}"
                except OutboundPolicyError:
                    logger.warning("Web read refused by the outbound network policy")
                    return POLICY_REFUSAL
                except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
                    logger.warning("Web fetch timed out: %s", type(exc).__name__)
                    return "❌ Error [WEB_TIMEOUT]: Page acquisition timed out. Use another source."
                except Exception as exc:
                    logger.error("Web fetch failed: %s", type(exc).__name__)
                    return "❌ Error [WEB_FETCH_FAILURE]: Page acquisition failed. Use another source."
                failure = _http_failure(document.status, document.headers)
                if failure:
                    logger.warning("Page navigation failed: HTTP %s", document.status)
                    return failure
                return await self._render(url, document, egress)

    async def _render(
        self, url: str, document: EgressResponse, egress: PinnedWebEgress
    ) -> str:
        """Open the fetched page in the remote browser and extract its rich content."""
        primed = {request_key(document.url): document}
        async with async_playwright() as p:
            browser = None
            try:
                # Connect to the remote container
                logger.debug(f"Connecting to CDP at {self.browser_ws}")
                browser = await p.chromium.connect_over_cdp(self.browser_ws)

                # The context has no network of its own (UNREACHABLE_PROXY), no service
                # workers, whose requests interception would not see, no UDP APIs
                # (BROWSER_HARDENING_SCRIPT), which the proxy and the routes cannot stop,
                # and no second page: popups load nothing.
                context = await browser.new_context(
                    user_agent=USER_AGENT,
                    viewport={"width": 1920, "height": 1080},
                    proxy={"server": UNREACHABLE_PROXY},
                    service_workers="block",
                )
                await context.add_init_script(script=BROWSER_HARDENING_SCRIPT)
                await context.add_init_script(script=DOCUMENT_SCRIPT)
                await context.route(
                    "**/*", lambda route: self._handle_route(route, egress, primed)
                )
                await context.route_web_socket("**/*", self._refuse_web_socket)

                page = await context.new_page()
                # The route registered last answers first: no other page gets anything.
                await context.route(
                    "**/*", lambda route: self._refuse_other_pages(route, page)
                )

                # Navigate with a generous timeout for the container communication
                response = await page.goto(
                    document.url, timeout=60000, wait_until="domcontentloaded"
                )
                if response is None:
                    return "❌ Error: Navigation returned no HTTP response."
                failure = _http_failure(response.status, response.headers)
                if failure:
                    logger.warning("Page navigation failed: HTTP %s", response.status)
                    return failure

                # Handle "Hydration" (wait for body to actually populate)
                try:
                    await page.wait_for_selector("body", timeout=5000)
                except Exception:
                    pass

                # --- RICH MEDIA EXTRACTION ---

                # 1. Extract Open Graph Metadata (Hero Image & Description)
                metadata = await page.evaluate(
                    """() => {
                    const getMeta = (prop) => document.querySelector(`meta[property='${prop}']`)?.content || document.querySelector(`meta[name='${prop}']`)?.content || '';
                    return {
                        title: document.title,
                        image: getMeta('og:image') || getMeta('twitter:image'),
                        description: getMeta('og:description') || getMeta('description'),
                        site_name: getMeta('og:site_name'),
                        page_url: location.href,
                        favicon: document.querySelector('link[rel~="icon" i]')?.href || ''
                    }
                }"""
                )

                # The page chooses these words: each is cut before it is used or kept.
                metadata = {
                    "title": str(metadata["title"] or "")[:MAX_TITLE_CHARS],
                    "description": str(metadata["description"] or "")[
                        :MAX_DESCRIPTION_CHARS
                    ],
                    "image": _short_address(metadata["image"]),
                    "page_url": _short_address(metadata.get("page_url")),
                    "favicon": _short_address(metadata.get("favicon")),
                }

                # Some challenge/error pages return HTTP 200. Use only narrow
                # document-title indicators, not matches in article bodies.
                title = metadata["title"].strip()
                if re.fullmatch(
                    r"(?:error\s*404|404(?:\s*[-:]?\s*not found)?|page not found|not found|access denied|forbidden|just a moment[.!…]*|checking your browser)(?:\s*[|–—-]\s*.*)?",
                    title,
                    flags=re.IGNORECASE,
                ):
                    return "❌ Error [WEB_ERROR_DOCUMENT]: Page returned an error or challenge document. Use another source."

                # 2. Transform YouTube Iframes into Markdown-friendly Link-Images
                # html2text converts <a href="..."><img src="..." /></a> into [![Alt](img)](link)
                # This format allows the Frontend to detect the 'video' context and apply the 'rich-media-card' style.
                await page.evaluate(
                    """() => {
                    const iframes = document.querySelectorAll('iframe');
                    iframes.forEach(iframe => {
                        const src = iframe.src;
                        if (src.includes('youtube.com/embed/')) {
                            // Extract ID
                            const parts = src.split('/');
                            const vidId = parts[parts.length - 1].split('?')[0];

                            // Create a standard HTML structure that html2text turns into a Markdown Link-Image
                            const replacement = document.createElement('p');

                            // High-res thumbnail
                            const thumb = `https://img.youtube.com/vi/${vidId}/maxresdefault.jpg`;
                            const link = `https://www.youtube.com/watch?v=${vidId}`;

                            // Structure: Anchor wrapping an Image.
                            // html2text Output: [![Watch Video: Title](thumb_url)](video_url)
                            replacement.innerHTML = `<a href="${link}"><img src="${thumb}" alt="Watch Video: ${document.title}" /></a>`;

                            iframe.replaceWith(replacement);
                        }
                    });
                }"""
                )

                # Extract HTML, no more of it than is converted
                html = await page.evaluate(
                    "limit => window.__pdDocument(limit)", MAX_DOCUMENT_CHARS
                )

                # Convert Body to Markdown, off the loop that serves every tenant
                markdown_body = await asyncio.get_running_loop().run_in_executor(
                    _CONVERSIONS, _page_markdown, html
                )

                # --- CONSTRUCT RICH RESPONSE ---
                # Prepend the Hero Image and Description to the Markdown content
                rich_header = ""
                if metadata["image"]:
                    rich_header += f"![{metadata['title']}]({metadata['image']})\n\n"

                if metadata["description"]:
                    rich_header += f"> *{metadata['description']}*\n\n"

                full_content = f"# {metadata['title']}\n\n{rich_header}{markdown_body}"

                if favicon_enabled() and len(full_content.strip()) >= 50:
                    await self._cache_page_favicon(
                        url, metadata.get("page_url", ""), metadata.get("favicon")
                    )

                return full_content

            except (BrowserTimeoutError, asyncio.TimeoutError) as exc:
                logger.warning("Remote browser timed out: %s", type(exc).__name__)
                return "❌ Error [WEB_RENDER_TIMEOUT]: Page rendering timed out. Use another source."
            except Exception as exc:
                logger.error("Remote browser failed: %s", type(exc).__name__)
                return "❌ Error [WEB_RENDER_FAILURE]: Page rendering failed. Use another source."
            finally:
                if browser:
                    try:
                        await browser.close()
                    except Exception:
                        logger.warning("Browser cleanup failed", exc_info=True)

    async def _handle_route(
        self, route, egress: PinnedWebEgress, primed: Dict[tuple, EgressResponse]
    ) -> None:
        """Answer one browser request from the policy-checked egress, or refuse it."""
        request = route.request
        try:
            if request.resource_type in BLOCKED_RESOURCE_TYPES:
                await route.abort()
                return
            answer = None
            if request.resource_type == "document":
                # The first navigation was fetched before the browser opened it.
                answer = primed.pop(request_key(request.url), None)
            if answer is None:
                answer = await egress.fetch(
                    request.method,
                    request.url,
                    headers=request.headers,
                    body=request.post_data_buffer,
                )
            await route.fulfill(
                status=answer.status, headers=answer.headers, body=answer.body
            )
        except Exception:
            # Refused by the policy, over budget or failed: the browser gets nothing.
            logger.debug("Browser request refused or failed", exc_info=True)
            try:
                await route.abort()
            except Exception:
                pass

    @staticmethod
    async def _refuse_other_pages(route, page) -> None:
        """Let the reader's own page through to the egress and give every other page nothing.

        A window opened by a link or a form can run its own scripts before the init script
        reaches it (a popup did on Playwright 1.48.0), so it is never given a document.
        """
        try:
            owner = route.request.frame.page
        except Exception:
            # A request that belongs to no frame, such as a service worker's.
            owner = None
        if owner is page:
            await route.fallback()
        else:
            await route.abort()

    @staticmethod
    async def _refuse_web_socket(web_socket) -> None:
        """WebSockets are never connected; the page sees them close."""
        await web_socket.close()
