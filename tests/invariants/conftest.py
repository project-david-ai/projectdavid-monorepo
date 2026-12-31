"""Harness for the domain invariant suite.

The suite proves the invariants catalogued in ``invariants.yaml`` (and rendered in
``specs/001-platform-baseline/contracts/invariants.md``) against the production code of
``packages/`` and ``apps/core``. Production code is imported read-only from a *code root*:

* by default the repository checkout that contains this directory;
* ``INVARIANTS_CODE_ROOT=/path`` points the suite at another copy. The mutation runner
  (``mutation/run_kill_list.py``) uses this to run the suite against one mutant at a time.

Nothing here edits production code. Infrastructure is replaced by in-process stand-ins:
a fresh SQLite database per test (bound to Core's own ``SessionLocal``), no Redis, no Samba,
no network. Two SQLite-only adaptations emulate MySQL behaviour the code relies on:
``BIGINT`` primary keys become rowid aliases (MySQL ``AUTO_INCREMENT``), and
``messages.sequence_no`` is assigned on insert (MySQL ``AUTO_INCREMENT`` on that column,
see ``apps/core/migrations/versions/6f4c2d8a91b7_add_message_sequence_ordering.py``).
SQLite ignores ``SELECT ... FOR UPDATE``, so what two requests do to each other is proved on a
MySQL server, by the tests that ask for ``mysql_database``.
"""

from __future__ import annotations

import itertools
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

SUITE_DIR = Path(__file__).resolve().parent
REPO_ROOT = SUITE_DIR.parents[1]
CODE_ROOT = Path(os.environ.get("INVARIANTS_CODE_ROOT", str(REPO_ROOT))).resolve()

# Import roots, in the order Core's own pytest configuration and Dockerfiles use them.
SOURCE_DIRS = (
    "apps/core",  # `src.api.entities_api...`
    "apps/core/src/api",  # `entities_api...`, the name the installed wheel uses (its CLI only)
    "packages/orm/src",
    "packages/common/src",
    "packages/services/src",
    "packages/sdk/src",
    "packages/platform",
)

# --- environment, before any production import ------------------------------------------
_BOOT_DIR = Path(tempfile.mkdtemp(prefix="invariants-"))
os.environ["DATABASE_URL"] = f"sqlite:///{_BOOT_DIR / 'bootstrap.sqlite'}"
os.environ.pop("SPECIAL_DB_URL", None)
os.environ["WAIT_FOR_SPECIAL_DB"] = "0"
os.environ["REDIS_URL"] = "redis://127.0.0.1:9/0"  # never contacted by the suite
os.environ["INFERENCE_USAGE_PERSISTENCE"] = "0"
# Core itself writes into the file storage too: what was deleted (INV-ARC-14).
(_BOOT_DIR / "storage").mkdir()
os.environ["STORAGE_LOCAL_ROOT"] = str(_BOOT_DIR / "storage")
# Some Core services build an SDK client at construction time; it is never called here.
os.environ["ENTITIES_API_KEY"] = "invariant-suite-unused"
os.environ["ENTITIES_BASE_URL"] = "http://127.0.0.1:9/"
for _name in (
    "SIGNED_URL_SECRET",
    "DOWNLOAD_BASE_URL",
    "PROJECT_DAVID_CREDENTIAL_KEY",
    "PROJECT_DAVID_PROVIDER_KEY_HMAC_KEY",
    "PROJECT_DAVID_MCP_PRIVATE_ORIGINS",
    # The agent egress plane (spec 017): gateway mode, at its default socket, unless a test
    # says otherwise.
    "AGENT_EGRESS_UNSAFE_DIRECT",
    "AGENT_EGRESS_SOCKET",
    "PDAVID_PUBLIC_KEY_B64",
    "PDAVID_LICENSE_PATH",
):
    os.environ.pop(_name, None)

for _relative in reversed(SOURCE_DIRS):
    _path = str(CODE_ROOT / _relative)
    if _path in sys.path:
        sys.path.remove(_path)
    sys.path.insert(0, _path)

# Shared helpers for the test modules (`invariant_support`), never production code.
if str(SUITE_DIR) not in sys.path:
    sys.path.append(str(SUITE_DIR))

# --- the event loop's own waits ----------------------------------------------------------
# anyio takes the name `asyncio.sleep` when it is first used. Several tests replace that name
# so that the engine's pauses take no time, and the engine uses anyio: loaded inside such a
# test, anyio would keep the replacement, and every later wait of this process would spin.
import anyio._backends._asyncio  # noqa: E402, F401

