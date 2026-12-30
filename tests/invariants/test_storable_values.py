"""What a client sends for a row of Core's is stored, or refused in words that name it (INV-ARC-13).

MySQL refuses a whole row for one value that its column cannot hold, and a route can answer that
only as a failure of its own. SQLite, on which these tests run, stores anything, so what is refused
here is Core's own refusal; ``test_mysql_storable_values.py`` holds its limits against the server.
"""

from __future__ import annotations

import importlib
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from src.api.entities_api.models.models import Action, Assistant, File, Message, Run
from src.api.entities_api.services.api_key_service import ApiKeyService

INT_MAX = 2**31 - 1
HALF = "cut \ud83d"  # what is left of an emoji that a client cut in two
NOT_JSON = (
    "{} holds a broken character or a number that is not finite; JSON has neither."
)
BROKEN = "{} has a broken character (half of a surrogate pair)."


def _characters(field, limit):
    return {field: "é" * (limit + 1)}, f"{field} may have at most {limit} characters."


def _bytes(field):
    # 32,768 characters of two bytes: one byte more than the column holds
    return {field: "é" * 32768}, f"{field} may have at most 65535 bytes of UTF-8."


def _number(field, value=INT_MAX + 1):
    return {field: value}, f"{field} must be a whole number of at most {INT_MAX}."


ASSISTANT = [
    _characters("name", 128),
    _characters("description", 256),
    _characters("model", 64),
    _characters("response_format", 64),
    _bytes("instructions"),
    _number("max_tokens"),
    _number("max_turns"),
    ({"name": HALF}, BROKEN.format("name")),
    ({"meta_data": {"label": HALF}}, NOT_JSON.format("meta_data")),
    ({"meta_data": {"score": float("nan")}}, NOT_JSON.format("meta_data")),
    ({"tool_resources": {"x": {"y": HALF}}}, NOT_JSON.format("tool_resources")),
    (
        {"tools": [{"type": "function", "function": {"name": "f", "about": HALF}}]},
        NOT_JSON.format("tools"),
    ),
]
MESSAGE = [
    ({"content": HALF}, BROKEN.format("content")),
    _characters("tool_id", 64),
    _characters("tool_call_id", 64),
    ({"meta_data": {"label": HALF}}, NOT_JSON.format("meta_data")),
    ({"attachments": [{"type": HALF}]}, NOT_JSON.format("attachments")),
]
#: Each request that writes a row of these, and what its answer is to one value too much.
REQUESTS = {
    "POST /v1/assistants": ASSISTANT + [_characters("id", 64)],
    "PUT /v1/assistants/{assistant}": ASSISTANT,
    "POST /v1/runs": [
        _characters("model", 64),
        _bytes("instructions"),
        ({"meta_data": {"label": HALF}}, NOT_JSON.format("meta_data")),
        (
            {"tool_resources": {"file_search": {"vector_store_ids": [HALF]}}},
            NOT_JSON.format("tool_resources"),
        ),
    ],
    "PATCH /v1/runs/{run}/fields": [
        _characters("last_error", 256),
        _characters("incomplete_details", 256),
        ({"incomplete_details": {"a": 1}}, "incomplete_details must be text."),
        _number("started_at"),
        _number("started_at", "soon"),
        _number("started_at", True),
        ({"meta_data": {"label": HALF}}, NOT_JSON.format("meta_data")),
    ],
    "PUT /v1/runs/{run}/metadata": [({"label": HALF}, NOT_JSON.format("meta_data"))],
    "POST /v1/messages": MESSAGE,
    "POST /v1/messages/assistant": MESSAGE,
    "POST /v1/messages/tools": MESSAGE,
    "POST /v1/actions": [
        _characters("tool_name", 64),
        _characters("tool_call_id", 64),
        _characters("status", 64),
        _number("turn_index"),
        ({"function_args": {"a": HALF}}, NOT_JSON.format("function_args")),
        ({"decision": {"reason": HALF}}, NOT_JSON.format("decision")),
    ],
    "PUT /v1/actions/{action}": [
        ({"result": {"output": HALF}}, NOT_JSON.format("result"))
    ],
}


