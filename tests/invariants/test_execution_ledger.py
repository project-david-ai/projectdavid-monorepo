"""Execution ledger context: epochs, actors, delegations, events and their reconciliation."""

from __future__ import annotations

import configparser
import hashlib
import importlib
import io
import json
import logging
import time
from datetime import datetime, timezone

import pytest
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy.exc import IntegrityError
from src.api.entities_api.services import execution_ledger_integrity as integrity
from src.api.entities_api.services.execution_ledger_integrity import (
    AnchorFormatError,
    DirectoryAnchorSink,
    FileAnchorSink,
    LedgerAnchor,
    LedgerAnchorer,
    LogAnchorSink,
    anchor_epoch_heads,
    build_anchor_sink,
    parse_anchor_line,
    read_anchors,
    verify_epoch_chain,
    verify_ledger,
)
from src.api.entities_api.services.execution_ledger_service import (
    EVENT_RECORD_FIELDS,
    ExecutionLedgerService,
    LedgerConflict,
    LedgerValidationError,
    event_record_digest,
)
from src.api.entities_api.services.execution_lifecycle_reconciler import (
    ExecutionLifecycleReconciler,
    classify,
)

from invariant_support import http_status


@pytest.fixture
def ledger():
    return ExecutionLedgerService()


@pytest.fixture
def lineage(db, make, ledger):
    """An owner with a running root epoch and one active actor."""
    owner = make.user()
    assistant = make.assistant(owner)
    run = make.run(owner, make.thread(owner), assistant, status="in_progress")
    epoch = ledger.reserve_epoch(db, run_id=run.id)
    actor = ledger.reserve_actor(
        db, epoch_id=epoch.id, slot="worker", execution_role="agent"
    )
    ledger.activate_actor(
        db, actor_id=actor.id, assistant_id=assistant.id, model="model-x"
    )
    db.commit()
    return owner, assistant, run, epoch, actor


