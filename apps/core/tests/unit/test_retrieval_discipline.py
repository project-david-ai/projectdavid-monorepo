"""Offline checks of the actual ledger admission and tool dispatcher methods."""

import asyncio
import hashlib
import json
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from src.api.entities_api.orchestration.mixins.tool_routing_mixin import (
    ToolRoutingMixin,
)
from src.api.entities_api.services import native_execution_service as native


class LedgerHarness:
    def __init__(self, monkeypatch):
        self.rows = []
        self.root = NS(id="root", user_id="owner", status="in_progress")
        self.epoch = NS(
            root_run_id="root",
            owner_user_id="owner",
            id="epoch",
            created_at=time.time(),
        )
        self.db = MagicMock()
        session = MagicMock()
        session.begin.return_value.__enter__.return_value = self.db
        self.ledger = Mock()
        self.ledger.append_event.side_effect = self.append

        async def sync(fn):
            return fn()

        monkeypatch.setattr(native, "SessionLocal", session)
        monkeypatch.setattr(
            native, "ExecutionLedgerService", Mock(return_value=self.ledger)
        )
        monkeypatch.setattr(native, "run_tracked_sync", sync)
        monkeypatch.setattr(native, "select", MagicMock())

    def append(self, db, **kw):
        self.rows.append(
            NS(
                event_type=kw["event_type"],
                details=kw["details"],
                evidence_sha256=kw.get("evidence_sha256"),
            )
        )

    def control(self, run="worker-a", **kw):
        self.db.execute.side_effect = [
            Mock(scalar_one=Mock(return_value=self.epoch)),
            Mock(scalar_one=Mock(return_value=self.root)),
            Mock(scalar_one=Mock(return_value=self.epoch)),
            Mock(scalars=Mock(return_value=list(self.rows))),
        ]
        self.db.get.return_value = NS(id=run, user_id="owner", status="in_progress")
        return asyncio.run(
            native.NativeExecutionService.research_control(NS(), run, **kw)
        )

    def tool(self, name, run="worker-a", **args):
        return self.control(
            run,
            operation="tool",
            tool_name=name,
            arguments=args,
            call_id=f"call-{len(self.rows)}",
        )

    def search(self, run="worker-a"):
        return self.tool("perform_web_search", run, query=f"query-{len(self.rows)}")

    def read(self, run="worker-a", success=True):
        return self.control(
            run,
            operation="retrieval",
            url=f"https://example.invalid/{len(self.rows)}",
            success=success,
        )

    def fill(self, run="worker-a"):
        for _ in range(3):
            assert self.search(run)["allowed"]


@pytest.fixture
def ledger(monkeypatch):
    return LedgerHarness(monkeypatch)


def test_first_rejection_is_recoverable(ledger):
    ledger.fill()
    result = ledger.search()
    assert not result["allowed"] and not result["closed"]
    assert result["reason"] == "search_requires_read"
    assert not ledger.control()["closed"]
    assert result["evidence"] == []
    assert [e.event_type for e in ledger.rows] == ["research_tool_admitted"] * 3 + [
        "research_search_blocked"
    ]


def test_repeat_closes_only_worker(ledger):
    ledger.fill()
    ledger.search()
    result = ledger.search()
    assert (
        not result["allowed"] and result["closed"] and result["reason"] == "search_loop"
    )
    assert ledger.control()["reason"] == "search_loop"
    assert not ledger.tool("read_web_page", url="https://example.invalid/new")[
        "allowed"
    ]
    assert ledger.search("worker-b")["allowed"]
    assert not ledger.control("root")["closed"]
    assert sum(e.event_type == "research_search_blocked" for e in ledger.rows) == 2


@pytest.mark.parametrize("success", [True, False])
@pytest.mark.parametrize("warned", [True, False])
def test_recorded_read_resets_window(ledger, success, warned):
    ledger.fill()
    if warned:
        ledger.search()
    assert ledger.tool("read_web_page", url="https://example.invalid/new")["allowed"]
    ledger.read(success=success)
    ledger.fill()
    assert ledger.search()["reason"] == "search_requires_read"
    assert len(ledger.control()["evidence"]) == int(success)


@pytest.mark.parametrize(
    "name",
    [
        "read_scratchpad",
        "append_scratchpad",
        "search_web_page",
        "scroll_web_page",
        "read_web_page",
    ],
)
def test_non_retrieval_event_cannot_reset_window(ledger, name):
    ledger.fill()
    assert ledger.tool(name, url="https://example.invalid/new")["allowed"]
    assert ledger.search()["reason"] == "search_requires_read"


def test_sibling_retrieval_cannot_reset_window(ledger):
    ledger.fill()
    ledger.read("worker-b")
    assert ledger.search()["reason"] == "search_requires_read"
    assert ledger.control()["evidence"] == []
    assert len(ledger.control("root")["evidence"]) == 1


