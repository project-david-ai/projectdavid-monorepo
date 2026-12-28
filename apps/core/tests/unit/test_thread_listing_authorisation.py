"""A thread listing is the calling key's own: any other user id answers 404 (INV-CNV-03)."""

import importlib
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.api.entities_api.routers.threads_router import _own_user_id, router

# The routers package re-exports each router under its module's name.
threads_router = importlib.import_module("src.api.entities_api.routers.threads_router")

KEY = SimpleNamespace(user_id="user_caller")


def test_the_callers_own_id_is_accepted():
    assert _own_user_id("user_caller", KEY) == "user_caller"


@pytest.mark.parametrize(
    "path_user_id", ["user_other", "user_missing", "", " user_caller"]
)
def test_any_other_id_gets_the_answer_for_a_user_that_does_not_exist(path_user_id):
    with pytest.raises(HTTPException) as refused:
        _own_user_id(path_user_id, KEY)
    assert (refused.value.status_code, refused.value.detail) == (404, "User not found")


def _route(suffix):
    return next(
        route
        for route in router.routes
        if route.path.endswith(suffix) and "GET" in route.methods
    )


@pytest.mark.parametrize(
    "suffix, method",
    [
        ("/user/{user_id}", "list_threads_by_user"),
        ("/user/{user_id}/records", "list_thread_records_by_user"),
    ],
)
def test_the_routes_list_for_the_key_and_refuse_any_other_user(
    monkeypatch, suffix, method
):
    calls = []

    class Service:
        pass

    setattr(
        Service,
        method,
        lambda self, user_id, **page: calls.append(user_id) or ["listed"],
    )
    monkeypatch.setattr(threads_router, "ThreadService", Service)
    route = _route(suffix)

    assert route.endpoint(user_id="user_caller", db=None, auth_key=KEY) == ["listed"]
    with pytest.raises(HTTPException) as refused:
        route.endpoint(user_id="user_other", db=None, auth_key=KEY)
    assert refused.value.status_code == 404
    assert calls == ["user_caller"]  # the refused request never reached the service
