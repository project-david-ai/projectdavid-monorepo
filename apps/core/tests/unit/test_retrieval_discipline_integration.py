"""Actual recursive research lifecycle with mocked providers, retrieval and wallet.

Requires the previously commissioned test_managed_kimi_research.py beside this file.
"""

import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.api.entities_api.orchestration.mixins.web_search_mixin import SearxNGClient

_spec = importlib.util.spec_from_file_location(
    "commissioned_research_fixture",
    Path(__file__).with_name("test_managed_kimi_research.py"),
)
_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture)
sessions = _fixture.sessions
case = _fixture.case


@pytest.mark.parametrize("model", [_fixture.KIMI, _fixture.QWEN], ids=["kimi", "qwen"])
@pytest.mark.parametrize("outcome", ["recover", "no_evidence", "with_evidence"])
def test_retrieval_discipline_lifecycle(case, monkeypatch, model, outcome):
    case.model = model
    url = _fixture.URLS[1]
    finding = _fixture.FINDINGS[1]
    report = _fixture.FINDINGS[0] if outcome == "no_evidence" else _fixture.REPORT
    search = AsyncMock(return_value=f"Relevant source: {url}")
    monkeypatch.setattr(SearxNGClient, "format_for_agent", search)
    original_reply = case.reply
    script = []
    if outcome == "with_evidence":
        script.append(("read_web_page", {"url": url}))
    script.extend(("perform_web_search", {"query": f"query {i}"}) for i in range(4))
    if outcome == "recover":
        script.extend(
            [
                ("read_web_page", {"url": url}),
                ("append_scratchpad", {"note": finding}),
                "Draft",
                finding,
            ]
        )
    else:
        script.append(("perform_web_search", {"query": "ignored correction"}))
        if outcome == "with_evidence":
            script.append(finding)

    def reply(run_id, turn):
        if run_id == case.root.id:
            return report if turn == 5 else original_reply(run_id, turn)
        if list(case.turns).index(run_id) == 2:
            return script[turn]
        return original_reply(run_id, turn)

    case.reply = reply
    response = asyncio.run(case.start())
    assert response.status_code == 200
    root, first, second = case.turns
    assert search.await_count == 3
    assert [f["content"] for f in case.frames if f.get("type") == "content"] == [report]
    events = case.rows(_fixture.ExecutionEvent)
    blocked = [e for e in events if e.event_type == "research_search_blocked"]
    assert len(blocked) == (1 if outcome == "recover" else 2)
    assert all(e.details["checkpoint_id"] == second for e in blocked)
    admitted = [
        e
        for e in events
        if e.event_type == "research_tool_admitted"
        and e.details.get("tool_name") == "perform_web_search"
    ]
    assert len(admitted) == 3
    statuses = {r.id: r.status for r in case.rows(_fixture.Run)}
    assert statuses == {
        root: "completed",
        first: "completed",
        second: "failed" if outcome == "no_evidence" else "completed",
    }
    assert len(case.turns[second]) == len(script)
    correction_turn = 5 if outcome == "with_evidence" else 4
    assert "Search limit reached" in str(
        case.turns[second][correction_turn]["messages"]
    )
    assert case.turns[second][correction_turn].get("tools")
    if outcome != "no_evidence":
        assert not case.turns[second][-1].get("tools")
    assert all(
        e.state == statuses[e.run_id] for e in case.rows(_fixture.RunExecutionEpoch)
    )
