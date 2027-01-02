"""What a request may do to a Run (specs/005-run-execution).

INV-RUN-13: a Run is executed by one inference request at a time, and never after it has ended.

PI-19 (its "only whole tool exchanges" part): every call in a context has its result, also where
a Run was cancelled or a tool was stopped before it wrote one.

The completions route is the real one and so is the database. Only its provider edge is replaced:
the worker that would call a model is a double that says what it is told to say.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import hashlib
import importlib
import importlib.util
import json
import threading
import time
from contextlib import aclosing
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from fastapi import HTTPException
from projectdavid_orm import Action, Assistant, Message, Run, Thread, User
from projectdavid_common import ValidationInterface
from projectdavid_orm.enums import StatusEnum
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionActor,
    RunExecutionEpoch,
)
from redis import Redis

from src.api.entities_api.clients import ollama_client
from src.api.entities_api.clients import unified_async_client as transport
from src.api.entities_api.clients.call_faults import is_passing
from src.api.entities_api.clients.inference_accounting_context import (
    InferenceIdentity,
    inference_accounting_scope,
)
from src.api.entities_api.harness import lease
from src.api.entities_api.orchestration.mixins.delegation_mixin import (
    TEXT_DELEGATION_STOPPED,
    DelegationMixin,
)
from src.api.entities_api.orchestration.mixins.file_search_mixin import (
    FileSearchMixin,
)
from src.api.entities_api.services import run_claim
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerService,
)
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.services.native_execution_service import (
    NativeExecutionService,
)
from src.api.entities_api.services.research_cleanup import remove_research_leftovers
from src.api.entities_api.services.run_metadata_policy import EXECUTION_CLAIM_KEY
from src.api.entities_api.services.runs_service import RunService
from src.api.entities_api.services.tool_exchanges import complete_tool_exchanges
from src.api.entities_api.utilities import safe_errors
from src.api.entities_api.utilities.safe_errors import (
    ACTION_OUTCOME_UNKNOWN,
    RESEARCH_NOT_AVAILABLE,
    RUN_ALREADY_EXECUTING,
    InsufficientManagedCredit,
)

from invariant_support import answer
from test_coding_condensation import (
    LOCAL,
    _bundle,
    _context,
    _new_engine,
    _store,
    _whole_exchanges,
)

ROUTER = "src.api.entities_api.routers.inference_router"
validator = ValidationInterface()


class _Worker:
    """The worker of a model: what the route hands a request to."""

    def __init__(self):
        self.calls = []
        self.gate = None  # an asyncio.Event that holds a call open until a test sets it
        self.says = [{"type": "content", "content": "hello"}]
        self.cancelled = False  # the engine ends a cancelled Run with a CancelledError

    async def process_conversation(self, **kwargs):
        self.calls.append(kwargs)
        if self.gate is not None:
            await self.gate.wait()
        for chunk in self.says:
            yield dict(chunk)
        if self.cancelled:
            raise asyncio.CancelledError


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
        # Starlette 0.41, which the API image pins, returns once it hears of the disconnect;
        # a later one raises where the send fails.
        with contextlib.suppress(Exception):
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

UNSERVED = {
    "deepseek-ai/deepseek-chat": "DeepSeek ended the model deepseek-chat on 2026-07-24",
    "DeepSeek-AI/DeepSeek-V3": "DeepSeek's own API (deepseek-ai/) has no model of this name",
}


@pytest.mark.invariant("INV-RUN-10")
@pytest.mark.parametrize("model", UNSERVED)
def test_a_model_that_is_not_served_is_refused_before_anything_runs(
    route, make, db, model
):
    from projectdavid_common import ValidationInterface

    def refused_in_words(answered):
        status, said = answered
        return status == 422 and said.startswith(UNSERVED[model])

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
    assert refused_in_words(created), created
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

    asked = asyncio.run(asks())
    assert refused_in_words(asked), asked
    assert route.worker.calls == []
    row = _run(route)
    assert (row.status, row.model, _claim(route)) == (
        StatusEnum.queued,
        before.model,
        None,
    )


# --- PI-19: every call that a context holds has its result --------------------------------------


def _call(*ids):
    calls = [
        {"id": i, "type": "function", "function": {"name": "f", "arguments": "{}"}}
        for i in ids
    ]
    return {"role": "assistant", "content": "", "tool_calls": calls}


def _result(call_id, content):
    return {"role": "tool", "tool_call_id": call_id, "content": content}


@pytest.mark.invariant("PI-19")
def test_each_call_is_answered_once_and_directly_after_the_message_that_made_it():
    user = {"role": "user", "content": "and now?"}
    none = ACTION_OUTCOME_UNKNOWN

    # one of two calls has no result
    assert complete_tool_exchanges([_call("a", "b"), _result("b", "B"), user]) == [
        _call("a", "b"),
        _result("a", none),
        _result("b", "B"),
        user,
    ]
    # a result stored after a later message moves to its call, and only the first counts
    late = [_call("a"), user, _result("a", "A"), _result("a", "again")]
    assert complete_tool_exchanges(late) == [_call("a"), _result("a", "A"), user]
    # a result that names no call answers the open call right before it
    nameless = [_call("a"), {"role": "tool", "content": "A"}]
    assert complete_tool_exchanges(nameless) == [_call("a"), _result("a", "A")]
    # an id that a later reply uses again belongs to that reply
    again = [_call("a"), _result("a", "1"), _call("a"), user]
    assert complete_tool_exchanges(again) == [
        _call("a"),
        _result("a", "1"),
        _call("a"),
        _result("a", none),
        user,
    ]
    # a result that answers no call that Core knows is left where it is
    stray = [_result("zz", "?"), user]
    assert complete_tool_exchanges(stray) == stray


@pytest.mark.invariant("PI-19")
def test_the_context_answers_the_call_that_a_cancelled_run_left_in_its_thread(db, make):
    """A Run that waits for its client stores the call; cancelled, or removed by the purge, it
    never gets a result, and the next Run of the thread reads the same history."""
    bundle = _bundle(db, make, model=LOCAL, declared=False)
    _store(db, bundle, "user", "book a flight")
    _store(db, bundle, "assistant", json.dumps(_call("call_w")["tool_calls"]))
    _store(db, bundle, "user", "never mind: what is the weather?")
    db.commit()
    engine = _new_engine(bundle)
    engine.model_name = "qwen/Qwen1_5-32B-Chat"
    engine.max_context_window = 16_384
    engine.threshold_percentage = 0.8
    history = asyncio.run(engine._native_exec.get_formatted_messages(bundle.thread.id))
    engine._message_cache = SimpleNamespace(
        get_history_sync=lambda thread_id: list(history),
        set_history_sync=lambda thread_id, messages: None,
    )

    context = _context(engine, bundle)

    _whole_exchanges(context)
    at = next(i for i, message in enumerate(context) if message.get("tool_calls"))
    assert context[at + 1] == _result("call_w", ACTION_OUTCOME_UNKNOWN)
    # what is stored is not changed: the thread holds the call as it was made
    stored = db.query(Message).filter(Message.thread_id == bundle.thread.id)
    assert [message.role for message in stored if message.role == "tool"] == []


@pytest.mark.invariant("PI-19")
def test_a_delegation_that_the_research_deadline_stops_records_its_result():
    results = []
    statuses = []

    class Native:
        async def create_action(self, **kwargs):
            return SimpleNamespace(id="act_delegation")

        async def retrieve_run(self, run_id):
            return SimpleNamespace(
                id=run_id,
                user_id="user_owner",
                model="openai/gpt-oss-120b",
                thread_id="thread_super",
                assistant_id="asst_super",
                meta_data={"delegated_model": "openai/gpt-oss-120b"},
            )

        async def update_action_status(self, action_id, status):
            statuses.append(status)

    class Supervisor(DelegationMixin):
        _native_exec = Native()

        async def create_ephemeral_worker_assistant(self):
            await asyncio.Event().wait()  # the worker never gets as far as a reply

        async def submit_tool_output(self, **kwargs):
            results.append(kwargs)

    async def go():
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.2):  # as the research tool deadline does
                async for _ in Supervisor().handle_delegate_research_task(
                    "thread_super",
                    "run_super",
                    "asst_super",
                    {"task": "find out"},
                    "call_delegate",
                    None,
                    inference_api_key="key",
                    project_david_api_key="key",
                ):
                    pass

    asyncio.run(go())

    assert [(r["tool_call_id"], r["content"], r["is_error"]) for r in results] == [
        ("call_delegate", TEXT_DELEGATION_STOPPED, True)
    ]
    assert results[0]["thread_id"] == "thread_super"
    assert statuses == ["failed"]


# --- INV-RUN-10: a buffered reply says why its Run failed ----------------------------------------


@pytest.mark.invariant("INV-RUN-10")
def test_a_buffered_reply_says_why_the_run_failed(route):
    """The engine writes a failure in ``content`` and ``code``; the buffered path read neither,
    and answered 500 ``Unknown error`` for a lack of credit too."""
    words = InsufficientManagedCredit().public_message
    route.worker.says = [
        {"type": "error", "content": words, "code": "insufficient_credit"}
    ]
    refused = asyncio.run(route.ask(stream=False))
    assert (refused.status_code, json.loads(refused.body)) == (
        402,
        {"detail": words, "code": "insufficient_credit"},
    )

    route.worker.says = [
        {"type": "error", "content": "The reply was cut off.", "code": "output_limit"}
    ]
    failed = asyncio.run(route.ask(stream=False))
    assert (failed.status_code, json.loads(failed.body)) == (
        500,
        {"detail": "The reply was cut off.", "code": "output_limit"},
    )


# --- INV-RUN-16: the events of a Run end --------------------------------------------------------


@pytest.mark.invariant("INV-RUN-16")
@pytest.mark.parametrize("ended", ["completed", "failed", "cancelled", "expired"])
def test_the_events_of_an_ended_run_end_and_are_read_off_the_event_loop(
    route, monkeypatch, ended
):
    """The stream never ended for a Run that had ended, and read the database on the loop."""
    runs_router = importlib.import_module("src.api.entities_api.routers.runs_router")
    row = _run(route)
    row.status = StatusEnum[ended]
    route.db.commit()
    threads = []
    read = RunService.retrieve_run

    def seen(self, run_id, **kwargs):
        threads.append(threading.current_thread())
        return read(self, run_id, **kwargs)

    monkeypatch.setattr(RunService, "retrieve_run", seen)

    async def still_there():
        return False

    async def go():
        response = await runs_router.stream_run_events(
            SimpleNamespace(is_disconnected=still_there),
            route.run,
            SimpleNamespace(user_id=route.owner),
        )
        return [event async for event in response.body_iterator]

    async def bounded():
        return await asyncio.wait_for(go(), 5)

    events = asyncio.run(bounded())

    assert [event["event"] for event in events] == [ended]
    assert json.loads(events[0]["data"]) == {"run_id": route.run, "status": ended}
    assert threads and all(t is not threading.main_thread() for t in threads)


# --- INV-RUN-15: a research deadline closes research and never cancels the Run --------------------


def _research_engine(kind, closed):
    """The real engine with a scripted research supervisor. Its deadline passes while the reader
    holds a frame: of a tool that goes on for ever, or of a model that does."""
    from test_agent_harness import _engine_class

    class Supervisor(_engine_class()):
        real_tools = True  # the engine's own _bounded_tool_calls

        async def stream(
            self, thread_id, message_id, run_id, assistant_id, model, **kwargs
        ):
            closed.append(self._research_force_synthesis)
            if len(closed) > 1:
                yield json.dumps({"type": "content", "content": "report"})
                yield json.dumps({"type": "status", "status": "complete"})
                return
            # what a research supervisor's worker sets when it builds the context
            self._research_output_role = "supervisor"
            soon = time.time() + 0.2
            self._research_budget = {
                # the tool batch of a supervisor has 90 seconds past the research deadline
                "deadline": soon - (90 if kind == "tool" else 0),
                "hard_deadline": soon + 210,
            }
            if kind == "tool":
                call = {"id": "call_1", "name": "perform_web_search", "arguments": {}}
                self.set_tool_response_state(True)
                self.set_function_call_state([call])
                return

            async def provider():
                yield {
                    "choices": [
                        {"index": 0, "delta": {"content": "so"}, "finish_reason": None}
                    ]
                }
                await asyncio.Event().wait()

            async for chunk in self._provider_deltas(provider(), run_id):
                yield json.dumps(chunk)

        async def process_tool_calls(self, **kwargs):
            yield json.dumps({"type": "status", "status": "searching"})
            await asyncio.Event().wait()  # goes on past the deadline

    return Supervisor


@pytest.mark.invariant("INV-RUN-15")
@pytest.mark.parametrize("kind", ["tool", "model"])
def test_a_research_deadline_that_passes_while_the_reader_is_busy_closes_research(
    db, make, kind
):
    """A timeout held around a yield cancelled whatever the task did: here the reader, so the
    engine cancelled the whole Run."""
    from test_agent_harness import _Cache

    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant)
    closed = []  # whether research was closed when each model call began
    engine = _research_engine(kind, closed)(
        assistant_id=assistant.id,
        thread_id=thread.id,
        assistant_cache_service=_Cache(False),
        assistant_config={},
    )
    engine.assistant_id = assistant.id
    frames = []

    async def go():
        async with aclosing(
            engine.process_conversation(
                thread.id, None, run.id, assistant.id, "model-x"
            )
        ) as stream:
            async for frame in stream:
                frame = json.loads(frame)
                frames.append(frame)
                if frame.get("status") == "searching" or frame.get("content") == "so":
                    await asyncio.sleep(0.5)  # a slow client, past the deadline

    asyncio.run(asyncio.wait_for(go(), 15))

    assert closed == [False, True]  # the next call synthesises
    assert frames[-1]["status"] == "complete"
    db.expire_all()
    assert db.get(Run, run.id).status == StatusEnum.completed


@pytest.mark.invariant("INV-RUN-20")
def test_a_call_that_continues_a_run_counts_from_the_turns_it_has_taken(db, make):
    """A chat's continuation read a Run without its count and started again at zero."""
    from test_agent_harness import _Cache, _engine_class

    owner = make.user()
    assistant = make.assistant(owner)

    def continued(turns_taken):
        thread = make.thread(owner)  # a thread has one active Run at a time
        run = make.run(owner, thread, assistant)
        run.current_turn = turns_taken
        db.commit()
        engine = _engine_class()(
            assistant_id=assistant.id,
            thread_id=thread.id,
            assistant_cache_service=_Cache(False),
            assistant_config={},
        )
        engine.assistant_id = assistant.id
        engine.script = ["answer"]
        engine.played = []

        async def go():
            async for _ in engine.process_conversation(
                thread.id, None, run.id, assistant.id, "model-x", max_turns=3
            ):
                pass

        asyncio.run(go())
        db.expire_all()
        return engine.played, db.get(Run, run.id)

    played, run = continued(2)
    assert played == ["answer"] and run.current_turn == 3
    for user_id in (None, owner.id):
        assert RunService().retrieve_run(run.id, user_id=user_id).current_turn == 3

    played, run = continued(3)
    assert played == [] and run.status == StatusEnum.failed


