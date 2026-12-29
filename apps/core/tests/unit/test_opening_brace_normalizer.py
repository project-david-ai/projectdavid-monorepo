"""A reply that opens with a brace is the reply, unless it is a tool call written bare."""

import asyncio
import json

import pytest

from src.api.entities_api.clients import delta_normalizer as normalizer


@pytest.fixture(params=[False, True], ids=["python", "rust"])
def parser(request, monkeypatch):
    if request.param and not normalizer._RS_AVAILABLE:
        pytest.skip("Rust accelerator unavailable")
    monkeypatch.setattr(normalizer, "_RS_AVAILABLE", request.param)
    return normalizer.DeltaNormalizer


def normalize(parser, deltas, finish="stop", read=None):
    """The events of a stream of ``deltas``; ``read`` notes how many had come at each of them."""
    came = [0]

    async def raw():
        for delta in deltas:
            came[0] += 1
            yield {"choices": [{"delta": delta}]}
        yield {"choices": [{"delta": {}, "finish_reason": finish}]}
        yield {"_projectdavid_sse_done": True}

    async def collect():
        events = []
        async for event in parser.async_iter_deltas(raw(), "test-run"):
            events.append(event)
            if read is not None:
                read.append((came[0], event))
        return events

    return asyncio.run(collect())


def texts(parts):
    return [{"content": part} for part in parts]


def partitions(text):
    """``text`` whole, sign by sign, and in every two pieces."""
    return [[text], list(text)] + [[text[:i], text[i:]] for i in range(1, len(text))]


def joined(events, kind):
    return "".join(e["content"] for e in events if e["type"] == kind)


REPLIES = [
    '{"city": "Paris", "population": 2102650}',
    '{\n  "name": "Alice",\n  "age": 30\n}',
    '{"text": "a brace } in a string, and a \\" mark {"}',
    '{"arguments": ["for", "against"]}',
    '{"name": "", "arguments": {}}',
    "{}",
    '{"a": 1}\n\nThat is the object you asked for.',
    '{"a": 1} {"b": 2}',
    "{name}, your report is ready.",
    "{{ user }} is a placeholder.",
    "{\n    total += 1;\n}",
    "{ is how a block begins.",
    '{"note": "never closed',
    '\n{"a": 1}',
]


@pytest.mark.parametrize("text", REPLIES)
def test_a_reply_that_opens_with_a_brace_reaches_its_reader_as_written(parser, text):
    for parts in partitions(text):
        events = normalize(parser, texts(parts))
        assert joined(events, "content") == text, parts
        assert not [
            e for e in events if e["type"] in {"call_arguments", "tool_call"}
        ], parts
        assert events[-1]["reason"] == "stop"
        assert "calls" not in events[-1]


@pytest.mark.parametrize(
    "text",
    [
        '{"name": "Alice", "arguments": 2}',
        '{"tool_call": {"name": "lookup", "arguments": {}}}',
    ],
)
def test_an_object_that_is_no_call_but_reads_like_one_is_shown_and_counted(
    parser, text
):
    """The words reach the reader, and a coding Run still hears of a call that nobody read."""
    events = normalize(parser, texts(list(text)))
    assert joined(events, "content") == text
    assert not joined(events, "call_arguments")
    assert events[-1]["calls"] == 1


@pytest.mark.parametrize(
    "before",
    [
        [{"reasoning_content": "They want JSON."}],
        texts(["<think>They want JSON.</think>"]),
        texts(["<|channel|>final<|message|>"]),
    ],
    ids=["reasoning-field", "think-tags", "harmony-final"],
)
def test_an_object_behind_the_models_reasoning_is_the_reply(parser, before):
    text = '{"verdict": "yes"}'
    events = normalize(parser, before + texts(list(text)))
    assert joined(events, "content") == text
    assert not joined(events, "call_arguments")


@pytest.mark.parametrize(
    "call",
    [
        '{"name": "lookup", "arguments": {"q": "a } b"}}',
        '{"arguments": {}, "name": "finish"}',
        '{"name": "lookup", "arguments": "{\\"q\\": 1}"}',
        '{"name": "lookup", "arguments": {"q": 1,},}',
        "{\u201cname\u201d: \u201clookup\u201d, \u201carguments\u201d: {}}",
        # meant as calls, and no reader can read them: they are not the reply all the same
        '{"name": "terminal", "arguments": {"command": "a\nb"}}',
        '{"name": "lookup", "arguments": {"q": ',
    ],
    ids=[
        "plain",
        "keys-turned",
        "string",
        "trailing-commas",
        "curly",
        "unreadable",
        "open",
    ],
)
def test_a_call_written_bare_is_still_taken_for_a_call(parser, call):
    for parts in partitions(call):
        events = normalize(parser, texts(parts))
        assert joined(events, "call_arguments") == call, parts
        assert not joined(events, "content"), parts


def test_a_call_behind_an_object_is_still_taken_for_a_call(parser):
    thought, call = '{"thought": "look it up"}', '{"name": "lookup", "arguments": {}}'
    for between in ("", "\n"):
        events = normalize(parser, texts(list(thought + between + call)))
        assert joined(events, "content") == thought + between
        assert joined(events, "call_arguments") == call


def test_an_object_behind_a_call_is_left_as_it_was(parser):
    call = '{"name": "lookup", "arguments": {}}'
    events = normalize(parser, texts(list(call + " Done.")))
    assert joined(events, "call_arguments") == call
    assert joined(events, "content") == " Done."


def test_a_long_answer_in_json_is_not_held_until_it_is_whole(parser):
    text = json.dumps(
        {"rows": [{"id": i, "title": "row {%d}" % i} for i in range(400)]}
    )
    parts = [text[i : i + 7] for i in range(0, len(text), 7)]
    read: list = []
    events = normalize(parser, texts(parts), read=read)
    assert joined(events, "content") == text
    assert not joined(events, "call_arguments")
    first = next(came for came, event in read if event["type"] == "content")
    assert first * 7 <= normalizer._HELD_AT_MOST + 7 < len(text)


@pytest.mark.parametrize(
    "call",
    [
        {"name": "write_file", "arguments": {"text": "x" * 6000}},
        {"arguments": {"text": "y" * 6000}, "name": "write_file"},
    ],
    ids=["name-first", "arguments-first"],
)
def test_a_long_call_stays_a_call(parser, call):
    text = json.dumps(call)
    parts = [text[i : i + 50] for i in range(0, len(text), 50)]
    read: list = []
    events = normalize(parser, texts(parts), read=read)
    assert joined(events, "call_arguments") == text
    assert not joined(events, "content")
    first = next(came for came, event in read if event["type"] == "call_arguments")
    if list(call) == ["name", "arguments"]:
        # its pieces come as the model writes them, so a cancel is heard in the middle of it
        assert first * 50 <= normalizer._HELD_AT_MOST + 50


def test_a_reply_cut_off_in_its_object_shows_what_had_come(parser):
    text = '{"items": ["one", "tw'
    events = normalize(parser, texts(list(text)), finish="length")
    assert joined(events, "content") == text
    assert events[-1]["reason"] == "length"