from catalogue import load_module  # noqa: E402


# --- one part of the suite ---------------------------------------------------------------
def pytest_addoption(parser):
    parser.addoption(
        "--part",
        metavar="K/N",
        help="run only the K-th of N parts of the selected tests (CI: one job for each)",
    )


@pytest.hookimpl(trylast=True)  # of what `-m` and `-k` have left
def pytest_collection_modifyitems(config, items):
    """The K-th of N parts, as the kill list is spread: every N-th test, because the tests of one
    module take about as long as each other. No test needs another one to have run."""
    if which := config.getoption("--part"):
        runner = load_module("run_kill_list", SUITE_DIR / "mutation/run_kill_list.py")
        try:
            part = runner.part_of(items, which)
        except runner.KillListError as error:
            raise pytest.UsageError(str(error)) from None
        config.hook.pytest_deselected(items=list(set(items).difference(part)))
        items[:] = part


# --- SQLite adaptations (DDL compilation only; production code is untouched) -------------
from sqlalchemy import BigInteger, create_engine, event  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    # SQLite only auto-assigns an INTEGER PRIMARY KEY (rowid alias); MySQL AUTO_INCREMENT
    # assigns BIGINT keys. Rendering BIGINT as INTEGER keeps the 64-bit range.
    return "INTEGER"


import projectdavid_orm  # noqa: E402
from projectdavid_orm import Base  # noqa: E402
from projectdavid_orm.projectdavid_orm import models as orm_models  # noqa: E402

_SEQUENCE = itertools.count(1)


@event.listens_for(orm_models.Message, "before_insert")
def _emulate_message_sequence(mapper, connection, target):  # pragma: no cover - hook
    # by its driver: a test may let an SQLite engine pass for MySQL under its dialect's name
    if connection.dialect.driver == "pysqlite" and target.sequence_no is None:
        target.sequence_no = next(_SEQUENCE)


@pytest.fixture(scope="session")
def code_root() -> Path:
    """The directory production code is imported from (a mutant copy under the runner)."""
    return CODE_ROOT


