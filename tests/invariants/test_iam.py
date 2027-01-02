"""Identity & Access context: ApiKey, User, AccountErasure receipt."""

from __future__ import annotations

import ast
import asyncio
import functools
import hashlib
import hmac
import os
import re
import threading
from collections import OrderedDict
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from anyio import to_thread
from fastapi import HTTPException
from projectdavid_common import ValidationInterface
from projectdavid_orm import ApiKey, Assistant, Message, Scratchpad, Thread, User
from redis import Redis
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from src.api.entities_api.dependencies import get_api_key
from src.api.entities_api.services.admin_provisioning_service import (
    AdminProvisioningService,
)
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.services.assistants_service import AssistantService
from src.api.entities_api.services.erasure_state import (
    require_mutable_user,
    subject_hash,
)
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.services.scratchpad_resource_service import (
    ScratchpadResourceService,
)
from src.api.entities_api.services.scratchpad_service import ScratchpadService
from src.api.entities_api.services.threads_service import ThreadService

from invariant_support import answer, app_routes, http_status, principal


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
    ["missing", "too_short", "unknown", "revoked", "off", "expired", "erasure_pending"],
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
    elif scenario == "off":  # not expired: how a closed account leaves its keys
        key.is_active = False
        db.commit()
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


@pytest.mark.invariant("INV-IAM-03")
def test_an_administrator_ends_a_protected_key_for_good_and_no_other_key(
    db, make, administration
):
    user, other = make.user(), make.user()
    plain, prefix = _keys(db, user, protect=True)
    own_plain, own = _keys(db, user)
    _, foreign = _keys(db, other, protect=True)
    ask = administration()

    def end(caller, account, key):
        return caller("DELETE", account.id, step=f"/keys/{key}/protection").status_code

    # Nobody but an administrator, who names the account and its protected key.
    assert end(administration(is_admin=False), user, prefix) == 403
    for account, key in (
        (user, own),
        (user, foreign),
        (other, prefix),
        (user, "ea_none1"),
    ):
        assert end(ask, account, key) == 404
    assert _working_keys(db, user) == {prefix, own}
    assert _working_keys(db, other) == {foreign}

    # It is over at the next request, can be said again, and does not become a key of its owner.
    assert (end(ask, user, prefix), end(ask, user, prefix)) == (204, 204)
    assert http_status(_authenticate, db, plain) == 401
    assert _authenticate(db, own_plain).user_id == user.id
    assert _working_keys(db, user) == {own}
    listed = ApiKeyService(db).list_keys_for_user(user.id, include_inactive=True)
    assert [key.prefix for key in listed] == [own]

    # The Portal protects its next key, and the one that ended does not count as a second.
    _, renewed = _keys(db, user, protect=True)
    for key, state, others in ((renewed, "protected", 0), (prefix, "inactive", 1)):
        seen = ask("GET", user.id, step=f"/protected-resources?key_prefix={key}").json()
        assert (seen["key_state"], seen["other_protected_keys"]) == (state, others)


@pytest.mark.invariant("INV-IAM-03")
def test_an_administrator_alone_learns_which_protected_keys_of_an_account_work(
    db, make, administration
):
    """A Portal of a restored backup cannot name the keys that it made after the backup."""
    user, other = make.user(), make.user()
    (_, ended), (_, first), (_, off), (_, expired), (_, second) = (
        _keys(db, user, protect=True) for _ in range(5)
    )
    _, own = _keys(db, user)
    _keys(db, other, protect=True)
    ask = administration()
    assert ApiKeyService(db).revoke_key(user.id, ended, protected=True)
    stored = {key.prefix: key for key in db.scalars(select(ApiKey))}
    stored[off].is_active = False
    stored[expired].expires_at = datetime.utcnow() - timedelta(seconds=1)
    db.commit()

    def seen(caller, account):
        answer = caller("GET", account, step="/keys/protection")
        return answer.status_code, answer.json()

    assert seen(ask, user.id) == (200, {"user_id": user.id, "keys": [first, second]})
    assert seen(ask, "user_none") == (200, {"user_id": "user_none", "keys": []})
    assert seen(administration(is_admin=False), user.id)[0] == 403
    assert _working_keys(db, user) == {first, expired, second, own}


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


def _body_status(payload):
    """422 when FastAPI refuses the body (it never reaches the route), else None."""
    from pydantic import ValidationError

    try:
        _user_update_body(payload)
    except ValidationError:
        return 422
    return None


def _stored_user(db, user_id):
    db.expire_all()
    return db.get(User, user_id)


@pytest.mark.invariant("INV-IAM-07")
def test_verification_and_privilege_never_change_through_self_service(db, make):
    from src.api.entities_api.routers.users_router import update_user

    user = make.user(email="person@example.invalid")
    own = principal(user.id)

    # The address and its verification identify the account to the sign-in flows: a user who
    # tries to change either is refused, and nothing is stored.
    for body in (
        {"email_verified": True},
        {"email": "someone.else@example.invalid"},
        {"email": "someone.else@example.invalid", "email_verified": True},
    ):
        status = http_status(
            update_user, user.id, _user_update_body(body), db=db, auth_key=own
        )
        assert status == 403, (body, status)
    # Privilege is not a profile field at all, so FastAPI refuses the body before the route.
    assert _body_status({"is_admin": True}) == 422
    assert _body_status({"email_verified": True, "is_admin": True}) == 422
    stored = _stored_user(db, user.id)
    assert (stored.email, stored.email_verified, stored.is_admin) == (
        "person@example.invalid",
        False,
        False,
    )

    # Repeating what is stored is not a change, so a client that sends its whole profile back
    # is not refused.
    whole_profile = _user_update_body(
        {
            "email": "person@example.invalid",
            "email_verified": False,
            "full_name": "Person",
        }
    )
    assert http_status(update_user, user.id, whole_profile, db=db, auth_key=own) is None
    assert _stored_user(db, user.id).full_name == "Person"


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


