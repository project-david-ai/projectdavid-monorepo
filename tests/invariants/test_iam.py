"""Identity & Access context: ApiKey, User, AccountErasure receipt."""

from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from projectdavid_orm import ApiKey, User
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from src.api.entities_api.dependencies import get_api_key
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.services.erasure_state import (
    require_mutable_user,
    subject_hash,
)

from invariant_support import gap, http_status, principal


@pytest.mark.invariant("INV-IAM-01")
def test_api_key_secret_is_only_stored_as_a_salted_hash(db, make):
    user = make.user()
    plain, key = ApiKeyService(db).create_key(user.id)

    assert plain.startswith("ea_") and len(plain) > 40
    assert key.prefix == plain[:8]
    assert key.hashed_key != plain and plain not in key.hashed_key
    assert key.hashed_key.startswith("$2")  # bcrypt
    assert key.verify_key(plain)
    assert not key.verify_key(plain[:-1] + ("A" if plain[-1] != "A" else "B"))
    assert not key.verify_key(plain + "x")

    # No column of the persisted row carries the plaintext.
    row = (
        db.execute(select(ApiKey.__table__).where(ApiKey.id == key.id)).mappings().one()
    )
    assert all(plain not in str(value) for value in row.values())

    # A second key for the same user gets an independent salt and prefix.
    other_plain, other = ApiKeyService(db).create_key(user.id)
    assert other.prefix != key.prefix and other.hashed_key != key.hashed_key
    assert not key.verify_key(other_plain)


def _authenticate(db, header):
    return asyncio.run(get_api_key(api_key_header=header, db=db))


@pytest.mark.invariant("INV-IAM-02")
@pytest.mark.parametrize(
    "scenario",
    ["missing", "too_short", "unknown", "revoked", "expired", "erasure_pending"],
)
def test_authentication_admits_only_active_unexpired_unquarantined_keys(
    db, make, scenario
):
    user = make.user()
    plain, key = ApiKeyService(db).create_key(user.id)
    header = plain

    if scenario == "missing":
        header = None
    elif scenario == "too_short":
        header = plain[:8]
    elif scenario == "unknown":
        header = plain[:8] + "Z" * (len(plain) - 8)
    elif scenario == "revoked":
        assert ApiKeyService(db).revoke_key(user.id, key.prefix) is True
    elif scenario == "expired":
        key.expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    elif scenario == "erasure_pending":
        make.receipt(user, "pending")

    with pytest.raises(HTTPException) as rejected:
        _authenticate(db, header)
    assert rejected.value.status_code == 401


@pytest.mark.invariant("INV-IAM-02")
def test_authentication_admits_a_valid_key_and_resolves_its_owner(db, make):
    user = make.user()
    plain, key = ApiKeyService(db).create_key(user.id)
    authenticated = _authenticate(db, plain)
    assert authenticated.id == key.id and authenticated.user_id == user.id


@pytest.mark.invariant("INV-IAM-03")
def test_user_key_management_never_creates_lists_reveals_or_revokes_protected_keys(
    db, make
):
    service = ApiKeyService(db)
    user = make.user()
    _, ordinary = service.create_key(user.id)
    _, protected = service.create_key(user.id)
    assert ordinary.is_protected is False and protected.is_protected is False

    service.protect_existing_key(user.id, protected.prefix)
    db.refresh(protected)
    assert protected.is_protected is True

    listed = {
        k.prefix for k in service.list_keys_for_user(user.id, include_inactive=True)
    }
    assert ordinary.prefix in listed and protected.prefix not in listed
    assert service.get_key_details_by_prefix(user.id, protected.prefix) is None
    assert service.revoke_key(user.id, protected.prefix) is False
    db.refresh(protected)
    assert protected.is_active is True


@pytest.mark.invariant("INV-IAM-04")
@pytest.mark.parametrize("state", ["pending", "complete"])
def test_a_user_with_an_erasure_receipt_admits_no_mutation(db, make, state):
    user = make.user()
    make.receipt(user, state)
    assert http_status(require_mutable_user, db, user.id) == 409
    assert http_status(ApiKeyService(db).create_key, user.id) == 409


@pytest.mark.invariant("INV-IAM-04")
def test_an_unknown_user_is_not_found_and_a_clean_user_is_mutable(db, make):
    assert http_status(require_mutable_user, db, "user_does_not_exist") == 404
    user = make.user()
    assert require_mutable_user(db, user.id).id == user.id


@pytest.mark.invariant("INV-IAM-05")
def test_erasure_receipt_key_is_a_domain_separated_sha256(make):
    first = subject_hash("user_abc")
    assert re.fullmatch(r"[0-9a-f]{64}", first)
    assert first == subject_hash("user_abc")
    assert first != subject_hash("user_abd")
    assert first != hashlib.sha256(b"user_abc").hexdigest()
    assert (
        first == hashlib.sha256(b"core-account-erasure:v1:user_abc").hexdigest()
    ), "the versioned namespace is part of the durable receipt identity"


