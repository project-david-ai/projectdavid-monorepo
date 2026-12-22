"""The writers of one Run take turns at its row (specs/006-execution-ledger): PI-22.

An engine, the Run's owner, a client that answers a tool, another worker, the recovery program,
the sandbox service and the workers of a research tree write to one Run's record, each from a
process of its own. On MySQL, the platform's database, row locks put them in order. SQLite, on
which this suite runs, has none and ignores ``SELECT ... FOR UPDATE``, so nothing here races
threads. Two things are proved instead:

* the locks themselves, read off the statements that Core sends: every writer first asks for READ
  COMMITTED, and all of them take the rows in one order, so that no two wait for each other;
* what a writer does when another one was faster. The other one commits at the moment at which
  this one would wait for the Run's row, so everything that this one decides must rest on the Run
  as it is after that.
"""

from __future__ import annotations

import ast
import asyncio
import json
import uuid
from contextlib import contextmanager

import pytest
from fastapi import HTTPException
from projectdavid_common import ValidationInterface as schemas
from projectdavid_orm import Action, Run
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionActor,
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy import event, select
from sqlalchemy.sql.dml import Delete, Insert, Update
from sqlalchemy.sql.selectable import Select

from src.api.entities_api.clients.inference_usage_persistence import (
    DurableInferenceAccounting,
)
from src.api.entities_api.daemons import agent_run_recovery
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.errors import HarnessBusy, HarnessFenced
from src.api.entities_api.harness.session import Unresolved, open_session
from src.api.entities_api.services import coding_approval, coding_tool
from src.api.entities_api.services.actions_service import ActionService
from src.api.entities_api.services.execution_lifecycle_reconciler import (
    ExecutionLifecycleReconciler,
)
from src.api.entities_api.services.inference_usage_service import AttemptReservation
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.services.native_execution_service import (
    NativeExecutionService,
)
from src.api.entities_api.services.runs_service import RunService

from invariant_support import principal

READ_COMMITTED = "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"
#: The order in which a transaction takes rows that others may hold: the owner's, the thread's,
#: the Run's (a research worker's before its root's), the attempt's.
ORDER = ("users", "threads", "runs", "run_execution_epochs")
#: Any other row is taken only by who holds the row above it, so it needs no place in the order.
UNDER = {
    "account_erasures": "users",
    "actions": "runs",
    "files": "runs",
    "generated_artifacts": "runs",
    "inference_usage_attempts": "runs",
    "assistants": "run_execution_epochs",
    "execution_actors": "run_execution_epochs",
    "execution_events": "run_execution_epochs",
    "run_delegations": "run_execution_epochs",
}
#: The tables of a Run's record.
RECORD = {
    "actions",
    "run_execution_epochs",
    "execution_actors",
    "execution_events",
    "run_delegations",
    "inference_usage_attempts",
}


# --- the statements of a transaction, as the row locks they take on MySQL -------------------------


def _tables(source) -> list:
    """The names of the tables in a FROM clause, those of a join included."""
    if hasattr(source, "left"):
        return [*_tables(source.left), *_tables(source.right)]
    return [source.name]