@pytest.mark.invariant("INV-LED-01")
def test_epochs_are_numbered_per_run_and_a_terminal_epoch_is_never_reused(
    db, make, ledger
):
    owner = make.user()
    run = make.run(owner, make.thread(owner), make.assistant(owner))

    first = ledger.reserve_epoch(db, run_id=run.id)
    assert ledger.reserve_epoch(db, run_id=run.id).id == first.id  # active: reused
    assert (first.epoch_number, first.state, first.owner_user_id) == (
        1,
        "reserved",
        owner.id,
    )
    assert first.root_run_id == run.id

    ledger.complete_epoch(db, epoch_id=first.id, terminal_status="failed")
    with pytest.raises(LedgerConflict):
        ledger.reserve_epoch(db, run_id=run.id)
    second = ledger.reserve_epoch(db, run_id=run.id, new_attempt=True)
    assert second.id != first.id and second.epoch_number == 2

    db.add(
        RunExecutionEpoch(
            id="epoch_duplicate",
            run_id=run.id,
            root_run_id=run.id,
            owner_user_id=owner.id,
            epoch_number=2,
            state="reserved",
            created_at=int(time.time()),
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


@pytest.mark.invariant("INV-LED-01")
def test_a_delegated_run_shares_its_roots_owner(db, make, ledger):
    owner, other = make.user(), make.user()
    root = make.run(owner, make.thread(owner), make.assistant(owner))
    foreign = make.run(other, make.thread(other), make.assistant(other))
    mine = make.run(owner, make.thread(owner), make.assistant(owner))

    with pytest.raises(LedgerConflict):
        ledger.reserve_epoch(db, run_id=foreign.id, root_run_id=root.id)
    with pytest.raises(LedgerConflict):
        ledger.reserve_epoch(db, run_id=mine.id, root_run_id=foreign.id)
    child = ledger.reserve_epoch(db, run_id=mine.id, root_run_id=root.id)
    assert child.owner_user_id == owner.id and child.root_run_id == root.id
    with pytest.raises(LedgerConflict):  # the epoch's root cannot drift
        ledger.reserve_epoch(db, run_id=mine.id)


@pytest.mark.invariant("INV-LED-02")
def test_an_epochs_terminal_outcome_is_written_once(db, lineage, ledger):
    _, _, _, epoch, _ = lineage
    done = ledger.complete_epoch(db, epoch_id=epoch.id, terminal_status="completed")
    ended_at = done.ended_at
    assert done.state == done.terminal_status == "completed" and ended_at

    for other in ("failed", "cancelled", "expired"):
        with pytest.raises(LedgerConflict):
            ledger.complete_epoch(db, epoch_id=epoch.id, terminal_status=other)
    again = ledger.complete_epoch(db, epoch_id=epoch.id, terminal_status="completed")
    assert again.ended_at == ended_at  # idempotent, not re-stamped
    with pytest.raises(LedgerValidationError):
        ledger.complete_epoch(db, epoch_id=epoch.id, terminal_status="running")


@pytest.mark.invariant("INV-LED-03")
def test_an_actor_slot_has_one_role_and_lifecycle_and_is_never_recycled(
    db, lineage, ledger
):
    _, _, _, epoch, actor = lineage
    same = ledger.reserve_actor(
        db, epoch_id=epoch.id, slot="worker", execution_role="agent"
    )
    assert same.id == actor.id

    with pytest.raises(LedgerConflict):
        ledger.reserve_actor(
            db, epoch_id=epoch.id, slot="worker", execution_role="judge"
        )
    with pytest.raises(LedgerConflict):
        ledger.reserve_actor(
            db,
            epoch_id=epoch.id,
            slot="worker",
            execution_role="agent",
            ephemeral=False,
        )
    with pytest.raises(LedgerValidationError):
        ledger.reserve_actor(
            db, epoch_id=epoch.id, slot="bad slot!", execution_role="agent"
        )

    ledger.retire_actor(db, actor_id=actor.id)
    with pytest.raises(LedgerConflict):
        ledger.reserve_actor(
            db, epoch_id=epoch.id, slot="worker", execution_role="agent"
        )

    ledger.complete_epoch(db, epoch_id=epoch.id, terminal_status="completed")
    with pytest.raises(LedgerConflict):
        ledger.reserve_actor(
            db, epoch_id=epoch.id, slot="fresh", execution_role="agent"
        )


@pytest.mark.invariant("INV-LED-04")
def test_an_actors_identity_snapshot_is_write_once(db, make, lineage, ledger):
    owner, assistant, _, epoch, actor = lineage
    other_assistant = make.assistant(owner)
    started_at = epoch.started_at
    assert epoch.state == "running" and started_at and actor.state == "active"

    again = ledger.activate_actor(db, actor_id=actor.id, assistant_id=assistant.id)
    assert again.model_snapshot == "model-x" and epoch.started_at == started_at
    with pytest.raises(LedgerConflict):
        ledger.activate_actor(db, actor_id=actor.id, assistant_id=other_assistant.id)
    with pytest.raises(LedgerConflict):
        ledger.activate_actor(
            db, actor_id=actor.id, assistant_id=assistant.id, model="model-y"
        )

    retired = ledger.retire_actor(db, actor_id=actor.id)
    assert retired.state == "retired" and retired.assistant_id_snapshot == assistant.id
    with pytest.raises(LedgerConflict):
        ledger.activate_actor(db, actor_id=actor.id, assistant_id=assistant.id)


def _recompute(event: ExecutionEvent) -> str:
    record = {
        "epoch_id": event.epoch_id,
        "actor_id": event.actor_id,
        "origin_run_id": event.origin_run_id,
        "event_type": event.event_type,
        "schema_version": event.schema_version,
        "evidence_class": event.evidence_class,
        "occurred_at_us": event.occurred_at_us,
        "recorded_at_us": event.recorded_at_us,
        "evidence_expires_at": event.evidence_expires_at,
        "action_id_snapshot": event.action_id_snapshot,
        "tool_call_id_snapshot": event.tool_call_id_snapshot,
        "details": event.details,
        "evidence_ref": event.evidence_ref,
        "evidence_sha256": event.evidence_sha256,
        "previous_digest": event.previous_digest,
    }
    canonical = json.dumps(
        record,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@pytest.mark.invariant("INV-LED-05")
def test_events_form_a_verifiable_per_epoch_hash_chain(db, make, lineage, ledger):
    owner, _, run, epoch, actor = lineage
    other_run = make.run(owner, make.thread(owner), make.assistant(owner))
    other_epoch = ledger.reserve_epoch(db, run_id=other_run.id)

    for index, event_type in enumerate(
        ("tool_called", "tool_returned", "run_finished")
    ):
        ledger.append_event(
            db,
            epoch_id=epoch.id,
            event_type=event_type,
            actor_id=actor.id,
            details={"attempt": index, "tool_name": "search"},
        )
        ledger.append_event(db, epoch_id=other_epoch.id, event_type="noise")
    db.commit()

    chain = (
        db.query(ExecutionEvent)
        .filter(ExecutionEvent.epoch_id == epoch.id)
        .order_by(ExecutionEvent.id)
        .all()
    )
    assert [e.event_type for e in chain] == [
        "tool_called",
        "tool_returned",
        "run_finished",
    ]
    previous = None
    for event in chain:
        assert event.origin_run_id == run.id
        assert event.previous_digest == previous
        assert event.record_digest == _recompute(event)
        previous = event.record_digest

    # Altering any recorded field breaks verification.
    chain[1].details = {"attempt": 99, "tool_name": "search"}
    assert _recompute(chain[1]) != chain[1].record_digest
    with pytest.raises(LedgerConflict):  # an actor of another epoch cannot speak here
        ledger.append_event(
            db,
            epoch_id=other_epoch.id,
            event_type="spoofed",
            actor_id=actor.id,
        )


# --- The chain against the outside world (GAP-17) --------------------------------------------
#
# The digest chain finds an edit only when somebody holds the head of the chain where the
# database cannot reach. Product code publishes those heads (anchors) and verifies a chain
# against them. The tests tamper with the rows the way an administrator with write access
# would, with their own independent copy of the digest (_recompute), so the product's
# verifier has to find the damage without sharing a mistake with the writer.

KNOWN_RECORD = {
    "epoch_id": "epoch_known",
    "actor_id": None,
    "origin_run_id": "run_known",
    "event_type": "tool_called",
    "schema_version": 1,
    "evidence_class": "structured",
    "occurred_at_us": 1_700_000_000_000_001,
    "recorded_at_us": 1_700_000_000_000_002,
    "evidence_expires_at": 1_731_536_000,
    "action_id_snapshot": None,
    "tool_call_id_snapshot": "call_1",
    "details": {"tool_name": "búsqueda", "attempt": 2},
    "evidence_ref": "ref_1",
    "evidence_sha256": "ab" * 32,
    "previous_digest": "cd" * 32,
}
KNOWN_TEXT = (
    '{"action_id_snapshot":null,"actor_id":null,'
    '"details":{"attempt":2,"tool_name":"búsqueda"},"epoch_id":"epoch_known",'
    '"event_type":"tool_called","evidence_class":"structured",'
    '"evidence_expires_at":1731536000,"evidence_ref":"ref_1",'
    f'"evidence_sha256":"{"ab" * 32}","occurred_at_us":1700000000000001,'
    f'"origin_run_id":"run_known","previous_digest":"{"cd" * 32}",'
    '"recorded_at_us":1700000000000002,"schema_version":1,'
    '"tool_call_id_snapshot":"call_1"}'
)
KNOWN_DIGEST = "34ca26fff9c9f2eee9acef86f389dfcdee479330e07cc556c9d4c3d3563ca178"


class ListSink:
    """An anchor sink that keeps what it is given, like a collector outside the database."""

    def __init__(self):
        self.anchors = []

    def publish(self, anchors):
        self.anchors.extend(anchors)


def _events(db, epoch_id):
    return (
        db.query(ExecutionEvent)
        .filter(ExecutionEvent.epoch_id == epoch_id)
        .order_by(ExecutionEvent.id)
        .all()
    )


def _append(db, ledger, epoch, count):
    for index in range(count):
        ledger.append_event(
            db,
            epoch_id=epoch.id,
            event_type="tool_called",
            details={"attempt": index},
        )
    db.commit()
    return _events(db, epoch.id)


def _new_epoch(db, make, ledger, owner, assistant):
    run = make.run(owner, make.thread(owner), assistant)
    epoch = ledger.reserve_epoch(db, run_id=run.id)
    db.commit()
    return epoch


def _rechain(db, events):
    """What an administrator with write access does: make the chain consistent again."""
    previous = None
    for event in events:
        event.previous_digest = previous
        event.record_digest = _recompute(event)
        previous = event.record_digest
    db.commit()


def _kinds(report):
    return sorted((problem.kind, problem.event_id) for problem in report.problems)


@pytest.mark.invariant("INV-LED-05")
def test_the_digest_format_of_the_chain_is_pinned_by_a_known_answer():
    # Anchors are kept outside the database for years: the text that is hashed must never
    # drift between releases (key order, separators, non-ASCII characters, the field set).
    assert hashlib.sha256(KNOWN_TEXT.encode("utf-8")).hexdigest() == KNOWN_DIGEST
    assert event_record_digest(KNOWN_RECORD) == KNOWN_DIGEST
    assert set(EVENT_RECORD_FIELDS) == set(KNOWN_RECORD)


@pytest.mark.invariant("INV-LED-05")
def test_the_verifier_accepts_every_chain_the_service_writes(db, make, lineage, ledger):
    owner, assistant, run, epoch, actor = lineage
    ledger.append_event(
        db,
        epoch_id=epoch.id,
        event_type="run_started",
        actor_id=actor.id,
        occurred_at_us=1_700_000_000_000_000,
    )
    ledger.append_event(
        db,
        epoch_id=epoch.id,
        event_type="tool_called",
        actor_id=actor.id,
        action_id=make.action(run).id,
        tool_call_id="call_1",
        evidence_class="tool_output",
        evidence_ref="ref_1",
        evidence_sha256="AB" * 32,
        details={"tool_name": "búsqueda", "duration_ms": 12.5, "attempt": 2},
    )
    ledger.append_event(
        db, epoch_id=epoch.id, event_type="run_finished", evidence_class="security"
    )
    quiet = _new_epoch(db, make, ledger, owner, assistant)
    db.commit()

    events = _events(db, epoch.id)
    report = verify_epoch_chain(db, epoch.id)
    assert report.ok and report.problems == ()
    assert (report.event_count, report.head_digest, report.anchors_checked) == (
        3,
        events[-1].record_digest,
        0,
    )

    empty = verify_epoch_chain(db, quiet.id)
    assert empty.ok and (empty.event_count, empty.head_digest) == (0, None)

    everything = verify_ledger(db)
    assert everything.ok and (everything.epochs, everything.events) == (2, 3)
    only = verify_ledger(db, epoch_ids=[epoch.id])
    assert (only.epochs, only.events) == (1, 3)


def _edit_a_detail(db, events):
    events[1].details = {"attempt": 99}
    db.commit()
    return [("bad_digest", events[1].id)]


def _edit_a_digest(db, events):
    events[1].record_digest = "0" * 64
    db.commit()
    return [("bad_digest", events[1].id), ("bad_link", events[2].id)]


def _remove_a_middle_event(db, events):
    db.delete(events[1])
    db.commit()
    return [("bad_link", events[2].id)]


def _remove_the_first_event(db, events):
    db.delete(events[0])
    db.commit()
    return [("bad_link", events[1].id)]


@pytest.mark.invariant("INV-LED-05")
@pytest.mark.parametrize(
    "tamper",
    [_edit_a_detail, _edit_a_digest, _remove_a_middle_event, _remove_the_first_event],
)
def test_the_verifier_names_the_event_that_was_edited_or_removed(
    db, make, lineage, ledger, tamper
):
    owner, assistant, run, epoch, actor = lineage
    untouched = _new_epoch(db, make, ledger, owner, assistant)
    _append(db, ledger, untouched, 2)
    events = _append(db, ledger, epoch, 4)
    assert verify_ledger(db).ok

    expected = tamper(db, events)

    report = verify_epoch_chain(db, epoch.id)
    assert not report.ok
    assert _kinds(report) == sorted(expected)
    assert verify_epoch_chain(db, untouched.id).ok  # damage stays in its epoch
    assert [failed.epoch_id for failed in verify_ledger(db).failed] == [epoch.id]


def _rewrite_consistently(db, events):
    events[2].details = {"attempt": 99}
    _rechain(db, events)


def _drop_the_newest_events(db, events):
    for event in events[3:]:
        db.delete(event)
    db.commit()


@pytest.mark.invariant("INV-LED-05")
@pytest.mark.parametrize(
    "attack, kind",
    [
        (_rewrite_consistently, "anchor_mismatch"),
        (_drop_the_newest_events, "anchor_ahead"),
    ],
)
def test_only_an_anchor_exposes_a_chain_that_was_rewritten_or_cut_short(
    db, make, lineage, ledger, attack, kind
):
    owner, assistant, run, epoch, actor = lineage
    bystander = _new_epoch(db, make, ledger, owner, assistant)
    _append(db, ledger, bystander, 2)
    events = _append(db, ledger, epoch, 5)
    sink = ListSink()
    anchor_epoch_heads(db, sink, since=None, now=1_800_000_000)
    assert len(sink.anchors) == 2
    anchor = next(a for a in sink.anchors if a.epoch_id == epoch.id)
    assert (anchor.event_count, anchor.head_digest) == (5, events[-1].record_digest)
    _append(db, ledger, epoch, 2)  # the chain legitimately outgrows its anchor
    events = _events(db, epoch.id)
    grown = verify_epoch_chain(db, epoch.id, sink.anchors)
    assert (
        grown.ok and grown.anchors_checked == 1
    )  # the other epoch's anchor is not its

    attack(db, events)

    # The chain is self-consistent again, so on its own it looks fine ...
    assert verify_epoch_chain(db, epoch.id).ok
    # ... and only the anchor, held outside the database, shows what happened.
    report = verify_epoch_chain(db, epoch.id, sink.anchors)
    assert [problem.kind for problem in report.problems] == [kind]
    assert report.anchors_checked == 1
    checked = verify_ledger(db, anchors=sink.anchors)
    assert [failed.epoch_id for failed in checked.failed] == [epoch.id]
    assert checked.anchors == 2


@pytest.mark.invariant("INV-LED-05")
def test_anchoring_publishes_the_head_of_each_recently_active_epoch(
    db, make, lineage, ledger, monkeypatch
):
    owner, assistant, run, first, actor = lineage
    second = _new_epoch(db, make, ledger, owner, assistant)
    old = _new_epoch(db, make, ledger, owner, assistant)
    quiet = _new_epoch(db, make, ledger, owner, assistant)
    _append(db, ledger, first, 3)
    _append(db, ledger, second, 1)
    _append(db, ledger, old, 2)
    now = 1_800_000_000
    first.last_seen_at = now - 10
    second.last_seen_at = now - 3_600  # exactly at the start of the window
    old.last_seen_at = now - 10 * 86_400
    quiet.last_seen_at = now - 10  # active, but holds no events
    db.commit()

    sink = ListSink()
    assert anchor_epoch_heads(db, sink, since=now - 3_600, now=now) == 2
    assert {anchor.epoch_id: anchor for anchor in sink.anchors} == {
        first.id: LedgerAnchor(
            epoch_id=first.id,
            event_count=3,
            head_digest=_events(db, first.id)[-1].record_digest,
            anchored_at=now,
            last_seen_at=now - 10,
        ),
        second.id: LedgerAnchor(
            epoch_id=second.id,
            event_count=1,
            head_digest=_events(db, second.id)[-1].record_digest,
            anchored_at=now,
            last_seen_at=now - 3_600,
        ),
    }

    # An anchor says where a chain stood and nothing else about the work.
    line = sink.anchors[0].to_line()
    assert set(json.loads(line.split(" ", 1)[1])) == {
        "v",
        "epoch_id",
        "event_count",
        "head_digest",
        "anchored_at",
        "last_seen_at",
    }
    for private in (owner.id, run.id, assistant.id, actor.id):
        assert private not in line

    # No window at all means every epoch that holds events, and large ledgers are read in
    # batches without losing the last one. One without a later sign of life was alive when made.
    monkeypatch.setattr(integrity, "_BATCH_SIZE", 2)
    old.last_seen_at, old.created_at = None, now - 20 * 86_400
    db.commit()
    every = ListSink()
    assert anchor_epoch_heads(db, every, since=None, now=now) == 3
    assert {anchor.epoch_id: anchor.last_seen_at for anchor in every.anchors} == {
        first.id: now - 10,
        second.id: now - 3_600,
        old.id: now - 20 * 86_400,
    }

    # The head moves with the chain.
    _append(db, ledger, first, 1)
    first.last_seen_at = now + 30  # appending stamps the real clock
    db.commit()
    later = ListSink()
    anchor_epoch_heads(db, later, since=now - 3_600, now=now + 60)
    moved = {anchor.epoch_id: anchor for anchor in later.anchors}[first.id]
    assert moved.event_count == 4 and moved.anchored_at == now + 60
    assert moved.head_digest == _events(db, first.id)[-1].record_digest


@pytest.mark.invariant("INV-LED-05")
def test_a_failed_publication_leaves_the_window_open_and_a_cycle_resumes_where_the_last_ended(
    db, make, lineage, ledger, session_factory
):
    owner, assistant, run, epoch, actor = lineage
    start = 1_800_000_000
    _append(db, ledger, epoch, 2)
    epoch.last_seen_at = start - 10
    db.commit()

    class Clock:
        now = start

        def __call__(self):
            return self.now

    class Flaky(ListSink):
        failing = True

        def publish(self, anchors):
            if self.failing:
                raise OSError("disk full")
            super().publish(anchors)

    def anchorer(sink, overlap):
        return LedgerAnchorer(
            sink,
            lookback_seconds=3_600,
            overlap_seconds=overlap,
            session_factory=session_factory,
            clock=clock,
        )

    clock = Clock()
    flaky = Flaky()
    exact = anchorer(flaky, 0)
    with pytest.raises(OSError):
        exact.run_once()
    # The sink works again: the cycle that failed is covered by the next one.
    flaky.failing = False
    clock.now = start + 300
    assert exact.run_once() == 1
    assert flaky.anchors[0].event_count == 2

    # A cycle reads from where the last successful one began, less the overlap.
    _append(db, ledger, epoch, 1)
    epoch.last_seen_at = start + 400
    db.commit()
    clock.now = start + 600
    assert exact.run_once() == 1  # the epoch moved after the last cycle began
    clock.now = start + 900
    assert exact.run_once() == 0  # nothing since: no repeats without an overlap
    overlapping = anchorer(ListSink(), 600)
    clock.now = start + 900
    assert overlapping.run_once() == 1  # the first cycle reaches back by the lookback
    clock.now = start + 1_000
    assert overlapping.run_once() == 1  # the overlap reads the epoch a second time

    # Without a window the first cycle of a process still reads only the lookback; the
    # operator's sweep reads everything.
    epoch.last_seen_at = start - 10 * 86_400
    db.commit()
    clock.now = start + 2_000
    assert anchorer(ListSink(), 0).run_once() == 0
    assert anchorer(ListSink(), 0).run_once(everything=True) == 1


@pytest.mark.invariant("INV-LED-05")
def test_an_anchor_line_survives_a_log_and_a_damaged_one_is_refused(tmp_path):
    anchor = LedgerAnchor(
        epoch_id="epoch_x",
        event_count=7,
        head_digest="ab" * 32,
        anchored_at=1_800_000_000,
        last_seen_at=1_799_999_000,
    )
    line = anchor.to_line()
    assert parse_anchor_line(line) == anchor
    assert parse_anchor_line(f"2026-12-12 09:00:01  INFO      {line}\n") == anchor
    assert (
        parse_anchor_line("2026-12-12 09:00:01  INFO      Published 1 anchor(s).")
        is None
    )
    assert parse_anchor_line("") is None

    # Those of before a release that says when the epoch was last alive are still read.
    first = (
        'LEDGER_ANCHOR {"anchored_at":5,"epoch_id":"epoch_y","event_count":1,'
        f'"head_digest":"{"cd" * 32}","v":1}}'
    )
    other = LedgerAnchor("epoch_y", 1, "cd" * 32, 5)
    assert other.to_line() == first
    log = ["noise\n", f"  {line}\n", "more noise\n", f"INFO {first}\n"]
    assert read_anchors(log) == [anchor, other]

    payload = json.loads(line.split(" ", 1)[1])
    assert payload["v"] == 2
    damaged = [
        "LEDGER_ANCHOR not json",
        "LEDGER_ANCHOR []",
        "LEDGER_ANCHOR " + json.dumps({**payload, "extra": 1}),
        "LEDGER_ANCHOR "
        + json.dumps({k: v for k, v in payload.items() if k != "epoch_id"}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "v": 1}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "v": 3}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "v": [2]}),
        "LEDGER_ANCHOR " + json.dumps({k: v for k, v in payload.items() if k != "v"}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "epoch_id": ""}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "epoch_id": "e" * 65}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "event_count": 0}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "event_count": True}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "head_digest": "AB" * 32}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "head_digest": "ab" * 31}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "anchored_at": -1}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "anchored_at": "soon"}),
        "LEDGER_ANCHOR " + json.dumps({**payload, "last_seen_at": None}),
    ]
    for text in damaged:
        with pytest.raises(AnchorFormatError):
            parse_anchor_line(text)
    with pytest.raises(AnchorFormatError, match="line 2"):
        read_anchors([line + "\n", damaged[0] + "\n"])


