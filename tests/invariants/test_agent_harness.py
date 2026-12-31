"""Agent Harness context (specs/014-agent-harness): INV-HRN-01..10.

The harness runs around the engine that already exists, so the proofs run that engine. The real
``OrchestratorCore.process_conversation`` runs over the suite's database with the real services
(Run, Action, execution ledger). Only what is outside the harness is replaced: the provider (a
scripted ``stream`` that plays a turn: an answer, a tool call, an empty turn or a crash) and the
tools (``_bounded_tool_calls`` creates and completes one Action per call through the same
services a handler uses, and writes the tool message).
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from projectdavid_orm import Action, Message, Run
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionActor,
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy import select

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.harness import lease, recorder
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.activation import is_agent_mode
from src.api.entities_api.harness.errors import HarnessBusy, HarnessFenced
from src.api.entities_api.harness.session import open_session
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerService,
)
from src.api.entities_api.utilities import safe_errors

from invariant_support import SharedRedis

TERMINAL = {"completed", "failed", "cancelled", "expired"}

# Text that a tool call carries in and out. The harness records that a step happened, never what
# it said: this string must not appear in anything the harness writes or serves.
CANARY = "canary-7c1e-private-payload"
LEAK = "secret-host-9.internal"


class _Cache:
    """The assistant cache of the engine: only the mode matters to the harness."""

    def __init__(self, agent_mode: bool):
        self.agent_mode = agent_mode

    async def retrieve(self, assistant_id):
        return {"agent_mode": self.agent_mode}


def _engine_class():
    from src.api.entities_api.orchestration.engine.orchestrator_core import (
        OrchestratorCore,
    )
    from src.api.entities_api.orchestration.mixins.native_exec_mixin import (
        NativeExecMixin,
    )

    class Engine(NativeExecMixin, OrchestratorCore):
        assistant_id = None
        script: list = []
        played: list = []
        tool_log: list = []
        before_turn = None  # an async hook run at the start of a scripted turn
        real_tools = (
            False  # True: the engine's own tool routing (and its opt-in gate) runs
        )
        _batfish_owner_user_id = (
            None  # set by the delegation mixin's constructor in production
        )

        async def stream(
            self, thread_id, message_id, run_id, assistant_id, model, **kw
        ):
            n = len(self.played)
            turn = self.script[n] if n < len(self.script) else "extra"
            self.played.append(turn)
            if self.before_turn is not None:
                await self.before_turn(self, n, turn)
            if turn == "boom":
                raise RuntimeError(f"provider exploded: {LEAK}")
            if turn in ("empty", "extra"):
                yield json.dumps(
                    {"type": "reasoning", "content": "Hm.", "run_id": run_id}
                )
                self._flag_empty_turn(run_id, "", [])
            elif turn == "answer":
                yield json.dumps(
                    {"type": "content", "content": "Done.", "run_id": run_id}
                )
                yield json.dumps(
                    {"type": "status", "status": "complete", "run_id": run_id}
                )
            elif turn in ("tool", "client_tool", "crash_tool"):
                name = {
                    "tool": "perform_web_search",
                    "client_tool": "my_function",
                    "crash_tool": "crashing_tool",
                }[turn]
                call = {
                    "id": f"call_{n}",
                    "name": name,
                    "arguments": {"query": CANARY},
                }
                self.set_tool_response_state(True)
                self.set_function_call_state([call])
            else:  # pragma: no cover - a script error
                raise AssertionError(f"unknown scripted turn {turn!r}")

        def _get_client_instance(self, api_key):
            return object()

        def _execute_stream_request(self, client, payload):
            return iter(())

        def _get_mcp_tool_executor(self, tool_name):
            return None

        async def _resolve_authorized_consumer_tool_names(self, assistant_id):
            return frozenset({"my_function"})

        async def _bounded_tool_calls(self, **kwargs):
            if self.real_tools:
                async for chunk in super()._bounded_tool_calls(**kwargs):
                    yield chunk
                return
            for call in self.get_function_call_state() or []:
                # what the engine's own tool routing checks before every call of a batch
                await self._native_exec.assert_execution_active(kwargs["run_id"])
                name = call["name"]
                self.tool_log.append(name)
                action = await self._native_exec.create_action(
                    tool_name=name,
                    run_id=kwargs["run_id"],
                    tool_call_id=call["id"],
                    function_args=call["arguments"],
                )
                if name == "my_function":
                    # a tool that the client runs: the Run waits for it
                    await self._native_exec.update_run_status(
                        kwargs["run_id"], "action_required"
                    )
                    continue
                if name == "crashing_tool":
                    # a handler that started its tool and died with the tool's own text
                    await self._native_exec.update_action_status(
                        action.id, "processing"
                    )
                    raise RuntimeError(f"tool exploded: {LEAK}")
                await self._native_exec.update_action_status(
                    action.id, "completed", result={"ok": True, "text": CANARY}
                )
                await self._native_exec.submit_tool_output(
                    thread_id=kwargs["thread_id"],
                    assistant_id=kwargs["assistant_id"],
                    tool_call_id=call["id"],
                    content=f"found it: {CANARY}",
                    action_id=action.id,
                )
            return
            yield

    return Engine


def _engine(
    owner_cache_mode, thread, assistant, script, before_turn=None, real_tools=False
):
    engine_class = _engine_class()
    # The class attributes are per script: copy them onto a subclass
    attrs = {
        "script": list(script),
        "played": [],
        "tool_log": [],
        "before_turn": staticmethod(before_turn) if before_turn else None,
        "real_tools": real_tools,
    }
    sub = type("ScriptedEngine", (engine_class,), attrs)
    engine = sub(
        assistant_id=assistant.id,
        thread_id=thread.id,
        assistant_cache_service=_Cache(owner_cache_mode),
        assistant_config={"agent_mode": owner_cache_mode},
    )
    engine.assistant_id = assistant.id
    return engine


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    """The engine pauses half a second between turns; a proof does not wait."""

    async def at_once(delay, *args):
        return None

    monkeypatch.setattr("asyncio.sleep", at_once)


class _Bundle:
    """The rows of one Run: its owner, thread, assistant and the Run itself."""

    def __init__(self, owner, thread, assistant, run):
        self.owner, self.thread, self.assistant, self.run = (
            owner,
            thread,
            assistant,
            run,
        )


def _bundle(make, *, agent_mode=True, status="queued"):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(
        owner,
        thread,
        assistant,
        status=status,
        agent_mode="autonomous" if agent_mode else None,
    )
    return _Bundle(owner, thread, assistant, run)


def _play(
    db,
    bundle,
    script,
    *,
    assistant_mode=True,
    before_turn=None,
    max_turns=None,
    real_tools=False,
):
    """Run the real engine over ``script`` against ``bundle``'s Run.

    Returns (frames, run as stored, engine). A cancelled engine ends the way the router sees
    it, with the frames it had sent.
    """
    engine = _engine(
        assistant_mode, bundle.thread, bundle.assistant, script, before_turn, real_tools
    )
    frames: list = []

    async def go():
        kwargs = {} if max_turns is None else {"max_turns": max_turns}
        try:
            async for frame in engine.process_conversation(
                bundle.thread.id,
                None,
                bundle.run.id,
                bundle.assistant.id,
                "model-x",
                **kwargs,
            ):
                frames.append(json.loads(frame))
        except asyncio.CancelledError:
            frames.append({"type": "cancelled"})

    asyncio.run(go())
    db.expire_all()
    return frames, db.get(Run, bundle.run.id), engine


def _converse(db, make, script, *, agent_mode=True, **kwargs):
    """A new Run, played over ``script``. Returns (frames, run, engine)."""
    bundle = _bundle(make, agent_mode=agent_mode)
    return _play(db, bundle, script, assistant_mode=agent_mode, **kwargs)


def _status(run):
    """The Run's status as the API says it (the enum's value)."""
    status = run.status
    return getattr(status, "value", status)


def _events(db, run_id):
    return list(
        db.execute(
            select(ExecutionEvent)
            .where(ExecutionEvent.origin_run_id == run_id)
            .order_by(ExecutionEvent.id)
        ).scalars()
    )


def _types(db, run_id):
    return [event.event_type for event in _events(db, run_id)]


# --- INV-HRN-01 --------------------------------------------------------------------------------


@pytest.mark.invariant("INV-HRN-01")
@pytest.mark.parametrize(
    "stored, expected",
    [
        ("autonomous", True),
        ("1", True),
        ("true", True),
        (True, True),
        ("standard", False),
        ("0", False),
        ("false", False),
        (False, False),
        (None, False),
        ("", False),
        ("agent", False),
    ],
)
def test_agent_mode_is_on_only_for_a_stored_affirmative(stored, expected):
    assert is_agent_mode(stored) is expected


@pytest.mark.invariant("INV-HRN-01")
def test_ordinary_chat_leaves_no_trace_of_the_harness(db, make):
    frames, run, engine = _converse(
        db, make, ["tool", "tool", "answer"], agent_mode=False
    )

    assert _status(run) == "completed"
    assert engine.tool_log == ["perform_web_search", "perform_web_search"]
    # no attempt, no actor, no event: the ledger is exactly what it was
    assert db.execute(select(RunExecutionEpoch)).first() is None
    assert db.execute(select(ExecutionActor)).first() is None
    assert db.execute(select(ExecutionEvent)).first() is None
    # the Actions carry no turn: ordinary chat never wrote one
    assert [a.turn_index for a in db.query(Action).all()] == [0, 0]
    assert engine._native_exec.harness is None


@pytest.mark.invariant("INV-HRN-01")
def test_a_run_created_in_standard_mode_ignores_an_assistant_that_is_now_in_agent_mode(
    db, make
):
    # the assistant says agent mode, the Run was created without it: the Run's snapshot decides
    bundle = _bundle(make, agent_mode=False)

    frames, run, engine = _play(db, bundle, ["tool", "answer"], assistant_mode=True)

    assert _status(run) == "completed"
    assert db.execute(select(RunExecutionEpoch)).first() is None
    assert engine._native_exec.harness is None


@pytest.mark.invariant("INV-HRN-01")
def test_the_hooks_leave_an_ordinary_run_alone_even_when_it_has_an_attempt(db, make):
    """A Run in the ledger for another reason (a research delegation) is not an agent's Run."""
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.services.actions_service import ActionService
    from src.api.entities_api.services.runs_service import RunService

    bundle = _bundle(make, agent_mode=False)
    with SessionLocal.begin() as session:
        ExecutionLedgerService().reserve_epoch(
            session, run_id=bundle.run.id, root_run_id=bundle.run.id
        )
    service = ActionService()
    action = service.create_action(
        ValidationInterface.ActionCreate(
            tool_name="perform_web_search",
            run_id=bundle.run.id,
            tool_call_id="call_o",
            function_args={},
        )
    )
    service.update_action_status(
        action.id, ValidationInterface.ActionUpdate(status="completed", result={})
    )
    RunService().update_run_status(bundle.run.id, "failed")

    db.expire_all()
    assert _types(db, bundle.run.id) == []
    # its attempt is as it was reserved: only the code that began it ends it
    assert db.execute(select(RunExecutionEpoch)).scalar_one().state == "reserved"


