"""Run execution context: Run aggregate, run admission and the purge retention guard."""

from __future__ import annotations

import importlib
import time
from types import SimpleNamespace

import pytest
from projectdavid_common import ValidationInterface
from projectdavid_orm import Run
from projectdavid_orm.enums import StatusEnum
from src.api.entities_api.services.runs_service import MUTABLE_RUN_FIELDS, RunService

from invariant_support import answer, http_status, outcome, principal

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


def _admit_ids(thread_id, assistant_id, user):
    """Ask to start a run on the thread and assistant ids as the user."""
    request = _request(SimpleNamespace(id=thread_id), SimpleNamespace(id=assistant_id))
    return RunService().create_run(request, user_id=user.id)


def _runs(db, thread):
    db.expire_all()
    return db.query(Run).filter(Run.thread_id == thread.id).all()


def _stored(db, run_id):
    db.expire_all()
    return db.query(Run).filter(Run.id == run_id).first()


def _transition(run_id, status):
    return RunService().update_run_status(run_id, status)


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


@pytest.mark.invariant("INV-RUN-01")
@pytest.mark.parametrize("finished", ["completed", "failed", "expired"])
@pytest.mark.parametrize("sibling", ACTIVE)
def test_a_finished_run_cannot_resume_beside_an_active_run(db, make, finished, sibling):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    done = make.run(owner, thread, assistant, status=finished)
    make.run(owner, thread, assistant, status=StatusEnum[sibling].value)

    # Every way back into an active status is refused like a second admission, and changes nothing.
    for target in ACTIVE:
        assert http_status(_transition, done.id, StatusEnum[target].value) == 409
        assert _stored(db, done.id).status == StatusEnum(finished)


@pytest.mark.invariant("INV-RUN-01")
@pytest.mark.parametrize("sibling", TERMINAL)
def test_a_finished_run_resumes_once_no_other_run_of_its_thread_is_active(
    db, make, sibling
):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    done = make.run(owner, thread, assistant, status="completed")
    make.run(owner, thread, assistant, status=sibling)
    # An active run of another thread does not hold this one back.
    make.run(owner, make.thread(owner), assistant, status="in_progress")

    assert _transition(done.id, "in_progress").status == "in_progress"
    # ...and the run that resumed now holds the thread against the next one.
    later = make.run(owner, thread, assistant, status="failed")
    assert http_status(_transition, later.id, "queued") == 409
    assert _stored(db, later.id).status == StatusEnum.failed


@pytest.mark.invariant("INV-RUN-02", "INV-IAM-08")
def test_run_admission_requires_thread_ownership_and_assistant_access(db, make):
    owner, sharer, stranger, reader = make.user(), make.user(), make.user(), make.user()
    thread = make.thread(owner, participants=[reader])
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

    assert (
        admit(own, user=stranger) == 404
    )  # not the thread owner, and not told it exists
    # The stranger's own assistant on someone else's thread: only the thread check decides.
    assert admit(foreign, user=stranger) == 404
    assert admit(foreign) == 404  # neither owner nor shared: no such assistant for them
    # A participant can see the thread, so they are told the truth: it is not theirs to run on.
    assert admit(own, user=reader) == 403
    assert admit(deleted) == 404
    assert admit(playground) == 404  # protected without the protected key
    stranger_thread = make.thread(stranger)
    assert (
        admit(playground, user=stranger, protected_key=True, target=stranger_thread)
        == 404
    )
    assert _runs(db, thread) == []

    # What a stranger is told about another tenant's thread, or assistant, is what a missing one
    # is told, word for word (GAP-10).
    no_thread = answer(
        _admit_ids, "thread_missing", own.id, stranger, asked=("thread_missing",)
    )
    assert no_thread == (404, "Thread not found")
    assert (
        answer(_admit_ids, thread.id, own.id, stranger, asked=(thread.id,)) == no_thread
    )
    no_assistant = answer(
        _admit_ids,
        stranger_thread.id,
        "asst_missing",
        stranger,
        asked=("asst_missing",),
    )
    assert no_assistant == (404, "Assistant not found")
    assert (
        answer(_admit_ids, stranger_thread.id, own.id, stranger, asked=(own.id,))
        == no_assistant
    )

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
        expires_at=2,
        completed_at=2,
    )
    created = RunService().create_run(forged, user_id=owner.id)
    stored = _stored(db, created.id)
    assert created.id != "run_forged" and stored.user_id == owner.id
    assert stored.status == StatusEnum.queued and stored.completed_at is None
    # The deadline is the server's too: one hour after its own clock, whatever was asked.
    assert stored.created_at > 1
    assert (
        3600 <= stored.expires_at - stored.created_at <= 3605
    )  # two reads of the clock


