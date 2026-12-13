"""Ergo raw grammar and structured SSE regression tests for both engines."""

import asyncio
import json
import os

import pytest

from src.api.entities_api.clients import delta_normalizer as module
from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer


@pytest.fixture(params=["python", "rust"])
def engine(request, monkeypatch):
    rust = request.param == "rust"
    if rust and not module._RS_AVAILABLE:
        if os.environ.get("PD_REQUIRE_RUST_PARITY") == "1":
            pytest.fail("Compiled Rust accelerator is required for parity acceptance")
        pytest.skip("Rust accelerator not installed")
    if rust:
        assert callable(
            getattr(module._RS, "process_ergo_buffer", None)
        ), "Installed Rust accelerator does not contain the Ergo parser"
    monkeypatch.setattr(module, "_RS_AVAILABLE", rust)
    return request.param


def collect(parts, *, native=False, starts_in_reasoning=True):
    async def source():
        for part in parts:
            yield part

    async def run():
        if native:
            stream = DeltaNormalizer.async_iter_deltas(
                source(), "run", strict_native_tool_calls=True
            )
        else:
            stream = DeltaNormalizer.async_iter_ergo_raw(
                source(), "run", starts_in_reasoning=starts_in_reasoning
            )
        return [event async for event in stream]

    return asyncio.run(run())


def semantic(events):
    """Adjacent content/reasoning chunks may have different boundaries."""
    out = []
    for event in events:
        assert event["run_id"] == "run"
        kind = event["type"]
        value = event.get("content", event.get("reason"))
        if kind in {"content", "reasoning"} and out and out[-1][0] == kind:
            out[-1] = (kind, out[-1][1] + value)
        else:
            out.append((kind, value))
    return out


ARGS = {"nested": {"city": "東京"}, "quote": 'a"b\\c', "literal": "<ctrl4>"}
CALL = json.dumps({"name": "lookup", "arguments": ARGS}, ensure_ascii=False)
CALL2 = '{"name":"finish","arguments":{}}'
RAW = (
    "<ctrl0><ctrl1>reason α<ctrl2>visible β<ctrl1>again<ctrl2>"
    + "<ctrl3>"
    + CALL
    + "<ctrl4><ctrl3>"
    + CALL2
    + "<ctrl4><ctrl100>"
)
EXPECTED = [
    ("reasoning", "reason α"),
    ("content", "visible β"),
    ("reasoning", "again"),
    ("call_arguments", CALL),
    ("call_arguments", CALL2),
    ("tool_call", {"name": "lookup", "arguments": json.dumps(ARGS)}),
    ("tool_call", {"name": "finish", "arguments": "{}"}),
    ("provider_finish", "tool_calls"),
]


def test_raw_every_split_and_character_fragmentation(engine):
    assert semantic(collect([RAW])) == EXPECTED
    for index in range(len(RAW) + 1):
        assert semantic(collect([RAW[:index], RAW[index:]])) == EXPECTED
    assert semantic(collect(list(RAW))) == EXPECTED


@pytest.mark.parametrize(
    "parts,initial,expected",
    [
        (
            ["reason<ctrl2>OK<ctrl100>"],
            True,
            [("reasoning", "reason"), ("content", "OK"), ("provider_finish", "stop")],
        ),
        (
            ["<ctrl2>OK<ctrl100>"],
            True,
            [("content", "OK"), ("provider_finish", "stop")],
        ),
        (
            ["OK<ctrl100>", "\n"],
            False,
            [("content", "OK"), ("provider_finish", "stop")],
        ),
        (
            ['```json\n{"name":"example"}\n```<ctrl100>'],
            False,
            [
                ("content", '```json\n{"name":"example"}\n```'),
                ("provider_finish", "stop"),
            ],
        ),
    ],
)
def test_raw_initial_state_and_literal_content(engine, parts, initial, expected):
    assert semantic(collect(parts, starts_in_reasoning=initial)) == expected


