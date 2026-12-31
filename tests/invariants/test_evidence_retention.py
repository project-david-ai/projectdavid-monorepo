"""What is kept of a Run, and for how long (specs/005-run-execution, specs/006-execution-ledger):
INV-LED-09, INV-RUN-24.

The evidence of a Run goes a year after it was made, unless somebody holds it. What a conversation
put into the records of its Runs goes with the conversation.
"""

from __future__ import annotations

import configparser
import importlib
import io
import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from projectdavid_common import ValidationInterface as schemas
from projectdavid_orm import Action, Assistant, AuditLog, Message, Run, Thread
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    EvidenceRetentionHold,
    ExecutionActor,
    ExecutionEvent,
    RunDelegation,
    RunExecutionEpoch,
)
from sqlalchemy import delete, func, select
from src.api.entities_api.daemons import (
    evidence_holds,
    purge_expired_evidence,
    purge_expired_runs,
    purge_orphaned_threads,
)
from src.api.entities_api.services import conversation_cleanup, evidence_retention
from src.api.entities_api.services.actions_service import ActionService
from src.api.entities_api.services.conversation_cleanup import (
    forget_deleted_conversations,
)
from src.api.entities_api.services.evidence_retention import Expired, expire_evidence
from src.api.entities_api.services.execution_ledger_integrity import (
    DirectoryAnchorSink,
    FileAnchorSink,
    LedgerAnchor,
    LogAnchorSink,
    anchor_epoch_heads,
    read_anchors,
    verify_ledger,
)
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerService,
)
from src.api.entities_api.services.research_cleanup import remove_research_leftovers
from src.api.entities_api.services.runs_service import RunService
from src.api.entities_api.services.threads_service import ThreadService

from invariant_support import http_status

DAY = 86_400
MADE = 1_800_000_000
#: The first second at which what was made at ``MADE`` is older than its period.
DUE = MADE + 365 * DAY + 1

LEDGER = (
    ExecutionEvent,
    RunDelegation,
    ExecutionActor,
    RunExecutionEpoch,
    EvidenceRetentionHold,
)


@pytest.fixture
def at(monkeypatch):
    """The time that the ledger writes down, until it is set again."""

    def set_to(seconds):
        monkeypatch.setattr(
            ExecutionLedgerService, "_now_seconds", staticmethod(lambda: seconds)
        )
        monkeypatch.setattr(
            ExecutionLedgerService,
            "_now_microseconds",
            staticmethod(lambda: seconds * 1_000_000),
        )

    set_to(MADE)
    return set_to


class Tree:
    """A Run of its owner's conversation that delegated work to a research worker."""

    def __init__(self, db, make, *, owner=None, made=MADE):
        self.db, self.make, self.ledger = db, make, ExecutionLedgerService()
        self.owner = owner or make.user()
        self.assistant = make.assistant(self.owner)
        self.thread = make.thread(self.owner)
        self.worker_thread = make.thread(self.owner)
        self.root = self._run(self.thread, made)
        self.action = self._called(self.root, {"task": "find it"}, {"report": "found"})
        self.child = self._run(self.worker_thread, made)
        self.child.meta_data = {
            "root_run_id": self.root.id,
            "parent_run_id": self.root.id,
            "parent_action_id": self.action.id,
            "scratch_pad_thread": self.thread.id,
        }
        self._called(self.child, {"url": "https://a.example/secret"}, "a page")
        db.commit()
        self.epoch = self._epoch(self.root, "research_supervisor")
        self.child_epoch = self._epoch(self.child, "research_worker", self.root)
        self.ledger.link_delegation(
            db,
            parent_epoch_id=self.epoch.id,
            child_epoch_id=self.child_epoch.id,
            parent_action_id=self.action.id,
        )
        for epoch in (self.child_epoch, self.epoch):
            self.ledger.complete_epoch(db, epoch_id=epoch.id, terminal_status="completed")
        db.commit()
        # A row that is gone can no longer be asked for its id.
        self.ids = [self.root.id, self.child.id]
        self.root_id, self.child_id = self.ids
        self.thread_id, self.owner_id = self.thread.id, self.owner.id

    def delete(self):
        """The owner deletes the conversation."""
        return ThreadService().delete_thread(self.thread_id, self.owner_id)

    def _run(self, thread, made):
        run = self.make.run(
            self.owner, thread, self.assistant, status="completed", created_at=made
        )
        run.completed_at = made
        run.instructions = "call me by my secret name"
        run.meta_data = {"my note": "secret"}
        run.tools = [
            {"type": "function", "function": {"name": "f", "description": "secret"}},
            {"type": "web_search"},
        ]
        run.tool_resources = {"file_search": {"vector_store_ids": ["vs_1"]}}
        run.last_error = "secret"
        self.db.commit()
        return run

    def _called(self, run, asked, answered):
        action = self.make.action(run)
        action.tool_name = "delegate_research_task"
        action.function_args, action.result = asked, answered
        action.decision_payload = {"reason": "secret"}
        self.db.commit()
        return action

    def _epoch(self, run, role, root=None):
        epoch = self.ledger.reserve_epoch(
            self.db, run_id=run.id, root_run_id=(root or run).id
        )
        actor = self.ledger.reserve_actor(
            self.db, epoch_id=epoch.id, slot=role, execution_role=role
        )
        self.ledger.activate_actor(
            self.db, actor_id=actor.id, assistant_id=self.assistant.id
        )
        for turn in range(2):
            self.ledger.append_event(
                self.db,
                epoch_id=epoch.id,
                actor_id=actor.id,
                event_type="turn",
                details={"turn": turn},
            )
        return epoch

    def hold(self, run_id=None):
        hold = self.ledger.create_retention_hold(
            self.db,
            root_run_id=run_id or self.root_id,
            case_reference="case-1",
            reason_code="investigation",
            authorised_by="admin_1",
        )
        self.db.commit()
        return hold

    def left(self):
        """How many rows each table of the ledger still has."""
        self.db.expire_all()
        return [self.db.scalar(select(func.count()).select_from(t)) for t in LEDGER]

    def runs(self):
        self.db.expire_all()
        return sorted(
            self.db.scalars(select(Run.id).where(Run.id.in_(self.ids)))
        )