@pytest.mark.invariant("INV-HRN-01")
@pytest.mark.invariant("INV-HRN-10")
def test_a_delegated_child_of_an_agent_run_gets_no_session_and_no_events(db, make):
    """A research worker's Run is part of its parent's attempt: it is not an agent session."""
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.harness.progress import build_progress
    from src.api.entities_api.services.actions_service import ActionService
    from src.api.entities_api.services.runs_service import RunService

    parent = _bundle(make)
    asyncio.run(open_session(parent.run.id, budget=200))
    child = make.run(
        parent.owner, parent.thread, parent.assistant, agent_mode="autonomous"
    )
    with SessionLocal.begin() as session:
        ExecutionLedgerService().reserve_epoch(
            session, run_id=child.id, root_run_id=parent.run.id
        )

    assert asyncio.run(open_session(child.id, budget=200)) is None
    service = ActionService()
    action = service.create_action(
        ValidationInterface.ActionCreate(
            tool_name="perform_web_search",
            run_id=child.id,
            tool_call_id="call_child",
            function_args={},
        )
    )
    service.update_action_status(
        action.id, ValidationInterface.ActionUpdate(status="completed", result={})
    )
    RunService().update_run_status(child.id, "completed")

    db.expire_all()
    # nothing of the child is the harness's, and its attempt is left as its parent keeps it
    assert _types(db, child.id) == []
    epoch = db.execute(
        select(RunExecutionEpoch).where(RunExecutionEpoch.run_id == child.id)
    ).scalar_one()
    assert epoch.state == "reserved"
    assert build_progress(db, db.get(Run, child.id))["attempt"] is None
    # the parent's attempt goes on, as it was
    assert _types(db, parent.run.id) == ["agent_session_started"]


#: A model of each provider whose workers run the engine's loop (DeepSeek's own route answers
#: without one: no tools, no turns).
WORKER_MODELS = {
    "bedrock/": "bedrock/qwen.qwen3-coder-next",
    "hyperbolic/": "hyperbolic/meta-llama/Llama-3.3-70B-Instruct",
    "ollama/": "ollama/qwen3:4b",
    "together-ai/": "together-ai/Qwen/Qwen3-Coder-Next-FP8",
    "vllm/": "vllm/Qwen/Qwen3-4B",
}


@pytest.mark.invariant("INV-HRN-01")
@pytest.mark.parametrize("agent_mode", [True, False])
@pytest.mark.parametrize("provider", sorted(WORKER_MODELS))
def test_the_worker_core_builds_for_each_provider_runs_an_agent_mode_run_in_the_harness(
    db, make, monkeypatch, provider, agent_mode
):
    """Core's arbiter builds a worker for each call and tells it no Assistant: the engine takes
    it from the call, before it decides whether the harness applies."""
    from src.api.entities_api.orchestration.engine import inference_provider_selector
    from src.api.entities_api.orchestration.engine.inference_arbiter import (
        InferenceArbiter,
    )

    assert set(inference_provider_selector.TOP_LEVEL_ROUTING_MAP) == set(WORKER_MODELS)
    model = WORKER_MODELS[provider]
    bundle = _bundle(make, agent_mode=agent_mode)
    bundle.assistant.agent_mode = agent_mode
    db.commit()
    selector = inference_provider_selector.InferenceProviderSelector(
        InferenceArbiter(redis=SharedRedis())
    )
    handler, _ = selector.select_provider(model)
    worker = type(handler._get_specific_handler_instance(model))
    models: list = []

    async def answers(self, thread_id, message_id, run_id, assistant_id, model, **kw):
        models.append(model)
        yield json.dumps({"type": "content", "content": "Done.", "run_id": run_id})
        yield json.dumps({"type": "status", "status": "complete", "run_id": run_id})

    monkeypatch.setattr(worker, "stream", answers)

    async def go():
        async for _ in handler.process_conversation(
            thread_id=bundle.thread.id,
            message_id=None,
            run_id=bundle.run.id,
            assistant_id=bundle.assistant.id,
            model=model,
            api_key="key",
        ):
            pass

    asyncio.run(go())

    db.expire_all()
    assert models == [model]
    assert _status(db.get(Run, bundle.run.id)) == "completed"
    attempts = db.execute(select(RunExecutionEpoch)).scalars().all()
    if agent_mode:
        assert [(a.run_id, a.state) for a in attempts] == [
            (bundle.run.id, "completed")
        ]
        assert v.TURN_STARTED in _types(db, bundle.run.id)
    else:
        assert attempts == [] and _types(db, bundle.run.id) == []


# --- INV-HRN-02 --------------------------------------------------------------------------------

LIFECYCLE_RUN_STATUSES = {
    "queued",
    "in_progress",
    "pending_action",
    "completed",
    "failed",
    "cancelling",
    "cancelled",
    "expired",
}
LIFECYCLE_ACTION_STATUSES = {
    "pending",
    "processing",
    "completed",
    "failed",
    "cancelled",
}


@pytest.mark.invariant("INV-HRN-02")
def test_an_agent_run_uses_only_the_statuses_the_lifecycle_already_has(db, make):
    runs = []
    for script in (
        ["tool", "answer"],
        ["empty", "empty"],
        ["tool", "client_tool"],
        ["tool", "crash_tool"],
    ):
        frames, run, engine = _converse(db, make, script)
        runs.append(run)

    assert {r.status.name for r in runs} <= LIFECYCLE_RUN_STATUSES
    assert {a.status for a in db.query(Action).all()} <= LIFECYCLE_ACTION_STATUSES
    # every event type the harness wrote is one of its own names
    names = {
        e.event_type
        for e in db.query(ExecutionEvent).all()
        if e.event_type.startswith("agent_")
    }
    assert names <= {
        v.SESSION_STARTED,
        v.SESSION_CONTINUED,
        v.SESSION_RECOVERED,
        v.SESSION_RELEASED,
        v.LEASE_EXPIRED,
        v.TURN_STARTED,
        v.CHECKPOINT,
        v.ACTION_STARTED,
        v.ACTION_FINISHED,
        v.ACTION_UNRESOLVED,
        *v.RUN_ENDED.values(),
    }


@pytest.mark.invariant("INV-HRN-02")
def test_a_cancelled_agent_run_cannot_be_revived_by_a_late_write(db, make):
    from fastapi import HTTPException

    from src.api.entities_api.services.runs_service import RunService

    bundle = _bundle(make)
    asyncio.run(open_session(bundle.run.id, budget=200))
    service = RunService()
    service.cancel_run(bundle.run.id, user_id=bundle.owner.id)

    with pytest.raises(HTTPException) as refusal:
        service.update_run_status(bundle.run.id, "completed")

    assert refusal.value.status_code == 409
    db.expire_all()
    assert _status(db.get(Run, bundle.run.id)) == "cancelled"


