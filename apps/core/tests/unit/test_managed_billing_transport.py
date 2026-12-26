"""Synthetic HTTP and durable writer tests; no AWS or live wallet access."""

import asyncio
import json
from contextlib import aclosing

import httpx
import pytest

from src.api.entities_api.clients.call_faults import ProviderFault
from src.api.entities_api.clients.inference_accounting_context import (
    InferenceIdentity,
    inference_accounting_scope,
)
from src.api.entities_api.clients.managed_billing_bridge import ManagedBillingBridge
from src.api.entities_api.clients.unified_async_client import (
    AsyncUnifiedInferenceClient,
    ManagedContextLengthExceeded,
    ManagedRequestRejected,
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
# The endpoint's refusal of an over-long input, as measured (spec 016, research O22).
OVER_LONG = {
    "error": {
        "message": "This model's maximum context length is 262144 tokens. However, you "
        "requested 16 output tokens and your prompt contains at least 262129 input tokens.",
        "type": "invalid_request_error",
        "param": None,
        "code": "validation_error",
    }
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
        "context_length",
        "context_length_param",
        "validation_400",
        "unclassified_400",
        "oversized_400",
        "malformed_400",
        "error_after_200",
        "provider_502",
        "provider_503",
        "provider_504",
        "provider_408",
        "provider_error_unreleased",
        "gpt_oss_cached",
        "gpt_oss20_cached",
        "gpt_oss_cache_write",
        "gpt_oss_invalid_cache",
        "qwen_cached",
        "qwen_stop",
        "stop_unsupported",
        "stop_invalid",
    ],
)
def test_managed_transport_order(configured, monkeypatch, failure):
    model = {
        "gpt_oss_cached": "openai.gpt-oss-120b-1:0",
        "gpt_oss20_cached": "openai.gpt-oss-20b-1:0",
        "gpt_oss_cache_write": "openai.gpt-oss-120b-1:0",
        "gpt_oss_invalid_cache": "openai.gpt-oss-120b-1:0",
        "qwen_cached": "qwen.qwen3-next-80b-a3b",
        "qwen_stop": "qwen.qwen3-next-80b-a3b",
        "stop_invalid": "qwen.qwen3-next-80b-a3b",
    }.get(failure, MODEL)
    expected_identity = InferenceIdentity("owner", f"bedrock/{model}")
    version = VERSION if model == MODEL else "aggregate-v1-" + "b" * 64
    # A settlement that the billing service did not acknowledge leaves the reply its reader's.
    unsettled = failure in ("settle", "settle_id", "settle_amount")
    success = unsettled or failure in (
        None,
        "gpt_oss_cached",
        "gpt_oss20_cached",
        "qwen_stop",
    )
    server_errors = {"provider_error": 500, "provider_error_unreleased": 500}
    server_errors.update(provider_502=502, provider_503=503, provider_504=504)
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
            if success:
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
            assert body["requested_model"] == expected_identity.requested_model
            assert body["upstream_model"] == model
            if failure == "admission":
                return httpx.Response(402, json={"detail": "denied"})
            receipt = {
                "attempt_id": claims[-1],
                "model": expected_identity.requested_model,
                "price_version": version,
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
            if failure in ("reject_unavailable", "provider_error_unreleased"):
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
        assert json.loads(request.content).get("stop") == (
            ["7"] if failure == "qwen_stop" else None
        )
        if failure == "cancel":
            raise asyncio.CancelledError
        if failure in server_errors:
            return httpx.Response(server_errors[failure], text="private provider error")
        if failure == "provider_408":
            return httpx.Response(408, text="private provider error")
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
        if failure == "context_length":
            return httpx.Response(400, json=OVER_LONG)
        if failure == "context_length_param":
            return httpx.Response(
                400, json={"error": {**OVER_LONG["error"], "param": "messages"}}
            )
        if failure == "validation_400":
            return httpx.Response(
                400,
                json={"error": {**OVER_LONG["error"], "message": "private words"}},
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
        if model != MODEL:
            frame["usage"]["prompt_tokens_details"] = {
                "cached_tokens": 0 if failure == "qwen_stop" else 6
            }
            if failure == "gpt_oss_cache_write":
                frame["usage"]["prompt_tokens_details"]["cache_write_tokens"] = 1
            if failure == "gpt_oss_invalid_cache":
                frame["usage"]["prompt_tokens_details"]["cached_tokens"] = 11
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
            InferenceIdentity("owner", expected_identity.requested_model, "key")
            if failure == "byok"
            else expected_identity
        )
        kwargs = {"max_completion_tokens": True if failure == "cap" else 32}
        if failure == "override":
            kwargs["max_tokens"] = 1000
        if failure in ("qwen_stop", "stop_unsupported"):
            kwargs["stop"] = ["7"]
        if failure == "stop_invalid":
            kwargs["stop"] = "7"
        try:
            async with inference_accounting_scope(
                identity, writer=Writer(), sink=lambda *_: None
            ):
                async with aclosing(
                    client.stream_chat_completion(
                        [],
                        "wrong" if failure == "wrong_model" else model,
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

    if success:
        asyncio.run(run())
        assert frames[-1]["_projectdavid_sse_done"] is True
    else:
        with pytest.raises((RuntimeError, asyncio.CancelledError)) as raised:
            asyncio.run(run())
        assert not any(frame.get("_projectdavid_sse_done") for frame in frames)
        kind = {
            "rejected": ManagedRequestRejected,
            "reject_unavailable": ManagedRequestRejected,
            "context_length": ManagedContextLengthExceeded,
            "context_length_param": RuntimeError,
            "validation_400": RuntimeError,
            "unclassified_400": RuntimeError,
            "provider_408": ProviderFault,
            **{name: ProviderFault for name in server_errors},
        }.get(failure)
        if kind is not None:
            assert type(raised.value) is kind
            assert str(raised.value) == "Inference provider unavailable."
    if failure in {
        "disabled",
        "byok",
        "wrong_model",
        "wrong_endpoint",
        "wrong_key",
        "cap",
        "override",
        "stop_unsupported",
        "stop_invalid",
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
    elif failure in {
        "rejected",
        "reject_unavailable",
        "context_length",
        *server_errors,
    }:
        assert events == ["claim", "admit", "aws", "finalize", "reject"]
    elif failure in {
        "finalize",
        "incomplete",
        "missing_counter",
        "provider_408",
        "cancel",
        "reject_finalize",
        "context_length_param",
        "validation_400",
        "unclassified_400",
        "oversized_400",
        "malformed_400",
        "error_after_200",
        "gpt_oss_cache_write",
        "gpt_oss_invalid_cache",
        "qwen_cached",
    }:
        assert events == ["claim", "admit", "aws", "finalize"]
    else:
        assert events == ["claim", "admit", "aws", "finalize", "settle"]


@pytest.mark.parametrize(
    "action,status,expected",
    [
        ("admit", 402, True),
        ("admit", 409, False),
        ("admit", 503, False),
        ("settle", 402, False),
        ("reject", 402, False),
    ],
)
def test_managed_credit_error_is_admission_only(monkeypatch, action, status, expected):
    from src.api.entities_api.utilities.safe_errors import (
        InsufficientManagedCredit,
        public_text,
    )

    original_client = httpx.AsyncClient

    def client(*args, **kwargs):
        return original_client(
            *args,
            **kwargs,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    status, json={"detail": "private detail"}
                )
            ),
        )

    monkeypatch.setattr(httpx, "AsyncClient", client)
    with pytest.raises(RuntimeError) as error:
        asyncio.run(
            ManagedBillingBridge("https://portal.invalid", SECRET)._post(action, {})
        )
    assert isinstance(error.value, InsufficientManagedCredit) is expected
    assert public_text(error.value, "generic") == (
        "Insufficient available credit for this request. Reduce maximum tokens or add credit."
        if expected
        else "generic"
    )


def test_admit_sends_allow_budget_clamp_and_applies_authorized_cap(
    configured, monkeypatch
):
    captured = {}
    original_client = httpx.AsyncClient

    class Writer:
        async def claim(self, identity, meter, logical_request_id):
            return False

        async def finalize(self, identity, meter):
            return False

    def portal(request):
        body = json.loads(request.content)
        if request.url.path.endswith("/admit"):
            captured["admit"] = body
            return httpx.Response(
                200,
                json={
                    "attempt_id": body["attempt_id"],
                    "model": IDENTITY.requested_model,
                    "price_version": VERSION,
                    "reserved_nanos": "5000",
                    "authorized_max_completion_tokens": 17,
                },
            )
        return httpx.Response(
            200,
            json={"attempt_id": body["attempt_id"], "charged_nanos": "200"},
        )

    def aws(request):
        captured["aws"] = json.loads(request.content)
        body = "data: " + json.dumps(FRAME) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, text=body)

    async def run():
        client = AsyncUnifiedInferenceClient(TOKEN, URL)
        await client.client.aclose()
        client.client = original_client(transport=httpx.MockTransport(aws))
        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda **kwargs: original_client(
                transport=httpx.MockTransport(portal), **kwargs
            ),
        )
        try:
            async with inference_accounting_scope(
                IDENTITY, writer=Writer(), sink=lambda *_: None
            ):
                async with aclosing(
                    client.stream_chat_completion([], MODEL, max_completion_tokens=32)
                ) as stream:
                    async for _ in stream:
                        pass
        finally:
            await client.aclose()

    asyncio.run(run())
    assert captured["admit"]["allow_budget_clamp"] is True
    assert captured["admit"]["max_completion_tokens"] == 32
    assert captured["aws"]["max_completion_tokens"] == 17


