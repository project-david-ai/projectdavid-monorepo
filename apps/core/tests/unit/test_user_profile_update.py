"""PUT /v1/users/{id} stores a profile update or refuses it; it never drops one (GAP-05)."""

from importlib import import_module
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from projectdavid_common import ValidationInterface
from sqlalchemy.engine import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from src.api.entities_api.models.models import User
from src.api.entities_api.serializers import ADMIN_ONLY_USER_FIELDS, UserUpdate
from src.api.entities_api.services import user_service
from src.api.entities_api.services.erasure_state import erasures

users_router = import_module("src.api.entities_api.routers.users_router")


@pytest.fixture
def harness(monkeypatch, tmp_path):
    # A file database: the route runs on a worker thread and needs its own connection.
    engine = create_engine(
        f"sqlite:///{tmp_path / 'users.sqlite'}",
        connect_args={"check_same_thread": False},
    )
    try:
        User.__table__.create(engine)
        erasures.create(engine)
        factory = sessionmaker(engine)
        monkeypatch.setattr(user_service, "SessionLocal", factory)

        with factory() as db:
            db.add_all(
                [
                    User(
                        id="admin",
                        is_admin=True,
                        email="admin@example.com",
                        email_verified=True,
                    ),
                    User(
                        id="member",
                        email="member@example.com",
                        email_verified=True,
                        full_name="Member",
                    ),
                    User(id="other", email="other@example.com", email_verified=False),
                ]
            )
            db.commit()

        caller = {"user_id": "member"}
        app = FastAPI()
        app.include_router(users_router.router, prefix="/v1")

        def get_db():
            with factory() as session:
                yield session

        app.dependency_overrides[users_router.get_db] = get_db
        app.dependency_overrides[users_router.get_api_key] = lambda: SimpleNamespace(
            user_id=caller["user_id"]
        )
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, factory=factory, caller=caller)
    finally:
        engine.dispose()


def stored(harness, user_id):
    with harness.factory() as db:
        user = db.get(User, user_id)
        db.expunge(user)
        return user


def put(harness, user_id, body, *, as_user="member"):
    harness.caller["user_id"] = as_user
    return harness.client.put(f"/v1/users/{user_id}", json=body)


@pytest.mark.parametrize(
    "field,value",
    [
        ("full_name", "Renamed Member"),
        ("given_name", "Renamed"),
        ("family_name", "Member"),
        ("picture_url", "https://images.example.com/member.png"),
    ],
)
def test_a_user_updates_their_own_profile_and_the_answer_shows_it(
    harness, field, value
):
    response = put(harness, "member", {field: value})

    assert response.status_code == 200
    assert response.json()[field] == value
    assert getattr(stored(harness, "member"), field) == value


def test_null_clears_a_field_and_an_empty_body_changes_nothing(harness):
    assert put(harness, "member", {"full_name": None}).status_code == 200
    assert stored(harness, "member").full_name is None

    before = stored(harness, "member")
    response = put(harness, "member", {})
    after = stored(harness, "member")

    assert response.status_code == 200
    assert after.updated_at == before.updated_at


@pytest.mark.parametrize(
    "body",
    [
        {"name": "Renamed"},
        {"is_admin": True},
        {"id": "admin"},
        {"oauth_provider": "github"},
        {"full_name": "Renamed", "is_admin": True},
    ],
)
def test_a_field_the_profile_does_not_have_answers_422_and_nothing_is_stored(
    harness, body
):
    response = put(harness, "member", body)

    assert response.status_code == 422
    member = stored(harness, "member")
    assert member.full_name == "Member" and member.is_admin is False


def test_an_administrator_cannot_set_privilege_through_the_profile_either(harness):
    response = put(harness, "member", {"is_admin": True}, as_user="admin")

    assert response.status_code == 422
    assert stored(harness, "member").is_admin is False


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
def test_a_value_longer_than_its_column_answers_422(harness, field, width):
    too_long = put(harness, "member", {field: "x" * (width + 1)}, as_user="admin")
    assert too_long.status_code == 422

    fits = put(harness, "member", {field: "x" * width}, as_user="admin")
    assert fits.status_code == 200
    assert getattr(stored(harness, "member"), field) == "x" * width


