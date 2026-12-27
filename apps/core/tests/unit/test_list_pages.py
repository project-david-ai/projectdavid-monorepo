"""Every list of a thread's messages and of a user's threads is paged (spec 003 T038)."""

import importlib
import itertools
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from projectdavid_orm import Base, Message, Thread, User
from sqlalchemy import event
from sqlalchemy.engine.create import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.entities_api.dependencies import get_api_key
from src.api.entities_api.services import message_service, threads_service

messages_router = importlib.import_module(
    "src.api.entities_api.routers.messages_router"
)
threads_router = importlib.import_module("src.api.entities_api.routers.threads_router")

_SEQUENCE = itertools.count(1)


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'pages.sqlite'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    def number(_mapper, _connection, target):
        target.sequence_no = target.sequence_no or next(_SEQUENCE)

    event.listen(Message, "before_insert", number)
    for module in (message_service, threads_service):
        monkeypatch.setattr(module, "SessionLocal", factory)
    with factory() as db:
        for user_id in ("user_1", "user_2"):
            db.add(User(id=user_id, email_verified=False))
        db.commit()
    yield factory
    event.remove(Message, "before_insert", number)
    engine.dispose()


@pytest.fixture
def client(sessions):
    app = FastAPI()
    app.include_router(messages_router.router, prefix="/v1")
    app.include_router(threads_router.router, prefix="/v1")
    app.dependency_overrides[get_api_key] = lambda: SimpleNamespace(user_id="user_1")
    return TestClient(app)


def _thread(sessions, thread_id, *, owner="user_1", created_at=1, roles=()):
    with sessions() as db:
        thread = Thread(
            id=thread_id,
            created_at=created_at,
            object="thread",
            meta_data={},
            tool_resources={},
            owner_id=owner,
        )
        thread.participants.append(db.get(User, owner))
        db.add(thread)
        for place, role in enumerate(roles):
            db.add(
                Message(
                    id=f"{thread_id}_{place}",
                    thread_id=thread_id,
                    role=role,
                    content=str(place),
                    created_at=int(time.time()),
                    object="message",
                    status="completed",
                    sender_id=owner,
                    meta_data={},
                    attachments=[],
                )
            )
            db.flush()
        db.commit()


def _ids(answer):
    return [message["id"] for message in answer.json()["data"]]


@pytest.mark.parametrize(
    "order, pages",
    [
        ("asc", [["t_0", "t_1"], ["t_2", "t_3"], ["t_4"]]),
        ("desc", [["t_4", "t_3"], ["t_2", "t_1"], ["t_0"]]),
    ],
)
def test_the_message_list_is_paged_to_its_end(sessions, client, order, pages):
    _thread(sessions, "t", roles=["user"] * 5)
    params = {"limit": 2, "order": order}
    for number, page in enumerate(pages, start=1):
        answer = client.get("/v1/threads/t/messages", params=params)
        assert _ids(answer) == page
        assert answer.json()["has_more"] is (number < len(pages))
        params["after"] = answer.json()["last_id"]
    whole = client.get("/v1/threads/t/messages", params={"limit": 5})
    assert whole.json()["has_more"] is False


def test_a_cursor_is_a_message_of_the_thread(sessions, client):
    _thread(sessions, "t", roles=["user"])
    _thread(sessions, "other", owner="user_2", roles=["user"])
    for unknown in ("other_0", "missing"):
        answer = client.get("/v1/threads/t/messages", params={"after": unknown})
        assert (answer.status_code, answer.json()["detail"]) == (
            404,
            "Message not found",
        )


@pytest.mark.parametrize(
    "path, most",
    [
        ("/v1/threads/t/messages", message_service.MESSAGE_PAGE_MAX),
        ("/v1/threads/t/formatted_messages", message_service.FORMATTED_PAGE_MAX),
        ("/v1/threads/user/user_1", threads_service.THREAD_PAGE_MAX),
        ("/v1/threads/user/user_1/records", threads_service.THREAD_PAGE_MAX),
    ],
)
def test_a_limit_outside_its_bounds_is_refused(sessions, client, path, most):
    _thread(sessions, "t", roles=["user"])
    for limit in (-1, 0, most + 1):
        assert client.get(path, params={"limit": limit}).status_code == 422
    assert client.get(path, params={"limit": most}).status_code == 200


def test_the_formatted_view_is_the_newest_page_without_a_loose_result(sessions, client):
    _thread(sessions, "t", roles=["user", "assistant", "tool", "user"])

    def contents(**params):
        answer = client.get("/v1/threads/t/formatted_messages", params=params)
        return [message["content"] for message in answer.json()]

    assert contents() == ["0", "1", "2", "3"]
    assert contents(limit=3) == ["1", "2", "3"]
    # the page would begin with a tool result whose call was cut off
    assert contents(limit=2) == ["3"]


@pytest.mark.parametrize("suffix", ["", "/records"])
def test_a_thread_list_is_paged_newest_first(sessions, client, suffix):
    for thread_id, created_at in (("a", 1), ("c", 2), ("b", 2), ("d", 3)):
        _thread(sessions, thread_id, created_at=created_at)
    _thread(sessions, "foreign", owner="user_2")
    path = f"/v1/threads/user/user_1{suffix}"

    def listed(**params):
        rows = client.get(path, params=params).json()
        return [row if isinstance(row, str) else row["id"] for row in rows]

    assert listed() == ["d", "c", "b", "a"]
    assert listed(limit=2) == ["d", "c"]
    assert listed(limit=2, after="c") == ["b", "a"]
    assert listed(after="a") == []
    for unknown in ("foreign", "missing"):
        answer = client.get(path, params={"after": unknown})
        assert (answer.status_code, answer.json()["detail"]) == (
            404,
            "Thread not found",
        )
