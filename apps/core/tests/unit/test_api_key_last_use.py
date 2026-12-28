"""The admission of a key records when it was used (spec 002 T029)."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from projectdavid_orm import Base, User
from sqlalchemy.engine.create import create_engine
from sqlalchemy.orm import Session

from src.api.entities_api import dependencies
from src.api.entities_api.models.models import ApiKey
from src.api.entities_api.services.api_key_policy import READ_ONLY_KEY_PREFIX
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.training import dependencies as training


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'keys.sqlite'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(id="user_1", email_verified=False))
        session.commit()
        yield session
    engine.dispose()


def _get(db, plain, method="GET"):
    request = SimpleNamespace(method=method)
    return dependencies._check_api_key(plain, plain[:8], db, request)


def _training_get(db, plain, method="GET"):
    request = SimpleNamespace(method=method)
    return training.get_current_user_id(
        api_key_header=plain, bearer_token=None, db=db, request=request
    )


def _used(db, key_id):
    db.expire_all()
    return db.get(ApiKey, key_id).last_used_at


def _was_used(db, key_id, when):
    db.get(ApiKey, key_id).last_used_at = when
    db.commit()


@pytest.mark.parametrize("admit", [_get, _training_get])
def test_an_admitted_key_is_recorded_at_most_once_in_the_interval(db, admit):
    plain, key = ApiKeyService(db).create_key("user_1")
    key_id = key.id
    before = datetime.utcnow()

    admit(db, plain)
    assert _used(db, key_id) >= before

    recent = datetime.utcnow() - timedelta(minutes=1)
    _was_used(db, key_id, recent)
    admit(db, plain)
    assert _used(db, key_id) == recent

    _was_used(db, key_id, datetime.utcnow() - timedelta(minutes=10))
    admit(db, plain)
    assert _used(db, key_id) >= before


def test_the_key_that_asks_shows_its_own_use(db):
    plain, _ = ApiKeyService(db).create_key("user_1")

    admitted = _get(db, plain)

    listed = ApiKeyService(db).list_keys_for_user("user_1")
    assert admitted.last_used_at is not None
    assert [k.last_used_at for k in listed] == [admitted.last_used_at]


@pytest.mark.parametrize("admit", [_get, _training_get])
def test_a_refused_request_is_no_use(db, admit):
    reader, key = ApiKeyService(db).create_key(
        "user_1", key_prefix=READ_ONLY_KEY_PREFIX
    )
    key_id = key.id
    with pytest.raises(HTTPException):
        admit(db, reader, "POST")
    assert _used(db, key_id) is None

    db.get(ApiKey, key_id).expires_at = datetime.utcnow() - timedelta(seconds=1)
    db.commit()
    with pytest.raises(HTTPException):
        admit(db, reader)
    assert _used(db, key_id) is None


def test_revoking_keeps_the_last_use(db):
    plain, key = ApiKeyService(db).create_key("user_1")
    key_id, prefix = key.id, key.prefix
    _get(db, plain)
    used = _used(db, key_id)

    ApiKeyService(db).revoke_key("user_1", prefix)

    assert used is not None and _used(db, key_id) == used