class _Statements:
    """What Core's transactions ask the database for, each as its steps ``(kind, table, id)``.

    ``asks`` is the request for READ COMMITTED; ``reads`` a plain read; ``locks`` a locking
    read; ``writes`` a change of a row; ``shares`` the shared lock that an insert takes on a row
    that it names by a foreign key; ``adds`` the new row, which nobody else can wait for.
    """

    def __init__(self) -> None:
        self.transactions: list = []
        self.workers: set = set()  # the Runs of research workers
        self._other = None
        self._open: dict = {}

    @contextmanager
    def beside(self, other):
        """``other`` writes, and commits, while the next transaction waits for a Run's row."""
        self._other = other
        try:
            yield
        finally:
            assert self._other is None, "nobody waited for the Run's row"

    def begins(self, connection) -> None:
        self._open[connection] = steps = []
        self.transactions.append(steps)

    def executes(self, connection, cursor, text, parameters, context, many):
        steps = self._open.setdefault(connection, [])
        if text == READ_COMMITTED:
            steps.append(("asks", None, None))
            return "SELECT 1 WHERE 0", ()  # SQLite has no such request
        statement = getattr(context.compiled, "statement", None)
        rows = context.compiled_parameters
        if isinstance(statement, Select):
            locks = statement._for_update_arg is not None
            tables = [name for t in statement.get_final_froms() for name in _tables(t)]
            if locks and "runs" in tables and self._other is not None:
                other, self._other = self._other, None
                other()
            kind = "locks" if locks else "reads"
            steps += [(kind, name, rows[0].get("id_1")) for name in tables]
        elif isinstance(statement, (Update, Delete)):
            name = statement.table.name
            key = f"{name}_id"
            steps += [("writes", name, row.get(key) or row.get("id_1")) for row in rows]
        elif isinstance(statement, Insert):
            steps += [
                ("shares", key.column.table.name, row[key.parent.key])
                for row in rows
                for key in statement.table.foreign_keys
                if row.get(key.parent.key)
            ]
            steps.append(("adds", statement.table.name, None))
        return text, parameters

    def faults(self, steps) -> list:
        """The locks with which this transaction can wait in a circle with another one."""
        held: dict = {}  # (table's place, whether a Run is a root's) -> locked for itself alone
        wrong = []
        for step in steps:
            kind, table, row = step
            if kind not in ("locks", "writes", "shares"):
                continue
            alone = kind != "shares"
            if table in UNDER:
                above = ORDER.index(UNDER[table])
                if not any(held[place] for place in held if place[0] == above):
                    wrong.append(step)
                continue
            place = ORDER.index(table), table == "runs" and row not in self.workers
            if place not in held and any(other > place for other in held):
                wrong.append(step)
            if alone and held.get(place) is False:
                wrong.append(step)  # two that share a row both wait to have it alone
            held[place] = alone or held.get(place, False)
        return wrong


@pytest.fixture
def statements(engine, monkeypatch):
    """The statements of every transaction that begins from here on, sent to a database that Core
    takes for MySQL."""
    monkeypatch.setattr(engine.dialect, "name", "mysql")
    seen = _Statements()
    event.listen(engine, "begin", seen.begins)
    event.listen(engine, "before_cursor_execute", seen.executes, retval=True)
    yield seen
    event.remove(engine, "begin", seen.begins)
    event.remove(engine, "before_cursor_execute", seen.executes)


# --- one Run and everyone who writes to it ----------------------------------------------------------


