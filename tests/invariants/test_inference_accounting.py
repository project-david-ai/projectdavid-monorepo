"""Inference accounting context: the usage attempt ledger and its summaries."""

from __future__ import annotations

import asyncio
import dataclasses

import pytest
from projectdavid_orm.projectdavid_orm.inference_usage import InferenceUsageAttempt
from sqlalchemy.exc import IntegrityError
from src.api.entities_api.services.inference_usage_query_service import (
    summarize_run_usage,
)
from src.api.entities_api.services.inference_usage_service import (
    AttemptOutcome,
    AttemptReservation,
    InferenceUsageService,
    UsageConflict,
    UsageNotFound,
    UsageValidationError,
)

MEASURED = AttemptOutcome(
    transport_status="completed",
    authority="provider_reported",
    provider_response_id="resp_1",
    usage_is_final=True,
    input_tokens=30,
    output_tokens=12,
    total_tokens=42,
    cached_input_tokens=10,
    reasoning_output_tokens=2,
)


@pytest.fixture
def usage():
    return InferenceUsageService()


def _reservation(owner, attempt_id="attempt_1", **lineage):
    return AttemptReservation(
        attempt_id=attempt_id,
        owner_user_id=owner.id,
        provider="openai",
        requested_model="model-x",
        upstream_model="model-x-2026",
        **lineage,
    )


def _stateful(owner, run, attempt_id="attempt_1"):
    return _reservation(
        owner,
        attempt_id,
        run_id=run.id,
        thread_id=run.thread_id,
        requested_assistant_id=run.assistant_id,
    )


@pytest.mark.invariant("INV-INF-01")
@pytest.mark.parametrize(
    "change",
    [
        {"transport_status": "streaming"},
        {"authority": "guessed"},
        {"authority": "unavailable", "usage_is_final": None},
        {
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
            "cached_input_tokens": None,
            "reasoning_output_tokens": None,
        },
        {"authority": "estimated"},
        {"estimator": "tiktoken-1"},
        {"conflicting_response_ids": True},
        {"total_tokens": 43},
        {"output_tokens": None, "total_tokens": 20},
        {"cached_input_tokens": 31},
        {"reasoning_output_tokens": 13},
        {"input_tokens": -1},
        {"input_tokens": True},
        {"provider_response_id": "https://provider/resp?id=1"},
        {"invalid_usage_frames": None},
    ],
)
def test_usage_evidence_is_never_self_contradictory(db, make, usage, change):
    owner = make.user()
    usage.reserve_attempt(db, identity=_reservation(owner))
    usage.claim_attempt(db, owner_user_id=owner.id, attempt_id="attempt_1")
    with pytest.raises(UsageValidationError):
        usage.finalize_attempt(
            db,
            owner_user_id=owner.id,
            attempt_id="attempt_1",
            outcome=dataclasses.replace(MEASURED, **change),
        )
    row = usage.get_attempt(db, owner_user_id=owner.id, attempt_id="attempt_1")
    assert row.transport_status == "streaming" and row.input_tokens is None


@pytest.mark.invariant("INV-INF-01")
@pytest.mark.parametrize(
    "values",
    [
        {
            "authority": "unavailable",
            "input_tokens": 5,
        },  # unknown is NULL, never a count
        {
            "authority": "provider_reported",
            "input_tokens": 3,
            "output_tokens": 4,
            "total_tokens": 8,
        },
        {"authority": "provider_reported", "input_tokens": 3, "cached_input_tokens": 4},
        {"authority": "estimated", "input_tokens": 3},  # estimates name their estimator
        {"authority": "unavailable", "usage_is_final": True},
        {"transport_status": "completed"},  # terminal without a finish time
    ],
)
def test_the_database_refuses_inconsistent_usage_rows(db, make, values):
    owner = make.user()
    row = dict(
        attempt_id="attempt_raw",
        owner_user_id=owner.id,
        provider="openai",
        requested_model="m",
        transport_status="pending",
        authority="unavailable",
        created_at_us=1,
    )
    row.update(values)
    db.add(InferenceUsageAttempt(**row))
    with pytest.raises(IntegrityError):
        db.flush()