@pytest.fixture
def tree(db, make, at):
    return Tree(db, make)


WHOLE = [4, 1, 2, 2, 0]
NOTHING = [0, 0, 0, 0, 0]


# --- INV-LED-09: the ledger --------------------------------------------------------------------------


@pytest.mark.invariant("INV-LED-09")
def test_a_ledger_goes_as_a_whole_once_all_of_it_is_older_than_a_year(db, tree):
    assert expire_evidence(now=DUE - 1) == Expired()
    assert tree.left() == WHOLE

    assert expire_evidence(now=DUE, dry_run=True) == Expired(ledgers=1, events=4)
    assert tree.left() == WHOLE

    assert expire_evidence(now=DUE) == Expired(ledgers=1, events=4)
    assert tree.left() == NOTHING
    # The conversation is still there, so its Runs are too, with what they hold.
    assert tree.runs() == sorted(tree.ids)
    assert db.get(Run, tree.root_id).instructions == "call me by my secret name"
    assert db.query(Action).count() == 2

    assert expire_evidence(now=DUE) == Expired()


@pytest.mark.invariant("INV-LED-09")
@pytest.mark.parametrize(
    "why",
    [
        "a younger event of the worker",
        "an event that is kept for longer",
        "an epoch that began later",
        "an epoch that was seen later",
        "an epoch that ended later",
        "a hold on the root",
        "a hold on the worker",
        "a hold past its own end",
    ],
)
def test_what_one_part_of_a_ledger_still_needs_keeps_all_of_it(db, tree, at, why):
    holds = 0
    if why == "a younger event of the worker":
        at(MADE + 1)
        tree.ledger.append_event(db, epoch_id=tree.child_epoch.id, event_type="late")
        tree.child_epoch.last_seen_at = MADE  # the event alone says that it is younger
    elif why == "an event that is kept for longer":
        event = db.query(ExecutionEvent).order_by(ExecutionEvent.id).first()
        event.evidence_expires_at = DUE + 1
    elif why == "an epoch that began later":
        tree.child_epoch.started_at = MADE + 1
    elif why == "an epoch that was seen later":
        tree.child_epoch.last_seen_at = MADE + 1
    elif why == "an epoch that ended later":
        tree.child_epoch.ended_at = MADE + 1
    else:
        hold = tree.hold(tree.child_id if "worker" in why else tree.root_id)
        if "past" in why:
            hold.expires_at = 1
        holds = 1
    db.commit()
    before = tree.left()

    assert expire_evidence(now=DUE) == Expired()

    assert tree.left() == before
    assert before[-1] == holds


@pytest.mark.invariant("INV-LED-09")
def test_a_ledger_goes_after_its_hold_is_released(db, tree):
    hold = tree.hold()
    assert expire_evidence(now=DUE + 100 * DAY) == Expired()

    tree.ledger.release_retention_hold(db, hold_id=hold.id)
    db.commit()

    assert expire_evidence(now=DUE + 100 * DAY) == Expired(ledgers=1, events=4)
    assert tree.left() == NOTHING


@pytest.mark.invariant("INV-LED-09")
def test_a_ledger_that_cannot_go_stops_no_other(db, make, tree, caplog):
    """A row that no service writes: a delegation from one tree into another."""
    other = Tree(db, make)
    first, second = sorted([tree, other], key=lambda each: each.root_id)
    stray = make.run(first.owner, first.thread, first.assistant, status="completed")
    db.add(
        ExecutionEvent(  # an event of the second tree whose actor belongs to the first
            epoch_id=second.epoch.id,
            actor_id=db.query(ExecutionActor.id)
            .filter_by(epoch_id=first.epoch.id)
            .scalar(),
            origin_run_id=stray.id,
            event_type="by_hand",
            occurred_at_us=1,
            recorded_at_us=1,
        )
    )
    db.commit()

    with caplog.at_level(logging.ERROR):
        gone = expire_evidence(now=DUE)

    assert (gone.ledgers, gone.events) == (1, 5)  # the second goes, then the first may
    assert f"The ledger of Run {first.root_id} is kept" in caplog.text
    assert expire_evidence(now=DUE).ledgers == 1
    assert tree.left() == NOTHING


