"""Platform context, INV-ARC-03: what a caller reads about an unplanned failure is a fixed message.

An ``except Exception`` handler does not know what failed, and the text of what it caught can carry
a database error, a host, a credential or another tenant's identifier. ``test_structure.py`` scans
the source for every statement that sends that text. The proofs here drive what a scan cannot
follow: the run engine (the reason stored on a failed run and the error frames of its stream), the
helpers that take the exception whole (``internal_error``, ``public_text``, ``fail_run``) and the
routes, services and tool results that use them.

Every proof raises an exception whose text is a credential-bearing database URL and asserts two
things: none of it reaches what the caller reads or what is stored, and what is read is the same
whatever was raised, which is what makes a message "fixed".
"""

from __future__ import annotations

import asyncio
import importlib
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from projectdavid_orm import Run
from redis import Redis

from invariant_support import answer, principal

SECRET = "mysql+pymysql://svc:hunter2@10.20.30.40:3306/prod is down"
OTHER = 'psycopg://root:s3cr3t@db.internal/tenant_4711: relation "runs" does not exist'
FRAGMENTS = ("hunter2", "10.20.30.40", "mysql+pymysql", "s3cr3t", "db.internal", "4711")
# Two failures that have nothing in common but their secrecy: a message is fixed when it is the
# same for both.
RAISED = (RuntimeError(SECRET), ValueError(OTHER))


def _leaks(*values) -> list[str]:
    text = json.dumps(values, default=str)
    return [fragment for fragment in FRAGMENTS if fragment in text]


def _same_for_every_failure(read, raised=RAISED):
    """Run ``read(exc)`` for each raised exception; return the one answer all of them gave.

    ``read`` returns what the caller can read or what is stored. It must hold none of the secrets
    and be equal for both failures.
    """
    answers = [read(exc) for exc in raised]
    for given in answers:
        assert _leaks(given) == [], given
    assert answers[0] == answers[1], answers
    return answers[0]


# ----------------------------------------------------------------------------------------------
# the run engine
# ----------------------------------------------------------------------------------------------


class _Cache:
    async def retrieve(self, assistant_id):
        return {"agent_mode": False}


def _drive(db, make, provider_stream, process=None, **attributes):
    """Run one turn of the real engine over ``provider_stream``; return its frames and the run.

    ``process`` holds keyword arguments of ``process_conversation`` (the turn limit, for one);
    ``attributes`` replace attributes of the engine class (a method that is made to break).
    """
    from src.api.entities_api.orchestration.engine.orchestrator_core import (
        OrchestratorCore,
    )
    from src.api.entities_api.orchestration.mixins.native_exec_mixin import (
        NativeExecMixin,
    )

    class Engine(NativeExecMixin, OrchestratorCore):
        assistant_id = None
        stream = (
            provider_stream  # the abstract method is satisfied when the class is made
        )

        def _get_client_instance(self, api_key):
            return object()

        def _execute_stream_request(self, client, payload):
            return iter(())

    for name, value in attributes.items():
        setattr(Engine, name, value)

    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant, status="queued")
    engine = Engine(
        assistant_id=assistant.id,
        thread_id=thread.id,
        assistant_cache_service=_Cache(),
    )
    engine.assistant_id = assistant.id

    async def go():
        return [
            json.loads(frame)
            async for frame in engine.process_conversation(
                thread.id, None, run.id, assistant.id, "model-x", **(process or {})
            )
        ]

    frames = asyncio.run(go())
    db.expire_all()
    return frames, db.get(Run, run.id)


def _breaking_stream(exc):
    async def stream(self, thread_id, message_id, run_id, assistant_id, model, **kw):
        raise exc
        yield  # makes this an async generator

    return stream


async def _quiet_stream(self, thread_id, message_id, run_id, assistant_id, model, **kw):
    return
    yield


def _by_the_provider_stream(db, make, exc):
    """The provider's stream raises ``exc``: the handler around the stream fails the run."""
    return _drive(db, make, _breaking_stream(exc))


