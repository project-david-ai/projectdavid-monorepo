"""Run execution context: Run aggregate, run admission and the purge retention guard."""

from __future__ import annotations

import importlib
import time

import pytest
from projectdavid_common import ValidationInterface
from projectdavid_orm import Run
from projectdavid_orm.enums import StatusEnum
from src.api.entities_api.services.runs_service import (
    MUTABLE_RUN_FIELDS,
    TERMINAL_RUN_STATUSES,
    RunService,
)

from invariant_support import gap, http_status, outcome, principal

validator = ValidationInterface()

ACTIVE = ["queued", "in_progress", "pending_action", "cancelling", "retrying"]
TERMINAL = ["completed", "failed", "cancelled", "expired"]


def _request(thread, assistant, **overrides):
    now = int(time.time())
    body = dict(
        id="run_client_chosen",
        assistant_id=assistant.id,
        thread_id=thread.id,
        created_at=0,
        expires_at=now + 10,
        instructions="",
    )
    body.update(overrides)
    return validator.RunCreate(**body)


def _runs(db, thread):
    db.expire_all()
    return db.query(Run).filter(Run.thread_id == thread.id).all()


def _stored(db, run_id):
    db.expire_all()
    return db.query(Run).filter(Run.id == run_id).first()


# --- Run aggregate ---------------------------------------------------------------------------


@pytest.mark.invariant("INV-RUN-01")
@pytest.mark.parametrize("status", ACTIVE)
def test_a_thread_has_at_most_one_non_terminal_run(db, make, status):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    make.run(owner, thread, assistant, status=StatusEnum[status].value)

    assert (
        http_status(
            RunService().create_run, _request(thread, assistant), user_id=owner.id
        )
        == 409
    )
    assert len(_runs(db, thread)) == 1


@pytest.mark.invariant("INV-RUN-01")
@pytest.mark.parametrize("status", TERMINAL)
def test_a_finished_run_does_not_block_the_next_one(db, make, status):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    make.run(owner, thread, assistant, status=status)
    created = RunService().create_run(_request(thread, assistant), user_id=owner.id)
    assert created.status == "queued" and len(_runs(db, thread)) == 2
    # ...and the run it admitted now blocks the thread.
    assert (
        http_status(
            RunService().create_run, _request(thread, assistant), user_id=owner.id
        )
        == 409
    )


@pytest.mark.invariant("INV-RUN-02")
def test_run_admission_requires_thread_ownership_and_assistant_access(db, make):
    owner, sharer, stranger = make.user(), make.user(), make.user()
    thread = make.thread(owner)
    own = make.assistant(owner)
    shared = make.assistant(sharer, shared_with=[owner])
    foreign = make.assistant(stranger)
    deleted = make.assistant(owner)
    deleted.deleted_at = int(time.time())
    playground = make.assistant(owner, protected=True)
    db.commit()
    service = RunService()

    def admit(assistant, user=owner, *, protected_key=False, target=thread):
        return http_status(
            service.create_run,
            _request(target, assistant),
            user_id=user.id,
            is_protected_key=protected_key,
        )

    assert admit(own, user=stranger) == 403  # not the thread owner
    # The stranger's own assistant on someone else's thread: only the thread check decides.
    assert admit(foreign, user=stranger) == 403
    assert admit(foreign) == 403  # neither owner nor shared
    assert admit(deleted) == 404
    assert admit(playground) == 404  # protected without the protected key
    stranger_thread = make.thread(stranger)
    assert (
        admit(playground, user=stranger, protected_key=True, target=stranger_thread)
        == 404
    )
    assert _runs(db, thread) == []

    assert admit(shared) is None  # a shared assistant may be used
    db.query(Run).delete()
    db.commit()
    assert admit(playground, protected_key=True) is None


@pytest.mark.invariant("INV-RUN-02")
def test_run_identity_owner_status_and_clock_are_server_assigned(db, make):
    owner, other = make.user(), make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    forged = _request(
        thread,
        assistant,
        id="run_forged",
        user_id=other.id,
        status="completed",
        created_at=1,
        completed_at=2,
    )
    created = RunService().create_run(forged, user_id=owner.id)
    stored = _stored(db, created.id)
    assert created.id != "run_forged" and stored.user_id == owner.id
    assert stored.status == StatusEnum.queued and stored.completed_at is None
    assert stored.created_at > 1 and stored.expires_at > stored.created_at


