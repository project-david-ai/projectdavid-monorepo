"""Unit tests for reasoning_effort in SDK RunsClient."""

import pytest
from projectdavid_common.schemas.enums import ReasoningEffort
from pydantic import ValidationError

from projectdavid.clients.runs import RunsClient


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _run_payload(**overrides):
    base = {
        "id": "run_1",
        "assistant_id": "asst_1",
        "cancelled_at": None,
        "completed_at": None,
        "created_at": 1,
        "expires_at": 2,
        "failed_at": None,
        "incomplete_details": None,
        "instructions": "",
        "last_error": None,
        "max_completion_tokens": 1000,
        "max_prompt_tokens": 500,
        "meta_data": {},
        "model": "projectdavid/kimi-k3.1",
        "object": "run",
        "parallel_tool_calls": False,
        "required_action": None,
        "response_format": "text",
        "started_at": None,
        "status": "pending",
        "thread_id": "thread_1",
        "tool_choice": "none",
        "tools": [],
        "truncation_strategy": None,
        "usage": None,
        "temperature": 1.0,
        "top_p": 1.0,
        "tool_resources": {},
        "reasoning_effort": None,
    }
    base.update(overrides)
    return base


class _FakeHTTPClient:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None):
        self.calls.append((url, json))
        return _FakeResponse(
            _run_payload(reasoning_effort=(json or {}).get("reasoning_effort"))
        )


def test_create_run_sends_and_omits_reasoning_effort():
    client = RunsClient.__new__(RunsClient)
    http = _FakeHTTPClient()
    client.client = http

    # Omitted -> excluded from payload so Core inherits Assistant default
    r_default = client.create_run("asst_1", "thread_1")
    assert r_default.reasoning_effort is None
    assert "reasoning_effort" not in http.calls[0][1]

    # Explicit enum -> serialized as plain JSON string
    r_high = client.create_run(
        "asst_1", "thread_1", reasoning_effort=ReasoningEffort.high
    )
    assert r_high.reasoning_effort is ReasoningEffort.high
    assert http.calls[1][1]["reasoning_effort"] == "high"
    assert not isinstance(http.calls[1][1]["reasoning_effort"], ReasoningEffort)

    # Explicit string -> validated and sent
    r_none = client.create_run("asst_1", "thread_1", reasoning_effort="none")
    assert r_none.reasoning_effort is ReasoningEffort.none
    assert http.calls[2][1]["reasoning_effort"] == "none"


def test_create_run_rejects_invalid_reasoning_effort_before_http():
    client = RunsClient.__new__(RunsClient)
    http = _FakeHTTPClient()
    client.client = http

    with pytest.raises(ValidationError):
        client.create_run("asst_1", "thread_1", reasoning_effort="minimal")
    assert http.calls == []