@pytest.mark.invariant("INV-HRN-02")
def test_the_harness_declares_no_table_and_no_column():
    import ast
    from pathlib import Path

    import src.api.entities_api.harness as package

    root = Path(package.__file__).parent
    declared = []
    for path in sorted(root.glob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if name in {"Column", "Table", "declarative_base", "mapped_column"}:
                    declared.append((path.name, name))
            if isinstance(node, ast.Assign) and any(
                getattr(t, "id", "") == "__tablename__" for t in node.targets
            ):
                declared.append((path.name, "__tablename__"))
    assert declared == []


# --- INV-HRN-03 --------------------------------------------------------------------------------

TWO_TOOL_TURNS = [
    "agent_session_started",
    "agent_turn_started",
    "agent_action_started",
    "agent_action_finished",
    "agent_checkpoint",
    "agent_turn_started",
    "agent_action_started",
    "agent_action_finished",
    "agent_checkpoint",
    "agent_turn_started",
    "agent_run_completed",
]


@pytest.mark.invariant("INV-HRN-03")
def test_every_turn_and_action_of_an_agent_run_is_recorded_in_order(db, make):
    frames, run, engine = _converse(db, make, ["tool", "tool", "answer"])

    assert _status(run) == "completed"
    assert _types(db, run.id) == TWO_TOOL_TURNS
    events = _events(db, run.id)
    # the turns are numbered, and each Action carries the turn that asked for it
    assert [e.details["turn"] for e in events if e.event_type == v.TURN_STARTED] == [
        1,
        2,
        3,
    ]
    actions = db.query(Action).order_by(Action.triggered_at, Action.id).all()
    assert [a.turn_index for a in actions] == [1, 2]
    started = [e for e in events if e.event_type == v.ACTION_STARTED]
    finished = [e for e in events if e.event_type == v.ACTION_FINISHED]
    assert [e.action_id_snapshot for e in started] == [a.id for a in actions]
    assert [e.action_id_snapshot for e in finished] == [a.id for a in actions]
    assert [e.tool_call_id_snapshot for e in started] == ["call_0", "call_1"]
    assert all(
        e.details["tool_name"] == "perform_web_search" for e in started + finished
    )
    # one attempt, ended with the Run, under one actor that stands for the Run's assistant
    epoch = db.execute(select(RunExecutionEpoch)).scalar_one()
    assert (epoch.epoch_number, epoch.state, epoch.terminal_status) == (
        1,
        "completed",
        "completed",
    )
    actor = db.execute(select(ExecutionActor)).scalar_one()
    assert (actor.slot, actor.execution_role, actor.state, actor.ephemeral) == (
        "agent",
        "agent_harness",
        "retired",
        False,
    )
    assert actor.assistant_id_snapshot == run.assistant_id
    assert {e.actor_id for e in events} == {actor.id}


@pytest.mark.invariant("INV-HRN-03")
def test_the_events_of_an_agent_run_form_a_verifiable_hash_chain(db, make):
    from src.api.entities_api.services.execution_ledger_integrity import (
        verify_epoch_chain,
    )

    frames, run, engine = _converse(db, make, ["tool", "answer"])
    epoch = db.execute(select(RunExecutionEpoch)).scalar_one()

    report = verify_epoch_chain(db, epoch.id)

    assert report.ok and report.event_count == len(_events(db, run.id))
    # an event that is edited afterwards is found
    first = _events(db, run.id)[1]
    first.details = {**first.details, "turn": 99}
    db.commit()
    assert not verify_epoch_chain(db, epoch.id).ok


@pytest.mark.invariant("INV-HRN-03")
def test_an_action_write_and_its_event_are_one_transaction(db, make, monkeypatch):
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.services.actions_service import ActionService

    bundle = _bundle(make)
    opened = asyncio.run(open_session(bundle.run.id, budget=200))
    service = ActionService()
    created = service.create_action(
        ValidationInterface.ActionCreate(
            tool_name="perform_web_search",
            run_id=bundle.run.id,
            tool_call_id="call_a",
            function_args={},
        ),
        harness_epoch_id=opened.session.epoch_id,
    )
    before = len(_events(db, bundle.run.id))

    real = recorder.record

    def failing(db_, epoch_id, event_type, **kw):
        if event_type == v.ACTION_FINISHED:
            raise RuntimeError("the ledger is unavailable")
        return real(db_, epoch_id, event_type, **kw)

    monkeypatch.setattr(recorder, "record", failing)
    with pytest.raises(RuntimeError):
        service.update_action_status(
            created.id,
            ValidationInterface.ActionUpdate(status="completed", result={"ok": True}),
        )
    monkeypatch.setattr(recorder, "record", real)

    db.expire_all()
    action = db.get(Action, created.id)
    # neither the status nor the event: the write was one transaction
    assert action.status == "pending" and action.result is None
    assert len(_events(db, bundle.run.id)) == before


@pytest.mark.invariant("INV-HRN-03")
def test_an_action_that_a_client_completes_is_recorded_like_one_a_handler_completes(
    db, make
):
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.services.actions_service import ActionService

    bundle = _bundle(make)
    frames, run, engine = _play(db, bundle, ["client_tool"])
    action = db.query(Action).one()
    assert action.status == "pending" and action.turn_index == 1

    ActionService().update_action_status(
        action.id,
        ValidationInterface.ActionUpdate(status="completed", result={"done": 1}),
        user_id=bundle.owner.id,
    )

    # the same end again, from a client that retries or from the platform itself, changes nothing
    # and is not recorded twice
    for writer in (bundle.owner.id, None):
        ActionService().update_action_status(
            action.id,
            ValidationInterface.ActionUpdate(status="completed", result={"done": 1}),
            user_id=writer,
        )

    db.expire_all()
    finished = [
        e for e in _events(db, bundle.run.id) if e.event_type == v.ACTION_FINISHED
    ]
    assert [(e.action_id_snapshot, e.details["status"]) for e in finished] == [
        (action.id, "completed")
    ]


@pytest.mark.invariant("INV-HRN-03")
def test_only_the_terminal_status_of_an_action_ends_it_in_the_record(db, make):
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.services.actions_service import ActionService

    bundle = _bundle(make)
    opened = asyncio.run(open_session(bundle.run.id, budget=200))
    action = _open_action(
        bundle, opened.session, "perform_web_search", "call_s", processing=True
    )

    # the tool began: that is a step of the Action, not its end
    db.expire_all()
    assert _types(db, bundle.run.id) == [
        "agent_session_started",
        "agent_action_started",
    ]

    ActionService().update_action_status(
        action.id,
        ValidationInterface.ActionUpdate(status="completed", result={"ok": True}),
        harness_epoch_id=opened.session.epoch_id,
    )

    db.expire_all()
    finished = [
        e for e in _events(db, bundle.run.id) if e.event_type == v.ACTION_FINISHED
    ]
    assert [(e.action_id_snapshot, e.details["status"]) for e in finished] == [
        (action.id, "completed")
    ]


@pytest.mark.invariant("INV-HRN-03")
@pytest.mark.invariant("INV-HRN-04")
def test_a_handoff_to_a_client_releases_the_run_and_the_next_call_continues_it(
    db, make
):
    bundle = _bundle(make)
    frames, run, engine = _play(db, bundle, ["tool", "client_tool"])

    # the Run waits for its client; the attempt is released, not ended
    assert _status(run) == "action_required"
    assert _types(db, run.id)[-3:] == [
        "agent_action_started",
        "agent_checkpoint",
        "agent_session_released",
    ]
    epoch = db.execute(select(RunExecutionEpoch)).scalar_one()
    assert epoch.state == "running"
    assert lease.lease_state(db, epoch) == lease.RELEASED

    # the client runs its tool and answers; the next call continues the same attempt
    action = db.query(Action).filter(Action.tool_name == "my_function").one()
    asyncio.run(
        engine._native_exec.update_action_status(
            action.id, "completed", result={"ok": 1}
        )
    )
    asyncio.run(
        engine._native_exec.submit_tool_output(
            thread_id=bundle.thread.id,
            assistant_id=bundle.assistant.id,
            tool_call_id=action.tool_call_id,
            content="done",
            action_id=action.id,
        )
    )
    frames, run, engine = _play(db, bundle, ["answer"])

    assert _status(run) == "completed"
    epochs = db.execute(select(RunExecutionEpoch)).scalars().all()
    assert [(e.epoch_number, e.state) for e in epochs] == [(1, "completed")]
    types = _types(db, run.id)
    assert (
        "agent_session_continued" in types and types.count("agent_session_started") == 1
    )
    # the turn count is the durable one: the second call goes on at turn 3, not at 1
    turns = [
        e.details["turn"] for e in _events(db, run.id) if e.event_type == v.TURN_STARTED
    ]
    assert turns == [1, 2, 3]


# --- INV-HRN-04 --------------------------------------------------------------------------------


def _checkpoints(db, run_id):
    return [e for e in _events(db, run_id) if e.event_type == v.CHECKPOINT]


@pytest.mark.invariant("INV-HRN-04")
def test_each_turn_boundary_has_a_checkpoint_that_recomputes_true(db, make):
    frames, run, engine = _converse(db, make, ["tool", "tool", "answer"])

    checkpoints = _checkpoints(db, run.id)

    assert [c.details["turn"] for c in checkpoints] == [1, 2]
    assert all(recorder.verify_checkpoint(db, c) for c in checkpoints)
    # the second checkpoint covers only what the thread gained since the first
    first, second = (
        recorder.parse_checkpoint_id(c.details["checkpoint_id"]) for c in checkpoints
    )
    assert first[1:] == (1, first[2]) and second[1] == 2 and second[2] > first[2]
    assert all(len(c.evidence_sha256) == 64 for c in checkpoints)


@pytest.mark.invariant("INV-HRN-04")
def test_a_checkpoint_no_longer_verifies_when_a_row_it_covers_is_removed_or_changed(
    db, make
):
    frames, run, engine = _converse(db, make, ["tool", "tool", "answer"])
    first, second = _checkpoints(db, run.id)

    message = (
        db.query(Message)
        .filter(Message.role == "tool")
        .order_by(Message.sequence_no)
        .first()
    )
    db.delete(message)
    db.commit()
    assert not recorder.verify_checkpoint(db, first)
    assert recorder.verify_checkpoint(db, second)

    action = db.query(Action).filter(Action.turn_index == 2).one()
    action.tool_name = "something_else"
    db.commit()
    assert not recorder.verify_checkpoint(db, second)


@pytest.mark.invariant("INV-HRN-04")
def test_the_checkpoint_digest_has_a_stable_known_answer():
    # Checkpoints are evidence that outlives a release: the canonical form must not change.
    digest = recorder.checkpoint_digest(
        run_id="run_1",
        generation=1,
        turn=2,
        after_sequence=3,
        last_sequence=5,
        messages=[["m1", 4, "tool", "c1"], ["m2", 5, "assistant", None]],
        actions=[["a1", "c1", "perform_web_search", 2]],
    )
    assert digest == "c78babb3d1a5655e9031dcc045a94b16a92415be69a5aca16828aa317faf6efc"
    assert recorder.parse_checkpoint_id("1.2.5") == (1, 2, 5)
    assert recorder.parse_checkpoint_id("1.2") is None
    assert recorder.parse_checkpoint_id("x.2.5") is None


# --- INV-HRN-05 --------------------------------------------------------------------------------


def _ended(db, run_id):
    """The one outcome event of a Run's attempt, whatever its status."""
    names = set(v.RUN_ENDED.values())
    ended = [e for e in _events(db, run_id) if e.event_type in names]
    assert len(ended) == 1
    return ended[0]


@pytest.mark.invariant("INV-HRN-05", "PI-13")
@pytest.mark.parametrize(
    "script, kwargs, text, reason",
    [
        (["empty", "empty"], {}, safe_errors.EMPTY_REPLY, "empty_reply"),
        (["empty"], {"max_turns": 1}, safe_errors.EMPTY_REPLY, "empty_reply"),
        (["boom"], {}, safe_errors.RUN_FAILED, "internal_error"),
        (
            ["tool", "tool", "tool"],
            {"max_turns": 2},
            "Maximum conversation turns exceeded",
            "max_turns",
        ),
    ],
)
def test_every_way_an_agent_run_fails_is_an_explicit_status_with_a_reason_code(
    db, make, script, kwargs, text, reason
):
    frames, run, engine = _play(db, _bundle(make), script, **kwargs)

    assert _status(run) == "failed" and run.last_error == text
    outcome = _ended(db, run.id)
    assert outcome.event_type == "agent_run_failed"
    assert outcome.details["reason_code"] == reason
    epoch = db.execute(select(RunExecutionEpoch)).scalar_one()
    assert (epoch.state, epoch.terminal_status) == ("failed", "failed")
    assert frames[-1]["type"] == "error"


@pytest.mark.invariant("INV-HRN-05")
@pytest.mark.parametrize(
    "script",
    [
        ["answer"],
        ["tool", "answer"],
        ["empty", "empty"],
        ["boom"],
        ["tool", "client_tool"],
        ["tool", "crash_tool"],
    ],
)
def test_an_agent_run_that_the_engine_has_left_is_ended_or_waits_for_its_client(
    db, make, script
):
    frames, run, engine = _converse(db, make, script)

    status = _status(run)
    assert status in TERMINAL | {"action_required"}
    epoch = db.execute(select(RunExecutionEpoch)).scalar_one()
    if status in TERMINAL:
        # one outcome, the attempt ended with it, nothing is left open
        assert _ended(db, run.id).event_type == f"agent_run_{status}"
        assert (epoch.state, epoch.terminal_status) == (status, status)
        assert {a.status for a in db.query(Action).all()} <= {
            "completed",
            "failed",
            "cancelled",
            "expired",
        }
    else:
        assert epoch.state == "running"
        assert lease.lease_state(db, epoch) == lease.RELEASED


@pytest.mark.invariant("INV-HRN-05")
@pytest.mark.invariant("PI-15")
def test_an_action_that_a_dead_tool_left_open_is_closed_with_its_run(db, make):
    frames, run, engine = _converse(db, make, ["tool", "crash_tool"])

    assert _status(run) == "failed"
    actions = db.query(Action).order_by(Action.triggered_at, Action.id).all()
    assert [a.status for a in actions] == ["completed", "failed"]
    unresolved = [e for e in _events(db, run.id) if e.event_type == v.ACTION_UNRESOLVED]
    assert [
        (e.action_id_snapshot, e.details["status"], e.details["reason_code"])
        for e in unresolved
    ] == [(actions[1].id, "failed", "outcome_unknown")]
    # in the same chain, before the outcome that explains it
    assert _types(db, run.id)[-2:] == ["agent_action_unresolved", "agent_run_failed"]


@pytest.mark.invariant("INV-HRN-05")
def test_what_the_provider_or_a_tool_said_reaches_neither_the_client_nor_the_record(
    db, make
):
    for script in (["boom"], ["tool", "crash_tool"]):
        frames, run, engine = _converse(db, make, script)

        assert _status(run) == "failed"
        shown = json.dumps(frames) + str(run.last_error)
        shown += json.dumps(
            [(e.event_type, e.details) for e in _events(db, run.id)], default=str
        )
        assert LEAK not in shown


@pytest.mark.invariant("INV-HRN-05")
def test_the_turn_budget_belongs_to_the_run_and_not_to_the_call(db, make):
    bundle = _bundle(make)
    frames, run, engine = _play(db, bundle, ["tool", "client_tool"], max_turns=3)
    assert _status(run) == "action_required"
    action = db.query(Action).filter(Action.tool_name == "my_function").one()
    asyncio.run(
        engine._native_exec.update_action_status(
            action.id, "completed", result={"ok": 1}
        )
    )
    asyncio.run(
        engine._native_exec.submit_tool_output(
            thread_id=bundle.thread.id,
            assistant_id=bundle.assistant.id,
            tool_call_id=action.tool_call_id,
            content="done",
            action_id=action.id,
        )
    )

    # two of the three turns were used by the first call: the second call has one left
    frames, run, engine = _play(db, bundle, ["tool", "tool"], max_turns=3)

    assert engine.played == ["tool"]
    assert _status(run) == "failed"
    assert run.last_error == "Maximum conversation turns exceeded"
    assert _ended(db, run.id).details["reason_code"] == "max_turns"
    assert [
        e.details["turn"] for e in _events(db, run.id) if e.event_type == v.TURN_STARTED
    ] == [1, 2, 3]


@pytest.mark.invariant("INV-HRN-05")
def test_the_turn_budget_is_the_one_read_with_the_lease(db, make, monkeypatch):
    # The engine reads the Run before it takes the lease. What another worker wrote since is
    # read again with the lease, and that count holds.
    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )

    bundle = _bundle(make)
    db.get(Run, bundle.run.id).current_turn = 2
    db.commit()
    read = NativeExecutionService.retrieve_run

    async def read_before_it_was_written(self, run_id):
        return (await read(self, run_id)).model_copy(update={"current_turn": 0})

    monkeypatch.setattr(
        NativeExecutionService, "retrieve_run", read_before_it_was_written
    )
    frames, run, engine = _play(db, bundle, ["tool", "tool"], max_turns=3)

    assert engine.played == ["tool"]
    assert _status(run) == "failed"
    assert run.last_error == "Maximum conversation turns exceeded"