@pytest.mark.invariant("INV-IAM-09")
@pytest.mark.parametrize(
    "field,value",
    [
        ("full_name", "Renamed Person"),
        ("given_name", "Renamed"),
        ("family_name", "Person"),
        ("picture_url", "https://images.example.invalid/person.png"),
    ],
)
def test_every_profile_field_a_user_may_send_is_stored(db, make, field, value):
    from src.api.entities_api.routers.users_router import update_user

    user = make.user()
    before = _stored_user(db, user.id).updated_at
    answer = update_user(
        user.id,
        _user_update_body({field: value}),
        db=db,
        auth_key=principal(user.id),
    )
    assert getattr(answer, field) == value
    stored = _stored_user(db, user.id)
    assert getattr(stored, field) == value
    assert stored.updated_at >= before
    # Sending null clears the field instead of being dropped.
    update_user(
        user.id,
        _user_update_body({field: None}),
        db=db,
        auth_key=principal(user.id),
    )
    assert getattr(_stored_user(db, user.id), field) is None


@pytest.mark.invariant("INV-IAM-09")
@pytest.mark.parametrize(
    "field",
    [
        "name",
        "is_admin",
        "id",
        "oauth_provider",
        "provider_user_id",
        "created_at",
    ],
)
def test_a_field_the_profile_does_not_have_is_refused_not_dropped(field):
    assert _body_status({field: True if field == "is_admin" else "x"}) == 422


@pytest.mark.invariant("INV-IAM-09")
@pytest.mark.parametrize(
    "field,width",
    [
        ("full_name", 255),
        ("given_name", 128),
        ("family_name", 128),
        ("email", 255),
        ("picture_url", 2048),
    ],
)
def test_a_value_longer_than_its_column_is_refused_not_cut(field, width):
    assert _body_status({field: "x" * width}) is None
    assert _body_status({field: "x" * (width + 1)}) == 422


@pytest.mark.invariant("INV-IAM-09")
def test_the_service_refuses_a_field_that_is_not_a_profile_column(db, make):
    from pydantic import BaseModel
    from src.api.entities_api.services.user_service import UserService

    class AnyField(BaseModel):
        is_admin: bool

    user = make.user()
    status = http_status(UserService().update_user, user.id, AnyField(is_admin=True))
    assert status == 422
    assert _stored_user(db, user.id).is_admin is False


@pytest.mark.invariant("INV-IAM-09")
def test_an_administrator_changes_an_email_and_a_new_address_is_unverified(db, make):
    from src.api.entities_api.routers.users_router import update_user

    admin = make.user(is_admin=True)
    user = make.user(email="old@example.invalid")
    taken = make.user(email="taken@example.invalid")
    user.email_verified = True
    db.commit()
    as_admin = principal(admin.id)

    # A new address another account holds is a conflict, and nothing changes.
    clash = _user_update_body({"email": taken.email})
    assert http_status(update_user, user.id, clash, db=db, auth_key=as_admin) == 409
    assert _stored_user(db, user.id).email == "old@example.invalid"

    # A new address is unverified unless the same update says otherwise.
    moved = _user_update_body({"email": "new@example.invalid"})
    assert http_status(update_user, user.id, moved, db=db, auth_key=as_admin) is None
    stored = _stored_user(db, user.id)
    assert (stored.email, stored.email_verified) == ("new@example.invalid", False)

    verified = _user_update_body(
        {"email": "verified@example.invalid", "email_verified": True}
    )
    assert http_status(update_user, user.id, verified, db=db, auth_key=as_admin) is None
    stored = _stored_user(db, user.id)
    assert (stored.email, stored.email_verified) == ("verified@example.invalid", True)

    # The flag alone is the administrator's to set as well, and the address stays.
    unverify = _user_update_body({"email_verified": False})
    assert http_status(update_user, user.id, unverify, db=db, auth_key=as_admin) is None
    stored = _stored_user(db, user.id)
    assert (stored.email, stored.email_verified) == ("verified@example.invalid", False)

    # Repeating the address keeps its verification.
    user.email_verified = True
    db.commit()
    same = _user_update_body({"email": "verified@example.invalid"})
    assert http_status(update_user, user.id, same, db=db, auth_key=as_admin) is None
    assert _stored_user(db, user.id).email_verified is True


@pytest.mark.invariant("INV-IAM-08")
def test_cross_tenant_access_is_indistinguishable_from_a_missing_id(db, make):
    """GAP-10, closed: another tenant's run answers exactly as a missing one does.

    The same proof for threads, messages, assistants and files sits with each of them
    (test_conversation, test_assistants, test_runs, test_knowledge): the status is 404 and
    the words are the same, so no call confirms that a foreign id exists.
    """
    from src.api.entities_api.services.runs_service import RunService

    owner, stranger = make.user(), make.user()
    run = make.run(owner, make.thread(owner), make.assistant(owner))
    service = RunService()

    missing = answer(
        service.retrieve_run, "run_missing", user_id=stranger.id, asked=("run_missing",)
    )
    foreign = answer(service.retrieve_run, run.id, user_id=stranger.id, asked=(run.id,))
    assert missing == (404, "Run not found")
    assert (
        foreign == missing
    ), f"foreign run answered {foreign}, a missing one {missing}"


@pytest.mark.invariant("INV-IAM-08")
def test_the_inference_route_tells_nobody_whether_a_run_that_is_not_theirs_exists(
    db, make
):
    from src.api.entities_api.routers.inference_router import (
        StatefulCompletionRequest,
        completions,
    )

    owner, stranger = make.user(), make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant)
    keys = ApiKeyService(db)
    owner_key, stranger_key = (
        keys.create_key(owner.id)[0],
        keys.create_key(stranger.id)[0],
    )
    asked = (run.id, "run_missing")

    def ask(run_id, key):
        # The model names no provider, so a request that passes every guard stops at the
        # model check: nothing here ever reaches an inference backend.
        request = StatefulCompletionRequest(
            model="invariant/unroutable-model",
            thread_id=thread.id,
            message_id="message_any",
            run_id=run_id,
            assistant_id=assistant.id,
            stream=False,
        )
        return completions(request, redis=MagicMock(spec=Redis), project_api_key=key)

    # A caller with a key of their own is told what a missing run is told, in the same words.
    missing = answer(ask, "run_missing", stranger_key, asked=asked)
    assert missing == (404, "Run not found")
    assert answer(ask, run.id, stranger_key, asked=asked) == missing

    # A caller who has not proved who they are is told nothing about the run either: the
    # credential is checked before the run is looked up.
    for credential in (None, "ea_malformed"):
        unknown = answer(ask, "run_missing", credential, asked=asked)
        assert unknown[0] == 401
        assert answer(ask, run.id, credential, asked=asked) == unknown

    # The run's owner passes the guard and meets the model check.
    assert answer(ask, run.id, owner_key, asked=asked)[0] == 422


