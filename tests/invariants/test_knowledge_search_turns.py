"""Searches that meet at the query encoder: each is answered in its turn (INV-KNW-23).

The encoder's own service runs here, behind its real HTTP server and asked by the real client; only
the embedding model is a stand-in, which says how many questions it was given at once.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import uvicorn
from fastapi import HTTPException
from projectdavid_orm import IngestionActivity
from src.api.entities_api.services.ingestion import query_client, query_runtime
from src.api.entities_api.services.ingestion.activity import require_ingestion_drain
from src.api.entities_api.services.ingestion.embeddings import (
    MODEL_IDENTITY,
    VECTOR_SIZE,
)

from invariant_support import http_status

TOKEN = "c" * 64
#: As many searches as the service takes at the same moment.
AT_ONCE = 15


class Model:
    """Answers the question ``n`` with a vector that begins with ``n``."""

    identity = MODEL_IDENTITY

    def __init__(self):
        self.asked = []
        self.now = self.most = 0
        self.count = threading.Lock()
        #: A question that was given to the model waits there until this is set.
        self.go_on = threading.Event()
        self.go_on.set()
        self.seconds = 0.02

    def fits_query(self, text):
        return True

    def encode_query(self, text):
        with self.count:
            self.asked.append(text)
            self.now += 1
            self.most = max(self.most, self.now)
        time.sleep(self.seconds)
        self.go_on.wait(20)
        with self.count:
            self.now -= 1
        return [float(text)] + [0.0] * (VECTOR_SIZE - 1)


@pytest.fixture
def encoder(session_factory, monkeypatch):
    """The model of a query service that runs as it does in its container."""
    model = Model()
    app = query_runtime.create_query_app(
        query_runtime.QueryEncoder(session_factory, model, worker_id="encoder"), TOKEN
    )
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=0,
            log_level="warning",
            limit_concurrency=query_runtime.WAITING,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    monkeypatch.setenv("INGESTION_QUERY_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("INGESTION_QUERY_TOKEN", TOKEN)
    try:
        yield model
    finally:
        model.go_on.set()
        server.should_exit = True
        thread.join(10)


def ask(owner, number):
    """A search's question; the number that its vector begins with."""
    return query_client.encode_query(
        owner_id=owner.id, embedding_model=MODEL_IDENTITY, text=str(number)
    )[0]


def until(condition):
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "it never came to that"
        time.sleep(0.01)


def working_for(db):
    db.expire_all()
    return [row.user_id for row in db.query(IngestionActivity).all()]


@pytest.mark.invariant("INV-KNW-23")
def test_searches_at_the_same_moment_are_each_answered(db, make, encoder):
    owners = [make.user(), make.user()]
    start = threading.Barrier(AT_ONCE)

    def search(number):
        start.wait()
        return ask(owners[number % 2], number)

    with ThreadPoolExecutor(AT_ONCE) as pool:
        answers = list(pool.map(search, range(AT_ONCE)))
    assert answers == [float(number) for number in range(AT_ONCE)]
    assert encoder.most == 1  # one after the other
    assert working_for(db) == []


@pytest.mark.invariant("INV-KNW-23")
def test_a_question_that_waits_holds_up_no_erasure(db, make, encoder):
    first, second = make.user(), make.user()
    encoder.go_on.clear()
    with ThreadPoolExecutor(2) as pool:
        working = pool.submit(ask, first, 1)
        until(lambda: encoder.asked == ["1"])
        waiting = pool.submit(ask, second, 2)
        time.sleep(0.5)
        assert encoder.asked == ["1"] and not waiting.done()
        assert working_for(db) == [first.id]
        require_ingestion_drain(db, second.id)  # does not raise
        assert http_status(require_ingestion_drain, db, first.id) == 409
        encoder.go_on.set()
        assert (working.result(10), waiting.result(10)) == (1.0, 2.0)
    assert working_for(db) == []


@pytest.mark.invariant("INV-KNW-23")
def test_a_question_that_gets_no_turn_is_refused_and_the_next_one_is_answered(
    db, make, encoder, monkeypatch
):
    monkeypatch.setattr(query_runtime, "TURN_SECONDS", 0.3)
    owner = make.user()
    encoder.go_on.clear()
    with ThreadPoolExecutor(2) as pool:
        working = pool.submit(ask, owner, 1)
        until(lambda: encoder.asked == ["1"])
        refused = pool.submit(ask, owner, 2)
        with pytest.raises(HTTPException) as said:
            refused.result(5)
        assert said.value.status_code == 503
        encoder.go_on.set()
        assert working.result(10) == 1.0
    assert ask(owner, 3) == 3.0
    assert encoder.asked == ["1", "3"]
    assert working_for(db) == []


@pytest.mark.invariant("INV-KNW-23")
def test_a_question_waits_for_less_time_than_its_caller(monkeypatch):
    monkeypatch.setenv("INGESTION_QUERY_URL", "http://encoder:9011")
    monkeypatch.setenv("INGESTION_QUERY_TOKEN", TOKEN)
    waited = []

    def service(request):
        waited.append(request.extensions["timeout"]["read"])
        vector = [1.0] + [0.0] * (VECTOR_SIZE - 1)
        return httpx.Response(
            200, json={"embedding_model": MODEL_IDENTITY, "vector": vector}
        )

    query_client.encode_query(
        owner_id="user",
        embedding_model=MODEL_IDENTITY,
        text="question",
        transport=httpx.MockTransport(service),
    )
    (caller,) = waited
    # What is left after the longest wait is time for an encoding, which takes a second or less.
    assert 10 <= query_runtime.TURN_SECONDS <= caller - 5