@pytest.mark.invariant("PI-15")
def test_a_run_is_not_ended_unless_its_attempt_ends_with_it(db, make, monkeypatch):
    from src.api.entities_api.services.runs_service import RunService

    bundle = _bundle(make)
    opened = asyncio.run(open_session(bundle.run.id, budget=200))
    real = recorder.record

    def failing(db_, epoch_id, event_type, **kw):
        if event_type == v.RUN_ENDED["failed"]:
            raise RuntimeError("the ledger is unavailable")
        return real(db_, epoch_id, event_type, **kw)

    monkeypatch.setattr(recorder, "record", failing)
    with pytest.raises(RuntimeError):
        RunService().update_run_status(bundle.run.id, "failed")
    monkeypatch.setattr(recorder, "record", real)

    # neither half landed: the Run keeps its status and its attempt keeps running
    db.expire_all()
    assert _status(db.get(Run, bundle.run.id)) == "queued"
    epoch = db.get(RunExecutionEpoch, opened.session.epoch_id)
    assert epoch.state == "running"
    assert db.execute(select(ExecutionActor)).scalar_one().state == "active"
    assert _types(db, bundle.run.id) == ["agent_session_started"]


@pytest.mark.invariant("PI-15")
def test_a_completed_run_keeps_an_action_that_still_waits_for_its_client(db, make):
    from src.api.entities_api.services.runs_service import RunService

    bundle = _bundle(make)
    opened = asyncio.run(open_session(bundle.run.id, budget=200))
    waiting = _open_action(bundle, opened.session, "my_function", "call_w")

    RunService().update_run_status(bundle.run.id, "completed")

    # completion is the engine's own verdict: it changes no Action, and it ends the attempt
    db.expire_all()
    assert db.get(Action, waiting.id).status == "pending"
    assert _ended(db, bundle.run.id).event_type == "agent_run_completed"
    epoch = db.execute(select(RunExecutionEpoch)).scalar_one()
    assert (epoch.state, epoch.terminal_status) == ("completed", "completed")


# --- INV-HRN-06 --------------------------------------------------------------------------------


@pytest.mark.invariant("INV-HRN-06")
@pytest.mark.invariant("PI-15")
def test_an_owner_cancel_from_another_process_stops_the_engine_and_ends_the_attempt(
    db, make
):
    from src.api.entities_api.services.runs_service import RunService

    bundle = _bundle(make)

    async def cancel(engine, n, turn):
        if n == 1:  # while the second turn is being answered
            RunService().cancel_run(bundle.run.id, user_id=bundle.owner.id)

    frames, run, engine = _play(
        db, bundle, ["tool", "tool", "answer"], before_turn=cancel
    )

    assert _status(run) == "cancelled"
    assert frames[-1] == {"type": "cancelled"}
    # the engine stopped: no third turn, and no Action began after the cancel
    assert engine.played == ["tool", "tool"]
    assert [a.turn_index for a in db.query(Action).all()] == [1]
    outcome = _ended(db, run.id)
    assert outcome.event_type == "agent_run_cancelled"
    assert outcome.details["reason_code"] == "cancelled"
    epoch = db.execute(select(RunExecutionEpoch)).scalar_one()
    assert (epoch.state, epoch.terminal_status) == ("cancelled", "cancelled")
    # nothing was recorded after the outcome
    assert _types(db, run.id)[-1] == "agent_run_cancelled"


@pytest.mark.invariant("INV-HRN-06")
@pytest.mark.invariant("INV-RUN-04")
@pytest.mark.parametrize("agent_mode", [True, False])
def test_a_cancel_that_the_engine_meets_at_its_own_write_is_no_failure_of_the_run(
    db, make, monkeypatch, agent_mode
):
    """The engine checks that nobody cancelled the Run, and the cancel comes before it writes."""
    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )
    from src.api.entities_api.services.runs_service import RunService

    bundle = _bundle(make, agent_mode=agent_mode)
    check = NativeExecutionService.assert_execution_active

    async def cancelled_after_the_check(self, run_id):
        await check(self, run_id)
        RunService().cancel_run(run_id, user_id=bundle.owner.id)

    monkeypatch.setattr(
        NativeExecutionService, "assert_execution_active", cancelled_after_the_check
    )
    frames, run, engine = _play(db, bundle, ["answer"], assistant_mode=agent_mode)

    assert engine.played == []
    assert (_status(run), run.last_error) == ("cancelled", None)


@pytest.mark.invariant("INV-HRN-06")
@pytest.mark.invariant("PI-15")
def test_cancelling_a_run_closes_the_actions_it_left_open_and_retires_its_actor(
    db, make
):
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.services.actions_service import ActionService
    from src.api.entities_api.services.runs_service import RunService

    bundle = _bundle(make)
    opened = asyncio.run(open_session(bundle.run.id, budget=200))
    action = ActionService().create_action(
        ValidationInterface.ActionCreate(
            tool_name="perform_web_search",
            run_id=bundle.run.id,
            tool_call_id="call_open",
            function_args={},
        ),
        harness_epoch_id=opened.session.epoch_id,
    )

    RunService().cancel_run(bundle.run.id, user_id=bundle.owner.id)

    db.expire_all()
    assert db.get(Action, action.id).status == "cancelled"
    unresolved = [
        e for e in _events(db, bundle.run.id) if e.event_type == v.ACTION_UNRESOLVED
    ]
    assert [
        (e.action_id_snapshot, e.details["status"], e.details["reason_code"])
        for e in unresolved
    ] == [(action.id, "cancelled", "cancelled")]
    assert _types(db, bundle.run.id)[-2:] == [
        "agent_action_unresolved",
        "agent_run_cancelled",
    ]
    assert db.execute(select(ExecutionActor)).scalar_one().state == "retired"


@pytest.mark.invariant("INV-HRN-06")
def test_a_client_that_goes_away_cancels_the_run_and_its_attempt(db, make):
    async def disconnect(engine, n, turn):
        if n == 1:
            raise asyncio.CancelledError()

    bundle = _bundle(make)
    frames, run, engine = _play(
        db, bundle, ["tool", "tool", "answer"], before_turn=disconnect
    )

    assert _status(run) == "cancelled"
    assert _ended(db, run.id).details["reason_code"] == "cancelled"
    assert db.execute(select(RunExecutionEpoch)).scalar_one().state == "cancelled"


@pytest.mark.invariant("INV-HRN-06")
def test_a_cancelled_run_is_never_opened_again_and_cannot_be_revived(db, make):
    bundle = _bundle(make, status="cancelled")

    assert asyncio.run(open_session(bundle.run.id, budget=200)) is None
    frames, run, engine = _play(db, bundle, ["answer"])

    assert _status(run) == "cancelled"
    assert (
        engine.played == []
    )  # the engine's own check stopped it before any model call
    assert db.execute(select(RunExecutionEpoch)).first() is None


# --- INV-HRN-07 --------------------------------------------------------------------------------


@pytest.mark.invariant("INV-HRN-07")
def test_the_progress_route_answers_another_tenants_run_like_a_missing_one(db, make):
    from invariant_support import answer, principal

    from src.api.entities_api.routers.runs_router import get_run_harness

    owner, stranger = make.user(), make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant, agent_mode="autonomous")

    own = answer(get_run_harness, run.id, db=db, auth_key=principal(owner.id))
    foreign = answer(
        get_run_harness, run.id, db=db, auth_key=principal(stranger.id), asked=(run.id,)
    )
    missing = answer(
        get_run_harness,
        "run_missing",
        db=db,
        auth_key=principal(stranger.id),
        asked=("run_missing",),
    )

    assert own[0] is None and own[1]["run_id"] == run.id
    assert foreign == missing == (404, "Run not found.")


ALLOWED_IMPORTS = {
    # the standard library
    "__future__",
    "asyncio",
    "logging",
    "dataclasses",
    "os",
    "re",
    "time",
    "typing",
    # the database
    "sqlalchemy",
    "projectdavid_orm",
    "src.api.entities_api.db.database",
    "src.api.entities_api.db.isolation",
    "src.api.entities_api.models.models",
    # the ledger the harness writes to, and what every service uses to run a blocking call
    "src.api.entities_api.services.execution_ledger_service",
    "src.api.entities_api.services.request_activity",
    # fixed texts
    "src.api.entities_api.utilities",
    "src.api.entities_api.utilities.safe_errors",
    # itself
    "src.api.entities_api.harness",
}