# Routes whose path names a resource the walk below cannot create without the services the suite
# replaces. Each route is listed by name, with the proof that covers it, so a new route that takes
# the same kind of parameter is not excused by an old one.
_MCP = "an MCP registration: INV-TOL-03"
_PROVIDER_KEY = "a provider key, which needs the credential keys: INV-INF-05"
UNWALKED_ROUTES = {
    "/v1/usage/attempts/{attempt_id}": (
        "an inference attempt (503 while accounting is off): INV-INF-02, INV-INF-03"
    ),
    "/v1/mcp/servers/{server_id}": _MCP,
    "/v1/mcp/servers/{server_id}/credential": _MCP,
    "/v1/mcp/servers/{server_id}/tools": _MCP,
    "/v1/mcp/servers/{server_id}/aws-role": "the AWS role of an MCP registration: INV-TOL-18",
    "/v1/mcp/servers/{server_id}/sign-in": "a sign-in to an MCP registration: INV-TOL-21",
    "/v1/provider-keys/{provider_key_id}": _PROVIDER_KEY,
    "/v1/coding/network-credentials/{host}": (
        "a network credential, found by its owner and host (no identifier to guess): INV-COD-29"
    ),
    "/v1/git/repositories/{owner}/{name}/branches": (
        "a repository by its name on the git host, where its account decides: INV-COD-61"
    ),
}

# Routes whose body or query the walk cannot invent from the published schema.
WALK_SHAPES = {
    ("POST", "/v1/assistants/{assistant_id}/mcp-tools"): {
        "json": {"server_id": "srv_x", "tools": ["t"]}
    },
    ("DELETE", "/v1/assistants/{assistant_id}/mcp-tools"): {
        "json": {"server_id": "srv_x", "tools": ["t"]}
    },
    ("POST", "/v1/vector-stores/{vector_store_id}/vectors"): {
        "json": {"texts": ["x"], "vectors": [[0.5]], "metadata": [{}]}
    },
    ("POST", "/v1/vector-stores/{vector_store_id}/search"): {
        "json": {"query_vector": [0.5]}
    },
    ("DELETE", "/v1/vector-stores/{vector_store_id}/files"): {
        "params": {"file_path": "x"}
    },
    ("GET", "/v1/admin/users/{target_user_id}/protected-resources"): {
        "params": {"key_prefix": "x"}
    },
}


class _NoStore:
    """The file store the suite never connects to."""

    def __init__(self, *args, **kwargs):
        pass


def _example(spec, schema, depth=0):
    """A value that the published schema accepts, from its required fields only."""
    while "$ref" in schema:
        node = spec
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part]
        schema = node
    if "anyOf" in schema:
        options = [o for o in schema["anyOf"] if o.get("type") != "null"]
        return _example(spec, options[0], depth + 1) if options else None
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        properties, required = schema.get("properties", {}), schema.get("required", [])
        if depth > 3:
            return {}
        return {
            key: _example(spec, properties[key], depth + 1)
            for key in required
            if key in properties
        }
    return {"array": [], "integer": 1, "number": 1.0, "boolean": True}.get(kind, "x")


