"""Deterministic research recovery checks; no DB, Redis or provider I/O."""

import asyncio
import hashlib
import json
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from src.api.entities_api.orchestration.engine.orchestrator_core import OrchestratorCore
from src.api.entities_api.orchestration.mixins import context_mixin as context
from src.api.entities_api.orchestration.mixins.web_search_mixin import (
    SearxNGClient,
    WebSearchMixin,
)
from src.api.entities_api.services import native_execution_service as native


def retrieval(run, status, url="https://example.invalid/source"):
    return NS(
        event_type="research_retrieval",
        details={"checkpoint_id": run, "status": status},
        evidence_sha256=hashlib.sha256(url.encode()).hexdigest(),
    )


def tool(name="read_web_page", args=None):
    return NS(
        event_type="research_tool_admitted",
        details={"tool_name": name},
        evidence_sha256=hashlib.sha256(
            json.dumps([name, args or {}], sort_keys=True).encode()
        ).hexdigest(),
    )


@pytest.mark.parametrize(
    "case,run_id,expected",
    [
        ("failed_worker", "worker-a", "unproductive_retrievals"),
        ("failed_worker", "root", None),
        ("failed_worker", "worker-b", None),
        ("interleaved", "worker-a", "unproductive_retrievals"),
        ("interleaved", "root", None),
        ("interleaved", "worker-b", None),
        ("interleaved", "worker-c", None),
        ("recovered", "worker-a", None),
        ("deadline", "worker-b", "deadline"),
        ("tool_budget", "root", "tool_budget"),
        ("synthesis", "worker-a", "synthesis"),
        ("synthesis", "worker-b", None),
        ("delegation_budget", "root", "delegation_budget"),
        ("retry_budget", "worker-b", "retry_budget"),
        ("inaccessible_url", "worker-b", "inaccessible_url"),
        ("cancelled", "worker-b", "cancelled"),
        ("foreign_owner", "worker-b", "foreign_owner"),
    ],
)
def test_research_control(monkeypatch, case, run_id, expected):
    rows = [
        retrieval("worker-a", "failed", f"https://example.invalid/{i}")
        for i in range(3)
    ]
    success = retrieval("worker-c", "success")
    operation = {
        "operation": "tool",
        "tool_name": "read_scratchpad",
        "call_id": "new-call",
    }
    if case == "interleaved":
        rows.insert(1, success)
    elif case == "recovered":
        rows.append(retrieval("worker-a", "success"))
    elif case == "tool_budget":
        rows.extend(tool() for _ in range(80))
    elif case == "synthesis":
        rows.append(retrieval("worker-a", "success"))
        rows.append(
            NS(event_type="research_synthesis", details={"checkpoint_id": "worker-a"})
        )
    elif case == "delegation_budget":
        rows.extend(tool("delegate_research_task", {"task": str(i)}) for i in range(5))
        operation.update(tool_name="delegate_research_task", arguments={"task": "new"})
    elif case == "retry_budget":
        rows.extend(tool("read_scratchpad") for _ in range(3))
    elif case == "inaccessible_url":
        operation.update(
            tool_name="read_web_page", arguments={"url": "https://example.invalid/0"}
        )
    epoch = NS(
        root_run_id="root",
        owner_user_id="owner",
        id="epoch",
        created_at=time.time() - (301 if case == "deadline" else 0),
    )
    root = NS(
        id="root",
        user_id="owner",
        status="cancelled" if case == "cancelled" else "in_progress",
    )
    run = NS(
        id=run_id,
        user_id="other" if case == "foreign_owner" else "owner",
        status="in_progress",
    )
    db = MagicMock()
    db.execute.side_effect = [
        Mock(scalar_one=Mock(return_value=epoch)),
        Mock(scalar_one=Mock(return_value=root)),
        Mock(scalar_one=Mock(return_value=epoch)),
        Mock(scalars=Mock(return_value=rows)),
    ]
    db.get.return_value = run
    session = MagicMock()
    session.begin.return_value.__enter__.return_value = db
    ledger = Mock()

    async def sync(fn):
        return fn()

    monkeypatch.setattr(native, "SessionLocal", session)
    monkeypatch.setattr(native, "ExecutionLedgerService", Mock(return_value=ledger))
    monkeypatch.setattr(native, "run_tracked_sync", sync)
    monkeypatch.setattr(native, "select", MagicMock())
    coro = native.NativeExecutionService.research_control(NS(), run_id, **operation)
    if case == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(coro)
        ledger.append_event.assert_not_called()
        return
    if case == "foreign_owner":
        with pytest.raises(RuntimeError, match="ownership mismatch"):
            asyncio.run(coro)
        ledger.append_event.assert_not_called()
        return
    result = asyncio.run(coro)
    assert result["reason"] == expected
    assert result["allowed"] is (expected is None)
    assert ledger.append_event.call_count == int(expected is None)
    assert result["evidence"] == [
        e.evidence_sha256
        for e in rows
        if e.event_type == "research_retrieval"
        and e.details["status"] == "success"
        and (run_id == "root" or e.details["checkpoint_id"] == run_id)
    ]


