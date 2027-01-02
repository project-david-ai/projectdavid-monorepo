"""Run execution context, PI-17: a prompt that Core writes as text carries every tool exchange.

The vLLM worker of the Run path, and the local source of the OpenAI-compatible route, send a
model a prompt that Core renders itself, one template per model family. The templates print a
message's role and text. A call turn (an assistant message with ``tool_calls``) has no text of
its own, and six of the eight templates know no ``tool`` role, so a model saw neither the call
it had made nor, in most families, the result: the turn after a call was an empty assistant
turn, a bare result or nothing (GAP-46). While a model writes its calls, the engine collected
the text of each call into one block until the stream ended, so two calls written back to back
shared a block that no parser can split and both were lost (GAP-47).

The proofs run the real template code, the real role normaliser that prepares a saved history,
the real stream code of the vLLM worker (only its HTTP request is captured), the real request
parser of the route and the real stream normaliser and engine accumulation. The tool-call parser
is a Rust extension that this suite does not build, so a call is read here as the parser's
pattern reads it: one JSON object inside each ``<fc>`` block.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import re
import uuid
from types import SimpleNamespace

import httpx
import pytest

from src.api.entities_api.clients import ollama_client
from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer
from src.api.entities_api.clients.vllm_raw_stream import VLLMRawStream, render_prompt
from src.api.entities_api.orchestration.engine.orchestrator_core import (
    OrchestratorCore,
    StreamState,
)
from src.api.entities_api.orchestration.mixins.context_mixin import ContextMixin

SERVICE = "src.api.entities_api.services.openai_compat_service"

# One model of each family that has a template of its own.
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

# The pattern of the tool-call parser (apps/core/rust/fc_parser): one JSON object per block.
_BLOCK = re.compile(r"(?is)<fc>\s*(?P<payload>\{.*?\})\s*</fc>")


def calls_in(text: str) -> list[dict]:
    """The calls a parser finds in ``text``: each block that holds exactly one JSON object."""
    found = []
    for match in _BLOCK.finditer(text):
        try:
            payload = json.loads(match.group("payload"))
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and isinstance(payload.get("name"), str):
            found.append(payload)
    return found


def _parse_function_calls(accumulated: str, reply: str) -> list[dict]:
    return [
        {"id": f"call_{uuid.uuid4().hex[:8]}", **payload}
        for payload in calls_in(accumulated)
    ]


#: In the place of the parser's module, for a test whose worker reads the calls from its text.
FC_PARSER = SimpleNamespace(parse_function_calls=_parse_function_calls)


def _call(call_id: str, city: str) -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": "get_weather", "arguments": json.dumps({"city": city})},
    }


def _assert_exchange_is_visible(prompt: str) -> None:
    """Each call in its turn, then its result under the tool's name, in order."""
    calls = calls_in(prompt)
    assert [c["arguments"] for c in calls] == [{"city": "Paris"}, {"city": "London"}]
    question = prompt.index("Paris and London?")
    paris_call = prompt.index('"city": "Paris"')
    paris_result = prompt.index('{"temp_c": 18}')
    london_call = prompt.index('"city": "London"')
    london_result = prompt.index('{"temp_c": 11}')
    assert question < paris_call < paris_result < london_call < london_result
    named = re.findall(r"get_weather\):\s*\{\"temp_c\": (\d+)\}", prompt)
    assert named == ["18", "11"], "each result names the tool it came from"
    assert "null" not in prompt and "None" not in prompt


# The two forms that reach the templates on the Run path: the cache keeps the worker's saved
# call turn as the JSON list it wrote, the database reload gives the call turn no text at all.
SAVED_HISTORY = [
    {"role": "system", "content": "You can call tools."},
    {"role": "user", "content": "Weather in Paris and London?"},
    {"role": "assistant", "content": json.dumps([_call("c1", "Paris")])},
    {"role": "tool", "tool_call_id": "c1", "content": '{"temp_c": 18}'},
    {"role": "assistant", "content": None, "tool_calls": [_call("c2", "London")]},
    {"role": "tool", "tool_call_id": "c2", "content": '{"temp_c": 11}'},
]


