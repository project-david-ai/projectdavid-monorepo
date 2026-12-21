"""The coding capabilities client over a scripted route (spec 016 task T085)."""

import httpx
import pytest

from projectdavid import Entity
from projectdavid.clients.coding_capabilities_client import CodingCapabilitiesClient

ANSWER = {
    "available": True,
    "modes": ["plan", "build", "approve"],
    "environments": ["standard"],
    "network": {
        "enabled": True,
        "max_hosts": 20,
        "credentials": {"enabled": True, "max": 10, "used": 2, "per_agent": 8},
    },
    "git": {
        "enabled": True,
        "host": "github.com",
        "install_url": "https://github.com/apps/example/installations/new",
    },
    "explorers": {"enabled": True, "max": 3, "seconds": 600},
    "limits": {
        "sessions_per_owner": 2,
        "sessions_total": 8,
        "workspaces_per_owner": 10,
        "workspace_bytes": 1073741824,
        "retention_seconds": 259200,
        "lifetime_seconds": 14400,
        "approval_seconds": 600,
    },
}


def _client(handler):
    client = CodingCapabilitiesClient(
        base_url="https://project-david.test", api_key="pd-key"
    )
    client.client.close()
    client.client = httpx.Client(
        base_url=client.base_url,
        headers={"X-API-Key": client.api_key},
        transport=httpx.MockTransport(handler),
    )
    return client


def test_the_entity_offers_the_client():
    entity = Entity(base_url="https://project-david.test", api_key="pd-key")
    assert isinstance(entity.coding_capabilities, CodingCapabilitiesClient)
    assert entity.coding_capabilities is entity.coding_capabilities


def test_the_capabilities_are_read_with_the_callers_key_and_returned_as_they_are():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, request.headers["X-API-Key"]))
        return httpx.Response(200, json=ANSWER)

    assert _client(handler).retrieve() == ANSWER
    assert seen == [("GET", "/v1/coding/capabilities", "pd-key")]


@pytest.mark.parametrize("status", [401, 403, 500])
def test_a_refusal_is_raised_and_never_turned_into_an_answer(status):
    client = _client(lambda request: httpx.Response(status, json={"detail": "no"}))
    with pytest.raises(httpx.HTTPStatusError):
        client.retrieve()
