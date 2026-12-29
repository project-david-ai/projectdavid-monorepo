"""Inference accounting context: the usage attempt ledger and its summaries."""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import functools
import importlib
import json
import logging
import os
import threading
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from projectdavid_common import ValidationInterface
from projectdavid_orm import Run
from projectdavid_orm.projectdavid_orm.inference_usage import InferenceUsageAttempt
from sqlalchemy.exc import IntegrityError
from src.api.entities_api.clients.bedrock_models import MODELS
from src.api.entities_api.clients.managed_billing_bridge import ManagedBillingBridge
from src.api.entities_api.clients.managed_vision import (
    ManagedVisionRefused,
    prepare_managed_vision_request,
)
from src.api.entities_api.services.assistants_service import AssistantService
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
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.services.runs_service import RunService
from src.api.entities_api.utilities import safe_errors
from src.api.entities_api.utilities.safe_errors import InsufficientManagedCredit
from test_coding_condensation import _ManagedBilling

#: The engine at the completions route, over a script (test_coding_reply_ends).
replies = importlib.import_module("test_coding_reply_ends")
validator = ValidationInterface()

ERGO = "bedrock/global.amazon.ergo-1.0"
GPT_OSS = "bedrock/openai.gpt-oss-120b-1:0"
KIMI = "bedrock/global.moonshotai.kimi-k3.1"
PUBLIC_KIMI = "projectdavid/kimi-k3.1"
QWEN = "bedrock/qwen.qwen3-coder-next"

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


# --- INV-INF-20 and INV-INF-25: what an owner reads of usage, and under which names -------------


def _attempt_row(db, attempt_id, owner, **changes):
    values = dict(
        attempt_id=attempt_id,
        owner_user_id=owner.id,
        provider="bedrock",
        requested_model=KIMI,
        upstream_model=KIMI.removeprefix("bedrock/"),
        created_at_us=10,
        started_at_us=10,
        finished_at_us=10,
        transport_status="completed",
        authority="provider_reported",
        usage_is_final=True,
        input_tokens=10,
        output_tokens=5,
        total_tokens=15,
    )
    values.update(changes)
    db.execute(InferenceUsageAttempt.__table__.insert().values(**values))


@pytest.fixture
def reads(db, monkeypatch):
    """The usage routes as one caller sees them: ``reads(owner)`` is an HTTP client."""
    from src.api.entities_api.dependencies import get_api_key, get_db
    from src.api.entities_api.routers import api_router

    monkeypatch.setenv("INFERENCE_USAGE_PERSISTENCE", "1")

    def of(owner):
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(api_router, prefix="/v1")
        principal = SimpleNamespace(user_id=owner.id)
        app.dependency_overrides[get_api_key] = lambda: principal
        app.dependency_overrides[get_db] = lambda: db
        return TestClient(app)

    return of


@pytest.mark.invariant("INV-INF-20")
def test_usage_reads_show_the_callers_own_attempts_only(db, make, reads):
    owner, other = make.user(), make.user()
    _attempt_row(
        db,
        "mine",
        owner,
        run_id="run_mine",
        thread_id="thread_mine",
        provider_key_id="key_mine",
    )
    unmeasured = dict.fromkeys(("input_tokens", "output_tokens", "total_tokens"))
    _attempt_row(
        db,
        "unknown",
        owner,
        authority="unavailable",
        usage_is_final=None,
        **unmeasured,
    )
    _attempt_row(db, "doubled", owner, conflicting_response_ids=True)
    _attempt_row(
        db,
        "theirs",
        other,
        run_id="run_theirs",
        thread_id="thread_theirs",
        provider_key_id="key_theirs",
    )
    db.commit()
    caller = reads(owner)

    total = caller.get("/v1/usage").json()
    assert total["attempt_count"] == 3 and total["total_tokens"] == 15
    # Two of them are no measurement: one has none, one has two response ids.
    assert total["unavailable_attempts"] == 2
    listed = caller.get("/v1/usage/attempts").json()["data"]
    assert {a["attempt_id"]: a["total_tokens"] for a in listed} == {
        "mine": 15,
        "unknown": None,
        "doubled": None,
    }
    for name, theirs in (
        ("run_id", "run_theirs"),
        ("thread_id", "thread_theirs"),
        ("provider_key_id", "key_theirs"),
    ):
        none = caller.get("/v1/usage", params={name: theirs}).json()
        assert (none["attempt_count"], none["total_tokens"]) == (0, None), name
        page = caller.get("/v1/usage/attempts", params={name: theirs}).json()
        assert page["data"] == [], name
    foreign = caller.get("/v1/usage/attempts/theirs")
    missing = caller.get("/v1/usage/attempts/nothing")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    assert caller.get("/v1/usage/attempts", params={"limit": 101}).status_code == 422


