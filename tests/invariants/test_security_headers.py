"""The security headers of Core's answers (INV-ARC-10).

Every answer says that its type is not to be guessed, that no other site gets the address it was
asked at, and that a browser which reached Core over HTTPS uses nothing else for the host: for five
minutes, or for as long as the operator sets in ``HSTS_MAX_AGE``.
"""

from __future__ import annotations

import pytest
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

HSTS = "strict-transport-security"
ALWAYS = {"x-content-type-options": "nosniff", "referrer-policy": "same-origin"}


def _client(monkeypatch, max_age):
    if max_age is None:
        monkeypatch.delenv("HSTS_MAX_AGE", raising=False)
    else:
        monkeypatch.setenv("HSTS_MAX_AGE", max_age)
    from src.api.entities_api.app import create_app

    app = create_app(init_db=False)

    @app.get("/probe-fails")
    def fails():
        raise RuntimeError("probe")

    @app.get("/probe-own-policy")
    def own_policy():
        return PlainTextResponse("shown", headers={"Referrer-Policy": "no-referrer"})

    return TestClient(app, raise_server_exceptions=False)


def _answers(client):
    origin = {"Origin": "https://elsewhere.test"}
    answers = {
        "page": client.get("/openapi.json", headers=origin),
        "redirect": client.get("/openapi.json/", follow_redirects=False),
        "missing": client.get("/no-such-route"),
        "keyless": client.get("/v1/threads/thread_missing"),
        "preflight": client.options(
            "/openapi.json",
            headers={**origin, "Access-Control-Request-Method": "GET"},
        ),
        "failed": client.get("/probe-fails", headers=origin),
    }
    assert {name: answer.status_code for name, answer in answers.items()} == {
        "page": 200,
        "redirect": 307,
        "missing": 404,
        "keyless": 401,
        "preflight": 200,
        "failed": 500,
    }
    return answers


@pytest.mark.invariant("INV-ARC-10")
@pytest.mark.parametrize(
    "max_age, sent",
    [
        (None, ["max-age=300"]),  # nobody set anything: short enough to take back
        ("86400", ["max-age=86400"]),
        ("", []),
    ],
)
def test_every_answer_carries_the_headers(monkeypatch, max_age, sent):
    answers = _answers(_client(monkeypatch, max_age))
    expected = {**{name: [value] for name, value in ALWAYS.items()}, HSTS: sent}
    for name, answer in answers.items():
        assert {header: answer.headers.get_list(header) for header in expected} == expected, name


@pytest.mark.invariant("INV-ARC-10")
def test_a_route_keeps_its_own_value(monkeypatch):
    answer = _client(monkeypatch, None).get("/probe-own-policy")
    assert answer.headers.get_list("referrer-policy") == ["no-referrer"]
    assert answer.headers.get_list("x-content-type-options") == ["nosniff"]
    assert answer.headers.get_list(HSTS) == ["max-age=300"]


@pytest.mark.invariant("INV-ARC-10")
@pytest.mark.parametrize(
    "max_age, sent",
    [
        ("31536000", "max-age=31536000"),
        ("0", "max-age=0"),
        ("", None),
        ("1y", None),
        ("-1", None),
        (" 300", None),
        ("300; includeSubDomains", None),
        ("300; preload", None),
        ("\u00b2", None),
    ],
)
def test_https_only_is_asked_for_a_number_of_seconds(monkeypatch, max_age, sent):
    client = _client(monkeypatch, max_age)
    for path in ("/openapi.json", "/probe-fails"):
        assert client.get(path).headers.get(HSTS) == sent, path