@pytest.mark.invariant("INV-LED-05")
def test_anchors_are_written_outside_the_database_and_a_mistyped_sink_is_refused(
    tmp_path, caplog
):
    anchors = [
        LedgerAnchor("epoch_a", 1, "ab" * 32, 10),
        LedgerAnchor("epoch_b", 2, "cd" * 32, 10),
    ]

    with caplog.at_level(logging.INFO, logger="execution_ledger.anchor"):
        LogAnchorSink().publish(anchors)
    assert [record.getMessage() for record in caplog.records] == [
        anchor.to_line() for anchor in anchors
    ]

    path = tmp_path / "anchors.log"
    path.write_text("kept\n", encoding="utf-8")
    sink = FileAnchorSink(str(path))
    sink.publish(anchors[:1])
    sink.publish(anchors[1:])
    assert path.read_text(encoding="utf-8").splitlines()[0] == "kept"
    assert read_anchors(path.read_text(encoding="utf-8").splitlines()) == anchors

    assert isinstance(build_anchor_sink(None), LogAnchorSink)
    assert isinstance(build_anchor_sink("log"), LogAnchorSink)
    assert isinstance(build_anchor_sink(f"file:{path}"), FileAnchorSink)
    assert isinstance(build_anchor_sink(f"dir:{tmp_path}"), DirectoryAnchorSink)
    for spec in ("file:", "file:  ", "dir:", "dir: ", "s3://bucket/a", "LOG", "syslog"):
        with pytest.raises(ValueError):
            build_anchor_sink(spec)