@pytest.mark.parametrize(
    "text",
    [
        "reason<ctrl2>missing end",
        "reason<ctrl2>text<ctrl10",
        "reason<ctrl2><ctrl3>" + CALL,
        "reason<ctrl2><ctrl3>" + CALL + "<ctrl4>",
        "reason<ctrl2><ctrl3>" + CALL + "<ctrl4><ctrl3>{",
        'reason<ctrl2><ctrl3>garbage {"name":"f","arguments":{}}<ctrl4><ctrl100>',
        'reason<ctrl2><ctrl3>{"name":"f","arguments":[]}<ctrl4><ctrl100>',
        'reason<ctrl2><ctrl3>{"name":"f","arguments":{"x":NaN}}<ctrl4><ctrl100>',
        'reason<ctrl2><ctrl3>{"name":"f","name":"g","arguments":{}}<ctrl4><ctrl100>',
        "reason<ctrl2><ctrl3><ctrl100>",
        "reason<ctrl2><ctrl4><ctrl100>",
        "reason<ctrl2>OK<ctrl100>extra",
    ],
)
def test_raw_rejects_malformed_turn_without_executable_calls(engine, text):
    events = []

    async def source():
        for char in text:
            yield char

    async def run():
        async for event in DeltaNormalizer.async_iter_ergo_raw(source(), "run"):
            events.append(event)

    with pytest.raises(ValueError):
        asyncio.run(run())
    assert not any(e["type"] in {"tool_call", "provider_finish"} for e in events)


def frame(delta, finish=None):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def test_structured_ergo_does_not_reinterpret_raw_controls(engine):
    text = "literal <ctrl3>" + CALL + "<ctrl4> <ctrl100>"
    events = collect(
        [
            frame({"reasoning_content": "summary"}),
            frame({"content": text}),
            frame({}, "stop"),
            {"choices": [], "usage": {"total_tokens": 123}},
            {"_projectdavid_sse_done": True},
        ],
        native=True,
    )
    assert semantic(events) == [
        ("reasoning", "summary"),
        ("content", text),
        ("provider_finish", "stop"),
    ]


def test_structured_native_tool_ids_and_fragmented_arguments(engine):
    events = collect(
        [
            frame(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "function": {"name": "lookup", "arguments": '{"city":'},
                        }
                    ]
                }
            ),
            frame(
                {
                    "tool_calls": [
                        {
                            "index": 1,
                            "id": "call_2",
                            "function": {"name": "finish", "arguments": "{}"},
                        }
                    ]
                }
            ),
            frame({"tool_calls": [{"index": 0, "function": {"arguments": '"東京"}'}}]}),
            frame({}, "tool_calls"),
            {"choices": [], "usage": {"total_tokens": 123}},
            {"_projectdavid_sse_done": True},
        ],
        native=True,
    )
    calls = [e["content"] for e in events if e["type"] == "tool_call"]
    assert calls == [
        {"name": "lookup", "arguments": '{"city":"東京"}', "id": "call_1"},
        {"name": "finish", "arguments": "{}", "id": "call_2"},
    ]
    assert events[-1]["reason"] == "tool_calls"


def test_structured_truncated_native_call_rejected(engine):
    with pytest.raises(ValueError, match="without tool_calls finish"):
        collect(
            [
                frame(
                    {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "function": {"name": "lookup", "arguments": '{"city":'},
                            }
                        ]
                    }
                ),
                frame({}, "length"),
                {"_projectdavid_sse_done": True},
            ],
            native=True,
        )


@pytest.mark.parametrize(
    "finish,malformed,expected",
    [
        ("length", False, "length"),
        ("stop", True, "malformed_sse"),
        (None, False, "stop"),
    ],
)
def test_structured_finish_semantics(engine, finish, malformed, expected):
    events = collect(
        [
            frame({"content": "OK"}),
            frame({}, finish),
            {"_projectdavid_sse_done": True, "malformed_frame": malformed},
        ],
        native=True,
    )
    assert events[-1]["reason"] == expected
