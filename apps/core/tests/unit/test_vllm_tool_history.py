"""Tool exchanges on the vLLM text path, where Core renders the prompt itself.

A model must see each call it made and each result, in every model family, and two
calls written back to back must both be found.
"""

import asyncio
import json

import pytest
from fc_parser import parse_function_calls

from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer
from src.api.entities_api.clients.renderers.tool_history import text_protocol_history
from src.api.entities_api.clients.vllm_raw_stream import render_prompt
from src.api.entities_api.orchestration.engine.orchestrator_core import (
    OrchestratorCore,
    StreamState,
)


def call(call_id, city):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": "get_weather", "arguments": json.dumps({"city": city})},
    }


HISTORY = [
    {"role": "system", "content": "SYSTEM"},
    {"role": "user", "content": "Weather in Paris and London?"},
    {"role": "assistant", "content": "", "tool_calls": [call("c1", "Paris")]},
    {"role": "tool", "tool_call_id": "c1", "content": '{"temp_c": 18}'},
    {"role": "assistant", "content": None, "tool_calls": [call("c2", "London")]},
    {"role": "tool", "tool_call_id": "c2", "content": '{"temp_c": 11}'},
]

FAMILIES = {
    "qwen": "Qwen/Qwen3-8B",
    "llama3": "meta-llama/Llama-3.1-8B-Instruct",
    "deepseek": "deepseek-ai/DeepSeek-V3",
    "gpt_oss": "openai/gpt-oss-20b",
    "mistral": "mistralai/Mistral-7B-Instruct-v0.3",
    "gemma": "google/gemma-3-12b-it",
    "moonshot": "moonshotai/Kimi-K2-Instruct",
    "phi": "microsoft/Phi-4-mini-instruct",
}


@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_every_family_sees_each_call_and_each_result(family):
    prompt = render_prompt(FAMILIES[family], HISTORY)

    question = prompt.index("London?")
    paris_call = prompt.index('{"name": "get_weather", "arguments": {"city": "Paris"}}')
    paris_result = prompt.index('{"temp_c": 18}')
    london_call = prompt.index(
        '{"name": "get_weather", "arguments": {"city": "London"}}'
    )
    london_result = prompt.index('{"temp_c": 11}')
    assert question < paris_call < paris_result < london_call < london_result
    assert "null" not in prompt


def test_a_call_turn_is_written_in_the_text_protocol():
    turn = {
        "role": "assistant",
        "content": "Let me check.",
        "tool_calls": [call("c1", "Paris"), call("c2", "London")],
    }

    (rewritten,) = text_protocol_history([turn])

    assert rewritten == {
        "role": "assistant",
        "content": "Let me check.\n"
        '<fc>{"name": "get_weather", "arguments": {"city": "Paris"}}</fc>\n'
        '<fc>{"name": "get_weather", "arguments": {"city": "London"}}</fc>',
    }
    calls = parse_function_calls(rewritten["content"], "")
    assert [c["arguments"] for c in calls] == [{"city": "Paris"}, {"city": "London"}]


def test_results_become_one_user_turn_named_after_their_calls():
    messages = [
        {"role": "assistant", "content": None, "tool_calls": [call("c1", "Paris")]},
        {"role": "tool", "tool_call_id": "c1", "content": '{"temp_c": 18}'},
        {"role": "tool", "tool_call_id": "unknown", "name": "lookup", "content": "x"},
        {"role": "tool", "tool_call_id": "unknown", "content": {"ok": True}},
        {"role": "user", "content": "Thanks"},
    ]

    rewritten = text_protocol_history(messages)

    assert rewritten[1:] == [
        {
            "role": "user",
            "content": 'Tool output (get_weather):\n{"temp_c": 18}\n\n'
            "Tool output (lookup):\nx\n\n"
            'Tool output (tool):\n{"ok": true}',
        },
        {"role": "user", "content": "Thanks"},
    ]


def test_other_messages_pass_unchanged_and_never_print_null():
    plain = {"role": "user", "content": "hi", "name": "kept"}
    blank = {"role": "assistant", "content": None}
    odd = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "c9", "function": {"name": "f", "arguments": "not json"}},
        ],
    }

    rewritten = text_protocol_history([plain, blank, odd])

    assert rewritten[0] is plain
    assert rewritten[1] == {"role": "assistant", "content": ""}
    assert rewritten[2]["content"] == '<fc>{"name": "f", "arguments": "not json"}</fc>'


async def _normalised(text, size):
    async def deltas():
        for start in range(0, len(text), size):
            yield {"choices": [{"delta": {"content": text[start : start + size]}}]}

    return [chunk async for chunk in DeltaNormalizer.async_iter_deltas(deltas(), "r")]


BACK_TO_BACK = (
    '<fc>{"name": "get_weather", "arguments": {"city": "Paris"}}</fc>'
    '<fc>{"name": "get_weather", "arguments": {"city": "London"}}</fc>'
)


@pytest.mark.parametrize("size", [len(BACK_TO_BACK), 4, 1])
def test_two_calls_written_back_to_back_are_both_found(size):
    chunks = asyncio.run(_normalised(BACK_TO_BACK, size))

    block, accumulated, reply, decision = None, "", "", ""
    for chunk in chunks:
        block, accumulated, reply, decision, _ = (
            OrchestratorCore._handle_chunk_accumulation(
                None, chunk, block, accumulated, reply, decision
            )
        )
    state = StreamState()
    for chunk in chunks:
        OrchestratorCore._update_stream_state(None, chunk, state)

    for text in (accumulated, state.accumulated):
        calls = parse_function_calls(text, "")
        assert [c["arguments"] for c in calls] == [
            {"city": "Paris"},
            {"city": "London"},
        ]
