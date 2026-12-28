# src/api/entities_api/cache/web_cache.py
import asyncio
import base64
import binascii
import hashlib
import json
import os
import re
from bisect import bisect_right
from typing import Dict, Optional, Union

from redis import Redis as SyncRedis

from src.api.entities_api.services.request_activity import run_tracked_sync

try:
    import redis.asyncio as redis_async_lib  # Renamed for clarity in get_redis
    from redis.asyncio import Redis as AsyncRedis
except ImportError:

    class AsyncRedis:
        pass

    redis_async_lib = None


# Web sessions are ephemeral. 1 hour (3600s) is usually enough for an agent to read a doc.
REDIS_WEB_TTL = int(os.getenv("REDIS_WEB_TTL_SECONDS", "3600"))
# ✅ ADD: Default Redis URL from your docker-compose environment
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")

# A page search (specs/009-tool-integration, FR-016, INV-TOL-10): the model writes the query, and the
# page's own site the text that it scans.
MAX_SEARCH_CHARS = 400
MAX_SEARCH_WORDS = 32
_GAP = r"\s{1,100}"  # the whitespace that formatting may put between two words
_SEGMENT = 100_000
_OVERLAP = MAX_SEARCH_CHARS + 100 * MAX_SEARCH_WORDS  # no match is longer

FAVICON_DATA_PREFIX = "data:image/png;base64,"
MAX_FAVICON_DATA_LENGTH = 8192


def _valid_favicon(value: object) -> bool:
    """Accept only bounded PNG data URIs; the resolver owns image decoding."""
    if (
        not isinstance(value, str)
        or len(value) > MAX_FAVICON_DATA_LENGTH
        or not value.startswith(FAVICON_DATA_PREFIX)
    ):
        return False
    try:
        payload = base64.b64decode(value[len(FAVICON_DATA_PREFIX) :], validate=True)
    except (ValueError, binascii.Error):
        return False
    return payload.startswith(b"\x89PNG\r\n\x1a\n")


class WebSessionCache:
    """
    Manages the storage of scraped web content.
    Splits content into pages (chunks) to support the 'Scroll' capability.
    Also supports 'Search' to scan chunks without loading them into the LLM context.

    What one tenant read is not what another tenant can scroll, search or learn
    about (specs/015-execution-authority, INV-AUT-16): ``for_tenant`` returns a
    view of the same Redis whose every key carries the tenant. A cache without a
    tenant is the shared one; it exists for tests of the reader alone, and no
    code that serves a caller or a Run uses it.
    """

    def __init__(
        self, redis: Union[SyncRedis, "AsyncRedis"], *, tenant: Optional[str] = None
    ):
        self.redis = redis
        self._tenant = tenant

    @property
    def tenant(self) -> Optional[str]:
        """Whose view this is; None for the shared cache."""
        return self._tenant

    def for_tenant(self, tenant: str) -> "WebSessionCache":
        """The same cache, seen by one tenant only (INV-AUT-16)."""
        if not isinstance(tenant, str) or not tenant:
            raise ValueError("A web cache view needs the tenant it belongs to.")
        return WebSessionCache(self.redis, tenant=tenant)

    def _scope(self) -> str:
        """The part of every key that names whose cache this is."""
        if self._tenant is None:
            return "shared"
        digest = hashlib.sha256(self._tenant.encode("utf-8")).hexdigest()
        return f"t{digest[:32]}"

    def _cache_key(self, url: str) -> str:
        """
        We hash the URL to create a safe, consistent Redis key.
        Prefix: 'web_session:v4:<tenant>:' (excludes the shared v3 documents, which
        any tenant could read, and pages read before every request of a read passed
        the outbound policy).
        """
        url_hash = hashlib.md5(url.encode("utf-8"), usedforsecurity=False).hexdigest()
        return f"web_session:v4:{self._scope()}:{url_hash}"

    def _favicon_key(self, url: str) -> str:
        # Exact page URL, not a shared origin: declared icons may differ by page.
        return (
            f"web_favicon:v2:{self._scope()}:"
            f"{hashlib.sha256(url.encode('utf-8')).hexdigest()}"
        )

    async def get_favicon(self, url: str) -> Optional[str]:
        key = self._favicon_key(url)
        if isinstance(self.redis, AsyncRedis):
            raw = await self.redis.get(key)
        else:
            raw = await run_tracked_sync(self.redis.get, key)
        if isinstance(raw, bytes):
            try:
                raw = raw.decode("ascii")
            except UnicodeDecodeError:
                return None
        return raw if _valid_favicon(raw) else None

    async def save_favicon(self, url: str, favicon: Optional[str]) -> None:
        key = self._favicon_key(url)
        if favicon is None:
            if isinstance(self.redis, AsyncRedis):
                await self.redis.delete(key)
            else:
                await run_tracked_sync(self.redis.delete, key)
            return
        if not _valid_favicon(favicon):
            return
        if isinstance(self.redis, AsyncRedis):
            await self.redis.set(key, favicon, ex=REDIS_WEB_TTL)
        else:
            await run_tracked_sync(self.redis.set, key, favicon, ex=REDIS_WEB_TTL)

    async def get_session(self, url: str) -> Optional[Dict]:
        """Retrieves the full session data (all chunks) for a URL."""
        key = self._cache_key(url)

        if isinstance(self.redis, AsyncRedis):
            raw = await self.redis.get(key)
        else:
            raw = await run_tracked_sync(self.redis.get, key)

        return json.loads(raw) if raw else None

    async def save_session(self, url: str, full_text: str, chunks: list, source: str):
        """
        Saves a new web scrape.
        """
        key = self._cache_key(url)

        payload = {
            "url": url,
            "source": source,
            "total_pages": len(chunks),
            "chunks": chunks,
            "full_length": len(full_text),
            "timestamp": asyncio.get_event_loop().time(),
        }

        data = await asyncio.to_thread(json.dumps, payload)

        if isinstance(self.redis, AsyncRedis):
            await self.redis.set(key, data, ex=REDIS_WEB_TTL)
        else:
            await run_tracked_sync(self.redis.set, key, data, ex=REDIS_WEB_TTL)

    async def get_page_view(self, url: str, page_index: int) -> str:
        """
        Logic to retrieve a specific slice (page) for the LLM.
        Returns the formatted string ready for the prompt.
        """
        data = await self.get_session(url)

        if not data:
            return "❌ Error: Cache miss. This URL has not been loaded."

        total_pages = data["total_pages"]

        if page_index < 0 or page_index >= total_pages:
            return f"❌ Error: Page {page_index} out of bounds. Total pages: {total_pages}."

        chunk_content = data["chunks"][page_index]

        # --- Reconstruct the Agent-Friendly View ---
        output = []
        output.append(f"--- 🌐 WEB BROWSER: {data['url']} ---")
        output.append(
            f"--- 📊 SOURCE: {data['source']} | VIEW: Page {page_index} of {total_pages - 1} ---"
        )
        output.append(f"--- 📏 SIZE: {data['full_length']} chars total ---\n")
        output.append(chunk_content)
        output.append("\n" + "=" * 30)

        if page_index == total_pages - 1:
            output.append("End of document.")

        return "\n".join(output)

    async def search_session(self, url: str, query: str) -> str:
        """
        Scans ALL cached chunks for a specific keyword/phrase.
        Returns extracted context windows around the match, not the whole page.
        This prevents 'Context Pollution' by filtering the noise on the server side.
        """
        terms = query.split()
        if not terms:
            return "❌ Error: Search query is empty."
        if len(query) > MAX_SEARCH_CHARS or len(terms) > MAX_SEARCH_WORDS:
            return (
                "❌ Error: Search query is too long. Use at most "
                f"{MAX_SEARCH_CHARS} characters and {MAX_SEARCH_WORDS} words."
            )

        data = await self.get_session(url)

        if not data:
            return "❌ Error: Cache miss. This URL has not been loaded."

        # The scan takes as long as the page and the query make it: off the event loop.
        return await asyncio.to_thread(_search_page, data, query, terms)