class _Scene:
    """A coding Run in Agent Mode, and what each of its writers does."""

    def __init__(self, db, make):
        self.db, self.make = db, make
        owner = make.user()
        thread, assistant = make.thread(owner), make.assistant(owner)
        run = make.run(
            owner, thread, assistant, status="in_progress", agent_mode="autonomous"
        )
        run.tools = [{"type": "coding", "mode": "approve", "environment": "standard"}]
        db.commit()
        self.owner, self.thread, self.assistant = owner.id, thread.id, assistant.id
        self.run, self.admin = run.id, make.user(is_admin=True).id
        self.session = None  # the attempt that a worker holds, once one has opened the Run
        self.worker = None  # the Run of a research worker, once the Run has delegated
        db.commit()

    # --- the engine

    def opens(self):
        """A worker asks for the Run."""
        opened = asyncio.run(open_session(self.run, budget=200))
        self.session = opened.session if opened is not None else None
        return opened

    def loses_its_worker(self) -> None:
        self.db.get(RunExecutionEpoch, self.session.epoch_id).last_seen_at = 1
        self.db.commit()

    def native(self):
        native = NativeExecutionService()
        native.harness = self.session
        return native

    def writes(self, name, *args, **kwargs):
        """A write of the worker's session, or of its engine's service."""
        target = getattr(self.session, name, None) or getattr(self.native(), name)
        return asyncio.run(target(*args, **kwargs))

    def begins(self, tool="my_function", **result):
        """The engine begins an Action; its id."""
        action = self.writes(
            "create_action",
            tool_name=tool,
            run_id=self.run,
            tool_call_id="call_1",
            function_args={"operation": "run"},
        )
        if result:
            self.db.get(Action, action.id).result = result
            self.db.commit()
        return action.id

    def row(self, message_id, role, content):
        sender = self.owner if role == "user" else self.assistant
        return {
            "id": message_id,
            "object": "message",
            "thread_id": self.thread,
            "role": role,
            "content": content,
            "sender_id": sender,
            "created_at": 1,
            "meta_data": json.dumps({}),
        }

    def claims(self, *, session=None, run_id=None):
        """A model call is claimed: the worker's (``session``), or another Run's."""
        run = self.db.get(Run, run_id or self.run)
        identity = AttemptReservation(
            attempt_id=uuid.uuid4().hex,
            owner_user_id=run.user_id,
            provider="openai",
            requested_model="model-x",
            upstream_model="model-x",
            run_id=run.id,
            thread_id=run.thread_id,
            requested_assistant_id=run.assistant_id,
            root_run_id=run.id if session else None,
            effective_assistant_id=run.assistant_id if session else None,
            execution_epoch_id=session.epoch_id if session else None,
            execution_actor_id=session.actor_id if session else None,
        )
        self.db.commit()
        DurableInferenceAccounting()._claim(identity)

    # --- the others

    def client_begins(self):
        return ActionService().create_action(
            schemas.ActionCreate(tool_name="f", run_id=self.run, function_args={}),
            user_id=self.owner,
        )

    def client_answers(self, action_id):
        return ActionService().update_action_status(
            action_id,
            schemas.ActionUpdate(status="completed", result={"ok": True}),
            user_id=self.owner,
        )

    def cancels(self):
        return RunService().cancel_run(self.run, user_id=self.owner)

    def sandbox_reports(self):
        """The sandbox service opened a session for the attempt."""
        from src.api.entities_api.routers.sandbox_auth_router import (
            CodingEventReport,
            record_coding_session_event,
        )

        report = CodingEventReport(
            run_id=self.run,
            attempt_id=self.session.epoch_id,
            event_type=v.CODING_SESSION_OPENED,
            details={"mode": "build", "environment": "standard"},
        )
        return record_coding_session_event(
            report, db=self.db, auth_key=principal(self.admin)
        )

    def sandbox_asks(self, action_id):
        """The sandbox service asks whether the call may run."""
        from src.api.entities_api.routers.sandbox_auth_router import _admit_coding_call

        return _admit_coding_call(
            {
                "sub": f"run_{self.run}",
                "type": "coding",
                "scopes": ["coding"],
                "attempt_id": self.session.epoch_id,
                "action_id": action_id,
            }
        )

    # --- a research tree

    def supervisor(self):
        """The root's supervisor, reserved in the attempt; its reservation."""
        return self.writes(
            "reserve_execution_actor",
            run_id=self.run,
            slot="supervisor",
            execution_role="research_supervisor",
        )

    def delegates(self):
        """A worker's Run is made; what binds it to its tree comes back as a call."""
        self.supervisor()
        action = self.begins("delegate_research_task")
        owner = self.db.get(Run, self.run).user
        child = self.make.run(
            owner, self.make.thread(owner), self.make.assistant(owner), status="in_progress"
        )
        child.meta_data = {
            "root_run_id": self.run,
            "parent_run_id": self.run,
            "parent_action_id": action,
        }
        self.db.commit()
        self.worker = child.id
        link = dict(
            parent_run_id=self.run,
            child_run_id=child.id,
            parent_action_id=action,
            worker_assistant_id=child.assistant_id,
            worker_model="model-x",
        )
        self.db.commit()
        return lambda: self.writes("link_research_delegation", **link)

    def works_in_a_tree(self):
        self.delegates()()
        return self

    # --- what is left behind

    def events(self) -> list:
        self.db.expire_all()
        rows = self.db.execute(
            select(ExecutionEvent)
            .where(ExecutionEvent.origin_run_id == self.run)
            .order_by(ExecutionEvent.id)
        ).scalars()
        return [row.event_type for row in rows]

    def attempts(self) -> list:
        self.db.expire_all()
        rows = self.db.execute(
            select(RunExecutionEpoch).order_by(RunExecutionEpoch.epoch_number)
        ).scalars()
        return [row.state for row in rows]


@pytest.fixture
def scene(db, make, monkeypatch):
    monkeypatch.setattr(coding_tool, "close_after_commit", lambda *args, **kwargs: None)
    return _Scene(db, make)


# --- PI-22: every writer, and the locks it takes ------------------------------------------------------


def _summary(s):
    row = s.row("msg_summary", "system", "so far")
    details = {"summary_message_id": row["id"], "turn": 1}
    return lambda: s.writes(
        "record_context", v.CONTEXT_SUMMARISED, details, summary=row
    )


