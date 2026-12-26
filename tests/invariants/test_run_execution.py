"""What a request may do to a Run (specs/005-run-execution).

INV-RUN-13: a Run is executed by one inference request at a time, and never after it has ended.

The completions route is the real one and so is the database. Only its provider edge is replaced:
the worker that would call a model is a double that says what it is told to say.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from projectdavid_orm import Run, User
from projectdavid_orm.enums import StatusEnum
from redis import Redis

from src.api.entities_api.harness import lease
from src.api.entities_api.services import run_claim
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.services.run_metadata_policy import EXECUTION_CLAIM_KEY
from src.api.entities_api.services.runs_service import RunService
from src.api.entities_api.utilities.safe_errors import RUN_ALREADY_EXECUTING

from invariant_support import answer

ROUTER = "src.api.entities_api.routers.inference_router"


class _Worker:
    """The worker of a model: what the route hands a request to."""

    def __init__(self):
        self.calls = []
        self.gate = None  # an asyncio.Event that holds a call open until a test sets it
        self.says = [{"type": "content", "content": "hello"}]

    async def process_conversation(self, **kwargs):
        self.calls.append(kwargs)
        if self.gate is not None:
            await self.gate.wait()
        for chunk in self.says:
            yield dict(chunk)


@pytest.fixture
def route(db, make, monkeypatch):
    router = importlib.import_module(ROUTER)
    worker = _Worker()

    class Selector:
        def __init__(self, arbiter):
            pass

        def select_provider(self, model_id):
            return worker, "model-x"

    async def no_provider_key(**kwargs):
        return None

    monkeypatch.setattr(router, "InferenceArbiter", lambda redis: None)
    monkeypatch.setattr(router, "InferenceProviderSelector", Selector)
    monkeypatch.setattr(router, "_resolve_provider_api_key", no_provider_key)
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant)
    key = ApiKeyService(db).create_key(owner.id)[0]
    # Plain values: a request of another thread must not load an object of this session.
    fields = {
        "model": assistant.model,
        "thread_id": thread.id,
        "message_id": "message_any",
        "run_id": run.id,
        "assistant_id": assistant.id,
    }
    ids = SimpleNamespace(run=fields["run_id"], owner=owner.id, key=key, router=router)

    def ask(*, stream=True):
        body = router.StatefulCompletionRequest(stream=stream, **fields)
        return router.completions(
            body, redis=MagicMock(spec=Redis), project_api_key=key
        )

    return SimpleNamespace(ask=ask, worker=worker, db=db, **vars(ids))


async def _said(route, *, stream=True):
    """What one request answers with, read to its end."""
    response = await route.ask(stream=stream)
    if stream:
        return "".join([text async for text in response.body_iterator])
    return json.loads(response.body)["content"]


async def _refusal(route, *, stream=True):
    try:
        await route.ask(stream=stream)
    except HTTPException as refused:
        return refused.status_code, refused.detail
    return None


async def _until(condition):
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it never happened")


def _run(route) -> Run:
    route.db.expire_all()
    return route.db.get(Run, route.run)


def _claim(route):
    return (_run(route).meta_data or {}).get(EXECUTION_CLAIM_KEY)


def _hold(route, *, seen_at=None, holder="another-request"):
    row = _run(route)
    row.meta_data = {
        **(row.meta_data or {}),
        EXECUTION_CLAIM_KEY: {
            "holder": holder,
            "seen_at": int(time.time()) if seen_at is None else seen_at,
        },
    }
    route.db.commit()


# --- INV-RUN-13 -------------------------------------------------------------------------------


@pytest.mark.invariant("INV-RUN-13")
@pytest.mark.parametrize("stream", [True, False], ids=["streamed", "buffered"])
def test_a_second_request_for_a_run_is_refused_before_it_calls_a_model(route, stream):
    async def go():
        route.worker.gate = asyncio.Event()
        first = asyncio.ensure_future(_said(route, stream=stream))
        await _until(lambda: route.worker.calls)
        refused = await _refusal(route, stream=stream)
        route.worker.gate.set()
        return refused, await first

    refused, said = asyncio.run(go())

    assert refused == (409, RUN_ALREADY_EXECUTING)
    assert len(route.worker.calls) == 1
    assert "hello" in said
    # Once the first has ended, the Run is free again.
    assert _claim(route) is None
    route.worker.gate = None
    assert "hello" in asyncio.run(_said(route, stream=stream))
    assert len(route.worker.calls) == 2


@pytest.mark.invariant("INV-RUN-13")
@pytest.mark.parametrize("stream", [True, False], ids=["streamed", "buffered"])
@pytest.mark.parametrize("status", ["completed", "failed", "cancelled", "expired"])
def test_a_run_that_has_ended_is_not_executed_again(route, status, stream):
    _run(route).status = StatusEnum(status)
    route.db.commit()

    refused = asyncio.run(_refusal(route, stream=stream))

    assert refused == (409, run_claim.TEXT_ENDED)
    assert route.worker.calls == []
    assert _claim(route) is None


@pytest.mark.invariant("INV-RUN-13")
def test_the_claim_of_a_worker_that_was_lost_runs_out(route):
    _hold(route)
    assert asyncio.run(_refusal(route)) == (409, RUN_ALREADY_EXECUTING)

    _hold(route, seen_at=int(time.time()) - lease.stall_seconds() - 5)
    assert "hello" in asyncio.run(_said(route))
    assert len(route.worker.calls) == 1
    assert _claim(route) is None


@pytest.mark.invariant("INV-RUN-13")
def test_a_request_renews_its_claim_while_it_executes(route, monkeypatch):
    monkeypatch.setattr(lease, "heartbeat_seconds", lambda: 0.02)

    async def go():
        route.worker.gate = asyncio.Event()
        first = asyncio.ensure_future(_said(route))
        await _until(lambda: route.worker.calls)
        holder = _claim(route)["holder"]
        _hold(route, seen_at=1, holder=holder)
        await _until(lambda: _claim(route)["seen_at"] > 1)
        route.worker.gate.set()
        await first

    asyncio.run(go())
    assert _claim(route) is None


@pytest.mark.invariant("INV-RUN-13")
def test_a_run_that_waits_for_its_client_is_handed_on_once_its_request_has_ended(
    route, monkeypatch
):
    """The client that was asked may answer before the request that asked it has ended."""
    _run(route).status = StatusEnum.pending_action
    route.db.commit()
    _hold(route)
    real, refused = run_claim.take, []

    def take(row):
        try:
            return real(row)
        except run_claim.Claimed:
            refused.append(1)
            if len(refused) == 2:  # the request that asked ends while this one waits
                ending = _run(route)
                ending.meta_data = {}
                route.db.commit()
            raise

    monkeypatch.setattr(run_claim, "take", take)

    assert "hello" in asyncio.run(_said(route))
    assert len(refused) == 2
    assert len(route.worker.calls) == 1


@pytest.mark.invariant("INV-RUN-13")
def test_a_run_that_is_held_while_it_executes_is_refused_at_once(route, monkeypatch):
    _run(route).status = StatusEnum.in_progress
    route.db.commit()
    _hold(route)
    monkeypatch.setattr(run_claim, "HANDOFF_WAIT_SECONDS", 30)
    started = time.monotonic()

    assert asyncio.run(_refusal(route)) == (409, RUN_ALREADY_EXECUTING)
    assert time.monotonic() - started < 10


@pytest.mark.invariant("INV-RUN-13")
def test_a_client_that_left_before_the_execution_began_holds_nothing(route):
    async def go():
        response = await route.ask()

        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            raise OSError("the client has gone")

        scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
        with pytest.raises(Exception):
            await response(scope, receive, send)

    asyncio.run(go())
    assert route.worker.calls == []
    assert _claim(route) is None


@pytest.mark.invariant("INV-RUN-13")
def test_the_claim_is_the_engines_alone(route):
    _hold(route)

    assert (
        answer(
            RunService().update_run,
            route.run,
            {EXECUTION_CLAIM_KEY: {"holder": "mine", "seen_at": 0}},
            user_id=route.owner,
        )[0]
        == 422
    )
    assert _claim(route)["holder"] == "another-request"
    read = RunService().retrieve_run(route.run, user_id=route.owner)
    assert EXECUTION_CLAIM_KEY not in read.meta_data


# --- a model that Core does not serve (GAP-160) ------------------------------------------------

UNSERVED = ["deepseek-ai/deepseek-flash", "DeepSeek-AI/DeepSeek-V3"]


@pytest.mark.invariant("INV-RUN-10")
@pytest.mark.parametrize("model", UNSERVED)
def test_a_model_that_is_not_served_is_refused_before_anything_runs(
    route, make, db, model
):
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.services.unserved_models import TEXT_UNSERVED

    before = _run(route)
    other = make.thread(make.db.get(User, route.owner))
    create = ValidationInterface.RunCreate(
        id="run_client_chosen",
        assistant_id=before.assistant_id,
        thread_id=other.id,
        created_at=0,
        expires_at=0,
        instructions="",
        model=model,
    )
    created = answer(RunService().create_run, create, user_id=route.owner)
    assert created == (422, TEXT_UNSERVED)
    assert db.query(Run).filter(Run.thread_id == other.id).count() == 0

    async def asks():
        body = route.router.StatefulCompletionRequest(
            model=model,
            thread_id=before.thread_id,
            message_id="message_any",
            run_id=route.run,
            assistant_id=before.assistant_id,
        )
        try:
            await route.router.completions(
                body, redis=MagicMock(spec=Redis), project_api_key=route.key
            )
        except HTTPException as refused:
            return refused.status_code, refused.detail
        return None

    assert asyncio.run(asks()) == (422, TEXT_UNSERVED)
    assert route.worker.calls == []
    row = _run(route)
    assert (row.status, row.model, _claim(route)) == (
        StatusEnum.queued,
        before.model,
        None,
    )