@pytest.mark.invariant("INV-RUN-02")
def test_the_create_route_hands_the_key_kind_to_admission(db, make):
    from src.api.entities_api.routers.runs_router import create_run

    owner, stranger = make.user(), make.user()
    thread, playground = make.thread(owner), make.assistant(owner, protected=True)
    ordinary, service_key = principal(owner.id), principal(owner.id, protected=True)

    # A protected (Playground) assistant answers only to its owner's protected key, so the
    # route must say which kind of key it got; another user's key never admits a run here.
    assert (
        http_status(create_run, _request(thread, playground), auth_key=ordinary) == 404
    )
    stranger_key = principal(stranger.id)
    assert (
        http_status(
            create_run, _request(thread, make.assistant(owner)), auth_key=stranger_key
        )
        == 404
    )
    assert _runs(db, thread) == []

    status, created = outcome(
        create_run, _request(thread, playground), auth_key=service_key
    )
    assert status is None and created.status == "queued" and created.user_id == owner.id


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


# The terminal time each status stamps; no other status stamps one.
TERMINAL_TIME = {
    "completed": "completed_at",
    "failed": "failed_at",
    "cancelled": "cancelled_at",
}
# The run's deadline: a status change never moves it (it is not the time of an expiry).
DEADLINE = 1_900_000_000
# A cancelled run answers 409 to every other status (INV-RUN-05), so only the repeat remains.
STATUS_CHANGES = [
    (before, after)
    for before in (
        "queued",
        "in_progress",
        "completed",
        "failed",
        "cancelled",
        "expired",
    )
    for after in (
        "queued",
        "in_progress",
        "pending_action",
        "retrying",
        "completed",
        "failed",
        "cancelled",
        "expired",
    )
    if before != "cancelled" or after == "cancelled"
]


@pytest.mark.invariant("INV-RUN-04")
@pytest.mark.parametrize(
    "before, after", STATUS_CHANGES, ids=[f"{b}-to-{a}" for b, a in STATUS_CHANGES]
)
def test_a_status_change_leaves_exactly_the_terminal_time_of_its_status(
    db, make, before, after
):
    owner = make.user()
    run = make.run(owner, make.thread(owner), make.assistant(owner), status=before)
    run.last_error, run.incomplete_details = "boom", "cut short"
    run.expires_at = DEADLINE
    if before in TERMINAL_TIME:
        setattr(run, TERMINAL_TIME[before], 1_000)
    db.commit()
    started = int(time.time())

    _transition(run.id, StatusEnum[after].value)

    stored = _stored(db, run.id)
    stamped = {name for name in TERMINAL_TIME.values() if getattr(stored, name)}
    assert stamped == ({TERMINAL_TIME[after]} if after in TERMINAL_TIME else set())
    if after in TERMINAL_TIME:
        # Writing the status a run already has leaves its time as it was; a new one stamps now.
        written = getattr(stored, TERMINAL_TIME[after])
        assert written == 1_000 if before == after else written >= started
    assert stored.expires_at == DEADLINE
    # A run that fails keeps the failure text the engine wrote just before, and so does a change
    # between two active statuses; one that completes, is cancelled or expires, or that leaves a
    # terminal status, carries no text of the outcome it replaces.
    keeps_text = after == "failed" or (before not in TERMINAL and after not in TERMINAL)
    assert (stored.last_error, stored.incomplete_details) == (
        ("boom", "cut short") if keeps_text else (None, None)
    )


@pytest.mark.invariant("INV-RUN-04")
@pytest.mark.parametrize("field", ["completed_at", "failed_at"])
def test_a_field_patch_cannot_contradict_the_run_status(db, make, field):
    owner = make.user()
    run = make.run(
        owner, make.thread(owner), make.assistant(owner), status="in_progress"
    )
    service = RunService()

    # Only a status transition writes a terminal timestamp; a patch that carries one is
    # refused whole, so the lifecycle field next to it is not stored either.
    assert (
        http_status(
            service.update_run_fields,
            run.id,
            user_id=owner.id,
            **{field: 1_700_000_000},
        )
        == 422
    )
    assert (
        http_status(
            service.update_run_fields,
            run.id,
            user_id=owner.id,
            last_error="boom",
            **{field: 1_700_000_000},
        )
        == 422
    )
    stored = _stored(db, run.id)
    assert getattr(stored, field) is None and stored.last_error is None
    assert stored.status == StatusEnum.in_progress
    assert not {"completed_at", "failed_at"} & MUTABLE_RUN_FIELDS

    # The transition still writes the clock together with the status.
    finished = _transition(run.id, "completed" if field == "completed_at" else "failed")
    assert getattr(finished, field) is not None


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