def _unresolved(s):
    item = Unresolved(s.begins(), "my_function", "call_1", "pending")
    return lambda: s.writes("_record_unresolved", item)


def _engine_ends(s, status):
    s.begins()
    return lambda: s.writes("update_run_status", s.run, status)


def _with_an_open_action(s, write):
    s.begins()
    return write


def _lost(s, write):
    s.begins()
    s.loses_its_worker()
    return write


def _released(s):
    s.writes("release", "action_required")
    return s.opens


def _tool_message(s):
    return lambda: s.writes(
        "submit_tool_output",
        thread_id=s.thread,
        assistant_id=s.assistant,
        tool_call_id="call_1",
        content="an answer",
    )


def _reply(s):
    return lambda: MessageService().save_assistant_message_chunk(
        thread_id=s.thread,
        content="a reply",
        role="assistant",
        assistant_id=s.assistant,
        sender_id=s.assistant,
        is_last_chunk=True,
        run_id=s.run,
        harness_epoch_id=s.session.epoch_id,
        bind_generated_artifacts=True,
    )


def _reconciles(s):
    """The ledger's repair program finds an ended worker whose record says that it still works."""
    s.works_in_a_tree()
    run = s.db.get(Run, s.worker)
    run.status = "completed"
    actor = s.db.execute(
        select(ExecutionActor.id).where(ExecutionActor.slot == "research_worker")
    ).scalar_one()
    s.db.commit()
    return lambda: ExecutionLifecycleReconciler().reconcile_terminal(actor, dry_run=False)


def _retires(s):
    s.works_in_a_tree()
    RunService().update_run_status(s.worker, "completed")
    return lambda: s.writes("retire_research_worker_actor", child_run_id=s.worker)


def _supervisor_works(s):
    actor = s.supervisor()["actor"]["id"]
    return lambda: s.writes(
        "activate_execution_actor", actor_id=actor, assistant_id=s.assistant
    )


def _supervisor_leaves(s):
    actor = s.supervisor()["actor"]["id"]
    return lambda: s.writes("retire_execution_actor", actor_id=actor)


def _research_step(s):
    s.works_in_a_tree()
    arguments = {"q": "x"}
    return lambda: s.writes(
        "research_control",
        s.worker,
        operation="tool",
        tool_name="perform_web_search",
        arguments=arguments,
    )


#: Everyone who writes to a Run's record, or checks its attempt before writing elsewhere: what is
#: there before, and then the write itself.
WRITERS = {
    "a worker continues the Run": _released,
    "a worker takes the Run over": lambda s: _lost(s, s.opens),
    "the worker renews its lease": lambda s: lambda: s.writes("assert_current"),
    "a turn starts": lambda s: lambda: s.writes("turn_started", 1, "in_progress"),
    "a turn ends": lambda s: lambda: s.writes("checkpoint", 1, "continue"),
    "the Run is handed over": lambda s: lambda: s.writes("release", "action_required"),
    "a summary is stored": _summary,
    "steering is taken in": lambda s: lambda: s.writes(
        "take_in", [s.row("msg_steer", "user", "the other file")], 1
    ),
    "recovery closes an Action": _unresolved,
    "an Action begins": lambda s: s.begins,
    "a client begins an Action": lambda s: s.client_begins,
    "an Action ends": lambda s: (
        lambda action: lambda: s.writes("update_action_status", action, "completed")
    )(s.begins()),
    "a client ends an Action": lambda s: (
        lambda action: lambda: s.client_answers(action)
    )(s.begins()),
    "the Run waits": lambda s: _engine_ends(s, "action_required"),
    "the Run fails": lambda s: _engine_ends(s, "failed"),
    "the Run counts its turn": lambda s: lambda: s.writes(
        "update_run_fields", s.run, current_turn=1
    ),
    "a tool's answer is stored": _tool_message,
    "a reply is stored": _reply,
    "a model call is claimed": lambda s: lambda: s.claims(session=s.session),
    "the owner cancels": lambda s: _with_an_open_action(s, s.cancels),
    "the client goes away": lambda s: _with_an_open_action(
        s, lambda: s.writes("cancel_execution_tree", s.run)
    ),
    "the recovery program": lambda s: _lost(
        s, lambda: agent_run_recovery.close(s.run)
    ),
    "the owner decides a call": lambda s: (
        lambda action: lambda: coding_approval.decide(action, s.owner, "approve")
    )(s.begins("terminal", approval="required", operation="run")),
    "a decision's time runs out": lambda s: (
        lambda action: lambda: coding_approval.close_wait(action)
    )(s.begins("terminal", approval="required", operation="run")),
    "the sandbox asks for a call": lambda s: (
        lambda action: lambda: s.sandbox_asks(action)
    )(s.begins("terminal", approval="approved", operation="run")),
    "the sandbox reports": lambda s: s.sandbox_reports,
    # a research tree, in Agent Mode or not
    "a supervisor is reserved": lambda s: s.supervisor,
    "a supervisor works": _supervisor_works,
    "a supervisor leaves": _supervisor_leaves,
    "an attempt is completed": lambda s: lambda: s.writes(
        "complete_execution_epoch", epoch_id=s.session.epoch_id, status="completed"
    ),
    "a worker is delegated to": lambda s: s.delegates(),
    "a worker's model call is claimed": lambda s: (
        lambda tree: lambda: tree.claims(run_id=tree.worker)
    )(s.works_in_a_tree()),
    "a worker's step is counted": _research_step,
    "a worker is retired": _retires,
    "a tree's client goes away": lambda s: (
        lambda tree: lambda: tree.writes("cancel_execution_tree", tree.run)
    )(s.works_in_a_tree()),
    "the ledger's repair": _reconciles,
}