@pytest.mark.invariant("INV-LED-09")
def test_every_batch_of_old_ledgers_is_looked_at(db, make, at):
    owner = make.user()
    trees = [Tree(db, make, owner=owner) for _ in range(5)]
    trees[0].hold()
    trees[2].hold()

    gone = expire_evidence(now=DUE, batch=2)

    assert gone.ledgers == 3
    kept = set(db.scalars(select(RunExecutionEpoch.root_run_id)))
    assert kept == {trees[0].root_id, trees[2].root_id}


# --- INV-LED-09: Runs and audit records --------------------------------------------------------------


@pytest.mark.invariant("INV-LED-09", "PI-12")
def test_a_run_goes_a_year_after_it_once_its_conversation_is_gone(db, make, tree):
    later = make.run(tree.owner, tree.thread, tree.assistant, status="completed")
    later.created_at, later.completed_at = MADE, MADE + 1
    unended = make.run(tree.owner, tree.thread, tree.assistant, status="in_progress")
    unended.created_at = MADE
    db.commit()
    later_id, unended_id = later.id, unended.id
    ThreadService().delete_thread(tree.worker_thread.id, tree.owner.id)

    # The worker's own thread is gone, but the conversation that it worked for is not.
    assert expire_evidence(now=DUE) == Expired(ledgers=1, events=4)
    assert tree.runs() == sorted(tree.ids)

    tree.delete()

    # A trial run counts what is free now: the root's Run waits for its worker's.
    assert expire_evidence(now=DUE, dry_run=True) == Expired(runs=2)
    assert expire_evidence(now=DUE) == Expired(runs=3)
    db.expire_all()
    assert list(db.scalars(select(Run.id))) == [later_id]
    assert db.query(Action).count() == 0
    assert db.get(Run, unended_id) is None  # its age decides, not its status
    assert expire_evidence(now=DUE + 1) == Expired(runs=1)


@pytest.mark.invariant("INV-LED-09", "PI-12")
def test_a_run_whose_ledger_is_kept_is_kept_with_it(db, tree, caplog):
    tree.ledger.append_event(db, epoch_id=tree.epoch.id, event_type="late")
    db.query(ExecutionEvent).update({"evidence_expires_at": DUE + 1})
    db.commit()
    tree.delete()

    with caplog.at_level(logging.ERROR):
        assert expire_evidence(now=DUE) == Expired()

    assert tree.runs() == sorted(tree.ids)
    assert "is kept" not in caplog.text  # nothing was tried and refused
    assert expire_evidence(now=DUE + 2) == Expired(ledgers=1, events=5, runs=2)


@pytest.mark.invariant("INV-LED-09", "PI-12")
@pytest.mark.parametrize("on", ["the run itself", "the run it worked for"])
def test_a_hold_keeps_a_run_whose_conversation_and_ledger_are_gone(db, make, at, on):
    owner = make.user()
    assistant = make.assistant(owner)
    runs = []
    for _ in range(2):
        thread = make.thread(owner)
        runs.append(
            make.run(owner, thread, assistant, status="completed", created_at=MADE)
        )
    first, worker = runs
    worker.meta_data = {"root_run_id": first.id}
    db.commit()
    first_id, worker_id = first.id, worker.id
    held = worker_id if on == "the run itself" else first_id
    hold = ExecutionLedgerService().create_retention_hold(
        db,
        root_run_id=held,
        case_reference="case-1",
        reason_code="investigation",
        authorised_by="admin_1",
    )
    db.commit()
    db.execute(Thread.__table__.delete())
    db.commit()

    assert expire_evidence(now=DUE).runs == 0
    db.expire_all()
    assert set(db.scalars(select(Run.id))) == {first_id, worker_id}

    ExecutionLedgerService().release_retention_hold(db, hold_id=hold.id)
    db.commit()
    assert expire_evidence(now=DUE).runs == 2
    assert db.query(EvidenceRetentionHold).count() == 0


@pytest.mark.invariant("INV-LED-09", "PI-12")
@pytest.mark.parametrize("status", ["expired", "queued", "action_required"])
def test_a_run_that_never_told_its_end_stays_with_its_conversation(
    db, make, at, status
):
    """Its ledger protected it from the program that deletes stuck Runs, and went after a year."""
    made = int(purge_expired_runs.time.time()) - 366 * DAY
    at(made)
    tree = Tree(db, make, made=made)
    db.get(Run, tree.root_id).status = status
    stuck, near = (
        make.run(tree.owner, tree.thread, tree.assistant, status=status) for _ in "ab"
    )
    stuck.created_at = made + 363 * DAY
    near.created_at = made + DAY + DAY // 2
    db.commit()
    stuck_id, near_id = stuck.id, near.id
    assert expire_evidence().ledgers == 1

    purge_expired_runs.run_cycle()

    assert tree.runs() == sorted(tree.ids)
    # What the worker did still belongs to a conversation that is there.
    assert forget_deleted_conversations() == 0
    assert "secret" in str(_content(db, tree.child_id))
    # One that never had a ledger goes as before, up to its last day: a ledger may go while this
    # program is at work.
    assert db.get(Run, stuck_id) is None and db.get(Run, near_id) is not None


