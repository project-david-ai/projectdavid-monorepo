"""Two parties at work at the same moment, on MySQL (marker ``mysql``).

The other proofs of the suite run on SQLite, where nobody ever waits for a lock. Here two parties
of the platform meet in its own database, at every point of each one's work, and must leave what
they leave when they take turns (``mysql_server.py`` says how, and why that is the measure).
"""

from __future__ import annotations

import logging
import secrets
import time
import uuid
from dataclasses import replace

import pytest
from cryptography.fernet import Fernet
from passlib.context import CryptContext
from projectdavid_common import ValidationInterface as schemas
from projectdavid_orm import Assistant, Base, Thread, User
from projectdavid_orm.projectdavid_orm import models as orm_models

from src.api.entities_api.clients.inference_usage_persistence import (
    DurableInferenceAccounting,
)
from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.services import agent_memory, coding_revocations, coding_tool
from src.api.entities_api.services.admin_provisioning_service import (
    AdminProvisioningService,
)
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.services.assistants_service import AssistantService
from src.api.entities_api.services.conversation_cleanup import (
    forget_deleted_conversations,
)
from src.api.entities_api.services.credential_service import CredentialService
from src.api.entities_api.services.evidence_retention import expire_evidence
from src.api.entities_api.services.inference_usage_service import (
    AttemptOutcome,
    AttemptReservation,
    InferenceUsageService,
)
from src.api.entities_api.services.mcp_registration_service import (
    McpRegistrationService,
)
from src.api.entities_api.services.mcp_sign_in import SignIn
from src.api.entities_api.services.provider_key_service import ProviderKeyService
from src.api.entities_api.services.runs_service import RunService
from src.api.entities_api.services.threads_service import ThreadService

from mysql_server import faults, watch
from run_writers import WRITERS, Scene

pytestmark = pytest.mark.mysql

KEYS = {
    **{
        name: [column.name for column in table.primary_key.columns]
        for name, table in Base.metadata.tables.items()
    },
    coding_revocations.TABLE_NAME: ["id"],
    agent_memory.memories.name: ["id"],
}


@pytest.fixture
def engine(mysql_database):
    """Core's engine, with the settings that Core gives it, on the server."""
    from sqlalchemy import create_engine
    from src.api.entities_api.db import database as core_database

    eng = create_engine(
        mysql_database.address, hide_parameters=True, pool_size=20, max_overflow=40
    )
    watch(eng)
    previous = core_database.SessionLocal.kw.get("bind")
    core_database.SessionLocal.configure(bind=eng)
    try:
        yield eng
    finally:
        core_database.SessionLocal.configure(bind=previous)
        eng.dispose()


@pytest.fixture
def scene(mysql_database, db, make, monkeypatch):
    """A Run in a database that holds nothing else."""
    mysql_database.holds({})
    monkeypatch.setattr(coding_tool, "close_after_commit", lambda *args, **kwargs: None)
    # a worker falls silent when a test says so, not because the test takes a while
    monkeypatch.setenv("AGENT_HARNESS_STALL_SECONDS", "86400")
    # how slow a key's hash is, test_iam.py proves
    quick = CryptContext(schemes=["bcrypt"], bcrypt__rounds=4)
    monkeypatch.setattr(orm_models, "pwd_context", quick)
    # hundreds of requests a test: their log would hide what went wrong
    monkeypatch.setattr(logging.root.manager, "disable", logging.CRITICAL)
    return Scene(db, make)


@pytest.fixture
def meeting(mysql_database, db, scene):
    """``meeting(one, other)`` fails unless the two leave what they leave when they take turns.

    ``alike``: both do the same, so it does not matter which of them stops."""

    def meets(*pair, scenes=(scene,), alike=False) -> None:
        db.rollback()
        held = [held for each in scenes for held in (each, each.session) if held]
        kept = [dict(vars(each)) for each in held]

        def again():
            for each, was in zip(held, kept):
                vars(each).update(was)

        wrong = faults(mysql_database, KEYS, pair, again, alike=alike)
        assert not wrong, f"{len(wrong)} meetings went wrong\n" + "\n".join(wrong[:3])

    return meets


# --- PI-22: everyone who writes to a Run's record ------------------------------------------------------


@pytest.mark.invariant("PI-22", "INV-HRN-06", "PI-15")
@pytest.mark.parametrize("name", WRITERS)
def test_a_writer_of_a_run_meets_the_owners_cancel(scene, meeting, name):
    scene.opens()
    meeting(WRITERS[name](scene), scene.cancels)