@pytest.mark.invariant("INV-RUN-10")
def test_a_timeout_outside_research_is_not_told_as_a_research_deadline(db, make):
    """A provider's timeout of any Run was reported as "Research synthesis deadline exceeded"."""
    from test_agent_harness import _Cache, _engine_class

    class Timed(_engine_class()):
        async def stream(self, *args, **kwargs):
            raise TimeoutError("socket timed out")
            yield

    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant)
    engine = Timed(
        assistant_id=assistant.id,
        thread_id=thread.id,
        assistant_cache_service=_Cache(False),
        assistant_config={},
    )
    engine.assistant_id = assistant.id

    async def go():
        return [
            json.loads(frame)
            async for frame in engine.process_conversation(
                thread.id, None, run.id, assistant.id, "model-x"
            )
        ]

    frames = asyncio.run(go())

    errors = [frame for frame in frames if frame.get("type") == "error"]
    assert errors and "research" not in errors[0]["content"].lower()
    db.expire_all()
    assert db.get(Run, run.id).status == StatusEnum.failed


UNREAD = "https://nobody.example/never-read"
#: Every worker, one model of each, as the proofs of the replies' ends play them; and those that
#: cannot run research at all, which refuse it.
replies = importlib.import_module("test_coding_reply_ends")
UNJUDGED = {"nvidia", "servicenow", "vllm"}