@pytest.mark.invariant("INV-LED-05", "INV-LED-09")
def test_a_directory_keeps_a_file_a_month_and_drops_whole_months(tmp_path):
    def at(day):
        return datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()

    now = [at("2026-12-31T23:59:59")]
    keep = tmp_path / "not made yet" / "anchors"
    sink = DirectoryAnchorSink(str(keep), clock=lambda: now[0])
    anchors = [LedgerAnchor(f"epoch_{n}", n, "ab" * 32, 10) for n in range(1, 5)]
    for anchor, moment in zip(
        anchors, ("2026-12-01", "2026-12-31T23:59:59", "2027-01-01", "2027-02-28")
    ):
        now[0] = at(moment)
        sink.publish([anchor])
    (keep / "ledger-anchors.log").write_text("an operator's own")

    held = {path.name: read_anchors(path.open()) for path in sink.files()}
    assert held == {
        "ledger-anchors-2026-12.log": anchors[:2],
        "ledger-anchors-2027-01.log": anchors[2:3],
        "ledger-anchors-2027-02.log": anchors[3:],
    }

    # A month goes once all of it lies before the moment, and never in part.
    assert sink.drop_before(int(at("2026-12-31T23:59:59"))) == 0
    assert sink.drop_before(int(at("2027-01-31T23:59:59")), dry_run=True) == 1
    assert len(sink.files()) == 3
    assert sink.drop_before(int(at("2027-02-01"))) == 2
    left = sorted(path.name for path in keep.iterdir())
    assert left == ["ledger-anchors-2027-02.log", "ledger-anchors.log"]


