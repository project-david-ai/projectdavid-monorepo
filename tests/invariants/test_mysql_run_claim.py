"""Two requests for one Run at the same moment, on MySQL (marker ``mysql``): INV-RUN-13.

SQLite, on which the rest of the suite runs, has no row locks, so two requests cannot meet there.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from src.api.entities_api.services import run_claim

from test_run_execution import _refusal, _said, route  # noqa: F401  (a fixture)

pytestmark = pytest.mark.mysql


@pytest.fixture
def engine(mysql_database):
    """Core's engine, on the server."""
    from sqlalchemy import create_engine
    from src.api.entities_api.db import database as core_database

    mysql_database.holds({})
    eng = create_engine(mysql_database.address, hide_parameters=True, pool_size=8)
    previous = core_database.SessionLocal.kw.get("bind")
    core_database.SessionLocal.configure(bind=eng)
    try:
        yield eng
    finally:
        core_database.SessionLocal.configure(bind=previous)
        eng.dispose()


@pytest.mark.invariant("INV-RUN-13")
def test_two_requests_that_claim_one_run_at_once_get_it_once(route, monkeypatch):
    real = run_claim.take

    def slow(row):
        holder = real(row)
        time.sleep(0.5)  # the other request asks for the row while this one holds it
        return holder

    monkeypatch.setattr(run_claim, "take", slow)
    outcomes = []

    def request():
        async def go():
            try:
                return await _said(route, stream=False)
            except Exception as refused:
                return getattr(refused, "status_code", refused)

        outcomes.append(asyncio.run(go()))

    two = [threading.Thread(target=request) for _ in range(2)]
    for thread in two:
        thread.start()
    for thread in two:
        thread.join(30)

    assert sorted(outcomes, key=str) == [409, "hello"], outcomes
    assert len(route.worker.calls) == 1
