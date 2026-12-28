"""Unit tests for Core platform-tool invocation billing (Slice 2)."""

from __future__ import annotations

import asyncio
import secrets
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine.create import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.entities_api.clients.platform_tool_billing_bridge import (
    InsufficientPlatformToolCredit,
    PlatformToolBillingBridge,
    PlatformToolBillingUnavailable,
    ToolAdmissionReceipt,
)
from src.api.entities_api.dependencies import get_api_key, get_db
from src.api.entities_api.models.models import AccountErasure, User
from src.api.entities_api.orchestration.mixins.file_search_mixin import FileSearchMixin
from src.api.entities_api.routers.tool_invocations_router import (
    router as tool_invocations_router,
)
from src.api.entities_api.services.tool_invocation_service import (
    ToolInvocationConflict,
    ToolInvocationService,
    tool_invocation_attempts_table,
)


@pytest.fixture
def sqlite_session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'tools.db'}")
    meta = sa.MetaData()
    tool_invocation_attempts_table(meta)
    meta.create_all(engine)
    # A pending row is written only for an owner who is not being erased.
    User.__table__.create(engine)
    AccountErasure.__table__.create(engine)
    factory = sessionmaker(bind=engine, future=True)
    with factory() as db, db.begin():
        db.add(User(id="user_1", email_verified=False, is_admin=False))
    yield factory
    engine.dispose()


def test_tool_invocation_lifecycle_monotonic_and_replay(sqlite_session_factory):
    aid = uuid4().hex
    with sqlite_session_factory() as db, db.begin():
        row = ToolInvocationService.create_pending(
            db,
            attempt_id=aid,
            owner_user_id="user_1",
            tool_name="file_search",
            run_id="run_1",
            thread_id="thread_1",
            assistant_id="asst_1",
            action_id="act_1",
            tool_call_id="call_1",
            stores_requested=2,
        )
        assert row["terminal_status"] == "pending"
        assert row["billing_outcome"] == "pending"
        assert row["finished_at_us"] is None

        # Replay of identical create_pending is idempotent.
        replay = ToolInvocationService.create_pending(
            db,
            attempt_id=aid,
            owner_user_id="user_1",
            tool_name="file_search",
            run_id="run_1",
            thread_id="thread_1",
            assistant_id="asst_1",
            action_id="act_1",
            stores_requested=2,
        )
        assert replay["attempt_id"] == aid

        ToolInvocationService.record_price_version(
            db, attempt_id=aid, price_version="tool-v1-" + "a" * 64
        )
        done = ToolInvocationService.finalize(
            db,
            attempt_id=aid,
            terminal_status="completed",
            billing_outcome="billable",
            stores_succeeded=2,
            stores_failed=0,
            result_count=5,
        )
        assert done["terminal_status"] == "completed"
        assert done["billing_outcome"] == "billable"
        assert done["finished_at_us"] is not None

        # Exact terminal replay is safe.
        same = ToolInvocationService.finalize(
            db,
            attempt_id=aid,
            terminal_status="completed",
            billing_outcome="billable",
            stores_succeeded=2,
            stores_failed=0,
            result_count=5,
        )
        assert same["finished_at_us"] == done["finished_at_us"]

        # Conflicting terminal overwrite is refused.
        with pytest.raises(ToolInvocationConflict):
            ToolInvocationService.finalize(
                db,
                attempt_id=aid,
                terminal_status="failed",
                billing_outcome="non_billable_failure",
            )