@pytest.mark.invariant("INV-IAM-08")
def test_every_route_that_names_a_resource_answers_a_foreign_id_like_a_missing_one(
    db, make, monkeypatch
):
    """GAP-10's proof, over the whole route table instead of one service at a time.

    A second tenant calls every route that has a path parameter, once with the id of a
    resource the first tenant owns and once with an id that does not exist. The two answers
    must be the same, in status and in words, so that no route confirms a foreign id. A route
    that is added with a kind of path parameter this walk cannot fill fails here until the walk
    learns to create it, or the parameter is listed with the proof that covers it.
    """
    import importlib
    import secrets
    import time

    from fastapi.testclient import TestClient
    from projectdavid_orm import Message, VectorStore
    from projectdavid_orm.enums import StatusEnum
    from sqlalchemy import MetaData
    from src.api.entities_api.services import agent_memory
    from src.api.entities_api.services.sandbox_billing_service import (
        SandboxBillingService,
        sandbox_billing_sessions_table,
    )
    from src.api.entities_api.services.tool_invocation_service import (
        ToolInvocationService,
        tool_invocation_attempts_table,
    )

    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    monkeypatch.setattr(
        importlib.import_module("projectdavid_services.services.file_service"),
        "SambaClient",
        _NoStore,
    )

    owner, stranger = make.user(), make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant)
    store = VectorStore(
        id=f"vs_{secrets.token_hex(6)}",
        name="private",
        user_id=owner.id,
        collection_name=f"col_{secrets.token_hex(6)}",
        vector_size=8,
        distance_metric="Cosine",
        status=StatusEnum.active,
        file_count=3,
    )
    message = Message(
        id=f"message_{secrets.token_hex(6)}",
        thread_id=thread.id,
        role="user",
        content="private",
        sender_id=owner.id,
        created_at=int(time.time()),
        status="completed",
        object="thread.message",
    )
    db.add_all([store, message])
    db.commit()
    key_prefix = ApiKeyService(db).create_key(owner.id)[1].prefix
    attempt_id = secrets.token_hex(16)
    tool_invocation_attempts_table(MetaData()).create(db.get_bind())
    ToolInvocationService.create_pending(
        db,
        attempt_id=attempt_id,
        owner_user_id=owner.id,
        tool_name="file_search",
        run_id=run.id,
        thread_id=thread.id,
        assistant_id=assistant.id,
        action_id=make.action(run).id,
    )
    db.commit()
    session_id = secrets.token_hex(16)
    sandbox_billing_sessions_table(MetaData()).create(db.get_bind())
    SandboxBillingService.create_pending(
        db,
        session_id=session_id,
        owner_user_id=owner.id,
        run_id=run.id,
        attempt_id="attempt_walk",
        max_seconds=60,
    )
    db.commit()
    memory_id = f"mem_{secrets.token_hex(6)}"
    db.execute(
        agent_memory.memories.insert().values(
            id=memory_id,
            user_id=owner.id,
            partition_key="account",
            content="private",
            created_at_us=1,
        )
    )
    db.commit()
    foreign = {
        "memory_id": memory_id,
        "thread_id": thread.id,
        "assistant_id": assistant.id,
        "run_id": run.id,
        "action_id": make.action(run).id,
        "file_id": make.file(owner).id,
        "message_id": message.id,
        "vector_store_id": store.id,
        "scratchpad_id": thread.id,
        "user_id": owner.id,
        "target_user_id": owner.id,
        "key_prefix": key_prefix,
        "attempt_id": attempt_id,
        "session_id": session_id,
    }
    missing = {
        name: "ea_nokey0" if name == "key_prefix" else f"{value.split('_')[0]}_missing0"
        for name, value in foreign.items()
    }
    missing["attempt_id"] = "0" * 32  # well formed, so that only the lookup could tell
    missing["session_id"] = "0" * 32

    caller = principal(stranger.id)
    caller.prefix = "ea_stran"  # what the admin routes write to their log
    app.dependency_overrides[get_api_key] = lambda: caller
    client = TestClient(app, raise_server_exceptions=False)
    spec = app.openapi()
    spoken = {value for ids in (foreign, missing) for value in ids.values()}

    def ask(method, path, ids):
        shape = WALK_SHAPES.get((method, path), {})
        url = path
        for name in re.findall(r"{([^}:]+)", path):
            url = re.sub(r"{" + name + r"[^}]*}", ids[name], url)
        operation = spec["paths"][path][method.lower()]
        content = operation.get("requestBody", {}).get("content", {})
        body = shape.get("json")
        if body is None and "application/json" in content:
            body = _example(spec, content["application/json"]["schema"])
        reply = client.request(method, url, json=body, params=shape.get("params"))
        text = reply.text
        for value in sorted(spoken, key=len, reverse=True):
            text = text.replace(value, "<id>")
        return reply.status_code, text

    walked, unwalked = {}, set()
    for route in app_routes(app):
        path = getattr(route, "path", "")
        names = re.findall(r"{([^}:]+)", path)
        if not names:
            continue
        if path in UNWALKED_ROUTES:
            unwalked.add(path)
            continue
        assert set(names) <= set(foreign), f"{path}: the walk cannot fill {names}"
        for method in sorted(set(route.methods) - {"HEAD", "OPTIONS"}):
            walked[(method, path)] = (
                ask(method, path, foreign),
                ask(method, path, missing),
            )

    # the same answer, in status and in words, for a foreign id and for a missing one
    different = {key: pair for key, pair in walked.items() if pair[0] != pair[1]}
    assert different == {}

    def decided(reply):
        status, text = reply
        return status in (403, 404) or (status == 200 and '"data":[]' in text)

    # a route that answers with neither refusal nor an empty list was not judged: it would
    # pass this test without being proved, so none may remain
    undecided = {key: pair[0] for key, pair in walked.items() if not decided(pair[0])}
    assert undecided == {}
    assert len(walked) >= 60, len(walked)
    assert unwalked == set(UNWALKED_ROUTES), sorted(set(UNWALKED_ROUTES) - unwalked)
    # the ledger of platform tool calls is an administrator's: nothing is looked up for others
    assert walked["GET", "/v1/tool-invocations/{attempt_id}"][0][0] == 403
    # and so is the record of billed sandbox time
    assert walked["GET", "/v1/sandbox-billing/{session_id}"][0][0] == 403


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


# --- INV-IAM-11: a key check holds up nobody else ------------------------------------------------


@functools.lru_cache(maxsize=1)
def _core():
    import importlib

    return importlib.import_module("src.api.entities_api.app").create_app(init_db=False)


@pytest.mark.invariant("INV-IAM-11")
def test_another_request_is_answered_while_a_key_is_checked(db, make, monkeypatch):
    """The hash of the key ends only when another request has had its answer.

    On the event loop it never would: the loop that should answer is the one that computes.
    """
    user = make.user()
    plain, _ = ApiKeyService(db).create_key(user.id)
    checking, answered, freed = threading.Event(), threading.Event(), []

    def held(key, presented):
        checking.set()
        freed.append(answered.wait(timeout=5))
        return presented == plain

    monkeypatch.setattr(ApiKey, "verify_key", held)

    async def scenario():
        transport = httpx.ASGITransport(app=_core())
        async with httpx.AsyncClient(
            transport=transport, base_url="http://core"
        ) as http:
            checked = asyncio.create_task(
                http.get("/v1/auth/validate-key", headers={"X-API-Key": plain})
            )
            while not checking.is_set():
                await asyncio.sleep(0.001)
            other = await http.get("/")
            answered.set()
            return other, await checked

    other, checked = asyncio.run(scenario())
    assert freed == [True]
    assert other.status_code == 200
    assert (checked.status_code, checked.json()["user_id"]) == (200, user.id)


@pytest.mark.invariant("INV-IAM-11")
@pytest.mark.parametrize(
    "scenario, status",
    [("valid", 200), ("wrong", 401), ("expired", 401), ("erasure_pending", 401)],
)
def test_no_part_of_a_key_check_runs_on_the_event_loop(
    engine, db, make, monkeypatch, scenario, status
):
    """Neither the hash nor one statement: a wait for the database holds the loop up too."""
    user = make.user()
    plain, key = ApiKeyService(db).create_key(user.id)
    if scenario == "wrong":
        plain = plain[:8] + "Z" * (len(plain) - 8)
    elif scenario == "expired":
        key.expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    elif scenario == "erasure_pending":
        make.receipt(user, "pending")

    places = []
    verify = ApiKey.verify_key

    def hashed(key, presented):
        places.append(("hash", threading.get_ident()))
        return verify(key, presented)

    @event.listens_for(engine, "before_cursor_execute")
    def _statement(*_):
        places.append(("statement", threading.get_ident()))

    monkeypatch.setattr(ApiKey, "verify_key", hashed)

    async def ask():
        transport = httpx.ASGITransport(app=_core())
        async with httpx.AsyncClient(
            transport=transport, base_url="http://core"
        ) as http:
            reply = await http.get(
                "/v1/auth/validate-key", headers={"X-API-Key": plain}
            )
        return threading.get_ident(), reply.status_code

    loop, answered = asyncio.run(ask())
    assert answered == status
    assert {what for what, _ in places} == {"hash", "statement"}
    assert loop not in {thread for _, thread in places}