@pytest.mark.invariant("INV-HRN-07")
def test_the_harness_imports_no_provider_no_tool_handler_and_no_network_client():
    import ast
    from pathlib import Path

    import src.api.entities_api.harness as package

    stray = []
    for path in sorted(Path(package.__file__).parent.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""] if node.level == 0 else ["<relative>"]
            else:
                continue
            for name in names:
                allowed = any(
                    name == ok or name.startswith(ok + ".") for ok in ALLOWED_IMPORTS
                )
                if not allowed:
                    stray.append((path.name, name))
    assert stray == []


@pytest.mark.invariant("INV-HRN-07")
def test_agent_mode_does_not_change_which_tools_a_model_may_call(db, make):
    def what_happens(agent_mode):
        bundle = _bundle(make, agent_mode=agent_mode)
        # the engine's own routing; the assistant has opted into no platform tool
        frames, run, engine = _play(
            db, bundle, ["tool", "answer"], assistant_mode=agent_mode, real_tools=True
        )
        messages = (
            db.query(Message)
            .filter(Message.thread_id == bundle.thread.id, Message.role == "tool")
            .all()
        )
        return (
            _status(run),
            db.query(Action).filter(Action.run_id == run.id).count(),
            [m.content for m in messages],
        )

    ordinary, agent = what_happens(False), what_happens(True)

    assert ordinary == agent
    status, actions, contents = agent
    assert status == "completed" and actions == 0
    assert len(contents) == 1 and "not available to this assistant" in contents[0]


# --- INV-HRN-08 --------------------------------------------------------------------------------


def _age_lease(db, epoch_id, seconds):
    """Make the worker of an attempt look as if it had last been heard of ``seconds`` ago."""
    db.expire_all()
    epoch = db.get(RunExecutionEpoch, epoch_id)
    epoch.last_seen_at = int(time.time()) - seconds
    db.commit()


def _stale(db, epoch_id):
    _age_lease(db, epoch_id, lease.stall_seconds() + 5)


@pytest.mark.invariant("INV-HRN-08")
def test_a_worker_that_holds_the_lease_keeps_the_run_to_itself(db, make):
    bundle = _bundle(make)
    first = asyncio.run(open_session(bundle.run.id, budget=200))
    assert first.kind == "started" and first.session.generation == 1

    with pytest.raises(HarnessBusy):
        asyncio.run(open_session(bundle.run.id, budget=200))

    # an engine that is asked to execute the Run refuses before it touches anything
    frames, run, engine = _play(db, bundle, ["answer"])
    assert frames == [
        {
            "type": "error",
            "content": safe_errors.RUN_ALREADY_EXECUTING,
            "run_id": bundle.run.id,
        }
    ]
    assert engine.played == []
    assert _status(run) == "queued" and db.query(Action).count() == 0
    assert _types(db, bundle.run.id) == ["agent_session_started"]
    assert db.execute(select(RunExecutionEpoch)).scalars().all()[0].state == "running"


@pytest.mark.invariant("INV-HRN-08")
def test_an_engine_that_cannot_open_its_session_does_not_execute_the_run(db, make):
    bundle = _bundle(make)
    make.receipt(
        bundle.owner, "pending"
    )  # the account is under erasure: the ledger admits no attempt

    frames, run, engine = _play(db, bundle, ["answer"])

    # no lease, so no execution: the Run fails in the product's words, and nothing ran or was recorded
    assert _status(run) == "failed" and run.last_error == safe_errors.RUN_FAILED
    assert frames[-1]["type"] == "error"
    assert engine.played == [] and db.query(Action).count() == 0
    assert _types(db, run.id) == []
    assert db.execute(select(RunExecutionEpoch)).first() is None


@pytest.mark.invariant("INV-HRN-08")
def test_the_lease_is_held_released_stalled_or_ended(db, make):
    from src.api.entities_api.services.runs_service import RunService

    bundle = _bundle(make)
    assert lease.lease_state(db, None) == lease.NONE
    opened = asyncio.run(open_session(bundle.run.id, budget=200))
    db.expire_all()
    epoch = db.get(RunExecutionEpoch, opened.session.epoch_id)
    base = int(epoch.last_seen_at or epoch.created_at)
    stall = lease.stall_seconds()

    assert lease.lease_state(db, epoch, now=base + stall) == lease.HELD
    assert lease.lease_state(db, epoch, now=base + stall + 1) == lease.STALLED

    # a worker that hands the Run back is not stalled, however long ago it did
    asyncio.run(opened.session.release("action_required"))
    db.expire_all()
    epoch = db.get(RunExecutionEpoch, opened.session.epoch_id)
    assert lease.lease_state(db, epoch, now=base + 100 * stall) == lease.RELEASED

    RunService().cancel_run(bundle.run.id, user_id=bundle.owner.id)
    db.expire_all()
    assert lease.lease_state(db, db.get(RunExecutionEpoch, epoch.id)) == lease.ENDED
    # an ended attempt cannot be renewed: a worker that tries learns that it is not the owner
    assert lease.renew(db, epoch.id) is False


@pytest.mark.invariant("INV-HRN-08")
def test_the_stall_window_is_never_shorter_than_three_heartbeats(monkeypatch):
    monkeypatch.setenv("AGENT_HARNESS_HEARTBEAT_SECONDS", "10")
    monkeypatch.setenv("AGENT_HARNESS_STALL_SECONDS", "5")
    assert (lease.heartbeat_seconds(), lease.stall_seconds()) == (10, 30)

    monkeypatch.setenv("AGENT_HARNESS_STALL_SECONDS", "not a number")
    assert lease.stall_seconds() == 120

    monkeypatch.setenv("AGENT_HARNESS_HEARTBEAT_SECONDS", "0")
    monkeypatch.delenv("AGENT_HARNESS_STALL_SECONDS")
    assert (lease.heartbeat_seconds(), lease.stall_seconds()) == (1, 120)


@pytest.mark.invariant("INV-HRN-08")
def test_a_lease_that_nobody_renews_goes_stale_and_the_next_worker_takes_over(db, make):
    bundle = _bundle(make)
    first = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _stale(db, first.epoch_id)

    second = asyncio.run(open_session(bundle.run.id, budget=200))

    assert second.kind == "recovered" and second.session.generation == 2
    db.expire_all()
    epochs = (
        db.execute(select(RunExecutionEpoch).order_by(RunExecutionEpoch.epoch_number))
        .scalars()
        .all()
    )
    assert [(e.epoch_number, e.state) for e in epochs] == [
        (1, "failed"),
        (2, "running"),
    ]
    actors = {a.epoch_id: a.state for a in db.execute(select(ExecutionActor)).scalars()}
    assert actors == {epochs[0].id: "retired", epochs[1].id: "active"}
    events = _events(db, bundle.run.id)
    assert [e.event_type for e in events] == [
        "agent_session_started",
        "agent_lease_expired",
        "agent_session_recovered",
    ]
    assert [e.epoch_id for e in events] == [epochs[0].id, epochs[0].id, epochs[1].id]
    assert (
        events[1].details["reason_code"]
        == events[2].details["reason_code"]
        == "lease_expired"
    )


@pytest.mark.invariant("INV-HRN-08")
def test_a_worker_that_was_taken_over_can_no_longer_write_the_run(db, make):
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.services.actions_service import ActionService
    from src.api.entities_api.services.runs_service import RunService

    bundle = _bundle(make)
    old = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _stale(db, old.epoch_id)
    new = asyncio.run(open_session(bundle.run.id, budget=200)).session
    spec = ValidationInterface.ActionCreate(
        tool_name="perform_web_search",
        run_id=bundle.run.id,
        tool_call_id="call_late",
        function_args={},
    )

    with pytest.raises(HarnessFenced):
        ActionService().create_action(spec, harness_epoch_id=old.epoch_id)
    with pytest.raises(HarnessFenced):
        RunService().update_run_status(
            bundle.run.id, "completed", harness_epoch_id=old.epoch_id
        )
    with pytest.raises(HarnessFenced):
        RunService().update_run_fields(
            bundle.run.id, current_turn=99, harness_epoch_id=old.epoch_id
        )
    for refused in (
        lambda: old.assert_current(),
        lambda: old.turn_started(5, "in_progress"),
        lambda: old.checkpoint(5, "continue"),
        lambda: old.release("action_required"),
    ):
        with pytest.raises(HarnessFenced):
            asyncio.run(refused())
    assert old.fenced

    db.expire_all()
    run = db.get(Run, bundle.run.id)
    assert db.query(Action).count() == 0
    assert (run.current_turn or 0) != 99 and _status(run) == "queued"
    # the new generation writes as before
    created = ActionService().create_action(spec, harness_epoch_id=new.epoch_id)
    assert db.query(Action).filter(Action.id == created.id).count() == 1
    # a write that names no attempt (an owner's, a client's) is not a stale worker's: never fenced
    RunService().update_run_status(bundle.run.id, "failed")
    db.expire_all()
    assert _status(db.get(Run, bundle.run.id)) == "failed"


@pytest.mark.invariant("INV-HRN-08")
def test_an_engine_that_was_taken_over_stops_without_touching_the_run(db, make):
    bundle = _bundle(make)
    taken = {}

    async def take_over(engine, n, turn):
        if n == 1:  # the worker stalls in its second turn and another begins
            first = db.execute(select(RunExecutionEpoch)).scalars().one()
            _stale(db, first.id)
            taken["opened"] = await open_session(bundle.run.id, budget=200)

    frames, run, engine = _play(
        db, bundle, ["tool", "tool", "answer"], before_turn=take_over
    )

    assert taken["opened"].kind == "recovered"
    assert frames[-1] == {
        "type": "error",
        "content": safe_errors.RUN_SUPERSEDED,
        "run_id": bundle.run.id,
    }
    # the first generation's Action stands; nothing of the second turn was written
    assert [a.turn_index for a in db.query(Action).all()] == [1]
    assert _status(run) == "in_progress"
    assert engine.played == ["tool", "tool"]
    epochs = (
        db.execute(select(RunExecutionEpoch).order_by(RunExecutionEpoch.epoch_number))
        .scalars()
        .all()
    )
    assert [(e.epoch_number, e.state) for e in epochs] == [
        (1, "failed"),
        (2, "running"),
    ]


@pytest.mark.invariant("INV-HRN-08")
def test_every_write_the_engine_makes_carries_its_attempt(db, make):
    bundle = _bundle(make)
    old = asyncio.run(open_session(bundle.run.id, budget=200)).session
    action = _open_action(bundle, old, "perform_web_search", "call_w", processing=True)
    _stale(db, old.epoch_id)
    asyncio.run(
        open_session(bundle.run.id, budget=200)
    )  # a newer attempt owns the Run now

    native = _engine(True, bundle.thread, bundle.assistant, [])._native_exec
    native.harness = old  # the engine that was presumed lost
    writes = (
        lambda: native.create_action(
            tool_name="perform_web_search",
            run_id=bundle.run.id,
            tool_call_id="call_x",
            function_args={},
        ),
        lambda: native.update_action_status(action.id, "completed", result={}),
        lambda: native.update_run_status(bundle.run.id, "completed"),
        lambda: native.update_run_fields(bundle.run.id, current_turn=99),
    )
    for write in writes:
        with pytest.raises(HarnessFenced):
            asyncio.run(write())

    db.expire_all()
    run = db.get(Run, bundle.run.id)
    assert (run.current_turn or 0) != 99 and _status(run) == "queued"
    assert db.query(Action).count() == 1
    assert db.get(Action, action.id).status == "processing"