@pytest.mark.parametrize("role", ["worker", "supervisor"])
@pytest.mark.parametrize("evidence", [[], ["verified-source-digest"]])
@pytest.mark.parametrize("core_owned", [True, False])
def test_synthesis_evidence_guard(role, evidence, core_owned):
    # Stop at the next operation after the guard. This exercises the actual
    # context setup, not an imitation of its decision logic.
    class ReachedHistory(Exception):
        pass

    service = NS(
        research_control=AsyncMock(
            return_value={
                "closed": True,
                "reason": "unproductive_retrievals",
                "evidence": evidence,
            }
        ),
        get_raw_messages=AsyncMock(side_effect=ReachedHistory),
    )
    worker = NS(
        _core_owns_research_output=core_owned,
        _research_turn_number=5,
        _active_run_id="run",
        _native_exec=service,
        _should_finalize_research_turn=Mock(return_value=True),
    )
    # Cache access is the first history operation when force_refresh=False.
    worker.message_cache = NS(get_history_sync=Mock(side_effect=ReachedHistory))
    args = dict(
        assistant_id="assistant",
        thread_id="thread",
        deep_research=role == "supervisor",
        research_worker=role == "worker",
    )
    if evidence or not core_owned:
        with pytest.raises(ReachedHistory):
            asyncio.run(context.ContextMixin._set_up_context_window(worker, **args))
        worker.message_cache.get_history_sync.assert_called_once_with("thread")
    else:
        with pytest.raises(
            context.SafeError, match="no successfully retrieved sources"
        ):
            asyncio.run(context.ContextMixin._set_up_context_window(worker, **args))
        worker.message_cache.get_history_sync.assert_not_called()
    assert service.research_control.await_count == 2
    assert service.research_control.await_args.kwargs == {"operation": "synthesis"}


URL = "https://example.invalid/verified"
DIGEST = hashlib.sha256(URL.encode()).hexdigest()


@pytest.mark.parametrize(
    "text,evidence,expected",
    [
        ("[source](" + URL + ")", [DIGEST], None),
        ("[source](" + URL + "#section)", [DIGEST], None),
        ("No citations here", [DIGEST], "missing_citations"),
        ("https://example.invalid/other", [DIGEST], "unsupported_citations"),
        (URL + " https://example.invalid/other", [DIGEST], "unsupported_citations"),
        ("NO_VERIFIED_FINDINGS", [DIGEST], "failure"),
        ("  NO_VERIFIED_FINDINGS  ", [DIGEST], "failure"),
        (URL, [], "failure"),
        (
            "NO_VERIFIED_FINDINGS and an unsupported claim",
            [DIGEST],
            "missing_citations",
        ),
    ],
)
def test_citation_contract(text, evidence, expected):
    validate = OrchestratorCore._research_citation_failure
    if expected == "failure":
        with pytest.raises(
            context.SafeError, match="no successfully retrieved sources"
        ):
            validate(text, evidence)
    else:
        result = validate(text, evidence)
        assert (result[0] if result else None) == expected
        if result:
            assert "NO_VERIFIED_FINDINGS" in result[1]


@pytest.mark.parametrize(
    "research,page,searched,count,blocked",
    [
        (True, 1, False, 0, True),
        (True, 0, False, 0, False),
        (True, 1, True, 0, False),
        (False, 1, False, 0, False),
        (True, 1, True, 3, True),
        (False, 1, False, 3, True),
    ],
)
def test_scroll_policy_unchanged(research, page, searched, count, blocked):
    session = {
        "urls_searched": {URL} if searched else set(),
        "url_scroll_counts": {URL: count},
    }
    worker = NS(_get_or_create_session=Mock(return_value=session))
    result = WebSearchMixin._check_scroll_allowed(
        worker, "run", URL, page, research_guidance=research
    )
    assert bool(result) == blocked
    if result:
        assert "MANDATORY" not in result


@pytest.mark.parametrize("tier", [1, 2, 3])
def test_search_result_is_evidence_not_workflow(tier):
    client = NS(
        search=AsyncMock(
            return_value=[
                NS(url=URL, title="Source", engine="test", snippet="Evidence")
            ]
        )
    )
    result = asyncio.run(
        SearxNGClient.format_for_agent(
            client, "query", query_tier=tier, research_guidance=False
        )
    )
    assert URL in result and "Evidence" in result
    assert "MANDATORY" not in result and "requires" not in result


