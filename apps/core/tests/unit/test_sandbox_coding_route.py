"""The sandbox's coding call route (spec 016, phase 2a): what reaches the service and what the
caller reads. Core's admission is replaced by a double here; it is proved in
``tests/invariants/test_coding_agent.py``, and real sessions in
``tests/sandbox_isolation/test_coding_sessions.py``."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sandbox.routers import coding as routes
from sandbox.services.coding import installed
from sandbox.services.core_artifacts import CodingRefusal

ADMITTED = {
    "owner_id": "user_1",
    "thread_id": "thread_1",
    "run_id": "run_1",
    "attempt_id": "ep_1",
    "action_id": "act_1",
    "mode": "build",
    "environment": "standard",
}


class _Service:
    ready = True

    def __init__(self, fails=False):
        self.calls = []
        self.follows = []
        self.closed = []
        self.fails = fails

    async def call(self, admission, tool, arguments, on_output=None, follows=None):
        self.calls.append((admission, tool, arguments))
        self.follows.append(follows)
        if self.fails:
            raise RuntimeError("/srv/secret: the guest died")
        await on_output("hello\n")
        return {"outcome": "ok", "text": "hello\n[exit code: 0]", "exit_code": 0}

    async def close_run(self, run_id, reason, *, attempt_id=None):
        self.closed.append((run_id, reason, attempt_id))
        return 1


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(routes.coding_router, prefix="/ws")
    monkeypatch.setitem(installed.state, "service", None)
    return TestClient(app)


def _call(client, **body):
    payload = {"token": "t", "tool": "terminal", "arguments": {"command": "echo hello"}}
    payload.update(body)
    return client.post("/ws/coding/call", content=json.dumps(payload))


def _lines(response):
    return [json.loads(line) for line in response.text.splitlines() if line]


def test_an_admitted_call_streams_its_output_then_its_result(client, monkeypatch):
    service = _Service()
    monkeypatch.setitem(installed.state, "service", service)
    asked = []

    async def admit(token):
        asked.append(token)
        return dict(ADMITTED)

    monkeypatch.setattr(routes, "admit_coding_call", admit)
    response = _call(client, token="minted")
    assert response.status_code == 200
    assert _lines(response) == [
        {"type": "output", "data": "hello\n"},
        {
            "type": "result",
            "outcome": "ok",
            "text": "hello\n[exit code: 0]",
            "exit_code": 0,
        },
    ]
    assert asked == ["minted"]
    # what the service works with comes from Core's admission, never from the request
    ((admission, tool, arguments),) = service.calls
    assert (admission.owner_id, admission.attempt_id, admission.mode) == (
        "user_1",
        "ep_1",
        "build",
    )
    assert (tool, arguments) == ("terminal", {"command": "echo hello"})
    assert service.follows == [None]


def test_a_call_that_waited_for_a_yes_names_the_command_before_it(client, monkeypatch):
    service = _Service()
    monkeypatch.setitem(installed.state, "service", service)

    async def admit(token):
        return dict(ADMITTED)

    monkeypatch.setattr(routes, "admit_coding_call", admit)
    assert _call(client, follows="act_0").status_code == 200
    assert service.follows == ["act_0"]
    # an Action's id and nothing longer
    assert _call(client, follows="a" * 65).status_code == 422
    assert len(service.calls) == 1


def test_a_refused_call_runs_nothing_and_closes_that_attempts_session(
    client, monkeypatch
):
    service = _Service()
    monkeypatch.setitem(installed.state, "service", service)

    async def refuse(token):
        return CodingRefusal(
            run_id="run_1", attempt_id="ep_0", reason="attempt_superseded"
        )

    monkeypatch.setattr(routes, "admit_coding_call", refuse)
    response = _call(client)
    assert response.status_code == 403
    assert service.calls == []
    assert service.closed == [("run_1", "attempt_superseded", "ep_0")]


def test_a_call_without_a_ready_service_is_answered_in_fixed_words(client, monkeypatch):
    async def never(token):
        raise AssertionError("admission is not asked")

    monkeypatch.setattr(routes, "admit_coding_call", never)
    response = _call(client)
    assert response.status_code == 200
    (result,) = _lines(response)
    assert (result["outcome"], result["text"]) == ("failed", routes.TEXT_UNAVAILABLE)


def test_a_failure_of_the_service_reaches_the_caller_as_fixed_words(
    client, monkeypatch
):
    monkeypatch.setitem(installed.state, "service", _Service(fails=True))

    async def admit(token):
        return dict(ADMITTED)

    monkeypatch.setattr(routes, "admit_coding_call", admit)
    response = _call(client)
    (result,) = _lines(response)
    assert (result["outcome"], result["text"]) == ("failed", routes.TEXT_UNAVAILABLE)
    assert "/srv/secret" not in response.text


@pytest.mark.parametrize(
    "body",
    [
        {"tool": "computer"},
        {"token": ""},
        {"arguments": "rm -rf /"},
    ],
)
def test_a_call_of_another_shape_is_refused_before_admission(client, monkeypatch, body):
    async def never(token):
        raise AssertionError("admission is not asked")

    monkeypatch.setitem(installed.state, "service", _Service())
    monkeypatch.setattr(routes, "admit_coding_call", never)
    assert _call(client, **body).status_code == 422


def test_cores_own_routes_need_the_service_key(client, monkeypatch):
    service = _Service()
    monkeypatch.setitem(installed.state, "service", service)
    monkeypatch.setenv("ADMIN_API_KEY", "service-key")
    body = {"run_id": "run_1", "reason": "run_ended"}
    denied = client.post(
        "/ws/internal/coding/sessions/close", json=body, headers={"X-API-Key": "x"}
    )
    assert denied.status_code == 403 and service.closed == []
    closed = client.post(
        "/ws/internal/coding/sessions/close",
        json=body,
        headers={"X-API-Key": "service-key"},
    )
    assert closed.json() == {"closed": 1}
    assert service.closed == [("run_1", "run_ended", None)]
