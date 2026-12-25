"""The coding tool's stream frames and their events (spec 016, INV-COD-18)."""

import pytest

from projectdavid import (
    CodingApprovalEvent,
    CodingCallEvent,
    CodingEditEvent,
    CodingExploreEvent,
    CodingOutputEvent,
    CodingResultEvent,
    CodingTasksEvent,
)
from projectdavid.clients.synchronous_inference_wrapper import (
    SynchronousInferenceStream,
)


@pytest.fixture
def stream():
    instance = SynchronousInferenceStream(inference=None)
    instance.run_id = "run_1"
    return instance


def test_one_call_maps_to_its_four_events_in_order(stream):
    frames = [
        {
            "type": "coding_call",
            "run_id": "run_1",
            "action_id": "act_1",
            "tool": "terminal",
            "operation": "command",
            "mode": "build",
            "command": "pytest -q",
        },
        {
            "type": "coding_output",
            "run_id": "run_1",
            "action_id": "act_1",
            "content": "3 passed\n",
        },
        {
            "type": "coding_result",
            "run_id": "run_1",
            "action_id": "act_1",
            "outcome": "ok",
            "exit_code": 0,
            "duration_ms": 812,
            "truncated": False,
        },
    ]
    events = [stream._map_chunk_to_event(frame) for frame in frames]

    assert [type(event) for event in events] == [
        CodingCallEvent,
        CodingOutputEvent,
        CodingResultEvent,
    ]
    call, output, result = events
    assert (call.tool, call.operation, call.mode, call.command, call.path) == (
        "terminal",
        "command",
        "build",
        "pytest -q",
        None,
    )
    assert str(call) == "pytest -q"
    assert output.content == "3 passed\n" and str(output) == "3 passed\n"
    assert (result.outcome, result.exit_code, result.duration_ms, result.truncated) == (
        "ok",
        0,
        812,
        False,
    )
    assert {event.action_id for event in events} == {"act_1"}
    assert {event.run_id for event in events} == {"run_1"}


def test_an_edit_carries_its_path_and_diff(stream):
    event = stream._map_chunk_to_event(
        {
            "type": "coding_edit",
            "run_id": "run_1",
            "action_id": "act_2",
            "path": "/workspace/app.py",
            "operation": "str_replace",
            "diff": "--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-a\n+b\n",
        }
    )
    assert isinstance(event, CodingEditEvent)
    assert event.path == "/workspace/app.py"
    assert event.operation == "str_replace"
    assert event.diff.startswith("--- a/app.py")


def test_each_event_serialises_with_its_frame_type(stream):
    for frame_type, cls in (
        ("coding_call", CodingCallEvent),
        ("coding_output", CodingOutputEvent),
        ("coding_edit", CodingEditEvent),
        ("coding_result", CodingResultEvent),
        ("coding_approval", CodingApprovalEvent),
        ("coding_explore", CodingExploreEvent),
    ):
        event = stream._map_chunk_to_event({"type": frame_type, "run_id": "run_1"})
        assert isinstance(event, cls)
        assert event.to_dict()["type"] == frame_type


def test_a_frame_of_the_wrong_shape_keeps_only_well_typed_values(stream):
    event = stream._map_chunk_to_event(
        {
            "type": "coding_result",
            "run_id": "run_1",
            "action_id": 7,
            "outcome": ["ok"],
            "exit_code": True,
            "duration_ms": "12",
            "truncated": "yes",
        }
    )
    assert isinstance(event, CodingResultEvent)
    assert event.action_id is None
    assert event.outcome == ""
    assert event.exit_code is None and event.duration_ms is None
    assert event.truncated is False


def test_an_unknown_frame_type_is_still_skipped(stream):
    assert (
        stream._map_chunk_to_event({"type": "coding_unknown", "run_id": "run_1"})
        is None
    )


def test_a_call_says_what_it_is_for_and_what_it_does_in_the_background(stream):
    frames = [
        {"type": "coding_call", "command": "npm start", "note": "Start the server"},
        {"type": "coding_approval", "command": "npm start", "note": "Start the server"},
        {"type": "coding_call", "command": "", "background_id": 2},
        {"type": "coding_call", "note": 7, "background": "yes", "background_id": True},
        {"type": "coding_explore", "event": "explorer_call", "note": "Read the tests"},
        {"type": "coding_explore", "event": "explorer_call", "background_id": 2},
    ]
    frames[0]["background"] = frames[1]["background"] = True
    call, approval, later, odd, explorer, waits = map(
        stream._map_chunk_to_event, frames
    )
    for event in (call, approval):
        assert event.note == "Start the server"
        assert event.background is True and event.background_id is None
    assert (later.note, later.background, later.background_id) == (None, False, 2)
    assert (odd.note, odd.background, odd.background_id) == (None, False, None)
    assert (explorer.note, explorer.background_id) == ("Read the tests", None)
    assert (waits.note, waits.background, waits.background_id) == (None, False, 2)


