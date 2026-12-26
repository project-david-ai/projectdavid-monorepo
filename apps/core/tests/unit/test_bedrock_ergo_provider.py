import asyncio
from unittest.mock import Mock

import pytest
from projectdavid_common.constants.ai_model_map import translate_model_id

from src.api.entities_api.orchestration.engine.inference_provider_selector import (
    InferenceProviderSelector,
)
from src.api.entities_api.orchestration.handlers.bedrock_handler import BedrockHandler
from src.api.entities_api.orchestration.workers.base_workers.ergo_base import (
    ErgoBaseWorker,
)
from src.api.entities_api.orchestration.workers.bedrock.bedrock_ergo import (
    BedrockErgoWorker,
)


@pytest.mark.parametrize("model", ["global.amazon.ergo-1.0", "us.amazon.ergo-1.0"])
def test_bedrock_routes_to_ergo_worker(model):
    arbiter = Mock()
    arbiter.get_provider_instance.side_effect = lambda cls: object.__new__(cls)
    selector = InferenceProviderSelector(arbiter)
    handler, translated = selector.select_provider(f"bedrock/{model}")
    assert isinstance(handler, BedrockHandler)
    assert translated == model
    first, translated = selector.select_provider_worker(f"bedrock/{model}")
    second, _ = selector.select_provider_worker(f"bedrock/{model}")
    assert isinstance(first, BedrockErgoWorker)
    assert isinstance(first, ErgoBaseWorker)
    assert first is not second
    assert translated == model


@pytest.mark.parametrize(
    "model", ["bedrock/", "bedrock/unsupported", "BEDROCK/global.amazon.ergo-1.0"]
)
def test_unsupported_bedrock_routes_do_not_construct_workers(model):
    arbiter = Mock()
    with pytest.raises(ValueError):
        BedrockHandler(arbiter)._get_specific_handler_instance(model)
    arbiter.get_provider_instance.assert_not_called()


@pytest.mark.parametrize("key", [None, "caller-key"])
def test_bedrock_client_is_blocked_until_admission_integration(key):
    worker = object.__new__(BedrockErgoWorker)
    with pytest.raises(RuntimeError, match="Inference provider unavailable"):
        worker._get_client_instance(key)


def test_transport_contract_delegates_to_unified_client():
    worker = object.__new__(BedrockErgoWorker)
    client = Mock()
    payload = {
        "messages": [{"role": "user", "content": "hello"}],
        "model": "global.amazon.ergo-1.0",
        "max_completion_tokens": 8192,
        "reasoning_effort": "medium",
    }
    result = asyncio.run(worker._execute_stream_request(client, payload))
    assert result is client.stream_chat_completion.return_value
    client.stream_chat_completion.assert_called_once_with(**payload)


@pytest.mark.parametrize("value,expected", [(None, 131072), (1, 1), (131072, 131072)])
def test_completion_limit_preserves_explicit_budget(value, expected):
    assert ErgoBaseWorker.completion_limit(value) == expected


@pytest.mark.parametrize("value", [0, -1, True, 131073, "8192", 1.5])
def test_invalid_completion_limit(value):
    with pytest.raises(ValueError):
        ErgoBaseWorker.completion_limit(value)


def test_translation_preserves_unrecognized_namespaces():
    model = "unrecognized/example-model"
    assert translate_model_id(model) == model
    alias = "together-ai/Qwen/Qwen3-Next-80B-A3B-Instruct/deep-research"
    assert translate_model_id(alias) == "Qwen/Qwen3-Next-80B-A3B-Instruct"
    assert translate_model_id("hyperbolic/openai/gpt-oss-120b") == "openai/gpt-oss-120b"


@pytest.mark.parametrize(
    "key,reference", [(None, None), ("caller-key", None), (None, "key-id")]
)
def test_uncommissioned_provider_rejected_at_api_boundary(key, reference):
    from fastapi import HTTPException

    from src.api.entities_api.routers.inference_router import _resolve_provider_api_key

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            _resolve_provider_api_key(
                model="bedrock/global.amazon.ergo-1.0",
                user_id="owner",
                provider_key_id=reference,
                raw_api_key=key,
            )
        )
    assert exc.value.status_code == 503
