"""Scope, provenance and bounds of the runtime source inventory."""

import json
from types import SimpleNamespace as NS

import pytest

from src.api.entities_api.services import native_execution_service as native


class Records:
    def __init__(self):
        self.records = {}
        self.rows = []

    def get(self, model, key):
        return self.records.get((model, key))

    def page(
        self,
        run="a",
        url="https://sources.invalid/a",
        text="Actual source text",
        tool="read_web_page",
        verified=True,
    ):
        n = str(len(self.rows))
        aid, mid, cid = "action-" + n, "message-" + n, "call-" + n
        tid = "thread-" + run
        self.records[native.Run, run] = NS(user_id="owner", thread_id=tid)
        self.records[native.Thread, tid] = NS(owner_id="owner")
        action = NS(
            run_id=run,
            tool_name=tool,
            status="completed",
            tool_call_id=cid,
            function_args={"url": url},
        )
        message = NS(
            thread_id=tid,
            role="tool",
            tool_call_id=cid,
            meta_data={"action_id": aid, "is_error": False},
            content=text,
        )
        self.records[native.Action, aid] = action
        self.records[native.Message, mid] = message
        if verified:
            self.rows.append(
                NS(
                    event_type="research_retrieval",
                    details={"checkpoint_id": run, "status": "success"},
                    evidence_sha256=native._research_url_digest(url),
                )
            )
        self.rows.append(
            NS(
                event_type="research_excerpt",
                details={"checkpoint_id": run, "tool_name": tool},
                action_id_snapshot=aid,
                evidence_ref=mid,
                tool_call_id_snapshot=cid,
                evidence_sha256=native._research_payload_digest(url, text),
            )
        )
        return action, message

    def inventory(self, run="root"):
        return native._research_inventory(
            self, self.rows, owner_id="owner", run_id=run, root_id="root"
        )


def test_root_sees_both_workers_but_workers_see_only_own():
    db = Records()
    db.page()
    db.page(run="b", url="https://sources.invalid/b", text="B evidence")
    assert len(db.inventory()) == 2
    assert [x["url"] for x in db.inventory("a")] == ["https://sources.invalid/a"]
    assert [x["url"] for x in db.inventory("b")] == ["https://sources.invalid/b"]
    assert db.inventory("c") == []


@pytest.mark.parametrize(
    "fault",
    [
        "foreign_run",
        "foreign_thread",
        "wrong_action",
        "wrong_thread",
        "wrong_role",
        "wrong_call",
        "wrong_metadata",
        "error",
        "pending",
        "search_snippet",
        "changed_tool",
        "changed_text",
        "changed_url",
        "missing_message",
        "missing_action",
        "invalid_url",
    ],
)
def test_invalid_or_modified_record_is_not_evidence(fault):
    db = Records()
    action, message = db.page()
    if fault == "foreign_run":
        db.records[native.Run, "a"].user_id = "other"
    elif fault == "foreign_thread":
        db.records[native.Thread, "thread-a"].owner_id = "other"
    elif fault == "wrong_action":
        action.run_id = "b"
    elif fault == "wrong_thread":
        message.thread_id = "thread-b"
    elif fault == "wrong_role":
        message.role = "user"
    elif fault == "wrong_call":
        message.tool_call_id = "different"
    elif fault == "wrong_metadata":
        message.meta_data["action_id"] = "different"
    elif fault == "error":
        message.meta_data["is_error"] = True
    elif fault == "pending":
        action.status = "pending"
    elif fault == "search_snippet":
        action.tool_name = "perform_web_search"
    elif fault == "changed_tool":
        action.tool_name = "search_web_page"
    elif fault == "changed_text":
        message.content = "Modified evidence"
    elif fault == "changed_url":
        action.function_args["url"] = "https://sources.invalid/other"
    elif fault == "missing_message":
        del db.records[native.Message, "message-0"]
    elif fault == "missing_action":
        del db.records[native.Action, "action-0"]
    elif fault == "invalid_url":
        action.function_args["url"] = "file:///etc/passwd"
    assert db.inventory() == []


def test_navigation_cannot_establish_source_authority():
    db = Records()
    db.page(run="a")
    db.page(run="b", tool="search_web_page", verified=False)
    assert db.inventory("b") == []
    assert len(db.inventory()) == 1


def test_failed_read_does_not_authorize_excerpt():
    db = Records()
    db.page(tool="search_web_page", verified=False)
    db.rows.insert(
        0,
        NS(
            event_type="research_retrieval",
            details={"checkpoint_id": "a", "status": "failed"},
            evidence_sha256=native._research_url_digest("https://sources.invalid/a"),
        ),
    )
    assert db.inventory() == []


def test_keyword_evidence_prioritized_and_deduplicated():
    db = Records()
    db.page(text="Cover page")
    db.page(
        tool="search_web_page",
        text="Additions to property and equipment: 64,551",
        verified=False,
    )
    db.page(
        tool="search_web_page",
        text="Additions to property and equipment: 64,551",
        verified=False,
    )
    result = db.inventory()
    assert len(result) == 2
    assert result[0]["tool"] == "search_web_page"
    assert "64,551" in result[0]["excerpt"]


def test_inventory_bounds_include_json_escaping():
    db = Records()
    for i in range(80):
        db.page(url=f"https://sources.invalid/{i}", text='"\\\n' * 4000)
    result = db.inventory()
    assert (
        len(json.dumps(result, ensure_ascii=False)) <= native._RESEARCH_INVENTORY_LIMIT
    )
    assert len(result) > 1
    assert all(len(x["excerpt"]) <= native._RESEARCH_EXCERPT_LIMIT for x in result)
    assert len({x["url"] for x in result}) == len(result)


def test_long_url_is_not_truncated_into_false_citation():
    db = Records()
    db.page(url="https://sources.invalid/" + "a" * 2048)
    assert db.inventory() == []


def test_fragment_preserved_in_exact_source_url():
    db = Records()
    url = "https://sources.invalid/a#financials"
    db.page(url=url)
    assert db.inventory()[0]["url"] == url