@pytest.mark.invariant("PI-22", "INV-HRN-08")
@pytest.mark.parametrize("name", WRITERS)
def test_a_writer_of_a_run_meets_another_worker(scene, meeting, name):
    """The worker of the Run fell silent, and another one takes the Run over."""
    scene.opens()
    write = WRITERS[name](scene)
    scene.loses_its_worker()
    meeting(write, scene.asks)


@pytest.mark.invariant("PI-22")
@pytest.mark.parametrize("name", WRITERS)
def test_a_write_to_a_run_meets_itself(scene, meeting, name):
    """A request that was sent twice, or two callers with the same wish."""
    scene.opens()
    write = WRITERS[name](scene)
    meeting(write, write, alike=True)


#: The writes that look for a row, find none, and write it.
FIRST_WRITES = (
    "a turn starts",
    "an Action begins",
    "a model call is claimed",
    "a supervisor is reserved",
    "a supervisor works",
    "a worker is delegated to",
    "a worker's model call is claimed",
)


@pytest.mark.invariant("PI-22")
def test_two_workers_start_two_runs(scene, meeting, db, make):
    other = Scene(db, make)
    meeting(scene.asks, other.asks, scenes=(scene, other), alike=True)


@pytest.mark.invariant("PI-22")
@pytest.mark.parametrize("name", FIRST_WRITES)
def test_the_first_writes_of_two_runs_meet(scene, meeting, db, make, name):
    other = Scene(db, make)
    writes = []
    for each in (scene, other):
        each.opens()
        writes.append(WRITERS[name](each))
    meeting(*writes, scenes=(scene, other), alike=True)


# --- requests that are not about one Run ------------------------------------------------------------------


def served(service, call):
    """A request: ``call`` on one of Core's services, which gets a session of its own."""

    def request():
        with SessionLocal() as db:
            return call(service(db))

    return request


def admission(s, thread=None):
    """The owner asks for a Run on a thread."""
    wanted = schemas.RunCreate(
        id="run_unused",
        assistant_id=s.assistant,
        thread_id=thread or s.thread,
        created_at=0,
        expires_at=int(time.time()) + 600,
        instructions="",
    )
    return lambda: RunService().create_run(wanted, user_id=s.owner)


def return_to_work(s):
    """A Run of the thread that had ended is set back to work."""
    run = s.make.run(
        s.db.get(User, s.owner),
        s.db.get(Thread, s.thread),
        s.db.get(Assistant, s.assistant),
        status="completed",
        agent_mode="off",
    ).id
    return lambda: RunService().update_run_status(run, "in_progress")


def client_answer(s):
    """A client answers the call that the Run has asked it for."""
    s.opens()
    action = s.begins()
    return lambda: s.client_answers(action)


def new_thread(s):
    return s.make.thread(s.db.get(User, s.owner)).id


def deletion(s, thread):
    return lambda: ThreadService().delete_thread(thread, s.owner)


def key_issue(s):
    return served(ApiKeyService, lambda keys: keys.create_key(s.owner, "a key"))


def key_revocation(s):
    prefix = key_issue(s)()[1].prefix
    return served(ApiKeyService, lambda keys: keys.revoke_key(s.owner, prefix))


def provisioning(who="a"):
    """An application asks for the account of its user ``who``, and for a key of it."""
    return served(
        AdminProvisioningService,
        lambda accounts: accounts.ensure_user_api_key(
            email=f"{who}@example.com",
            full_name="A User",
            external_reference=f"user-{who}",
            key_name="a key",
        ),
    )


def quarantine(erase, user):
    """The deletion of an account begins."""
    return lambda: erase.module.begin_erasure(user)


def erasure(erase, user):
    """The deletion of an account whose quarantine stands."""
    quarantine(erase, user)()
    return lambda: erase.module.erase_user(erase.storage, user)


class ModelCall:
    """A model call outside a Run, from its claim to its end."""

    def __init__(self, s, provider_key=None):
        self.identity = AttemptReservation(
            attempt_id=uuid.uuid4().hex,
            owner_user_id=s.owner,
            provider="openai",
            requested_model="model-x",
            upstream_model="model-x",
            provider_key_id=provider_key,
        )

    def begins(self):
        DurableInferenceAccounting()._claim(self.identity)

    def begun(self):
        self.begins()
        return self

    def ends(self):
        outcome = AttemptOutcome(
            transport_status="completed",
            authority="unavailable",
            provider_response_id=None,
            usage_is_final=None,
        )
        DurableInferenceAccounting()._finalize(
            self.identity, self.identity.attempt_id, outcome
        )

    def is_closed_with_proof(self):
        with SessionLocal() as db, db.begin():
            InferenceUsageService().recover_abandoned_attempt(
                db,
                owner_user_id=self.identity.owner_user_id,
                attempt_id=self.identity.attempt_id,
                confirmed_inactive=True,
            )