@pytest.mark.invariant("INV-HRN-08")
def test_a_worker_that_was_taken_over_can_no_longer_write_the_thread(db, make):
    # The call that the worker was busy with has its answer, the recovery's. A second answer, or
    # the reply of a model call that the new attempt knows nothing of, would leave a thread that
    # providers refuse from then on.
    from src.api.entities_api.services.runs_service import RunService

    bundle = _bundle(make)
    old = asyncio.run(open_session(bundle.run.id, budget=200)).session
    action = _open_action(bundle, old, "perform_web_search", "call_w", processing=True)
    _stale(db, old.epoch_id)
    opened = asyncio.run(open_session(bundle.run.id, budget=200))
    current, late = (
        _engine(True, bundle.thread, bundle.assistant, []) for _ in range(2)
    )
    current._native_exec.harness = opened.session
    late._native_exec.harness = old  # the engine that was presumed lost
    asyncio.run(
        opened.session.resolve_unresolved(
            current._native_exec, opened.unresolved, is_client_tool=lambda name: False
        )
    )

    row = {"thread_id": bundle.thread.id, "assistant_id": bundle.assistant.id}
    call, reply = {**row, "tool_call_id": "call_w"}, {**row, "run_id": bundle.run.id}
    writes = (
        lambda engine: engine._native_exec.submit_tool_output(
            **call, content="an answer", action_id=action.id
        ),
        # the path that most handlers share, which tells the thread about its own failure too
        lambda engine: engine.submit_tool_output(
            **call, content="an answer", action=action
        ),
        lambda engine: engine._native_exec.submit_failed_tool_execution(
            tool_name="perform_web_search",
            run_id=bundle.run.id,
            **call,
            error_message="a refusal",
        ),
        lambda engine: engine.finalize_conversation("a reply", **reply),
        lambda engine: engine.handle_error("an error", **reply),
    )
    for write in writes:
        with pytest.raises(HarnessFenced):
            asyncio.run(write(late))

    def thread():
        db.expire_all()
        rows = db.query(Message).order_by(Message.sequence_no).all()
        return [(row.role, row.content) for row in rows]

    recovered = ("tool", safe_errors.ACTION_OUTCOME_UNKNOWN)
    assert thread() == [recovered]

    # the attempt that holds the Run writes as before
    asyncio.run(writes[0](current))
    asyncio.run(writes[3](current))
    written = [recovered, ("tool", "an answer"), ("assistant", "a reply")]
    assert thread() == written
    # and an attempt that has merely ended was not superseded: its last answer is kept
    RunService().update_run_status(bundle.run.id, "cancelled")
    asyncio.run(writes[0](current))
    assert thread() == [*written, ("tool", "an answer")]


@pytest.mark.invariant("INV-HRN-08")
def test_a_working_session_renews_its_lease_and_a_closed_one_does_not(
    db, make, monkeypatch
):
    monkeypatch.setenv("AGENT_HARNESS_HEARTBEAT_SECONDS", "1")
    bundle = _bundle(make)

    def last_seen(epoch_id):
        db.expire_all()
        return db.get(RunExecutionEpoch, epoch_id).last_seen_at

    async def wait(seconds):
        # the suite replaces asyncio.sleep; a real wait is needed to let a heartbeat pass
        await asyncio.get_running_loop().run_in_executor(None, time.sleep, seconds)

    async def go():
        session = (await open_session(bundle.run.id, budget=200)).session
        _age_lease(db, session.epoch_id, 60)
        session.start_heartbeat()
        await wait(1.8)
        renewed = last_seen(session.epoch_id)
        await session.close()
        _age_lease(db, session.epoch_id, 60)
        aged = last_seen(session.epoch_id)
        await wait(1.8)
        return renewed, aged, last_seen(session.epoch_id)

    renewed, aged, after_close = asyncio.run(go())

    assert time.time() - renewed < 10  # renewed while the session worked
    assert after_close == aged  # not renewed once closed


@pytest.mark.invariant("INV-HRN-08")
def test_an_engine_renews_the_lease_while_it_works_and_stops_when_it_stops(
    db, make, monkeypatch
):
    monkeypatch.setenv("AGENT_HARNESS_HEARTBEAT_SECONDS", "1")
    bundle = _bundle(make)
    seen = {}

    def last_seen():
        db.expire_all()
        return db.execute(select(RunExecutionEpoch)).scalar_one().last_seen_at

    async def wait(seconds):
        # the suite replaces asyncio.sleep; a real wait is needed to let a heartbeat pass
        await asyncio.get_running_loop().run_in_executor(None, time.sleep, seconds)

    async def one_long_turn(engine, n, turn):
        _age_lease(db, db.execute(select(RunExecutionEpoch)).scalar_one().id, 60)
        await wait(
            1.8
        )  # nothing but the heartbeat can renew the lease during this turn
        seen["during"] = last_seen()

    engine = _engine(
        True, bundle.thread, bundle.assistant, ["client_tool"], one_long_turn
    )

    async def go():
        async for _ in engine.process_conversation(
            bundle.thread.id, None, bundle.run.id, bundle.assistant.id, "model-x"
        ):
            pass
        # the Run was handed to its client: its attempt is still running, nobody works on it
        _age_lease(db, db.execute(select(RunExecutionEpoch)).scalar_one().id, 60)
        aged = last_seen()
        await wait(1.8)
        return aged, last_seen()

    aged, after_stop = asyncio.run(go())

    assert time.time() - seen["during"] < 10  # renewed while the engine worked
    assert after_stop == aged  # and not once the engine had stopped


@pytest.mark.invariant("INV-HRN-08")
def test_an_engine_that_cannot_write_how_its_run_ended_stops_renewing_the_lease(
    db, make, monkeypatch
):
    from src.api.entities_api.orchestration.engine import orchestrator_core

    monkeypatch.setenv("AGENT_HARNESS_HEARTBEAT_SECONDS", "1")
    bundle = _bundle(make)

    async def cannot_write(*args, **kwargs):
        raise RuntimeError("the Run cannot be written")

    monkeypatch.setattr(orchestrator_core, "fail_run", cannot_write)
    engine = _engine(True, bundle.thread, bundle.assistant, ["boom"])

    def last_seen():
        db.expire_all()
        return db.execute(select(RunExecutionEpoch)).scalar_one().last_seen_at

    async def go():
        with pytest.raises(RuntimeError, match="the Run cannot be written"):
            async for _ in engine.process_conversation(
                bundle.thread.id, None, bundle.run.id, bundle.assistant.id, "model-x"
            ):
                pass
        # the Run was neither ended nor handed to a client: nobody works on it now
        _age_lease(db, db.execute(select(RunExecutionEpoch)).scalar_one().id, 60)
        aged = last_seen()
        await asyncio.get_running_loop().run_in_executor(None, time.sleep, 1.8)
        return aged, last_seen()

    aged, after_stop = asyncio.run(go())

    assert after_stop == aged


@pytest.mark.invariant("INV-HRN-08")
@pytest.mark.parametrize("operation", ["close", "release"])
def test_heartbeat_shutdown_drains_inflight_renewal(db, make, monkeypatch, operation):
    import threading

    bundle = _bundle(make)
    monkeypatch.setenv("AGENT_HARNESS_HEARTBEAT_SECONDS", "1")

    async def go():
        session = (await open_session(bundle.run.id, budget=200)).session
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        permit = threading.Event()
        finished = threading.Event()
        shutdown_started = asyncio.Event()
        real_renew = lease.renew
        real_record = recorder.record
        release_before_renewal = []

        def blocked_renew(*args, **kwargs):
            loop.call_soon_threadsafe(entered.set)
            try:
                if not permit.wait(timeout=15):
                    raise RuntimeError("Renewal barrier timed out")
                return real_renew(*args, **kwargs)
            finally:
                finished.set()

        def observed_record(db_, epoch_id, event_type, **kwargs):
            if event_type == v.SESSION_RELEASED:
                release_before_renewal.append(not finished.is_set())
            return real_record(db_, epoch_id, event_type, **kwargs)

        monkeypatch.setattr(lease, "renew", blocked_renew)
        monkeypatch.setattr(recorder, "record", observed_record)

        async def shutdown():
            shutdown_started.set()
            if operation == "release":
                await session.release("action_required")
            else:
                await session.close()

        session.start_heartbeat()
        task = None
        try:
            await asyncio.wait_for(entered.wait(), timeout=10)
            task = asyncio.create_task(shutdown())
            await shutdown_started.wait()
            done, _ = await asyncio.wait({task}, timeout=0.5)
            returned_early = task in done
        finally:
            permit.set()
            if task is not None:
                await asyncio.wait_for(task, timeout=15)
            await session.close()
            assert await asyncio.to_thread(finished.wait, 15)

        assert not returned_early, "Shutdown returned while a renewal was outstanding"
        assert not any(release_before_renewal), (
            "Ownership was released before renewal finished"
        )

    asyncio.run(go())


@pytest.mark.invariant("INV-HRN-08")
def test_cancelled_close_preserves_inflight_heartbeat(db, make, monkeypatch):
    import threading

    bundle = _bundle(make)
    monkeypatch.setenv("AGENT_HARNESS_HEARTBEAT_SECONDS", "1")

    async def go():
        session = (await open_session(bundle.run.id, budget=200)).session
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        permit = threading.Event()
        closing = asyncio.Event()
        real_renew = lease.renew

        def blocked_renew(*args, **kwargs):
            loop.call_soon_threadsafe(entered.set)
            if not permit.wait(timeout=15):
                raise RuntimeError("Renewal barrier timed out")
            return real_renew(*args, **kwargs)

        async def shutdown():
            closing.set()
            await session.close()

        monkeypatch.setattr(lease, "renew", blocked_renew)
        session.start_heartbeat()
        beat = session._beat
        task = None
        retry = None

        try:
            await asyncio.wait_for(entered.wait(), timeout=10)

            task = asyncio.create_task(shutdown())
            await closing.wait()

            assert not task.done()
            task.cancel()

            with pytest.raises(asyncio.CancelledError):
                await task

            assert session._beat is beat
            assert not beat.done()

            closing.clear()
            retry = asyncio.create_task(shutdown())
            await closing.wait()
            assert not retry.done()

            permit.set()
            await asyncio.wait_for(retry, timeout=15)

            assert beat.done()
            assert not beat.cancelled()
            assert beat.exception() is None
            assert session._beat is None

        finally:
            permit.set()
            if task is not None:
                await asyncio.gather(task, return_exceptions=True)
            if retry is not None:
                await asyncio.gather(retry, return_exceptions=True)
            await session.close()

    asyncio.run(go())