@pytest.mark.invariant("INV-LED-05", "INV-LED-09")
def test_the_verify_command_reports_what_it_finds_and_exits_accordingly(
    db, make, lineage, ledger, session_factory, tmp_path
):
    command = importlib.import_module(
        "src.api.entities_api.daemons.verify_execution_ledger"
    )
    owner, assistant, run, epoch, actor = lineage
    other = _new_epoch(db, make, ledger, owner, assistant)
    events = _append(db, ledger, epoch, 4)
    _append(db, ledger, other, 2)
    sink = ListSink()
    anchor_epoch_heads(db, sink, since=None, now=1_800_000_000)
    collected = tmp_path / "anchors.log"
    collected.write_text(
        "2026-12-12 09:00:00  INFO      Published 2 ledger anchor(s).\n"
        + "".join(
            f"2026-12-12 09:00:01  INFO      {anchor.to_line()}\n"
            for anchor in sink.anchors
        ),
        encoding="utf-8",
    )

    def run_command(*arguments):
        out = io.StringIO()
        status = command.main(list(arguments), out=out, session_factory=session_factory)
        return status, out.getvalue()

    status, text = run_command("--anchors", str(collected))
    assert status == 0, text
    assert "LEDGER CHAINS OK" in text and "PROBLEM" not in text
    assert "EPOCHS CHECKED: 2" in text and "EVENTS CHECKED: 6" in text
    assert "ANCHORS CHECKED: 2" in text

    events[1].details = {"attempt": 99}  # an edit in place
    db.commit()
    status, text = run_command()
    assert status == 1
    assert f"PROBLEM epoch={epoch.id} kind=bad_digest event={events[1].id}" in text
    assert (
        "LEDGER CHAIN PROBLEMS: 1 epoch(s)" in text and "LEDGER CHAINS OK" not in text
    )
    status, text = run_command("--epoch", other.id)  # naming another epoch skips it
    assert status == 0 and "EPOCHS CHECKED: 1" in text

    # An anchor of an epoch that is no longer in the database is a finding too, until the period
    # after which evidence is deleted has passed since its last one (INV-LED-09).
    now = int(time.time())
    kept = tmp_path / "anchors"
    old = LedgerAnchor("epoch_gone", 1, "ef" * 32, now - 366 * 86_400)
    young = LedgerAnchor("epoch_gone", 2, "ef" * 32, now - 364 * 86_400)
    named = ("--anchors", str(kept), "--epoch", "epoch_gone")
    DirectoryAnchorSink(str(kept), clock=lambda: old.anchored_at).publish([old])
    status, text = run_command(*named)
    assert status == 0 and "EPOCHS EXPIRED: 1" in text and "LEDGER CHAINS OK" in text
    DirectoryAnchorSink(str(kept)).publish([young])
    status, text = run_command(*named)
    assert status == 1 and "PROBLEM epoch=epoch_gone kind=epoch_missing event=-" in text
    assert "ANCHORS CHECKED: 2" in text and "EPOCHS EXPIRED: 0" in text
    # Without an anchor nothing says how old it was.
    status, text = run_command("--epoch", "epoch_gone")
    assert status == 1 and "kind=epoch_missing" in text and "EPOCHS EXPIRED: 0" in text

    # A damaged anchor or an unreadable file is not "no anchors": nothing is verified.
    damaged = tmp_path / "damaged.log"
    damaged.write_text('LEDGER_ANCHOR {"v":1}\n', encoding="utf-8")
    empty = tmp_path / "empty"
    empty.mkdir()
    for unreadable in (damaged, tmp_path / "absent.log", empty):
        status, text = run_command("--anchors", str(unreadable))
        assert status == 2 and text.startswith("ERROR") and "CHECKED" not in text


