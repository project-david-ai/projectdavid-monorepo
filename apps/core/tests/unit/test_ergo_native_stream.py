"""Bedrock native protocol acceptance; raw Ergo and legacy paths stay separate."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer


def frame(delta, finish=None):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


DONE = {"_projectdavid_sse_done": True}
USAGE = {"choices": [], "usage": {"total_tokens": 10}}


def call(index=0, call_id="provider-1", arguments="{}"):
    return frame(
        {
            "tool_calls": [
                {
                    "index": index,
                    "id": call_id,
                    "function": {"name": "lookup", "arguments": arguments},
                }
            ]
        }
    )


async def source(frames):
    for item in frames:
        yield item


def collect(frames, events, *, native_only=True):
    async def run():
        async for event in DeltaNormalizer.async_iter_deltas(
            source(frames), "run", native_only=native_only
        ):
            events.append(event)

    asyncio.run(run())


def test_native_content_is_never_a_textual_tool_envelope():
    text = '<fc>{"name":"lookup","arguments":{}}</fc><ctrl3>literal<ctrl4>'
    events = []
    collect(
        [
            frame({"reasoning_content": "summary"}),
            frame({"content": text}),
            frame({}, "stop"),
            USAGE,
            DONE,
        ],
        events,
    )
    assert events == [
        {"type": "reasoning", "content": "summary", "run_id": "run"},
        {"type": "content", "content": text, "run_id": "run"},
        # The text is no call; that the reply began one in words is said beside its end.
        {"type": "provider_finish", "reason": "stop", "run_id": "run", "calls": 1},
    ]


def test_native_batch_is_deferred_until_transport_finalization():
    async def run():
        reached_done = False

        async def stream():
            nonlocal reached_done
            yield call(arguments='{"city":')
            yield call(1, "provider-2")
            yield frame(
                {"tool_calls": [{"index": 0, "function": {"arguments": '"東京"}'}}]}
            )
            yield frame({}, "tool_calls")
            yield USAGE
            reached_done = True
            yield DONE

        calls = []
        async for event in DeltaNormalizer.async_iter_deltas(
            stream(), "run", native_only=True
        ):
            if event["type"] == "tool_call":
                assert reached_done
                calls.append(event["content"])
        assert [c["id"] for c in calls] == ["provider-1", "provider-2"]
        assert len(calls) == 2

    asyncio.run(run())


@pytest.mark.parametrize(
    "frames",
    [
        [call(), frame({}, "tool_calls")],
        [call(), frame({}, "length"), DONE],
        [
            call(),
            frame({}, "tool_calls"),
            {"_projectdavid_sse_done": True, "malformed_frame": True},
        ],
        [call(arguments='{"x":'), frame({}, "tool_calls"), DONE],
        [call(arguments='{"x":NaN}'), frame({}, "tool_calls"), DONE],
        [call(arguments='{"x":1,"x":2}'), frame({}, "tool_calls"), DONE],
        [call(arguments="[]"), frame({}, "tool_calls"), DONE],
        [call(call_id=None), frame({}, "tool_calls"), DONE],
        [call(), call(1), frame({}, "tool_calls"), DONE],
        [call(), call(1, "provider-2", "{"), frame({}, "tool_calls"), DONE],
        [call(), frame({}, "stop"), DONE],
        [call(), DONE],
        [frame({}, "tool_calls"), DONE],
        [frame({}, "length"), DONE],
        [frame({"content": "partial"}), frame({}, "stop")],
        [call(), frame({}, "tool_calls"), frame({"content": "extra"}), DONE],
        [call(), frame({}, "tool_calls"), DONE, DONE],
    ],
)
def test_invalid_native_turn_never_publishes_calls(frames):
    events = []
    with pytest.raises(ValueError):
        collect(frames, events)
    assert not any(e["type"] in {"tool_call", "provider_finish"} for e in events)


def test_legacy_textual_tool_parsing_unchanged():
    events = []
    collect(
        [
            frame({"content": '<fc>{"name":"lookup","arguments":{}}</fc>'}),
            frame({}, "stop"),
            DONE,
        ],
        events,
        native_only=False,
    )
    assert [e["content"]["name"] for e in events if e["type"] == "tool_call"] == [
        "lookup"
    ]


def test_shared_mixin_selects_native_protocol():
    from src.api.entities_api.orchestration.mixins.streaming_mixin import StreamingMixin

    async def run():
        worker = SimpleNamespace(
            NATIVE_STREAM_ONLY=True,
            _native_exec=SimpleNamespace(assert_execution_active=AsyncMock()),
        )
        text = '<fc>{"name":"lookup","arguments":{}}</fc>'
        events = [
            event
            async for event in StreamingMixin._provider_deltas(
                worker,
                source([frame({"content": text}), frame({}, "stop"), DONE]),
                "run",
            )
        ]
        assert events == [{"type": "content", "content": text, "run_id": "run"}]
        assert worker._provider_finish_reason == "stop"

    asyncio.run(run())
