import asyncio

import pytest

from src.api.entities_api.clients.bedrock_gpt_oss_stream import (
    ReasoningPrefix,
    normalize_reasoning,
)


def test_every_reasoning_split():
    text = "<reasoning>calculate</reasoning>Answer"
    for i in range(len(text) + 1):
        parser = ReasoningPrefix()
        a, b = parser.feed(text[:i])
        c, d = parser.feed(text[i:])
        assert a + c == "calculate"
        assert b + d + parser.finish() == "Answer"


def test_literal_tag_and_incomplete_reasoning():
    parser = ReasoningPrefix()
    assert parser.feed("Example: <reasoning>literal</reasoning>") == (
        "",
        "Example: <reasoning>literal</reasoning>",
    )
    parser = ReasoningPrefix()
    parser.feed("<reasoning>unfinished")
    with pytest.raises(ValueError):
        parser.finish()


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