def _matches(pattern: "re.Pattern[str]", text: str):
    """The matches of ``pattern``, found a segment at a time: one call of the regular expression
    engine holds the interpreter, and with it the event loop, until it returns."""
    position = 0
    for start in range(0, len(text), _SEGMENT):
        end = start + _SEGMENT
        reach = min(len(text), end + _OVERLAP)
        for match in pattern.finditer(text, max(start, position), reach):
            if match.start() >= end:
                break
            position = match.end()
            yield match


def _search_page(data: Dict, query: str, terms: list) -> str:
    """What a search of one cached page answers."""
    chunks = data["chunks"]

    # Chunks are contiguous slices of the original document. Match across
    # their boundaries and tolerate whitespace introduced by formatting.
    text = "".join(chunks)
    pattern = re.compile(_GAP.join(re.escape(term) for term in terms), re.IGNORECASE)
    boundaries = [0]
    for chunk in chunks:
        boundaries.append(boundaries[-1] + len(chunk))

    results = []
    limit = 15
    truncated = False
    previous_end = -1
    for match in _matches(pattern, text):
        # Do not return duplicate evidence already visible in a snippet.
        if match.end() <= previous_end:
            continue
        if len(results) == limit:
            truncated = True
            break

        first_page = bisect_right(boundaries, match.start()) - 1
        last_page = bisect_right(boundaries, match.end() - 1) - 1
        start_context = max(0, match.start() - 250)
        end_context = min(len(text), match.end() + 250)
        snippet = text[start_context:end_context]
        page_label = (
            f"PAGE {first_page}"
            if first_page == last_page
            else f"PAGES {first_page}-{last_page}"
        )
        results.append(f"--- 📄 FOUND IN {page_label} ---\n...{snippet}...")
        previous_end = end_context

    if not results:
        return f"❌ Keyword '{query}' not found in any of the {len(chunks)} pages."

    output = [f"--- 🔍 SEARCH RESULTS: '{query}' in {data['url']} ---"]
    output.extend(results)
    if truncated:
        output.append("Additional matches omitted (15-result limit).")
    return "\n".join(output)