def _by_the_engine(db, make, exc):
    """The engine itself raises ``exc`` after the stream: the guard around the conversation does."""

    def broken(self):
        raise exc

    return _drive(db, make, _quiet_stream, get_function_call_state=broken)


def _by_the_turn_limit(db, make, exc):
    """No exception at all: the run is out of turns before its first one (``exc`` is not used)."""
    return _drive(db, make, _quiet_stream, process={"max_turns": 0})


# The three places where the engine fails a run, each through ``fail_run``.
WAYS_A_RUN_FAILS = {
    "provider stream": _by_the_provider_stream,
    "engine": _by_the_engine,
    "turn limit": _by_the_turn_limit,
}


def _what_a_run_tells(frames, run):
    return {
        "frames": [
            frame["content"] for frame in frames if frame.get("type") == "error"
        ],
        "status": str(run.status),
        "last_error": run.last_error,
        "incomplete_details": run.incomplete_details,
    }


@pytest.mark.invariant("INV-ARC-03", "INV-RUN-21")
def test_a_failed_provider_stream_reaches_the_run_and_its_stream_as_fixed_words(
    db, make, caplog
):
    run_ids = []

    def read(exc):
        frames, run = _drive(db, make, _breaking_stream(exc))
        run_ids.append(run.id)
        return _what_a_run_tells(frames, run)

    told = _same_for_every_failure(read)
    assert told["status"].endswith("failed")
    assert len(told["frames"]) == 1 and told["last_error"]

    # The text goes where an operator reads it, with the run it belongs to.
    logged = [record.getMessage() for record in caplog.records]
    for exc, run_id in zip(RAISED, run_ids):
        assert any(str(exc) in line and run_id in line for line in logged), run_id


@pytest.mark.invariant("INV-ARC-03")
def test_an_unexpected_failure_of_the_engine_reaches_the_run_and_its_stream_as_fixed_words(
    db, make, caplog
):
    run_ids = []

    def read(exc):
        frames, run = _by_the_engine(db, make, exc)
        run_ids.append(run.id)
        return _what_a_run_tells(frames, run)

    told = _same_for_every_failure(read)
    assert told["status"].endswith("failed")
    assert len(told["frames"]) == 1 and told["last_error"]

    # The text goes where an operator reads it, with the run it belongs to.
    logged = [record.getMessage() for record in caplog.records]
    for exc, run_id in zip(RAISED, run_ids):
        assert any(str(exc) in line and run_id in line for line in logged), run_id


@pytest.mark.invariant("INV-ARC-03")
def test_a_run_fails_even_when_the_reason_it_failed_cannot_be_stored(
    db, make, monkeypatch
):
    from src.api.entities_api.services.runs_service import RunService

    real = RunService.update_run_fields

    def refuse_the_reason(self, run_id, *args, **fields):
        if "last_error" in fields:
            # what MySQL in strict mode does when a text is wider than the VARCHAR(256) column
            raise RuntimeError("Data too long for column 'last_error' at row 1")
        return real(self, run_id, *args, **fields)

    monkeypatch.setattr(RunService, "update_run_fields", refuse_the_reason)

    for way, fail in WAYS_A_RUN_FAILS.items():

        def read(exc):
            frames, run = fail(db, make, exc)
            return _what_a_run_tells(frames, run)

        told = _same_for_every_failure(read)
        # the thread is not left blocked behind an in_progress run
        assert told["status"].endswith("failed") and told["last_error"] is None, way
        assert len(told["frames"]) == 1, way


@pytest.mark.invariant("INV-ARC-03")
def test_an_engine_failure_that_cannot_be_recorded_still_reaches_the_stream(
    db, make, monkeypatch
):
    from src.api.entities_api.services.runs_service import RunService

    real = RunService.update_run_status

    def refuse_the_failure(self, run_id, new_status):
        if new_status == "failed":
            # a database that is down, or a run that was cancelled in the meantime
            raise RuntimeError("Lock wait timeout exceeded for " + SECRET)
        return real(self, run_id, new_status)

    monkeypatch.setattr(RunService, "update_run_status", refuse_the_failure)

    for way, fail in WAYS_A_RUN_FAILS.items():

        def read(exc):
            frames, run = fail(db, make, exc)
            return _what_a_run_tells(frames, run)

        told = _same_for_every_failure(read)
        # the run could not be failed, and the stream still says that it was stopped
        assert not told["status"].endswith("failed"), way
        assert len(told["frames"]) == 1, way


