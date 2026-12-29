import asyncio

import pytest

from src.api.entities_api.clients.bedrock_gpt_oss_stream import (
    ReasoningPrefix,
    normalize_reasoning,
)
from src.api.entities_api.clients.call_faults import BrokenAnswer


def test_every_reasoning_split():
    text = "<reasoning>calculate</reasoning>Answer"
    for i in range(len(text) + 1):
        parser = ReasoningPrefix()
        a, b = parser.feed(text[:i])
        c, d = parser.feed(text[i:])
        assert a + c == "calculate"
        assert parser.finish("stop") == ("", "")
        assert b + d == "Answer"


def test_a_reply_that_was_cut_off_loses_nothing_wherever_it_ends():
    text = "<reasoning>calculate</reasoning>Answer"
    for end in range(len("<reasoning>"), len(text) + 1):
        parser = ReasoningPrefix()
        reasoning, content = parser.feed(text[:end])
        held, rest = parser.finish("length")
        said = text[len("<reasoning>") : end]
        thought, closed, answer = said.partition("</reasoning>")
        assert (reasoning + held, content + rest) == (thought, answer), text[:end]
    # the envelope that it began with is not text: until it has come whole it is, as in any answer
    parser = ReasoningPrefix()
    assert parser.feed("<reas") == ("", "")
    assert parser.finish("length") == ("", "<reas")


def test_literal_tag_and_incomplete_reasoning():
    parser = ReasoningPrefix()
    assert parser.feed("Example: <reasoning>literal</reasoning>") == (
        "",
        "Example: <reasoning>literal</reasoning>",
    )
    for whole in ("stop", "tool_calls"):
        parser = ReasoningPrefix()
        parser.feed("<reasoning>unfinished")
        # the kind of fault after which a coding Run asks its model again
        with pytest.raises(BrokenAnswer):
            parser.finish(whole)


def _read(pieces, finish="stop"):
    parser = ReasoningPrefix()
    thought = said = ""
    for piece in pieces:
        reasoning, content = parser.feed(piece)
        thought, said = thought + reasoning, said + content
    held, rest = parser.finish(finish)
    return thought + held, said + rest


#: Bedrock wraps each piece of the reasoning in an envelope of its own.
MANY = (
    "<reasoning>calc</reasoning><reasoning>ulate</reasoning>\n"
    "<reasoning>d</reasoning>\n\nAnswer"
)


def test_envelopes_one_after_another_are_all_reasoning():
    for i in range(len(MANY) + 1):
        assert _read([MANY[:i], MANY[i:]]) == ("calculated", "\n\nAnswer"), i
    assert _read(MANY) == ("calculated", "\n\nAnswer")  # one character at a time


def test_an_envelope_quoted_in_the_answer_stays_as_written():
    quoted = "<reasoning>x</reasoning>"
    for pieces in (["<reasoning>a</reasoning>Use ", quoted], ["Use ", quoted]):
        thought, said = _read(pieces)
        assert said == f"Use {quoted}", pieces
        assert thought == ("a" if pieces[0].startswith("<") else "")


def test_what_may_begin_an_envelope_is_held_until_it_is_told_apart():
    first = "<reasoning>a</reasoning>"
    assert _read([first, "<", "html>"]) == ("a", "<html>")
    # a reply that was cut off keeps what was held, as text before the answer and as
    # reasoning inside of a later envelope
    assert _read([first + "<reas"], "length") == ("a", "<reas")
    assert _read([first + "<reasoning>b</reas"], "length") == ("ab</reas", "")
    # and one that calls itself whole has closed every envelope that it opened
    with pytest.raises(BrokenAnswer):
        _read([first + "<reasoning>b"])


def test_white_space_behind_an_envelope_does_not_break_a_stream():
    async def source(pieces):
        for piece in pieces:
            yield {"choices": [{"delta": {"content": piece}}]}

    async def collect(*pieces):
        return [frame async for frame in normalize_reasoning(source(pieces))]

    asyncio.run(collect("<reasoning>a</reasoning>", "\n"))
    with pytest.raises(BrokenAnswer):
        asyncio.run(collect("<reasoning>a</reasoning>", "<reas"))


def test_native_call_and_terminal_marker_preserved():
    call = {"id": "call_a", "index": 0, "function": {"name": "test", "arguments": "{}"}}
    done = {"_projectdavid_sse_done": True, "malformed_frame": False}

    async def source():
        yield {"choices": [{"delta": {"content": "<reasoning>calc</reasoning>"}}]}
        yield {
            "choices": [
                {"delta": {"tool_calls": [call]}, "finish_reason": "tool_calls"}
            ]
        }
        yield {
            "choices": [],
            "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
        }
        yield done

    async def collect():
        return [frame async for frame in normalize_reasoning(source())]

    frames = asyncio.run(collect())
    assert frames[0]["choices"][0]["delta"] == {
        "content": "",
        "reasoning_content": "calc",
    }
    assert frames[1]["choices"][0]["delta"]["tool_calls"] == [call]
    assert frames[-1] == done