@pytest.mark.invariant("INV-LED-09")
def test_audit_records_go_by_their_own_date(db, make):
    due = datetime.fromtimestamp(MADE, timezone.utc).replace(tzinfo=None)
    owner = make.user()
    for age in (0, 1, 2, 3, -1):
        db.add(
            AuditLog(
                user_id=owner.id,
                action="ERASE",
                entity_type="User",
                entity_id=f"{age} days",
                timestamp=due - timedelta(days=age),
            )
        )
    db.commit()
    now = MADE + 365 * DAY

    assert expire_evidence(now=now, dry_run=True) == Expired(audit_records=3)
    assert db.query(AuditLog).count() == 5
    assert expire_evidence(now=now, batch=2) == Expired(audit_records=3)
    # One that is a year old to the second is not older than a year.
    kept = db.scalars(select(AuditLog.entity_id).order_by(AuditLog.id))
    assert list(kept) == ["0 days", "-1 days"]


@pytest.mark.invariant("INV-LED-09")
def test_the_anchors_go_after_the_ledgers_that_they_prove(db, make, tree, at, tmp_path):
    """The months are those of 2027: the evidence was made on 15 January."""

    def publish(month):
        moment = datetime(2027, month, 20, tzinfo=timezone.utc).timestamp()
        anchor = LedgerAnchor(tree.epoch.id, 2, "ab" * 32, int(moment))
        DirectoryAnchorSink(str(tmp_path), clock=lambda: moment).publish([anchor])

    for month in (1, 2, 3):
        publish(month)
    sink = DirectoryAnchorSink(str(tmp_path))
    march = int(datetime(2028, 3, 5, tzinfo=timezone.utc).timestamp())
    hold = tree.hold()

    # The held ledger began in January, so everything since then may prove something.
    assert expire_evidence(now=march, sink=sink) == Expired()
    tree.ledger.release_retention_hold(db, hold_id=hold.id)
    db.commit()
    gone = expire_evidence(now=march, sink=sink, dry_run=True)
    assert (gone.ledgers, gone.anchor_files) == (1, 0) and len(sink.files()) == 3
    gone = expire_evidence(now=march, sink=sink)
    # What is younger than the period stays also where no ledger is left: it says who is missing.
    assert (gone.ledgers, gone.anchor_files) == (1, 2)
    assert [path.name for path in sink.files()] == ["ledger-anchors-2027-03.log"]

    # Every other sink is an operator's own.
    for other in (None, FileAnchorSink(str(tmp_path / "a.log")), LogAnchorSink()):
        assert expire_evidence(now=march * 2, sink=other).anchor_files == 0


@pytest.mark.invariant("INV-LED-09", "INV-LED-05")
def test_a_ledger_that_went_after_its_year_is_not_reported_as_missing(
    db, tree, tmp_path
):
    """An operator anchors every epoch of a database that is older than the anchors, once: that
    says nothing about how long its ledgers are kept."""
    late = DUE - 10
    sink = DirectoryAnchorSink(str(tmp_path), clock=lambda: late)
    assert anchor_epoch_heads(db, sink, since=None, now=late) == 2
    assert expire_evidence(now=DUE, sink=sink).ledgers == 1
    (path,) = sink.files()
    anchors = read_anchors(path.read_text().splitlines())
    assert {anchor.anchored_at for anchor in anchors} == {late}

    found = verify_ledger(db, anchors=anchors, now=DUE)

    assert (found.ok, found.expired) == (True, 2)
    # Before that nobody had a right to delete it.
    assert not verify_ledger(db, anchors=anchors, now=DUE - 1).ok

    # A line of an earlier release holds only when it was published, here for every epoch at once.
    # It counts for what no newer one covers: what came to the chain after it.
    old = [replace(anchor, last_seen_at=None) for anchor in anchors]
    assert verify_ledger(db, anchors=old + anchors, now=DUE).expired == 2
    assert not verify_ledger(db, anchors=old, now=DUE).ok
    more = [replace(anchor, event_count=anchor.event_count + 1) for anchor in old]
    assert not verify_ledger(db, anchors=more + anchors, now=DUE).ok


# --- INV-LED-09: the programs ------------------------------------------------------------------------


@pytest.mark.invariant("INV-LED-09")
def test_the_evidence_purge_starts_with_the_api_and_outlives_a_failed_pass(
    code_root, monkeypatch, caplog
):
    config = configparser.RawConfigParser()
    config.read_string(
        (code_root / "apps/core/docker/api/supervisord.conf").read_text("utf-8")
    )
    program = config["program:purge_expired_evidence"]
    assert program["autostart"] == "true" and program["autorestart"] == "true"
    script = program["command"].split()[-1].removeprefix("/app/")
    assert (code_root / "apps/core" / script).is_file()

    asked = []

    def expires(**wanted):
        asked.append(wanted)
        if len(asked) == 1:
            raise OSError("the database went away")
        return Expired(ledgers=2, events=9, runs=1, audit_records=4, anchor_files=3)

    class Stop(Exception):
        pass

    slept = []

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 2:
            raise Stop

    monkeypatch.setattr(purge_expired_evidence, "expire_evidence", expires)
    monkeypatch.setattr(purge_expired_evidence.time, "sleep", sleep)
    monkeypatch.setattr(purge_expired_evidence, "DRY_RUN", True)
    monkeypatch.setenv("LEDGER_ANCHOR_SINK", "dir:/app/ledger_anchors")
    with caplog.at_level(logging.INFO), pytest.raises(Stop):
        purge_expired_evidence.main(["--skip-wait"])

    sinks = [wanted.pop("sink") for wanted in asked]
    assert asked == [{"batch": 200, "dry_run": True}] * 2
    assert all(isinstance(sink, DirectoryAnchorSink) for sink in sinks)
    assert slept == [3600, 3600]
    assert "Older than 365 days — ledgers: 2 (events: 9)  runs: 1" in caplog.text
    # A sink that the anchor daemon refuses keeps no other evidence.
    monkeypatch.setenv("LEDGER_ANCHOR_SINK", "s3://anchors")
    assert purge_expired_evidence.main(["--once", "--skip-wait"]) == 0
    assert asked[2]["sink"] is None and "No anchor file goes" in caplog.text


