"""A Run on a model that Ollama serves, with the Assistant's sampling settings.

The Run path's Ollama worker passes the Assistant's `top_p` to the Ollama client. The client
took no such parameter, so every Run whose Assistant set `top_p` (1.0 unless set otherwise)
failed with the fixed stream error before Ollama was called. These tests run the worker's real
stream with the real client; only Ollama's HTTP answer is scripted.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from src.api.entities_api.clients import ollama_client
from src.api.entities_api.clients.call_faults import ProviderFault
from src.api.entities_api.orchestration.workers.base_workers.DEPRECATED_ollama_default_base import (
    OllamaDefaultBaseWorker,
)


def capture_ollama(monkeypatch) -> list:
    """Ollama's /api/chat behind the real client: each request body is kept."""
    sent: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        lines = [
            {"message": {"role": "assistant", "content": "Hello"}, "done": False},
            {"message": {"role": "assistant", "content": ""}, "done": True},
        ]
        body = "".join(json.dumps(line) + "\n" for line in lines)
        return httpx.Response(200, content=body.encode())

    def client(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(ollama_client, "httpx", SimpleNamespace(AsyncClient=client))
    return sent


def worker(assistant_config: dict) -> SimpleNamespace:
    w = SimpleNamespace(
        redis=None,
        OLLAMA_BASE_URL="http://ollama.invalid:11434",
        assistant_config=assistant_config,
        _batfish_owner_user_id=None,
        _ensure_config_loaded=AsyncMock(),
        _handle_role_based_identity_swap=AsyncMock(),
        _set_up_context_window=AsyncMock(
            return_value=[{"role": "user", "content": "Say hello."}]
        ),
        _completion_budget=Mock(return_value=None),
        _native_exec=SimpleNamespace(
            retrieve_run=AsyncMock(
                return_value=SimpleNamespace(user_id="user", meta_data={})
            ),
            update_run_status=AsyncMock(),
            update_run_fields=AsyncMock(),
        ),
        parse_and_set_function_calls=Mock(return_value=[]),
        finalize_conversation=AsyncMock(),
        _shunt_to_redis_stream=AsyncMock(),
    )
    w.start_cancellation_monitor = Mock(return_value=asyncio.Event())
    w._judge_turn = OllamaDefaultBaseWorker._judge_turn.__get__(w)
    w._flag_empty_turn = OllamaDefaultBaseWorker._flag_empty_turn.__get__(w)
    w._stream_ollama_raw = OllamaDefaultBaseWorker._stream_ollama_raw.__get__(w)
    w._handle_chunk_accumulation = (
        OllamaDefaultBaseWorker._handle_chunk_accumulation.__get__(w)
    )
    return w


def run(w) -> list:
    async def collect():
        return [
            json.loads(item)
            async for item in OllamaDefaultBaseWorker.stream(
                w, "thread", None, "run", "assistant", "ollama/qwen3:4b"
            )
        ]

    return asyncio.run(collect())


@pytest.mark.parametrize("top_p", [1.0, 0.3])
def test_a_run_whose_assistant_sets_top_p_reaches_ollama_with_it(top_p, monkeypatch):
    sent = capture_ollama(monkeypatch)
    w = worker({"top_p": top_p, "temperature": 0.2, "max_tokens": None})

    events = run(w)

    assert not [e for e in events if e.get("type") == "error"], events
    assert {"type": "status", "status": "complete", "run_id": "run"} in events
    assert len(sent) == 1
    assert sent[0]["options"]["top_p"] == top_p
    assert sent[0]["options"]["temperature"] == 0.2
    w._native_exec.update_run_status.assert_awaited_once_with("run", "completed")
    w.finalize_conversation.assert_awaited_once()
    assert w.finalize_conversation.await_args.args[0] == "Hello"


def test_a_run_whose_assistant_sets_no_top_p_leaves_ollama_its_own(monkeypatch):
    sent = capture_ollama(monkeypatch)
    w = worker({"top_p": None, "temperature": 0.2, "max_tokens": None})

    events = run(w)

    assert not [e for e in events if e.get("type") == "error"], events
    assert len(sent) == 1
    assert "top_p" not in sent[0]["options"]


def test_what_a_failing_ollama_says_stays_in_the_log(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"model runner crashed at /srv/models")

    def client(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(ollama_client, "httpx", SimpleNamespace(AsyncClient=client))
    w = worker({"top_p": 1.0, "temperature": 0.2, "max_tokens": None})

    # the worker hands the failure to the engine, which ends the Run in its own fixed words
    with pytest.raises(ProviderFault) as failed:
        run(w)

    assert str(failed.value) == "Ollama answered with HTTP 500."
    w.finalize_conversation.assert_not_awaited()
    w._native_exec.update_run_status.assert_not_awaited()
