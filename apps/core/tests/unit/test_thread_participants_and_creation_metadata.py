"""A thread keeps what its owner sends: creation metadata and participant lists (INV-CNV-01).

These run against a real SQLite session holding the three thread tables, so they prove what
is stored, not what a stub was asked to store.
"""

import importlib
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from projectdavid_common import ValidationInterface
from sqlalchemy.engine import create_engine
from sqlalchemy.orm import Session

import src.api.entities_api.services.threads_service as threads_module
from src.api.entities_api.models.models import AccountErasure, Base, Thread, User
from src.api.entities_api.services.threads_service import ThreadService

# The routers package re-exports each router under its module's name.
threads_router = importlib.import_module("src.api.entities_api.routers.threads_router")

validator = ValidationInterface()


@pytest.fixture
def engine():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            AccountErasure.__table__,
            Thread.__table__,
            Base.metadata.tables["thread_participants"],
        ],
    )
    yield engine
    engine.dispose()


@pytest.fixture
def users(engine, monkeypatch):
    """Four users, and the service bound to this database."""
    monkeypatch.setattr(threads_module, "SessionLocal", lambda: Session(engine))
    with Session(engine) as db:
        for name in ("owner", "first", "second", "stranger"):
            db.add(User(id=f"user_{name}", email=f"{name}@example.com", full_name=name))
        db.commit()
    return {name: f"user_{name}" for name in ("owner", "first", "second", "stranger")}


def _stored(engine, thread_id):
    with Session(engine) as db:
        thread = db.get(Thread, thread_id)
        return {
            "owner_id": thread.owner_id,
            "meta_data": thread.meta_data,
            "participants": {user.id for user in thread.participants},
        }


def _create(users, **fields):
    return ThreadService().create_thread(
        validator.ThreadCreate(**fields), user_id=users["owner"]
    )


def _update(users, thread_id, user="owner", **fields):
    return ThreadService().update_thread(
        thread_id, validator.ThreadUpdate(**fields), user_id=users[user]
    )


def test_a_thread_keeps_the_metadata_it_is_created_with(engine, users):
    sent = {"title": "plan", "nested": {"draft": True}}
    created = _create(users, meta_data=sent)

    assert created.meta_data == sent
    assert _stored(engine, created.id)["meta_data"] == sent


def test_a_thread_created_without_metadata_or_participants_holds_the_creator_alone(
    engine, users
):
    created = _create(users)

    assert _stored(engine, created.id) == {
        "owner_id": users["owner"],
        "meta_data": {},
        "participants": {users["owner"]},
    }


def test_creation_counts_a_repeated_participant_once_and_keeps_the_creator(
    engine, users
):
    created = _create(
        users, participant_ids=[users["first"], users["first"], users["owner"]]
    )

    assert _stored(engine, created.id)["participants"] == {
        users["owner"],
        users["first"],
    }


def test_creation_refuses_an_unknown_participant_and_stores_nothing(engine, users):
    with pytest.raises(HTTPException) as refused:
        _create(users, participant_ids=[users["first"], "user_missing"])

    assert (refused.value.status_code, refused.value.detail) == (
        400,
        "Invalid user IDs",
    )
    with Session(engine) as db:
        assert db.query(Thread).count() == 0


def test_an_update_replaces_the_participants_and_keeps_the_owner(engine, users):
    thread_id = _create(users).id

    answer = _update(users, thread_id, participant_ids=[users["first"]])
    assert {p.id for p in answer.participants} == {users["owner"], users["first"]}
    assert _stored(engine, thread_id)["participants"] == {
        users["owner"],
        users["first"],
    }

    _update(users, thread_id, participant_ids=[users["second"], users["second"]])
    assert _stored(engine, thread_id)["participants"] == {
        users["owner"],
        users["second"],
    }

    _update(users, thread_id, participant_ids=[])
    assert _stored(engine, thread_id)["participants"] == {users["owner"]}
    assert _stored(engine, thread_id)["owner_id"] == users["owner"]


def test_an_update_that_does_not_name_participants_keeps_them(engine, users):
    thread_id = _create(users, participant_ids=[users["first"]]).id

    _update(users, thread_id, meta_data={"k": 1})
    _update(users, thread_id, participant_ids=None, tool_resources={"t": 2})

    assert _stored(engine, thread_id)["participants"] == {
        users["owner"],
        users["first"],
    }


def test_an_update_that_names_an_unknown_user_changes_nothing(engine, users):
    thread_id = _create(users, participant_ids=[users["first"]]).id

    with pytest.raises(HTTPException) as refused:
        _update(
            users,
            thread_id,
            participant_ids=[users["second"], "user_missing"],
            meta_data={"lost": 1},
        )

    assert refused.value.status_code == 400
    assert _stored(engine, thread_id) == {
        "owner_id": users["owner"],
        "meta_data": {},
        "participants": {users["owner"], users["first"]},
    }


@pytest.mark.parametrize("caller", ["first", "stranger"])
def test_only_the_owner_changes_the_participants(engine, users, caller):
    thread_id = _create(users, participant_ids=[users["first"]]).id

    with pytest.raises(HTTPException) as refused:
        _update(users, thread_id, user=caller, participant_ids=[users["stranger"]])

    # A participant can see the thread and is told so (403); a stranger is told what a
    # missing thread is told (404).
    assert refused.value.status_code == {"first": 403, "stranger": 404}[caller]
    assert _stored(engine, thread_id)["participants"] == {
        users["owner"],
        users["first"],
    }


def test_an_update_applies_only_the_fields_of_the_update_schema(engine, users):
    thread_id = _create(users).id

    class Widened(validator.ThreadUpdate):
        owner_id: str | None = None

    ThreadService().update_thread(
        thread_id,
        Widened(owner_id=users["stranger"], meta_data={"k": 1}),
        user_id=users["owner"],
    )

    stored = _stored(engine, thread_id)
    assert stored["owner_id"] == users["owner"]
    assert stored["meta_data"] == {"k": 1}


def _route_create(users, **fields):
    return threads_router.create_thread(
        validator.ThreadCreate(**fields),
        db=None,
        auth_key=SimpleNamespace(user_id=users["owner"]),
    )


def test_the_create_route_answers_an_unknown_participant_with_the_services_400(
    engine, users
):
    with pytest.raises(HTTPException) as refused:
        _route_create(users, participant_ids=[users["first"], "user_missing"])

    assert (refused.value.status_code, refused.value.detail) == (
        400,
        "Invalid user IDs",
    )
    with Session(engine) as db:
        assert db.query(Thread).count() == 0


def test_the_create_route_stores_the_participants_and_metadata_it_is_sent(
    engine, users
):
    created = _route_create(users, participant_ids=[users["first"]], meta_data={"k": 1})

    assert _stored(engine, created.id) == {
        "owner_id": users["owner"],
        "meta_data": {"k": 1},
        "participants": {users["owner"], users["first"]},
    }


def test_the_create_route_still_hides_an_unexpected_failure_behind_a_fixed_500(
    users, monkeypatch
):
    def fail(self, thread, user_id):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(ThreadService, "create_thread", fail)

    with pytest.raises(HTTPException) as refused:
        _route_create(users)

    assert (refused.value.status_code, refused.value.detail) == (
        500,
        "Failed to create thread",
    )
