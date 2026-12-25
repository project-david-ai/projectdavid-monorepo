"""Unit tests for reasoning_effort storage and retrieval in AssistantCache."""

import asyncio
import json
from types import SimpleNamespace

from projectdavid_common.schemas.enums import ReasoningEffort

from src.api.entities_api.cache.assistant_cache import AssistantCache


class _FakeSyncRedis:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.data[key] = value

    def delete(self, key):
        self.data.pop(key, None)


class _FakeNativeExec:
    def __init__(self, assistant):
        self.assistant = assistant
        self.calls = 0

    async def retrieve_assistant(self, assistant_id):
        self.calls += 1
        return self.assistant


def test_assistant_cache_stores_and_retrieves_reasoning_effort():
    redis = _FakeSyncRedis()
    cache = AssistantCache(redis=redis)
    assistant = SimpleNamespace(
        instructions="Follow rules.",
        tools=[],
        tool_resources={},
        agent_mode=False,
        decision_telemetry=False,
        web_access=False,
        deep_research=False,
        engineer=False,
        meta_data={},
        max_tokens=2048,
        reasoning_effort=ReasoningEffort.high,
        top_p=1.0,
        temperature=1.0,
    )
    fake_exec = _FakeNativeExec(assistant)
    cache._native_exec_svc = fake_exec

    first = asyncio.run(cache.retrieve("asst_1"))
    assert first["reasoning_effort"] == "high"
    assert isinstance(first["reasoning_effort"], str)
    assert not isinstance(first["reasoning_effort"], ReasoningEffort)

    # Serialized JSON stores plain string value
    stored = json.loads(redis.data["assistant:asst_1:config"])
    assert stored["reasoning_effort"] == "high"

    # Subsequent retrieve hits Redis without another DB call
    second = asyncio.run(cache.retrieve("asst_1"))
    assert second["reasoning_effort"] == "high"
    assert fake_exec.calls == 1


def test_assistant_cache_handles_missing_or_none_reasoning_effort():
    redis = _FakeSyncRedis()
    cache = AssistantCache(redis=redis)
    assistant = SimpleNamespace(
        instructions="Default.",
        tools=[],
        tool_resources={},
        meta_data={},
    )
    cache._native_exec_svc = _FakeNativeExec(assistant)

    result = asyncio.run(cache.retrieve("asst_2"))
    assert "reasoning_effort" in result
    assert result["reasoning_effort"] is None
