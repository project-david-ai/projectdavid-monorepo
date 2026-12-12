import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from src.api.entities_api.clients.bedrock_runtime_config import BedrockRuntimeConfig
from src.api.entities_api.clients.inference_accounting_context import (
    InferenceIdentity,
    inference_accounting_scope,
)
from src.api.entities_api.clients.unified_async_client import (
    AsyncUnifiedInferenceClient,
)
from src.api.entities_api.orchestration.workers.bedrock import bedrock_ergo

URL = "https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1"
TOKEN = "test-only-token"


@pytest.fixture
def configured(monkeypatch, tmp_path):
    path = tmp_path / "credential"
    path.write_text(TOKEN + "\n")
    monkeypatch.setenv("BEDROCK_ENABLED", "true")
    monkeypatch.setenv("BEDROCK_BASE_URL", URL)
    monkeypatch.setenv("BEDROCK_API_KEY_FILE", str(path))
    return path


def test_load_config(configured):
    config = BedrockRuntimeConfig.load()
    assert config.base_url == URL
    assert config.api_key == TOKEN
    assert TOKEN not in repr(config)


@pytest.mark.parametrize(
    "url",
    [
        "http://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1",
        "https://bedrock-runtime.eu-west-1.amazonaws.com.evil.test/openai/v1",
        "https://evil.test/openai/v1",
        URL + "?secret=1",
        URL.replace(".amazonaws.com", ".amazonaws.com:443"),
    ],
)
def test_reject_untrusted_destination(configured, monkeypatch, url):
    monkeypatch.setenv("BEDROCK_BASE_URL", url)
    with pytest.raises(RuntimeError, match="Inference provider unavailable"):
        BedrockRuntimeConfig.load()


@pytest.mark.parametrize("value", [b"", b"REPLACE_ME", b"x\ny", b"\xff", b"x" * 16385])
def test_reject_invalid_credential(configured, value):
    configured.write_bytes(value)
    with pytest.raises(RuntimeError, match="Inference provider unavailable"):
        BedrockRuntimeConfig.load()


def test_disabled_does_not_read_file(configured, monkeypatch):
    monkeypatch.setenv("BEDROCK_ENABLED", "false")
    configured.unlink()
    with pytest.raises(RuntimeError, match="Inference provider unavailable"):
        BedrockRuntimeConfig.load()


def test_missing_file(configured):
    configured.unlink()
    with pytest.raises(RuntimeError, match="Inference provider unavailable"):
        BedrockRuntimeConfig.load()


def test_scope_requires_durability_even_if_global_setting_disabled(monkeypatch):
    monkeypatch.setenv("INFERENCE_USAGE_PERSISTENCE", "0")
    writer = Mock()
    module = SimpleNamespace(DurableInferenceAccounting=lambda: writer)
    monkeypatch.setitem(
        sys.modules, "src.api.entities_api.clients.inference_usage_persistence", module
    )

    async def run():
        async with inference_accounting_scope(
            InferenceIdentity("owner", "bedrock/model")
        ) as scope:
            assert scope.durability.writer is writer
        async with inference_accounting_scope(
            InferenceIdentity("owner", "together-ai/model")
        ) as scope:
            assert scope.durability is None

    asyncio.run(run())


def test_worker_uses_only_deployment_key(configured, monkeypatch):
    factory = Mock()
    monkeypatch.setattr(bedrock_ergo, "get_cached_client", factory)
    worker = object.__new__(bedrock_ergo.BedrockErgoWorker)

    async def run():
        with pytest.raises(RuntimeError):
            worker._get_client_instance(None)
        async with inference_accounting_scope(
            InferenceIdentity("owner", "bedrock/model"), writer=Mock()
        ):
            with pytest.raises(RuntimeError):
                worker._get_client_instance("caller-secret")
            factory.assert_not_called()
            assert worker._get_client_instance(None) is factory.return_value
            factory.assert_called_once_with(
                api_key=TOKEN, base_url=URL, enable_logging=False
            )

    asyncio.run(run())


@pytest.mark.parametrize("provider", [None, "together-ai", "bedrock"])
def test_no_network_dispatch_even_with_durable_scope(provider):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, text="data: [DONE]\n\n")

    async def run():
        client = AsyncUnifiedInferenceClient(TOKEN, URL)
        await client.client.aclose()
        client.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        try:

            async def attempt():
                with pytest.raises(
                    RuntimeError, match="Inference (accounting|provider) unavailable"
                ):
                    async for _ in client.stream_chat_completion(
                        [], "global.amazon.ergo-1.0"
                    ):
                        pass

            if provider is None:
                await attempt()
            else:
                async with inference_accounting_scope(
                    InferenceIdentity("owner", provider + "/model"), writer=Mock()
                ):
                    await attempt()
        finally:
            await client.aclose()
        assert calls == []

    asyncio.run(run())


def test_existing_transport_unchanged():
    async def run():
        client = AsyncUnifiedInferenceClient(TOKEN, "https://example.test/v1")
        await client.client.aclose()
        client.client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, text="data: [DONE]\n\n")
            )
        )
        try:
            frames = [
                frame async for frame in client.stream_chat_completion([], "model")
            ]
            assert frames == [
                {"_projectdavid_sse_done": True, "malformed_frame": False}
            ]
        finally:
            await client.aclose()

    asyncio.run(run())