@pytest.mark.invariant("INV-INF-20")
def test_usage_is_grouped_by_at_most_a_thousand_keys(db, make, reads):
    owner = make.user()
    for n in range(1001):
        _attempt_row(db, f"attempt_{n}", owner, thread_id=f"thread_{n}")
    db.commit()
    caller = reads(owner)

    refused = caller.get("/v1/usage", params={"group_by": "thread"})

    assert refused.status_code == 422, refused.text[:200]
    assert caller.get("/v1/usage", params={"group_by": "model"}).status_code == 200


def _create_run(owner, thread, assistant, **asked):
    request = validator.RunCreate(
        id="run_chosen_by_client",
        assistant_id=assistant.id,
        thread_id=thread.id,
        created_at=0,
        expires_at=0,
        **asked,
    )
    return RunService().create_run(request, user_id=owner.id)


@pytest.mark.invariant("INV-INF-18")
def test_usage_summaries_count_the_written_cache_tokens(db, make, reads):
    owner = make.user()
    run = make.run(owner, make.thread(owner), make.assistant(owner))
    _attempt_row(
        db,
        "wrote",
        owner,
        run_id=run.id,
        cached_input_tokens=3,
        cache_write_input_tokens=7,
    )
    _attempt_row(db, "said_nothing", owner, run_id=run.id)
    db.commit()

    answered = reads(owner).get("/v1/usage", params={"group_by": "model"})
    assert answered.status_code == 200, answered.text[:200]
    body = answered.json()
    run_usage = RunService().retrieve_run(run.id, user_id=owner.id).usage

    for counts in (body, body["groups"][0], run_usage.model_dump()):
        assert counts["cache_write_input_tokens"] == 7
        coverage = counts["provider_reported"]["coverage"]["cache_write_input_tokens"]
        assert coverage["observed_attempts"] == 1
        # The call that said nothing of it is unknown, not zero.
        assert coverage["unknown_attempts"] == 1


@pytest.mark.invariant("INV-INF-25")
def test_a_managed_model_is_stored_under_its_internal_name_and_shown_under_its_public_one(
    db, make, reads
):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner, model=QWEN)
    _attempt_row(db, "managed", owner)
    db.commit()

    run = _create_run(owner, thread, assistant, model=PUBLIC_KIMI)
    made = AssistantService().create_assistant(
        validator.AssistantCreate(name="kimi", model=PUBLIC_KIMI), user_id=owner.id
    )

    db.expire_all()
    assert db.get(Run, run.id).model == KIMI
    assert run.model == PUBLIC_KIMI
    assert RunService().retrieve_run(run.id, user_id=owner.id).model == PUBLIC_KIMI
    assert made.model == PUBLIC_KIMI
    stored = AssistantService().retrieve_assistant(made.id, user_id=owner.id)
    assert stored.model == PUBLIC_KIMI
    caller = reads(owner)
    for name in (PUBLIC_KIMI, KIMI):  # either name filters
        (attempt,) = caller.get("/v1/usage/attempts", params={"model": name}).json()[
            "data"
        ]
        assert attempt["provider"] == "projectdavid", name
        assert attempt["requested_model"] == PUBLIC_KIMI
        assert attempt["upstream_model"] is None
    grouped = caller.get("/v1/usage", params={"group_by": "model"}).json()["groups"]
    assert [group["key"] for group in grouped] == [PUBLIC_KIMI]


# --- INV-INF-22, 23, 27 and 28: a Run on a managed model ---------------------------------------


