"""Commissioning gates: no public routing, no silent image/history loss."""

import asyncio
import base64
import json
from contextlib import aclosing
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from src.api.entities_api.clients import managed_vision as vision
from src.api.entities_api.clients.bedrock_models import (
    MODELS,
    PUBLIC_MODELS,
    is_managed_vision_model,
)

MODEL = "qwen.qwen3-vl-235b-a22b"
UNIFIED = f"bedrock/{MODEL}"
NEXT = "qwen.qwen3-next-80b-a3b"
IRELAND = "https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1"


def image_message():
    buf = BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format="PNG")
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": "Count the objects"},
            {
                "type": "image",
                "image": "data:image/png;base64,"
                + base64.b64encode(buf.getvalue()).decode("ascii"),
            },
        ],
    }


def tool_exchange():
    return [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_a",
                    "type": "function",
                    "function": {"name": "add", "arguments": '{"a":4,"b":3}'},
                },
                {
                    "id": "call_b",
                    "type": "function",
                    "function": {"name": "read", "arguments": "{}"},
                },
            ],
        },
        {"role": "tool", "content": "7", "tool_call_id": "call_a"},
        {"role": "tool", "content": "done", "tool_call_id": "call_b"},
    ]


def test_candidate_capability_is_exact_and_public():
    assert MODELS[MODEL].family == "qwen"
    assert MODELS[MODEL].completion_cap == 2048
    assert MODELS[MODEL].runtime_region == "eu-west-1"
    assert UNIFIED in PUBLIC_MODELS
    assert is_managed_vision_model(UNIFIED)
    assert is_managed_vision_model("bedrock/global.moonshotai.kimi-k3")
    assert is_managed_vision_model("bedrock/global.moonshotai.kimi-k3.1")
    assert {m for m, spec in MODELS.items() if spec.vision} == {
        MODEL,
        "global.moonshotai.kimi-k3",
        "global.moonshotai.kimi-k3.1",
    }
    assert not is_managed_vision_model(MODEL)
    assert not is_managed_vision_model(f"bedrock/{NEXT}")
    assert not is_managed_vision_model(None)


def test_request_keeps_image_and_all_tool_correlations():
    original = image_message()
    exchange = tool_exchange()
    result = vision.prepare_managed_vision_request([original, *exchange])
    assert result[0]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": original["content"][1]["image"]},
    }
    assert result[1:] == exchange
    assert original["content"][1]["type"] == "image"
    # Already-normalized messages remain exactly equivalent on the next turn.
    assert vision.prepare_managed_vision_request(result) == result


def test_budget_accounts_for_image_and_tool_schema(monkeypatch):
    monkeypatch.setattr(vision, "MAX_ESTIMATED_INPUT_TOKENS", 20_000)
    msg = image_message()
    assert vision.prepare_managed_vision_request([msg])
    with pytest.raises(vision.ManagedVisionTooLong):
        vision.prepare_managed_vision_request([msg, msg])
    with pytest.raises(vision.ManagedVisionTooLong):
        vision.prepare_managed_vision_request([msg], [{"description": "x" * 5000}])
    with pytest.raises(vision.ManagedVisionTooLong):
        vision.prepare_managed_vision_request(
            [{"role": "user", "content": "x" * 20_001}]
        )