def test_a_call_outside_of_the_session_says_what_it_asks_for(stream):
    asked = {
        "query": "stable sort",
        "url": "https://docs.example/sort",
        "page": 0,
        "server": "Tracker",
        "name": "create_issue",
        "arguments": '{\n  "title": "Sort is slow"\n}',
    }
    for kind in ("coding_call", "coding_approval"):
        event = stream._map_chunk_to_event(
            {"type": kind, "tool": "read_web_page", "operation": "web_read", **asked}
        )
        assert {key: getattr(event, key) for key in asked} == asked
        assert event.to_dict()["url"] == asked["url"]
        assert (event.command, event.path, event.background) == (None, None, False)

        odd = stream._map_chunk_to_event(
            {"type": kind, "query": 7, "url": ["u"], "page": "1", "arguments": {}}
        )
        assert [getattr(odd, key) for key in asked] == [None] * len(asked)
        assert str(odd) == ""

        # a call in its own words, in one of them
        words = [
            ({"command": "", "url": "u"}, ""),
            ({"query": "q", "url": "u"}, "q"),
            ({"url": "u"}, "u"),
            ({"name": "create_issue", "server": "Tracker"}, "create_issue"),
        ]
        for fields, text in words:
            assert str(stream._map_chunk_to_event({"type": kind, **fields})) == text


def test_a_result_tells_of_the_background_of_the_session_and_of_the_repositorys_file(
    stream,
):
    ended = {"action_id": "act_1", "number": 1, "state": "ended"}
    event = stream._map_chunk_to_event(
        {
            "type": "coding_result",
            "background": [
                {**ended, "exit_code": 3, "duration_ms": 900},
                {**ended, "number": "1", "exit_code": True},
                {"action_id": 7, "state": "ended"},
                {"action_id": "act_1"},
                "ended",
            ],
            "new_session": True,
            "guide": {
                "file": "AGENTS.md",
                "chars": 812,
                "truncated": True,
                "text": "x",
            },
        }
    )
    assert event.background == [
        {**ended, "exit_code": 3, "duration_ms": 900},
        {**ended, "number": None, "exit_code": None, "duration_ms": None},
    ]
    assert event.new_session is True
    assert event.guide == {"file": "AGENTS.md", "chars": 812, "truncated": True}

    odd = {"background": {}, "new_session": "yes", "guide": "AGENTS.md"}
    event = stream._map_chunk_to_event({"type": "coding_result", **odd})
    assert (event.background, event.new_session, event.guide) == ([], False, None)
    unnamed = {"guide": {"file": 7}}
    event = stream._map_chunk_to_event({"type": "coding_result", **unnamed})
    assert event.guide is None
    # of the platform's own check of the work: what the model was told, as text only
    told = {"type": "coding_result", "told": "The check of the platform passed."}
    assert stream._map_chunk_to_event(told).told == told["told"]
    assert event.told is None
    assert stream._map_chunk_to_event({**told, "told": ["x"]}).told is None


def test_a_result_carries_the_calls_pushes_and_skips_entries_of_another_shape(stream):
    pushed = {
        "branch": "projectdavid/thread-1",
        "outcome": "pushed",
        "old_commit": None,
        "new_commit": "a" * 40,
    }
    event = stream._map_chunk_to_event(
        {
            "type": "coding_result",
            "run_id": "run_1",
            "action_id": "act_3",
            "outcome": "ok",
            "pushes": [
                pushed,
                {
                    "branch": "projectdavid/thread-1",
                    "outcome": "refused",
                    "old_commit": 7,
                },
                {"outcome": ["pushed"]},
                "pushed",
            ],
        }
    )
    assert isinstance(event, CodingResultEvent)
    assert event.pushes == [
        pushed,
        {
            "branch": "projectdavid/thread-1",
            "outcome": "refused",
            "old_commit": None,
            "new_commit": None,
        },
    ]
    assert event.to_dict()["pushes"] == event.pushes


def test_a_result_without_git_has_no_pushes(stream):
    event = stream._map_chunk_to_event(
        {"type": "coding_result", "run_id": "run_1", "outcome": "ok", "pushes": "x"}
    )
    assert event.pushes == []