@pytest.mark.invariant("INV-INF-02", "INV-ARC-03")
def test_an_attempt_belongs_to_its_owner_and_its_identity_is_immutable(db, make, usage):
    owner, other = make.user(), make.user()
    first = usage.reserve_attempt(db, identity=_reservation(owner))
    assert first.transport_status == "pending" and first.authority == "unavailable"
    assert (
        usage.reserve_attempt(db, identity=_reservation(owner)) is first
    )  # exact replay
    with pytest.raises(UsageConflict):
        usage.reserve_attempt(
            db,
            identity=dataclasses.replace(_reservation(owner), upstream_model="other"),
        )
    db.commit()

    with pytest.raises(UsageConflict) as collision:  # same id, another owner
        usage.reserve_attempt(db, identity=_reservation(other))
    db.rollback()
    assert owner.id not in str(collision.value)
    # A fixed message: no raw database error, statement or parameters.
    assert str(collision.value) == "Attempt reservation conflicts with ledger"
    with pytest.raises(UsageNotFound):
        usage.get_attempt(db, owner_user_id=other.id, attempt_id="attempt_1")
    with pytest.raises(UsageNotFound):
        usage.claim_attempt(db, owner_user_id=other.id, attempt_id="attempt_1")


@pytest.mark.invariant("INV-INF-02")
def test_attempt_lineage_is_verified_against_live_owned_rows(db, make, usage):
    owner, other = make.user(), make.user()
    run = make.run(owner, make.thread(owner), make.assistant(owner))
    foreign = make.run(other, make.thread(other), make.assistant(other))

    with pytest.raises(UsageConflict):  # another tenant's run
        usage.reserve_attempt(db, identity=_stateful(owner, foreign))
    with pytest.raises(UsageConflict):  # lineage that does not match the run
        usage.reserve_attempt(
            db,
            identity=dataclasses.replace(
                _stateful(owner, run), thread_id="thread_other"
            ),
        )
    with pytest.raises(UsageValidationError):  # stateless attempts carry no lineage
        usage.reserve_attempt(db, identity=_reservation(owner, thread_id=run.thread_id))
    with pytest.raises(UsageValidationError):  # an actor needs verified epoch lineage
        usage.reserve_attempt(
            db,
            identity=dataclasses.replace(
                _stateful(owner, run), execution_actor_id="actor_1"
            ),
        )
    with pytest.raises(UsageValidationError):
        usage.reserve_attempt(
            db, identity=dataclasses.replace(_reservation(owner), provider="Open AI")
        )
    assert db.query(InferenceUsageAttempt).count() == 0
    assert usage.reserve_attempt(db, identity=_stateful(owner, run)).run_id == run.id


@pytest.mark.invariant("INV-INF-02")
def test_a_root_runs_call_is_verified_under_the_live_root_actor_it_is_bound_to(
    db, make, usage
):
    """An Agent Mode Run executes under an attempt of its own. A call of the Run is verified
    under the live root actor of that attempt that its accounting is bound to, the harness's
    (or a supervisor that a role activated): unbound, bound to another actor of the attempt,
    to another Run's attempt or to a retired actor, it is refused before any provider is
    called (GAP-54)."""
    from src.api.entities_api.harness.session import open_session
    from src.api.entities_api.services.execution_ledger_service import (
        ExecutionLedgerService,
    )

    owner = make.user()

    def agent_run():
        thread, assistant = make.thread(owner), make.assistant(owner)
        return make.run(owner, thread, assistant, agent_mode="autonomous")

    run, other = agent_run(), agent_run()
    mine = asyncio.run(open_session(run.id, budget=10)).session
    theirs = asyncio.run(open_session(other.id, budget=10)).session
    ledger = ExecutionLedgerService()
    reviewer = ledger.reserve_actor(
        db,
        epoch_id=mine.epoch_id,
        slot="reviewer",
        execution_role="code_reviewer",
        ephemeral=True,
    )
    ledger.activate_actor(
        db, actor_id=reviewer.id, assistant_id=run.assistant_id, model=None
    )
    db.commit()

    def call(epoch_id=None, actor_id=None):
        return dataclasses.replace(
            _stateful(owner, run),
            provider="bedrock",
            requested_model="bedrock/qwen.qwen3-coder-next",
            upstream_model="qwen.qwen3-coder-next",
            root_run_id=run.id if epoch_id else None,
            execution_epoch_id=epoch_id,
            execution_actor_id=actor_id,
            effective_assistant_id=run.assistant_id if epoch_id else None,
        )

    def verdict(identity):
        try:
            usage.resolve_execution_lineage(db, identity=identity)
        except UsageConflict:
            return "refused"
        finally:
            db.rollback()
        return "accepted"

    assert verdict(call(mine.epoch_id, mine.actor_id)) == "accepted"
    assert verdict(call()) == "refused"
    assert verdict(call(mine.epoch_id, reviewer.id)) == "refused"
    assert verdict(call(theirs.epoch_id, theirs.actor_id)) == "refused"
    assert verdict(call(mine.epoch_id, theirs.actor_id)) == "refused"
    ledger.retire_actor(db, actor_id=mine.actor_id)
    db.commit()
    assert verdict(call(mine.epoch_id, mine.actor_id)) == "refused"