def _switch_on_managed(monkeypatch, tmp_path):
    """The managed path's switches and files, as an operator sets them."""
    token = tmp_path / "bedrock.token"
    token.write_text("bedrock-test-token")
    secret = tmp_path / "bridge.secret"
    secret.write_text("a" * 64)
    for name, value in {
        "BEDROCK_ENABLED": "true",
        "BEDROCK_BASE_URL": "https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1",
        "BEDROCK_API_KEY_FILE": str(token),
        "MANAGED_BILLING_TRANSPORT_ENABLED": "true",
        "MANAGED_BILLING_ROUTING_ENABLED": "true",
        "MANAGED_BILLING_BRIDGE_URL": "https://billing.example.invalid",
        "MANAGED_BILLING_BRIDGE_SECRET_FILE": str(secret),
    }.items():
        monkeypatch.setenv(name, value)


def _managed_run(
    db,
    make,
    monkeypatch,
    tmp_path,
    *,
    model=KIMI,
    request_effort=None,
    run_effort=None,
    assistant_effort=None,
    max_tokens=None,
    billing=None,
    script=(),
):
    """A Run on a managed model at the completions route: the managed transport, the usage ledger
    and the billing client are real; the provider's endpoint and the billing service are doubles.
    ``seen.calls`` are the provider's request bodies, ``seen.billing.calls`` the billing
    service's."""
    _switch_on_managed(monkeypatch, tmp_path)
    billing = billing or _ManagedBilling()

    async def post(self, action, body):
        return await billing.post(action, body)

    monkeypatch.setattr(ManagedBillingBridge, "_post", post)
    made = replies.condensing._bundle

    def bundle(*args, **kwargs):
        own = made(*args, **kwargs)
        own.assistant.reasoning_effort = assistant_effort
        own.assistant.max_tokens = max_tokens
        own.run.reasoning_effort = run_effort
        return own

    monkeypatch.setattr(replies.condensing, "_bundle", bundle)
    if request_effort is not None:
        router = importlib.import_module(
            "src.api.entities_api.routers.inference_router"
        )
        monkeypatch.setattr(
            router,
            "StatefulCompletionRequest",
            functools.partial(
                router.StatefulCompletionRequest, reasoning_effort=request_effort
            ),
        )
    monkeypatch.setitem(replies.MODELS, "managed", model)
    seen = replies.play(
        db, make, monkeypatch, "managed", list(script), coding=False, key=None
    )
    seen.billing = billing
    return seen


@pytest.mark.invariant("INV-INF-20")
def test_the_owner_of_a_billed_call_can_read_it_without_the_usage_switch(
    db, make, monkeypatch, tmp_path
):
    from fastapi import FastAPI
    from src.api.entities_api.dependencies import get_api_key, get_db
    from src.api.entities_api.routers import api_router

    monkeypatch.delenv("INFERENCE_USAGE_PERSISTENCE", raising=False)
    seen = _managed_run(db, make, monkeypatch, tmp_path)
    owner, run = seen.bundle.owner, seen.bundle.run
    app = FastAPI()
    app.include_router(api_router, prefix="/v1")
    app.dependency_overrides[get_api_key] = lambda: SimpleNamespace(user_id=owner.id)
    app.dependency_overrides[get_db] = lambda: db

    listed = TestClient(app).get("/v1/usage/attempts")

    assert listed.status_code == 200, listed.text
    assert [attempt["run_id"] for attempt in listed.json()["data"]] == [run.id]
    assert RunService().retrieve_run(run.id, user_id=owner.id).usage is not None


@pytest.mark.invariant("INV-INF-22")
@pytest.mark.parametrize(
    "asked,sent",
    [
        ({}, "low"),
        ({"assistant_effort": "high"}, "high"),
        ({"assistant_effort": "high", "run_effort": "medium"}, "medium"),
        (
            {
                "assistant_effort": "high",
                "run_effort": "medium",
                "request_effort": "max",
            },
            "max",
        ),
    ],
    ids=["default", "assistant", "run", "request"],
)
def test_a_run_sends_kimi_the_first_effort_of_its_request_run_and_assistant(
    db, make, monkeypatch, tmp_path, asked, sent
):
    seen = _managed_run(db, make, monkeypatch, tmp_path, **asked)

    assert seen.calls[0]["reasoning_effort"] == sent