def test_tool_invocation_router_requires_admin(sqlite_session_factory):
    aid = uuid4().hex
    with sqlite_session_factory() as db, db.begin():
        ToolInvocationService.create_pending(
            db,
            attempt_id=aid,
            owner_user_id="user_1",
            tool_name="file_search",
            run_id="run_1",
            thread_id="thread_1",
            assistant_id="asst_1",
            action_id="act_1",
        )

    def _make_app(is_admin: bool):
        app = FastAPI()
        app.include_router(tool_invocations_router)

        def _override_db():
            with sqlite_session_factory() as db:
                query_mock = MagicMock()
                query_mock.filter.return_value.first.return_value = SimpleNamespace(
                    id="caller_1", is_admin=is_admin
                )
                real_query = db.query

                def _query(model):
                    if getattr(model, "__tablename__", "") == "users":
                        return query_mock
                    return real_query(model)

                db.query = _query
                yield db

        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[get_api_key] = lambda: SimpleNamespace(
            user_id="caller_1"
        )
        return app

    non_admin = TestClient(_make_app(is_admin=False))
    assert non_admin.get(f"/tool-invocations/{aid}").status_code == 403

    admin = TestClient(_make_app(is_admin=True))
    assert admin.get(f"/tool-invocations/{uuid4()}").status_code == 422
    assert admin.get(f"/tool-invocations/{uuid4().hex}").status_code == 404
    ok = admin.get(f"/tool-invocations/{aid}")
    assert ok.status_code == 200
    assert ok.json()["attempt_id"] == aid
    assert ok.json()["action_id"] == "act_1"


def test_bridge_rejects_reused_secret(tmp_path, monkeypatch):
    secret = secrets.token_hex(32)
    tool_secret = tmp_path / "tool.key"
    other_secret = tmp_path / "managed.key"
    tool_secret.write_text(secret)
    other_secret.write_text(secret)

    monkeypatch.setenv("PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED", "true")
    monkeypatch.setenv("PLATFORM_TOOL_BILLING_BRIDGE_URL", "http://portal:8000")
    monkeypatch.setenv("PLATFORM_TOOL_BILLING_ALLOW_DEV_HTTP", "true")
    monkeypatch.setenv("PLATFORM_TOOL_BILLING_BRIDGE_SECRET_FILE", str(tool_secret))
    monkeypatch.setenv("MANAGED_BILLING_BRIDGE_SECRET_FILE", str(other_secret))

    with pytest.raises(PlatformToolBillingUnavailable):
        PlatformToolBillingBridge.load()


class _FakeRunner(FileSearchMixin):
    def __init__(self, store_ids):
        self._run_user_id = "user_1"
        self._store_ids = store_ids
        self.assistant_cache = MagicMock()
        self.assistant_cache.retrieve = AsyncMock(
            return_value={
                "tool_resources": {"file_search": {"vector_store_ids": store_ids}}
            }
        )
        self._native_exec = MagicMock()
        self._native_exec.create_action = AsyncMock(
            return_value=SimpleNamespace(id="act_123")
        )
        self._native_exec.submit_tool_output = AsyncMock()
        self._native_exec.submit_failed_tool_execution = AsyncMock()
        self._native_exec.update_action_status = AsyncMock()


async def _drain(gen):
    events = []
    async for ev in gen:
        events.append(ev)
    return events


