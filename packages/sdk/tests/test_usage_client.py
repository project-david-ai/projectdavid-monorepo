"""SDK transport and shared-schema regression tests for the Usage API."""

import httpx
import pytest
from projectdavid_common.schemas.usage_schema import (
    UsageAttempt,
    UsageAttemptPage,
    UsageSummary,
)
from pydantic import ValidationError

from projectdavid import Entity
from projectdavid.clients.usage_client import UsageClient

FIELDS = (
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cached_input_tokens",
    "reasoning_output_tokens",
    "cache_write_input_tokens",
)
FILTERS = {
    "start_us": 0,
    "end_us": 100,
    "provider": "hyperbolic",
    "model": "hyperbolic/model",
    "assistant_id": "asst_a",
    "thread_id": "thread_a",
    "run_id": "run_a",
    "provider_key_id": "key_a",
}


def _measurement(values, count, total):
    return {
        **values,
        "attempt_count": count,
        "coverage": {
            field: {
                "observed_attempts": count if value is not None else 0,
                "final_attempts": 0,
                "unknown_attempts": total - (count if value is not None else 0),
            }
            for field, value in values.items()
        },
    }


def _breakdown():
    provider = dict(zip(FIELDS, (10, 5, 15, 0, None, 6)))
    estimated = dict(zip(FIELDS, (2, 1, 3, None, None, None)))
    return {
        **provider,
        "attempt_count": 2,
        "in_flight_attempts": 0,
        "unavailable_attempts": 0,
        "provider_reported": _measurement(provider, 1, 2),
        "estimated": _measurement(estimated, 1, 2),
    }


def _summary(group_by=None):
    return {
        **_breakdown(),
        "scope": "tenant",
        "coverage_scope": "recorded_attempts_only",
        "group_by": group_by,
        "groups": [{**_breakdown(), "key": "hyperbolic/model"}] if group_by else [],
    }


def _attempt():
    return {
        **dict(zip(FIELDS, (10, 5, 15, 0, None, None))),
        "attempt_id": "attempt_a",
        "provider": "hyperbolic",
        "requested_model": "hyperbolic/model",
        "upstream_model": None,
        "provider_key_id": "key_a",
        "logical_request_id": "request_a",
        "run_id": None,
        "root_run_id": None,
        "thread_id": None,
        "requested_assistant_id": None,
        "effective_assistant_id": None,
        "execution_epoch_id": None,
        "execution_actor_id": None,
        "created_at_us": 0,
        "started_at_us": 1,
        "finished_at_us": 2,
        "transport_status": "completed",
        "authority": "provider_reported",
        "usage_is_final": None,
        "estimator": None,
        "invalid_usage_frames": 0,
        "conflicting_response_ids": False,
    }


@pytest.fixture
def usage():
    client = Entity(base_url="https://accounting.invalid", api_key="test-key")
    assert client._usage_client is None
    wrapper = client.usage
    assert isinstance(wrapper, UsageClient)
    assert client.usage is wrapper
    assert wrapper.base_url == "https://accounting.invalid"
    assert wrapper.client.headers["X-API-Key"] == "test-key"
    try:
        yield wrapper
    finally:
        wrapper.close()


def _mock(wrapper, handler):
    headers = wrapper.client.headers
    wrapper.close()
    wrapper.client = httpx.Client(
        base_url=wrapper.base_url,
        headers=headers,
        transport=httpx.MockTransport(handler),
    )


def _check(request, path, params):
    assert request.method == "GET"
    assert request.url.path == path
    assert dict(request.url.params) == {k: str(v) for k, v in params.items()}
    assert request.headers["X-API-Key"] == "test-key"
    assert not request.content


def test_summary_without_filters(usage):
    def handler(request):
        _check(request, "/v1/usage", {})
        return httpx.Response(200, json=_summary())

    _mock(usage, handler)
    result = usage.summary()
    assert isinstance(result, UsageSummary)
    assert result.total_tokens == 15
    assert result.estimated.total_tokens == 3
    assert result.cached_input_tokens == 0
    assert result.reasoning_output_tokens is None
    assert result.cache_write_input_tokens == 6
    assert result.provider_reported.coverage.total_tokens.unknown_attempts == 1
    assert result.model_dump(mode="json") == _summary()