@pytest.mark.invariant("INV-LED-05")
def test_the_anchor_daemon_starts_with_the_api_and_a_failed_cycle_does_not_stop_it(
    code_root, session_factory, db, make, lineage, ledger, monkeypatch, caplog
):
    config = configparser.RawConfigParser()
    config.read_string(
        (code_root / "apps/core/docker/api/supervisord.conf").read_text(
            encoding="utf-8"
        )
    )
    program = config["program:anchor_execution_ledger"]
    assert program["autostart"] == "true" and program["autorestart"] == "true"
    script = program["command"].split()[-1].removeprefix("/app/")
    assert (code_root / "apps/core" / script).is_file()

    daemon = importlib.import_module(
        "src.api.entities_api.daemons.anchor_execution_ledger"
    )
    for variable in (
        "LEDGER_ANCHOR_SINK",
        "LEDGER_ANCHOR_INTERVAL_SECONDS",
        "LEDGER_ANCHOR_LOOKBACK_SECONDS",
        "LEDGER_ANCHOR_OVERLAP_SECONDS",
    ):
        monkeypatch.delenv(variable, raising=False)
    anchorer, interval = daemon.build_anchorer()
    assert interval == 300

    # By default the anchors go to the process's log, one line per epoch.
    owner, assistant, run, epoch, actor = lineage
    events = _append(db, ledger, epoch, 2)
    with caplog.at_level(logging.INFO, logger="execution_ledger.anchor"):
        assert anchorer.run_once(everything=True) == 1
    (record,) = [r for r in caplog.records if r.name == "execution_ledger.anchor"]
    published = parse_anchor_line(record.getMessage())
    assert (published.epoch_id, published.event_count, published.head_digest) == (
        epoch.id,
        2,
        events[-1].record_digest,
    )

    # A mistyped setting stops the daemon instead of silently anchoring nowhere.
    for variable, value in (
        ("LEDGER_ANCHOR_SINK", "s3://bucket/anchors"),
        ("LEDGER_ANCHOR_SINK", "file:"),
        ("LEDGER_ANCHOR_INTERVAL_SECONDS", "0"),
        ("LEDGER_ANCHOR_INTERVAL_SECONDS", "soon"),
        ("LEDGER_ANCHOR_LOOKBACK_SECONDS", "0"),
        ("LEDGER_ANCHOR_OVERLAP_SECONDS", "-1"),
    ):
        monkeypatch.setenv(variable, value)
        with pytest.raises(SystemExit):
            daemon.build_anchorer()
        monkeypatch.delenv(variable)
    monkeypatch.setenv("LEDGER_ANCHOR_OVERLAP_SECONDS", "0")  # no overlap is allowed
    daemon.build_anchorer()

    class Stop(Exception):
        pass

    class Cycles:
        calls = 0

        def run_once(self):
            self.calls += 1
            if self.calls == 1:
                raise OSError("disk full")
            return 2

    sleeps = []

    def stop_after_two(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise Stop

    cycles = Cycles()
    monkeypatch.setattr(daemon.time, "sleep", stop_after_two)
    with pytest.raises(Stop):
        daemon.run_daemon(cycles, 77)
    assert cycles.calls == 2 and sleeps == [77, 77]


@pytest.mark.invariant("INV-LED-06")
@pytest.mark.parametrize(
    "kwargs",
    [
        {"details": {"prompt": "raw text"}},
        {"details": {"tool_name": {"nested": 1}}},
        {"details": {"tool_name": "x" * 129}},
        {"details": {"tool_name": "line\nbreak"}},
        {"evidence_ref": "https://bucket/object?sig=abc"},
        {"evidence_ref": "s3://bucket/object"},
        {"evidence_sha256": "not-a-digest"},
        {"evidence_class": "raw_reasoning"},
        {"event_type": "not a code"},
        {"occurred_at_us": 0},
        {"occurred_at_us": True},
    ],
)
def test_events_carry_only_allow_listed_scalar_evidence(db, lineage, ledger, kwargs):
    _, _, _, epoch, _ = lineage
    arguments = {"epoch_id": epoch.id, "event_type": "tool_called", **kwargs}
    with pytest.raises(LedgerValidationError):
        ledger.append_event(db, **arguments)
    assert db.query(ExecutionEvent).count() == 0


@pytest.mark.invariant("INV-LED-06")
def test_event_evidence_is_normalised_and_retained_by_class(db, lineage, ledger):
    _, _, _, epoch, _ = lineage
    before = int(time.time())
    event = ledger.append_event(
        db,
        epoch_id=epoch.id,
        event_type="artifact_stored",
        evidence_class="tool_output",
        evidence_ref="artifact_0001",
        evidence_sha256="AB" * 32,
    )
    assert event.evidence_sha256 == "ab" * 32
    days = ExecutionLedgerService.RETENTION_DAYS
    assert (days["structured"], days["tool_output"], days["security"]) == (365, 30, 180)
    assert (
        before + 30 * 86_400
        <= event.evidence_expires_at
        <= int(time.time()) + 30 * 86_400
    )


@pytest.mark.invariant("INV-LED-07")
def test_a_delegation_links_a_parent_action_to_a_child_run_under_the_same_root(
    db, make, lineage, ledger
):
    owner, assistant, run, parent_epoch, actor = lineage
    child_run = make.run(owner, make.thread(owner), assistant)
    child_epoch = ledger.reserve_epoch(db, run_id=child_run.id, root_run_id=run.id)
    action = make.action(run)
    unrelated = make.run(owner, make.thread(owner), assistant)
    unrelated_epoch = ledger.reserve_epoch(db, run_id=unrelated.id)
    stranger = make.user()
    foreign_run = make.run(stranger, make.thread(stranger), make.assistant(stranger))
    foreign_epoch = ledger.reserve_epoch(db, run_id=foreign_run.id)

    def link(**overrides):
        arguments = dict(
            parent_epoch_id=parent_epoch.id,
            child_epoch_id=child_epoch.id,
            parent_action_id=action.id,
            initiating_actor_id=actor.id,
        )
        arguments.update(overrides)
        return ledger.link_delegation(db, **arguments)

    for overrides in (
        {"child_epoch_id": parent_epoch.id},  # a run cannot delegate to itself
        {"child_epoch_id": unrelated_epoch.id},  # different root
        {"child_epoch_id": foreign_epoch.id},  # different owner
        {"parent_action_id": make.action(child_run).id},  # action of another run
    ):
        with pytest.raises(LedgerConflict):
            link(**overrides)

    delegation = link()
    assert link().id == delegation.id  # idempotent
    with pytest.raises(LedgerConflict):  # one delegation per child epoch
        link(initiating_actor_id=None)


@pytest.mark.invariant("INV-LED-08")
def test_new_execution_is_fenced_for_an_owner_under_erasure(db, make, lineage, ledger):
    owner, assistant, run, epoch, actor = lineage
    child_run = make.run(owner, make.thread(owner), assistant)
    make.receipt(owner, "pending")

    with pytest.raises(LedgerConflict):
        ledger.reserve_epoch(db, run_id=child_run.id, root_run_id=run.id)
    with pytest.raises(LedgerConflict):
        ledger.reserve_actor(
            db, epoch_id=epoch.id, slot="second", execution_role="agent"
        )
    with pytest.raises(LedgerConflict):
        ledger.activate_actor(db, actor_id=actor.id, assistant_id=assistant.id)
    # Recording what already happened, and finishing it, stays possible.
    ledger.append_event(db, epoch_id=epoch.id, event_type="run_cancelled")
    assert (
        ledger.complete_epoch(db, epoch_id=epoch.id, terminal_status="cancelled").state
        == "cancelled"
    )


# --- Processes ----------------------------------------------------------------------------


@pytest.mark.invariant("PI-05")
@pytest.mark.parametrize(
    "run_status, epoch_status, actor_status, age, expected",
    [
        ("completed", "running", "active", 0, "TERMINAL_LEDGER_REPAIR"),
        ("failed", "failed", "active", 0, "TERMINAL_LEDGER_REPAIR"),
        ("completed", "failed", "retired", 0, "INCONSISTENT"),
        ("in_progress", "completed", "active", 0, "INCONSISTENT"),
        ("in_progress", "running", "retired", 0, "INCONSISTENT"),
        ("action_required", "running", "active", 10**9, "AWAITING_USER"),
        ("in_progress", "running", "active", 7200, "SUSPECT_NONTERMINAL"),
        ("in_progress", "running", "active", 5, "HEALTHY"),
        ("missing", "running", "active", 0, "INCONSISTENT"),
    ],
)
def test_reconciliation_classifies_without_treating_inactivity_as_proof(
    run_status, epoch_status, actor_status, age, expected
):
    kind, _ = classify(run_status, epoch_status, actor_status, None, None, age, 3600)
    assert kind == expected


@pytest.mark.invariant("PI-05")
def test_reconciliation_repairs_only_terminal_runs_and_never_touches_live_ones(
    db, make, session_factory, lineage, ledger
):
    owner, assistant, run, epoch, actor = lineage
    reconciler = ExecutionLifecycleReconciler(session_factory=session_factory)

    # A live run is never changed, however long it has been quiet.
    epoch.last_seen_at = int(time.time()) - 10 * 86_400
    db.commit()
    live = reconciler.reconcile_terminal(actor.id, dry_run=False)
    assert live.kind == "SUSPECT_NONTERMINAL"
    db.expire_all()
    assert (epoch.state, actor.state) == ("running", "active")

    # Once the run is terminal, the ledger catches up to the run's own outcome.
    run.status = type(run.status)("failed")
    db.commit()
    preview = reconciler.reconcile_terminal(actor.id)  # dry run changes nothing
    assert preview.kind == "TERMINAL_LEDGER_REPAIR"
    db.expire_all()
    assert epoch.state == "running"
    repaired = reconciler.reconcile_terminal(actor.id, dry_run=False)
    db.expire_all()
    assert (epoch.state, epoch.terminal_status, actor.state) == (
        "failed",
        "failed",
        "retired",
    )
    assert repaired.kind == "ASSISTANT_DELETION_PENDING"  # deletion is not its job
    assert assistant.deleted_at is None


@pytest.mark.invariant("PI-07")
def test_execution_lineage_is_readable_only_by_its_owner(db, make, lineage, ledger):
    from src.api.entities_api.routers.runs_router import _ledger_owned_root

    owner, assistant, run, _, _ = lineage
    child_run = make.run(owner, make.thread(owner), assistant)
    ledger.reserve_epoch(db, run_id=child_run.id, root_run_id=run.id)
    db.commit()
    stranger = make.user()

    assert _ledger_owned_root(db, run.id, owner.id) == run.id
    assert (
        _ledger_owned_root(db, child_run.id, owner.id) == run.id
    )  # resolves to the root
    assert http_status(_ledger_owned_root, db, run.id, stranger.id) == 404
    assert http_status(_ledger_owned_root, db, child_run.id, stranger.id) == 404
    assert http_status(_ledger_owned_root, db, "run_missing", owner.id) == 404