# --- INV-HRN-09 --------------------------------------------------------------------------------


def _open_action(bundle, session, tool, call_id, *, processing=False):
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.services.actions_service import ActionService

    service = ActionService()
    action = service.create_action(
        ValidationInterface.ActionCreate(
            tool_name=tool,
            run_id=bundle.run.id,
            tool_call_id=call_id,
            function_args={"query": CANARY},
        ),
        harness_epoch_id=session.epoch_id,
    )
    if processing:
        service.update_action_status(
            action.id,
            ValidationInterface.ActionUpdate(status="processing"),
            harness_epoch_id=session.epoch_id,
        )
    return action


@pytest.mark.invariant("INV-HRN-09")
def test_an_action_a_lost_worker_left_open_is_closed_unknown_and_never_run_again(
    db, make
):
    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    action = _open_action(
        bundle, lost, "perform_web_search", "call_lost", processing=True
    )
    queued = _open_action(
        bundle, lost, "perform_web_search", "call_queued"
    )  # asked for, not begun
    _stale(db, lost.epoch_id)

    frames, run, engine = _play(db, bundle, ["answer"])

    assert _status(run) == "completed"
    assert engine.tool_log == []  # nothing ran again
    for stuck in (action, queued):
        row = db.get(Action, stuck.id)
        assert row.status == "failed"
        assert row.result == {
            "outcome": "unknown",
            "detail": safe_errors.ACTION_OUTCOME_UNKNOWN,
        }
    # the model is told, once per call, in the product's words
    told = (
        db.query(Message)
        .filter(Message.thread_id == bundle.thread.id, Message.role == "tool")
        .all()
    )
    assert sorted((m.tool_call_id, m.content) for m in told) == [
        ("call_lost", safe_errors.ACTION_OUTCOME_UNKNOWN),
        ("call_queued", safe_errors.ACTION_OUTCOME_UNKNOWN),
    ]
    # and so is the ledger
    types = _types(db, run.id)
    assert types[:5] == [
        "agent_session_started",
        "agent_action_started",
        "agent_action_started",
        "agent_lease_expired",
        "agent_session_recovered",
    ]
    unresolved = [e for e in _events(db, run.id) if e.event_type == v.ACTION_UNRESOLVED]
    assert sorted(
        (e.action_id_snapshot, e.details["reason_code"]) for e in unresolved
    ) == sorted([(action.id, "outcome_unknown"), (queued.id, "outcome_unknown")])
    second = db.execute(
        select(RunExecutionEpoch).where(RunExecutionEpoch.epoch_number == 2)
    ).scalar_one()
    assert {e.epoch_id for e in unresolved} == {second.id}


@pytest.mark.invariant("INV-HRN-09")
def test_an_action_that_still_waits_for_its_client_is_not_failed_by_a_recovery(
    db, make
):
    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    platform = _open_action(
        bundle, lost, "perform_web_search", "call_p", processing=True
    )
    client = _open_action(bundle, lost, "my_function", "call_c")
    _stale(db, lost.epoch_id)

    frames, run, engine = _play(db, bundle, ["answer"])

    assert engine.tool_log == []
    assert db.get(Action, platform.id).status == "failed"
    assert db.get(Action, client.id).status == "pending"
    told = (
        db.query(Message)
        .filter(Message.thread_id == bundle.thread.id, Message.role == "tool")
        .all()
    )
    assert [m.tool_call_id for m in told] == ["call_p"]


@pytest.mark.invariant("INV-HRN-09")
def test_a_second_recovery_does_not_tell_the_model_twice(db, make):
    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    action = _open_action(
        bundle, lost, "perform_web_search", "call_lost", processing=True
    )
    _stale(db, lost.epoch_id)
    frames, run, engine = _play(
        db, bundle, ["tool", "client_tool"]
    )  # recovers, then waits
    second = (
        db.execute(
            select(RunExecutionEpoch).order_by(RunExecutionEpoch.epoch_number.desc())
        )
        .scalars()
        .first()
    )
    _stale(db, second.id)  # that worker is lost as well, with the client's Action open

    frames, run, engine = _play(db, bundle, ["answer"])

    told = (
        db.query(Message)
        .filter(
            Message.thread_id == bundle.thread.id,
            Message.role == "tool",
            Message.tool_call_id == "call_lost",
        )
        .all()
    )
    assert len(told) == 1
    assert db.get(Action, action.id).status == "failed"


@pytest.mark.invariant("INV-HRN-09")
def test_a_tool_answer_that_the_lost_worker_did_write_is_not_written_again(db, make):
    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    action = _open_action(
        bundle, lost, "perform_web_search", "call_done", processing=True
    )
    asyncio.run(
        _engine(
            True, bundle.thread, bundle.assistant, []
        )._native_exec.submit_tool_output(
            thread_id=bundle.thread.id,
            assistant_id=bundle.assistant.id,
            tool_call_id="call_done",
            content="the answer that was written",
            action_id=action.id,
        )
    )
    _stale(db, lost.epoch_id)

    frames, run, engine = _play(db, bundle, ["answer"])

    told = (
        db.query(Message)
        .filter(Message.thread_id == bundle.thread.id, Message.role == "tool")
        .all()
    )
    assert [m.content for m in told] == ["the answer that was written"]
    assert db.get(Action, action.id).status == "failed"


# --- INV-HRN-10 --------------------------------------------------------------------------------


@pytest.mark.invariant("INV-HRN-10")
def test_the_progress_of_an_ordinary_run_says_only_its_mode(db, make):
    from src.api.entities_api.harness.progress import build_progress

    bundle = _bundle(make, agent_mode=False)

    assert build_progress(db, db.get(Run, bundle.run.id)) == {
        "object": "agent_run.progress",
        "run_id": bundle.run.id,
        "agent_mode": False,
        "status": "queued",
    }


@pytest.mark.invariant("INV-HRN-10")
def test_the_progress_of_a_finished_agent_run(db, make):
    from src.api.entities_api.harness.progress import build_progress

    frames, run, engine = _converse(db, make, ["tool", "tool", "answer"])

    progress = build_progress(db, run)

    assert progress["agent_mode"] is True and progress["status"] == "completed"
    assert (progress["turn"], progress["turn_budget"]) == (3, 200)
    assert (progress["attempt"], progress["attempts"]) == (1, 1)
    assert progress["actions"] == {"total": 2, "by_status": {"completed": 2}}
    assert progress["epoch"]["state"] == "completed"
    assert progress["lease"]["state"] == lease.ENDED
    checkpoint = progress["last_checkpoint"]
    assert (checkpoint["turn"], checkpoint["outcome"], checkpoint["verified"]) == (
        2,
        "continue",
        True,
    )
    assert progress["failure"] is None and progress["resumable"] is False


@pytest.mark.invariant("INV-HRN-10")
def test_the_progress_of_a_failed_run_names_why(db, make):
    from src.api.entities_api.harness.progress import build_progress

    frames, run, engine = _converse(db, make, ["empty", "empty"])

    assert build_progress(db, run)["failure"] == {
        "reason_code": "empty_reply",
        "message": safe_errors.EMPTY_REPLY,
    }


@pytest.mark.invariant("INV-HRN-10")
def test_a_run_whose_worker_was_lost_is_shown_as_resumable_until_someone_continues_it(
    db, make
):
    from src.api.entities_api.harness.progress import build_progress

    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session

    live = build_progress(db, db.get(Run, bundle.run.id))
    assert (live["lease"]["state"], live["resumable"]) == (lease.HELD, False)

    _stale(db, lost.epoch_id)
    stalled = build_progress(db, db.get(Run, bundle.run.id))
    assert (stalled["lease"]["state"], stalled["resumable"]) == (lease.STALLED, True)
    assert (
        stalled["lease"]["seconds_since_seen"] > stalled["lease"]["stall_after_seconds"]
    )

    asyncio.run(open_session(bundle.run.id, budget=200))
    db.expire_all()
    taken = build_progress(db, db.get(Run, bundle.run.id))
    assert (taken["attempt"], taken["attempts"], taken["resumable"]) == (2, 2, False)


@pytest.mark.invariant("INV-HRN-10")
def test_progress_says_when_a_checkpoint_no_longer_matches_the_thread(db, make):
    from src.api.entities_api.harness.progress import build_progress

    frames, run, engine = _converse(db, make, ["tool", "answer"])
    assert build_progress(db, run)["last_checkpoint"]["verified"] is True

    db.delete(db.query(Message).filter(Message.role == "tool").one())
    db.commit()

    assert build_progress(db, run)["last_checkpoint"]["verified"] is False


@pytest.mark.invariant("INV-HRN-10")
def test_the_record_and_the_progress_carry_no_prompt_argument_or_output(db, make):
    from src.api.entities_api.harness.progress import build_progress

    for script in (["tool", "tool", "answer"], ["tool", "crash_tool"], ["boom"]):
        frames, run, engine = _converse(db, make, script)

        rows = [
            {c.name: getattr(e, c.name) for c in e.__table__.columns}
            for e in _events(db, run.id)
        ]
        shown = json.dumps(rows, default=str) + json.dumps(
            build_progress(db, run), default=str
        )
        assert rows and CANARY not in shown and LEAK not in shown
    # the canary did travel: the tool saw it and the thread holds it
    assert db.query(Message).filter(Message.content.contains(CANARY)).count() >= 1


# --- the recovery program: a Run whose worker was lost and that nobody continues ---------------


@pytest.mark.invariant("INV-HRN-05")
@pytest.mark.invariant("PI-15")
def test_a_run_whose_worker_was_lost_and_that_nobody_continues_is_failed_with_its_reason(
    db, make
):
    from src.api.entities_api.daemons import agent_run_recovery as recovery

    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    action = _open_action(
        bundle, lost, "perform_web_search", "call_lost", processing=True
    )
    _age_lease(db, lost.epoch_id, 7200)

    found = recovery.scan(db, older_than_seconds=3600)
    assert [(s.run_id, s.attempt) for s in found] == [(bundle.run.id, 1)]
    assert recovery.close(bundle.run.id, older_than_seconds=3600) is True

    db.expire_all()
    run = db.get(Run, bundle.run.id)
    assert _status(run) == "failed" and run.last_error == safe_errors.RUN_STALLED
    assert db.get(Action, action.id).status == "failed"
    outcome = _ended(db, bundle.run.id)
    assert (outcome.event_type, outcome.details["reason_code"]) == (
        "agent_run_failed",
        "worker_lost",
    )
    assert _types(db, bundle.run.id) == [
        "agent_session_started",
        "agent_action_started",
        "agent_action_unresolved",
        "agent_run_failed",
    ]
    epoch = db.execute(select(RunExecutionEpoch)).scalar_one()
    assert (epoch.state, epoch.terminal_status) == ("failed", "failed")
    assert recovery.scan(db, older_than_seconds=3600) == []