@pytest.mark.invariant("INV-LED-09")
def test_an_operator_holds_a_run_and_lets_it_go(db, tree):
    def command(*arguments):
        out = io.StringIO()
        status = evidence_holds.main(list(arguments), out=out)
        return status, out.getvalue()

    words = ("--case", "case 7", "--reason", "legal_duty", "--by", "the operator")
    # A worker's Run is held with the Run that it worked for.
    status, text = command("place", tree.child_id, *words)
    hold = db.query(EvidenceRetentionHold).one()
    assert (status, text) == (0, f"HELD {tree.root_id} hold={hold.id}\n")
    assert expire_evidence(now=DUE) == Expired()

    status, text = command("list")
    assert status == 0 and "OPEN HOLDS: 1" in text
    assert f"{hold.id} run={tree.root_id} since=2027-01-15 reason=legal_duty" in text
    assert "case='case 7' by='the operator'" in text

    assert command("release", hold.id) == (0, f"RELEASED {tree.root_id} hold={hold.id}\n")
    assert command("list") == (0, "OPEN HOLDS: 0\n")
    for refused in (
        ("release", hold.id),
        ("release", "no-such-hold"),
        ("place", "no-such-run", *words),
        ("place", tree.root_id, "--case", "c", "--reason", "two words", "--by", "x"),
    ):
        status, text = command(*refused)
        assert status == 1 and text.startswith("REFUSED "), refused
    assert expire_evidence(now=DUE).ledgers == 1


# --- INV-RUN-24: what a deleted conversation leaves in its Runs --------------------------------------


def _content(db, run_id):
    """What the conversation put into the Run and into its Actions."""
    db.expire_all()
    run = db.get(Run, run_id)
    held = [
        run.instructions,
        run.last_error,
        run.incomplete_details,
        run.required_action,
        run.tool_resources,
        *(run.meta_data or {}).values(),
        *[
            each
            for action in db.query(Action).filter_by(run_id=run_id)
            for each in (action.function_args, action.result, action.decision_payload)
        ],
        *[key for tool in run.tools or [] for key in tool if key != "type"],
    ]
    return [each for each in held if each not in (None, "", {}, [])]


@pytest.mark.invariant("INV-RUN-24")
def test_a_deleted_conversation_leaves_its_runs_without_its_content(db, make, tree):
    other = Tree(db, make, owner=tree.owner)
    assert "secret" in str(_content(db, tree.root_id))

    tree.delete()

    for run_id in tree.ids:
        db.expire_all()
        run = db.get(Run, run_id)
        # The record that it took place stays: billing and the ledger point at it.
        assert (run.status.value, run.model, run.completed_at) == (
            "completed",
            "model-x",
            MADE,
        )
        assert run.tools == [{"type": "function"}, {"type": "web_search"}]
        assert isinstance(run.meta_data.pop("conversation_deleted_at"), int)
        assert set(run.meta_data) <= {
            "root_run_id",
            "parent_run_id",
            "parent_action_id",
            "scratch_pad_thread",
        }
        (action,) = db.query(Action).filter_by(run_id=run_id)
        assert action.tool_name == "delegate_research_task"
        assert "secret" not in str(_content(db, run_id))
        db.rollback()
    assert tree.left() == [8, 2, 4, 4, 0]
    # Another conversation of the same owner is untouched.
    assert "secret" in str(_content(db, other.root_id))
    # Its owner still reads the record, and why it is empty.
    read = RunService().retrieve_run(tree.root_id, user_id=tree.owner.id)
    assert (read.instructions, read.tool_resources) == ("", {})
    assert "conversation_deleted_at" in read.meta_data
    assert forget_deleted_conversations() == 0


@pytest.mark.invariant("INV-RUN-24")
def test_a_workers_run_keeps_its_content_while_the_conversation_is_there(
    db, make, tree
):
    """The thread of a worker goes with its work; what it did belongs to the conversation."""
    explorer = make.run(
        tree.owner, make.thread(tree.owner), tree.assistant, status="completed"
    )
    explorer.instructions = "secret"
    explorer.meta_data = {
        "coding_explorer": {
            "parent_run_id": tree.root_id,
            "action_id": tree.action.id,
            "index": 0,
        }
    }
    db.commit()
    explorer_id = explorer.id
    assert remove_research_leftovers(before=MADE + 1)[0] == 1
    ThreadService().delete_thread(explorer.thread_id, tree.owner.id)

    assert forget_deleted_conversations() == 0
    for run_id in (tree.child_id, explorer_id):
        assert "secret" in str(_content(db, run_id))

    tree.delete()

    for run_id in (tree.child_id, explorer_id):
        assert "secret" not in str(_content(db, run_id))


