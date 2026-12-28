"""A thread update logs the thread's id and the names of what changes (spec 003 T040)."""

from unittest.mock import MagicMock

import pytest
from projectdavid_common import ValidationInterface
from projectdavid_orm import Base, User
from sqlalchemy.engine.create import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.entities_api.services import threads_service

validator = ValidationInterface()


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'threads.sqlite'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(threads_service, "SessionLocal", factory)
    with factory() as db:
        db.add(User(id="user_1", email_verified=False))
        db.commit()
    yield factory
    engine.dispose()


def test_no_value_of_an_update_reaches_the_log(sessions, monkeypatch):
    service = threads_service.ThreadService()
    thread = service.create_thread(validator.ThreadCreate(), user_id="user_1")
    log = MagicMock()
    monkeypatch.setattr(threads_service, "logging_utility", log)
    update = validator.ThreadUpdate(
        meta_data={"a key": "a private value"},
        tool_resources={"code": "another private value"},
    )

    service.update_thread(thread.id, update, user_id="user_1")

    written = repr(log.method_calls)
    assert "private" not in written and "a key" not in written
    assert thread.id in written
    assert "meta_data" in written and "tool_resources" in written