@pytest.mark.invariant("INV-HRN-08")
def test_the_recovery_program_leaves_a_run_that_has_a_worker_or_a_client_alone(
    db, make
):
    from src.api.entities_api.daemons import agent_run_recovery as recovery

    alive = _bundle(make)  # a worker renewed the lease just now
    asyncio.run(open_session(alive.run.id, budget=200))

    waiting = _bundle(make)  # handed to a client long ago: nobody is lost
    handed = asyncio.run(open_session(waiting.run.id, budget=200)).session
    asyncio.run(handed.release("action_required"))
    _age_lease(db, handed.epoch_id, 100_000)

    recent = _bundle(
        make
    )  # presumed lost, but not for an hour yet: its owner may still continue it
    stalled = asyncio.run(open_session(recent.run.id, budget=200)).session
    _stale(db, stalled.epoch_id)

    ordinary = _bundle(make, agent_mode=False)

    assert recovery.scan(db, older_than_seconds=3600) == []
    for bundle in (alive, waiting, recent, ordinary):
        assert recovery.close(bundle.run.id, older_than_seconds=3600) is False
        db.expire_all()
        assert _status(db.get(Run, bundle.run.id)) == "queued"


@pytest.mark.invariant("INV-HRN-08")
def test_a_worker_that_renews_between_the_scan_and_the_repair_keeps_its_run(db, make):
    from src.api.entities_api.daemons import agent_run_recovery as recovery

    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _age_lease(db, lost.epoch_id, 7200)
    assert [s.run_id for s in recovery.scan(db, older_than_seconds=3600)] == [
        bundle.run.id
    ]

    db.expire_all()
    assert lease.renew(db, lost.epoch_id)  # the worker was only slow
    db.commit()

    assert recovery.close(bundle.run.id, older_than_seconds=3600) is False
    db.expire_all()
    assert _status(db.get(Run, bundle.run.id)) == "queued"
    assert db.execute(select(RunExecutionEpoch)).scalar_one().state == "running"


@pytest.mark.invariant("INV-HRN-05")
def test_the_recovery_program_only_lists_until_it_is_told_to_apply(db, make, capsys):
    from src.api.entities_api.daemons import agent_run_recovery as recovery

    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _age_lease(db, lost.epoch_id, 7200)

    assert recovery.main(["--older-than-seconds", "3600"]) == 0
    listed = capsys.readouterr().out
    db.expire_all()
    assert f"STALLED run={bundle.run.id}" in listed and "NO CHANGES" in listed
    assert _status(db.get(Run, bundle.run.id)) == "queued"

    assert recovery.main(["--apply", "--older-than-seconds", "3600"]) == 0
    assert "CLOSED: 1" in capsys.readouterr().out
    db.expire_all()
    assert _status(db.get(Run, bundle.run.id)) == "failed"


@pytest.mark.invariant("INV-HRN-05")
def test_runs_that_wait_for_their_clients_do_not_hide_a_lost_worker(db, make):
    from src.api.entities_api.daemons import agent_run_recovery as recovery

    for _ in range(3):  # handed back long ago: they are the oldest attempts of all
        waiting = _bundle(make)
        handed = asyncio.run(open_session(waiting.run.id, budget=200)).session
        asyncio.run(handed.release("action_required"))
        _age_lease(db, handed.epoch_id, 100_000)
    lost = []
    for age in (8000, 7200):
        bundle = _bundle(make)
        session = asyncio.run(open_session(bundle.run.id, budget=200)).session
        _age_lease(db, session.epoch_id, age)
        lost.append(bundle.run.id)

    found = recovery.scan(db, older_than_seconds=3600, limit=3)
    assert [s.run_id for s in found] == lost
    # one pass still takes no more than it is told to
    assert [s.run_id for s in recovery.scan(db, older_than_seconds=3600, limit=1)] == lost[:1]
    assert recovery.close(lost[0], older_than_seconds=3600) is True


@pytest.mark.invariant("INV-HRN-05")
def test_the_recovery_program_starts_with_the_api_and_a_failed_pass_does_not_stop_it(
    db, make, code_root, monkeypatch
):
    import configparser

    from src.api.entities_api.daemons import agent_run_recovery as recovery

    config = configparser.RawConfigParser()
    config.read_string(
        (code_root / "apps/core/docker/api/supervisord.conf").read_text(
            encoding="utf-8"
        )
    )
    program = config["program:agent_run_recovery"]
    assert program["autostart"] == "true" and program["autorestart"] == "true"
    words = program["command"].split()
    assert (code_root / "apps/core" / words[1].removeprefix("/app/")).is_file()

    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _age_lease(db, lost.epoch_id, 7200)

    class Stopped(Exception):
        pass

    passes: list = []
    scan = recovery.scan

    def flaky(*args, **kwargs):
        passes.append(1)
        if len(passes) == 1:
            raise RuntimeError("the database is away")
        return scan(*args, **kwargs)

    def sleep(seconds):
        assert seconds == 300
        if len(passes) == 2:
            raise Stopped

    monkeypatch.setattr(recovery, "scan", flaky)
    monkeypatch.setattr(recovery, "_sleep", sleep)
    monkeypatch.delenv("AGENT_RUN_RECOVERY_INTERVAL_SECONDS", raising=False)
    with pytest.raises(Stopped):
        recovery.main(words[2:])  # as the program is started
    db.expire_all()
    assert _status(db.get(Run, bundle.run.id)) == "failed"

    # 0 switches it off: no pass is made
    def stop(seconds):
        raise Stopped

    monkeypatch.setattr(recovery, "_sleep", stop)
    monkeypatch.setenv("AGENT_RUN_RECOVERY_INTERVAL_SECONDS", "0")
    with pytest.raises(Stopped):
        recovery.main(words[2:])
    assert len(passes) == 2


# =================================================================================================
# INV-HRN-09  After a takeover every call of the Run has its answer
# =================================================================================================


def _reply(bundle, session, *call_ids, tool="perform_web_search"):
    """The reply in which the model asked for these calls, as the engine saves it."""
    from src.api.entities_api.services.message_service import MessageService

    calls = [
        {"id": call_id, "type": "function", "function": {"name": tool, "arguments": "{}"}}
        for call_id in call_ids
    ]
    MessageService().save_assistant_message_chunk(
        thread_id=bundle.thread.id,
        content=json.dumps(calls),
        role="assistant",
        assistant_id=bundle.assistant.id,
        sender_id=bundle.assistant.id,
        is_last_chunk=True,
        run_id=bundle.run.id,
        harness_epoch_id=session.epoch_id,
    )


def _answers(db, bundle):
    """The tool messages of the thread, in order."""
    db.expire_all()
    rows = (
        db.query(Message)
        .filter(Message.thread_id == bundle.thread.id, Message.role == "tool")
        .order_by(Message.sequence_no)
        .all()
    )
    return [(row.tool_call_id, row.content) for row in rows]


def _recover(db, bundle, session):
    """Lose the worker of ``session`` and take the Run over, as the engine does."""
    _stale(db, session.epoch_id)
    opened = asyncio.run(open_session(bundle.run.id, budget=200))
    engine = _engine(True, bundle.thread, bundle.assistant, [])
    engine._native_exec.harness = opened.session
    asyncio.run(
        opened.session.resolve_unresolved(
            engine._native_exec,
            opened.unresolved,
            is_client_tool=lambda name: name == "my_function",
        )
    )
    return opened.session, engine


UNKNOWN = safe_errors.ACTION_OUTCOME_UNKNOWN


@pytest.mark.invariant("INV-HRN-09")
def test_a_call_for_which_no_action_was_made_is_answered(db, make):
    # The worker was lost while the first call of its reply ran: the second had no Action yet.
    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _reply(bundle, lost, "call_1", "call_2")
    _open_action(bundle, lost, "perform_web_search", "call_1", processing=True)

    _recover(db, bundle, lost)

    assert _answers(db, bundle) == [("call_1", UNKNOWN), ("call_2", UNKNOWN)]


@pytest.mark.invariant("INV-HRN-09")
def test_an_action_that_ended_before_its_answer_was_written_is_answered(db, make):
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.services.actions_service import ActionService

    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _reply(bundle, lost, "call_done")
    action = _open_action(bundle, lost, "file_search", "call_done", processing=True)
    ActionService().update_action_status(
        action.id,
        ValidationInterface.ActionUpdate(status="completed"),
        harness_epoch_id=lost.epoch_id,
    )

    _recover(db, bundle, lost)

    assert _answers(db, bundle) == [("call_done", UNKNOWN)]
    assert db.get(Action, action.id).status == "completed"


@pytest.mark.invariant("INV-HRN-09")
def test_a_takeover_that_died_between_its_writes_is_finished_by_the_next_once(db, make):
    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _reply(bundle, lost, "call_1")
    action = _open_action(bundle, lost, "perform_web_search", "call_1", processing=True)
    # The first takeover ended the Action and was lost before it wrote the answer.
    _stale(db, lost.epoch_id)
    first = asyncio.run(open_session(bundle.run.id, budget=200))
    engine = _engine(True, bundle.thread, bundle.assistant, [])
    engine._native_exec.harness = first.session
    asyncio.run(
        engine._native_exec.update_action_status(action.id, "failed", result={})
    )
    assert _answers(db, bundle) == []

    second, _ = _recover(db, bundle, first.session)
    assert _answers(db, bundle) == [("call_1", UNKNOWN)]
    # A further takeover writes nothing again.
    _recover(db, bundle, second)
    assert _answers(db, bundle) == [("call_1", UNKNOWN)]


@pytest.mark.invariant("INV-HRN-09")
def test_an_earlier_answer_of_the_same_call_id_does_not_stand_for_a_later_call(db, make):
    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _reply(bundle, lost, "call_0")
    from projectdavid_common import ValidationInterface
    from src.api.entities_api.services.message_service import MessageService

    MessageService().submit_tool_output_internal(
        ValidationInterface.MessageCreate(
            thread_id=bundle.thread.id,
            assistant_id=bundle.assistant.id,
            role="tool",
            content="the first answer",
            tool_call_id="call_0",
        )
    )
    # Providers that number the calls of each reply from zero use the id again.
    _reply(bundle, lost, "call_0")

    _recover(db, bundle, lost)

    assert _answers(db, bundle) == [("call_0", "the first answer"), ("call_0", UNKNOWN)]


@pytest.mark.invariant("INV-HRN-09")
def test_a_call_that_waits_for_its_client_is_left_unanswered(db, make):
    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _reply(bundle, lost, "call_c", tool="my_function")
    action = _open_action(bundle, lost, "my_function", "call_c")

    _recover(db, bundle, lost)

    assert _answers(db, bundle) == []
    assert db.get(Action, action.id).status == "pending"


@pytest.mark.invariant("INV-HRN-09")
def test_a_worker_lost_before_any_action_was_made_leaves_no_call_unanswered(db, make):
    bundle = _bundle(make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _reply(bundle, lost, "call_1")
    _stale(db, lost.epoch_id)

    frames, run, engine = _play(db, bundle, ["answer"])

    assert _status(run) == "completed"
    assert _answers(db, bundle) == [("call_1", UNKNOWN)]