def _left_behind(db, make, tree, who):
    """A worker whose engine was killed: its thread is still there. The thread and the Run."""
    if who == "a research worker":
        thread, run = tree.worker_thread, tree.child
    else:
        thread = make.thread(tree.owner)
        run = make.run(tree.owner, thread, tree.assistant, created_at=MADE)
        marks = {"parent_run_id": tree.root_id, "action_id": tree.action.id, "index": 0}
        run.meta_data = {"coding_explorer": marks}
    if who == "a mark of a client's":  # of the time before the engine's keys were its own
        run.meta_data = {"root_run_id": tree.root_id}
    run.status, run.instructions = "in_progress", "secret"
    db.add(
        Message(
            id="msg_left",
            object="thread.message",
            thread_id=thread.id,
            role="user",
            content="secret task",
            created_at=MADE,
        )
    )
    if who == "the owner went on":
        make.run(tree.owner, thread, tree.assistant, status="completed")
    db.commit()
    return thread.id, run.id


@pytest.mark.invariant("INV-RUN-24")
@pytest.mark.parametrize(
    "who, goes",
    {
        "an explorer": True,
        "a research worker": True,
        "a mark of a client's": False,
        "the owner went on": False,
    }.items(),
)
def test_the_thread_that_a_killed_worker_left_goes_with_the_conversation(
    db, make, tree, who, goes
):
    thread_id, run_id = _left_behind(db, make, tree, who)
    assert forget_deleted_conversations() == 0
    # The conversation goes with nobody to ask: the hourly pass finds what belonged to it.
    db.execute(Thread.__table__.delete().where(Thread.id == tree.thread_id))
    db.commit()
    names = {tree.root_id, tree.child_id, run_id}

    assert forget_deleted_conversations(now=DUE, dry_run=True) == len(names)
    assert "secret" in str(_content(db, run_id))
    assert forget_deleted_conversations(now=DUE) == len(names)

    assert "secret" not in str(_content(db, run_id))
    kept = 0 if goes else 1
    assert db.query(Thread).filter_by(id=thread_id).count() == kept
    assert db.query(Message).filter_by(id="msg_left").count() == kept
    assert forget_deleted_conversations(now=DUE) == 0


@pytest.mark.invariant("INV-LED-09", "INV-RUN-19")
def test_the_thread_of_a_killed_worker_goes_before_the_ledger_that_names_it(
    db, make, tree, monkeypatch, caplog
):
    """Nothing else says that the thread was a worker's and not its owner's."""
    thread_id, run_id = _left_behind(db, make, tree, "a research worker")
    delete = ThreadService.delete_thread

    def fails(*args, **kwargs):
        raise OSError("the database went away")

    monkeypatch.setattr(ThreadService, "delete_thread", fails)
    with caplog.at_level(logging.ERROR):
        assert expire_evidence(now=DUE) == Expired()
    assert f"The ledger of Run {tree.root_id} is kept" in caplog.text
    assert tree.left() == WHOLE

    monkeypatch.setattr(ThreadService, "delete_thread", delete)
    assert expire_evidence(now=DUE, dry_run=True) == Expired(ledgers=1, events=4)
    assert db.query(Thread).filter_by(id=thread_id).count() == 1
    assert expire_evidence(now=DUE) == Expired(ledgers=1, events=4)

    db.expire_all()
    assert db.query(Thread).filter_by(id=thread_id).count() == 0
    assert db.query(Message).filter_by(id="msg_left").count() == 0
    # The conversation that it worked for is there, and with it the Run and what it holds.
    assert db.query(Thread).filter_by(id=tree.thread_id).count() == 1
    assert "secret" in str(_content(db, run_id))


@pytest.mark.invariant("INV-LED-09", "INV-RUN-19")
def test_what_a_hold_kept_of_research_goes_before_the_ledger_too(db, make, tree):
    """The temporary Assistants are found through the ledger as well (INV-RUN-19)."""
    temporary = make.assistant(tree.owner)
    temporary.meta_data = {"is_research_ephemeral": "true"}
    db.flush()
    actor = db.query(ExecutionActor).filter_by(epoch_id=tree.child_epoch.id).one()
    actor.assistant_id_snapshot = temporary.id
    hold = tree.hold()
    temporary_id = temporary.id
    assert expire_evidence(now=DUE) == Expired()
    assert db.get(Assistant, temporary_id) is not None

    tree.ledger.release_retention_hold(db, hold_id=hold.id)
    db.commit()
    assert expire_evidence(now=DUE).ledgers == 1

    db.expire_all()
    assert db.get(Assistant, temporary_id) is None


@pytest.mark.invariant("INV-LED-09", "INV-RUN-19")
@pytest.mark.parametrize("its_thread", ["is there", "went before"])
def test_what_research_made_for_a_run_that_never_ended_goes_before_its_ledger(
    db, make, tree, its_thread
):
    """The engine that would have removed its Assistant was killed, and once the ledger is gone
    nothing says that it was research's."""
    temporary, own = make.assistant(tree.owner), make.assistant(tree.owner)
    temporary.meta_data = {"is_research_ephemeral": "true"}
    db.commit()
    actors = db.query(ExecutionActor).order_by(ExecutionActor.execution_role).all()
    for actor, assistant in zip(actors, (temporary, own)):
        actor.assistant_id_snapshot = assistant.id
    db.get(Run, tree.root_id).status = "in_progress"
    db.commit()
    if its_thread == "went before":
        db.execute(delete(Thread).where(Thread.id != tree.thread_id))
        db.commit()
    temporary_id, own_id = temporary.id, own.id

    assert expire_evidence(now=DUE, dry_run=True).ledgers == 1
    assert db.get(Assistant, temporary_id) is not None
    assert expire_evidence(now=DUE) == Expired(ledgers=1, events=4)

    db.expire_all()
    assert db.get(Assistant, temporary_id) is None
    assert db.get(Assistant, own_id) is not None  # nothing says that research made it