@pytest.mark.invariant("INV-RUN-06", "INV-IAM-08")
def test_only_the_owner_reads_patches_or_cancels_a_run(db, make):
    owner, reader, stranger = make.user(), make.user(), make.user()
    thread = make.thread(owner, participants=[reader])
    run = make.run(owner, thread, make.assistant(owner), status="in_progress")
    service = RunService()

    calls = {
        "read": lambda target, user: service.retrieve_run(target, user_id=user.id),
        "cancel": lambda target, user: service.cancel_run(target, user_id=user.id),
        "patch": lambda target, user: service.update_run_fields(
            target, user_id=user.id, last_error="x"
        ),
        # A patch without a writable key still answers with the run, so it is a read too.
        "patch without a writable key": lambda target, user: service.update_run_fields(
            target, user_id=user.id, model="x"
        ),
        "metadata": lambda target, user: service.update_run(
            target, {"k": "v"}, user_id=user.id
        ),
    }
    for name, call in calls.items():
        # A run is never shared, so a participant of its thread is as foreign to it as a
        # stranger: both are told exactly what a missing run is told, in the same words, so no
        # call confirms that another tenant's run exists (GAP-10).
        missing = answer(call, "run_missing", stranger, asked=("run_missing",))
        assert missing == (404, "Run not found"), name
        for outsider in (stranger, reader):
            assert answer(call, run.id, outsider, asked=(run.id,)) == missing, name
    assert http_status(service.retrieve_run, "run_missing", user_id=owner.id) == 404
    stored = _stored(db, run.id)
    assert stored.status == StatusEnum.in_progress and stored.last_error is None
    assert (stored.meta_data or {}) == {}
    assert service.retrieve_run(run.id, user_id=owner.id).id == run.id


@pytest.mark.invariant("INV-RUN-06", "INV-IAM-08")
def test_every_run_route_acts_for_the_caller_it_authenticated(db, make):
    # The service refuses a stranger only when the route hands it the caller's id (the engine's
    # own calls leave it out), so each route is proved, not only the service behind it.
    # The package re-exports the router object under this name, so import the module itself.
    routes = importlib.import_module("src.api.entities_api.routers.runs_router")

    owner, stranger = make.user(), make.user()
    run = make.run(
        owner, make.thread(owner), make.assistant(owner), status="in_progress"
    )
    mine, theirs = principal(owner.id), principal(stranger.id)

    def calls(key, run_id):
        # Cancelling comes last: it ends the run the other calls read and patch.
        return {
            "read": lambda: routes.retrieve_run(run_id, auth_key=key),
            "patch": lambda: routes.update_run_fields(
                run_id, {"last_error": "x"}, auth_key=key
            ),
            "patch without a writable key": lambda: routes.update_run_fields(
                run_id, {"model": "x"}, auth_key=key
            ),
            "metadata": lambda: routes.update_run_metadata(
                run_id, {"k": "v"}, auth_key=key
            ),
            "event stream": lambda: routes.stream_run_events(
                None, run_id, auth_key=key
            ),
            "cancel": lambda: routes.cancel_run(run_id, auth_key=key),
        }

    # Another tenant's run is refused exactly as a missing one is: the same status, and the
    # same words, on every route (GAP-10).
    refused = {
        name: answer(call, asked=(run.id,))
        for name, call in calls(theirs, run.id).items()
    }
    unknown = {
        name: answer(call, asked=("run_missing",))
        for name, call in calls(theirs, "run_missing").items()
    }
    assert refused == unknown
    assert {status for status, _ in refused.values()} == {404}
    stored = _stored(db, run.id)
    assert stored.status == StatusEnum.in_progress and stored.last_error is None
    assert (stored.meta_data or {}) == {}

    served = {name: http_status(call) for name, call in calls(mine, run.id).items()}
    assert served == {name: None for name in served}
    assert _stored(db, run.id).status == StatusEnum.cancelled


