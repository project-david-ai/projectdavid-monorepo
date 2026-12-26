"""Regional endpoint binding and Coder Next native request contracts."""

import asyncio
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.api.entities_api.clients import unified_async_client as transport
from src.api.entities_api.clients.bedrock_models import MODELS, PUBLIC_MODELS
from src.api.entities_api.clients.bedrock_runtime_config import BedrockRuntimeConfig
from src.api.entities_api.orchestration.handlers import bedrock_handler
from src.api.entities_api.orchestration.workers.bedrock import bedrock_qwen

CODER = "qwen.qwen3-coder-next"
NEXT = "qwen.qwen3-next-80b-a3b"
IRELAND = "https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1"
LONDON = "https://bedrock-runtime.eu-west-2.amazonaws.com/openai/v1"


@pytest.fixture
def configured(monkeypatch, tmp_path):
    secret = tmp_path / "key"
    secret.write_text("synthetic-test-key")
    monkeypatch.setenv("BEDROCK_ENABLED", "true")
    monkeypatch.setenv("BEDROCK_BASE_URL", IRELAND)
    monkeypatch.setenv("BEDROCK_API_KEY_FILE", str(secret))


def scope(model):
    return SimpleNamespace(
        closed=False,
        identity=SimpleNamespace(
            provider="bedrock", provider_key_id=None, requested_model=f"bedrock/{model}"
        ),
        durability=SimpleNamespace(failed=False),
    )


def test_coder_registry_and_dispatch():
    spec = MODELS[CODER]
    assert spec.runtime_region == "eu-west-2"
    assert spec.family == "qwen"
    assert f"bedrock/{CODER}" in PUBLIC_MODELS
    assert spec.public is True
    assert spec.completion_cap == 16384
    assert spec.required_usage == ("input_tokens", "output_tokens", "total_tokens")
    assert spec.tariff_pattern == r"aggregate-v1-[0-9a-f]{64}"
    arbiter = Mock()
    arbiter.get_provider_instance.side_effect = lambda cls: cls
    assert (
        bedrock_handler.BedrockHandler(arbiter)._get_specific_handler_instance(
            f"bedrock/{CODER}"
        )
        is bedrock_qwen.BedrockQwenWorker
    )
    assert bedrock_qwen.BedrockQwenWorker._managed_request_options(
        None, CODER, None
    ) == {"max_completion_tokens": 16384}


@pytest.mark.parametrize("limit", [2049, 16384])
def test_coder_accepts_explicit_completion_limit(limit):
    assert bedrock_qwen.BedrockQwenWorker._managed_request_options(
        None, CODER, limit
    ) == {"max_completion_tokens": limit}


def test_coder_rejects_completion_limit_above_ceiling():
    with pytest.raises(ValueError):
        bedrock_qwen.BedrockQwenWorker._managed_request_options(None, CODER, 16385)


@pytest.mark.parametrize("model", list(MODELS))
def test_config_model_binding(configured, model):
    config = BedrockRuntimeConfig.load_for_model(model)
    assert config.base_url == (LONDON if model == CODER else IRELAND)
    assert config.api_key == "synthetic-test-key"


@pytest.mark.parametrize("model", ["unknown", "bedrock/" + CODER])
def test_unknown_model_rejected(configured, model):
    with pytest.raises(RuntimeError):
        BedrockRuntimeConfig.load_for_model(model)


@pytest.mark.parametrize("model,expected", [(CODER, LONDON), (NEXT, IRELAND)])
def test_worker_uses_bound_endpoint(configured, monkeypatch, model, expected):
    monkeypatch.setattr(bedrock_qwen, "current_accounting_scope", lambda: scope(model))
    factory = Mock()
    monkeypatch.setattr(bedrock_qwen, "get_cached_client", factory)
    assert (
        bedrock_qwen.BedrockQwenWorker._get_client_instance(None, None)
        is factory.return_value
    )
    factory.assert_called_once_with(
        api_key="synthetic-test-key", base_url=expected, enable_logging=False
    )


@pytest.mark.parametrize("model,url", [(CODER, IRELAND), (NEXT, LONDON)])
def test_transport_rejects_wrong_region_before_claim(
    configured, monkeypatch, model, url
):
    accounting = scope(model)
    accounting.claim = AsyncMock()
    bridge = Mock()
    monkeypatch.setattr(transport, "ManagedBillingBridge", bridge)

    async def check():
        client = transport.AsyncUnifiedInferenceClient("synthetic-test-key", url)
        try:
            async with aclosing(
                client._stream_chat_completion(
                    [],
                    model,
                    None,
                    0.1,
                    usage_meter=transport.ChatCompletionFinalUsageMeter(),
                    accounting_scope=accounting,
                    max_completion_tokens=2048,
                )
            ) as stream:
                with pytest.raises(
                    RuntimeError, match="Inference provider unavailable"
                ):
                    await anext(stream)
        finally:
            await client.aclose()

    asyncio.run(check())
    accounting.claim.assert_not_awaited()
    bridge.load.return_value.admit.assert_not_called()


@pytest.mark.parametrize("model,url", [(CODER, LONDON), (NEXT, IRELAND)])
def test_transport_accepts_bound_region_before_provider_io(
    configured, monkeypatch, model, url
):
    accounting = scope(model)
    accounting.claim = AsyncMock(side_effect=RuntimeError("test claim barrier"))
    bridge = Mock()
    monkeypatch.setattr(transport, "ManagedBillingBridge", bridge)

    async def check():
        client = transport.AsyncUnifiedInferenceClient("synthetic-test-key", url)
        try:
            async with aclosing(
                client._stream_chat_completion(
                    [],
                    model,
                    None,
                    0.1,
                    usage_meter=transport.ChatCompletionFinalUsageMeter(),
                    accounting_scope=accounting,
                    max_completion_tokens=2048,
                )
            ) as stream:
                with pytest.raises(RuntimeError, match="test claim barrier"):
                    await anext(stream)
        finally:
            await client.aclose()

    asyncio.run(check())
    accounting.claim.assert_awaited_once()
    bridge.load.return_value.admit.assert_not_called()