def test_the_budget_is_the_bytes_of_the_request_and_an_allowance_for_each_image():
    """What a coding Run sums message by message is what the whole request is measured by."""
    exchange = tool_exchange()
    tools = [{"type": "function", "function": {"name": "add", "description": "é"}}]
    whole = [{"role": "system", "content": "x"}, image_message(), *exchange]

    def size(messages):
        body = {"messages": messages, "tools": tools}
        return len(json.dumps(body, ensure_ascii=True, separators=(",", ":")))

    drawn = vision.prepare_managed_vision_request(whole, tools)
    drawn[1]["content"][1] = {"type": "image_url", "image_url": {"url": ""}}
    room = vision.MAX_ESTIMATED_INPUT_TOKENS - 16_384 - size(drawn)
    for text, fits in (
        ("x" * room, True),
        ("x" * (room + 1), False),
        # a character that is not ASCII counts as its escape
        ("x" * (room % 6) + "é" * (room // 6), True),
        ("x" * (room % 6 + 1) + "é" * (room // 6), False),
    ):
        asked = [{"role": "system", "content": "x" + text}, *whole[1:]]
        if fits:
            assert vision.prepare_managed_vision_request(asked, tools)
        else:
            with pytest.raises(vision.ManagedVisionTooLong) as refused:
                vision.prepare_managed_vision_request(asked, tools)
            assert refused.value.public_message == vision.TOO_LONG


def test_budget_does_not_count_base64_as_text(monkeypatch):
    # An uncompressed image is much larger on the wire than its fixed allowance.
    buf = BytesIO()
    Image.new("RGB", (100, 100), "red").save(buf, format="PNG", compress_level=0)
    uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    monkeypatch.setattr(vision, "MAX_ESTIMATED_INPUT_TOKENS", 20_000)
    assert len(uri) > 20_000
    assert vision.prepare_managed_vision_request(
        [{"role": "user", "content": [{"type": "image", "image": uri}]}]
    )


def test_managed_vision_too_long_reports_context_window_exceeded():
    from src.api.entities_api.utilities.safe_errors import terminal_error_code

    err = vision.ManagedVisionTooLong(vision.TOO_LONG)
    assert vision.MAX_ESTIMATED_INPUT_TOKENS == 4_000_000
    assert err.code == "context_window_exceeded"
    assert terminal_error_code(err) == "context_window_exceeded"


def test_large_text_only_kimi_context_above_131k_is_accepted():
    big = [{"role": "user", "content": "x" * 200_000}]
    assert vision.prepare_managed_vision_request(big) == big


def test_the_vision_gate_takes_a_million_token_text_and_stops_at_four_megabytes():
    big = [{"role": "user", "content": "x" * 1_200_000}]
    assert vision.prepare_managed_vision_request(big) == big
    with pytest.raises(vision.ManagedVisionTooLong):
        vision.prepare_managed_vision_request(
            [{"role": "user", "content": "x" * 4_000_000}]
        )


def test_storage_preflight_counts_duplicate_occurrences_and_limits_each_read():
    from src.api.entities_api.services.message_service import MessageService

    db = Mock()
    db.query.return_value.filter.return_value.first.return_value = (1024,)
    refs = [{"type": "image", "file_id": "file_1"}]
    msgs = [SimpleNamespace(role="user", attachments=refs)] * 4
    assert MessageService._vision_attachment_limits(db, msgs, "owner") == {
        "file_1": 1024
    }
    assert db.query.call_count == 1
    from fastapi import HTTPException

    with pytest.raises(HTTPException, match="Too many images"):
        MessageService._vision_attachment_limits(db, msgs + msgs[:1], "owner")


@pytest.mark.parametrize(
    "size,occurrences",
    [(None, 1), (0, 1), (vision.MAX_IMAGE_BYTES + 1, 1), (vision.MAX_IMAGE_BYTES, 3)],
)
def test_storage_preflight_rejects_unavailable_or_over_budget(size, occurrences):
    from fastapi import HTTPException

    from src.api.entities_api.services.message_service import MessageService

    db = Mock()
    db.query.return_value.filter.return_value.first.return_value = (
        None if size is None else (size,)
    )
    refs = [{"type": "image", "file_id": "file_1"}]
    msgs = [SimpleNamespace(role="user", attachments=refs)] * occurrences
    with pytest.raises(HTTPException) as error:
        MessageService._vision_attachment_limits(db, msgs, "owner")
    assert error.value.status_code == 422


def test_context_uses_owner_bound_db_history_without_truncation():
    from src.api.entities_api.orchestration.mixins.context_mixin import ContextMixin

    history = [image_message(), *tool_exchange()]
    worker = SimpleNamespace(
        MANAGED_BEDROCK=True,
        _inference_model=UNIFIED,
        _run_user_id="owner",
        _should_finalize_research_turn=Mock(return_value=False),
        _build_system_message=AsyncMock(
            return_value={"role": "system", "content": "help"}
        ),
        _native_exec=SimpleNamespace(
            get_formatted_messages=AsyncMock(return_value=history)
        ),
        _normalize_roles=ContextMixin._normalize_roles,
        conversation_truncator=Mock(),
        message_cache=Mock(),
    )
    result = asyncio.run(
        ContextMixin._set_up_context_window(worker, "assistant", "thread")
    )
    assert result[1:] == history
    worker._native_exec.get_formatted_messages.assert_awaited_once_with(
        "thread",
        strict_images=True,
        expected_owner_id="owner",
    )
    worker.conversation_truncator.truncate.assert_not_called()
    worker.message_cache.get_history_sync.assert_not_called()
    worker._run_user_id = None
    with pytest.raises(RuntimeError, match="owner unavailable"):
        asyncio.run(ContextMixin._set_up_context_window(worker, "assistant", "thread"))


@pytest.mark.parametrize(
    "model,valid,expected",
    [
        (MODEL, True, "claim barrier"),
        (MODEL, False, "data URI"),
        (NEXT, True, "text input only"),
    ],
)
def test_transport_vision_gate_precedes_claim_and_admission(
    monkeypatch, model, valid, expected
):
    monkeypatch.setenv("MANAGED_BILLING_ROUTING_ENABLED", "true")
    monkeypatch.setenv("MANAGED_QWEN_VL_COMMISSIONING_USER_ID", "owner")
    from src.api.entities_api.clients import unified_async_client as transport

    accounting = SimpleNamespace(
        closed=False,
        identity=SimpleNamespace(
            provider="bedrock",
            provider_key_id=None,
            requested_model=f"bedrock/{model}",
            owner_user_id="owner",
        ),
        durability=SimpleNamespace(failed=False),
        claim=AsyncMock(side_effect=RuntimeError("claim barrier")),
    )
    config = SimpleNamespace(base_url=IRELAND, api_key="synthetic-test-key")
    monkeypatch.setattr(
        transport.BedrockRuntimeConfig, "load", Mock(return_value=config)
    )
    monkeypatch.setattr(
        transport.BedrockRuntimeConfig, "load_for_model", Mock(return_value=config)
    )
    bridge = Mock()
    monkeypatch.setattr(transport, "ManagedBillingBridge", bridge)
    msg = image_message()
    if not valid:
        msg["content"][1]["image"] = "https://example.invalid/image.png"

    async def check():
        client = transport.AsyncUnifiedInferenceClient("synthetic-test-key", IRELAND)
        try:
            async with aclosing(
                client._stream_chat_completion(
                    [msg],
                    model,
                    None,
                    0.1,
                    usage_meter=transport.ChatCompletionFinalUsageMeter(),
                    accounting_scope=accounting,
                    max_completion_tokens=2048,
                )
            ) as stream:
                with pytest.raises((RuntimeError, ValueError), match=expected):
                    await anext(stream)
        finally:
            await client.aclose()

    asyncio.run(check())
    if expected == "claim barrier":
        accounting.claim.assert_awaited_once()
    else:
        accounting.claim.assert_not_awaited()
    bridge.load.return_value.admit.assert_not_called()


def test_candidate_dispatch_uses_existing_qwen_worker():
    from src.api.entities_api.orchestration.handlers import bedrock_handler
    from src.api.entities_api.orchestration.workers.bedrock.bedrock_qwen import (
        BedrockQwenWorker,
    )

    arbiter = Mock()
    arbiter.get_provider_instance.side_effect = lambda cls: cls
    assert (
        bedrock_handler.BedrockHandler(arbiter)._get_specific_handler_instance(UNIFIED)
        is BedrockQwenWorker
    )
    assert BedrockQwenWorker._managed_request_options(None, MODEL, None) == {
        "max_completion_tokens": 2048
    }


def test_authoritative_thread_owner_mismatch_rejects_before_history_query(monkeypatch):
    from unittest.mock import MagicMock

    from fastapi import HTTPException

    from src.api.entities_api.services import message_service

    session = MagicMock()
    db = session.__enter__.return_value
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
        owner_id="another-owner"
    )
    monkeypatch.setattr(message_service, "SessionLocal", Mock(return_value=session))
    service = message_service.MessageService.__new__(message_service.MessageService)
    with pytest.raises(HTTPException) as error:
        service.get_formatted_messages_internal(
            "thread", strict_images=True, expected_owner_id="owner"
        )
    assert error.value.status_code == 404
    assert db.query.call_count == 1


@pytest.mark.parametrize(
    "configured,caller,flag,allowed",
    [
        (None, "owner", "true", False),
        ("", "owner", "true", False),
        (" owner ", "owner", "true", False),
        ("owner", "other", "true", False),
        ("owner", "owner", "false", False),
        ("owner", "owner", "TRUE", False),
        ("owner", "owner", "true", True),
    ],
)
def test_commissioning_owner_policy(monkeypatch, configured, caller, flag, allowed):
    from src.api.entities_api.clients.bedrock_models import (
        permits_qwen_vl_commissioning,
    )

    monkeypatch.setenv("MANAGED_BILLING_ROUTING_ENABLED", flag)
    if configured is None:
        monkeypatch.delenv("MANAGED_QWEN_VL_COMMISSIONING_USER_ID", raising=False)
    else:
        monkeypatch.setenv("MANAGED_QWEN_VL_COMMISSIONING_USER_ID", configured)
    assert permits_qwen_vl_commissioning(UNIFIED, caller) is allowed
    assert not permits_qwen_vl_commissioning(MODEL, caller)
    assert not permits_qwen_vl_commissioning("bedrock/us.amazon.ergo-1.0", caller)


@pytest.mark.parametrize(
    "model,owner,allow_managed,key,reference,expected",
    [
        (UNIFIED, "owner", True, None, None, None),
        (UNIFIED, "other", True, None, None, None),
        (UNIFIED, "owner", False, None, None, 503),
        (UNIFIED, "owner", True, "caller-key", None, 422),
        (UNIFIED, "owner", True, None, "pkey", 422),
        ("bedrock/us.amazon.ergo-1.0", "owner", True, None, None, 503),
        (f"bedrock/{NEXT}", "other", True, None, None, None),
    ],
)
def test_commissioning_router(
    monkeypatch, model, owner, allow_managed, key, reference, expected
):
    import importlib

    from fastapi import HTTPException

    router = importlib.import_module("src.api.entities_api.routers.inference_router")
    monkeypatch.setenv("MANAGED_BILLING_ROUTING_ENABLED", "true")
    monkeypatch.setenv("MANAGED_QWEN_VL_COMMISSIONING_USER_ID", "owner")
    bridge = Mock()
    monkeypatch.setattr(router, "ManagedBillingBridge", bridge)
    monkeypatch.setattr(router, "BedrockRuntimeConfig", Mock())

    def resolve():
        return asyncio.run(
            router._resolve_provider_api_key(
                model=model,
                user_id=owner,
                provider_key_id=reference,
                raw_api_key=key,
                allow_managed=allow_managed,
            )
        )

    if expected is None:
        assert resolve() is None
        bridge.load.assert_called_once_with()
    else:
        with pytest.raises(HTTPException) as error:
            resolve()
        assert error.value.status_code == expected
        bridge.load.assert_not_called()


@pytest.mark.parametrize(
    "configured,caller,flag",
    [
        (None, "owner", "true"),
        ("owner", "other", "true"),
        ("owner", "owner", "false"),
    ],
)
def test_private_vision_transport_denies_before_bridge(
    monkeypatch, configured, caller, flag
):
    from dataclasses import replace

    from src.api.entities_api.clients import unified_async_client as transport

    # Exercise the private-vision guard with a private candidate spec even though
    # qwen.qwen3-vl-235b-a22b itself is now public.
    monkeypatch.setattr(
        transport, "MODELS", {MODEL: replace(MODELS[MODEL], public=False)}
    )
    monkeypatch.setenv("MANAGED_BILLING_ROUTING_ENABLED", flag)
    if configured is None:
        monkeypatch.delenv("MANAGED_QWEN_VL_COMMISSIONING_USER_ID", raising=False)
    else:
        monkeypatch.setenv("MANAGED_QWEN_VL_COMMISSIONING_USER_ID", configured)
    accounting = SimpleNamespace(
        closed=False,
        identity=SimpleNamespace(
            provider="bedrock",
            provider_key_id=None,
            requested_model=UNIFIED,
            owner_user_id=caller,
        ),
        durability=SimpleNamespace(failed=False),
        claim=AsyncMock(),
    )
    bridge = Mock()
    monkeypatch.setattr(transport, "ManagedBillingBridge", bridge)

    async def check():
        client = transport.AsyncUnifiedInferenceClient("synthetic-test-key", IRELAND)
        try:
            async with aclosing(
                client._stream_chat_completion(
                    [image_message()],
                    MODEL,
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
    bridge.load.assert_not_called()
    accounting.claim.assert_not_awaited()