@pytest.fixture
def engine(tmp_path):
    """A fresh SQLite database with the full ORM schema, bound to Core's SessionLocal."""
    eng = create_engine(
        f"sqlite:///{tmp_path / 'invariants.sqlite'}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(eng, "connect")
    def _enable_foreign_keys(dbapi_connection, _record):  # pragma: no cover - hook
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(eng)
    import sqlalchemy as sa
    from src.api.entities_api.services.coding_revocations import (
        coding_credential_revocations_table,
    )

    coding_credential_revocations_table(sa.MetaData()).create(eng, checkfirst=True)
    from src.api.entities_api.services.agent_memory import user_memories_table

    user_memories_table(sa.MetaData()).create(eng, checkfirst=True)
    from src.api.entities_api.db import database as core_database

    previous = core_database.SessionLocal.kw.get("bind")
    core_database.SessionLocal.configure(bind=eng)
    try:
        yield eng
    finally:
        core_database.SessionLocal.configure(bind=previous)
        eng.dispose()


@pytest.fixture(scope="session")
def mysql_database():
    """A database of this run's own on the MySQL server that ``INVARIANTS_MYSQL_URL`` names, as
    Core's migrations build it (``mysql_server.py``). Without the variable its tests are
    skipped; CI's job for them always sets it."""
    from mysql_server import URL, Server

    if not os.environ.get(URL):
        pytest.skip(f"needs a MySQL server in {URL}")
    server = Server(os.environ[URL])
    try:
        server.build(REPO_ROOT / "apps/core", [CODE_ROOT / d for d in SOURCE_DIRS])
        yield server
    finally:
        server.drop()


@pytest.fixture
def session_factory(engine):
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


@pytest.fixture
def db(session_factory):
    session = session_factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


# --- tiny domain factories (arrange state with ORM rows; production code is the actor) ----
_IDS = itertools.count(1)


def new_id(prefix: str) -> str:
    return f"{prefix}_{next(_IDS):06d}inv"


class Factory:
    """Builds aggregates directly in the database so tests can act through services."""

    def __init__(self, session):
        self.db = session

    def _add(self, row):
        self.db.add(row)
        self.db.commit()
        self.db.refresh(row)
        return row

    def user(self, *, is_admin=False, email=None, user_id=None):
        return self._add(
            projectdavid_orm.User(
                id=user_id or new_id("user"),
                is_admin=is_admin,
                email=email,
                email_verified=False,
            )
        )

    def thread(self, owner, *, participants=()):
        # Stored exactly as ThreadService.create_thread stores a new thread: the JSON
        # columns hold a JSON-encoded string, not a mapping.
        row = projectdavid_orm.Thread(
            id=new_id("thread"),
            created_at=int(time.time()),
            meta_data=json.dumps({}),
            object="thread",
            tool_resources=json.dumps({}),
            owner_id=owner.id,
        )
        row.participants.append(owner)
        for user in participants:
            row.participants.append(user)
        return self._add(row)

    def assistant(self, owner, *, model="model-x", protected=False, shared_with=()):
        row = projectdavid_orm.Assistant(
            id=new_id("asst"),
            object="assistant",
            created_at=int(time.time()),
            name="assistant",
            model=model,
            instructions="be helpful",
            tool_configs=[{"type": "function", "function": {"name": "f"}}],
            tool_resources={"file_search": {"vector_store_ids": ["vs_1"]}},
            owner_id=owner.id,
            is_protected=protected,
            max_turns=3,
            agent_mode=False,
            # AssistantCreate's defaults, as AssistantService.create_assistant stores them.
            top_p=1.0,
            temperature=1.0,
            response_format="auto",
        )
        for user in shared_with:
            row.users.append(user)
        return self._add(row)

    def run(
        self,
        owner,
        thread,
        assistant,
        *,
        status="queued",
        created_at=None,
        agent_mode=None,
    ):
        from projectdavid_orm.enums import StatusEnum

        extra = {} if agent_mode is None else {"agent_mode": agent_mode}
        return self._add(
            projectdavid_orm.Run(
                id=new_id("run"),
                user_id=owner.id,
                assistant_id=assistant.id,
                thread_id=thread.id,
                status=StatusEnum(status),
                object="thread.run",
                model=assistant.model,
                created_at=created_at or int(time.time()),
                **extra,
            )
        )

    def action(self, run):
        return self._add(projectdavid_orm.Action(id=new_id("act"), run_id=run.id))

    def file(self, owner, *, deleted=False):
        from datetime import datetime

        return self._add(
            projectdavid_orm.File(
                id=new_id("file"),
                object="file",
                bytes=12,
                created_at=datetime.utcnow(),
                filename="notes.txt",
                purpose="assistants",
                mime_type="text/plain",
                user_id=owner.id,
                deleted_at=int(time.time()) if deleted else None,
            )
        )

    def receipt(self, user, state="pending"):
        from src.api.entities_api.services.erasure_state import erasures, subject_hash

        self.db.execute(
            erasures.insert().values(
                subject_hash=subject_hash(user.id),
                state=state,
                created_at=int(time.time()),
            )
        )
        self.db.commit()


@pytest.fixture
def make(db):
    return Factory(db)


class _EmptyCache:
    """Redis as account erasure uses it, holding nothing."""

    def scan_iter(self, match, count):
        return iter(())

    def delete(self, *keys):
        return 0

    def rpush(self, key, *values):
        return len(values)

    def expire(self, key, seconds):
        return True

    def close(self):
        pass


@pytest.fixture
def erase(monkeypatch):
    """Core's administrative account erasure with its outside edges stubbed: the cache is
    empty, the sandbox service acknowledges the drain and physical storage holds nothing.

    ``erase(user_id)`` returns ``(204, None)`` once erasure completed, otherwise the status
    and the fixed text of its refusal; ``erase.storage`` is the storage double.
    """
    from types import SimpleNamespace
    from unittest.mock import Mock

    from fastapi import HTTPException
    from src.api.entities_api.services import account_erasure

    monkeypatch.setattr(
        account_erasure,
        "Redis",
        SimpleNamespace(from_url=lambda *args, **kwargs: _EmptyCache()),
    )
    monkeypatch.setattr(account_erasure, "require_sandbox_drain", lambda user_id: None)
    storage = Mock()

    def run(user_id):
        try:
            account_erasure.erase_user(storage, user_id)
        except HTTPException as refused:
            return refused.status_code, refused.detail
        return 204, None

    run.storage = storage
    run.module = account_erasure
    return run