@pytest.mark.invariant("INV-INF-22")
def test_a_run_that_was_handed_over_takes_the_other_assistants_effort(
    db, make, monkeypatch, tmp_path
):
    from src.api.entities_api.orchestration.workers.bedrock.bedrock_kimi import (
        BedrockKimiWorker,
    )

    made = replies.condensing._bundle
    handed = SimpleNamespace()

    def bundle(*args, **kwargs):
        own = made(*args, **kwargs)
        other = make.assistant(own.owner, model=KIMI)
        other.reasoning_effort = "xhigh"
        db.commit()
        handed.id = other.id
        return own

    async def hand_over(worker, requested_model, *, run_id=None):
        worker.assistant_id = handed.id

    monkeypatch.setattr(replies.condensing, "_bundle", bundle)
    monkeypatch.setattr(
        BedrockKimiWorker, "_handle_role_based_identity_swap", hand_over
    )

    seen = _managed_run(db, make, monkeypatch, tmp_path, run_effort="max")

    assert seen.calls[0]["reasoning_effort"] == "xhigh"


@pytest.mark.invariant("INV-INF-22")
@pytest.mark.parametrize(
    "model,sent", [(ERGO, "medium"), (GPT_OSS, "medium"), (QWEN, None)]
)
def test_a_run_sends_the_other_managed_models_no_effort_of_a_callers(
    db, make, monkeypatch, tmp_path, model, sent
):
    seen = _managed_run(
        db, make, monkeypatch, tmp_path, model=model, assistant_effort="max"
    )

    assert seen.calls[0].get("reasoning_effort") == sent


@pytest.mark.invariant("INV-RUN-14")
@pytest.mark.parametrize(
    "model,sent",
    [(QWEN, (0.3, 0.5)), (GPT_OSS, (0.3, 0.5)), (KIMI, (None, None)), (ERGO, (None, None))],
)
def test_a_managed_call_carries_the_runs_sampling_where_its_model_takes_it(
    db, make, monkeypatch, tmp_path, model, sent
):
    """The managed transport dropped every temperature and refused top_p, so neither an
    Assistant's nor a Run's reached a managed model."""
    made = replies.condensing._bundle

    def bundle(*args, **kwargs):
        own = made(*args, **kwargs)
        own.run.temperature, own.run.top_p = 0.3, 0.5
        return own

    monkeypatch.setattr(replies.condensing, "_bundle", bundle)

    seen = _managed_run(db, make, monkeypatch, tmp_path, model=model)

    assert (seen.calls[0].get("temperature"), seen.calls[0].get("top_p")) == sent


@pytest.mark.invariant("INV-INF-22")
def test_an_effort_that_a_runs_model_does_not_take_is_refused_before_anything(
    db, make, monkeypatch, tmp_path
):
    owner = make.user()
    assistant = make.assistant(owner, model=QWEN)
    assistant.reasoning_effort = "high"
    db.commit()

    # The Assistant's is left out; one that the request names is refused.
    inherited = _create_run(owner, make.thread(owner), assistant)
    with pytest.raises(HTTPException) as refusal:
        _create_run(owner, make.thread(owner), assistant, reasoning_effort="high")
    taken = _create_run(
        owner,
        make.thread(owner),
        assistant,
        model=PUBLIC_KIMI,
        reasoning_effort="xhigh",
    )

    db.expire_all()
    assert refusal.value.status_code == 422
    assert db.get(Run, inherited.id).reasoning_effort is None
    assert db.get(Run, taken.id).reasoning_effort == "xhigh"
    with pytest.raises(HTTPException) as at_the_route:
        _managed_run(
            db, make, monkeypatch, tmp_path, model=QWEN, request_effort="high"
        )
    assert at_the_route.value.status_code == 422
    assert db.query(InferenceUsageAttempt).count() == 0


@pytest.mark.invariant("INV-INF-23")
@pytest.mark.parametrize("model", [ERGO, GPT_OSS, KIMI, QWEN])
def test_a_run_on_auto_asks_admission_for_the_models_whole_cap(
    db, make, monkeypatch, tmp_path, model
):
    cap = MODELS[model.removeprefix("bedrock/")].completion_cap

    seen = _managed_run(db, make, monkeypatch, tmp_path, model=model)

    action, admitted = seen.billing.calls[0]
    assert (action, admitted["max_completion_tokens"]) == ("admit", cap)
    sent = seen.calls[0]
    assert sent.get("max_completion_tokens") == cap


@pytest.mark.invariant("INV-INF-23")
def test_a_runs_budget_above_the_cap_is_refused_before_anything_is_claimed(
    db, make, monkeypatch, tmp_path
):
    cap = MODELS[KIMI.removeprefix("bedrock/")].completion_cap

    seen = _managed_run(db, make, monkeypatch, tmp_path, max_tokens=cap + 1)

    assert seen.calls == [] and seen.billing.calls == []
    assert db.query(InferenceUsageAttempt).count() == 0
    assert seen.run.status == "failed"