def _take_turns(scene, statements, write):
    """Run ``write`` and check the locks of each of its transactions that touches the record."""
    scene.db.rollback()
    statements.transactions.clear()
    statements.workers = {scene.worker}
    write()
    touching = [
        steps
        for steps in statements.transactions
        if any(kind != "reads" and table in RECORD for kind, table, _ in steps)
    ]
    assert touching, statements.transactions
    for steps in touching:
        assert statements.faults(steps) == [], steps
        if any(kind in ("writes", "adds") and table in RECORD for kind, table, _ in steps):
            assert steps[0][0] == "asks", steps


@pytest.mark.invariant("PI-22")
def test_a_worker_that_starts_a_run_takes_its_row_first(scene, statements):
    _take_turns(scene, statements, scene.opens)
    assert scene.events() == [v.SESSION_STARTED]


@pytest.mark.invariant("PI-22")
@pytest.mark.parametrize("name", WRITERS)
def test_every_writer_of_a_run_takes_its_rows_in_the_same_order(scene, statements, name):
    scene.opens()
    _take_turns(scene, statements, WRITERS[name](scene))


#: What writes to a Run's record, or claims a model call for it, in its caller's transaction.
_WRITES = (
    ".append_event",
    ".reserve_epoch",
    ".reserve_actor",
    ".activate_actor",
    ".retire_actor",
    ".complete_epoch",
    ".link_delegation",
    "recorder.record",
    ".record_checkpoint",
    ".action_created",
    ".action_status_changed",
    "._transition_with_artifact_recovery",
    ".reserve_attempt",
    ".claim_attempt",
)


@pytest.mark.invariant("PI-22")
def test_no_transaction_of_core_writes_to_a_runs_record_without_the_request(code_root):
    """The writers above are the ones that exist today; this holds for the next one too."""
    found, silent = 0, []
    for path in sorted((code_root / "apps/core/src/api").rglob("*.py")):
        for block in ast.walk(ast.parse(path.read_text("utf-8-sig"))):
            if not isinstance(block, ast.With):
                continue
            called = [
                ast.unparse(call.func)
                for call in ast.walk(block)
                if isinstance(call, ast.Call)
            ]
            if not any(name.endswith(_WRITES) for name in called):
                continue
            found += 1
            if not ast.unparse(block.body[0]).startswith("read_committed("):
                silent.append(f"{path.name}:{block.lineno}")
    assert silent == []
    assert found >= 17, "the scan no longer finds the transactions"


# --- PI-22: what a writer does when another one was faster --------------------------------------------

CANCELLED = v.RUN_ENDED["cancelled"]