@pytest.mark.invariant("PI-17")
@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_every_family_sees_each_call_and_each_result_of_the_run_path(family):
    # GAP-46 (closed): the worker's history, after the role normaliser that the worker applies
    # before it renders, reaches every family's template with each call and each result.
    history = ContextMixin._normalize_roles(SAVED_HISTORY)
    assert [m.get("tool_calls") is not None for m in history] == [
        False,
        False,
        True,
        False,
        True,
        False,
    ], "the normaliser still reads both saved forms of a call turn"

    prompt = render_prompt(FAMILIES[family], history)

    _assert_exchange_is_visible(prompt)


class _CapturingStream(VLLMRawStream):
    """The real stream code of the vLLM worker with its HTTP request captured."""

    def __init__(self):
        self.payloads: list[dict] = []

    async def _http_stream(self, url, payload):
        self.payloads.append({"url": url, **payload})
        yield {"type": "content", "content": "ok"}


def _local_prompt(body: dict, base_url: str) -> str:
    service = importlib.import_module(SERVICE)
    request = service.parse_request(json.dumps(body).encode())
    stream = _CapturingStream()

    async def drain():
        async for _ in stream._stream_vllm_raw(
            messages=request.text_messages(),
            model=body["model"].split("/", 1)[1],
            max_tokens=64,
            think=False,
            tools=request.tools or None,
            base_url=base_url,
        ):
            pass

    asyncio.run(drain())
    (payload,) = stream.payloads
    return payload["prompt"]


@pytest.mark.invariant("PI-17")
@pytest.mark.parametrize(
    "base_url",
    ["http://configured.invalid:8000", "http://inference_worker:8000/vllm_dep_open"],
    ids=["configured-server", "deployment"],
)
def test_the_route_sends_a_clients_tool_exchange_to_a_local_model(base_url):
    # GAP-46 (closed): an agent that calls the route keeps its own history and sends the call
    # turn with no text, as OpenAI clients do. The prompt that reaches the deployment or the
    # configured server carries the calls and the results, never ``null``.
    body = {
        "model": "vllm/Qwen/Qwen3-8B",
        "messages": [
            {"role": "user", "content": "Weather in Paris and London?"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [_call("c1", "Paris")],
            },
            {"role": "tool", "tool_call_id": "c1", "content": '{"temp_c": 18}'},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [_call("c2", "London")],
            },
            {"role": "tool", "tool_call_id": "c2", "content": '{"temp_c": 11}'},
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
    }

    prompt = _local_prompt(body, base_url)

    _assert_exchange_is_visible(prompt)


