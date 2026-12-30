"""What the web framework must keep doing, whatever its version (INV-ARC-09).

FastAPI 0.118 moved the end of a dependency's ``yield`` to after the answer was sent, and 0.132
began to refuse a JSON body without a Content-Type. Core keeps what it did before in both.
"""

from __future__ import annotations

import inspect
import re
import tomllib

import pytest
from conftest import CODE_ROOT
from fastapi import APIRouter
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from packaging.requirements import Requirement
from pydantic import BaseModel


def _app(name):
    if name == "api":
        from src.api.entities_api.app import create_app

        return create_app(init_db=False)
    if name == "training":
        from src.api.training.app import create_app as create_training_app

        return create_training_app(init_db=False)
    from sandbox.main import create_app as create_sandbox_app

    return create_sandbox_app()


APPS = ("api", "training", "sandbox")


def _yield_dependencies(dependant):
    for sub in dependant.dependencies:
        call = inspect.unwrap(sub.call)
        if inspect.isgeneratorfunction(call) or inspect.isasyncgenfunction(call):
            yield sub
        yield from _yield_dependencies(sub)


@pytest.mark.invariant("INV-ARC-09")
@pytest.mark.parametrize("name", APPS)
def test_no_database_session_is_held_while_an_answer_is_sent(name):
    """A dependency with ``yield`` ends when the route returns, so a stream holds no session."""
    routes = list(iter_route_contexts(_app(name).routes))
    found = [
        (route.path, sub.call.__name__, sub.scope)
        for route in routes
        if getattr(route, "dependant", None) is not None
        for sub in _yield_dependencies(route.dependant)
    ]
    assert routes and (found or name == "sandbox")  # the walk sees the dependencies
    held = sorted({(path, call) for path, call, scope in found if scope != "function"})
    assert not held, held


class _Note(BaseModel):
    text: str


@pytest.mark.invariant("INV-ARC-09")
@pytest.mark.parametrize("name", APPS)
def test_a_json_body_without_a_content_type_is_read(name):
    app = _app(name)
    included = APIRouter()

    @app.post("/probe-direct")
    def direct(note: _Note):
        return note

    @included.post("/probe-included")
    def nested(note: _Note):
        return note

    app.include_router(included)
    client = TestClient(app)
    for path in ("/probe-direct", "/probe-included"):
        response = client.post(path, content=b'{"text": "as before"}')
        assert response.status_code == 200, (path, response.text)
        assert response.json() == {"text": "as before"}


@pytest.mark.invariant("INV-ARC-09")
def test_cores_package_asks_for_versions_that_its_image_installs():
    """Whoever installs Core's package to work on it gets the framework that production runs."""
    core = CODE_ROOT / "apps/core"
    installed = {}
    for name in ("api_reqs_hashed.txt", "api_unhashed_reqs.txt"):
        text = (core / name).read_text(encoding="utf-8")
        pins = re.findall(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==([^\s\\;]+)", text, re.M)
        installed.update({_canonical(name): version for name, version in pins})
    package = tomllib.loads((core / "pyproject.toml").read_text(encoding="utf-8"))
    asked = [Requirement(text) for text in package["project"]["dependencies"]]
    known = [need for need in asked if _canonical(need.name) in installed]
    assert "fastapi" in {need.name for need in known} and len(known) > 10
    refused = {
        str(need): installed[_canonical(need.name)]
        for need in known
        if not need.specifier.contains(installed[_canonical(need.name)])
    }
    assert refused == {}


def _canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()