@pytest.mark.invariant("PI-22", "INV-HRN-06")
def test_a_worker_that_waited_for_a_cancel_gets_no_session(scene, statements):
    with statements.beside(scene.cancels):
        assert scene.opens() is None
    assert (scene.attempts(), scene.events()) == ([], [])


@pytest.mark.invariant("PI-22", "INV-HRN-08")
@pytest.mark.parametrize("before", ["new", "released", "lost"])
def test_two_workers_that_ask_for_a_run_get_one_attempt(scene, statements, before):
    if before != "new":
        scene.opens()
    if before == "released":
        scene.writes("release", "action_required")
    if before == "lost":
        scene.loses_its_worker()
    with pytest.raises(HarnessBusy), statements.beside(scene.opens):
        scene.opens()
    held = ["running"]
    assert scene.attempts() == (["failed", *held] if before == "lost" else held)


@pytest.mark.invariant("PI-22", "INV-HRN-06", "PI-15")
def test_the_engine_begins_no_action_after_the_cancel_it_waited_for(scene, statements):
    scene.opens()
    with pytest.raises(asyncio.CancelledError), statements.beside(scene.cancels):
        scene.begins()
    assert scene.db.query(Action).count() == 0
    assert scene.events()[-1] == CANCELLED


@pytest.mark.invariant("PI-22", "INV-HRN-06")
def test_an_answer_that_waited_for_the_cancel_is_not_recorded(scene, statements):
    scene.opens()
    action = scene.begins()
    with statements.beside(scene.cancels):
        scene.client_answers(action)
    assert scene.events()[-2:] == [v.ACTION_UNRESOLVED, CANCELLED]


@pytest.mark.invariant("PI-22", "INV-HRN-03")
def test_one_answer_from_two_callers_is_recorded_once(scene, statements):
    scene.opens()
    action = scene.begins()
    with statements.beside(lambda: scene.client_answers(action)):
        scene.writes("update_action_status", action, "completed")
    assert scene.events().count(v.ACTION_FINISHED) == 1


@pytest.mark.invariant("PI-22", "INV-RUN-04")
@pytest.mark.parametrize("agent_mode", [True, False])
def test_a_failure_that_waited_for_the_cancel_is_not_written(scene, statements, agent_mode):
    """The engine reports a failure while the owner cancels: the Run ends without its text."""
    if agent_mode:
        scene.opens()
    with pytest.raises(HTTPException) as refused, statements.beside(scene.cancels):
        scene.writes("update_run_fields", scene.run, last_error="An error")
    scene.db.expire_all()
    assert (refused.value.status_code, scene.db.get(Run, scene.run).last_error) == (409, None)


@pytest.mark.invariant("PI-22", "INV-HRN-06", "PI-15")
def test_a_cancel_closes_the_action_that_began_while_it_waited(scene, statements):
    scene.opens()
    with statements.beside(scene.begins):
        scene.cancels()
    assert scene.db.query(Action).one().status == "cancelled"
    assert scene.attempts() == ["cancelled"]


@pytest.mark.invariant("PI-22", "INV-HRN-06", "PI-15")
def test_a_cancel_ends_the_attempt_that_began_while_it_waited(scene, statements):
    with statements.beside(scene.opens):
        scene.cancels()
    assert scene.attempts() == ["cancelled"]
    assert scene.events() == [v.SESSION_STARTED, CANCELLED]


@pytest.mark.invariant("PI-22", "INV-HRN-08")
@pytest.mark.parametrize("name", ["a turn starts", "an Action begins", "a reply is stored"])
def test_a_write_that_waited_for_a_takeover_is_refused(scene, statements, name):
    scene.opens()
    write = WRITERS[name](scene)
    scene.loses_its_worker()
    mine = scene.session

    def takes_over():
        scene.opens()
        scene.session = mine

    with pytest.raises(HarnessFenced), statements.beside(takes_over):
        write()
    assert scene.attempts() == ["failed", "running"]
    assert scene.events()[-1] == v.SESSION_RECOVERED


@pytest.mark.invariant("PI-22", "PI-16")
def test_a_session_that_opened_while_its_run_was_cancelled_is_not_recorded(
    scene, statements
):
    scene.opens()
    with pytest.raises(HTTPException) as refused, statements.beside(scene.cancels):
        scene.sandbox_reports()
    assert refused.value.status_code == 409
    assert scene.events()[-1] == CANCELLED