@pytest.mark.invariant("INV-RUN-03")
def test_the_effective_model_is_resolved_once_and_never_blank(db, make):
    owner = make.user()
    thread = make.thread(owner)
    service = RunService()

    inherited = service.create_run(
        _request(thread, make.assistant(owner, model="  model-a  ")), user_id=owner.id
    )
    assert inherited.model == "model-a"
    db.query(Run).delete()
    db.commit()

    explicit = service.create_run(
        _request(thread, make.assistant(owner, model="model-a"), model="model-b"),
        user_id=owner.id,
    )
    assert explicit.model == "model-b"
    db.query(Run).delete()
    db.commit()

    # An explicit blank override must not fall back to the assistant's model.
    for override in ("", "   "):
        blank = _request(thread, make.assistant(owner, model="model-a"), model=override)
        assert http_status(service.create_run, blank, user_id=owner.id) == 422
    unset = _request(thread, make.assistant(owner, model=""))
    assert http_status(service.create_run, unset, user_id=owner.id) == 422
    assert _runs(db, thread) == []


def _transition(run_id, status):
    return RunService().update_run_status(run_id, status)


@pytest.mark.invariant("INV-RUN-04")
def test_status_and_terminal_timestamps_move_together(db, make):
    owner = make.user()
    run = make.run(
        owner, make.thread(owner), make.assistant(owner), status="in_progress"
    )

    failed = _transition(run.id, "failed")
    assert failed.failed_at and not failed.completed_at and not failed.cancelled_at
    completed = _transition(run.id, "completed")
    assert completed.completed_at and not completed.failed_at
    assert _stored(db, run.id).last_error is None
    resumed = _transition(run.id, "in_progress")  # re-entering an active epoch
    assert not (resumed.completed_at or resumed.failed_at or resumed.cancelled_at)
    expired = _transition(run.id, "expired")
    assert not (expired.completed_at or expired.failed_at or expired.cancelled_at)
    cancelled = _transition(
        make.run(owner, make.thread(owner), make.assistant(owner)).id, "cancelled"
    )
    assert cancelled.cancelled_at and not (
        cancelled.completed_at or cancelled.failed_at
    )
    assert http_status(_transition, run.id, "not-a-status") == 400


@pytest.mark.invariant("INV-RUN-04")
@gap(
    "GAP-13",
    "PATCH /v1/runs/{id}/fields writes terminal timestamps without a status change",
)
def test_a_field_patch_cannot_contradict_the_run_status(db, make):
    owner = make.user()
    run = make.run(
        owner, make.thread(owner), make.assistant(owner), status="in_progress"
    )
    RunService().update_run_fields(
        run.id, user_id=owner.id, completed_at=int(time.time())
    )
    stored = _stored(db, run.id)
    assert (
        stored.completed_at is None or stored.status in TERMINAL_RUN_STATUSES
    ), f"status {stored.status.value} with completed_at {stored.completed_at}"


@pytest.mark.invariant("INV-RUN-05")
@pytest.mark.parametrize("status", TERMINAL)
def test_a_finished_run_cannot_be_cancelled(db, make, status):
    owner = make.user()
    run = make.run(owner, make.thread(owner), make.assistant(owner), status=status)
    assert http_status(RunService().cancel_run, run.id, user_id=owner.id) == 400
    assert _stored(db, run.id).status == StatusEnum(status)


@pytest.mark.invariant("INV-RUN-05")
@pytest.mark.parametrize(
    "target", ["completed", "failed", "in_progress", "queued", "expired"]
)
def test_cancellation_is_irreversible(db, make, target):
    owner = make.user()
    run = make.run(
        owner, make.thread(owner), make.assistant(owner), status="in_progress"
    )
    cancelled = RunService().cancel_run(run.id, user_id=owner.id)
    assert cancelled.status == "cancelled" and cancelled.cancelled_at

    # A stale worker must not revive the run or overwrite it with an outcome.
    assert http_status(_transition, run.id, target) == 409
    assert _stored(db, run.id).status == StatusEnum.cancelled
    assert _transition(run.id, "cancelled").status == "cancelled"  # idempotent


@pytest.mark.invariant("INV-RUN-06")
def test_only_the_owner_reads_patches_or_cancels_a_run(db, make):
    owner, stranger = make.user(), make.user()
    run = make.run(
        owner, make.thread(owner), make.assistant(owner), status="in_progress"
    )
    service = RunService()

    assert http_status(service.retrieve_run, run.id, user_id=stranger.id) == 403
    assert http_status(service.cancel_run, run.id, user_id=stranger.id) == 403
    assert (
        http_status(
            service.update_run_fields, run.id, user_id=stranger.id, last_error="x"
        )
        == 403
    )
    assert (
        http_status(service.update_run, run.id, {"k": "v"}, user_id=stranger.id) == 403
    )
    assert http_status(service.retrieve_run, "run_missing", user_id=owner.id) == 404
    stored = _stored(db, run.id)
    assert stored.status == StatusEnum.in_progress and stored.last_error is None
    assert (stored.meta_data or {}) == {}
    assert service.retrieve_run(run.id, user_id=owner.id).id == run.id


