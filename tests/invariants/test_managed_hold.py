"""A managed call buys nothing that its hold does not cover (INV-INF-26).

The billing service holds an owner's credit before Core sends a call: for the input that Core states
and for a completion budget. These proofs run the real managed transport, with stand-ins for the
provider and for the billing service, and set the request that was sent beside what was asked to be
held.
"""

from __future__ import annotations

import asyncio
import base64
import json
import random
import sys
from contextlib import aclosing
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from src.api.entities_api.clients import bedrock_models
from src.api.entities_api.clients.bedrock_runtime_config import BedrockRuntimeConfig
from src.api.entities_api.clients.inference_accounting_context import (
    InferenceIdentity,
    inference_accounting_scope,
)
from src.api.entities_api.clients.managed_billing_bridge import ManagedBillingBridge
from src.api.entities_api.clients.unified_async_client import (
    AsyncUnifiedInferenceClient,
)

MODELS = sorted(name for name, spec in bedrock_models.MODELS.items() if spec.public)
ASKED = 1_000  # the completion budget that the caller asks for
#: What an image can count, and the least that is allowed for what a provider adds around a
#: request: its template's marks and its own instructions, such as how to call a tool.
PER_IMAGE = 16_384
AROUND = 512
VERSIONS = {
    "ergo": "ergo-v1-",
    "gpt_oss": "aggregate-v1-",
    "kimi": "kimi-v1-",
    "qwen": "aggregate-v1-",
}


class _Ledger:
    async def claim(self, identity, meter, logical_request_id):
        return False

    async def finalize(self, identity, meter):
        return False


@pytest.fixture
def managed(monkeypatch, tmp_path):
    """The managed path switched on: the real transport and billing client; the provider's endpoint
    and the billing service are doubles that keep what they were sent."""
    token = tmp_path / "bedrock.token"
    token.write_text("bedrock-test-token")
    secret = tmp_path / "bridge.secret"
    secret.write_text("a" * 64)
    for name, value in {
        "BEDROCK_ENABLED": "true",
        "BEDROCK_BASE_URL": "https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1",
        "BEDROCK_API_KEY_FILE": str(token),
        "MANAGED_BILLING_TRANSPORT_ENABLED": "true",
        "MANAGED_BILLING_BRIDGE_URL": "https://billing.example.invalid",
        "MANAGED_BILLING_BRIDGE_SECRET_FILE": str(secret),
    }.items():
        monkeypatch.setenv(name, value)
    double = SimpleNamespace(admitted=[], sent=[], authorizes=None)

    async def post(self, action, body):
        if action != "admit":
            return {"attempt_id": body["attempt_id"], "charged_nanos": "1"}
        double.admitted.append(body)
        family = bedrock_models.MODELS[body["upstream_model"]].family
        receipt = {
            "attempt_id": body["attempt_id"],
            "model": body["requested_model"],
            "price_version": VERSIONS[family] + "b" * 64,
            "reserved_nanos": "1000000",
        }
        if double.authorizes is not None:
            receipt["authorized_max_completion_tokens"] = double.authorizes
        return receipt

    monkeypatch.setattr(ManagedBillingBridge, "_post", post)
    return double