@pytest.mark.invariant("INV-RUN-15")
@pytest.mark.parametrize("kind", sorted(replies.MODELS))
def test_a_research_report_that_cites_nothing_read_never_completes_a_run(
    db, make, monkeypatch, kind
):
    """On the Default, Hermes, Llama and Ollama workers an answer at once, with no delegation and
    an address that nobody read, completed the Run; NVIDIA, ServiceNow and vLLM ran an ordinary
    reply where research was asked for."""
    made = replies.condensing._bundle

    def bundle(*args, **kwargs):
        research = made(*args, **kwargs)
        research.assistant.deep_research = True
        return research

    monkeypatch.setattr(replies.condensing, "_bundle", bundle)
    # The research supervisor is asked with its caller's key, on a local server too.
    monkeypatch.setattr(replies, "LOCAL", set())
    script = [replies.said(f"It is 42, see {UNREAD}")] * 8

    seen = replies.play(db, make, monkeypatch, kind, script, coding=False)

    assert seen.run.status == "failed"
    assert UNREAD not in replies.model_calls._words(seen.said)
    assert [m for m in seen.thread if m.role == "assistant"] == []
    if kind in UNJUDGED:
        assert seen.calls == []
        assert seen.run.error == RESEARCH_NOT_AVAILABLE
    else:
        assert seen.run.error == "Research made no usable progress after two recovery attempts"


@pytest.mark.invariant("INV-RUN-15")
@pytest.mark.parametrize("kind", ["default", "hermes", "llama", "ollama"])
def test_a_research_report_that_cites_a_page_read_is_stored_by_the_engine_once(
    db, make, monkeypatch, kind
):
    """The workers that now leave their report to the engine still finish a good one."""
    read = "https://read.example/page"
    made = replies.condensing._bundle

    def bundle(*args, **kwargs):
        research = made(*args, **kwargs)
        research.assistant.deep_research = True
        return research

    async def research_control(self, run_id, **kwargs):
        now = time.time()
        return {
            "cancelled": False,
            "closed": False,
            "reason": None,
            "deadline": now + 300,
            "hard_deadline": now + 510,
            "evidence": [hashlib.sha256(read.encode()).hexdigest()],
            "inventory": [],
        }

    native = importlib.import_module(
        "src.api.entities_api.services.native_execution_service"
    )
    monkeypatch.setattr(
        native.NativeExecutionService, "research_control", research_control
    )
    monkeypatch.setattr(replies.condensing, "_bundle", bundle)
    monkeypatch.setattr(replies, "LOCAL", set())
    script = [replies.said(f"It is 42, see {read}")] * 8

    seen = replies.play(db, make, monkeypatch, kind, script, coding=False)

    assert seen.run.status == "completed", seen.run.error
    assert len(seen.calls) == 2  # the draft, then the synthesis without tools
    stored = [m.content for m in seen.thread if m.role == "assistant"]
    assert stored == [f"It is 42, see {read}"]
    assert replies.model_calls._words(seen.said) == f"It is 42, see {read}"


# --- INV-RUN-14: a Run's own settings are applied or refused -------------------------------------


def _admit(db, make, *, model="together-ai/some-lab/coder-1", assistant_of=None, **asked):
    owner = make.user()
    thread = make.thread(owner)
    assistant = make.assistant(owner, model=model)
    for name, value in (assistant_of or {}).items():
        setattr(assistant, name, value)
    db.commit()
    request = validator.RunCreate(
        id="run_chosen_by_client",
        assistant_id=assistant.id,
        thread_id=thread.id,
        created_at=0,
        expires_at=0,
        **asked,
    )
    created = RunService().create_run(request, user_id=owner.id)
    db.expire_all()
    return db.get(Run, created.id), created


def _refused(db, make, **kwargs):
    before = db.query(Run).count()
    with pytest.raises(HTTPException) as refusal:
        _admit(db, make, **kwargs)
    assert refusal.value.status_code == 422
    assert db.query(Run).count() == before
    return refusal.value.detail


@pytest.mark.invariant("INV-RUN-14")
@pytest.mark.parametrize(
    "asked",
    [
        {"max_prompt_tokens": 2000},
        {"tool_choice": "required"},
        {"response_format": "json_object"},
        {"truncation_strategy": "disabled"},
        {"tool_resources": {"code_interpreter": {"file_ids": ["file_x"]}}},
        {"temperature": 3.0},
        {"top_p": -0.1},
        {"max_completion_tokens": 0},
    ],
    ids=lambda asked: next(iter(asked)),
)
def test_a_run_setting_that_core_cannot_apply_is_refused(db, make, asked):
    """Each was accepted and had no effect."""
    assert next(iter(asked)) in _refused(db, make, **asked)


#: Managed models by whether a Run's sampling reaches them.
SAMPLED = ("bedrock/qwen.qwen3-next-80b-a3b", "bedrock/openai.gpt-oss-120b-1:0")
FIXED = ("bedrock/global.moonshotai.kimi-k3.1", "bedrock/global.amazon.ergo-1.0")


@pytest.mark.invariant("INV-RUN-14")
@pytest.mark.parametrize("name", ["temperature", "top_p"])
def test_sampling_is_refused_on_a_model_that_takes_none(db, make, name):
    for model in FIXED:
        assert name in _refused(db, make, model=model, **{name: 0.2})


@pytest.mark.invariant("INV-RUN-14")
@pytest.mark.parametrize("model", SAMPLED)
def test_a_managed_model_that_takes_sampling_records_the_runs(db, make, model):
    """A request that set either was refused: the managed routes sent none."""
    row, read = _admit(db, make, model=model, temperature=0.2, top_p=0.5)

    assert (row.temperature, row.top_p) == (0.2, 0.5)
    assert (read.temperature, read.top_p) == (0.2, 0.5)
    # Bedrock documents 0 to 1: more is refused here, not by the provider mid-Run
    assert "temperature" in _refused(db, make, model=model, temperature=1.5)


@pytest.mark.invariant("INV-RUN-14")
def test_a_run_records_what_its_models_are_asked_with(db, make):
    """It recorded 0.7 and 0.9 whatever the Assistant said, and a cap that nothing applied."""
    own = {"temperature": 0.4, "top_p": 0.8}

    # what the released SDKs send whether or not their caller set it
    row, read = _admit(
        db,
        make,
        assistant_of=own,
        temperature=1.0,
        top_p=1.0,
        tool_choice="none",
        max_completion_tokens=1000,
        max_prompt_tokens=500,
        parallel_tool_calls=False,
    )

    assert (row.temperature, row.top_p) == (0.4, 0.8)
    assert (row.max_completion_tokens, row.max_prompt_tokens) == (None, None)
    assert (row.tool_choice, row.parallel_tool_calls) == ("auto", True)
    assert (read.temperature, read.tool_choice) == (0.4, "auto")

    row, _ = _admit(db, make, assistant_of=own)  # nothing named: the Assistant's
    assert (row.temperature, row.top_p) == (0.4, 0.8)

    row, read = _admit(
        db, make, assistant_of=own, temperature=0.2, max_completion_tokens=64
    )
    assert (row.temperature, row.top_p, row.max_completion_tokens) == (0.2, 0.8, 64)
    assert read.max_completion_tokens == 64