@pytest.mark.parametrize("authorized", [0, -1, True, 33, "17"])
def test_admit_rejects_invalid_authorized_max_completion_tokens(
    monkeypatch, authorized
):
    original_client = httpx.AsyncClient
    attempt_id = "c" * 32

    def portal(request):
        return httpx.Response(
            200,
            json={
                "attempt_id": attempt_id,
                "model": IDENTITY.requested_model,
                "price_version": VERSION,
                "reserved_nanos": "5000",
                "authorized_max_completion_tokens": authorized,
            },
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original_client(
            transport=httpx.MockTransport(portal), **kwargs
        ),
    )
    with pytest.raises(RuntimeError, match="Managed billing unavailable"):
        asyncio.run(
            ManagedBillingBridge("https://portal.invalid", SECRET).admit(
                IDENTITY, attempt_id, MODEL, 32
            )
        )


def test_estimate_input_token_bound_is_conservative_and_clamped():
    from src.api.entities_api.clients.input_token_bound import (
        ESTIMATED_TOKENS_PER_IMAGE,
        INPUT_TOKEN_TEMPLATE_OVERHEAD,
        estimate_input_token_bound,
    )

    short = estimate_input_token_bound(
        {"messages": [{"role": "user", "content": "hi"}]}, context_window=1_000_000
    )
    assert INPUT_TOKEN_TEMPLATE_OVERHEAD < short < 2_000

    with_tools = estimate_input_token_bound(
        {
            "messages": [{"role": "user", "content": "hi"}],
            "tools": [{"type": "function", "function": {"name": "search"}}],
            "tool_choice": "auto",
            "response_format": {"type": "json_object"},
        },
        context_window=1_000_000,
    )
    assert with_tools > short

    # Image URL base64 payload must count as ESTIMATED_TOKENS_PER_IMAGE, not raw bytes.
    with_image = estimate_input_token_bound(
        {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/png;base64," + "A" * 100_000
                            },
                        }
                    ],
                }
            ]
        },
        context_window=1_000_000,
    )
    assert ESTIMATED_TOKENS_PER_IMAGE < with_image < ESTIMATED_TOKENS_PER_IMAGE + 2_000

    clamped = estimate_input_token_bound(
        {"messages": [{"role": "user", "content": "word " * 20_000}]},
        context_window=5_000,
    )
    assert clamped == 5_000