class McpSignIn:
    """The owner's sign-in to an MCP server, whose token is over."""

    def __init__(self, s):
        encryption = Fernet.generate_key().decode("ascii")
        self.owner = s.owner
        self.service = McpRegistrationService(
            credential_service=CredentialService(key_provider=lambda: encryption)
        )
        asked = schemas.McpServerRegistrationCreate(
            name="server", url="https://tools.example/mcp"
        )
        self.server = self.service.register_server(asked, user_id=s.owner)
        self.over = SignIn(
            server="https://tools.example/mcp",
            resource="https://tools.example/mcp",
            issuer="https://login.example",
            token="https://login.example/token",
            revoke=None,
            client_id="mine",
            method="none",
            platform=False,
            scope="read",
            access_token="over",
            refresh_token="once",
            ends=0.0,
        )
        self.is_replaced(self.over)

    def is_taken_to_renew(self):
        """A call takes the sign-in to renew it, and is told whether it may."""
        taken = self.service._change_sign_in(
            self.over,
            replace(self.over, renewing=time.time() + 30),
            server_id=self.server.id,
            user_id=self.owner,
        )
        if not taken:
            raise LookupError("it is not any more what the call read")

    def is_replaced(self, sign_in=None):
        self.service.keep_sign_in(
            server_id=self.server.id,
            user_id=self.owner,
            sign_in=sign_in or replace(self.over, access_token="new"),
        )

    def is_taken_back(self):
        self.service.keep_sign_in(
            server_id=self.server.id, user_id=self.owner, sign_in=None
        )


class ProviderSecret:
    """The owner's key for a provider."""

    def __init__(self, s):
        encryption = Fernet.generate_key().decode("ascii")
        fingerprint = secrets.token_hex(32)
        self.owner = s.owner
        self.keys = ProviderKeyService(
            credential_service=CredentialService(key_provider=lambda: encryption),
            fingerprint_key_provider=lambda: fingerprint,
        )
        self.wanted = schemas.ProviderKeyCreate(
            provider="openai", api_key="pk-" + secrets.token_urlsafe(24), name=None
        )
        self.id = None

    def is_registered(self):
        return self.keys.register(self.wanted, user_id=self.owner)

    def registered(self):
        self.id = self.is_registered()[0].id
        return self

    def is_revoked(self):
        self.keys.revoke(provider_key_id=self.id, user_id=self.owner)

    def is_resolved(self):
        self.keys.resolve_for_inference(
            provider_key_id=self.id, user_id=self.owner, provider="openai"
        )


# --- one Run per thread (INV-RUN-01), and a thread that goes --------------------------------------------


@pytest.mark.invariant("INV-RUN-01", "PI-01")
@pytest.mark.parametrize(
    "one, other",
    [
        (admission, admission),
        (admission, return_to_work),
        (return_to_work, return_to_work),
    ],
)
def test_two_that_start_work_on_a_thread_meet(scene, meeting, one, other):
    scene.cancels()
    meeting(one(scene), other(scene), alike=one is other)


# --- INV-RUN-23: two programs that answer one call of a client -----------------------------------------


@pytest.fixture
def client_call(scene, db, make):
    """A call of the owner's own function that an ordinary Run waits for."""
    run = make.run(
        db.get(User, scene.owner),
        db.get(Thread, scene.thread),
        db.get(Assistant, scene.assistant),
        status="action_required",
    )
    action = make.action(run)
    action.status, action.tool_call_id = "pending", "call_1"
    db.commit()
    return action.id


@pytest.mark.invariant("INV-RUN-23")
def test_two_answers_to_one_call_meet(scene, meeting, client_call):
    meeting(
        lambda: scene.client_hands_in(client_call, "sunny"),
        lambda: scene.client_hands_in(client_call, "rainy"),
    )


@pytest.mark.invariant("INV-RUN-23")
def test_the_end_of_a_call_meets_a_second_claim(scene, meeting, client_call):
    meeting(
        lambda: scene.client_answers(client_call),
        lambda: scene.client_claims(client_call),
    )