@pytest.mark.invariant("INV-INF-03")
def test_run_usage_is_summarised_only_from_the_owners_attempt_ledger(db, make, usage):
    owner, other = make.user(), make.user()
    run = make.run(owner, make.thread(owner), make.assistant(owner))
    usage.reserve_attempt(db, identity=_stateful(owner, run))
    usage.claim_attempt(db, owner_user_id=owner.id, attempt_id="attempt_1")
    usage.finalize_attempt(
        db, owner_user_id=owner.id, attempt_id="attempt_1", outcome=MEASURED
    )
    # Rows that must never count: another owner's, and one with conflicting response ids.
    for attempt_id, owner_id, conflicting in (
        ("attempt_foreign", other.id, False),
        ("attempt_conflicted", owner.id, True),
    ):
        db.add(
            InferenceUsageAttempt(
                attempt_id=attempt_id,
                owner_user_id=owner_id,
                provider="openai",
                requested_model="m",
                run_id=run.id,
                transport_status="completed",
                authority="provider_reported",
                input_tokens=1000,
                created_at_us=1,
                finished_at_us=2,
                conflicting_response_ids=conflicting,
            )
        )
    db.commit()

    summary = summarize_run_usage(db, owner_user_id=owner.id, run_id=run.id)
    assert summary["attempt_count"] == 2 and summary["unavailable_attempts"] == 1
    assert summary["input_tokens"] == 30 and summary["total_tokens"] == 42
    assert (
        summary["provider_reported"]["coverage"]["input_tokens"]["final_attempts"] == 1
    )
    assert summary["estimated"]["attempt_count"] == 0
    with pytest.raises(UsageNotFound):
        summarize_run_usage(db, owner_user_id=other.id, run_id=run.id)
    db.expire_all()
    assert run.usage is None  # a summary never writes the Run


@pytest.mark.invariant("PI-03")
def test_an_attempt_is_dispatched_once_and_observed_once(db, make, usage):
    owner = make.user()
    usage.reserve_attempt(db, identity=_reservation(owner))
    usage.reserve_attempt(db, identity=_reservation(owner, "attempt_2"))

    with pytest.raises(UsageConflict):  # observation without a claimed dispatch
        usage.finalize_attempt(
            db, owner_user_id=owner.id, attempt_id="attempt_2", outcome=MEASURED
        )
    assert (
        usage.claim_attempt(db, owner_user_id=owner.id, attempt_id="attempt_1") is True
    )
    assert (
        usage.claim_attempt(db, owner_user_id=owner.id, attempt_id="attempt_1") is False
    )
    row = usage.get_attempt(db, owner_user_id=owner.id, attempt_id="attempt_1")
    assert (
        row.transport_status == "streaming" and row.started_at_us >= row.created_at_us
    )

    assert (
        usage.finalize_attempt(
            db, owner_user_id=owner.id, attempt_id="attempt_1", outcome=MEASURED
        )
        is True
    )
    assert (
        usage.finalize_attempt(
            db, owner_user_id=owner.id, attempt_id="attempt_1", outcome=MEASURED
        )
        is False
    )  # exact replay
    with pytest.raises(UsageConflict):
        usage.finalize_attempt(
            db,
            owner_user_id=owner.id,
            attempt_id="attempt_1",
            outcome=dataclasses.replace(MEASURED, output_tokens=13, total_tokens=43),
        )
    assert (
        usage.claim_attempt(db, owner_user_id=owner.id, attempt_id="attempt_1") is False
    )
    assert row.finished_at_us >= row.started_at_us and row.total_tokens == 42


@pytest.mark.invariant("PI-03")
def test_accounting_admission_is_fenced_by_account_quarantine(db, make, usage):
    owner = make.user()
    usage.reserve_attempt(db, identity=_reservation(owner))
    db.commit()
    make.receipt(owner, "pending")
    with pytest.raises(UsageConflict):
        usage.reserve_attempt(db, identity=_reservation(owner, "attempt_2"))
    with pytest.raises(UsageConflict):
        usage.claim_attempt(db, owner_user_id=owner.id, attempt_id="attempt_1")


