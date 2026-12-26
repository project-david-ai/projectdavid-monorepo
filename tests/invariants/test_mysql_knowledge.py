"""Knowledge on a MySQL server: what only the server can show (spec 008)."""

from __future__ import annotations

import time

import pytest
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.mysql


@pytest.fixture
def server_engine(mysql_database):
    engine = create_engine(mysql_database.address, hide_parameters=True, pool_size=5)
    try:
        yield engine
    finally:
        engine.dispose()


def _until(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


@pytest.mark.invariant("INV-KNW-06")
def test_a_process_holds_its_lock_until_it_ends(server_engine):
    from src.api.entities_api.services.ingestion.activity import ProcessLock

    watcher = ProcessLock(server_engine, "watcher")
    lock = ProcessLock(server_engine, "a" * 32)
    lock.hold(every=0.2)
    try:
        assert lock.held()
        assert not watcher.is_free("a" * 32)

        # A connection that the server ends takes its locks with it; the live process takes
        # its lock back.
        with server_engine.connect() as admin:
            holder = admin.execute(
                text("SELECT IS_USED_LOCK(:name)"), {"name": lock.name}
            ).scalar()
            admin.execute(text(f"KILL {int(holder)}"))
        assert _until(lambda: lock.held() and not watcher.is_free("a" * 32))
    finally:
        lock.release()
    assert _until(lambda: watcher.is_free("a" * 32))
    assert not lock.held()


@pytest.mark.invariant("INV-KNW-06")
def test_a_killed_workers_record_stays_until_its_process_is_gone(
    mysql_database, server_engine
):
    from fastapi import HTTPException
    from projectdavid_orm import User
    from sqlalchemy.orm import sessionmaker
    from src.api.entities_api.services.erasure_state import lock_user
    from src.api.entities_api.services.ingestion.activity import (
        ProcessLock,
        recover_activities,
        register_activity,
        require_ingestion_drain,
    )

    mysql_database.holds({})
    sessions = sessionmaker(bind=server_engine)
    with sessions.begin() as db:
        db.add(User(id="owner", email_verified=False, is_admin=False))
    dead, survivor = ProcessLock(server_engine, "d" * 32), ProcessLock(server_engine, "s" * 32)
    dead.hold()
    survivor.hold()

    def recover():
        return recover_activities(
            sessions,
            worker_id="s" * 32,
            is_free=survivor.is_free,
            wait=lambda seconds: None,
        )

    def drain():
        with sessions.begin() as db:
            lock_user(db, "owner")
            require_ingestion_drain(db, "owner")

    try:
        # admitted, and killed before it could acknowledge
        register_activity(sessions, user_id="owner", worker_id="d" * 32, kind="query")
        assert recover() == 0  # its process may live
        with pytest.raises(HTTPException):
            drain()
        dead.release()
        assert _until(lambda: survivor.is_free("d" * 32))
        assert recover() == 1
        drain()
    finally:
        dead.release()
        survivor.release()