@pytest.mark.invariant("INV-CNV-01")
@pytest.mark.parametrize(
    "other",
    {
        "a new Run on it": lambda s, thread: admission(s, thread),
        "the same request": deletion,
        "the deletion of another": lambda s, thread: deletion(s, new_thread(s)),
    }.items(),
    ids=lambda pair: pair[0],
)
def test_the_deletion_of_a_thread_meets(scene, meeting, other):
    thread = new_thread(scene)
    meeting(deletion(scene, thread), other[1](scene, thread))


@pytest.mark.invariant("INV-CNV-01", "INV-HRN-06")
def test_the_deletion_of_a_thread_meets_the_cancel_of_its_run(scene, meeting):
    scene.opens()
    scene.begins()
    meeting(deletion(scene, scene.thread), scene.cancels)


@pytest.mark.invariant("INV-RUN-24", "PI-22")
@pytest.mark.parametrize("other", ["the engine ends it too", "its conversation goes"])
def test_the_end_of_a_call_by_its_client_meets(scene, meeting, other):
    """The client looks whether the conversation is still there, and then writes."""
    scene.opens()
    action = scene.begins()
    meeting(
        lambda: scene.client_answers(action),
        WRITERS["its conversation is deleted"](scene)
        if other == "its conversation goes"
        else lambda: scene.writes("update_action_status", action, "completed"),
    )


# --- what goes on its own ----------------------------------------------------------------------------------


@pytest.mark.invariant("INV-LED-09", "PI-22")
@pytest.mark.parametrize("hold", ["its evidence is held", "a hold is released"])
@pytest.mark.parametrize(
    "purge", ["its evidence expires", "its conversation is deleted"]
)
def test_what_a_hold_keeps_does_not_go_under_it(scene, meeting, purge, hold):
    scene.opens()
    meets = WRITERS[hold](scene)
    meeting(WRITERS[purge](scene), meets)


# --- accounts, their keys and their deletion ---------------------------------------------------------------


@pytest.mark.invariant("INV-IAM-06")
@pytest.mark.parametrize("known", [False, True], ids=["new", "known"])
@pytest.mark.parametrize("who", ["a", "b"], ids=["one account", "two accounts"])
def test_an_application_asks_for_accounts_twice_at_a_time(scene, meeting, known, who):
    asks = provisioning(), provisioning(who)
    if known:
        [ask() for ask in asks]
    meeting(*asks, alike=True)


@pytest.mark.invariant("INV-IAM-02")
@pytest.mark.parametrize("other", [key_issue, key_revocation])
def test_the_revocation_of_a_key_meets(scene, meeting, other):
    meeting(key_revocation(scene), other(scene))


#: What an owner, or somebody in the owner's name, may be doing when the deletion begins.
OWNERS_WORK = {
    "a Run is asked for": lambda s: (s.cancels(), admission(s))[1],
    "a Run goes back to work": lambda s: (s.cancels(), return_to_work(s))[1],
    "a worker starts a Run": lambda s: s.asks,
    "a Run's model call begins": lambda s: (
        s.opens(),
        lambda: s.claims(session=s.session),
    )[1],
    "the owner cancels": lambda s: (s.opens(), s.begins(), s.cancels)[2],
    "a client answers": client_answer,
    "another model call begins": lambda s: ModelCall(s).begins,
    "a model call ends": lambda s: ModelCall(s).begun().ends,
    "a key is issued": key_issue,
    "a key is revoked": key_revocation,
    "a provider key is registered": lambda s: ProviderSecret(s).is_registered,
    "a provider key is revoked": lambda s: ProviderSecret(s).registered().is_revoked,
}


@pytest.mark.invariant("PI-02", "INV-IAM-04", "PI-01")
@pytest.mark.parametrize("name", OWNERS_WORK)
def test_a_deletion_begins_while_its_owner_works(scene, meeting, erase, name):
    meeting(quarantine(erase, scene.owner), OWNERS_WORK[name](scene))


@pytest.mark.invariant("PI-02", "INV-IAM-04")
def test_a_deletion_begins_while_an_application_asks_for_the_account(
    scene, meeting, erase
):
    owner = provisioning()().user.id
    meeting(quarantine(erase, owner), provisioning())


@pytest.mark.invariant("PI-02")
def test_the_deletions_of_two_accounts_begin(scene, meeting, erase):
    pair = quarantine(erase, scene.owner), quarantine(erase, scene.admin)
    meeting(*pair, alike=True)


@pytest.mark.invariant("PI-02")
def test_a_deletion_that_was_asked_for_twice_begins(scene, meeting, erase):
    begins = quarantine(erase, scene.owner)
    meeting(begins, begins, alike=True)


