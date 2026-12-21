"""Deciding a coding call that waits for its owner (spec 016 tasks T045, approve mode)."""

import json

import httpx
import pytest

from projectdavid import Entity
from projectdavid.clients.actions_client import ActionsClient


def _client(handler):
    client = ActionsClient(base_url="https://project-david.test", api_key="pd-key")
    client.client.close()
    client.client = httpx.Client(
        base_url=client.base_url,
        headers={"X-API-Key": client.api_key},
        transport=httpx.MockTransport(handler),
    )
    return client


def test_a_decision_is_posted_once_for_the_call():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, json.loads(request.content)))
        decision = "approved" if seen[-1][2]["decision"] == "approve" else "declined"
        return httpx.Response(200, json={"action_id": "act_1", "decision": decision})

    client = _client(handler)
    assert client.decide_coding_call("act_1", approve=True) == {
        "action_id": "act_1",
        "decision": "approved",
    }
    assert client.decide_coding_call("act_1", approve=False)["decision"] == "declined"
    assert seen == [
        ("POST", "/v1/actions/act_1/decision", {"decision": "approve"}),
        ("POST", "/v1/actions/act_1/decision", {"decision": "decline"}),
    ]


@pytest.mark.parametrize("status", [404, 409])
def test_cores_refusal_reaches_the_caller(status):
    def handler(_request):
        return httpx.Response(
            status, json={"detail": "This call does not wait for a decision."}
        )

    with pytest.raises(httpx.HTTPStatusError) as raised:
        _client(handler).decide_coding_call("act_1", approve=True)
    assert raised.value.response.status_code == status


@pytest.mark.parametrize("action_id", ["", "act_1/../runs", None, 7])
def test_an_id_that_is_not_one_call_is_refused_before_any_request(action_id):
    def handler(_request):
        raise AssertionError("no request may be sent")

    with pytest.raises(ValueError, match="coding call's id"):
        _client(handler).decide_coding_call(action_id, approve=True)


def test_the_entity_offers_it_on_its_actions():
    entity = Entity(base_url="https://project-david.test", api_key="pd-key")
    assert callable(entity.actions.decide_coding_call)