def test_summary_all_filters_and_group(usage):
    def handler(request):
        _check(request, "/v1/usage", {**FILTERS, "group_by": "model"})
        return httpx.Response(200, json=_summary("model"))

    _mock(usage, handler)
    result = usage.summary(**FILTERS, group_by="model")
    assert result.groups[0].key == "hyperbolic/model"
    assert result.groups[0].total_tokens == 15


def test_attempt_pagination_preserves_filters_and_cursor(usage):
    cursor = "opaque+/=cursor"
    calls = []

    def handler(request):
        params = {**FILTERS, "limit": 1}
        if calls:
            params["after"] = cursor
        _check(request, "/v1/usage/attempts", params)
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [_attempt()] if len(calls) == 1 else [],
                "has_more": len(calls) == 1,
                "next_cursor": cursor if len(calls) == 1 else None,
            },
        )

    _mock(usage, handler)
    page = usage.list_attempts(**FILTERS, limit=1)
    assert isinstance(page, UsageAttemptPage)
    assert isinstance(page.data[0], UsageAttempt)
    assert page.has_more
    assert page.data[0].run_id is None
    assert page.data[0].usage_is_final is None
    second = usage.list_attempts(**FILTERS, limit=1, after=page.next_cursor)
    assert not second.has_more
    assert second.next_cursor is None
    assert second.data == []
    assert len(calls) == 2


def test_default_page_size(usage):
    def handler(request):
        _check(request, "/v1/usage/attempts", {"limit": 50})
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [],
                "has_more": False,
                "next_cursor": None,
            },
        )

    _mock(usage, handler)
    assert usage.list_attempts().data == []


def test_retrieve_attempt(usage):
    def handler(request):
        _check(request, "/v1/usage/attempts/attempt_a", {})
        return httpx.Response(200, json=_attempt())

    _mock(usage, handler)
    result = usage.retrieve_attempt("attempt_a")
    assert isinstance(result, UsageAttempt)
    assert result.model_dump(mode="json") == _attempt()


@pytest.mark.parametrize("status", [401, 403, 404, 422, 500, 503])
@pytest.mark.parametrize("method", ["summary", "list_attempts", "retrieve_attempt"])
def test_http_errors_are_not_hidden(usage, status, method):
    _mock(usage, lambda request: httpx.Response(status, json={"detail": "error"}))
    args = ("attempt_a",) if method == "retrieve_attempt" else ()
    with pytest.raises(httpx.HTTPStatusError) as exc:
        getattr(usage, method)(*args)
    assert exc.value.response.status_code == status


@pytest.mark.parametrize("method", ["summary", "list_attempts", "retrieve_attempt"])
def test_invalid_response_fails_schema_validation(usage, method):
    _mock(usage, lambda request: httpx.Response(200, json={}))
    args = ("attempt_a",) if method == "retrieve_attempt" else ()
    with pytest.raises(ValidationError):
        getattr(usage, method)(*args)


@pytest.mark.parametrize("attempt_id", ["", ".", "..", "a/b", "a\\b"])
def test_attempt_id_cannot_change_route(usage, attempt_id):
    def handler(request):
        pytest.fail("Invalid path must not be dispatched")

    _mock(usage, handler)
    with pytest.raises(ValueError):
        usage.retrieve_attempt(attempt_id)


@pytest.mark.parametrize("count", [None, 0, 3])
def test_retrieve_attempt_preserves_cache_write(usage, count):
    payload = {**_attempt(), "cache_write_input_tokens": count}
    _mock(usage, lambda request: httpx.Response(200, json=payload))
    result = usage.retrieve_attempt("attempt_a")
    assert result.cache_write_input_tokens == count
    assert result.model_dump(mode="json") == payload


def test_legacy_attempt_without_cache_write_is_unknown(usage):
    payload = _attempt()
    del payload["cache_write_input_tokens"]
    _mock(usage, lambda request: httpx.Response(200, json=payload))
    assert usage.retrieve_attempt("attempt_a").cache_write_input_tokens is None


@pytest.mark.parametrize("count", [-1, True, "3", 1.5])
def test_invalid_cache_write_fails_schema_validation(usage, count):
    payload = {**_attempt(), "cache_write_input_tokens": count}
    _mock(usage, lambda request: httpx.Response(200, json=payload))
    with pytest.raises(ValidationError):
        usage.retrieve_attempt("attempt_a")
