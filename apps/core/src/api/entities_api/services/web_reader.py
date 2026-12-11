# src/api/entities_api/services/web_reader.py
import asyncio
import json
import logging
import os
import re
from typing import Dict, List, Optional

import html2text
from playwright.async_api import async_playwright

# Import your cache class
from src.api.entities_api.cache.web_cache import WebSessionCache
from src.api.entities_api.services.favicon_resolver import (
    favicon_enabled,
    favicon_origin,
    resolve_favicon,
)
from src.api.entities_api.services.outbound_network_policy import OutboundPolicyError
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
POLICY_REFUSAL = (
    "❌ Error: The web reader only fetches public internet addresses; "
    "this URL is not permitted."
)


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

        # HTML to Markdown Configuration
        self.converter = html2text.HTML2Text()
        self.converter.ignore_links = False

        # --- RICH MEDIA CONFIGURATION ---
        self.converter.ignore_images = (
            False  # ALLOW images (rendered as markdown links)
        )
        self.converter.images_to_alt = True  # Use alt text for accessibility
        self.converter.ignore_tables = False
        self.converter.body_width = 0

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
                logger.info(f"⚡ Cache Hit for {url}")
                return await self.cache.get_page_view(url, 0)

        # 2. Fetch Content (Strictly Remote)
        logger.info(f"🌐 Offloading fetch to Browser Service: {url}")
        content = await self._fetch_via_browserless(url)

        # 3. Process & Chunk
        clean_text = content.strip()
        if clean_text.startswith("❌ "):
            return clean_text
        if not clean_text or len(clean_text) < 50:
            # Fallback check for empty responses
            return "❌ Error: The browser service returned no content. The site might be blocking headless access."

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
        logger.info(f"🔍 Searching {url} for query: '{query}'")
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
            icon = await resolve_favicon(final_url, declared_icon)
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

        logger.info(f"🔎 Performing SERP Search: {query}")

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
        async with PinnedWebEgress() as egress:
            try:
                document = await egress.fetch("GET", url, headers=NAVIGATION_HEADERS)
            except OutboundPolicyError:
                logger.warning("Web read refused by the outbound network policy")
                return POLICY_REFUSAL
            except Exception as e:
                logger.error(f"Web fetch failed: {e}")
                return "❌ Error: Browser service failed to retrieve the page."
            if not 200 <= document.status < 300:
                logger.warning("Page navigation failed: HTTP %s", document.status)
                return f"❌ Error: Page navigation returned HTTP {document.status}."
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
                if not 200 <= response.status < 300:
                    logger.warning("Page navigation failed: HTTP %s", response.status)
                    return f"❌ Error: Page navigation returned HTTP {response.status}."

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

                # Some challenge/error pages return HTTP 200. Use only narrow
                # document-title indicators, not matches in article bodies.
                title = metadata["title"].strip()
                if re.fullmatch(
                    r"(?:error\s*404|404(?:\s*[-:]?\s*not found)?|page not found|not found|access denied|forbidden|just a moment[.!…]*|checking your browser)(?:\s*[|–—-]\s*.*)?",
                    title,
                    flags=re.IGNORECASE,
                ):
                    return "❌ Error: Page returned an error or browser challenge document."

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

                # Extract HTML
                html = await page.content()

                # Convert Body to Markdown
                markdown_body = self.converter.handle(html)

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

            except Exception as e:
                logger.error(f"Remote Browser Error: {e}")
                return "❌ Error: Browser service failed to retrieve the page."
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