@pytest.mark.invariant("INV-RUN-06")
def test_a_run_list_holds_only_the_callers_own_runs(db, make):
    owner, sharer = make.user(), make.user()
    assistant = make.assistant(owner, shared_with=[sharer])
    first, second, third = make.thread(owner), make.thread(owner), make.thread(sharer)
    done = make.run(owner, first, assistant, status="completed")
    live = make.run(owner, second, assistant, status="in_progress")
    mine = make.run(sharer, third, assistant, status="queued")
    service = RunService()

    def listed(page):
        runs, _has_more = page
        return {run.id for run in runs}

    assert listed(service.list_runs(user_id=owner.id)) == {done.id, live.id}
    assert listed(service.list_runs(user_id=sharer.id)) == {mine.id}
    # A thread or status filter narrows the caller's own runs and never reaches another's.
    assert listed(service.list_runs(user_id=owner.id, thread_id=first.id)) == {done.id}
    assert listed(service.list_runs(user_id=sharer.id, thread_id=first.id)) == set()
    assert listed(
        service.list_runs(user_id=owner.id, status_filter=StatusEnum.in_progress)
    ) == {live.id}
    assert (
        listed(service.list_runs(user_id=sharer.id, status_filter=StatusEnum.completed))
        == set()
    )
    # An assistant shared with a user shows that user neither the owner's runs nor the reverse.
    by_assistant = service.list_runs_by_assistant_id
    assert listed(by_assistant(assistant.id, user_id=owner.id)) == {done.id, live.id}
    assert listed(by_assistant(assistant.id, user_id=sharer.id)) == {mine.id}
    # A cursor taken from another user's run is as unknown as a made-up one.
    assert (
        http_status(by_assistant, assistant.id, user_id=sharer.id, after=done.id) == 422
    )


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
        last_error="boom",
        meta_data={"k": "v"},
    )
    stored = _stored(db, run.id)
    assert stored.status == StatusEnum.in_progress and stored.user_id == owner.id
    assert stored.model == "model-x" and stored.thread_id == run.thread_id
    assert stored.last_error == "boom" and stored.meta_data == {"k": "v"}
    # The counter the engine keeps its limit against is not a field a client writes (INV-AUT-14).
    assert (
        http_status(service.update_run_fields, run.id, user_id=owner.id, current_turn=2)
        == 422
    )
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
    # The fence also answers before the thread checks do: another user's thread would answer 404
    # like a missing one, so only the order of the checks decides which of them is heard.
    foreign = make.thread(make.user())
    missing = SimpleNamespace(id="thread_missing")
    for target in (foreign, missing):
        assert (
            http_status(
                service.create_run, _request(target, assistant), user_id=owner.id
            )
            == 409
        )

    # Non-terminal transitions are new work and are fenced; terminal reconciliation is not.
    assert http_status(_transition, running.id, "queued") == 409
    assert _transition(running.id, "failed").status == "failed"


# --- Process: purge retention guard ----------------------------------------------------------


def _purge_module():
    return importlib.import_module("src.api.entities_api.daemons.purge_expired_runs")


@pytest.mark.invariant("PI-12")
def test_purge_never_deletes_a_run_with_lineage_evidence_holds_or_delegations(db, make):
    from projectdavid_orm.projectdavid_orm.execution_ledger import (
        ExecutionEvent,
        RunDelegation,
    )
    from src.api.entities_api.services.execution_ledger_service import (
        ExecutionLedgerService,
    )

    ledger = ExecutionLedgerService()
    owner = make.user()
    assistant = make.assistant(owner)

    def expired_run():
        return make.run(owner, make.thread(owner), assistant, status="expired")

    # The five runs from `root` to `delegating` are each protected by exactly one guard clause
    # of the purge; `active` is kept by the pass's own status condition.
    plain = expired_run()  # no lineage: the only run the purge may delete
    root = expired_run()  # referenced only as the root of another run's epoch
    delegated = expired_run()  # has its own (delegated) epoch, root elsewhere
    held = expired_run()  # under an evidence retention hold only
    witness = (
        expired_run()
    )  # owns no epoch, only originates an event of another's epoch
    delegating = expired_run()  # owns no epoch, only the parent action of a delegation
    active = make.run(owner, make.thread(owner), assistant, status="in_progress")
    ledger.reserve_epoch(db, run_id=delegated.id, root_run_id=root.id)
    # The two rows below are ones the ledger service never writes (an event takes its origin
    # from its epoch, and a delegation's parent action belongs to the parent epoch's run),
    # so each guard is proved on its own against rows put in by hand.
    carrier, parent_two, child_two = expired_run(), expired_run(), expired_run()
    carrier_epoch = ledger.reserve_epoch(db, run_id=carrier.id)
    parent_two_epoch = ledger.reserve_epoch(db, run_id=parent_two.id)
    child_two_epoch = ledger.reserve_epoch(
        db, run_id=child_two.id, root_run_id=parent_two.id
    )
    db.add(
        ExecutionEvent(
            epoch_id=carrier_epoch.id,
            origin_run_id=witness.id,
            event_type="run_started",
            occurred_at_us=1,
        )
    )
    db.add(
        RunDelegation(
            id="deleg_by_hand",
            parent_epoch_id=parent_two_epoch.id,
            child_epoch_id=child_two_epoch.id,
            parent_action_id=make.action(delegating).id,
        )
    )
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
    guarded = {
        run.id
        for run in (
            root,
            delegated,
            held,
            witness,
            delegating,
            carrier,
            parent_two,
            child_two,
            parent,
            child,
            active,
        )
    }
    purgeable = plain.id

    # The guarded runs must not abort the batch: the eligible run is still purged.
    deleted = _purge_module()._batch_delete_runs(
        db, "status = 'expired'", {}, "expired"
    )

    survivors = {run_id for (run_id,) in db.query(Run.id).all()}
    assert deleted == 1 and purgeable not in survivors
    assert guarded <= survivors