def test_supervisor_searches_unaffected(ledger):
    for _ in range(6):
        assert ledger.search("root")["allowed"]


@pytest.mark.parametrize(
    "reason",
    ["deadline", "tool_budget", "retry_budget", "unproductive_retrievals", "synthesis"],
)
def test_existing_limits_take_precedence(ledger, reason):
    ledger.fill()
    if reason == "deadline":
        ledger.epoch.created_at -= 301
    elif reason == "tool_budget":
        ledger.rows.extend(
            NS(
                event_type="research_tool_admitted",
                details={"checkpoint_id": "root", "tool_name": "read_scratchpad"},
                evidence_sha256=None,
            )
            for _ in range(77)
        )
    elif reason == "retry_budget":
        args = {"query": "same"}
        digest = hashlib.sha256(
            json.dumps(["perform_web_search", args], sort_keys=True).encode()
        ).hexdigest()
        for row in ledger.rows:
            row.evidence_sha256 = digest
        result = ledger.tool("perform_web_search", **args)
        assert result["reason"] == reason
        return
    elif reason == "unproductive_retrievals":
        for _ in range(3):
            ledger.read(success=False)
    else:
        ledger.control(operation="synthesis")
    result = ledger.search()
    assert not result["allowed"] and result["reason"] == reason
    assert not any(e.event_type == "research_search_blocked" for e in ledger.rows)


@pytest.mark.parametrize(
    "role,reason,closed,finalizing,dispatch,force",
    [
        ("worker", "search_requires_read", False, False, False, False),
        ("worker", "search_loop", True, False, False, True),
        ("worker", "deadline", True, False, False, True),
        ("worker", "search_requires_read", False, True, False, True),
        ("worker", None, False, False, True, False),
        (None, None, False, False, True, False),
    ],
)
def test_router_dispatch(role, reason, closed, finalizing, dispatch, force):
    router = ToolRoutingMixin()
    router._batfish_owner_user_id = "owner"
    router._research_output_role = role
    router._research_finalizing = finalizing
    router._research_force_synthesis = False
    router._tools_called = []
    router.set_function_call_state(
        [{"name": "perform_web_search", "arguments": {"query": "query"}, "id": "call"}]
    )
    router._resolve_allowed_platform_tool_names = AsyncMock(
        return_value={"perform_web_search"}
    )
    router._native_exec = NS(
        assert_execution_active=AsyncMock(),
        research_control=AsyncMock(
            return_value={"allowed": reason is None, "reason": reason, "closed": closed}
        ),
        submit_tool_output=AsyncMock(),
    )
    calls = []

    async def search(**kwargs):
        calls.append(kwargs)
        yield "search"

    router.handle_perform_web_search = search

    async def consume():
        return [
            x async for x in router.process_tool_calls("thread", "run", "assistant")
        ]

    assert asyncio.run(consume()) == (["search"] if dispatch else [])
    assert bool(calls) is dispatch
    assert router._research_force_synthesis is force
    assert router._native_exec.research_control.await_count == int(role is not None)
    assert router._native_exec.submit_tool_output.await_count == int(not dispatch)
    if not dispatch:
        output = router._native_exec.submit_tool_output.await_args.kwargs
        assert output["is_error"] and output["tool_call_id"] == "call"
        if not force:
            assert "read_web_page" in output["content"]


def test_batch_gets_one_correction_opportunity():
    router = ToolRoutingMixin()
    router._batfish_owner_user_id = "owner"
    router._research_output_role = "worker"
    router._research_finalizing = False
    router._research_force_synthesis = False
    router._tools_called = []
    router._resolve_allowed_platform_tool_names = AsyncMock(
        return_value={"perform_web_search"}
    )
    router._native_exec = NS(
        assert_execution_active=AsyncMock(),
        research_control=AsyncMock(
            side_effect=[
                {"allowed": False, "reason": "search_requires_read", "closed": False},
                {"allowed": False, "reason": "search_loop", "closed": True},
            ]
        ),
        submit_tool_output=AsyncMock(),
    )
    router.handle_perform_web_search = Mock(
        side_effect=AssertionError("Blocked search dispatched")
    )
    router.set_function_call_state(
        [
            {"name": "perform_web_search", "arguments": {"query": str(i)}, "id": str(i)}
            for i in range(4)
        ]
    )

    async def consume():
        return [
            x async for x in router.process_tool_calls("thread", "run", "assistant")
        ]

    assert asyncio.run(consume()) == []
    assert not router._research_force_synthesis
    assert router._native_exec.research_control.await_count == 1
    assert router._native_exec.submit_tool_output.await_count == 4
    router.set_function_call_state(
        [{"name": "perform_web_search", "arguments": {"query": "retry"}, "id": "retry"}]
    )
    assert asyncio.run(consume()) == []
    assert router._research_force_synthesis
    assert router._native_exec.research_control.await_count == 2
    router.handle_perform_web_search.assert_not_called()
