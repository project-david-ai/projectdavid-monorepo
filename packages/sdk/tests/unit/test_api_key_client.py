"""The SDK makes a read-only key, or no key at all (spec 015 T041)."""

from datetime import datetime, timezone

import httpx
import pytest

from projectdavid.clients.api_key_client import ApiKeysClient


def _client(requests: list, prefix: str) -> ApiKeysClient:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "DELETE":
            return httpx.Response(204)
        details = {
            "prefix": prefix,
            "user_id": "user_1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "is_active": True,
        }
        body = {"plain_key": prefix + "-secret", "details": details}
        return httpx.Response(201, json=body)

    client = ApiKeysClient(base_url="http://test", api_key="ea_caller-key")
    client.client.close()
    client.client = httpx.Client(
        transport=httpx.MockTransport(handler), base_url="http://test"
    )
    return client


def test_an_ordinary_key_is_asked_for_as_before():
    requests: list = []
    _client(requests, "ea_abcde").create_key("user_1")
    assert [(r.method, r.url.query) for r in requests] == [("POST", b"")]


def test_a_read_only_key_is_asked_for_by_name():
    requests: list = []
    made = _client(requests, "ro_abcde").create_key("user_1", read_only=True)
    assert made.plain_key.startswith("ro_")
    assert [r.url.query for r in requests] == [b"read_only=true"]


def test_a_full_key_made_in_place_of_a_read_only_one_is_revoked():
    """A server from before read-only keys ignores the parameter."""
    requests: list = []
    with pytest.raises(RuntimeError):
        _client(requests, "ea_abcde").create_key("user_1", read_only=True)
    assert [(r.method, r.url.path) for r in requests] == [
        ("POST", "/v1/users/user_1/apikeys"),
        ("DELETE", "/v1/users/user_1/apikeys/ea_abcde"),
    ]