@pytest.mark.invariant("PI-18")
@pytest.mark.parametrize("end", ["ends", "is_closed_with_proof"])
def test_a_deletion_meets_the_end_of_a_model_call(scene, meeting, erase, end):
    scene.cancels()
    call = ModelCall(scene).begun()
    meeting(erasure(erase, scene.owner), getattr(call, end))


@pytest.mark.invariant("PI-02", "INV-INF-05")
def test_a_deletion_meets_the_revocation_of_a_provider_key(scene, meeting, erase):
    scene.cancels()
    secret = ProviderSecret(scene).registered()
    meeting(erasure(erase, scene.owner), secret.is_revoked)


@pytest.mark.invariant("PI-02")
@pytest.mark.parametrize("same", [True, False], ids=["one account", "two accounts"])
def test_two_deletions_meet(scene, meeting, erase, same):
    scene.cancels()
    one = erasure(erase, scene.owner)
    meeting(one, one if same else erasure(erase, scene.admin), alike=True)


@pytest.mark.invariant("PI-02", "INV-LED-09", "INV-RUN-24")
@pytest.mark.parametrize("purge", [expire_evidence, forget_deleted_conversations])
def test_a_deletion_meets_what_goes_on_its_own(scene, meeting, erase, purge):
    """A year after a Run whose conversation is gone, its owner's account goes too."""
    scene.opens()
    scene.begins()
    scene.cancels()
    scene.db.delete(scene.db.get(Thread, scene.thread))
    scene.db.commit()
    now = int(time.time()) + 366 * 86_400
    meeting(erasure(erase, scene.owner), lambda: purge(now=now))


# --- assistants: an id and a share that two ask for -----------------------------------------------------


def assistant_creation(user):
    wanted = schemas.AssistantCreate(id="asst_named_twice", name="a", model="model-x")
    return lambda: AssistantService().create_assistant(wanted, user_id=user)


@pytest.mark.invariant("INV-AGT-03")
@pytest.mark.parametrize("same", [True, False], ids=["one account", "two accounts"])
def test_two_create_an_assistant_under_one_id(scene, meeting, same):
    other = scene.owner if same else scene.admin
    meeting(assistant_creation(scene.owner), assistant_creation(other), alike=same)


@pytest.mark.invariant("INV-AGT-03")
def test_a_share_asked_for_twice_is_held_once(scene, meeting):
    friend = scene.make.user().id

    def shared():
        service = AssistantService()
        service.associate_assistant_with_user(friend, scene.assistant, scene.owner)

    meeting(shared, shared, alike=True)


# --- model calls and the keys they use ------------------------------------------------------------------------


@pytest.mark.invariant("INV-INF-02")
@pytest.mark.parametrize(
    "one, other",
    [
        ("begins", "begins"),
        ("ends", "ends"),
        ("ends", "is_closed_with_proof"),
    ],
)
def test_a_model_call_is_recorded_once(scene, meeting, one, other):
    call = ModelCall(scene)
    if one != "begins":
        call.begins()
    meeting(getattr(call, one), getattr(call, other), alike=one == other)


@pytest.mark.invariant("INV-INF-05", "PI-09")
@pytest.mark.parametrize(
    "use",
    {
        "a call takes its secret": lambda s, secret: secret.is_resolved,
        "a call begins with it": lambda s, secret: ModelCall(s, secret.id).begins,
        "the same request": lambda s, secret: secret.is_revoked,
    }.items(),
    ids=lambda pair: pair[0],
)
def test_the_revocation_of_a_provider_key_meets(scene, meeting, use):
    secret = ProviderSecret(scene).registered()
    meeting(secret.is_revoked, use[1](scene, secret))


@pytest.mark.invariant("INV-INF-05")
def test_a_provider_key_is_registered_twice_at_a_time(scene, meeting):
    secret = ProviderSecret(scene)
    meeting(secret.is_registered, secret.is_registered, alike=True)


@pytest.mark.invariant("INV-TOL-22")
def test_one_call_of_two_takes_a_sign_in_to_renew_it(scene, meeting):
    """Both would send the same token to renew with, and some services end a sign-in for that."""
    takes = McpSignIn(scene).is_taken_to_renew
    meeting(takes, takes, alike=True)


@pytest.mark.invariant("INV-TOL-22", "INV-TOL-23")
@pytest.mark.parametrize("owner", ["is_replaced", "is_taken_back"])
def test_a_sign_in_that_is_renewed_meets_its_owner(scene, meeting, owner):
    kept = McpSignIn(scene)
    meeting(kept.is_taken_to_renew, getattr(kept, owner))
