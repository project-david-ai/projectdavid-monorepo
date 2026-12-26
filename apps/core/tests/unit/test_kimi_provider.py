"""Kimi family routing and native protocol contracts; no live inference."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.api.entities_api.clients.bedrock_models import (
    MODELS,
    PUBLIC_MODELS,
    BedrockModel,
)
from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer
from src.api.entities_api.orchestration.handlers import (
    bedrock_handler,
    hb_handler,
    together_handler,
)
from src.api.entities_api.orchestration.workers.base_workers.kimi_base import (
    KimiBaseWorker,
)
from src.api.entities_api.orchestration.workers.bedrock import bedrock_kimi
from src.api.entities_api.orchestration.workers.hyperbolic import hb_kimi
from src.api.entities_api.orchestration.workers.togeterai import together_kimi

MODEL = "global.moonshotai.kimi-k3.1"
UNIFIED = f"bedrock/{MODEL}"


@pytest.mark.parametrize(
    "handler,model,expected",
    [
        (
            together_handler.TogetherAIHandler,
            "together-ai/moonshotai/Kimi-K2.5",
            together_kimi.TogetherKimiWorker,
        ),
        (
            together_handler.TogetherAIHandler,
            "together-ai/Qwen/Qwen3-32B",
            together_handler.TogetherQwenWorker,
        ),
        (
            hb_handler.HyperbolicHandler,
            "hyperbolic/moonshotai/kimi-k3",
            hb_kimi.HyperbolicKimiWorker,
        ),
        (
            hb_handler.HyperbolicHandler,
            "hyperbolic/kimi-k3",
            hb_kimi.HyperbolicKimiWorker,
        ),
        (
            hb_handler.HyperbolicHandler,
            "hyperbolic/Qwen/Qwen3-32B",
            hb_handler.HyperbolicQwenWorker,
        ),
    ],
)
def test_byok_routing(handler, model, expected):
    arbiter = Mock()
    arbiter.get_provider_instance.side_effect = lambda cls: cls
    assert handler(arbiter)._get_specific_handler_instance(model) is expected
    arbiter.get_provider_instance.assert_called_once_with(expected)


@pytest.mark.parametrize(
    "module,worker,env",
    [
        (together_kimi, together_kimi.TogetherKimiWorker, "TOGETHER_BASE_URL"),
        (hb_kimi, hb_kimi.HyperbolicKimiWorker, "HYPERBOLIC_BASE_URL"),
    ],
)
def test_byok_transport(monkeypatch, module, worker, env):
    monkeypatch.setenv(env, "https://example.invalid/v1")
    factory = Mock()
    monkeypatch.setattr(module, "get_cached_client", factory)
    assert issubclass(worker, KimiBaseWorker)
    assert worker.MANAGED_BEDROCK is False
    assert worker.NATIVE_STREAM_ONLY is False
    assert worker._get_client_instance(None, "test-byok") is factory.return_value
    factory.assert_called_once_with(
        api_key="test-byok", base_url="https://example.invalid/v1", enable_logging=False
    )


@pytest.mark.parametrize("model", [MODEL, "global.moonshotai.kimi-k3"])
def test_bedrock_kimi_commissioned_registry(model):
    spec = MODELS[model]
    assert f"bedrock/{model}" in PUBLIC_MODELS
    assert spec.family == "kimi"
    assert spec.completion_cap == 262144
    assert spec.tariff_pattern == r"kimi-v1-[0-9a-f]{64}"
    assert set(spec.required_usage) == {
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "cached_input_tokens",
        "cache_write_input_tokens",
        "reasoning_output_tokens",
    }
    arbiter = Mock()
    arbiter.get_provider_instance.side_effect = lambda cls: cls
    assert (
        bedrock_handler.BedrockHandler(arbiter)._get_specific_handler_instance(
            f"bedrock/{model}"
        )
        is bedrock_kimi.BedrockKimiWorker
    )
    arbiter.get_provider_instance.assert_called_once_with(
        bedrock_kimi.BedrockKimiWorker
    )
    with pytest.raises(ValueError):
        bedrock_handler.BedrockHandler(arbiter)._get_specific_handler_instance(
            "bedrock/us.moonshotai.kimi-k3.1"
        )


@pytest.mark.parametrize("model", [MODEL, "global.moonshotai.kimi-k3"])
@pytest.mark.parametrize("limit", [None, 262144])
def test_commissioned_completion_cap(model, limit):
    assert bedrock_kimi.BedrockKimiWorker._managed_request_options(
        None, model, limit
    ) == {
        "max_completion_tokens": 262144,
        "reasoning_effort": "low",
        "prompt_cache_options": {"mode": "explicit", "ttl": "30m"},
    }


@pytest.mark.parametrize("model", [MODEL, "global.moonshotai.kimi-k3"])
def test_commissioned_completion_cap_rejects_oversize(model):
    with pytest.raises(ValueError):
        bedrock_kimi.BedrockKimiWorker._managed_request_options(None, model, 262145)


@pytest.fixture
def synthetic_registry(monkeypatch):
    # Synthetic test values only; neither commercial pricing nor provider limits.
    spec = BedrockModel(
        "kimi",
        4096,
        r"test-only",
        (
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "cached_input_tokens",
            "cache_write_input_tokens",
            "reasoning_output_tokens",
        ),
    )
    registry = {**MODELS, MODEL: spec}
    monkeypatch.setattr(bedrock_handler, "MODELS", registry)
    monkeypatch.setattr(bedrock_kimi, "MODELS", registry)
    monkeypatch.setattr(
        bedrock_handler,
        "translate_model_id",
        lambda value: value.removeprefix("bedrock/"),
    )
    return spec


def test_bedrock_dispatch(synthetic_registry):
    arbiter = Mock()
    arbiter.get_provider_instance.side_effect = lambda cls: cls
    assert (
        bedrock_handler.BedrockHandler(arbiter)._get_specific_handler_instance(UNIFIED)
        is bedrock_kimi.BedrockKimiWorker
    )
    assert bedrock_kimi.BedrockKimiWorker.MANAGED_BEDROCK is True
    assert bedrock_kimi.BedrockKimiWorker.NATIVE_STREAM_ONLY is True


@pytest.mark.parametrize("limit,expected", [(None, 4096), (1, 1), (4096, 4096)])
def test_managed_options(synthetic_registry, limit, expected):
    assert bedrock_kimi.BedrockKimiWorker._managed_request_options(
        None, MODEL, limit
    ) == {"max_completion_tokens": expected, "reasoning_effort": "low"}


@pytest.mark.parametrize("limit", [0, -1, True, 2.5, "2048", 4097])
def test_managed_options_reject_invalid(synthetic_registry, limit):
    with pytest.raises(ValueError):
        bedrock_kimi.BedrockKimiWorker._managed_request_options(None, MODEL, limit)


def scope():
    return SimpleNamespace(
        closed=False,
        identity=SimpleNamespace(provider="bedrock", provider_key_id=None),
        durability=SimpleNamespace(failed=False),
    )


@pytest.mark.parametrize(
    "case",
    [
        "caller_key",
        "missing_scope",
        "closed",
        "wrong_provider",
        "provider_key",
        "missing_durability",
        "failed_durability",
    ],
)
def test_managed_credentials_fail_closed(monkeypatch, case):
    value = scope()
    api_key = None
    if case == "caller_key":
        api_key = "test-customer-key"
    elif case == "missing_scope":
        value = None
    elif case == "closed":
        value.closed = True
    elif case == "wrong_provider":
        value.identity.provider = "together-ai"
    elif case == "provider_key":
        value.identity.provider_key_id = "key-id"
    elif case == "missing_durability":
        value.durability = None
    elif case == "failed_durability":
        value.durability.failed = True
    monkeypatch.setattr(bedrock_kimi, "current_accounting_scope", lambda: value)
    config = Mock()
    factory = Mock()
    monkeypatch.setattr(bedrock_kimi, "BedrockRuntimeConfig", config)
    monkeypatch.setattr(bedrock_kimi, "get_cached_client", factory)
    with pytest.raises(RuntimeError):
        bedrock_kimi.BedrockKimiWorker._get_client_instance(None, api_key)
    config.load.assert_not_called()
    factory.assert_not_called()


def test_managed_credentials_valid(monkeypatch):
    monkeypatch.setattr(bedrock_kimi, "current_accounting_scope", scope)
    config = Mock()
    config.load.return_value = SimpleNamespace(
        api_key="test-deployment-key", base_url="https://example.invalid/v1"
    )
    factory = Mock()
    monkeypatch.setattr(bedrock_kimi, "BedrockRuntimeConfig", config)
    monkeypatch.setattr(bedrock_kimi, "get_cached_client", factory)
    assert (
        bedrock_kimi.BedrockKimiWorker._get_client_instance(None, None)
        is factory.return_value
    )
    factory.assert_called_once_with(
        api_key="test-deployment-key",
        base_url="https://example.invalid/v1",
        enable_logging=False,
    )


def frame(delta, finish=None):
    return {"choices": [{"delta": delta, "finish_reason": finish}]}


def tool_frames():
    # Reconstructed from the successful Kimi diagnostic, not a full wire capture.
    return [
        frame({"role": "assistant", "content": None, "refusal": None}),
        frame({"reasoning_content": "Use the requested tool."}),
        frame({"content": "I'll call the add_numbers tool with those values."}),
        frame(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "add_numbers_0",
                        "type": "function",
                        "function": {"name": "add_numbers", "arguments": ""},
                    }
                ]
            }
        ),
        *[
            frame({"tool_calls": [{"index": 0, "function": {"arguments": part}}]})
            for part in ['{"a": ', '2, "b": ', "3}"]
        ],
        frame({}, "tool_calls"),
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 190,
                "completion_tokens": 101,
                "total_tokens": 291,
            },
        },
    ]


async def collect(frames, events):
    async def raw():
        for item in frames:
            yield item

    async for event in DeltaNormalizer.async_iter_deltas(
        raw(), "run", native_only=True
    ):
        events.append(event)


def test_native_fragments():
    events = []
    asyncio.run(collect(tool_frames() + [{"_projectdavid_sse_done": True}], events))
    calls = [e["content"] for e in events if e["type"] == "tool_call"]
    assert len(calls) == 1
    assert calls[0]["id"] == "add_numbers_0"
    assert calls[0]["name"] == "add_numbers"
    assert json.loads(calls[0]["arguments"]) == {"a": 2, "b": 3}
    assert any(e["type"] == "reasoning" for e in events)
    assert events[-1]["reason"] == "tool_calls"


@pytest.mark.parametrize(
    "terminal", [[], [{"_projectdavid_sse_done": True, "malformed_frame": True}]]
)
def test_native_never_dispatches_before_valid_terminal(terminal):
    events = []
    with pytest.raises(ValueError):
        asyncio.run(collect(tool_frames() + terminal, events))
    assert not any(e["type"] == "tool_call" for e in events)


def test_literal_tool_syntax_is_content():
    literal = '<tool_call>{"name":"add_numbers","arguments":{"a":2,"b":3}}</tool_call>'
    events = []
    asyncio.run(
        collect(
            [
                frame({"content": literal}),
                frame({}, "stop"),
                {"_projectdavid_sse_done": True},
            ],
            events,
        )
    )
    assert [e["content"] for e in events if e["type"] == "content"] == [literal]
    assert not any(e["type"] == "tool_call" for e in events)
