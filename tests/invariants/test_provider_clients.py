"""The provider clients that Core keeps (specs/007-inference-accounting).

INV-INF-19: a provider client holds the key that it was made with, and a caller may send a key of
its own. Core keeps a bounded number of clients, closes one that it drops once no exchange uses
it, keeps none long after its last use, and takes no key longer than a registered one may be.

The cache and the client are the real ones; only the provider behind them is a transport that the
test answers for.
"""

from __future__ import annotations

import asyncio
import importlib

import httpx
import pydantic
import pytest

from src.api.entities_api.clients import unified_async_client as transport

ROUTER = "src.api.entities_api.routers.inference_router"
URL = "https://provider.invalid/v1"
MESSAGES = [{"role": "user", "content": "hi"}]


@pytest.fixture
def cache(monkeypatch):
    """An empty cache of the test's own."""
    monkeypatch.setattr(transport, "_ACTIVE_CLIENTS", {})
    monkeypatch.setattr(transport, "_SWEEPER", None)


async def _closed() -> None:
    """Every close that the cache began has ended."""
    await asyncio.gather(*transport._CLOSING)


def _many_other_keys() -> None:
    for number in range(transport.MAX_CACHED_CLIENTS):
        transport.get_cached_client(f"other-key-{number}", URL)


@pytest.mark.invariant("INV-INF-19")
def test_distinct_keys_keep_a_bounded_number_of_clients_and_the_oldest_goes(cache):
    bound = transport.MAX_CACHED_CLIENTS

    async def go():
        clients = [
            transport.get_cached_client(f"key-{number:04d}", URL)
            for number in range(3 * bound)
        ]
        await _closed()
        assert len(transport._ACTIVE_CLIENTS) == bound
        assert [c.client.is_closed for c in clients] == [True] * (2 * bound) + [
            False
        ] * bound
        # a use moves a client to the end of the queue: the one used longest ago goes
        kept, next_oldest = clients[2 * bound], clients[2 * bound + 1]
        assert transport.get_cached_client(f"key-{2 * bound:04d}", URL) is kept
        transport.get_cached_client("one-more-key", URL)
        await _closed()
        assert not kept.client.is_closed and next_oldest.client.is_closed

    asyncio.run(go())


@pytest.mark.invariant("INV-INF-19")
def test_a_dropped_client_stays_open_while_an_exchange_uses_it(cache, monkeypatch):
    async def go():
        release, started = asyncio.Event(), asyncio.Event()

        async def reply():
            yield b'data: {"choices": [{"delta": {"content": "a"}}]}\n\n'
            started.set()
            await release.wait()
            yield b"data: [DONE]\n\n"

        monkeypatch.setattr(
            transport.AsyncUnifiedInferenceClient,
            "_open_client",
            lambda self: httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(200, content=reply())
                )
            ),
        )

        async def call(client):
            return [f async for f in client.stream_chat_completion(MESSAGES, "m")]

        used = transport.get_cached_client("key-in-use", URL)
        running = asyncio.create_task(call(used))
        await started.wait()
        _many_other_keys()
        await _closed()
        assert used not in transport._ACTIVE_CLIENTS.values()
        assert not used.client.is_closed  # the reply is still being read

        release.set()
        assert await running  # it arrived
        assert used.client.is_closed

        # a client that was dropped before its exchange began serves it and is closed again
        late = transport.get_cached_client("key-late", URL)
        _many_other_keys()
        await _closed()
        assert late.client.is_closed
        assert await call(late)
        assert late.client.is_closed

    asyncio.run(go())


@pytest.mark.invariant("INV-INF-19")
def test_a_client_dropped_and_used_before_its_close_runs_serves_that_exchange(
    cache, monkeypatch
):
    async def go():
        release = asyncio.Event()

        async def reply():
            yield b'data: {"choices": [{"delta": {"content": "a"}}]}\n\n'
            await release.wait()
            yield b"data: [DONE]\n\n"

        monkeypatch.setattr(
            transport.AsyncUnifiedInferenceClient,
            "_open_client",
            lambda self: httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(200, content=reply())
                )
            ),
        )
        used = transport.get_cached_client("key-race", URL)
        _many_other_keys()  # dropped while idle: its close is scheduled, not yet run
        frames = used.stream_chat_completion(MESSAGES, "m")
        assert await frames.__anext__()  # the exchange begins before the close runs
        await _closed()
        assert not used.client.is_closed

        release.set()
        async for _ in frames:
            pass
        assert used.client.is_closed  # the last exchange closed the dropped client

    asyncio.run(go())


@pytest.mark.invariant("INV-INF-19")
def test_a_client_that_nothing_uses_is_dropped_without_another_request(
    cache, monkeypatch
):
    monkeypatch.setattr(transport, "CLIENT_IDLE_SECONDS", 0.05)
    monkeypatch.setattr(transport, "CLIENT_SWEEP_SECONDS", 0.02)

    async def go():
        client = transport.get_cached_client("key-idle", URL)
        await asyncio.sleep(0.3)
        await _closed()
        assert transport._ACTIVE_CLIENTS == {}
        assert client.client.is_closed

    asyncio.run(go())


@pytest.mark.invariant("INV-INF-19")
def test_a_request_takes_no_key_longer_than_a_registered_one_may_be():
    router = importlib.import_module(ROUTER)
    stateless = {"model": "m", "prompt": "p", "stateless": True}
    stateful = {
        "model": "m",
        "thread_id": "t",
        "message_id": "s",
        "run_id": "r",
        "assistant_id": "a",
    }
    longest = "k" * 16_384
    for model, fields in (
        (router.StatelessCompletionRequest, stateless),
        (router.StatefulCompletionRequest, stateful),
    ):
        assert model(**fields, api_key=longest).api_key == longest
        for longer in (longest + "k", "é" * 8_193):  # bytes are counted
            with pytest.raises(pydantic.ValidationError):
                model(**fields, api_key=longer)
