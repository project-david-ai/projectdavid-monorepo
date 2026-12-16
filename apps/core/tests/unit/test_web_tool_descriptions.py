"""Description-only change: preserve all non-description schema fields."""

import hashlib
import json

import pytest

from src.api.entities_api.platform_tools.definitions.web_search.perform_web_search import (
    perform_web_search,
    perform_web_search_text,
)
from src.api.entities_api.platform_tools.definitions.web_search.read_web_page import (
    read_web_page,
)
from src.api.entities_api.platform_tools.definitions.web_search.scroll_web_page import (
    scroll_web_page,
)
from src.api.entities_api.platform_tools.definitions.web_search.search_web_page import (
    search_web_page,
)


def _contract(value):
    if isinstance(value, dict):
        return {k: _contract(v) for k, v in value.items() if k != "description"}
    if isinstance(value, list):
        return [_contract(v) for v in value]
    return value


@pytest.mark.parametrize(
    "tool,expected_hash,description",
    [
        (
            perform_web_search,
            "3ae2d2c4438ab3811cf5c1a88952c7521b5ad91512cd3d11d5f1e86725114112",
            "Search the web for relevant pages, images or videos. Defaults to text search.",
        ),
        (
            perform_web_search_text,
            "5bdd9e63f4a15d7549c4673291cfce18edccc9c25851148667b561d9453d617c",
            "Search the web for relevant pages. Returns titles, URLs and available snippets.",
        ),
        (
            read_web_page,
            "e336fa1853727feb27619f3bc86f48e1bcc097afc668843226ac64a288e6ce5f",
            "Retrieve a web page as Markdown. Returns page 0 of the cached 4,000-character chunks.",
        ),
        (
            search_web_page,
            "11b97f5089097bcefc2b678ba8a5f4400538a3d7fd14439c86d0128205394b1e",
            "Find a keyword or phrase across a previously retrieved web page. Returns matching excerpts.",
        ),
        (
            scroll_web_page,
            "22f4ab37690f7a12374609711e129e8c3a8c80e18bfe5aca46576cf7f920b6c5",
            "Retrieve a numbered chunk of a previously retrieved web page.",
        ),
    ],
)
def test_web_tool_contract_and_description(tool, expected_hash, description):
    encoded = json.dumps(_contract(tool), sort_keys=True, separators=(",", ":"))
    assert hashlib.sha256(encoded.encode()).hexdigest() == expected_hash
    assert tool["function"]["description"] == description


def test_search_variants_remain_independent():
    text = perform_web_search_text["function"]["parameters"]["properties"]
    mixed = perform_web_search["function"]["parameters"]["properties"]
    assert set(text) == {"query"}
    assert set(mixed) == {"query", "content_types", "count"}
    assert text["query"] == mixed["query"]
    assert text["query"] is not mixed["query"]