@pytest.mark.parametrize("bound", [0, -1, True, 1_048_569, "100"])
def test_admit_rejects_invalid_input_token_bound(bound):
    with pytest.raises(RuntimeError, match="Managed billing unavailable"):
        asyncio.run(
            ManagedBillingBridge("https://portal.invalid", SECRET).admit(
                IDENTITY, "d" * 32, MODEL, 32, input_token_bound=bound
            )
        )


def test_stream_sends_dynamic_input_token_bound_on_admit(configured, monkeypatch):
    captured = {}
    original_client = httpx.AsyncClient

    class Writer:
        async def claim(self, identity, meter, logical_request_id):
            return False

        async def finalize(self, identity, meter):
            return False

    def portal(request):
        body = json.loads(request.content)
        if request.url.path.endswith("/admit"):
            captured["admit"] = body
            return httpx.Response(
                200,
                json={
                    "attempt_id": body["attempt_id"],
                    "model": IDENTITY.requested_model,
                    "price_version": VERSION,
                    "reserved_nanos": "5000",
                    "authorized_max_completion_tokens": 32,
                },
            )
        return httpx.Response(
            200,
            json={"attempt_id": body["attempt_id"], "charged_nanos": "200"},
        )

    def aws(request):
        body = "data: " + json.dumps(FRAME) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, text=body)

    async def run():
        client = AsyncUnifiedInferenceClient(TOKEN, URL)
        await client.client.aclose()
        client.client = original_client(transport=httpx.MockTransport(aws))
        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda **kwargs: original_client(
                transport=httpx.MockTransport(portal), **kwargs
            ),
        )
        try:
            async with inference_accounting_scope(
                IDENTITY, writer=Writer(), sink=lambda *_: None
            ):
                async with aclosing(
                    client.stream_chat_completion(
                        [{"role": "user", "content": "hi"}],
                        MODEL,
                        max_completion_tokens=32,
                    )
                ) as stream:
                    async for _ in stream:
                        pass
        finally:
            await client.aclose()

    asyncio.run(run())
    assert 1_024 < captured["admit"]["input_token_bound"] < 5_000
