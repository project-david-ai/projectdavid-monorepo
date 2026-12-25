import asyncio
from types import SimpleNamespace

import pytest

from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer

RUN = "run_reasoning_test"


def frame(delta, finish=None):
    return {"choices": [{"delta": delta, "finish_reason": finish}]}


def collect(frames, native=False):
    async def source():
        for item in frames:
            yield item

    async def consume():
        return [
            event
            async for event in DeltaNormalizer.async_iter_deltas(
                source(), RUN, native_only=native
            )
        ]

    return asyncio.run(consume())


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("field", ["reasoning", "reasoning_content", "thinking"])
def test_reasoning_alias_stream(field, native):
    events = collect(
        [
            frame(
                {
                    "role": "assistant",
                    "content": "",
                    field: "First ",
                    "reasoning_details": [{"text": "must not duplicate"}],
                }
            ),
            frame({"content": "", field: "second"}),
            frame({"content": "Answer"}),
            frame({"content": "", field: None}, "stop"),
            {"_projectdavid_sse_done": True},
        ],
        native,
    )
    assert events == [
        {"type": "reasoning", "content": "First ", "run_id": RUN},
        {"type": "reasoning", "content": "second", "run_id": RUN},
        {"type": "content", "content": "Answer", "run_id": RUN},
        {"type": "provider_finish", "reason": "stop", "run_id": RUN},
    ]


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize(
    "delta,expected",
    [
        (
            {
                "reasoning_content": "primary",
                "thinking": "duplicate",
                "reasoning": "duplicate",
            },
            "primary",
        ),
        (
            {"reasoning_content": "", "thinking": "legacy", "reasoning": "duplicate"},
            "legacy",
        ),
        (
            {"reasoning_content": None, "thinking": "", "reasoning": "fallback"},
            "fallback",
        ),
        ({"reasoning": "", "reasoning_details": [{"text": "ignore"}]}, None),
        ({"reasoning": None}, None),
        ({"content": ""}, None),
    ],
)
def test_precedence_and_empty_alias(delta, expected, native):
    events = collect(
        [
            frame(delta),
            frame({"content": "Answer"}, "stop"),
            {"_projectdavid_sse_done": True},
        ],
        native,
    )
    assert [e["content"] for e in events if e["type"] == "reasoning"] == (
        [expected] if expected is not None else []
    )
    assert [e["content"] for e in events if e["type"] == "content"] == ["Answer"]


def test_object_alias():
    events = collect(
        [
            SimpleNamespace(
                message=SimpleNamespace(reasoning="object delta", content="Answer"),
                done=True,
                done_reason="stop",
            )
        ]
    )
    assert [(e["type"], e.get("content")) for e in events] == [
        ("reasoning", "object delta"),
        ("content", "Answer"),
        ("provider_finish", None),
    ]


@pytest.mark.parametrize("invalid", [[], {}, 0, True, ["text"]])
def test_native_rejects_non_string_alias(invalid):
    with pytest.raises(ValueError, match="Invalid native inference delta"):
        collect(
            [
                frame({"reasoning": invalid}),
                frame({}, "stop"),
                {"_projectdavid_sse_done": True},
            ],
            True,
        )


@pytest.mark.parametrize("native", [False, True])
def test_reasoning_and_tool_call(native):
    call = {
        "index": 0,
        "id": "call_test",
        "type": "function",
        "function": {"name": "lookup", "arguments": "{}"},
    }
    events = collect(
        [
            frame({"reasoning": "Need lookup", "tool_calls": [call]}),
            frame({}, "tool_calls"),
            {"_projectdavid_sse_done": True},
        ],
        native,
    )
    assert events[0] == {"type": "reasoning", "content": "Need lookup", "run_id": RUN}
    calls = [e["content"] for e in events if e["type"] == "tool_call"]
    assert len(calls) == 1
    assert calls[0]["name"] == "lookup"
    assert calls[0]["arguments"] == "{}"
    if native:
        assert calls[0]["id"] == "call_test"
    assert events[-1] == {
        "type": "provider_finish",
        "reason": "tool_calls",
        "run_id": RUN,
        **({} if native else {"calls": 1}),
    }


@pytest.mark.parametrize("invalid", [[], {}, 0, True, ["text"]])
def test_ordinary_ignores_non_string_alias(invalid):
    events = collect(
        [frame({"reasoning": invalid}), frame({"content": "Answer"}, "stop")]
    )
    assert [e["type"] for e in events] == ["content", "provider_finish"]


@pytest.mark.parametrize("native", [False, True])
def test_reasoning_emitted_before_next_provider_frame(native):
    async def scenario():
        async def source():
            yield frame({"reasoning": "First"})
            raise AssertionError(
                "Normalizer requested another frame before emitting reasoning"
            )

        stream = DeltaNormalizer.async_iter_deltas(source(), RUN, native_only=native)
        try:
            assert await anext(stream) == {
                "type": "reasoning",
                "content": "First",
                "run_id": RUN,
            }
        finally:
            await stream.aclose()

    asyncio.run(scenario())