@pytest.mark.invariant("INV-IAM-11")
def test_a_burst_of_key_checks_takes_no_thread_and_no_connection_from_the_rest(
    engine, session_factory, db, make, monkeypatch
):
    """At most as many checks at once as there are processors; the requests that wait for theirs
    hold nothing that a route or a Run needs."""
    from src.api.entities_api import dependencies

    assert 1 <= dependencies.KEY_CHECKS_AT_ONCE <= min(os.cpu_count() or 1, 8)
    monkeypatch.setattr(dependencies, "KEY_CHECKS_AT_ONCE", 2)

    user = make.user()
    plain, _ = ApiKeyService(db).create_key(user.id)
    owner = user.id
    db.rollback()
    idle = engine.pool.checkedout()
    ended, counting, running, peak = threading.Event(), threading.Lock(), [], []

    def held(key, presented):
        with counting:
            running.append(key.id)
            peak.append(len(running))
        ended.wait(timeout=5)
        with counting:
            running.pop()
        return presented == plain

    monkeypatch.setattr(ApiKey, "verify_key", held)

    async def one():
        with session_factory() as own:
            return (await get_api_key(api_key_header=plain, db=own)).user_id

    async def scenario():
        checks = [asyncio.create_task(one()) for _ in range(6)]
        while len(running) < 2:
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.2)  # the other four had every chance to start
        shared = to_thread.current_default_thread_limiter()
        held_now = (
            len(running),
            engine.pool.checkedout() - idle,
            shared.borrowed_tokens,
        )
        ended.set()
        return held_now, await asyncio.gather(*checks)

    held_now, owners = asyncio.run(scenario())
    assert held_now == (2, 2, 0)
    assert owners == [owner] * 6
    assert max(peak) == 2


# --- INV-IAM-12: what a process remembers of the keys it has checked -------------------------------


@pytest.fixture
def seen(monkeypatch):
    """A process that has seen no key yet. ``seen.hashed`` names the key of each hash it computes."""
    from src.api.entities_api import dependencies

    monkeypatch.setattr(dependencies, "_matched", OrderedDict())
    hashed, verify = [], ApiKey.verify_key

    def counted(row, presented):
        hashed.append(row.id)
        return verify(row, presented)

    monkeypatch.setattr(ApiKey, "verify_key", counted)
    return SimpleNamespace(process=dependencies, hashed=hashed)


@pytest.mark.invariant("INV-IAM-12")
def test_a_process_computes_the_hash_of_a_key_once(db, make, seen, monkeypatch):
    """The hash takes a fifth of a second of a processor, and a page of a console presents its key
    ten times."""
    monkeypatch.setattr(seen.process, "KEYS_REMEMBERED", 2)
    (one, first), (two, second), (three, third) = (
        ApiKeyService(db).create_key(make.user().id) for _ in range(3)
    )
    for plain, key in ((one, first), (one, first), (two, second), (two, second), (one, first)):
        assert _authenticate(db, plain).id == key.id
    assert seen.hashed == [first.id, second.id]

    # It remembers a bounded number; the one that was not presented for longest goes.
    for plain, key in ((three, third), (one, first), (three, third)):
        assert _authenticate(db, plain).id == key.id
    assert seen.hashed == [first.id, second.id, third.id]
    assert _authenticate(db, two).id == second.id
    assert seen.hashed == [first.id, second.id, third.id, second.id]


@pytest.mark.invariant("INV-IAM-12")
def test_only_the_key_that_matched_is_let_in_without_its_hash(db, make, seen):
    plain, key = ApiKeyService(db).create_key(make.user().id)
    others, other = ApiKeyService(db).create_key(make.user().id)
    wrong = plain[:8] + "Z" * (len(plain) - 8)

    # The first characters find the row, and its hash decides, whatever was checked before.
    for _ in range(2):
        assert http_status(_authenticate, db, wrong) == 401
    for right, row in ((plain, key), (others, other)):
        assert _authenticate(db, right).id == row.id
    for _ in range(2):
        assert http_status(_authenticate, db, wrong) == 401
        assert http_status(_authenticate, db, plain + "x") == 401
        assert http_status(_authenticate, db, plain[:8] + others[8:]) == 401
    assert seen.hashed == [key.id] * 3 + [other.id] + [key.id] * 6

    # A wrong one makes nobody forget the right one.
    assert _authenticate(db, plain).id == key.id
    assert len(seen.hashed) == 10


@pytest.mark.invariant("INV-IAM-12")
@pytest.mark.parametrize("change", ["revoked", "expired", "erasure_pending", "replaced"])
def test_a_change_of_a_remembered_key_counts_at_the_next_request(db, make, seen, change):
    plain, key = ApiKeyService(db).create_key(make.user().id)
    for _ in range(2):
        _authenticate(db, plain)
    assert seen.hashed == [key.id]

    if change == "revoked":
        assert ApiKeyService(db).revoke_key(key.user_id, key.prefix)
    elif change == "expired":
        key.expires_at = datetime.utcnow() - timedelta(seconds=1)
    elif change == "erasure_pending":
        make.receipt(SimpleNamespace(id=key.user_id), "pending")
    elif change == "replaced":
        # another key behind the same prefix: the row's hash is not the one that was checked
        key.hashed_key = ApiKey.hash_key(plain + "x")
    db.commit()

    assert http_status(_authenticate, db, plain) == 401