@pytest.mark.parametrize("role", ["worker", "supervisor"])
@pytest.mark.parametrize("core_owned", [True, False])
def test_synthesis_single_instruction_authority(role, core_owned):
    service = NS(
        research_control=AsyncMock(
            return_value={"closed": True, "reason": "deadline", "evidence": [DIGEST]}
        )
    )
    worker = NS(
        _core_owns_research_output=core_owned,
        _research_turn_number=5,
        _active_run_id="run",
        _native_exec=service,
        _should_finalize_research_turn=Mock(return_value=True),
        _research_synthesis_notes=AsyncMock(return_value="EVIDENCE DATA"),
        _research_candidate_text="DRAFT DATA",
        _research_synthesis_retry_reason="CORRECTION RULE",
        _normalize_roles=lambda messages: messages,
    )
    worker.message_cache = NS(
        get_history_sync=Mock(
            return_value=[{"role": "user", "content": "Original task"}]
        )
    )
    messages = asyncio.run(
        context.ContextMixin._set_up_context_window(
            worker,
            assistant_id="assistant",
            thread_id="thread",
            deep_research=role == "supervisor",
            research_worker=role == "worker",
            trunk=False,
        )
    )
    assert messages[0]["role"] == "system"
    assert "CORRECTION RULE" in messages[0]["content"]
    assert ("NO_VERIFIED_FINDINGS" in messages[0]["content"]) == core_owned
    assert ("in this run" in messages[0]["content"]) == (role == "worker")
    assert messages[-1]["role"] == "user"
    assert (
        "EVIDENCE DATA" in messages[-1]["content"]
        and "DRAFT DATA" in messages[-1]["content"]
    )
    assert "CORRECTION RULE" not in messages[-1]["content"]
    assert "Respond now" not in messages[-1]["content"]


@pytest.mark.parametrize("expired", [True, False])
def test_citation_retry_stays_bounded(expired):
    worker = NS(
        _research_budget={"hard_deadline": time.time() + (-1 if expired else 60)},
        _research_finalizing=True,
        _research_output_role="worker",
        _research_synthesis_retries=0,
    )
    schedule = OrchestratorCore._schedule_research_synthesis_retry
    assert schedule(worker, "run", "missing_citations", "correction") is not expired
    assert not schedule(worker, "run", "missing_citations", "correction")


@pytest.mark.parametrize("role", [None, "worker"])
@pytest.mark.parametrize("tool_name", ["perform_web_search", "read_web_page"])
def test_dispatch_returns_raw_evidence(monkeypatch, role, tool_name):
    from src.api.entities_api.orchestration.mixins import web_search_mixin as web

    search = NS(format_for_agent=AsyncMock(return_value="Raw search results"))
    monkeypatch.setattr(web, "SearxNGClient", Mock(return_value=search))
    monkeypatch.setattr(
        web,
        "ToolValidator",
        Mock(return_value=NS(validate_args=Mock(return_value=None))),
    )
    service = NS(
        create_action=AsyncMock(return_value=NS(id="action")),
        read_url=AsyncMock(return_value="Raw page evidence"),
        research_control=AsyncMock(),
        get_web_favicon=AsyncMock(return_value=None),
        submit_tool_output=AsyncMock(return_value=NS(id="message")),
        update_action_status=AsyncMock(),
    )
    worker = WebSearchMixin()
    worker._native_exec = service
    worker._research_output_role = role
    args = (
        {"query": "compare two values"}
        if tool_name == "perform_web_search"
        else {"url": URL}
    )

    async def consume():
        return [
            event
            async for event in worker._execute_web_tool_logic(
                tool_name, list(args), "thread", "run", "assistant", args, "call", None
            )
        ]

    asyncio.run(consume())
    service.submit_tool_output.assert_awaited_once()
    result = service.submit_tool_output.await_args.kwargs
    assert not result["is_error"]
    if tool_name == "perform_web_search":
        assert result["content"] == "Raw search results"
        assert search.format_for_agent.await_args.kwargs["research_guidance"] is False
        service.research_control.assert_not_awaited()
    else:
        assert result["content"] == "Raw page evidence"
        if role:
            service.research_control.assert_awaited_once_with(
                "run",
                operation="retrieval",
                url=URL,
                success=True,
                tool_name="read_web_page",
                action_id="action",
                message_id="message",
                call_id="call",
                content="Raw page evidence",
            )
        else:
            service.research_control.assert_not_awaited()