@pytest.mark.parametrize(
    "case,store_outcomes,expected_status,expected_outcome,expect_bridge_call",
    [
        (
            "full_success",
            [[[{"score": 0.9}]], [[{"score": 0.8}]]],
            "completed",
            "billable",
            "settle",
        ),
        ("zero_results_no_errors", [[[]]], "completed", "billable", "settle"),
        (
            "partial_failure_with_results",
            [[RuntimeError("db down")], [[{"score": 0.7}]]],
            "completed",
            "billable",
            "settle",
        ),
        (
            "all_stores_failed",
            [[RuntimeError("down1")], [RuntimeError("down2")]],
            "failed",
            "non_billable_failure",
            "reject",
        ),
    ],
)
def test_file_search_billing_matrix(
    sqlite_session_factory,
    monkeypatch,
    case,
    store_outcomes,
    expected_status,
    expected_outcome,
    expect_bridge_call,
):
    monkeypatch.setenv("PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED", "true")
    store_ids = [f"vs_{i}" for i in range(len(store_outcomes))]
    runner = _FakeRunner(store_ids)

    fake_bridge = MagicMock()
    fake_bridge.admit = AsyncMock(
        return_value=ToolAdmissionReceipt(
            attempt_id="a" * 32,
            tool_name="file_search",
            action_id="act_123",
            price_version="tool-v1-" + "b" * 64,
            reserved_nanos=2_500_000,
        )
    )
    fake_bridge.settle = AsyncMock(return_value=2_500_000)
    fake_bridge.reject = AsyncMock()

    idx = {"i": 0}

    def _fake_query(*args, **kwargs):
        val = store_outcomes[idx["i"]][0]
        idx["i"] += 1
        if isinstance(val, Exception):
            raise val
        return val

    with (
        patch("src.api.entities_api.db.database.SessionLocal", sqlite_session_factory),
        patch.object(PlatformToolBillingBridge, "load", return_value=fake_bridge),
        patch(
            "src.api.entities_api.orchestration.mixins.file_search_mixin.query_text_store",
            side_effect=_fake_query,
        ),
        patch(
            "src.api.entities_api.orchestration.mixins.file_search_mixin.VectorStoreManager"
        ),
    ):
        asyncio.run(
            _drain(
                runner.handle_file_search(
                    thread_id="thread_1",
                    run_id="run_1",
                    assistant_id="asst_1",
                    arguments_dict={"query_text": "hello"},
                    tool_call_id="call_1",
                )
            )
        )

    assert fake_bridge.admit.await_count == 1
    if expect_bridge_call == "settle":
        assert fake_bridge.settle.await_count == 1
        assert fake_bridge.reject.await_count == 0
    else:
        assert fake_bridge.reject.await_count == 1
        assert fake_bridge.settle.await_count == 0

    with sqlite_session_factory() as db:
        rows = db.execute(
            sa.select(tool_invocation_attempts_table(sa.MetaData()))
        ).all()
        assert len(rows) == 1
        row = rows[0]._mapping
        assert row["terminal_status"] == expected_status
        assert row["billing_outcome"] == expected_outcome
        assert row["action_id"] == "act_123"


def test_file_search_402_fails_closed_without_searching(
    sqlite_session_factory, monkeypatch
):
    monkeypatch.setenv("PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED", "true")
    runner = _FakeRunner(["vs_1"])
    fake_bridge = MagicMock()
    fake_bridge.admit = AsyncMock(side_effect=InsufficientPlatformToolCredit("402"))
    fake_bridge.settle = AsyncMock()
    fake_bridge.reject = AsyncMock()
    search_spy = MagicMock()

    with (
        patch("src.api.entities_api.db.database.SessionLocal", sqlite_session_factory),
        patch.object(PlatformToolBillingBridge, "load", return_value=fake_bridge),
        patch(
            "src.api.entities_api.orchestration.mixins.file_search_mixin.query_text_store",
            search_spy,
        ),
    ):
        asyncio.run(
            _drain(
                runner.handle_file_search(
                    thread_id="thread_1",
                    run_id="run_1",
                    assistant_id="asst_1",
                    arguments_dict={"query_text": "hello"},
                    tool_call_id="call_1",
                )
            )
        )

    search_spy.assert_not_called()
    assert fake_bridge.settle.await_count == 0
    with sqlite_session_factory() as db:
        rows = db.execute(
            sa.select(tool_invocation_attempts_table(sa.MetaData()))
        ).all()
        assert len(rows) == 1
        assert rows[0]._mapping["terminal_status"] == "failed"
        assert rows[0]._mapping["billing_outcome"] == "non_billable_failure"


def test_file_search_default_off_skips_billing(monkeypatch):
    monkeypatch.delenv("PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED", raising=False)
    runner = _FakeRunner(["vs_1"])

    with (
        patch.object(PlatformToolBillingBridge, "load") as load_spy,
        patch(
            "src.api.entities_api.orchestration.mixins.file_search_mixin.query_text_store",
            return_value=[{"score": 0.9}],
        ),
        patch(
            "src.api.entities_api.orchestration.mixins.file_search_mixin.VectorStoreManager"
        ),
    ):
        asyncio.run(
            _drain(
                runner.handle_file_search(
                    thread_id="thread_1",
                    run_id="run_1",
                    assistant_id="asst_1",
                    arguments_dict={"query_text": "hello"},
                    tool_call_id="call_1",
                )
            )
        )

    load_spy.assert_not_called()
