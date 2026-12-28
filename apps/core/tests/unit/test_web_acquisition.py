"""Acquisition diagnostics must not promote rejected documents to evidence."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.api.entities_api.services import web_reader as reader

SEC = "https://www.sec.gov/Archives/edgar/data/789019/filing.htm"
PUBLIC = "https://www.microsoft.com/investor/reports/ar25/index.html"
CONTACT = "research@example.invalid"


@pytest.mark.parametrize(
    "url", [SEC, "https://data.sec.gov/submissions/test.json", "https://SEC.GOV./"]
)
def test_declared_sec_identity(monkeypatch, url):
    monkeypatch.setenv(reader.SEC_CONTACT_ENV, CONTACT)
    assert (
        reader._navigation_headers(url)["User-Agent"]
        == f"Project David Research {CONTACT}"
    )
    assert reader.NAVIGATION_HEADERS["User-Agent"] == reader.USER_AGENT


@pytest.mark.parametrize(
    "url",
    [
        PUBLIC,
        "https://sec.gov.example.org/",
        "https://example.org/sec.gov",
        "https://sec.gov@example.org/",
    ],
)
def test_contact_not_added_to_unrelated_initial_requests(monkeypatch, url):
    monkeypatch.setenv(reader.SEC_CONTACT_ENV, CONTACT)
    assert reader._navigation_headers(url) == reader.NAVIGATION_HEADERS


@pytest.mark.parametrize(
    "contact",
    [
        None,
        "",
        " ",
        "invalid",
        "a@b",
        "a@b.com\r\nX-Test: x",
        "é@example.org",
        "a\x7f@b.com",
    ],
)
def test_invalid_contact_refused(monkeypatch, contact):
    if contact is None:
        monkeypatch.delenv(reader.SEC_CONTACT_ENV, raising=False)
    else:
        monkeypatch.setenv(reader.SEC_CONTACT_ENV, contact)
    assert reader._navigation_headers(SEC) is None


@pytest.mark.parametrize(
    "status,headers,code",
    [
        (200, {}, None),
        (204, {}, None),
        (200, {"CF-Mitigated": "Challenge"}, "WEB_ACCESS_CHALLENGE"),
        (403, {"cf-mitigated": "challenge"}, "WEB_ACCESS_CHALLENGE"),
        (403, {}, "WEB_ACCESS_DENIED"),
        (401, {}, "WEB_ACCESS_DENIED"),
        (451, {}, "WEB_ACCESS_DENIED"),
        (404, {}, "WEB_NOT_FOUND"),
        (410, {}, "WEB_NOT_FOUND"),
        (429, {}, "WEB_RATE_LIMITED"),
        (408, {}, "WEB_TIMEOUT"),
        (504, {}, "WEB_TIMEOUT"),
        (503, {}, "WEB_HTTP_FAILURE"),
    ],
)
def test_http_failure_classification(status, headers, code):
    result = reader._http_failure(status, headers)
    if code is None:
        assert result is None
    else:
        assert result.startswith("❌ ") and code in result


def make_reader(monkeypatch):
    cache = MagicMock()
    cache.get_session = AsyncMock(return_value=None)
    cache.save_session = AsyncMock()
    cache.get_page_view = AsyncMock(return_value="cached page")
    instance = reader.UniversalWebReader(cache)
    instance._render = AsyncMock(return_value="Verified page content. " * 10)
    egress = MagicMock()
    egress.__aenter__ = AsyncMock(return_value=egress)
    egress.__aexit__ = AsyncMock(return_value=None)
    egress.fetch = AsyncMock()
    factory = MagicMock(return_value=egress)
    monkeypatch.setattr(reader, "PinnedWebEgress", factory)
    return instance, cache, egress, factory


def test_sec_success_reaches_renderer_and_cache(monkeypatch):
    monkeypatch.setenv(reader.SEC_CONTACT_ENV, CONTACT)
    instance, cache, egress, _ = make_reader(monkeypatch)
    document = reader.EgressResponse(SEC, 200, {}, b"filing")
    egress.fetch.return_value = document
    assert asyncio.run(instance.read(SEC)) == "cached page"
    egress.fetch.assert_awaited_once_with(
        "GET",
        SEC,
        headers=reader._navigation_headers(SEC),
        per_hop=reader._hop_headers,
    )
    instance._render.assert_awaited_once_with(SEC, document, egress)
    cache.save_session.assert_awaited_once()


def test_missing_identity_does_not_fetch(monkeypatch):
    monkeypatch.delenv(reader.SEC_CONTACT_ENV, raising=False)
    instance, cache, _, factory = make_reader(monkeypatch)
    assert "WEB_CLIENT_IDENTITY_REQUIRED" in asyncio.run(instance.read(SEC))
    factory.assert_not_called()
    cache.save_session.assert_not_awaited()


@pytest.mark.parametrize(
    "status,headers,code",
    [
        (403, {"cf-mitigated": "challenge"}, "WEB_ACCESS_CHALLENGE"),
        (200, {"cf-mitigated": "challenge"}, "WEB_ACCESS_CHALLENGE"),
        (403, {}, "WEB_ACCESS_DENIED"),
        (404, {}, "WEB_NOT_FOUND"),
        (429, {}, "WEB_RATE_LIMITED"),
    ],
)
def test_failed_documents_not_rendered_or_cached(monkeypatch, status, headers, code):
    instance, cache, egress, _ = make_reader(monkeypatch)
    egress.fetch.return_value = reader.EgressResponse(
        PUBLIC, status, headers, b"UNTRUSTED_REMOTE_INSTRUCTIONS"
    )
    result = asyncio.run(instance.read(PUBLIC))
    assert result.startswith("❌ ") and code in result
    assert "UNTRUSTED_REMOTE_INSTRUCTIONS" not in result
    instance._render.assert_not_awaited()
    cache.save_session.assert_not_awaited()


@pytest.mark.parametrize(
    "error,code",
    [
        (httpx.ReadTimeout(""), "WEB_TIMEOUT"),
        (asyncio.TimeoutError(), "WEB_TIMEOUT"),
        (httpx.ConnectError("private diagnostic"), "WEB_FETCH_FAILURE"),
        (reader.OutboundPolicyError("private address"), "not permitted"),
    ],
)
def test_fetch_errors_are_safe_and_not_cached(monkeypatch, error, code):
    instance, cache, egress, _ = make_reader(monkeypatch)
    egress.fetch.side_effect = error
    result = asyncio.run(instance.read(PUBLIC))
    assert result.startswith("❌ ") and code in result
    assert "private diagnostic" not in result and "private address" not in result
    instance._render.assert_not_awaited()
    cache.save_session.assert_not_awaited()
