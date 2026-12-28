"""Only a thread's owner and participants read it; anyone else gets 404 (INV-CNV-02)."""

import importlib
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.api.entities_api.routers.threads_router import router
from src.api.entities_api.services.threads_service import ThreadService

# The routers package re-exports each router under its module's name.
threads_router = importlib.import_module("src.api.entities_api.routers.threads_router")


def _thread(owner_id, *participant_ids):
    return SimpleNamespace(
        owner_id=owner_id,
        participants=[SimpleNamespace(id=user_id) for user_id in participant_ids],
    )


@pytest.mark.parametrize("user_id", ["user_owner", "user_member"])
def test_the_owner_and_the_participants_read_a_thread(user_id):
    ThreadService._assert_reader(_thread("user_owner", "user_member"), user_id)


def test_a_thread_without_a_recorded_owner_is_read_by_its_participants():
    ThreadService._assert_reader(_thread(None, "user_member"), "user_member")


@pytest.mark.parametrize(
    "owner_id, user_id",
    [
        ("user_owner", "user_stranger"),
        ("user_owner", ""),
        ("user_owner", None),
        (None, "user_stranger"),
        (None, None),
    ],
)
def test_anyone_else_gets_the_answer_for_a_missing_thread(owner_id, user_id):
    with pytest.raises(HTTPException) as refused:
        ThreadService._assert_reader(_thread(owner_id, "user_member"), user_id)
    assert (refused.value.status_code, refused.value.detail) == (
        404,
        "Thread not found",
    )


def test_get_thread_checks_the_reader_before_answering(monkeypatch):
    service = ThreadService()
    monkeypatch.setattr(
        service, "_get_thread_or_404", lambda thread_id, db: _thread("user_owner")
    )
    monkeypatch.setattr(
        service, "_create_thread_read_detailed", lambda db_thread, viewer_id: "read"
    )

    assert service.get_thread("thread_1", user_id="user_owner") == "read"
    with pytest.raises(HTTPException) as refused:
        service.get_thread("thread_1", user_id="user_stranger")
    assert refused.value.status_code == 404


def test_get_thread_requires_the_caller():
    with pytest.raises(TypeError):
        ThreadService().get_thread("thread_1")


def test_the_route_reads_as_the_calling_key(monkeypatch):
    route = next(
        route
        for route in router.routes
        if route.path.endswith("/{thread_id}") and "GET" in route.methods
    )
    calls = []

    class Service:
        def get_thread(self, thread_id, *, user_id):
            calls.append((thread_id, user_id))
            return "read"

    monkeypatch.setattr(threads_router, "ThreadService", Service)
    answer = route.endpoint(
        thread_id="thread_1", db=None, auth_key=SimpleNamespace(user_id="user_member")
    )
    assert answer == "read"
    assert calls == [("thread_1", "user_member")]