@pytest.mark.invariant("INV-IAM-12")
def test_what_a_process_remembers_of_a_key_says_nothing_of_it(db, make, seen):
    plain, key = ApiKeyService(db).create_key(make.user().id)
    _authenticate(db, plain)

    (stored, fingerprint), = seen.process._matched.items()
    assert stored == key.hashed_key and len(fingerprint) == 32
    # Whoever reads it cannot try out keys with it: that takes a secret of this process.
    for known in (b"", key.hashed_key.encode(), key.prefix.encode()):
        assert fingerprint != hmac.digest(known, plain.encode(), "sha256")
    assert fingerprint != hashlib.sha256(plain.encode()).digest()
    assert len(seen.process._fingerprint_secret) == 32


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _called_by(function):
    """The names that a function calls in its own body, not in the functions it defines."""
    names, left = set(), list(ast.iter_child_nodes(function))
    while left:
        node = left.pop()
        if isinstance(node, (*_FUNCTIONS, ast.Lambda)):
            continue
        if isinstance(node, ast.Call):
            called = node.func
            names.add(getattr(called, "attr", None) or getattr(called, "id", None))
        left.extend(ast.iter_child_nodes(node))
    return names


@pytest.mark.invariant("INV-IAM-11")
def test_no_coroutine_of_core_computes_the_hash_of_a_key(code_root):
    """The rule for the code to come: whatever makes or verifies the hash of a key, and every
    function that calls it, is a plain function, which a route runs in a worker thread. A
    coroutine reaches one only by handing it to a thread, never by a call of its own."""
    root = code_root / "apps/core/src/api"
    functions = [
        (f"{path.relative_to(root).as_posix()}::{node.name}", node, _called_by(node))
        for path in sorted(root.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text("utf-8-sig")))
        if isinstance(node, _FUNCTIONS)
    ]
    slow, found = {"verify_key", "hash_key"}, None
    while found != slow:
        found = set(slow)
        slow |= {
            node.name
            for _, node, called in functions
            if isinstance(node, ast.FunctionDef) and called & slow
        }

    reached = {name: node for name, node, called in functions if called & slow}
    assert [n for n, f in reached.items() if isinstance(f, ast.AsyncFunctionDef)] == []
    # the walk is not vacuous: the two applications' key checks and the route that makes a key
    assert {
        "entities_api/dependencies.py::_is_key_of",
        "entities_api/dependencies.py::_check_api_key",
        "training/dependencies.py::get_current_user_id",
        "entities_api/routers/api_key_router.py::create_api_key",
    } <= set(reached)


# --- INV-IAM-15: no external account yields an administrator's credential ----------------------


@pytest.mark.invariant("INV-IAM-15")
@pytest.mark.parametrize("found_by", ["email", "reference"])
def test_provisioning_never_gives_the_credential_of_an_administrator(db, make, found_by):
    """GAP-158: provisioning an external account with an administrator's email address returned a
    full administrator key and renamed the account."""
    admin = make.user(is_admin=True, email="root@example.invalid")
    admin.full_name = "Root"
    if found_by == "reference":
        admin.oauth_provider = AdminProvisioningService.PROVIDER
        admin.provider_user_id = "usr_root"
    db.commit()
    admin_id = admin.id
    email = "root" if found_by == "email" else "else"
    reference = "usr_root" if found_by == "reference" else "usr_new"

    status = http_status(
        AdminProvisioningService(db).ensure_user_api_key,
        email=f"{email}@example.invalid",
        full_name="Someone Else",
        external_reference=reference,
        key_name="portal",
    )

    assert status == 409
    db.expire_all()
    kept = db.get(User, admin_id)
    assert (kept.full_name, kept.email) == ("Root", "root@example.invalid")
    assert db.scalars(select(ApiKey).where(ApiKey.user_id == admin_id)).all() == []


# --- INV-IAM-04: every write that a request makes takes the fence ------------------------------


def _held(db):
    """Every row that the writes below could make, change or remove."""
    db.expire_all()
    tables = [
        Assistant.__table__,
        Assistant.users.property.secondary,
        Thread.__table__,
        Thread.participants.property.secondary,
        Message.__table__,
        Scratchpad.__table__,
    ]
    return [sorted(map(repr, db.execute(select(table)).all())) for table in tables]


@pytest.mark.invariant("INV-IAM-04")
def test_no_write_of_an_account_under_erasure_is_admitted(db, make, session_factory):
    """GAP-157: the writes of assistants, threads, messages and scratchpads took no fence, so
    one that was still on its way when the quarantine committed changed the account."""
    validator = ValidationInterface()
    owner, friend = make.user(), make.user()
    thread, other = make.thread(owner), make.thread(owner)
    assistant = make.assistant(owner, shared_with=[friend])
    pads = ScratchpadResourceService(session_factory=session_factory)
    pad = pads.create_scratchpad(
        validator.ScratchpadCreate(thread_id=thread.id), user_id=owner.id
    )
    threads, assistants, messages = ThreadService(), AssistantService(), MessageService()
    body = validator.MessageCreate(
        thread_id=thread.id, assistant_id=assistant.id, role="user", content="more"
    )
    message = messages.create_message(body, user_id=owner.id)
    make.receipt(owner, "pending")
    me, friend_id, mine, spare = owner.id, friend.id, thread.id, other.id
    its = assistant.id
    before = _held(db)

    writes = {
        "assistant create": lambda: assistants.create_assistant(
            validator.AssistantCreate(name="n", model="m"), me
        ),
        "assistant update": lambda: assistants.update_assistant(
            its, validator.AssistantUpdate(name="n"), me
        ),
        "assistant delete": lambda: assistants.delete_assistant(its, me),
        "share": lambda: assistants.associate_assistant_with_user(
            friend_id, its, actor_user_id=me
        ),
        "unshare": lambda: assistants.disassociate_assistant_from_user(
            friend_id, its, actor_user_id=me
        ),
        "thread create": lambda: threads.create_thread(validator.ThreadCreate(), me),
        "thread update": lambda: threads.update_thread(
            mine, validator.ThreadUpdate(meta_data={"a": 1}), me
        ),
        "thread metadata": lambda: threads.update_thread_metadata(mine, {"a": 1}, me),
        "thread delete": lambda: threads.delete_thread(mine, me),
        "message": lambda: messages.create_message(body, user_id=me),
        "tool output": lambda: messages.submit_tool_output(body, user_id=me),
        "reply": lambda: messages.save_assistant_message_chunk(
            mine, "r", "assistant", its, me, is_last_chunk=True, user_id=me
        ),
        "message delete": lambda: messages.delete_message(message.id, me),
        "scratchpad create": lambda: pads.create_scratchpad(
            validator.ScratchpadCreate(thread_id=spare), user_id=me
        ),
        "scratchpad ensure": lambda: pads.ensure_scratchpad_for_thread(
            spare, user_id=me
        ),
        "scratchpad update": lambda: pads.update_scratchpad(
            pad.id, validator.ScratchpadUpdate(meta_data={"a": 1}), user_id=me
        ),
        "scratchpad delete": lambda: pads.delete_record(pad.id, user_id=me),
    }
    for name, write in writes.items():
        assert http_status(write) == 409, name
    assert _held(db) == before