@pytest.mark.invariant("INV-ARC-03", "INV-RUN-21")
def test_a_failure_is_told_where_nobody_can_say_whether_its_run_was_cancelled(
    db, make, monkeypatch
):
    """A failure of a cancelled Run is none, so the engine looks; the look itself may fail too."""
    from src.api.entities_api.services.runs_service import RunService

    async def stream(self, thread_id, message_id, run_id, assistant_id, model, **kw):
        monkeypatch.setattr(RunService, "retrieve_run", _raises(RuntimeError(SECRET)))
        raise HTTPException(409, "It has ended.")
        yield

    frames, run = _drive(db, make, stream)

    assert _what_a_run_tells(frames, run)["frames"] == ["Stream failure: It has ended."]


@pytest.mark.invariant("INV-ARC-03")
def test_a_run_that_reaches_its_turn_limit_fails_with_its_fixed_words(db, make):
    frames, run = _by_the_turn_limit(db, make, None)
    told = _what_a_run_tells(frames, run)
    assert told["status"].endswith("failed")
    assert told["last_error"] == "Maximum conversation turns exceeded"
    assert told["incomplete_details"] == (
        "Max turns (0) reached without clean completion. Last tool batch size: 0."
    )
    assert told["frames"] == ["Maximum conversation turns exceeded"]


@pytest.mark.invariant("INV-ARC-03")
def test_a_failure_planned_for_the_caller_keeps_its_own_words(db, make):
    from src.api.entities_api.utilities.safe_errors import SafeError

    planned = [
        (SafeError("Research ended without final answer text"), None),
        (
            HTTPException(409, "Account deletion is pending or complete."),
            "Account deletion is pending or complete.",
        ),
    ]
    # The handler of a failed provider stream puts its own label before the words; the guard around
    # the whole conversation, where most research failures arrive, tells the words alone.
    for fail, label in (
        (_by_the_provider_stream, "Stream failure: "),
        (_by_the_engine, ""),
    ):
        for exc, words in planned:
            words = words or exc.public_message
            frames, run = fail(db, make, exc)
            told = _what_a_run_tells(frames, run)
            assert told["status"].endswith("failed"), fail
            assert told["last_error"] == words, fail
            assert told["frames"] == [label + words], fail

        # words longer than the column that stores them are cut to fit, so the reason is still kept
        frames, run = fail(db, make, HTTPException(400, "w" * 300))
        assert run.status.value == "failed" and run.last_error == "w" * 256, fail
        assert _what_a_run_tells(frames, run)["frames"] == [label + "w" * 300], fail

        # an HTTPException that carries more than words is not words: it is told as any other failure
        odd = HTTPException(500, {"connection": SECRET})
        frames, run = fail(db, make, odd)
        assert _leaks(_what_a_run_tells(frames, run)) == [], fail


@pytest.mark.invariant("INV-ARC-03")
def test_only_words_raised_for_the_caller_pass_through_public_text():
    from src.api.entities_api.utilities.safe_errors import SafeError, public_text

    class Planned(SafeError):
        pass

    assert public_text(SafeError("planned words"), "fixed") == "planned words"
    assert public_text(Planned("a subclass says the same"), "fixed") == (
        "a subclass says the same"
    )
    assert public_text(HTTPException(404, "Run not found"), "fixed") == "Run not found"
    assert public_text(HTTPException(500, {"k": SECRET}), "fixed") == "fixed"
    for foreign in (
        RuntimeError(SECRET),
        ValueError(OTHER),
        KeyError(SECRET),
        OSError(SECRET),
        Exception(SECRET),
        asyncio.TimeoutError(SECRET),
    ):
        assert public_text(foreign, "fixed") == "fixed", foreign