@pytest.mark.invariant("INV-RUN-24")
@pytest.mark.parametrize("who", ["a research worker", "an explorer"])
def test_an_end_of_the_program_leaves_no_thread_of_a_worker_behind(
    db, make, tree, monkeypatch, who
):
    """Once a Run is empty nobody looks for it again, so its thread goes first."""
    thread_id, run_id = _left_behind(db, make, tree, who)
    delete = ThreadService.delete_thread

    def ends(self, thread, owner):
        if thread == thread_id:
            raise SystemExit
        return delete(self, thread, owner)

    monkeypatch.setattr(ThreadService, "delete_thread", ends)
    db.execute(Thread.__table__.delete().where(Thread.id == tree.thread_id))
    db.commit()
    with pytest.raises(SystemExit):
        forget_deleted_conversations(now=DUE)
    monkeypatch.setattr(ThreadService, "delete_thread", delete)

    forget_deleted_conversations(now=DUE)

    assert "secret" not in str(_content(db, run_id))
    assert db.query(Thread).filter_by(id=thread_id).count() == 0
    assert db.query(Message).filter_by(id="msg_left").count() == 0
    assert expire_evidence(now=DUE).runs == len({tree.root_id, tree.child_id, run_id})


@pytest.mark.invariant("INV-RUN-24")
def test_what_is_written_after_a_conversation_went_goes_within_the_hour(db, tree):
    """The owner stops the Run and deletes the conversation while a tool is still at work."""
    run, action = db.get(Run, tree.root_id), db.get(Action, tree.action.id)
    run.status, run.completed_at = "in_progress", None
    action.status, action.result = "processing", None
    db.commit()
    RunService().cancel_run(tree.root_id, user_id=tree.owner_id)
    tree.delete()
    db.expire_all()
    marked = db.get(Run, tree.root_id).meta_data["conversation_deleted_at"]
    late = marked + 3000

    def still_writes(write):
        """The engine writes, and the next pass takes it out again."""
        write()
        assert "secret" in str(_content(db, tree.root_id))
        assert forget_deleted_conversations(now=late, dry_run=True) == 1
        assert forget_deleted_conversations(now=late) == 1
        assert "secret" not in str(_content(db, tree.root_id))
        assert forget_deleted_conversations(now=late) == 0

    engine = ActionService()
    answer = schemas.ActionUpdate(status="completed", result={"page": "secret"})
    still_writes(lambda: engine.update_action_status(action.id, answer))
    call = schemas.ActionCreate(
        run_id=tree.root_id, tool_name="f", function_args={"q": "secret"}
    )
    still_writes(lambda: engine.create_action(call))

    def fails():
        db.get(Run, tree.root_id).last_error = "secret"
        db.commit()

    still_writes(fails)
    # The owner reads when the conversation went, not when the last word did.
    meta = db.get(Run, tree.root_id).meta_data
    assert meta["conversation_deleted_at"] == marked


@pytest.mark.invariant("INV-RUN-24")
def test_a_client_writes_nothing_into_the_run_of_a_deleted_conversation(db, tree):
    runs, actions = RunService(), ActionService()
    runs.update_run(tree.root_id, {"note": "mine"}, user_id=tree.owner_id)
    tree.delete()
    call = schemas.ActionCreate(
        run_id=tree.root_id, tool_name="a function", function_args={"q": "x"}
    )
    answer = schemas.ActionUpdate(status="completed", result={"r": "x"})

    for write in (
        lambda: runs.update_run(tree.root_id, {"note": "x"}, user_id=tree.owner_id),
        lambda: runs.update_run_fields(
            tree.root_id, user_id=tree.owner_id, last_error="x"
        ),
        # a program of the owner that still answers a call of its function
        lambda: actions.create_action(call, user_id=tree.owner_id),
        lambda: actions.update_action_status(
            tree.action.id, answer, user_id=tree.owner_id
        ),
    ):
        assert http_status(write) == 409
    # The engine may still count and close what it had begun.
    runs.update_run_fields(tree.root_id, current_turn=3)
    db.expire_all()
    assert db.get(Run, tree.root_id).current_turn == 3
    assert "note" not in db.get(Run, tree.root_id).meta_data


@pytest.mark.invariant("INV-RUN-24")
def test_a_message_that_was_saved_as_its_thread_went_goes_too(
    db, make, tree, monkeypatch, caplog
):
    for n, thread_id in enumerate([tree.thread_id, "gone_1", "gone_1", "gone_2"]):
        db.add(
            Message(
                id=f"msg_{n}",
                object="thread.message",
                thread_id=thread_id,
                role="user",
                content="secret",
                created_at=MADE,
            )
        )
    db.commit()
    monkeypatch.setattr(purge_orphaned_threads, "BATCH_SIZE", 1)

    with caplog.at_level(logging.INFO):
        for dry_run, left in ((True, 4), (False, 1)):
            monkeypatch.setattr(purge_orphaned_threads, "DRY_RUN", dry_run)
            assert purge_orphaned_threads.purge_deleted_conversations() == (0, 3)
            assert db.query(Message).count() == left

    assert "messages without a thread: 3" in caplog.text
    assert db.query(Message).one().thread_id == tree.thread_id