def test_a_call_that_waits_carries_what_it_would_do(stream):
    """Approve mode (tasks T045): the command, or the path and the text of a change."""
    command = stream._map_chunk_to_event(
        {
            "type": "coding_approval",
            "run_id": "run_1",
            "action_id": "act_4",
            "tool": "terminal",
            "operation": "command",
            "seconds": 600,
            "command": "make test",
        }
    )
    assert isinstance(command, CodingApprovalEvent)
    assert (
        command.action_id,
        command.tool,
        command.operation,
        command.seconds,
        command.command,
        command.path,
    ) == ("act_4", "terminal", "command", 600, "make test", None)
    assert str(command) == "make test"
    assert command.check is None
    early = {"type": "coding_approval", "operation": "check", "check": "early"}
    assert stream._map_chunk_to_event(early).check == "early"

    change = stream._map_chunk_to_event(
        {
            "type": "coding_approval",
            "run_id": "run_1",
            "action_id": "act_5",
            "tool": "file_editor",
            "operation": "insert",
            "seconds": "600",
            "path": "/workspace/app.py",
            "new_str": "x = 1\n",
            "old_str": 7,
            "insert_line": 2,
        }
    )
    assert isinstance(change, CodingApprovalEvent)
    assert (change.path, change.new_str, change.insert_line) == (
        "/workspace/app.py",
        "x = 1\n",
        2,
    )
    # Values of the wrong type are left out, as for the other coding frames.
    assert change.seconds is None and change.old_str is None
    assert change.file_text is None and change.command is None
    assert str(change) == "/workspace/app.py"
    assert change.to_dict()["type"] == "coding_approval"
    flag = stream._map_chunk_to_event(
        {"type": "coding_approval", "run_id": "run_1", "insert_line": True}
    )
    assert flag.insert_line is None and flag.tool == "" and flag.action_id is None


def test_an_explore_call_and_its_explorers_map_to_explore_events(stream):
    """Explorer sub-runs (tasks T081): the call's start and end, and each explorer's."""
    frames = [
        {
            "type": "coding_explore",
            "action_id": "act_9",
            "event": "started",
            "tasks": 2,
        },
        {
            "type": "coding_explore",
            "action_id": "act_9",
            "event": "explorer_started",
            "explorer": 1,
            "explorer_run_id": "run_x1",
        },
        {
            "type": "coding_explore",
            "action_id": "act_9",
            "event": "explorer_call",
            "explorer": 1,
            "tool": "terminal",
            "operation": "command",
            "command": "rg -n add",
        },
        {
            "type": "coding_explore",
            "action_id": "act_9",
            "event": "explorer_call",
            "explorer": 2,
            "tool": "file_editor",
            "operation": "view",
            "path": "/workspace/calc.py",
        },
        {
            "type": "coding_explore",
            "action_id": "act_9",
            "event": "explorer_finished",
            "explorer": 1,
            "outcome": "completed",
            "report_chars": 412,
        },
        {
            "type": "coding_explore",
            "action_id": "act_9",
            "event": "finished",
            "outcome": "ok",
        },
    ]
    events = [stream._map_chunk_to_event(frame) for frame in frames]

    assert all(isinstance(event, CodingExploreEvent) for event in events)
    assert [str(event) for event in events] == [
        "started",
        "explorer_started",
        "explorer_call",
        "explorer_call",
        "explorer_finished",
        "finished",
    ]
    started, begun, command, view, ended, finished = events
    assert started.tasks == 2 and started.explorer is None
    assert (begun.explorer, begun.explorer_run_id) == (1, "run_x1")
    assert (command.tool, command.operation, command.command, command.path) == (
        "terminal",
        "command",
        "rg -n add",
        None,
    )
    assert (view.explorer, view.path) == (2, "/workspace/calc.py")
    assert (ended.outcome, ended.report_chars) == ("completed", 412)
    assert finished.outcome == "ok"
    assert {event.action_id for event in events} == {"act_9"}
    assert {event.run_id for event in events} == {"run_1"}
    assert finished.to_dict()["type"] == "coding_explore"


def test_an_explore_frame_of_the_wrong_shape_keeps_only_well_typed_values(stream):
    event = stream._map_chunk_to_event(
        {
            "type": "coding_explore",
            "event": 3,
            "tasks": True,
            "explorer": "1",
            "explorer_run_id": 5,
            "outcome": ["ok"],
            "report_chars": 1.5,
        }
    )
    assert isinstance(event, CodingExploreEvent)
    assert event.event == "" and event.action_id is None
    assert event.tasks is None and event.explorer is None
    assert event.explorer_run_id is None and event.outcome is None
    assert event.report_chars is None


def test_a_task_list_and_the_skills_of_a_repository_are_events(stream):
    about = {"run_id": "run_1"}
    tasks = [
        {"title": "Read", "status": "done"},
        {"title": "Fix", "status": "todo", "notes": "calc.py"},
    ]
    listed, result = [
        stream._map_chunk_to_event(frame)
        for frame in (
            {
                "type": "coding_tasks",
                "action_id": "act_1",
                "tasks": [*tasks, {"title": 1, "status": "done"}, {"title": "x"}, "x"],
                **about,
            },
            {
                "type": "coding_result",
                "action_id": "act_2",
                "outcome": "ok",
                "skills": {"count": 1, "names": ["deploy"]},
                **about,
            },
        )
    ]

    assert isinstance(listed, CodingTasksEvent)
    assert (listed.action_id, listed.tasks) == ("act_1", tasks)
    assert str(listed) == "1 of 2 tasks done"
    assert result.skills == {"count": 1, "names": ["deploy"]}