@pytest.mark.invariant("INV-ARC-03")
def test_a_failure_that_is_logged_is_not_returned(caplog):
    """``internal_error`` puts the text where operators read it and out of what the caller gets."""
    from src.api.entities_api.utilities.safe_errors import internal_error

    def read(exc):
        error = internal_error("Doing the thing", exc, detail="The thing failed.")
        return {"status": error.status_code, "detail": error.detail}

    told = _same_for_every_failure(read)
    assert told == {"status": 500, "detail": "The thing failed."}
    assert internal_error("x", RAISED[0]).detail == "Internal server error"
    assert internal_error("x", RAISED[0], status_code=502).status_code == 502

    # the operator gets what the caller does not: the operation, the text and the traceback
    for exc in RAISED:
        assert any(
            "Doing the thing" in record.getMessage()
            and str(exc) in record.getMessage()
            and record.exc_info
            and record.exc_info[1] is exc
            for record in caplog.records
        ), exc


# ----------------------------------------------------------------------------------------------
# routes and services
# ----------------------------------------------------------------------------------------------


def _raises(exc):
    def refuse(*args, **kwargs):
        raise exc

    return refuse


def _raises_later(exc):
    async def refuse(*args, **kwargs):
        raise exc

    return refuse


@pytest.mark.invariant("INV-ARC-03")
def test_the_api_key_routes_answer_an_unexpected_failure_with_a_fixed_message(
    db, make, monkeypatch
):
    from projectdavid_common.schemas.api_key_schemas import ApiKeyCreateRequest

    routes = importlib.import_module("src.api.entities_api.routers.api_key_router")
    from src.api.entities_api.services.api_key_service import ApiKeyService

    owner = make.user()
    key = principal(owner.id)
    calls = {
        "create_key": lambda: routes.create_api_key(
            owner.id, ApiKeyCreateRequest(key_name="k"), db=db, auth_key=key
        ),
        "list_keys_for_user": lambda: routes.list_api_keys(
            owner.id, db=db, auth_key=key
        ),
        "get_key_details_by_prefix": lambda: routes.get_api_key_details(
            owner.id, "ea_prefix", db=db, auth_key=key
        ),
        "revoke_key": lambda: routes.revoke_api_key(
            owner.id, "ea_prefix", db=db, auth_key=key
        ),
    }

    def read(exc):
        told = {}
        for method, call in calls.items():
            monkeypatch.setattr(ApiKeyService, method, _raises(exc))
            told[method] = answer(call)
        return told

    told = _same_for_every_failure(read)
    assert {status for status, _ in told.values()} == {500}
    assert (
        len({text for _, text in told.values()}) == 4
    )  # each says which request failed


@pytest.mark.invariant("INV-ARC-03")
def test_the_tool_routes_answer_an_unexpected_failure_with_a_fixed_message(
    db, make, monkeypatch
):
    routes = importlib.import_module("src.api.entities_api.routers.tools_router")

    admin = make.user(is_admin=True)
    key = principal(admin.id)

    def read(exc):
        refuse = _raises_later(exc)
        reader = SimpleNamespace(read=refuse, scroll=refuse, search=refuse)
        pad = SimpleNamespace(
            get_formatted_view_for_thread=refuse,
            update_content=refuse,
            append_note=refuse,
        )
        monkeypatch.setattr(routes.SearxNGClient, "format_for_agent", refuse)
        calls = {
            "read": lambda: routes.read_url(
                routes.WebReadRequest(url="https://example.org/"),
                reader=reader,
                db=db,
                auth_key=key,
            ),
            "scroll": lambda: routes.scroll_url(
                routes.WebScrollRequest(url="https://example.org/", page=2),
                reader=reader,
                db=db,
                auth_key=key,
            ),
            "search": lambda: routes.search_url(
                routes.WebSearchRequest(url="https://example.org/", query="q"),
                reader=reader,
                db=db,
                auth_key=key,
            ),
            "serp": lambda: routes.serp_search(
                routes.SerpSearchRequest(query="q"), db=db, auth_key=key
            ),
            "scratchpad_read": lambda: routes.read_scratchpad(
                routes.ScratchpadReadRequest(thread_id="thread_1"),
                service=pad,
                auth_key=key,
            ),
            "scratchpad_update": lambda: routes.update_scratchpad(
                routes.ScratchpadUpdateRequest(thread_id="thread_1", content="c"),
                service=pad,
                auth_key=key,
            ),
            "scratchpad_append": lambda: routes.append_scratchpad(
                routes.ScratchpadAppendRequest(thread_id="thread_1", note="n"),
                service=pad,
                auth_key=key,
            ),
        }
        return {name: answer(call) for name, call in calls.items()}

    told = _same_for_every_failure(read)
    assert {status for status, _ in told.values()} == {500}
    assert len({text for _, text in told.values()}) == 7


