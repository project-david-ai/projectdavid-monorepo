"""Helpers shared by the invariant tests. Test-only; never imported by production code."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Callable

import pytest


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


def principal(user_id: str, *, protected: bool = False) -> SimpleNamespace:
    """The minimal authenticated-key shape the routers read (user_id, is_protected)."""
    return SimpleNamespace(user_id=user_id, is_protected=protected)
