"""Synthetic HTTP and durable writer tests; no AWS or live wallet access."""

import asyncio
import json
from contextlib import aclosing

import httpx
import pytest

from src.api.entities_api.clients.inference_accounting_context import (
    InferenceIdentity,
    inference_accounting_scope,
)
from src.api.entities_api.clients.managed_billing_bridge import ManagedBillingBridge
from src.api.entities_api.clients.unified_async_client import (
    AsyncUnifiedInferenceClient,
)

URL = "https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1"
MODEL = "global.amazon.ergo-1.0"
IDENTITY = InferenceIdentity("owner", f"bedrock/{MODEL}")
TOKEN = "synthetic-runtime-token"
SECRET = "a" * 64
VERSION = "ergo-v1-" + "b" * 64
FRAME = {
    "id": "response-1",
    "object": "chat.completion.chunk",
    "choices": [],
    "usage": {
        "prompt_tokens": 10,
        "completion_tokens": 3,
        "total_tokens": 13,
        "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
        "completion_tokens_details": {"reasoning_tokens": 1},
    },
}


@pytest.fixture
def configured(monkeypatch, tmp_path):
    runtime = tmp_path / "runtime"
    runtime.write_text(TOKEN)
    secret = tmp_path / "bridge"
    secret.write_text(SECRET)
    for key, value in {
        "BEDROCK_ENABLED": "true",
        "BEDROCK_BASE_URL": URL,
        "BEDROCK_API_KEY_FILE": str(runtime),
        "MANAGED_BILLING_TRANSPORT_ENABLED": "true",
        "MANAGED_BILLING_BRIDGE_URL": "https://portal.invalid",
        "MANAGED_BILLING_BRIDGE_SECRET_FILE": str(secret),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("MANAGED_BILLING_ALLOW_DEV_HTTP", raising=False)


@pytest.mark.parametrize(
    "url",
    [
        "http://portal.invalid",
        "https://user@portal.invalid",
        "https://portal.invalid/path",
        "https://portal.invalid?secret=x",
        "https://portal.invalid:bad",
    ],
)
def test_reject_bridge_destination(configured, monkeypatch, url):
    monkeypatch.setenv("MANAGED_BILLING_BRIDGE_URL", url)
    with pytest.raises(RuntimeError, match="Managed billing unavailable"):
        ManagedBillingBridge.load()


def test_dev_http_requires_explicit_opt_in(configured, monkeypatch):
    monkeypatch.setenv("MANAGED_BILLING_BRIDGE_URL", "http://portal.invalid:8000")
    monkeypatch.setenv("MANAGED_BILLING_ALLOW_DEV_HTTP", "true")
    assert ManagedBillingBridge.load().base_url == "http://portal.invalid:8000"


@pytest.mark.parametrize(
    "failure",
    [
        None,
        "disabled",
        "byok",
        "wrong_model",
        "wrong_endpoint",
        "wrong_key",
        "cap",
        "override",
        "claim",
        "admission",
        "receipt_id",
        "receipt_model",
        "receipt_price",
        "receipt_amount",
        "finalize",
        "settle",
        "settle_id",
        "settle_amount",
        "incomplete",
        "missing_counter",
        "provider_error",
        "cancel",
        "claim_cancel",
        "rejected",
        "reject_unavailable",
        "reject_finalize",
        "unclassified_400",
        "oversized_400",
        "malformed_400",
        "error_after_200",
    ],
)
def test_managed_transport_order(configured, monkeypatch, failure):
    events = []
    frames = []
    claims = []
    original_client = httpx.AsyncClient

    class Writer:
        async def claim(self, identity, meter, logical_request_id):
            events.append("claim")
            claims.append(meter.attempt_id)
            if failure == "claim":
                raise RuntimeError("claim failed")
            return failure == "claim_cancel"

        async def finalize(self, identity, meter):
            events.append("finalize")
            if failure in ("finalize", "reject_finalize"):
                raise RuntimeError("finalization failed")
            if failure in (None, "settle", "settle_id", "settle_amount"):
                assert meter.usage_is_final is True
            return False

    def portal(request):
        assert request.headers["Authorization"] == f"Bearer {SECRET}"
        body = json.loads(request.content)
        assert body["attempt_id"] == claims[-1]
        assert body["core_user_id"] == "owner"
        if request.url.path.endswith("/admit"):
            events.append("admit")
            assert body["max_completion_tokens"] == 32
            assert body["provider_key_id"] is None
            assert body["requested_model"] == IDENTITY.requested_model
            assert body["upstream_model"] == MODEL
            if failure == "admission":
                return httpx.Response(402, json={"detail": "denied"})
            receipt = {
                "attempt_id": claims[-1],
                "model": IDENTITY.requested_model,
                "price_version": VERSION,
                "reserved_nanos": "5000",
            }
            for name, key, value in (
                ("receipt_id", "attempt_id", "different"),
                ("receipt_model", "model", "different"),
                ("receipt_price", "price_version", "different"),
                ("receipt_amount", "reserved_nanos", "0"),
            ):
                if failure == name:
                    receipt[key] = value
            return httpx.Response(200, json=receipt)
        if request.url.path.endswith("/reject"):
            events.append("reject")
            assert set(body) == {"core_user_id", "attempt_id"}
            assert events == ["claim", "admit", "aws", "finalize", "reject"]
            if failure == "reject_unavailable":
                return httpx.Response(503, json={})
            return httpx.Response(
                200, json={"attempt_id": claims[-1], "state": "released"}
            )
        events.append("settle")
        assert set(body) == {"core_user_id", "attempt_id"}
        if failure == "settle":
            return httpx.Response(409, json={})
        return httpx.Response(
            200,
            json={
                "attempt_id": "wrong" if failure == "settle_id" else claims[-1],
                "charged_nanos": "5001" if failure == "settle_amount" else "200",
            },
        )

    def aws(request):
        events.append("aws")
        assert "temperature" not in json.loads(request.content)
        assert events == ["claim", "admit", "aws"]
        assert json.loads(request.content)["stream_options"] == {"include_usage": True}
        assert json.loads(request.content)["max_completion_tokens"] == 32
        if failure == "cancel":
            raise asyncio.CancelledError
        if failure == "provider_error":
            return httpx.Response(500, text="private provider error")
        if failure in ("rejected", "reject_unavailable", "reject_finalize"):
            return httpx.Response(
                400,
                json={
                    "error": {
                        "type": "invalid_request_error",
                        "code": "invalid_value",
                        "param": "temperature",
                        "message": "private provider error",
                    }
                },
            )
        if failure == "unclassified_400":
            return httpx.Response(400, json={"error": {"type": "unknown"}})
        if failure == "oversized_400":
            return httpx.Response(400, text="x" * 8193)
        if failure == "malformed_400":
            return httpx.Response(400, text="not json")
        if failure == "error_after_200":
            return httpx.Response(
                200, text='data: {"error": {"code": "invalid_value"}}\n\n'
            )
        frame = json.loads(json.dumps(FRAME))
        if failure == "missing_counter":
            del frame["usage"]["prompt_tokens_details"]["cache_write_tokens"]
        body = "data: " + json.dumps(frame) + "\n\n"
        if failure != "incomplete":
            body += "data: [DONE]\n\n"
        return httpx.Response(200, text=body)

    async def run():
        client = AsyncUnifiedInferenceClient(
            "wrong" if failure == "wrong_key" else TOKEN,
            "https://other.invalid/v1" if failure == "wrong_endpoint" else URL,
        )
        await client.client.aclose()
        client.client = original_client(transport=httpx.MockTransport(aws))

        def bridge_client(**kwargs):
            assert kwargs["trust_env"] is False
            assert kwargs["follow_redirects"] is False
            return original_client(transport=httpx.MockTransport(portal), **kwargs)

        monkeypatch.setattr(httpx, "AsyncClient", bridge_client)
        if failure == "disabled":
            monkeypatch.setenv("MANAGED_BILLING_TRANSPORT_ENABLED", "false")
        identity = (
            InferenceIdentity("owner", IDENTITY.requested_model, "key")
            if failure == "byok"
            else IDENTITY
        )
        kwargs = {"max_completion_tokens": True if failure == "cap" else 32}
        if failure == "override":
            kwargs["max_tokens"] = 1000
        try:
            async with inference_accounting_scope(
                identity, writer=Writer(), sink=lambda *_: None
            ):
                async with aclosing(
                    client.stream_chat_completion(
                        [],
                        "wrong" if failure == "wrong_model" else MODEL,
                        **kwargs,
                    )
                ) as stream:
                    async for frame in stream:
                        if frame.get("_projectdavid_sse_done"):
                            assert events == [
                                "claim",
                                "admit",
                                "aws",
                                "finalize",
                                "settle",
                            ]
                        frames.append(frame)
        finally:
            await client.aclose()

    if failure is None:
        asyncio.run(run())
        assert frames[-1]["_projectdavid_sse_done"] is True
    else:
        with pytest.raises((RuntimeError, asyncio.CancelledError)):
            asyncio.run(run())
        assert not any(frame.get("_projectdavid_sse_done") for frame in frames)
    if failure in {
        "disabled",
        "byok",
        "wrong_model",
        "wrong_endpoint",
        "wrong_key",
        "cap",
        "override",
    }:
        assert events == []
    elif failure == "claim":
        assert events == ["claim"]
    elif failure == "claim_cancel":
        assert events == ["claim", "finalize"]
    elif failure in {
        "admission",
        "receipt_id",
        "receipt_model",
        "receipt_price",
        "receipt_amount",
    }:
        assert events == ["claim", "admit", "finalize"]
    elif failure in {"rejected", "reject_unavailable"}:
        assert events == ["claim", "admit", "aws", "finalize", "reject"]
    elif failure in {
        "finalize",
        "incomplete",
        "missing_counter",
        "provider_error",
        "cancel",
        "reject_finalize",
        "unclassified_400",
        "oversized_400",
        "malformed_400",
        "error_after_200",
    }:
        assert events == ["claim", "admit", "aws", "finalize"]
    else:
        assert events == ["claim", "admit", "aws", "finalize", "settle"]