@pytest.mark.invariant("INV-ARC-03")
def test_the_run_list_route_answers_an_unexpected_failure_with_a_fixed_message(
    db, make, monkeypatch
):
    routes = importlib.import_module("src.api.entities_api.routers.runs_router")
    from src.api.entities_api.services.runs_service import RunService

    key = principal(make.user().id)

    def read(exc):
        monkeypatch.setattr(RunService, "list_runs", _raises(exc))
        return answer(
            routes.list_runs,
            limit=20,
            order="asc",
            thread_id=None,
            auth_key=key,
            status_filter=None,
        )

    assert _same_for_every_failure(read)[0] == 500


@pytest.mark.invariant("INV-ARC-03")
def test_an_action_that_cannot_be_created_answers_with_a_fixed_message(
    db, make, monkeypatch
):
    from projectdavid_common import ValidationInterface
    from src.api.entities_api.services.actions_service import ActionService

    owner = make.user()
    run = make.run(owner, make.thread(owner), make.assistant(owner))
    request = ValidationInterface.ActionCreate(
        run_id=run.id, tool_name="a_tool", function_args={}
    )

    def read(exc):
        monkeypatch.setattr(ActionService, "_normalize_confidence", _raises(exc))
        return answer(ActionService().create_action, request, user_id=owner.id)

    assert _same_for_every_failure(read)[0] == 500


@pytest.mark.invariant("INV-ARC-03")
def test_the_inference_route_answers_an_unexpected_failure_with_a_fixed_message(
    db, make, monkeypatch
):
    from src.api.entities_api.orchestration.engine.inference_provider_selector import (
        InferenceProviderSelector,
    )
    from src.api.entities_api.routers.inference_router import (
        StatefulCompletionRequest,
        StatelessCompletionRequest,
        completions,
    )
    from src.api.entities_api.services.api_key_service import ApiKeyService
    from src.api.entities_api.services.stateless_inference_service import (
        StatelessInferenceService,
    )

    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant)
    key = ApiKeyService(db).create_key(owner.id)[0]
    redis = MagicMock(spec=Redis)

    stateless = StatelessCompletionRequest(
        model="invariant/unroutable-model", prompt="hello", stateless=True
    )
    stateful = StatefulCompletionRequest(
        model="invariant/unroutable-model",
        thread_id=thread.id,
        message_id="message_any",
        run_id=run.id,
        assistant_id=assistant.id,
        stream=False,
    )

    def read(exc):
        monkeypatch.setattr(
            StatelessInferenceService, "create_completion", _raises_later(exc)
        )
        monkeypatch.setattr(InferenceProviderSelector, "select_provider", _raises(exc))
        return {
            "stateless": answer(
                completions, stateless, redis=redis, project_api_key=key
            ),
            "provider setup": answer(
                completions, stateful, redis=redis, project_api_key=key
            ),
        }

    # (A ValueError from the provider selector is a refusal it wrote itself, a 422 with its words.)
    told = _same_for_every_failure(read, raised=(RuntimeError(SECRET), KeyError(OTHER)))
    assert {status for status, _ in told.values()} == {500}
    assert told["stateless"] != told["provider setup"]