@pytest.mark.invariant("INV-RUN-24")
def test_the_hourly_pass_empties_what_was_still_at_work(db, make, tree, monkeypatch):
    purge = purge_orphaned_threads
    monkeypatch.setattr(purge, "DRY_RUN", False)
    # a worker that writes its last words as its conversation goes
    db.get(Run, tree.root_id).status = "in_progress"
    db.commit()
    now = conversation_cleanup.time.time()
    db.get(Run, tree.root_id).started_at = int(now)
    db.commit()
    tree.delete()
    assert "secret" in str(_content(db, tree.root_id))
    assert "secret" not in str(_content(db, tree.child_id))  # the worker had ended
    purge.run_cycle()
    assert "secret" in str(_content(db, tree.root_id))

    db.get(Run, tree.root_id).status = "completed"
    db.commit()
    monkeypatch.setattr(purge, "DRY_RUN", True)
    assert purge.purge_deleted_conversations() == (1, 0)
    assert "secret" in str(_content(db, tree.root_id))
    monkeypatch.setattr(purge, "DRY_RUN", False)
    purge.run_cycle()
    assert "secret" not in str(_content(db, tree.root_id))


@pytest.mark.invariant("INV-RUN-24")
@pytest.mark.parametrize("sign", ["created_at", "started_at", "claim", "attempt"])
def test_a_run_that_never_told_its_end_is_emptied_a_day_after_its_last_sign(
    db, tree, sign
):
    run = db.get(Run, tree.root_id)
    run.status, run.created_at, run.started_at = "in_progress", MADE, None
    last = MADE
    if sign != "created_at":
        last = MADE + 5 * DAY
    if sign == "started_at":
        run.started_at = last
    if sign == "claim":
        run.meta_data = {"execution_claim": {"holder": "x", "seen_at": last}}
    if sign == "attempt":
        db.get(RunExecutionEpoch, tree.epoch.id).last_seen_at = last
    db.commit()
    db.execute(Thread.__table__.delete().where(Thread.id == tree.thread.id))
    db.commit()
    run_ids = [tree.root_id]

    forget_deleted_conversations(now=last + DAY)
    assert "secret" in str(_content(db, *run_ids))
    forget_deleted_conversations(now=last + DAY + 1)
    assert "secret" not in str(_content(db, *run_ids))


@pytest.mark.invariant("INV-RUN-24", "INV-LED-09")
def test_a_hold_keeps_what_a_deleted_conversation_left(db, tree):
    hold = tree.hold()

    tree.delete()

    assert forget_deleted_conversations() == 0
    for run_id in tree.ids:
        assert "secret" in str(_content(db, run_id))
    assert db.query(Message).filter_by(thread_id=tree.thread_id).count() == 0

    tree.ledger.release_retention_hold(db, hold_id=hold.id)
    db.commit()
    assert forget_deleted_conversations(batch=1) == 2
    for run_id in tree.ids:
        assert "secret" not in str(_content(db, run_id))


@pytest.mark.invariant("INV-RUN-24")
def test_a_run_that_cannot_be_emptied_now_stops_nothing(
    db, make, tree, monkeypatch, caplog
):
    empty = conversation_cleanup._empty

    def fails(session, run, now):
        if run.id == tree.root_id:
            raise OSError("the database went away")
        empty(session, run, now)

    monkeypatch.setattr(conversation_cleanup, "_empty", fails)
    with caplog.at_level(logging.ERROR):
        gone = tree.delete()
        assert gone.deleted is True
        assert forget_deleted_conversations() == 1
    assert f"Run {tree.root_id} of a deleted conversation is kept" in caplog.text
    assert "secret" not in str(_content(db, tree.child_id))

    monkeypatch.setattr(conversation_cleanup, "_empty", empty)
    assert forget_deleted_conversations() == 1


@pytest.mark.invariant("INV-RUN-24", "INV-AUT-03")
def test_no_client_says_that_its_conversation_is_gone(db, tree):
    assert (
        http_status(
            RunService().update_run,
            tree.root_id,
            {"conversation_deleted_at": 1},
            user_id=tree.owner.id,
        )
        == 422
    )


@pytest.mark.invariant("INV-RUN-24")
def test_the_mark_of_another_owners_run_decides_nothing(db, make, tree):
    """A Run of before the reservation of the engine's keys may name any Run as its root."""
    stranger = make.user()
    runs = []
    for _ in range(2):
        thread, assistant = make.thread(stranger), make.assistant(stranger)
        run = make.run(stranger, thread, assistant, status="completed")
        run.instructions, run.meta_data = "secret", {"root_run_id": tree.root_id}
        db.commit()
        runs.append((run.id, thread.id))
    (gone, gone_thread), (kept, _) = runs

    ThreadService().delete_thread(gone_thread, stranger.id)
    assert "secret" not in str(_content(db, gone))  # although the other's is there

    tree.delete()
    assert forget_deleted_conversations() == 0
    assert "secret" in str(_content(db, kept))  # although the other's is gone