class Service:
    """The API with one caller, who has an Assistant, a thread, a Run and an Action."""

    def __init__(self, db, make):
        self.db = db
        owner = make.user()
        thread, assistant = make.thread(owner), make.assistant(owner)
        run = make.run(owner, thread, assistant)
        action = make.action(run)
        free = make.thread(owner)
        self.ids = {"assistant": assistant.id, "run": run.id, "action": action.id}
        self.owner, self.free = owner.id, free.id
        said = {"thread_id": free.id, "assistant_id": assistant.id, "content": "hi"}
        self.bodies = {
            "POST /v1/assistants": {"name": "a", "model": "m", "instructions": "i"},
            "POST /v1/runs": {
                "id": "x",
                "assistant_id": assistant.id,
                "thread_id": free.id,
                "created_at": 1,
                "expires_at": 2,
            },
            "POST /v1/messages": {**said, "role": "user"},
            "POST /v1/messages/assistant": {**said, "role": "assistant"},
            "POST /v1/messages/tools": {**said, "role": "tool"},
            "POST /v1/actions": {"run_id": run.id, "tool_name": "f"},
            "PUT /v1/actions/{action}": {"status": "completed"},
        }
        self.key = ApiKeyService(db).create_key(owner.id)[0]
        app = importlib.import_module("src.api.entities_api.app")
        self.client = TestClient(
            app.create_app(init_db=False), raise_server_exceptions=False
        )

    def ask(self, request, change):
        method, path = request.split(" ")
        # A client may write half of a pair in JSON, as JavaScript does; httpx would not send it.
        body = json.dumps({**self.bodies.get(request, {}), **change})
        return self.client.request(
            method,
            path.format(**self.ids),
            content=body,
            headers={"X-API-Key": self.key, "Content-Type": "application/json"},
        )

    def rows(self):
        """Every row that these requests could write or change."""
        self.db.expire_all()
        return {
            model.__name__: [
                tuple(getattr(row, column.name) for column in model.__table__.columns)
                for row in self.db.query(model).order_by(model.id)
            ]
            for model in (Assistant, Run, Message, Action)
        }


@pytest.fixture
def service(db, make):
    return Service(db, make)


@pytest.mark.invariant("INV-ARC-13")
@pytest.mark.parametrize("request_", REQUESTS)
def test_a_value_that_its_column_cannot_hold_is_refused_by_its_name(service, request_):
    before = service.rows()
    for change, words in REQUESTS[request_]:
        answer = service.ask(request_, change)
        assert (answer.status_code, answer.json()) == (422, {"detail": words}), change
        assert service.rows() == before, change


@pytest.mark.invariant("INV-ARC-13")
def test_an_uploads_purpose_and_the_playgrounds_model_are_held_to_it_too(service):
    from src.api.entities_api.services.assistants_service import AssistantService

    upload = service.client.post(
        "/v1/uploads",
        headers={"X-API-Key": service.key},
        files={"file": ("notes.txt", b"hi")},
        data={"purpose": "p" * 65},
    )
    assert (upload.status_code, upload.json()["detail"]) == (
        422,
        "purpose may have at most 64 characters.",
    )
    assert service.db.query(File).count() == 0

    with pytest.raises(HTTPException) as refused:
        AssistantService().bootstrap_playground_assistant(service.owner, "m" * 65)
    assert (refused.value.status_code, refused.value.detail) == (
        422,
        "model may have at most 64 characters.",
    )


@pytest.mark.invariant("INV-ARC-13")
def test_a_message_to_a_working_run_is_refused_before_it_waits(monkeypatch):
    """The engine writes it at the end of a turn: a write that fails there ends the Run."""
    from src.api.entities_api.services import coding_steering

    def never(*_args, **_kwargs):
        raise AssertionError("a message that no row can hold was queued")

    monkeypatch.setattr(coding_steering, "redis_client", never)
    with pytest.raises(HTTPException) as refused:
        coding_steering.send("user_1", "run_1", HALF)
    assert (refused.value.status_code, refused.value.detail) == (
        422,
        BROKEN.format("content"),
    )


#: What just fits, for each request that takes a text with a limit.
FITS = {
    "POST /v1/assistants": {
        "id": "a" * 64,
        "name": "😀" * 128,  # 128 characters, 512 bytes
        "description": "é" * 256,
        "model": "m" * 64,
        "response_format": "r" * 64,
        "instructions": "é" * 32767 + "a",  # 65,535 bytes
        "max_tokens": INT_MAX,
        "max_turns": INT_MAX,
        "meta_data": {"label": "whole 😀"},
    },
    "POST /v1/messages": {"content": "é" * 70_000, "tool_id": "t" * 64},
    "POST /v1/messages/tools": {"content": "ok", "tool_call_id": "é" * 64},
    "POST /v1/runs": {
        "model": "m" * 64,
        "instructions": "é" * 32767 + "a",
        "meta_data": {"label": "whole 😀"},
    },
}


@pytest.mark.invariant("INV-ARC-13")
def test_what_just_fits_is_stored_as_it_was_sent(service):
    for request, change in FITS.items():
        answer = service.ask(request, change)
        assert answer.status_code == 200, (request, answer.text[:300])
        stored = answer.json()
        assert {field: stored[field] for field in change} == change, request