@pytest.mark.invariant("INV-IAM-04")
def test_an_account_under_erasure_is_not_named_by_another_accounts_write(db, make):
    validator = ValidationInterface()
    owner, leaving, stranger = make.user(), make.user(), make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    make.receipt(leaving, "pending")
    me, them, mine, its = owner.id, leaving.id, thread.id, assistant.id
    before = _held(db)

    writes = {
        "thread create": lambda: ThreadService().create_thread(
            validator.ThreadCreate(participant_ids=[them]), me
        ),
        "thread update": lambda: ThreadService().update_thread(
            mine, validator.ThreadUpdate(participant_ids=[them]), me
        ),
        "share": lambda: AssistantService().associate_assistant_with_user(
            them, its, actor_user_id=me
        ),
        "assistant update": lambda: AssistantService().update_assistant(
            its, validator.AssistantUpdate(users=[them]), me
        ),
    }
    for name, write in writes.items():
        assert http_status(write) == 409, name
    assert _held(db) == before
    # a stranger is told what a missing assistant is told, not that the user is leaving
    assert (
        http_status(
            AssistantService().associate_assistant_with_user,
            them,
            its,
            actor_user_id=stranger.id,
        )
        == 404
    )


class _NoteCache:
    """Redis as the scratchpad's data plane uses it; ``during`` runs inside a write."""

    def __init__(self, during):
        self.kept, self.during = [], during

    async def set_content(self, *, owner_id, scratchpad_id, content):
        self.kept.append(content)
        self.during()
        return {"content": content, "updated_at": 1.0}

    async def append_entry(self, *, owner_id, scratchpad_id, content):
        self.kept.append(content)
        self.during()
        return {"content": content, "created_at": 1.0}

    async def clear_content(self, *, owner_id, scratchpad_id):
        self.kept.clear()

    clear_entries = clear_content


@pytest.mark.invariant("INV-IAM-04")
@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize("write", ["set_content", "append_entry"])
def test_nothing_stays_that_is_written_to_a_scratchpad_of_an_account_under_erasure(
    db, make, session_factory, when, write
):
    validator = ValidationInterface()
    owner = make.user()
    thread = make.thread(owner)
    pads = ScratchpadResourceService(session_factory=session_factory)
    pad = pads.create_scratchpad(
        validator.ScratchpadCreate(thread_id=thread.id), user_id=owner.id
    )

    def quarantine():
        make.receipt(owner, "pending")

    cache = _NoteCache(during=quarantine if when == "during" else lambda: None)
    if when == "before":
        quarantine()
    service = ScratchpadService(cache=cache, resource_service=pads)

    note = getattr(service, write)(pad.id, "words", user_id=owner.id)

    assert http_status(asyncio.run, note) == 409
    assert cache.kept == []


# --- INV-IAM-18: an administrator closes and opens the access of an account --------------------


def _administration(db, make, *, is_admin=True):
    """The administration routes as a client of this caller sees them."""
    from fastapi.testclient import TestClient

    caller = make.user(is_admin=is_admin)
    app = _core()

    def ask(method, user_id, path="", *, step="/access", **kwargs):
        app.dependency_overrides[get_api_key] = lambda: principal(caller.id)
        with TestClient(app) as client:
            reply = client.request(
                method, f"/v1/admin/users/{user_id}{step}{path}", **kwargs
            )
        db.expire_all()
        return reply

    ask.caller = caller
    return ask


@pytest.fixture
def administration(db, make):
    yield lambda **kwargs: _administration(db, make, **kwargs)
    _core().dependency_overrides.pop(get_api_key, None)


def _keys(db, user, *, protect=False):
    service = ApiKeyService(db)
    plain, key = service.create_key(user.id)
    if protect:
        service.protect_existing_key(user.id, key.prefix)
    return plain, key.prefix


def _working_keys(db, user):
    return set(
        db.scalars(
            select(ApiKey.prefix).where(ApiKey.user_id == user.id, ApiKey.is_active)
        )
    )


@pytest.mark.invariant("INV-IAM-18")
def test_closing_an_account_turns_off_its_keys_and_work_and_opening_gives_them_back(
    db, make, administration
):
    user, other = make.user(), make.user()
    plain, ordinary = _keys(db, user)
    second_plain, second = _keys(db, user)
    portal_plain, portal = _keys(db, user, protect=True)
    _, revoked = _keys(db, user)
    assert ApiKeyService(db).revoke_key(user.id, revoked) is True
    other_plain, foreign = _keys(db, other)
    thread, assistant = make.thread(user), make.assistant(user)
    chat = make.run(user, thread, assistant, status="in_progress")
    waiting = make.run(user, thread, assistant, status="queued")
    ended = make.run(user, thread, assistant, status="completed")
    theirs = make.run(
        other, make.thread(other), make.assistant(other), status="in_progress"
    )
    ask = administration()

    seen = ask("GET", user.id).json()
    assert (seen["user_id"], seen["account"], seen["last_used_at"]) == (
        user.id,
        "present",
        None,
    )
    assert seen["keys"] == [ordinary, second]

    closed = ask("POST", user.id, "/close")
    assert closed.status_code == 200
    assert closed.json() == {
        "user_id": user.id,
        "keys": [ordinary, second],
        "runs_cancelled": 2,
    }
    # The next request with one of its owner's keys is refused, and what it was doing has stopped.
    # The Portal's own key still reads what the account owes.
    assert _working_keys(db, user) == {portal}
    assert http_status(_authenticate, db, plain) == 401
    assert http_status(_authenticate, db, second_plain) == 401
    assert _authenticate(db, portal_plain).user_id == user.id
    assert [str(run.status.value) for run in (chat, waiting, ended, theirs)] == [
        "cancelled",
        "cancelled",
        "completed",
        "in_progress",
    ]
    assert _authenticate(db, other_plain).user_id == other.id
    # Nothing of the account is gone.
    assert db.get(Thread, thread.id) and db.get(Assistant, assistant.id)
    assert ask("GET", user.id).json()["keys"] == []

    # Asking again turns off nothing more, and ends what has started meanwhile.
    late = make.run(user, thread, assistant, status="queued")
    again = ask("POST", user.id, "/close").json()
    assert (again["keys"], again["runs_cancelled"]) == ([], 1)
    assert late.status.value == "cancelled"

    # Opening gives back the named keys alone: not the one that its owner had revoked, and not
    # one of somebody else.
    ApiKeyService(db).revoke_key(other.id, foreign)
    opened = ask("POST", user.id, "/open", json={"keys": [ordinary, foreign]})
    assert opened.status_code == 200
    assert opened.json() == {"user_id": user.id, "keys": [ordinary]}
    assert _working_keys(db, user) == {ordinary, portal}
    assert _working_keys(db, other) == set()
    assert _authenticate(db, plain).user_id == user.id