@pytest.mark.invariant("PI-04")
def test_recovery_needs_proof_of_inactivity_and_never_invents_usage(db, make, usage):
    owner = make.user()
    usage.reserve_attempt(db, identity=_reservation(owner))
    usage.reserve_attempt(db, identity=_reservation(owner, "attempt_done"))
    usage.claim_attempt(db, owner_user_id=owner.id, attempt_id="attempt_done")
    usage.finalize_attempt(
        db, owner_user_id=owner.id, attempt_id="attempt_done", outcome=MEASURED
    )

    for proof in (False, None, "yes", 1):  # age alone is not proof
        with pytest.raises(UsageValidationError):
            usage.recover_abandoned_attempt(
                db,
                owner_user_id=owner.id,
                attempt_id="attempt_1",
                confirmed_inactive=proof,
            )
    assert (
        usage.recover_abandoned_attempt(
            db, owner_user_id=owner.id, attempt_id="attempt_1", confirmed_inactive=True
        )
        is True
    )
    row = usage.get_attempt(db, owner_user_id=owner.id, attempt_id="attempt_1")
    assert row.transport_status == "incomplete" and row.finished_at_us is not None
    assert row.authority == "unavailable" and row.total_tokens is None
    assert (
        usage.recover_abandoned_attempt(
            db, owner_user_id=owner.id, attempt_id="attempt_1", confirmed_inactive=True
        )
        is False
    )

    # A terminal observation is never replaced.
    assert (
        usage.recover_abandoned_attempt(
            db,
            owner_user_id=owner.id,
            attempt_id="attempt_done",
            confirmed_inactive=True,
        )
        is False
    )
    done = usage.get_attempt(db, owner_user_id=owner.id, attempt_id="attempt_done")
    assert done.transport_status == "completed" and done.total_tokens == 42
    db.flush()


UNFINISHED = (409, "Account deletion is pending inference accounting reconciliation.")


@pytest.mark.invariant("PI-18", "INV-IAM-04")
def test_erasure_deletes_nothing_until_every_attempt_has_ended_or_is_closed_with_proof(
    db, make, usage, erase
):
    """Two calls were admitted before the quarantine: one still runs (in another process),
    the other died with its process. Erasure keeps the account pending until the first records
    its end, which the pending erasure admits, and the second is closed with proof that its
    call cannot run; only then is the account deleted, its records with it."""
    from projectdavid_orm import User
    from src.api.entities_api.services.erasure_state import erasure_state

    owner, bystander = make.user(), make.user()
    for attempt_id in ("attempt_running", "attempt_dead"):
        usage.reserve_attempt(db, identity=_reservation(owner, attempt_id))
        usage.claim_attempt(db, owner_user_id=owner.id, attempt_id=attempt_id)
    usage.reserve_attempt(db, identity=_reservation(bystander, "attempt_other"))
    usage.claim_attempt(db, owner_user_id=bystander.id, attempt_id="attempt_other")
    db.commit()
    owner_id = owner.id

    assert erase(owner_id) == UNFINISHED
    assert erasure_state(db, owner_id) == "pending"
    erase.storage._erase_physical_files.assert_not_called()

    # The pending erasure refuses new work, not the end of work admitted before it.
    with pytest.raises(UsageConflict):
        usage.reserve_attempt(db, identity=_reservation(owner, "attempt_new"))
    db.rollback()
    assert usage.finalize_attempt(
        db, owner_user_id=owner_id, attempt_id="attempt_running", outcome=MEASURED
    )
    db.commit()
    assert erase(owner_id) == UNFINISHED  # the dead call's attempt is still open

    # Age is no proof; proof that the call cannot run closes it, with no counts made up.
    with pytest.raises(UsageValidationError):
        usage.recover_abandoned_attempt(
            db,
            owner_user_id=owner_id,
            attempt_id="attempt_dead",
            confirmed_inactive=False,
        )
    db.rollback()
    assert usage.recover_abandoned_attempt(
        db, owner_user_id=owner_id, attempt_id="attempt_dead", confirmed_inactive=True
    )
    db.commit()
    dead = usage.get_attempt(db, owner_user_id=owner_id, attempt_id="attempt_dead")
    assert dead.transport_status == "incomplete" and dead.total_tokens is None
    db.commit()

    assert erase(owner_id) == (204, None)
    db.expire_all()
    assert erasure_state(db, owner_id) == "complete"
    assert db.get(User, owner_id) is None
    assert (
        db.query(InferenceUsageAttempt).filter_by(owner_user_id=owner_id).count() == 0
    )
    # Another tenant's unfinished attempt neither blocked the erasure nor went with it.
    other = usage.get_attempt(
        db, owner_user_id=bystander.id, attempt_id="attempt_other"
    )
    assert other.transport_status == "streaming"