def _capture_ollama(monkeypatch) -> list:
    """Ollama's /api/chat behind the real client code: only the HTTP request is captured."""
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        done = {"message": {"role": "assistant", "content": "ok"}, "done": True}
        return httpx.Response(200, content=(json.dumps(done) + "\n").encode())

    def client(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(ollama_client, "httpx", SimpleNamespace(AsyncClient=client))
    return sent


def _post_to_ollama(messages: list) -> None:
    async def drain():
        stream = ollama_client.OllamaNativeStream()
        async for _ in stream._stream_ollama_raw(
            messages, "qwen3:8b", max_tokens=64, base_url="http://ollama.invalid:11434"
        ):
            pass

    asyncio.run(drain())


def _route_history(body: dict) -> list:
    service = importlib.import_module(SERVICE)
    return service.parse_request(json.dumps(body).encode()).text_messages()


ROUTE_EXCHANGE = {
    "model": "ollama/qwen3:8b",
    "messages": [
        {"role": "user", "content": "Weather in Paris and London?"},
        {"role": "assistant", "content": None, "tool_calls": [_call("c1", "Paris")]},
        {"role": "tool", "tool_call_id": "c1", "content": '{"temp_c": 18}'},
        {"role": "assistant", "content": None, "tool_calls": [_call("c2", "London")]},
        {"role": "tool", "tool_call_id": "c2", "content": '{"temp_c": 11}'},
    ],
}


@pytest.mark.invariant("PI-17")
@pytest.mark.parametrize("source", ["route", "run-path"])
def test_an_ollama_model_gets_each_call_as_an_object_and_each_result_named(
    source, monkeypatch
):
    # GAP-51 (closed): Ollama's chat API takes a call's arguments only as a JSON object and
    # refused the whole request when they came as the string that OpenAI clients and Core's
    # saved history carry, so the turn after any tool call failed. The route's local source and
    # the Run path's Ollama worker share the client that now sends the exchange in Ollama's own
    # shape: each call with its id, name and arguments as an object, each result named after the
    # tool of the call it answers, as Ollama's own OpenAI-compatible endpoint sends it.
    if source == "route":
        history = _route_history(ROUTE_EXCHANGE)
    else:
        history = ContextMixin._normalize_roles(SAVED_HISTORY)

    sent = _capture_ollama(monkeypatch)
    _post_to_ollama(history)

    (body,) = sent
    turns = [m for m in body["messages"] if m["role"] in ("assistant", "tool")]
    assert [(m["role"], m.get("tool_calls"), m.get("tool_name")) for m in turns] == [
        (
            "assistant",
            [
                {
                    "id": "c1",
                    "function": {"name": "get_weather", "arguments": {"city": "Paris"}},
                }
            ],
            None,
        ),
        ("tool", None, "get_weather"),
        (
            "assistant",
            [
                {
                    "id": "c2",
                    "function": {
                        "name": "get_weather",
                        "arguments": {"city": "London"},
                    },
                }
            ],
            None,
        ),
        ("tool", None, "get_weather"),
    ]
    assert [m["tool_call_id"] for m in turns if m["role"] == "tool"] == ["c1", "c2"]
    assert [m["content"] for m in turns if m["role"] == "tool"] == [
        '{"temp_c": 18}',
        '{"temp_c": 11}',
    ]


@pytest.mark.invariant("PI-17")
@pytest.mark.parametrize("arguments", ["not json", "[1, 2]", '"text"'])
def test_arguments_that_ollama_cannot_read_are_never_sent(arguments, monkeypatch):
    # Ollama's own OpenAI-compatible endpoint refuses such a call ("invalid tool call
    # arguments"); the client refuses it before any request, and the route answers 400 naming
    # `messages` (INV-INF-11), never a call with arguments that were dropped or made up.
    history = [
        {"role": "user", "content": "Weather?"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": arguments},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "error"},
    ]
    sent = _capture_ollama(monkeypatch)
    with pytest.raises(ollama_client.OllamaHistoryError):
        _post_to_ollama(history)
    assert sent == []


async def _normalised(text: str, size: int) -> list:
    async def deltas():
        for start in range(0, len(text), size):
            yield {"choices": [{"delta": {"content": text[start : start + size]}}]}

    return [chunk async for chunk in DeltaNormalizer.async_iter_deltas(deltas(), "r")]


BACK_TO_BACK = (
    '<fc>{"name": "get_weather", "arguments": {"city": "Paris"}}</fc>'
    '<fc>{"name": "get_weather", "arguments": {"city": "London"}}</fc>'
)


@pytest.mark.invariant("PI-17")
@pytest.mark.parametrize("size", [len(BACK_TO_BACK), 7, 1], ids=["whole", "7", "1"])
def test_two_calls_written_back_to_back_are_two_calls(size):
    # GAP-47 (closed): the stream normaliser reports each call when its closing tag arrives;
    # both accumulations of the engine (the one the turn is parsed from and the stream state)
    # close the call's block there, whatever size the deltas have.
    chunks = asyncio.run(_normalised(BACK_TO_BACK, size))
    assert [c["type"] for c in chunks].count("tool_call") == 2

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
        found = calls_in(text)
        assert [c["arguments"] for c in found] == [
            {"city": "Paris"},
            {"city": "London"},
        ], text
