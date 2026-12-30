"""Web search through the Brave Search API, where the deployment chose it (spec 009 FR-021).

The metasearch service stays the default. With ``WEB_SEARCH_PROVIDER=brave`` and a key, a search
goes to Brave instead, and comes back in the shape that the metasearch service answers in. The key
stays on the server: it goes in one header to Brave's host and into no log. Each request counts
against the deployment's monthly limit, kept in Redis, so that what Brave may charge is bounded.
"""

from __future__ import annotations

import html
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List

import httpx
from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.api.entities_api.utilities.content_free_log import content_free
from src.api.entities_api.utilities.safe_errors import SafeError

logger = logging.getLogger(__name__)

PROVIDER_SETTING = "WEB_SEARCH_PROVIDER"
KEY_SETTING = "BRAVE_SEARCH_API_KEY"
LIMIT_SETTING = "BRAVE_SEARCH_MONTHLY_LIMIT"
#: The one host that the key is sent to.
BRAVE_URL = "https://api.search.brave.com"
DEFAULT_MONTHLY_LIMIT = 1000

#: Brave's own bounds on the words of one request.
MAX_QUERY_CHARS = 400
MAX_QUERY_WORDS = 50

#: Where each category of search goes, with the most results that Brave gives in one request.
_REQUESTS: Dict[str, tuple[str, Dict[str, Any]]] = {
    "general": (
        "/res/v1/web/search",
        {
            "count": 20,
            "safesearch": "moderate",
            "text_decorations": "false",
            "result_filter": "web",
        },
    ),
    "images": ("/res/v1/images/search", {"count": 50, "safesearch": "strict"}),
    "videos": ("/res/v1/videos/search", {"count": 20, "safesearch": "moderate"}),
}


def selected() -> bool:
    """Whether a search goes to Brave. An unknown choice, or a choice of Brave with no key,
    leaves it with the metasearch service and says why in the log."""
    choice = (os.getenv(PROVIDER_SETTING) or "searxng").strip().lower()
    if choice == "searxng":
        return False
    if choice != "brave":
        logger.error("%s is neither searxng nor brave: using searxng", PROVIDER_SETTING)
        return False
    if not (os.getenv(KEY_SETTING) or "").strip():
        logger.error(
            "%s is brave without %s: using searxng", PROVIDER_SETTING, KEY_SETTING
        )
        return False
    return True


def monthly_limit() -> int:
    """The most requests a calendar month (UTC) may send to Brave. 0 sends none."""
    raw = (os.getenv(LIMIT_SETTING) or "").strip()
    if not raw:
        return DEFAULT_MONTHLY_LIMIT
    if raw.isdecimal():
        return int(raw)
    logger.warning("%s must be a whole number; the default applies", LIMIT_SETTING)
    return DEFAULT_MONTHLY_LIMIT


async def within_budget() -> bool:
    """Count one request against this month's limit: False once it is spent, or when it
    cannot be counted, since an uncounted request has no bound. A request that is not sent is
    not counted, so that a raised limit takes effect at once."""
    limit = monthly_limit()
    key = f"web_search:brave:{datetime.now(timezone.utc):%Y-%m}"
    client = Redis.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        socket_timeout=5,
        socket_connect_timeout=5,
    )
    try:
        used = await client.incr(key)
        if used == 1:
            await client.expire(key, 62 * 24 * 3600)
        spent = used > limit
        if spent:
            await client.decr(key)
    except (RedisError, OSError) as exc:
        logger.error("A Brave Search request was not counted: %s", type(exc).__name__)
        return False
    finally:
        await client.aclose()
    if spent:
        logger.warning("The month's %d Brave Search requests are spent", limit)
        return False
    return True


def _text(value: Any) -> str:
    return html.unescape(value) if isinstance(value, str) else ""


def _record(entry: Dict[str, Any], category: str, score: int) -> Dict[str, Any]:
    """One of Brave's results in the metasearch service's shape, in Brave's order."""
    thumbnail = entry.get("thumbnail")
    properties = entry.get("properties")
    record = {
        "title": _text(entry.get("title")) or "No Title",
        "url": entry.get("url") if isinstance(entry.get("url"), str) else "",
        "content": _text(entry.get("description")),
        "engine": "brave",
        "score": score,
        "thumbnail_src": (
            thumbnail.get("src") if isinstance(thumbnail, dict) else None
        ),
    }
    if category == "images":
        record["img_src"] = (
            properties.get("url") if isinstance(properties, dict) else None
        )
    return record


async def results(
    query: str, category: str = "general", language: str = "en", timeout: int = 15
) -> List[Dict[str, Any]]:
    """Brave's answer to one query, best first. Raises ``SafeError`` when there is none."""
    path, options = _REQUESTS.get(category, _REQUESTS["general"])
    words = " ".join(query.split()[:MAX_QUERY_WORDS])[:MAX_QUERY_CHARS]
    address = BRAVE_URL + path
    headers = {
        "Accept": "application/json",
        "X-Subscription-Token": os.environ[KEY_SETTING].strip(),
    }
    try:
        # A redirect is not followed: it would take the key to another host.
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            with content_free():
                response = await client.get(
                    address,
                    params={"q": words, "search_lang": language, **options},
                    headers=headers,
                )
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPStatusError as exc:
        logger.error("Brave Search HTTP error: %s", exc.response.status_code)
        raise SafeError(f"Brave Search returned {exc.response.status_code}") from exc
    except (httpx.RequestError, ValueError) as exc:
        logger.error("Brave Search request failed: %s", type(exc).__name__)
        raise SafeError("Could not reach the search service") from exc

    if path == _REQUESTS["general"][0] and isinstance(data, dict):
        data = data.get("web") or {}
    found = data.get("results") if isinstance(data, dict) else None
    entries = [entry for entry in found or [] if isinstance(entry, dict)]
    return [
        _record(entry, category, len(entries) - rank)
        for rank, entry in enumerate(entries)
    ]
