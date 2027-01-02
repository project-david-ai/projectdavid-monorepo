"""Helpers shared by the invariant tests. Test-only; never imported by production code."""

from __future__ import annotations

import ast
import asyncio
import os
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest
import yaml
from redis import Redis


def gap(gap_id: str, summary: str):
    """Mark a test that encodes an invariant the code does not satisfy yet.

    The test asserts the constitutional behaviour, so today it fails with an
    AssertionError. ``strict=True`` turns an unexpected pass into a failure: when the gap
    is fixed the marker must be removed (and the gap closed in gap-report.md), so the
    test becomes an ordinary regression guard. Only an AssertionError counts as the
    expected failure; any other exception is reported as a real error.
    """

    def apply(function):
        function = pytest.mark.gap(gap_id)(function)
        return pytest.mark.xfail(
            strict=True,
            raises=AssertionError,
            reason=f"{gap_id}: {summary} (specs/001-platform-baseline/gap-report.md)",
        )(function)

    return apply


def outcome(call: Callable[..., Any], *args, **kwargs) -> tuple[int | None, Any]:
    """Run a FastAPI service or route; return ``(status, value)``.

    ``status`` is the HTTPException status code it raised (``value`` is then None), or
    None when it returned ``value``. Coroutines are run to completion.
    """
    from fastapi import HTTPException

    try:
        result = call(*args, **kwargs)
        if asyncio.iscoroutine(result):
            result = asyncio.run(result)
    except HTTPException as exc:
        return exc.status_code, None
    return None, result


def http_status(call: Callable[..., Any], *args, **kwargs) -> int | None:
    """Return the HTTP status a FastAPI service/route raises, or None when it returns."""
    return outcome(call, *args, **kwargs)[0]


def answer(
    call: Callable[..., Any], *args, asked: tuple[str, ...] = (), **kwargs
) -> tuple[int | None, Any]:
    """Run a FastAPI service or route; return what the caller is *told*.

    A refusal is ``(status, text)``: its status and its detail, where every id in ``asked``
    (the ids the caller put in the request) is blanked out, because a text may repeat the id it
    was asked about. A call that returns is ``(None, value)``. Two refusals are
    indistinguishable to a caller exactly when their answers are equal, which is what a foreign
    id and a missing id must be (INV-IAM-08).
    """
    from fastapi import HTTPException

    try:
        result = call(*args, **kwargs)
        if asyncio.iscoroutine(result):
            result = asyncio.run(result)
    except HTTPException as exc:
        text = str(exc.detail)
        # The longest id first, so an id that contains another id leaves no fragment of itself;
        # an empty id would rewrite the whole text, so it is skipped.
        for identifier in sorted(filter(None, asked), key=len, reverse=True):
            text = text.replace(identifier, "<asked>")
        return exc.status_code, text
    return None, result


def app_routes(app) -> list:
    """Every route the application answers, under the path and methods it serves it with.

    A router that was included is one entry of ``app.routes``; this walks into it.
    ``route.original_route`` is the route object that the router declared.
    """
    from fastapi.routing import iter_route_contexts

    return list(iter_route_contexts(app.routes))


def principal(user_id: str, *, protected: bool = False) -> SimpleNamespace:
    """The minimal authenticated-key shape the routers read (user_id, is_protected)."""
    return SimpleNamespace(user_id=user_id, is_protected=protected)


class SharedRedis(Redis):
    """The deployment's Redis as Core hands it to the arbiter and to the Assistants' cache: what
    is stored stays in this process, and nothing connects."""

    def __init__(self) -> None:
        super().__init__()
        self.held: dict[str, Any] = {}

    def get(self, name):
        return self.held.get(name)

    def set(self, name, value, **options):
        self.held[name] = value
        return True

    def delete(self, *names):
        return sum(self.held.pop(name, None) is not None for name in names)

    def execute_command(self, *args, **options):
        raise AssertionError(f"This Redis command is not expected here: {args[0]}")


# --- compose files ----------------------------------------------------------------------------

#: Every file that ships the stack, and how each holds its compose file (the generator holds it
#: as a string). The checks of the sandbox (INV-SBX-09, INV-SBX-11), of the coding workspaces'
#: volume (INV-COD-04), of the egress proxy (INV-COD-14, INV-COD-15) and of the git proxy
#: (INV-COD-19, INV-COD-23) read these files; ``every_compose_document`` finds every other one,
#: which may not start any of them.
COMPOSE_SOURCES = {
    "apps/core/docker-compose.dev.example.yml": "yaml",
    "packages/platform/docker-compose.yml": "yaml",
    # The copy inside the platform package is the one the orchestration tooling starts.
    "packages/platform/projectdavid_platform/docker-compose.yml": "yaml",
    "apps/core/src/api/entities_api/cli/generate_docker_compose.py": "python",
}


#: A compose file, by the names that Docker Compose and this repository give one.
COMPOSE_FILE_NAME = re.compile(r"^(docker-)?compose([.-][\w.-]+)?\.ya?ml$")
#: Directories whose files the repository does not ship (tests, caches, dependencies, and what the
#: build of an image left, copies of the platform's files among it: tools/release/siblings.py).
NOT_SHIPPED = frozenset({"tests", "node_modules", "__pycache__", "locked"})


class ComposeLoader(yaml.SafeLoader):
    """Reads Compose's own tags (``!reset``, ``!override``) as the values they carry."""


def _compose_tag(loader: yaml.SafeLoader, suffix: str, node: yaml.Node):
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_scalar(node)


ComposeLoader.add_multi_constructor("!", _compose_tag)


def every_compose_document(code_root: Path) -> dict[str, dict]:
    """Every compose file and every generator of one that this copy of the code ships.

    The search does not trust a list: it walks the tree, takes every file named like a compose
    file, and every Python module that holds a compose file as a string (a generator).
    """
    found: dict[str, dict] = {}
    for directory, subdirectories, files in os.walk(code_root):
        subdirectories[:] = sorted(
            name
            for name in subdirectories
            if not name.startswith(".")
            and name not in NOT_SHIPPED
            and not (Path(directory) / name / "pyvenv.cfg").exists()
        )
        for name in sorted(files):
            path = Path(directory) / name
            relative = path.relative_to(code_root).as_posix()
            if COMPOSE_FILE_NAME.match(name):
                text = path.read_text("utf-8")
                found[relative] = (
                    yaml.load(text, Loader=ComposeLoader) or {}
                )  # nosec B506
            elif name.endswith(".py"):
                text = path.read_text("utf-8", errors="replace")
                if "services:" not in text:
                    continue
                for node in ast.walk(ast.parse(text)):
                    if not (
                        isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and "services:" in node.value
                    ):
                        continue
                    try:
                        document = yaml.load(
                            node.value, Loader=ComposeLoader
                        )  # nosec B506
                    except yaml.YAMLError:
                        continue
                    if isinstance(document, dict) and isinstance(
                        document.get("services"), dict
                    ):
                        found[relative] = document
    return found