@pytest.mark.invariant("INV-IAM-18")
def test_a_key_that_ends_while_the_access_is_closed_does_not_come_back(
    db, make, administration
):
    user = make.user()
    kept_plain, kept = _keys(db, user)
    leaked_plain, leaked = _keys(db, user)
    _, expired = _keys(db, user)
    row = {key.prefix: key for key in db.scalars(select(ApiKey))}
    ask = administration()
    closed = ask("POST", user.id, "/close").json()["keys"]
    assert closed == [kept, leaked, expired]

    before = datetime.utcnow()
    # Its owner asks for it now, and the answer is that it is revoked. Asked again, it stays so.
    for _ in range(2):
        assert ApiKeyService(db).revoke_key(user.id, leaked) is True
        db.expire_all()
        ended = row[leaked].expires_at
        # MySQL keeps whole seconds and would round a fraction into the future.
        assert ended.microsecond == 0 and ended <= datetime.utcnow()
        assert before - timedelta(seconds=1) < ended
    row[expired].expires_at = datetime.utcnow() - timedelta(seconds=1)
    db.commit()

    opened = ask("POST", user.id, "/open", json={"keys": closed}).json()
    assert opened == {"user_id": user.id, "keys": [kept]}
    assert ask("GET", user.id).json()["keys"] == [kept]
    assert _working_keys(db, user) == {kept}
    assert _authenticate(db, kept_plain).user_id == user.id
    assert http_status(_authenticate, db, leaked_plain) == 401


@pytest.mark.invariant("INV-IAM-18")
def test_a_key_that_is_replaced_while_the_access_is_closed_does_not_come_back(
    db, administration
):
    """An administrator replaces a key that others may know, and the access is opened after it."""

    def provision():
        made = AdminProvisioningService(db).ensure_user_api_key(
            email="replaced@example.com",
            full_name="Replaced",
            external_reference="reference",
            key_name="the key",
        )
        db.expire_all()
        return made

    known = provision()
    user_id, ask = known.user.id, administration()
    closed = ask("POST", user_id, "/close").json()["keys"]
    assert closed == [known.api_key.prefix]

    fresh = provision()
    # It was off already, so this call turned none off.
    assert fresh.keys_revoked == 0
    assert known.api_key.expires_at.microsecond == 0

    assert ask("POST", user_id, "/open", json={"keys": closed}).json()["keys"] == []
    assert http_status(_authenticate, db, known.plain_key) == 401
    assert _authenticate(db, fresh.plain_key).user_id == user_id


@pytest.mark.invariant("INV-IAM-18")
def test_only_an_administrator_closes_and_opens_and_never_an_administrators_account(
    db, make, administration
):
    user = make.user()
    _, prefix = _keys(db, user)
    for caller in (administration(is_admin=False), administration(is_admin=False)):
        for target in (user.id, caller.caller.id, "user_missing"):
            assert caller("GET", target).status_code == 403
            assert caller("POST", target, "/close").status_code == 403
            assert (
                caller("POST", target, "/open", json={"keys": []}).status_code == 403
            )
    assert _working_keys(db, user) == {prefix}

    ask = administration()
    root = make.user(is_admin=True)
    _, service_key = _keys(db, root)
    for target in (root, ask.caller):
        assert ask("GET", target.id).json()["account"] == "administrator"
        assert ask("POST", target.id, "/close").status_code == 409
        assert ask("POST", target.id, "/open", json={"keys": []}).status_code == 409
    assert _working_keys(db, root) == {service_key}


@pytest.mark.invariant("INV-IAM-18")
def test_an_account_that_is_deleted_or_unknown_is_told_from_one_that_exists(
    db, make, administration
):
    from src.api.entities_api.services.account_erasure import begin_erasure

    ask = administration()
    user = make.user()
    _, prefix = _keys(db, user)
    key = db.scalars(select(ApiKey).where(ApiKey.prefix == prefix)).one()
    key.last_used_at = datetime(2026, 3, 1, 12, 0)
    db.commit()
    _, _ = _keys(db, user)
    assert ask("GET", user.id).json()["last_used_at"] == "2026-03-01T12:00:00"

    # A suspended account can still be deleted, and a deletion is never undone by opening it.
    keys = ask("POST", user.id, "/close").json()["keys"]
    assert begin_erasure(user.id) == "pending"
    assert ask("GET", user.id).json()["account"] == "deleting"
    assert ask("POST", user.id, "/open", json={"keys": keys}).status_code == 409
    assert ask("POST", user.id, "/close").status_code == 409
    assert _working_keys(db, user) == set()

    gone = make.user()
    make.receipt(gone, "complete")
    db.delete(gone)
    db.commit()
    gone_id = gone.id
    assert ask("GET", gone_id).json()["account"] == "deleted"
    unknown = ask("GET", "user_nobody").json()
    assert (unknown["account"], unknown["keys"], unknown["last_used_at"]) == (
        "unknown",
        [],
        None,
    )
    assert ask("POST", "user_nobody", "/close").status_code == 404
    assert (
        ask("POST", "user_nobody", "/open", json={"keys": [prefix]}).status_code == 404
    )