# ----------------------------------------------------------------------------------------------
# the training application
# ----------------------------------------------------------------------------------------------


def _dataset(db, make, owner, status):
    import time

    from projectdavid_orm.projectdavid_orm.models import Dataset

    return make._add(
        Dataset(
            id=f"ds_{time.time_ns()}",
            user_id=owner.id,
            name="data",
            format="chatml",
            file_id=make.file(owner).id,
            status=status,
        )
    )


@pytest.mark.invariant("INV-ARC-03")
def test_the_training_services_answer_an_unexpected_failure_with_a_fixed_message(
    db, make, monkeypatch
):
    from projectdavid_common.schemas.enums import StatusEnum
    from projectdavid_orm.projectdavid_orm.models import TrainingJob
    from src.api.training.services.dataset_service import DatasetService
    from src.api.training.services.training_service import TrainingService

    owner = make.user()
    dataset = _dataset(db, make, owner, StatusEnum.active)
    job = make._add(
        TrainingJob(
            id="job_error_text",
            user_id=owner.id,
            dataset_id=_dataset(db, make, owner, StatusEnum.active).id,
            base_model="base-model",
            framework="axolotl",
            status=StatusEnum.queued,
        )
    )

    def delete_the_dataset(exc):
        def refuse_to_commit():
            raise exc

        monkeypatch.setattr(db, "commit", refuse_to_commit)
        try:
            return answer(DatasetService(db).delete, dataset.id, owner.id)
        finally:
            monkeypatch.undo()
            db.rollback()

    def queue_the_job(exc):
        service = TrainingService(db)
        service.r = SimpleNamespace(lpush=_raises(exc))
        refused = answer(service._enqueue, job)
        db.refresh(job)
        stored = {"status": str(job.status), "queue_error": job.config["queue_error"]}
        job.status, job.config = StatusEnum.queued, None
        db.commit()
        return refused, stored

    assert _same_for_every_failure(delete_the_dataset)[0] == 500
    refused, stored = _same_for_every_failure(queue_the_job)
    assert refused[0] == 500 and stored["status"].endswith("failed")


@pytest.mark.invariant("INV-ARC-03")
def test_a_dataset_that_cannot_be_prepared_tells_its_owner_only_words_written_for_them(
    db, make, monkeypatch
):
    from projectdavid_common.schemas.enums import StatusEnum
    from projectdavid_orm.projectdavid_orm.models import Dataset, FileStorage
    from sqlalchemy.orm import sessionmaker
    from src.api.training.db import database
    from src.api.training.services import dataset_service

    owner = make.user()
    bound = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", bound)

    def prepare(download):
        dataset = _dataset(db, make, owner, StatusEnum.processing)
        make._add(FileStorage(file_id=dataset.file_id, storage_path="datasets/x.jsonl"))
        monkeypatch.setattr(
            dataset_service,
            "_get_samba_client",
            lambda: SimpleNamespace(download_file_to_bytes=download),
        )
        asyncio.run(
            dataset_service._run_preparation(dataset.id, dataset.file_id, "chatml")
        )
        db.expire_all()
        stored = db.get(Dataset, dataset.id)
        return {
            "status": str(stored.status),
            "error": stored.config["preparation_error"],
        }

    # A file the owner can fix is described to them, in words the validator wrote.
    for content, words in (
        (b"", "Dataset file is empty."),
        (b"\xff\xfe", "Dataset file is not valid UTF-8 text."),
        (b"not json", "Line 1 is not valid JSON"),
        (b'{"text": "x"}', "chatml record 1 missing 'messages' field."),
    ):
        told = prepare(lambda path, content=content: content)
        assert told["status"].endswith("failed") and told["error"].startswith(words)

    # What the storage or the database said about itself is not theirs to read.
    def read(exc):
        told = prepare(_raises(exc))
        assert told["status"].endswith("failed")
        return told["error"]

    _same_for_every_failure(read)