class _NoCredit(_ManagedBilling):
    async def post(self, action, body):
        self.calls.append((action, body))
        raise InsufficientManagedCredit()


@pytest.mark.invariant("INV-INF-23")
def test_a_run_without_credit_never_reaches_the_provider_and_says_why(
    db, make, monkeypatch, tmp_path
):
    seen = _managed_run(db, make, monkeypatch, tmp_path, billing=_NoCredit())

    assert seen.calls == []
    frames = [
        json.loads(f[6:]) for f in seen.said.split("\n") if f.startswith("data: {")
    ]
    words = InsufficientManagedCredit().public_message
    errors = [(f["content"], f.get("code")) for f in frames if f["type"] == "error"]
    assert errors == [(words, "insufficient_credit")]
    assert words in seen.run.error


@pytest.mark.invariant("INV-RUN-17")
def test_a_managed_refusal_of_a_context_that_is_too_long_carries_its_code(
    db, make, monkeypatch, tmp_path
):
    over_long = {
        "error": {
            "message": "This model's maximum context length is 131072 tokens.",
            "type": "invalid_request_error",
            "param": None,
            "code": "validation_error",
        }
    }
    refusal = replies.said(status=400, text=json.dumps(over_long))

    seen = _managed_run(db, make, monkeypatch, tmp_path, script=[refusal])

    frames = [
        json.loads(f[6:]) for f in seen.said.split("\n") if f.startswith("data: {")
    ]
    errors = [(f["content"], f.get("code")) for f in frames if f["type"] == "error"]
    words = safe_errors.ContextWindowExceeded().public_message
    assert errors == [(f"Stream failure: {words}", "context_window_exceeded")]
    assert seen.run.error == words


@pytest.mark.invariant("INV-INF-27")
def test_a_managed_model_is_served_only_while_switched_on_and_takes_no_key(
    monkeypatch, tmp_path
):
    router = importlib.import_module("src.api.entities_api.routers.inference_router")

    def resolve(allow_managed=True, **keys):
        return asyncio.run(
            router._resolve_provider_api_key(
                model=PUBLIC_KIMI,
                user_id="user_any",
                provider_key_id=keys.get("provider_key_id"),
                raw_api_key=keys.get("raw_api_key"),
                allow_managed=allow_managed,
            )
        )

    def refused(status, **kwargs):
        with pytest.raises(HTTPException) as refusal:
            resolve(**kwargs)
        assert refusal.value.status_code == status, refusal.value.detail

    _switch_on_managed(monkeypatch, tmp_path)
    assert resolve() is None
    refused(422, provider_key_id="pk_any")
    refused(422, raw_api_key="sk-any")
    refused(503, allow_managed=False)  # a stateless completion
    for name in (
        "BEDROCK_ENABLED",
        "MANAGED_BILLING_TRANSPORT_ENABLED",
        "MANAGED_BILLING_ROUTING_ENABLED",
        "BEDROCK_API_KEY_FILE",
        "MANAGED_BILLING_BRIDGE_SECRET_FILE",
    ):
        on = os.environ[name]
        monkeypatch.setenv(name, str(tmp_path / "gone"))
        refused(503)
        monkeypatch.setenv(name, on)
    assert resolve() is None


@pytest.mark.invariant("INV-INF-28")
@pytest.mark.parametrize(
    "status,action",
    [(302, "admit"), (500, "settle"), (503, "admit"), (402, "admit")],
)
def test_the_billing_service_is_asked_once_with_the_secret_and_no_proxy_or_redirect(
    monkeypatch, tmp_path, caplog, status, action
):
    _switch_on_managed(monkeypatch, tmp_path)
    asked, made = [], []

    def server(request):
        asked.append(request)
        where = {"location": "https://elsewhere.example.invalid/"}
        return httpx.Response(status, headers=where if status == 302 else {})

    class Client(httpx.AsyncClient):
        def __init__(self, **kwargs):
            made.append(kwargs)
            super().__init__(
                transport=httpx.MockTransport(server),
                follow_redirects=kwargs.get("follow_redirects", False),
            )

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    bridge = ManagedBillingBridge.load()
    refusal = InsufficientManagedCredit if status == 402 else RuntimeError

    with caplog.at_level(logging.DEBUG), pytest.raises(refusal):
        asyncio.run(bridge._post(action, {"attempt_id": "0" * 32}))

    assert len(asked) == 1  # no retry, no redirect followed
    assert made[0]["trust_env"] is False and made[0]["follow_redirects"] is False
    assert asked[0].headers["authorization"] == "Bearer " + "a" * 64
    assert "a" * 64 not in caplog.text and "a" * 64 not in repr(bridge)