@pytest.mark.invariant("INV-IAM-06")
def test_an_external_identity_maps_to_at_most_one_user(db, make):
    first = make.user()
    first.oauth_provider, first.provider_user_id = "github", "12345"
    db.commit()
    # Unlinked local users (NULL identity) may coexist.
    make.user()
    make.user()

    db.add(
        User(id="user_dup_identity", oauth_provider="github", provider_user_id="12345")
    )
    with pytest.raises(IntegrityError):
        db.commit()


def _user_update_body(payload):
    """Parse a JSON body exactly as FastAPI would for PUT /v1/users/{user_id}."""
    import inspect

    from src.api.entities_api.routers.users_router import update_user

    model = inspect.signature(update_user).parameters["user_update"].annotation
    return model.model_validate(payload)


@pytest.mark.invariant("INV-IAM-07")
def test_verification_and_privilege_never_change_through_self_service(db, make):
    from src.api.entities_api.routers.users_router import update_user

    user = make.user(email="person@example.invalid")
    update_user(
        user.id,
        _user_update_body({"email_verified": True, "is_admin": True}),
        db=db,
        auth_key=principal(user.id),
    )
    db.expire_all()
    stored = db.get(User, user.id)
    assert stored.email_verified is False and stored.is_admin is False


@pytest.mark.invariant("INV-IAM-07")
def test_a_non_admin_cannot_update_another_user(db, make):
    from src.api.entities_api.routers.users_router import update_user

    user, other = make.user(), make.user()
    status = http_status(
        update_user,
        other.id,
        _user_update_body({"full_name": "x"}),
        db=db,
        auth_key=principal(user.id),
    )
    assert status == 403


@pytest.mark.invariant("INV-IAM-09")
@gap("GAP-05", "PUT /v1/users/{id} answers 200 but persists nothing")
def test_a_permitted_profile_update_is_persisted_or_rejected_never_dropped(db, make):
    from src.api.entities_api.routers.users_router import update_user

    user = make.user()
    status = http_status(
        update_user,
        user.id,
        _user_update_body({"full_name": "Renamed Person"}),
        db=db,
        auth_key=principal(user.id),
    )
    db.expire_all()
    persisted = db.get(User, user.id).full_name == "Renamed Person"
    assert persisted or (status is not None and 400 <= status < 500), (
        f"update answered {status or 200} and stored full_name="
        f"{db.get(User, user.id).full_name!r}"
    )


@pytest.mark.invariant("INV-IAM-08")
@gap("GAP-10", "cross-tenant IDs answer 403, which confirms they exist")
def test_cross_tenant_access_is_indistinguishable_from_a_missing_id(db, make):
    from src.api.entities_api.services.runs_service import RunService

    owner, stranger = make.user(), make.user()
    run = make.run(owner, make.thread(owner), make.assistant(owner))
    service = RunService()

    missing = http_status(service.retrieve_run, "run_missing", user_id=stranger.id)
    foreign = http_status(service.retrieve_run, run.id, user_id=stranger.id)
    assert missing == 404
    assert (
        foreign == missing
    ), f"foreign run answered {foreign}, a missing one {missing}"


@pytest.mark.invariant("PI-02")
def test_erasure_first_quarantines_the_account_and_fences_every_admission_path(
    db, make
):
    from projectdavid_common import ValidationInterface
    from src.api.entities_api.services.account_erasure import begin_erasure
    from src.api.entities_api.services.erasure_state import erasure_state
    from src.api.entities_api.services.execution_ledger_service import (
        ExecutionLedgerService,
        LedgerConflict,
    )
    from src.api.entities_api.services.runs_service import RunService

    user, bystander = make.user(), make.user()
    keys = ApiKeyService(db)
    plain, _ = keys.create_key(user.id)
    _, protected = keys.create_key(user.id)
    keys.protect_existing_key(user.id, protected.prefix)
    bystander_plain, _ = keys.create_key(bystander.id)
    thread, assistant = make.thread(user), make.assistant(user)
    finished = make.run(user, thread, assistant, status="completed")
    user_id, thread_id = user.id, thread.id

    assert begin_erasure(user_id) == "pending"
    assert begin_erasure(user_id) == "pending"  # idempotent
    db.expire_all()
    assert erasure_state(db, user_id) == "pending"
    assert (
        db.query(ApiKey).filter(ApiKey.user_id == user_id, ApiKey.is_active).count()
        == 0
    )
    assert db.get(User, user_id) is not None  # quarantine deletes nothing yet

    # Every admission path now refuses new work for this account...
    with pytest.raises(HTTPException) as rejected:
        _authenticate(db, plain)
    assert rejected.value.status_code == 401
    request = ValidationInterface.RunCreate(
        id="run_x",
        assistant_id=assistant.id,
        thread_id=thread_id,
        created_at=0,
        expires_at=0,
        instructions="",
    )
    assert http_status(RunService().create_run, request, user_id=user_id) == 409
    with pytest.raises(LedgerConflict):
        ExecutionLedgerService().reserve_epoch(db, run_id=finished.id)
    db.rollback()
    # ...while other tenants are untouched.
    assert _authenticate(db, bystander_plain).user_id == bystander.id