@pytest.mark.invariant("INV-RUN-14")
def test_a_run_on_a_managed_model_records_no_sampling_that_no_call_sends(db, make):
    """It recorded the Assistant's temperature and top_p, which no managed call carried. A model
    that takes them is now sent what the Run records, and the Run of one that sets its own
    records none (GAP-243)."""
    own = {"temperature": 0.4, "top_p": 0.8}
    for model in FIXED:
        row, read = _admit(db, make, model=model, assistant_of=own)
        assert (row.temperature, row.top_p) == (None, None)
        assert (read.temperature, read.top_p) == (1.0, 1.0)

    for model in SAMPLED:
        row, _ = _admit(db, make, model=model, assistant_of=own)
        assert (row.temperature, row.top_p) == (0.4, 0.8)
        # the untouched 1 of an Assistant leaves the model its own default
        row, _ = _admit(db, make, model=model)
        assert (row.temperature, row.top_p) == (None, None)
        # and no more than the model takes is recorded
        row, _ = _admit(db, make, model=model, assistant_of={"temperature": 1.6})
        assert row.temperature == 1.0


@pytest.mark.invariant("INV-RUN-14")
@pytest.mark.parametrize("kind", sorted(replies.MODELS))
def test_every_worker_asks_its_model_with_the_runs_settings(
    db, make, monkeypatch, kind
):
    """The workers took the Assistant's sampling and asked for the model's own cap, so a caller
    could not bound what a Run costs."""
    made = replies.condensing._bundle

    def bundle(*args, **kwargs):
        own = made(*args, **kwargs)
        own.run.temperature, own.run.top_p = 0.3, 0.5
        own.run.max_completion_tokens = 64
        return own

    monkeypatch.setattr(replies.condensing, "_bundle", bundle)

    seen = replies.play(db, make, monkeypatch, kind, [], coding=False)

    body = seen.calls[0]
    options = body.get("options") or body
    sent = {
        "temperature": options.get("temperature"),
        "top_p": options.get("top_p"),
        "cap": options.get("max_tokens")
        or options.get("max_completion_tokens")
        or options.get("num_predict"),
    }
    assert sent == {"temperature": 0.3, "top_p": 0.5, "cap": 64}