# ----------------------------------------------------------------------------------------------
# tool results
# ----------------------------------------------------------------------------------------------


@pytest.mark.invariant("INV-ARC-03")
def test_an_mcp_tool_that_fails_names_its_failure_by_class_and_nothing_else():
    from src.api.entities_api.orchestration.mcp_tool_executor import McpToolExecutor
    from src.api.entities_api.orchestration.tool_abi import ToolCallEnvelope

    call = ToolCallEnvelope(
        name="server__tool",
        arguments={},
        run_id="run_1",
        thread_id="thread_1",
        assistant_id="assistant_1",
    )

    def read(exc):
        class Client:
            async def call_tool(self, *args, **kwargs):
                raise exc

        @asynccontextmanager
        async def session():
            yield Client()

        executor = McpToolExecutor(
            SimpleNamespace(
                provider_name="server__tool",
                remote_name="tool",
                server_id="server_1",
            ),
            session,
        )
        result = asyncio.run(executor.execute(call))
        return {"content": result.content, "is_error": result.is_error}

    # The class of the failure is named; its text is not. Two failures of one class read alike.
    told = _same_for_every_failure(
        read, raised=(RuntimeError(SECRET), RuntimeError(OTHER))
    )
    assert told["is_error"] is True
    assert "server__tool" in told["content"] and "RuntimeError" in told["content"]


# ----------------------------------------------------------------------------------------------
# what a handler of RuntimeError or OSError returns (found by the second pass over GAP-18)
# ----------------------------------------------------------------------------------------------


@pytest.mark.invariant("INV-ARC-03")
def test_a_search_service_that_fails_is_not_named_in_what_the_tool_returns(monkeypatch):
    import httpx

    from src.api.entities_api.orchestration.mixins import web_search_mixin as web

    base_url = "http://searxng.internal.example:8080"
    request = httpx.Request("GET", base_url)

    def read(exc):
        class Client:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, *args, **kwargs):
                raise exc

        monkeypatch.setattr(web.httpx, "AsyncClient", Client)
        return asyncio.run(web.SearxNGClient(base_url=base_url).format_for_agent("q"))

    def refusal(text):
        return httpx.HTTPStatusError(
            text, request=request, response=httpx.Response(503, request=request)
        )

    unreachable = _same_for_every_failure(
        read, raised=(httpx.ConnectError(SECRET), httpx.ReadTimeout(OTHER))
    )
    refused = _same_for_every_failure(read, raised=(refusal(SECRET), refusal(OTHER)))
    assert "Could not reach the search service" in unreachable
    assert "SearxNG returned 503" in refused
    assert "searxng.internal.example" not in unreachable + refused

    # A failure of the search that nobody planned (the client was replaced, a library raised a
    # RuntimeError of its own) gets the fixed words of the tool.
    def read_a_search_that_breaks(exc):
        async def search(self, *args, **kwargs):
            raise exc

        monkeypatch.setattr(web.SearxNGClient, "search", search)
        return asyncio.run(web.SearxNGClient().format_for_agent("q"))

    assert "the search service failed." in _same_for_every_failure(
        read_a_search_that_breaks, raised=(RuntimeError(SECRET), RuntimeError(OTHER))
    )


@pytest.mark.invariant("INV-ARC-03")
def test_a_disk_check_that_fails_reports_no_text_of_the_system_error(
    tmp_path, monkeypatch
):
    from src.api.training.services import disk_preflight

    def read(exc):
        def usage(path):
            raise exc

        monkeypatch.setattr(disk_preflight.shutil, "disk_usage", usage)
        check = disk_preflight.DiskPreflight(
            samba_path=str(tmp_path), scratch_path=str(tmp_path)
        )
        result = check.check_path(str(tmp_path), 1.0)
        return {"ok": result.ok, "reason": result.reason}

    told = _same_for_every_failure(
        read, raised=(OSError(SECRET), PermissionError(OTHER))
    )
    assert told["ok"] is False and told["reason"] == "Could not stat path"