@pytest.mark.invariant("INV-RUN-06")
def test_only_lifecycle_fields_are_writable_and_usage_is_read_only(db, make):
    owner, other = make.user(), make.user()
    run = make.run(
        owner, make.thread(owner), make.assistant(owner), status="in_progress"
    )
    service = RunService()

    assert (
        http_status(service.update_run_fields, run.id, user_id=owner.id, usage={"t": 1})
        == 422
    )
    service.update_run_fields(
        run.id,
        user_id=owner.id,
        user_id_=other.id,
        status="completed",
        model="other-model",
        assistant_id="asst_other",
        thread_id="thread_other",
        current_turn=2,
        meta_data={"k": "v"},
    )
    stored = _stored(db, run.id)
    assert stored.status == StatusEnum.in_progress and stored.user_id == owner.id
    assert stored.model == "model-x" and stored.thread_id == run.thread_id
    assert stored.current_turn == 2 and stored.meta_data == {"k": "v"}
    assert "usage" not in MUTABLE_RUN_FIELDS and "status" not in MUTABLE_RUN_FIELDS


@pytest.mark.invariant("INV-RUN-07")
def test_only_an_administrator_sets_a_run_status_through_the_api(db, make):
    from src.api.entities_api.routers.runs_router import update_run_status

    owner, admin = make.user(), make.user(is_admin=True)
    run = make.run(
        owner, make.thread(owner), make.assistant(owner), status="in_progress"
    )
    body = validator.RunStatusUpdate(status="completed")

    assert (
        http_status(
            update_run_status, run.id, body, db=db, auth_key=principal(owner.id)
        )
        == 403
    )
    assert _stored(db, run.id).status == StatusEnum.in_progress
    status, updated = outcome(
        update_run_status, run.id, body, db=db, auth_key=principal(admin.id)
    )
    assert status is None and updated.status == "completed"


# --- Process: run admission ------------------------------------------------------------------


@pytest.mark.invariant("PI-01")
def test_admission_is_fenced_by_account_quarantine_before_anything_else(db, make):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    running = make.run(owner, thread, assistant, status="in_progress")
    make.receipt(owner, "pending")
    service = RunService()

    # Quarantine answers first, even where the thread would also refuse (409 busy).
    assert (
        http_status(service.create_run, _request(thread, assistant), user_id=owner.id)
        == 409
    )
    other_thread = make.thread(owner)
    assert (
        http_status(
            service.create_run, _request(other_thread, assistant), user_id=owner.id
        )
        == 409
    )
    assert _runs(db, other_thread) == []

    # Non-terminal transitions are new work and are fenced; terminal reconciliation is not.
    assert http_status(_transition, running.id, "queued") == 409
    assert _transition(running.id, "failed").status == "failed"


# --- Process: purge retention guard ----------------------------------------------------------


def _purge_module():
    return importlib.import_module("entities_api.daemons.purge_expired_runs")


@pytest.mark.invariant("PI-12")
def test_purge_never_deletes_a_run_with_lineage_evidence_holds_or_delegations(db, make):
    from src.api.entities_api.services.execution_ledger_service import (
        ExecutionLedgerService,
    )

    ledger = ExecutionLedgerService()
    owner = make.user()
    assistant = make.assistant(owner)

    def expired_run():
        return make.run(owner, make.thread(owner), assistant, status="expired")

    # Each guarded run below is protected by exactly one guard clause.
    plain = expired_run()  # no lineage: the only run the purge may delete
    root = expired_run()  # referenced only as the root of another run's epoch
    delegated = expired_run()  # has its own (delegated) epoch, root elsewhere
    held = expired_run()  # under an evidence retention hold only
    active = make.run(owner, make.thread(owner), assistant, status="in_progress")
    ledger.reserve_epoch(db, run_id=delegated.id, root_run_id=root.id)
    ledger.create_retention_hold(
        db,
        root_run_id=held.id,
        case_reference="case-1",
        reason_code="legal_hold",
        authorised_by="admin_1",
    )
    # A full delegation lineage: parent epoch, an event, an Action and a child epoch.
    parent, child = expired_run(), expired_run()
    parent_epoch = ledger.reserve_epoch(db, run_id=parent.id)
    child_epoch = ledger.reserve_epoch(db, run_id=child.id, root_run_id=parent.id)
    ledger.append_event(db, epoch_id=parent_epoch.id, event_type="run_started")
    ledger.link_delegation(
        db,
        parent_epoch_id=parent_epoch.id,
        child_epoch_id=child_epoch.id,
        parent_action_id=make.action(parent).id,
    )
    db.commit()
    guarded = {run.id for run in (root, delegated, held, parent, child, active)}
    purgeable = plain.id

    # The guarded runs must not abort the batch: the eligible run is still purged.
    deleted = _purge_module()._batch_delete_runs(
        db, "status = 'expired'", {}, "expired"
    )

    survivors = {run_id for (run_id,) in db.query(Run.id).all()}
    assert deleted == 1 and purgeable not in survivors
    assert guarded <= survivors
