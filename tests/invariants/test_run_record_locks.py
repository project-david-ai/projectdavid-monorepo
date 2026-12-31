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
from contextlib import contextmanager

import pytest
from fastapi import HTTPException
from projectdavid_orm import Action, Run
from sqlalchemy import event
from sqlalchemy.sql.dml import Delete, Insert, Update
from sqlalchemy.sql.selectable import Select

from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.errors import HarnessBusy, HarnessFenced
from src.api.entities_api.services import coding_tool

from run_writers import WRITERS, Scene

READ_COMMITTED = "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"
#: The order in which a transaction takes rows that others may hold: the owner's, the thread's,
#: the Run's (a research worker's before its root's), the attempt's.
ORDER = ("users", "threads", "runs", "run_execution_epochs")
#: Any other row is taken only by who holds the row above it, so it needs no place in the order.
UNDER = {
    "account_erasures": "users",
    "actions": "runs",
    "evidence_retention_holds": "runs",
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
    "evidence_retention_holds",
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


@pytest.fixture
def scene(db, make, monkeypatch):
    monkeypatch.setattr(coding_tool, "close_after_commit", lambda *args, **kwargs: None)
    return Scene(db, make)


# --- PI-22: every writer, and the locks it takes ------------------------------------------------------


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


@pytest.mark.invariant("PI-22", "INV-LED-09")
def test_a_hold_is_looked_for_under_the_row_that_it_is_written_under(scene, statements):
    """A hold on a tree is written under the row of its root. What a worker left goes only while
    nobody can write one, so an operator who was told HELD still has what was there."""
    scene.opens()
    forget = WRITERS["its conversation is deleted"](scene.works_in_a_tree())
    scene.db.rollback()
    statements.transactions.clear()

    assert forget() == 2

    emptied = set()
    for steps in statements.transactions:
        if any(step[:2] == ("writes", "runs") for step in steps):
            before = steps[: [step[1] for step in steps].index("evidence_retention_holds")]
            taken = [row for kind, table, row in before if (kind, table) == ("locks", "runs")]
            assert taken[-1] == scene.run, steps
            emptied.add(taken[0])
    assert emptied == {scene.run, scene.worker}


@pytest.mark.invariant("PI-22")
def test_the_owners_metadata_write_takes_the_runs_row_first(scene, statements):
    """It writes to the Run alone, not to its record, so the writers above do not hold it."""
    from src.api.entities_api.services.runs_service import RunService

    scene.opens()
    scene.db.rollback()
    statements.transactions.clear()

    RunService().update_run(scene.run, {"note": "x"}, user_id=scene.owner)

    writing = [
        steps
        for steps in statements.transactions
        if any(kind == "writes" and table == "runs" for kind, table, _ in steps)
    ]
    assert writing, statements.transactions
    for steps in writing:
        assert [step[:2] for step in steps[:2]] == [("asks", None), ("locks", "runs")]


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
