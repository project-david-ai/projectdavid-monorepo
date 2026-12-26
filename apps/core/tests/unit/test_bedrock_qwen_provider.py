"""Qwen3 Next candidate routing and native SSE protocol; no live requests."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.api.entities_api.clients.bedrock_models import MODELS, PUBLIC_MODELS
from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer
from src.api.entities_api.orchestration.handlers import bedrock_handler
from src.api.entities_api.orchestration.workers.base_workers.qwen_base import (
    QwenBaseWorker,
)
from src.api.entities_api.orchestration.workers.bedrock import bedrock_qwen

MODEL = "qwen.qwen3-next-80b-a3b"
UNIFIED = f"bedrock/{MODEL}"
WORKER = bedrock_qwen.BedrockQwenWorker


def test_commissioned_registry_and_dispatch():
    spec = MODELS[MODEL]
    assert UNIFIED in PUBLIC_MODELS
    assert spec.public is True
    assert spec.family == "qwen"
    assert spec.completion_cap == 8192
    assert spec.tariff_pattern == r"aggregate-v1-[0-9a-f]{64}"
    assert spec.required_usage == ("input_tokens", "output_tokens", "total_tokens")
    arbiter = Mock()
    arbiter.get_provider_instance.side_effect = lambda cls: cls
    assert (
        bedrock_handler.BedrockHandler(arbiter)._get_specific_handler_instance(UNIFIED)
        is WORKER
    )
    arbiter.get_provider_instance.assert_called_once_with(WORKER)
    assert issubclass(WORKER, QwenBaseWorker)
    assert WORKER.MANAGED_BEDROCK is True
    assert WORKER.NATIVE_STREAM_ONLY is True


def test_worker_is_concrete_and_implements_stream_contract(monkeypatch):
    # Keep the real abstract class contract; stub only service initialization.
    monkeypatch.setattr(QwenBaseWorker, "__init__", lambda self: None)
    worker = WORKER()
    client = Mock()
    payload = {"model": MODEL, "messages": [], "max_completion_tokens": 2048}
    stream = asyncio.run(worker._execute_stream_request(client, payload))
    assert stream is client.stream_chat_completion.return_value
    client.stream_chat_completion.assert_called_once_with(**payload)


@pytest.mark.parametrize(
    "limit,expected", [(None, 8192), (1, 1), (2048, 2048), (2049, 2049), (8192, 8192)]
)
def test_request_options(limit, expected):
    assert WORKER._managed_request_options(None, MODEL, limit) == {
        "max_completion_tokens": expected
    }


@pytest.mark.parametrize("limit", [0, -1, True, False, 2.5, "2048", 8193])
def test_reject_invalid_limit(limit):
    with pytest.raises(ValueError):
        WORKER._managed_request_options(None, MODEL, limit)


@pytest.mark.parametrize("model", ["unpriced", "global.moonshotai.kimi-k3"])
def test_reject_other_model_families(model):
    with pytest.raises(ValueError):
        WORKER._managed_request_options(None, model, 1024)


def scope():
    return SimpleNamespace(
        closed=False,
        identity=SimpleNamespace(
            provider="bedrock", provider_key_id=None, requested_model=UNIFIED
        ),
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
    monkeypatch.setattr(bedrock_qwen, "current_accounting_scope", lambda: value)
    config = Mock()
    factory = Mock()
    monkeypatch.setattr(bedrock_qwen, "BedrockRuntimeConfig", config)
    monkeypatch.setattr(bedrock_qwen, "get_cached_client", factory)
    with pytest.raises(RuntimeError):
        WORKER._get_client_instance(None, api_key)
    config.load.assert_not_called()
    factory.assert_not_called()


def test_managed_credentials_valid(monkeypatch):
    monkeypatch.setattr(bedrock_qwen, "current_accounting_scope", scope)
    config = Mock()
    config.load.return_value = SimpleNamespace(
        api_key="test-deployment-key", base_url="https://example.invalid/v1"
    )
    factory = Mock()
    monkeypatch.setattr(bedrock_qwen, "BedrockRuntimeConfig", config)
    monkeypatch.setattr(bedrock_qwen, "get_cached_client", factory)
    assert WORKER._get_client_instance(None, None) is factory.return_value
    factory.assert_called_once_with(
        api_key="test-deployment-key",
        base_url="https://example.invalid/v1",
        enable_logging=False,
    )


def frame(delta, finish=None):
    return {"choices": [{"delta": delta, "finish_reason": finish}]}


def tool_frames():
    # Reconstructed from the Qwen Runtime probe's observed fragments.
    return [
        frame({"role": "assistant", "content": ""}),
        frame(
            {
                "tool_calls": [
                    {
                        "function": {"name": "add_numbers"},
                        "id": "chatcmpl-tool-test",
                        "index": 0,
                        "type": "function",
                    }
                ]
            }
        ),
        *[
            frame(
                {
                    "tool_calls": [
                        {
                            "function": {"arguments": part},
                            "index": 0,
                            "type": "function",
                        }
                    ]
                }
            )
            for part in ['{"a":', ' 2, "b', '":', " 3}"]
        ],
        frame({}, "tool_calls"),
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 185,
                "completion_tokens": 26,
                "total_tokens": 211,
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


def test_fragmented_native_call_waits_for_settlement_marker():
    events = []
    asyncio.run(collect(tool_frames() + [{"_projectdavid_sse_done": True}], events))
    calls = [event["content"] for event in events if event["type"] == "tool_call"]
    assert len(calls) == 1
    assert calls[0]["id"] == "chatcmpl-tool-test"
    assert calls[0]["name"] == "add_numbers"
    assert json.loads(calls[0]["arguments"]) == {"a": 2, "b": 3}
    assert events[-1]["reason"] == "tool_calls"


@pytest.mark.parametrize(
    "terminal", [[], [{"_projectdavid_sse_done": True, "malformed_frame": True}]]
)
def test_no_dispatch_on_incomplete_native_stream(terminal):
    events = []
    with pytest.raises(ValueError):
        asyncio.run(collect(tool_frames() + terminal, events))
    assert not any(event["type"] == "tool_call" for event in events)


def test_empty_tool_list_on_text_continuation():
    events = []
    asyncio.run(
        collect(
            [
                frame({"role": "assistant", "content": ""}),
                frame({"content": "5", "tool_calls": []}),
                frame({}, "stop"),
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 225,
                        "completion_tokens": 2,
                        "total_tokens": 227,
                    },
                },
                {"_projectdavid_sse_done": True},
            ],
            events,
        )
    )
    assert [event["content"] for event in events if event["type"] == "content"] == ["5"]
    assert not any(event["type"] == "tool_call" for event in events)
    assert events[-1]["reason"] == "stop"