@pytest.mark.invariant("INV-RUN-14")
def test_a_run_under_way_at_the_upgrade_keeps_to_its_assistants_values(
    db, make, code_root
):
    """An older engine applied none of a Run's row, which recorded what the client sent."""
    owner = make.user()
    thread = make.thread(owner)
    assistant = make.assistant(owner)
    waiting, ended = (make.run(owner, thread, assistant) for _ in range(2))
    waiting.status, ended.status = StatusEnum.pending_action, StatusEnum.completed
    for run in (waiting, ended):
        run.temperature, run.top_p, run.max_completion_tokens = 1.0, 1.0, 1000
    db.commit()
    path = (
        code_root / "apps/core/migrations/versions"
        "/00f5cdadec88_runs_in_flight_keep_their_assistants_settings.py"
    )
    spec = importlib.util.spec_from_file_location("migration_00f5cdadec88", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    with db.get_bind().begin() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
    db.expire_all()

    assert (waiting.temperature, waiting.top_p) == (None, None)
    assert waiting.max_completion_tokens is None
    assert (ended.temperature, ended.top_p, ended.max_completion_tokens) == (
        1.0,
        1.0,
        1000,
    )


@pytest.mark.invariant("INV-RUN-14")
def test_a_run_without_sampling_values_sends_none_of_the_read_models_fill_ins(
    db, make, monkeypatch
):
    """The public read model puts 0.7 and 0.9 where a Run records nothing; the engine read it, so
    an Assistant that names no values was sent these."""
    made = replies.condensing._bundle

    def bundle(*args, **kwargs):
        own = made(*args, **kwargs)
        own.assistant.temperature, own.assistant.top_p = None, None
        own.run.temperature, own.run.top_p = None, None
        db.commit()
        return own

    monkeypatch.setattr(replies.condensing, "_bundle", bundle)

    seen = replies.play(db, make, monkeypatch, "qwen", [], coding=False)

    body = seen.calls[0]
    options = body.get("options") or body
    assert options.get("top_p") != 0.9
    assert options.get("temperature") != 0.7


@pytest.mark.invariant("INV-RUN-14")
def test_a_runs_file_search_searches_the_stores_that_it_records(db, make):
    """``tool_resources`` were stored and read by nothing."""
    own = {"file_search": {"vector_store_ids": ["vs_own"]}}
    named = {"file_search": {"vector_store_ids": ["vs_run"]}}
    cases = [
        ({}, own),
        ({"tool_resources": named}, named),
        ({"tool_resources": {}}, {"file_search": {"vector_store_ids": []}}),
    ]
    for asked, recorded in cases:
        row, _ = _admit(db, make, assistant_of={"tool_resources": own}, **asked)
        assert row.tool_resources == recorded

        searched = asyncio.run(
            FileSearchMixin._resolve_vector_store_ids(
                SimpleNamespace(
                    _run_settings={"tool_resources": row.tool_resources},
                    assistant_cache=SimpleNamespace(
                        retrieve=AsyncMock(return_value={"tool_resources": own})
                    ),
                ),
                row.assistant_id,
            )
        )

        assert searched == recorded["file_search"]["vector_store_ids"]
    malformed = {"file_search": {"vector_store_ids": "vs_run"}}
    assert "tool_resources" in _refused(db, make, tool_resources=malformed)


@pytest.mark.invariant("INV-RUN-14")
def test_a_runs_cap_bounds_its_research_workers_too(db, make):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    supervisor = SimpleNamespace(
        _batfish_owner_user_id=owner.id,
        _run_settings={"max_completion_tokens": 64},
        _native_exec=NativeExecutionService(),
    )

    child = asyncio.run(
        DelegationMixin.create_ephemeral_run(supervisor, assistant.id, thread.id)
    )

    db.expire_all()
    assert db.get(Run, child.id).max_completion_tokens == 64


# --- INV-RUN-17: a failure's code follows from its type ----------------------------------------


def _errors(said):
    frames = [json.loads(f[6:]) for f in said.split("\n") if f.startswith("data: {")]
    return [(f["content"], f.get("code")) for f in frames if f.get("type") == "error"]


@pytest.mark.invariant("INV-RUN-17")
@pytest.mark.parametrize(
    "status,body,code",
    [
        (401, "", "provider_config_error"),
        (403, "", "provider_config_error"),
        (404, "", "provider_config_error"),
        (
            400,
            '{"error": {"code": "context_length_exceeded"}}',
            "context_window_exceeded",
        ),
        # What a server writes is no code.
        (400, '{"error": {"message": "max_tokens over the context window"}}', None),
        (500, '{"error": {"code": "context_length_exceeded"}}', None),
    ],
    ids=["401", "403", "404", "too-long", "words", "500"],
)
def test_a_providers_refusal_carries_the_code_that_its_status_says(
    db, make, monkeypatch, status, body, code
):
    refusal = replies.said(status=status, text=body)

    seen = replies.play(db, make, monkeypatch, "default", [refusal], coding=False)

    ((words, given),) = _errors(seen.said)
    assert given == code, words
    assert seen.run.status == "failed"
    assert "over the context window" not in words + str(seen.run.error)


@pytest.mark.invariant("INV-RUN-17")
@pytest.mark.parametrize(
    "coding,words", [(True, "REPLY_CUT_OFF"), (False, "EMPTY_REPLY")]
)
def test_a_run_that_fails_for_replies_cut_off_at_the_limit_says_so(
    db, make, monkeypatch, coding, words
):
    cut = replies.said(thinks="Let me think", finish="length")

    seen = replies.play(
        db, make, monkeypatch, "default", [cut, cut], coding=coding
    )

    assert _errors(seen.said) == [
        (getattr(safe_errors, words), "output_limit_exceeded")
    ]
    assert seen.run.error == getattr(safe_errors, words)


@pytest.mark.invariant("INV-RUN-17")
def test_no_code_is_read_off_the_words_of_an_exception(db, make, monkeypatch):
    # An empty reply that ended as it should is no lack of output budget.
    empty = replies.said(thinks="Let me think", finish="stop")
    seen = replies.play(db, make, monkeypatch, "default", [empty, empty], coding=False)

    assert _errors(seen.said) == [(safe_errors.EMPTY_REPLY, None)]
    for text in ("max_tokens", "(length)", "context_window", "model_length"):
        assert safe_errors.terminal_error_code(RuntimeError(text)) is None, text


@pytest.mark.invariant("INV-RUN-15")
def test_the_managed_gpt_oss_worker_runs_research_with_cores_credential(
    db, make, monkeypatch, tmp_path
):
    """It asked for the caller's provider key, which a managed route never has, so the Run failed
    before its first model call."""
    managed = importlib.import_module("test_inference_accounting")
    read = "https://read.example/page"
    made = replies.condensing._bundle

    def bundle(*args, **kwargs):
        research = made(*args, **kwargs)
        research.assistant.deep_research = True
        return research

    async def research_control(self, run_id, **kwargs):
        now = time.time()
        return {
            "cancelled": False,
            "closed": False,
            "reason": None,
            "deadline": now + 300,
            "hard_deadline": now + 510,
            "evidence": [hashlib.sha256(read.encode()).hexdigest()],
            "inventory": [],
        }

    native = importlib.import_module(
        "src.api.entities_api.services.native_execution_service"
    )
    monkeypatch.setattr(
        native.NativeExecutionService, "research_control", research_control
    )
    monkeypatch.setattr(replies.condensing, "_bundle", bundle)
    # A managed reply is delivered only with the provider's final usage.
    whole = replies._frames
    usage = {
        "prompt_tokens": 90,
        "completion_tokens": 9,
        "total_tokens": 99,
        "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
        "completion_tokens_details": {"reasoning_tokens": 0},
    }
    final = {"id": "resp-1", "object": "chat.completion.chunk", "choices": []}
    frame = f"data: {json.dumps(final | {'usage': usage})}\n\n"
    monkeypatch.setattr(
        replies,
        "_frames",
        lambda *args: whole(*args).replace("data: [DONE]", frame + "data: [DONE]"),
    )

    seen = managed._managed_run(
        db,
        make,
        monkeypatch,
        tmp_path,
        model=managed.GPT_OSS,
        script=[replies.said(f"It is 42, see {read}")] * 8,
    )

    assert seen.run.status == "completed", seen.run.error
    assert len(seen.calls) == 2  # the draft, then the synthesis without tools
    stored = [m.content for m in seen.thread if m.role == "assistant"]
    assert stored == [f"It is 42, see {read}"]
    db.expire_all()
    assert db.get(Run, seen.bundle.run.id).meta_data["delegated_model"] == managed.GPT_OSS


# --- INV-RUN-18: a call that Core runs is not the client's ----------------------------------------


@pytest.mark.invariant("INV-RUN-18")
def test_a_call_of_an_mcp_server_is_not_the_clients_to_answer_while_core_runs_it(
    db, make, session_factory
):
    """The pending list offered it, so a polling client could run and answer it too."""
    from projectdavid_orm.projectdavid_orm.models import AssistantMcpTool
    from src.api.entities_api.orchestration.mixins.consumer_tool_handlers_mixin import (
        ConsumerToolHandlersMixin,
    )
    from src.api.entities_api.services.actions_service import (
        TEXT_CORE_RUNS_IT,
        ActionService,
    )
    from src.api.entities_api.services.mcp_registration_service import (
        McpRegistrationService,
    )
    from src.api.entities_api.services.message_service import MessageService
    from src.api.entities_api.orchestration.tool_abi import ToolResultEnvelope

    owner = make.user()
    thread = make.thread(owner)
    assistant = make.assistant(owner)
    run = make.run(owner, thread, assistant, status="in_progress")
    server = McpRegistrationService(session_factory=session_factory).register_server(
        validator.McpServerRegistrationCreate(
            name="tools", url="https://mcp.example.com/mcp"
        ),
        user_id=owner.id,
    )
    db.add(
        AssistantMcpTool(
            id="amt_core00001",
            assistant_id=assistant.id,
            registration_id=server.id,
            remote_name="lookup",
            canonical_id=f"{server.id}:lookup",
            provider_name="mcp_lookup",
            enabled=True,
        )
    )
    db.commit()
    refused: list = []
    listed: list = []

    def tool_output(**named):
        return MessageService().submit_tool_output(
            validator.MessageCreate(
                thread_id=thread.id,
                assistant_id=assistant.id,
                role="tool",
                content="the client's answer",
                **named,
            ),
            user_id=owner.id,
        )

    class Sessions:
        async def execute(self, **_):
            # While Core runs the tool, a client does what it does with its own calls.
            (action,) = ActionService().get_actions_by_status(run.id, "processing")
            listed.extend(
                ActionService().get_pending_actions(run.id, user_id=owner.id)
            )
            for write in (
                lambda: ActionService().update_action_status(
                    action.id,
                    validator.ActionUpdate(status="completed", result={}),
                    user_id=owner.id,
                ),
                lambda: ActionService().delete_action(action.id, user_id=owner.id),
                lambda: tool_output(tool_call_id="call_1"),
                lambda: tool_output(tool_id=action.id),
            ):
                with pytest.raises(HTTPException) as refusal:
                    write()
                refused.append((refusal.value.status_code, refusal.value.detail))
            return ToolResultEnvelope.from_legacy_result("three issues")

    class Engine(ConsumerToolHandlersMixin):
        _native_exec = NativeExecutionService()

        async def _resolve_authorized_consumer_tool_names(self, assistant_id):
            return {"mcp_lookup", "f"}

        def _get_mcp_tool_executor(self, name):
            return object() if name == "mcp_lookup" else None

        def _mcp_run_session_manager(self):
            return Sessions()

    def hand_over(name, call_id):
        async def go():
            return [
                item
                async for item in Engine()._handover_to_consumer(
                    thread.id,
                    assistant.id,
                    {"name": name, "arguments": {}},
                    run.id,
                    tool_call_id=call_id,
                )
            ]

        return asyncio.run(go())

    assert hand_over("mcp_lookup", "call_1") == []

    assert listed == []
    assert refused == [(409, TEXT_CORE_RUNS_IT)] * 4
    db.expire_all()
    (done,) = db.query(Action).filter(Action.run_id == run.id).all()
    assert done.status == "completed"
    outputs = [m.content for m in db.query(Message).filter_by(thread_id=thread.id)]
    assert outputs == ["three issues"]

    # A call of the client's own is listed, and its owner marks and answers it as before.
    hand_over("f", "call_2")
    (mine,) = ActionService().get_pending_actions(run.id, user_id=owner.id)
    ActionService().update_action_status(
        mine["action_id"],
        validator.ActionUpdate(status="processing"),
        user_id=owner.id,
    )
    tool_output(tool_id=mine["action_id"], tool_call_id="call_2")
    ActionService().update_action_status(
        mine["action_id"],
        validator.ActionUpdate(status="completed"),
        user_id=owner.id,
    )


# --- INV-RUN-23: a client's call keeps its first answer -------------------------------------------

ANSWERED = "This tool call already has an answer; the first one counts."


class _Client:
    """Programs of one customer that answer the calls of a Run over HTTP."""

    def __init__(self, make):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.entities_api.dependencies import get_api_key, get_redis
        from src.api.entities_api.routers import api_router

        self.make, self.owner = make, make.user()
        self.thread, self.assistant = make.thread(self.owner), make.assistant(
            self.owner
        )
        self.cached: list = []
        app = FastAPI()
        app.include_router(api_router, prefix="/v1")
        app.dependency_overrides[get_api_key] = lambda: SimpleNamespace(
            user_id=self.owner.id, is_protected=False
        )
        app.dependency_overrides[get_redis] = lambda: self
        self.http = TestClient(app)

    async def rpushx(self, key, payload):
        """The thread's list in Redis, which holds something."""
        self.cached.append(json.loads(payload)["content"])
        return len(self.cached)

    def call(self, call_id="call_1", **row):
        """A call of the customer's own function that a Run waits for; its Action."""
        run = self.make.run(
            self.owner, self.thread, self.assistant, status="action_required"
        )
        action = self.make.action(run)
        action.tool_call_id, action.tool_name = call_id, "lookup"
        action.status, action.function_args = "pending", {"city": "Accra"}
        for name, value in row.items():
            setattr(action, name, value)
        self.make.db.commit()
        return action

    def answers(self, content, **named):
        return self.http.post(
            "/v1/messages/tools",
            json={
                "thread_id": self.thread.id,
                "assistant_id": self.assistant.id,
                "role": "tool",
                "content": content,
                **named,
            },
        )

    def writes(self, action, status, result=None):
        return self.http.put(
            f"/v1/actions/{action.id}", json={"status": status, "result": result}
        )

    def record(self, action):
        """What Core keeps of the call: its state and its result."""
        kept = self.http.get(f"/v1/actions/{action.id}").json()
        return kept["status"], kept["result"]

    def stored(self, db):
        db.expire_all()
        return (
            db.query(Message)
            .filter(Message.thread_id == self.thread.id, Message.role == "tool")
            .order_by(Message.sequence_no)
            .all()
        )


@pytest.mark.invariant("INV-RUN-23")
@pytest.mark.parametrize("named", ["record", "call", "both"])
def test_a_call_keeps_its_first_answer(db, make, named):
    """Two answers to one call stood in the thread, and whoever came second was told that its
    answer counts."""
    client = _Client(make)
    action = client.call()
    names = {"tool_id": action.id, "tool_call_id": "call_1"}
    if named != "both":
        names.pop("tool_call_id" if named == "record" else "tool_id")

    first = client.answers("sunny", **names)
    assert first.status_code == 200, first.text
    second = client.answers("rainy", **names)
    assert (second.status_code, second.json()["detail"]) == (409, ANSWERED)
    # The same one again, as when the reply to the first request was lost, adds nothing.
    again = client.answers("sunny", **names)
    assert (again.status_code, again.json()["id"]) == (200, first.json()["id"])
    (kept,) = client.stored(db)
    assert (kept.content, client.cached) == ("sunny", ["sunny"])
    # However the client named the call, its answer carries both of the names.
    assert (kept.tool_id, kept.tool_call_id) == (action.id, "call_1")
    assert client.answers("rainy", tool_id=action.id).status_code == 409
    assert client.answers("rainy", tool_call_id="call_1").status_code == 409


@pytest.mark.invariant("INV-RUN-23")
def test_each_call_has_an_answer_of_its_own(db, make):
    """Models name the calls of every reply alike, and a client need not know those names."""
    client = _Client(make)
    earlier = client.call("call_0", triggered_at=datetime(2026, 12, 30, 9, 0, 0))
    assert client.answers("one", tool_call_id="call_0").status_code == 200
    later = client.call("call_0", triggered_at=datetime(2026, 12, 30, 9, 0, 1))
    assert client.answers("two", tool_call_id="call_0").status_code == 200
    assert client.answers("one", tool_id=earlier.id).status_code == 200
    assert [(m.tool_id, m.content) for m in client.stored(db)] == [
        (earlier.id, "one"),
        (later.id, "two"),
    ]

    # Two calls of one reply, the second answered first, each by its record alone.
    a, b = client.call("call_a"), client.call("call_b")
    assert client.answers("B", tool_id=b.id).status_code == 200
    assert client.answers("A", tool_id=a.id).status_code == 200
    late = client.stored(db)[2:]
    said = [_result(message.tool_call_id, message.content) for message in late]
    assert complete_tool_exchanges([_call("call_a", "call_b"), *said])[1:] == [
        _result("call_a", "A"),
        _result("call_b", "B"),
    ]

    # An output that answers no call of a Run is kept as it comes, twice if it comes twice.
    for _ in range(2):
        assert client.answers("noted", tool_call_id="call_other").status_code == 200
    assert [m.content for m in client.stored(db)[4:]] == ["noted", "noted"]


@pytest.mark.invariant("INV-RUN-23")
def test_a_call_of_another_thread_is_no_call_of_this_one(db, make):
    """Nor is it told apart from one that does not exist, whoever's it is."""
    victim, client = _Client(make), _Client(make)
    theirs = victim.call()
    assert victim.answers("secret", tool_id=theirs.id).status_code == 200
    for named in ({"tool_id": theirs.id}, {"tool_call_id": "call_1"}):
        for content in ("secret", "guess"):
            answered = client.answers(content, **named)
            assert answered.status_code == 200, answered.text
            assert answered.json()["thread_id"] == client.thread.id
    assert [m.content for m in victim.stored(db)] == ["secret"]
    assert len(client.stored(db)) == 4


@pytest.mark.invariant("INV-RUN-23")
@pytest.mark.parametrize("end", ["completed", "failed"])
def test_the_record_of_an_answered_call_keeps_its_end(db, make, end):
    """The second program marked the call as its own again, and its result took the place of the
    first one's."""
    client = _Client(make)
    action = client.call()
    assert client.writes(action, "processing").status_code == 200
    assert client.answers("sunny", tool_id=action.id).status_code == 200
    # Answered, so nobody begins it again, before its client has said how it ended.
    for claim in ("processing", "pending"):
        refused = client.writes(action, claim)
        assert (refused.status_code, refused.json()["detail"]) == (409, ANSWERED)
    ended = client.writes(action, end, {"degrees": 21})
    assert (ended.status_code, ended.json()["status"]) == (200, end)
    assert (ended.json()["processed_at"] is not None) is (end == "completed")

    other = "failed" if end == "completed" else "completed"
    for status, result in (
        ("processing", None),
        (other, None),
        (other, {"degrees": 21}),
        (end, {"degrees": 4}),
    ):
        assert client.writes(action, status, result).status_code == 409, (
            status,
            result,
        )
    for result in (None, {"degrees": 21}):  # said again: nothing changes
        again = client.writes(action, end, result)
        assert (again.status_code, again.json()) == (200, ended.json())
    assert client.record(action) == (end, {"degrees": 21})


@pytest.mark.invariant("INV-RUN-23")
def test_a_completed_call_is_begun_again_by_nobody(db, make):
    """Also where its client kept the result with the record and handed in no message."""
    client = _Client(make)
    action = client.call()
    assert client.writes(action, "completed").status_code == 200
    assert client.writes(action, "processing").status_code == 409
    # The result may follow; it takes no other's place.
    assert client.writes(action, "completed", {"degrees": 21}).status_code == 200
    assert client.writes(action, "completed", {"degrees": 4}).status_code == 409
    assert client.record(action) == ("completed", {"degrees": 21})


@pytest.mark.invariant("INV-RUN-23")
@pytest.mark.parametrize("given_up", ["failed", "expired", "cancelled"])
def test_a_call_that_nobody_answered_is_still_its_clients(db, make, given_up):
    client = _Client(make)
    action = client.call()
    assert client.writes(action, given_up, {"error": "lost"}).status_code == 200
    assert client.writes(action, "processing").status_code == 200
    assert client.answers("sunny", tool_id=action.id).status_code == 200
    assert client.writes(action, "completed").status_code == 200
    assert client.record(action) == ("completed", None)


@pytest.mark.invariant("INV-RUN-23")
def test_what_the_engine_writes_is_not_a_clients(db, make):
    """The engine records its own calls, and says how one of them went as often as it has to."""
    from src.api.entities_api.services.actions_service import ActionService

    client = _Client(make)
    action = client.call()
    for status in ("completed", "failed"):
        ActionService().update_action_status(
            action.id, validator.ActionUpdate(status=status)
        )
        assert client.record(action)[0] == status


@pytest.mark.invariant("INV-RUN-06")
@pytest.mark.parametrize("order", ["asc", "desc"])
def test_a_run_list_that_has_more_is_read_on_from_its_last_run(db, make, order):
    """``GET /v1/runs`` and a thread's runs answered ``has_more`` and took no cursor."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.entities_api.dependencies import get_api_key, get_db
    from src.api.entities_api.routers import api_router

    owner, other = make.user(), make.user()
    thread, elsewhere = make.thread(owner), make.thread(owner)
    assistant = make.assistant(owner)

    def run_at(second, *, of=thread):
        return make.run(
            owner, of, assistant, status="completed", created_at=second
        ).id

    # Two Runs of one second, so their ids decide which comes first.
    here = {run_at(second): second for second in (10, 20, 20, 30, 40)}
    there = {run_at(20, of=elsewhere): 20}
    foreign = make.run(other, make.thread(other), make.assistant(other)).id

    app = FastAPI()
    app.include_router(api_router, prefix="/v1")
    app.dependency_overrides[get_api_key] = lambda: SimpleNamespace(user_id=owner.id)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    def listed(path, **params):
        return client.get(path, params={"order": order, **params})

    def read(path, **params):
        seen, after = [], {}
        # Bounded, so a list that answers its first page again fails instead of spinning.
        for _ in range(len(here | there)):
            page = listed(path, limit=2, **params, **after)
            assert page.status_code == 200, page.text
            seen += [run["id"] for run in page.json()["data"]]
            if not page.json()["has_more"]:
                break
            after = {"after": page.json()["last_id"]}
        return seen

    def ordered(runs):
        return sorted(runs, key=lambda i: (runs[i], i), reverse=order == "desc")

    of_thread = f"/v1/threads/{thread.id}/runs"
    assert read("/v1/runs") == ordered(here | there)
    assert read(of_thread) == ordered(here)
    assert read("/v1/runs", thread_id=thread.id) == ordered(here)
    # A cursor that is not a Run of the caller's list is refused, another's like a made-up one.
    for path, cursor in (
        ("/v1/runs", foreign),
        ("/v1/runs", "run_nobody"),
        (of_thread, next(iter(there))),
    ):
        assert listed(path, after=cursor).status_code == 422, (path, cursor)
    # The list of a status goes on although its cursor has left that status since.
    first = listed("/v1/runs", limit=2, status="completed").json()
    db.get(Run, first["last_id"]).status = StatusEnum.failed
    db.commit()
    rest = listed("/v1/runs", limit=100, status="completed", after=first["last_id"])
    assert rest.status_code == 200, rest.text
    assert [run["id"] for run in rest.json()["data"]] == ordered(here | there)[2:]


# --- INV-RUN-19: what ended research left behind goes ---------------------------------------------


def _research(db, make, *, root_status="completed", ended=1_000, hold=False):
    """A research tree as the engine records it: the caller's root Run, its temporary
    supervisor, and a worker with a thread and a Run of its own."""
    ledger = ExecutionLedgerService()
    owner = make.user()
    thread = make.thread(owner)
    assistant = make.assistant(owner)
    made = []
    for _ in ("supervisor", "worker"):
        temporary = make.assistant(owner)
        temporary.meta_data = {"is_research_ephemeral": "true"}
        made.append(temporary)
    supervisor, worker = made
    worker_thread = make.thread(owner)
    root = make.run(owner, thread, assistant, status=root_status, created_at=ended)
    child = make.run(owner, worker_thread, worker, status="completed", created_at=ended)
    db.commit()
    for run, role, actor_of, root_id in (
        (root, "research_supervisor", supervisor, None),
        (child, "research_worker", worker, root.id),
    ):
        epoch = ledger.reserve_epoch(db, run_id=run.id, root_run_id=root_id)
        actor = ledger.reserve_actor(
            db, epoch_id=epoch.id, slot=role, execution_role=role, ephemeral=True
        )
        ledger.activate_actor(db, actor_id=actor.id, assistant_id=actor_of.id)
        db.commit()
    MessageService().submit_tool_output(
        validator.MessageCreate(
            thread_id=worker_thread.id,
            assistant_id=worker.id,
            role="tool",
            content="a finding",
        ),
        user_id=owner.id,
    )
    if hold:
        ledger.create_retention_hold(
            db,
            root_run_id=root.id,
            case_reference="case-1",
            reason_code="investigation",
            authorised_by=owner.id,
        )
        db.commit()
    rows = dict(
        thread=thread,
        assistant=assistant,
        supervisor=supervisor,
        worker=worker,
        worker_thread=worker_thread,
        root=root,
        child=child,
    )
    # The ids are kept apart: a removed row can no longer be asked for its own.
    ids = SimpleNamespace(**{name: row.id for name, row in rows.items()})
    return SimpleNamespace(owner=owner, ids=ids, **rows)


def _left(db, tree):
    """Which of the tree's threads and Assistants are still there."""
    db.expire_all()
    there = {
        "worker thread": db.get(Thread, tree.ids.worker_thread),
        "supervisor": db.get(Assistant, tree.ids.supervisor),
        "worker": db.get(Assistant, tree.ids.worker),
    }
    # What is never removed: the caller's own, the Runs and the ledger.
    assert db.get(Thread, tree.ids.thread) is not None
    assert db.get(Assistant, tree.ids.assistant) is not None
    assert db.get(Run, tree.ids.root) is not None and db.get(Run, tree.ids.child)
    ids = [tree.ids.root, tree.ids.child]
    epochs = db.query(RunExecutionEpoch).filter(RunExecutionEpoch.run_id.in_(ids))
    assert epochs.count() == 2
    return {name for name, row in there.items() if row is not None}


EVERYTHING = {"worker thread", "supervisor", "worker"}


@pytest.mark.invariant("INV-RUN-19")
def test_the_temporary_assistants_and_worker_threads_of_ended_research_go(db, make):
    """A worker's thread stayed for good, and a supervisor whose Run ended away from its engine
    stayed with it."""
    ended = _research(db, make, root_status="cancelled")  # cancelled while nothing ran it

    assert remove_research_leftovers(before=2_000, dry_run=True) == (1, 2)
    assert _left(db, ended) == EVERYTHING
    assert remove_research_leftovers(before=2_000) == (1, 2)

    assert _left(db, ended) == set()
    assert db.query(Message).filter_by(thread_id=ended.ids.worker_thread).count() == 0
    # The ledger closed each actor before its Assistant went, and keeps which it was.
    actors = db.query(ExecutionActor).order_by(ExecutionActor.execution_role).all()
    assert [(a.execution_role, a.state, a.assistant_id_snapshot) for a in actors] == [
        ("research_supervisor", "retired", ended.ids.supervisor),
        ("research_worker", "retired", ended.ids.worker),
    ]
    assert remove_research_leftovers(before=2_000) == (0, 0)


@pytest.mark.invariant("INV-RUN-19")
@pytest.mark.parametrize(
    "why",
    ["the root run goes on", "a retention hold", "ended lately", "a run of the owner's"],
)
def test_what_research_still_needs_stays(db, make, why):
    tree = _research(
        db,
        make,
        root_status="in_progress" if why == "the root run goes on" else "completed",
        ended=3_000 if why == "ended lately" else 1_000,
        hold=why == "a retention hold",
    )
    kept = EVERYTHING
    if why == "a run of the owner's":
        # The owner used the worker's thread: it is theirs now; the temporary ones still go.
        make.run(
            tree.owner,
            tree.worker_thread,
            tree.assistant,
            status="completed",
            created_at=1_000,
        )
        kept = {"worker thread"}

    remove_research_leftovers(before=2_000)

    assert _left(db, tree) == kept


@pytest.mark.invariant("INV-RUN-19")
def test_the_thread_purge_removes_what_research_left(db, make, monkeypatch):
    from src.api.entities_api.daemons import purge_orphaned_threads as purge

    tree = _research(db, make)
    monkeypatch.setattr(purge, "DRY_RUN", False)

    purge.run_cycle()

    assert _left(db, tree) == set()


@pytest.mark.invariant("INV-AUT-09")
@pytest.mark.parametrize("web_access", [False, True])
@pytest.mark.parametrize("kind", ["nvidia", "servicenow"])
def test_the_web_tools_are_offered_only_to_an_assistant_that_opted_in(
    db, make, monkeypatch, kind, web_access
):
    """The NVIDIA and ServiceNow workers read ``decision_telemetry`` for web access, so the
    prompt offered web tools that each call of was then refused."""
    made = replies.condensing._bundle

    def bundle(*args, **kwargs):
        own = made(*args, **kwargs)
        own.assistant.decision_telemetry = True
        own.assistant.web_access = web_access
        return own

    monkeypatch.setattr(replies.condensing, "_bundle", bundle)

    seen = replies.play(db, make, monkeypatch, kind, [], coding=False)

    system = seen.calls[0]["messages"][0]["content"]
    assert ("perform_web_search" in system) is web_access


@pytest.mark.invariant("INV-RUN-10")
def test_an_ollama_server_that_stops_answering_fails_the_call(monkeypatch):
    """The call had no timeout, so a server that went silent held its Run until its owner
    cancelled it."""
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OLLAMA_READ_TIMEOUT_SECONDS", "0.5")

    async def go():
        async def half_an_answer(reader, writer):
            await reader.read(65536)
            line = b'{"message": {"role": "assistant", "content": "It"}, "done": false}\n'
            writer.write(
                b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                + b"%x\r\n%s\r\n" % (len(line), line)
            )
            await writer.drain()
            await asyncio.sleep(30)

        server = await asyncio.start_server(half_an_answer, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        said = []

        async def read():
            async for chunk in ollama_client.stream_ollama_raw(
                [{"role": "user", "content": "hi"}],
                base_url=f"http://127.0.0.1:{port}",
            ):
                said.append(chunk)

        try:
            with pytest.raises(ollama_client.ModelServerSilent) as silent:
                await asyncio.wait_for(read(), 10)
        finally:
            server.close()
        return said, silent.value

    said, fault = asyncio.run(go())

    assert [chunk["message"]["content"] for chunk in said] == ["It"]
    assert str(fault) == "The Ollama server sent nothing for 0.5 seconds."
    assert is_passing(fault)  # a coding Run asks once more before it says so


@pytest.mark.invariant("INV-RUN-10")
def test_a_run_whose_ollama_server_goes_silent_fails_with_that_reason(
    db, make, monkeypatch
):
    monkeypatch.delenv("OLLAMA_READ_TIMEOUT_SECONDS", raising=False)
    silent = replies.said(raises=httpx.ReadTimeout("h-31 is quiet"))

    seen = replies.play(db, make, monkeypatch, "ollama", [silent], coding=False)

    words = "The Ollama server sent nothing for 600 seconds."
    assert (seen.run.status, seen.run.error) == ("failed", words)
    assert f"Stream failure: {words}" in seen.said
    assert "h-31" not in seen.said


# --- INV-RUN-21 -------------------------------------------------------------------------------


@pytest.mark.invariant("INV-RUN-21")
@pytest.mark.parametrize("stream", [True, False], ids=["streamed", "buffered"])
def test_a_reply_that_a_cancel_cuts_still_ends_well_formed(route, stream):
    route.worker.cancelled = True

    async def go():
        response = await route.ask(stream=stream)
        if stream:
            return response, "".join([text async for text in response.body_iterator])
        return response, response.body

    response, body = asyncio.run(go())

    if stream:
        frames = [line[6:] for line in body.split("\n") if line.startswith("data: ")]
        assert frames[-1] == "[DONE]"
        end = json.loads(frames[-2])
        assert (end["type"], end["status"], end["run_id"]) == (
            "status",
            "cancelled",
            route.run,
        )
        assert "hello" in body
    else:
        assert response.status_code == 409
        assert json.loads(body) == {
            "detail": "The run was cancelled.",
            "code": "run_cancelled",
        }
    assert _claim(route) is None


@pytest.mark.invariant("INV-RUN-21")
@pytest.mark.parametrize("stream", [True, False], ids=["streamed", "buffered"])
def test_a_request_that_is_itself_cancelled_stays_cancelled(route, stream):
    async def go():
        route.worker.gate = asyncio.Event()
        first = asyncio.ensure_future(_said(route, stream=stream))
        await _until(lambda: route.worker.calls)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first

    asyncio.run(go())

    assert _claim(route) is None


class _SlowToClose(httpx.AsyncByteStream):
    """A provider's reply whose connection takes a moment to close, as a network one does."""

    async def __aiter__(self):
        for _ in range(3):
            yield b'data: {"choices": [{"delta": {"content": "a"}}]}\n\n'
        yield b"data: [DONE]\n\n"

    async def aclose(self):
        await asyncio.sleep(0.02)


@pytest.mark.invariant("INV-RUN-21")
@pytest.mark.parametrize("collected_first", [False, True], ids=["scope", "reader"])
def test_the_provider_stream_that_a_cancel_cuts_is_closed_once(collected_first, caplog):
    """A worker that a cancel stops leaves its stream to be collected, which closes it, and the
    accounting scope of the turn closes it too: either of the two may begin first."""
    errors = []

    async def deltas(raw):
        async with aclosing(raw):
            async for chunk in raw:
                yield chunk

    async def worker(client):
        async for _ in deltas(client.stream_chat_completion([], "m")):
            raise asyncio.CancelledError()

    async def go():
        asyncio.get_running_loop().set_exception_handler(
            lambda loop, context: errors.append(context)
        )
        client = transport.AsyncUnifiedInferenceClient(
            api_key="k", base_url="https://provider.invalid/v1"
        )
        client.client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, stream=_SlowToClose())
            )
        )
        identity = InferenceIdentity(
            owner_user_id="u", requested_model="together-ai/m"
        )
        with contextlib.suppress(asyncio.CancelledError):
            async with inference_accounting_scope(identity):
                try:
                    await worker(client)
                finally:
                    if collected_first:
                        gc.collect()
                        await asyncio.sleep(0.01)
        gc.collect()
        await asyncio.sleep(0.1)

    asyncio.run(go())

    assert errors == []
    assert "cleanup failed" not in caplog.text