@pytest.fixture
def a_tokenizer_at_hand(monkeypatch):
    """A tokenizer that the process can load, as a container image may carry one, and that counts
    far fewer tokens than the request has bytes. Nothing but the model's own tokenizer says what the
    provider will count, so no other may lower what is held."""
    import tokenizers
    import transformers

    def count(text, *args, **kwargs):
        return SimpleNamespace(ids=[0] * (len(text) // 20))

    short = SimpleNamespace(encode=count)

    class Loader:
        @staticmethod
        def from_pretrained(*args, **kwargs):
            return SimpleNamespace(backend_tokenizer=short, encode=short.encode)

        from_file = from_str = from_pretrained

    def forget():
        for name, module in list(sys.modules.items()):
            if name.startswith("src.api.entities_api.clients."):
                for value in list(vars(module).values()):
                    if callable(getattr(value, "cache_clear", None)):
                        value.cache_clear()

    monkeypatch.setattr(transformers, "AutoTokenizer", Loader)
    monkeypatch.setattr(tokenizers, "Tokenizer", Loader)
    forget()
    yield
    forget()


def _provider(double):
    usage = {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}
    usage["prompt_tokens_details"] = {"cached_tokens": 0, "cache_write_tokens": 0}
    usage["completion_tokens_details"] = {"reasoning_tokens": 0}
    frame = {
        "id": "response-1",
        "object": "chat.completion.chunk",
        "choices": [],
        "usage": usage,
    }

    def handler(request):
        double.sent.append(json.loads(request.content))
        return httpx.Response(
            200, text=f"data: {json.dumps(frame)}\n\ndata: [DONE]\n\n"
        )

    return httpx.MockTransport(handler)


def _call(double, model, messages, tools=None, **options):
    """One managed call through the real transport."""

    async def run():
        config = BedrockRuntimeConfig.load_for_model(model)
        client = AsyncUnifiedInferenceClient(config.api_key, config.base_url)
        await client.client.aclose()
        client.client = httpx.AsyncClient(transport=_provider(double))
        identity = InferenceIdentity("owner", f"bedrock/{model}")
        try:
            async with inference_accounting_scope(
                identity, writer=_Ledger(), sink=lambda *_: None
            ):
                options.setdefault("max_completion_tokens", ASKED)
                stream = client.stream_chat_completion(
                    messages, model, tools, **options
                )
                async with aclosing(stream) as frames:
                    async for _ in frames:
                        pass
        finally:
            await client.aclose()

    asyncio.run(run())


def _could_count(sent) -> int:
    """The most that a request as it was sent can count: a token is at least a byte of its text,
    and each image and the provider's own additions have a fixed allowance."""
    images = 0
    messages = []
    for message in sent["messages"]:
        content = message.get("content")
        if isinstance(content, list):
            blocks = []
            for block in content:
                if block.get("type") == "image_url":
                    images += 1
                    block = {"type": "image_url", "image_url": {"url": ""}}
                blocks.append(block)
            message = {**message, "content": blocks}
        messages.append(message)
    text = json.dumps(
        {"messages": messages, "tools": sent.get("tools", [])},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return len(text.encode("utf-8")) + images * PER_IMAGE + AROUND


def _user(text):
    return [{"role": "user", "content": text}]


def _numbers():
    # Some tokenizers count every digit, others several at once: an estimate by one of the second
    # kind is half of what a model of the first kind counts.
    draw = random.Random(7)
    return _user(" ".join(str(draw.randrange(10**8)) for _ in range(2_000))), None


def _chinese():
    # Three bytes a character: an estimate that counts characters is a third of the bytes.
    draw = random.Random(7)
    return (
        _user(
            "".join(draw.choice("的一是在不了有和人这中大为上") for _ in range(4_000))
        ),
        None,
    )


def _tools():
    parameters = {
        "type": "object",
        "properties": {
            f"field_{index}": {
                "type": "string",
                "description": "What the field holds. " * 8,
            }
            for index in range(12)
        },
    }
    tools = [
        {
            "type": "function",
            "function": {
                "name": f"tool_{index}",
                "description": "Does one thing with what it is given. " * 10,
                "parameters": parameters,
            },
        }
        for index in range(16)
    ]
    return _user("Which tool fits?"), tools


def _turns():
    call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "read", "arguments": json.dumps({"path": "a/b.py"})},
    }
    messages = [{"role": "system", "content": "You read files."}, *_user("Read a/b.py")]
    messages += [{"role": "assistant", "content": "", "tool_calls": [call]}]
    messages += [{"role": "tool", "tool_call_id": "call_1", "content": "x = 1\n" * 500}]
    return messages, None


@pytest.mark.invariant("INV-INF-26")
@pytest.mark.usefixtures("a_tokenizer_at_hand")
@pytest.mark.parametrize("request_of", [_numbers, _chinese, _tools, _turns])
@pytest.mark.parametrize("model", MODELS)
def test_the_input_held_for_is_no_less_than_the_request_sent_can_count(
    managed, model, request_of
):
    messages, tools = request_of()

    _call(managed, model, messages, tools)

    (admitted,), (sent,) = managed.admitted, managed.sent
    window = bedrock_models.MODELS[model].context_window
    assert admitted["input_token_bound"] >= min(window, _could_count(sent))


@pytest.mark.invariant("INV-INF-26")
@pytest.mark.usefixtures("a_tokenizer_at_hand")
@pytest.mark.parametrize(
    "model", [name for name in MODELS if bedrock_models.MODELS[name].vision]
)
def test_every_image_is_held_for(managed, model):
    from PIL import Image

    drawn = BytesIO()
    Image.new("RGB", (64, 64), (9, 90, 180)).save(drawn, format="PNG")
    uri = "data:image/png;base64," + base64.b64encode(drawn.getvalue()).decode()
    image = {"type": "image_url", "image_url": {"url": uri}}

    _call(managed, model, _user([{"type": "text", "text": "Compare."}, *[image] * 3]))

    (admitted,), (sent,) = managed.admitted, managed.sent
    window = bedrock_models.MODELS[model].context_window
    assert admitted["input_token_bound"] >= min(window, _could_count(sent))


@pytest.mark.invariant("INV-INF-26")
@pytest.mark.usefixtures("a_tokenizer_at_hand")
@pytest.mark.parametrize(
    "model", [name for name in MODELS if not bedrock_models.MODELS[name].vision]
)
def test_a_request_longer_than_the_window_is_held_for_the_whole_window(managed, model):
    """The provider refuses more input than its window, so the window is the most that it can count;
    the stated figure must not fall below it."""
    window = bedrock_models.MODELS[model].context_window

    _call(managed, model, _user("x" * (window + 1)))

    assert managed.admitted[0]["input_token_bound"] == window


@pytest.mark.invariant("INV-INF-26")
@pytest.mark.parametrize("authorizes", [None, 17])
@pytest.mark.parametrize("model", MODELS)
def test_the_completion_budget_sent_is_the_one_held_for(managed, model, authorizes):
    managed.authorizes = authorizes

    _call(managed, model, _user("hello"))

    assert managed.admitted[0]["max_completion_tokens"] == ASKED
    assert managed.sent[0]["max_completion_tokens"] == (authorizes or ASKED)


@pytest.mark.invariant("INV-INF-26")
@pytest.mark.parametrize(
    "option",
    [
        {"n": 2},
        {"service_tier": "priority"},
        {"prompt_cache_options": {"mode": "explicit", "ttl": "1h"}},
    ],
    ids=["two replies", "a dearer tier", "a longer cache"],
)
def test_nothing_is_sent_that_the_hold_does_not_price(managed, option):
    model = "global.moonshotai.kimi-k3.1"

    with pytest.raises(RuntimeError):
        _call(managed, model, _user("hello"), **option)

    assert managed.admitted == [] and managed.sent == []



@pytest.mark.invariant("INV-RUN-14")
def test_the_managed_transport_sends_only_sampling_that_its_model_takes(managed):
    qwen = "qwen.qwen3-next-80b-a3b"
    refused = [
        ("global.moonshotai.kimi-k3.1", {"temperature": 0.2}),
        ("global.amazon.ergo-1.0", {"top_p": 0.5}),
        (qwen, {"temperature": 1.5}),
        (qwen, {"seed": 1}),
    ]
    for model, sampling in refused:
        with pytest.raises(RuntimeError):
            _call(managed, model, _user("hello"), sampling=sampling)
    assert managed.sent == [] and managed.admitted == []

    # a caller's ``temperature`` still reaches no managed model; a Run's sampling does
    _call(managed, qwen, _user("hello"), temperature=0.9)
    _call(managed, qwen, _user("hello"), sampling={"temperature": 0.2, "top_p": 0.5})

    assert "temperature" not in managed.sent[0]
    assert (managed.sent[1]["temperature"], managed.sent[1]["top_p"]) == (0.2, 0.5)
    assert "sampling" not in managed.sent[1]
