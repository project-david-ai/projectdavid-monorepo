"""Offline candidate contract; these frames are synthetic, not AWS captures."""

import asyncio
import json
from contextlib import aclosing

import httpx
import pytest

from src.api.entities_api.clients.inference_accounting_context import (
    InferenceIdentity,
    inference_accounting_scope,
)
from src.api.entities_api.clients.inference_usage import (
    ChatCompletionFinalUsageMeter,
    InferenceAttemptMeter,
    InferenceUsage,
)
from src.api.entities_api.clients.inference_usage_persistence import _outcome
from src.api.entities_api.clients.unified_async_client import (
    AsyncUnifiedInferenceClient,
)
from src.api.entities_api.services.inference_usage_service import _validate_outcome


def usage_frame(**overrides):
    return {
        "id": "response-1",
        "object": "chat.completion.chunk",
        "choices": [],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 30,
            "total_tokens": 130,
            "prompt_tokens_details": {"cached_tokens": 20, "cache_write_tokens": 10},
            "completion_tokens_details": {"reasoning_tokens": 12},
        },
        **overrides,
    }


def observe(frames, status="completed", meter_class=ChatCompletionFinalUsageMeter):
    meter = meter_class()
    meter.begin("global.amazon.ergo-1.0")
    for frame in frames:
        meter.observe(frame)
    meter.finish(status)
    outcome = _outcome(meter)
    _validate_outcome(outcome)
    return outcome


def test_final_snapshot_is_not_additive():
    frame = usage_frame()
    outcome = observe([frame, frame])
    assert outcome.usage_is_final is True
    assert outcome.authority == "provider_reported"
    assert outcome.input_tokens == 100
    assert outcome.output_tokens == 30
    assert outcome.total_tokens == 130
    assert outcome.cached_input_tokens == 20
    assert outcome.cache_write_input_tokens == 10
    assert outcome.reasoning_output_tokens == 12


def test_missing_optional_breakdowns_remain_unknown_even_with_final_usage():
    outcome = observe(
        [
            usage_frame(
                usage={"prompt_tokens": 10, "completion_tokens": 0, "total_tokens": 10}
            )
        ]
    )
    assert outcome.usage_is_final is True
    assert outcome.output_tokens == 0
    assert outcome.cached_input_tokens is None
    assert outcome.cache_write_input_tokens is None
    assert outcome.reasoning_output_tokens is None


@pytest.mark.parametrize("status", ["failed", "incomplete", "cancelled", "closed"])
def test_interrupted_stream_is_not_final(status):
    outcome = observe([usage_frame()], status)
    assert outcome.usage_is_final is False
    assert outcome.total_tokens == 130


@pytest.mark.parametrize(
    "frame",
    [
        usage_frame(choices=[{"index": 0, "finish_reason": "stop"}]),
        usage_frame(object="other"),
        usage_frame(id=""),
        usage_frame(id="bad id"),
        usage_frame(usage={"prompt_tokens": 10, "completion_tokens": 2}),
        usage_frame(usage={"prompt_tokens": 10}),
    ],
)
def test_nonfinal_or_unidentified_usage(frame):
    assert observe([frame]).usage_is_final is False


@pytest.mark.parametrize(
    "later",
    [
        {"id": "response-1", "choices": [{"delta": {"content": "late"}}]},
        {"id": "response-1", "usage": {}},
        {"id": "response-1", "usage": {"prompt_tokens": -1}},
        [],
    ],
)
def test_later_frame_invalidates_terminal_candidate(later):
    outcome = observe([usage_frame(), later])
    assert outcome.usage_is_final is False
    assert outcome.total_tokens == 130


def test_invalid_prior_frame_prevents_finality():
    outcome = observe([{"usage": {"prompt_tokens": True}}, usage_frame()])
    assert outcome.invalid_usage_frames == 1
    assert outcome.usage_is_final is False


def test_no_usage_and_conflicting_ids_are_not_final():
    for frames in ([], [usage_frame(), usage_frame(id="other")]):
        outcome = observe(frames)
        assert outcome.authority == "unavailable"
        assert outcome.usage_is_final is None
        assert outcome.input_tokens is None
        assert outcome.cache_write_input_tokens is None


def test_bigint_overflow_quarantines_finality():
    outcome = observe(
        [
            usage_frame(
                usage={
                    "prompt_tokens": 2**63,
                    "completion_tokens": 0,
                    "total_tokens": 2**63,
                }
            )
        ]
    )
    assert outcome.authority == "unavailable"
    assert outcome.usage_is_final is None
    assert outcome.invalid_usage_frames == 1


def test_generic_meter_keeps_unknown_finality():
    outcome = observe([usage_frame()], meter_class=InferenceAttemptMeter)
    assert outcome.usage_is_final is None


@pytest.mark.parametrize("done", [True, False])
def test_transport_finalizes_before_terminal_marker(done):
    events = []

    class Writer:
        async def claim(self, identity, meter, logical_request_id):
            events.append("claim")
            return False

        async def finalize(self, identity, meter):
            events.append(_outcome(meter))
            return False

    def respond(request):
        assert events == ["claim"]
        assert json.loads(request.content)["stream_options"] == {"include_usage": True}
        body = "data: " + json.dumps(usage_frame()) + "\n\n"
        if done:
            body += "data: [DONE]\n\n"
        return httpx.Response(200, text=body)

    async def run():
        # Mock transport only; the actual AWS dispatch guard remains untouched.
        client = AsyncUnifiedInferenceClient("test-key", "https://example.invalid/v1")
        await client.client.aclose()
        client.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        meter = ChatCompletionFinalUsageMeter()
        try:
            async with inference_accounting_scope(
                InferenceIdentity("owner", "hyperbolic/model"),
                sink=lambda *_: None,
                writer=Writer(),
            ):
                async with aclosing(
                    client.stream_chat_completion(
                        [],
                        "global.amazon.ergo-1.0",
                        usage_meter=meter,
                        stream_options={"include_usage": True},
                    )
                ) as stream:
                    assert await anext(stream) == usage_frame()
                    if done:
                        assert await anext(stream) == {
                            "_projectdavid_sse_done": True,
                            "malformed_frame": False,
                        }
                        assert events[1].usage_is_final is True
                    with pytest.raises(StopAsyncIteration):
                        await anext(stream)
            assert len(events) == 2
            assert events[1].usage_is_final is done
            assert meter.usage == InferenceUsage(100, 30, 130, 20, 12, 10)
        finally:
            await client.aclose()

    asyncio.run(run())