@pytest.mark.parametrize(
    "body",
    [
        {"email_verified": False},
        {"email": "new@example.com"},
        {"email": "new@example.com", "email_verified": True},
    ],
)
def test_a_user_cannot_change_their_own_address_or_its_verification(harness, body):
    response = put(harness, "member", {**body, "full_name": "Sneaky"})

    assert response.status_code == 403
    member = stored(harness, "member")
    assert member.email == "member@example.com" and member.email_verified is True
    assert member.full_name == "Member"  # the whole update is refused


def test_a_user_who_sends_their_whole_profile_back_is_not_refused(harness):
    response = put(
        harness,
        "member",
        {
            "email": "member@example.com",
            "email_verified": True,
            "full_name": "Whole Profile",
        },
    )

    assert response.status_code == 200
    assert stored(harness, "member").full_name == "Whole Profile"


def test_a_user_cannot_update_someone_else(harness):
    response = put(harness, "other", {"full_name": "Hijacked"})

    assert response.status_code == 403
    assert stored(harness, "other").full_name is None


def test_an_administrator_changes_an_address_and_it_is_unverified_until_said_otherwise(
    harness,
):
    moved = put(harness, "member", {"email": "moved@example.com"}, as_user="admin")
    assert moved.status_code == 200
    assert moved.json()["email"] == "moved@example.com"
    assert moved.json()["email_verified"] is False
    assert stored(harness, "member").email_verified is False

    verified = put(
        harness,
        "member",
        {"email": "verified@example.com", "email_verified": True},
        as_user="admin",
    )
    assert verified.status_code == 200
    member = stored(harness, "member")
    assert (member.email, member.email_verified) == ("verified@example.com", True)

    flag = put(harness, "member", {"email_verified": False}, as_user="admin")
    assert flag.status_code == 200
    member = stored(harness, "member")
    assert (member.email, member.email_verified) == ("verified@example.com", False)


def test_repeating_the_address_keeps_its_verification(harness):
    response = put(harness, "member", {"email": "member@example.com"}, as_user="admin")

    assert response.status_code == 200
    assert stored(harness, "member").email_verified is True


def test_an_address_another_account_holds_answers_409(harness):
    response = put(harness, "member", {"email": "other@example.com"}, as_user="admin")

    assert response.status_code == 409
    assert stored(harness, "member").email == "member@example.com"


def test_a_conflict_the_look_up_missed_is_answered_409_by_the_constraint(
    harness, monkeypatch
):
    """Two administrators racing for one address: the second commit trips the constraint."""
    real_factory = user_service.SessionLocal

    class RacedSession:
        """A session whose commit finds the address taken, as if another transaction won."""

        def __init__(self):
            self._session = real_factory()

        def __enter__(self):
            self._session.__enter__()
            return self

        def __exit__(self, *exc):
            return self._session.__exit__(*exc)

        def commit(self):
            raise IntegrityError("UPDATE users", {}, Exception("duplicate entry"))

        def __getattr__(self, name):
            return getattr(self._session, name)

    monkeypatch.setattr(user_service, "SessionLocal", RacedSession)

    response = put(harness, "member", {"email": "free@example.com"}, as_user="admin")

    assert response.status_code == 409
    assert stored(harness, "member").email == "member@example.com"


def test_the_service_writes_profile_columns_only(harness):
    class Sneaky(ValidationInterface.UserUpdate):
        is_admin: bool = False

    with pytest.raises(user_service.HTTPException) as refused:
        user_service.UserService().update_user("member", Sneaky(is_admin=True))

    assert refused.value.status_code == 422
    assert stored(harness, "member").is_admin is False


def test_core_accepts_every_field_the_published_schema_and_the_sdk_send():
    """The SDK validates with the published UserUpdate; Core must not refuse its fields."""
    published = set(ValidationInterface.UserUpdate.model_fields)

    assert published <= set(UserUpdate.model_fields)
    assert ADMIN_ONLY_USER_FIELDS == {"email", "email_verified"}
    assert set(UserUpdate.model_fields) <= user_service.PROFILE_FIELDS
