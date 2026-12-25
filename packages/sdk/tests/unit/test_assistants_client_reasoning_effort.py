"""Unit tests for reasoning_effort in SDK AssistantsClient."""

import pytest
from projectdavid_common.schemas.enums import ReasoningEffort

from projectdavid.clients.assistants_client import (
    AssistantsClient,
    AssistantsClientError,
)


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


def _assistant_payload(**overrides):
    base = {
        "id": "asst_1",
        "object": "assistant",
        "created_at": 1,
        "name": "Kimi",
        "description": "",
        "model": "projectdavid/kimi-k3.1",
        "instructions": "",
        "tools": [],
        "tool_resources": {},
        "meta_data": {},
        "top_p": 1.0,
        "temperature": 1.0,
        "response_format": "auto",
        "max_tokens": None,
        "reasoning_effort": None,
        "max_turns": 1,
        "agent_mode": False,
        "web_access": False,
        "deep_research": False,
        "engineer": False,
        "decision_telemetry": False,
    }
    base.update(overrides)
    return base


def _client_with_capture():
    client = AssistantsClient.__new__(AssistantsClient)
    client.base_url = "http://test"
    client.api_key = "test-key"
    captured = []

    def fake_request(method, url, **kwargs):
        captured.append((method, url, kwargs))
        body = kwargs.get("json") or {}
        return _FakeResponse(
            _assistant_payload(reasoning_effort=body.get("reasoning_effort"))
        )

    client._request_with_retries = fake_request
    return client, captured


def test_create_assistant_sends_and_returns_reasoning_effort():
    client, captured = _client_with_capture()
    created = client.create_assistant(
        name="Kimi High",
        model="projectdavid/kimi-k3.1",
        reasoning_effort=ReasoningEffort.high,
    )
    assert created.reasoning_effort is ReasoningEffort.high
    method, url, kwargs = captured[0]
    assert (method, url) == ("POST", "/v1/assistants")
    assert kwargs["json"]["reasoning_effort"] == "high"
    assert not isinstance(kwargs["json"]["reasoning_effort"], ReasoningEffort)

    # Default omitted sends None cleanly
    default_created = client.create_assistant(
        name="Ergo Default", model="projectdavid/ergo-1.0"
    )
    assert default_created.reasoning_effort is None
    assert captured[1][2]["json"]["reasoning_effort"] is None


def test_create_assistant_rejects_invalid_reasoning_effort():
    client, captured = _client_with_capture()
    with pytest.raises(AssistantsClientError):
        client.create_assistant(
            name="Bad", model="projectdavid/kimi-k3.1", reasoning_effort="minimal"
        )
    assert captured == []


def test_update_assistant_reasoning_effort_semantics():
    client, captured = _client_with_capture()

    # Set via enum or string
    updated = client.update_assistant("asst_1", reasoning_effort=ReasoningEffort.max)
    assert updated.reasoning_effort is ReasoningEffort.max
    assert captured[0][2]["json"] == {"reasoning_effort": "max"}

    # Explicit None clears it (stays in payload because it was passed)
    cleared = client.update_assistant("asst_1", reasoning_effort=None)
    assert cleared.reasoning_effort is None
    assert captured[1][2]["json"] == {"reasoning_effort": None}

    # Unrelated update omits reasoning_effort
    client.update_assistant("asst_1", name="Renamed")
    assert captured[2][2]["json"] == {"name": "Renamed"}
    assert "reasoning_effort" not in captured[2][2]["json"]

    # Invalid value rejected before HTTP call
    with pytest.raises(AssistantsClientError):
        client.update_assistant("asst_1", reasoning_effort="minimal")
    assert len(captured) == 3