# --- INV-INF-24: the images that a managed vision model is sent --------------------------------


def _uri(width=8, height=8, *, kind="PNG", frames=1, noise=False):
    from PIL import Image

    if noise:
        images = [
            Image.frombytes("RGB", (width, height), os.urandom(width * height * 3))
        ]
    else:
        images = [
            Image.new("RGB", (width, height), (80 * n, 0, 0)) for n in range(frames)
        ]
    buffer = BytesIO()
    more = {"save_all": True, "append_images": images[1:]} if frames > 1 else {}
    images[0].save(buffer, kind, **more)
    data = base64.b64encode(buffer.getvalue()).decode()
    return f"data:image/{kind.lower()};base64,{data}"


def _seeing(*uris, role="user"):
    blocks = [{"type": "text", "text": "Look."}]
    blocks += [{"type": "image", "image": uri} for uri in uris]
    return [{"role": role, "content": blocks}]


@pytest.mark.invariant("INV-INF-24")
def test_a_managed_vision_model_is_sent_small_png_and_jpeg_data_of_the_user_only():
    four = [_uri(kind=kind) for kind in ("PNG", "JPEG", "PNG", "JPEG")]
    assert prepare_managed_vision_request(_seeing(*four))
    assert prepare_managed_vision_request(_seeing(_uri(4000, 4000)))
    noise = _uri(1180, 1180, noise=True)  # about 4 MiB
    for name, messages in {
        "a URL to fetch": _seeing("https://images.example.invalid/a.png"),
        "another format": _seeing(_uri(kind="GIF")),
        "an image of the assistant": _seeing(_uri(), role="assistant"),
        "five images": _seeing(*four, _uri()),
        "more than 5 MiB": _seeing(_uri(1400, 1400, noise=True)),
        "more than 10 MiB in all": _seeing(noise, noise, noise),
        "more than 16 million pixels": _seeing(_uri(4001, 4000)),
        "a side over 8,192 pixels": _seeing(_uri(8193, 1)),
        "two frames": _seeing(_uri(frames=2)),
    }.items():
        with pytest.raises(ManagedVisionRefused):
            prepare_managed_vision_request(messages)
            pytest.fail(name)


@pytest.mark.invariant("INV-INF-24")
def test_a_runs_images_are_read_from_the_thread_owners_own_files_only(db, make):
    owner, other = make.user(), make.user()
    own, theirs, gone = make.file(owner), make.file(other), make.file(owner, deleted=True)

    def limits(file_id):
        attached = [{"type": "image", "file_id": file_id}]
        message = SimpleNamespace(role="user", attachments=attached)
        return MessageService._vision_attachment_limits(db, [message], owner.id)

    assert limits(own.id) == {own.id: own.bytes}
    for file_id in (theirs.id, gone.id, "file_none"):
        with pytest.raises(HTTPException) as refusal:
            limits(file_id)
        assert refusal.value.status_code == 422


@pytest.mark.invariant("INV-INF-24")
def test_a_runs_images_are_checked_off_the_event_loop_before_the_claim(
    db, make, monkeypatch, tmp_path
):
    """They were decoded on it, so a few large images held up every other request."""
    from src.api.entities_api.clients import unified_async_client

    on_the_loop = []

    def refuse(messages, tools=None, **kwargs):
        # The route's event loop runs on the main thread here.
        on_the_loop.append(threading.current_thread() is threading.main_thread())
        raise ManagedVisionRefused("No.")

    monkeypatch.setattr(unified_async_client, "prepare_managed_vision_request", refuse)

    seen = _managed_run(db, make, monkeypatch, tmp_path)

    assert on_the_loop == [False]
    assert seen.billing.calls == []
    assert db.query(InferenceUsageAttempt).count() == 0
