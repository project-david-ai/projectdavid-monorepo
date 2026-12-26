"""One Scratchpad holds a bounded amount, and its thread takes its keys (spec 003 T039)."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from projectdavid_common import ValidationInterface
from projectdavid_common.schemas import scratchpads_schema
from projectdavid_orm import Base, Scratchpad, Thread, User
from sqlalchemy.engine.create import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.entities_api.cache import scratchpad_cache
from src.api.entities_api.services import threads_service
from src.api.entities_api.services.scratchpad_service import ScratchpadService
from src.api.entities_api.services.threads_service import ThreadService
from src.api.entities_api.utilities import cache_utils

validator = ValidationInterface()


class FakeRedis:
    """The calls that the Scratchpad keys need."""

    def __init__(self):
        self.strings = {}
        self.lists = {}
        self.deleted = []

    def get(self, key):
        return self.strings.get(key)

    def set(self, key, value, ex=None):
        self.strings[key] = value
        return True

    def rpush(self, key, value):
        self.lists.setdefault(key, []).append(value)
        return len(self.lists[key])

    def ltrim(self, key, start, end):
        self.lists[key] = self.lists.get(key, [])[start : end + 1]
        return True

    def lrange(self, key, start, end):
        return list(self.lists.get(key, []))

    def expire(self, key, ttl):
        return True

    def delete(self, *keys):
        self.deleted.extend(keys)
        for key in keys:
            self.strings.pop(key, None)
            self.lists.pop(key, None)
        return len(keys)


class Resources:
    """An owned Scratchpad of user_1."""

    def assert_mutable(self, user_id):
        pass

    def retrieve_scratchpad(self, scratchpad_id, *, user_id):
        now = datetime.now(timezone.utc)
        return validator.ScratchpadRead(
            id=scratchpad_id,
            owner_id="user_1",
            thread_id="thread_1",
            created_at=now,
            updated_at=now,
            meta_data={},
        )


def _service(redis):
    return ScratchpadService(
        scratchpad_cache.ScratchpadCache(redis=redis), resource_service=Resources()
    )


def _refused(coroutine):
    with pytest.raises(HTTPException) as refused:
        asyncio.run(coroutine)
    assert refused.value.status_code == 422
    return refused.value.detail


@pytest.mark.parametrize(
    "write,limit",
    [
        ("set_content", "SCRATCHPAD_CONTENT_MAX"),
        ("append_entry", "SCRATCHPAD_ENTRY_MAX"),
    ],
)
def test_a_text_past_its_limit_is_refused_and_not_kept(write, limit):
    redis = FakeRedis()
    method = getattr(_service(redis), write)
    most = getattr(scratchpad_cache, limit)

    detail = _refused(method("pad_1", "x" * (most + 1), user_id="user_1"))

    assert str(most) in detail
    assert not redis.strings and not redis.lists
    assert asyncio.run(method("pad_1", "x" * most, user_id="user_1"))


def test_a_full_ledger_refuses_the_next_entry_and_keeps_those_it_has():
    redis = FakeRedis()
    key = "scratchpad:user_1:pad_1:entries"
    redis.lists[key] = [f"kept-{n}" for n in range(500)]

    detail = _refused(
        _service(redis).append_entry("pad_1", "one more", user_id="user_1")
    )

    assert "500 entries" in detail
    assert redis.lists[key] == [f"kept-{n}" for n in range(500)]


def test_the_schemas_hold_the_limits_of_the_core():
    for name in ("SCRATCHPAD_CONTENT_MAX", "SCRATCHPAD_ENTRY_MAX"):
        assert getattr(scratchpads_schema, name) == getattr(scratchpad_cache, name)
    with pytest.raises(ValueError):
        validator.ScratchpadContentUpdate(
            content="x" * (scratchpad_cache.SCRATCHPAD_CONTENT_MAX + 1)
        )
    with pytest.raises(ValueError):
        validator.ScratchpadEntryCreate(
            content="x" * (scratchpad_cache.SCRATCHPAD_ENTRY_MAX + 1)
        )


def test_deleting_a_thread_removes_the_keys_of_its_working_memory(
    tmp_path, monkeypatch
):
    engine = create_engine(f"sqlite:///{tmp_path / 'threads.sqlite'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions() as db:
        db.add(User(id="user_1", email_verified=False))
        for thread_id in ("thread_1", "thread_2"):
            db.add(
                Thread(
                    id=thread_id,
                    created_at=1,
                    object="thread",
                    meta_data={},
                    tool_resources={},
                    owner_id="user_1",
                )
            )
            db.add(
                Scratchpad(
                    id=f"pad_of_{thread_id}",
                    owner_id="user_1",
                    thread_id=thread_id,
                    meta_data={},
                )
            )
        db.commit()

    redis = FakeRedis()
    for thread_id in ("thread_1", "thread_2"):
        redis.strings[f"scratchpad:user_1:pad_of_{thread_id}:content"] = "body"
        redis.lists[f"scratchpad:user_1:pad_of_{thread_id}:entries"] = ["entry"]
        redis.strings[f"scratchpad:{thread_id}:notebook"] = "notebook"
    monkeypatch.setattr(threads_service, "SessionLocal", sessions)
    monkeypatch.setattr(
        cache_utils, "SyncRedis", SimpleNamespace(from_url=lambda *a, **k: redis)
    )

    ThreadService().delete_thread("thread_1", "user_1")

    assert set(redis.strings) | set(redis.lists) == {
        "scratchpad:thread_2:notebook",
        "scratchpad:user_1:pad_of_thread_2:content",
        "scratchpad:user_1:pad_of_thread_2:entries",
    }
    engine.dispose()
