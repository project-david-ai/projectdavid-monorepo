"""Execution ledger context: epochs, actors, delegations, events and their reconciliation."""

from __future__ import annotations

import hashlib
import json
import time

import pytest
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy.exc import IntegrityError
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerService,
    LedgerConflict,
    LedgerValidationError,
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
