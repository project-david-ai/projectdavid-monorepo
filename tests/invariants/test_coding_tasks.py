"""The task list of a coding Run: INV-COD-53 (specs/016-coding-agent, contracts/coding-tools.md,
15).

The model keeps the steps of its task with ``task_tracker``, so that whoever follows the work sees
what is done and what is not. The tool is Core's own: it touches no workspace, so it needs no
session and no approval. The list is kept with the call's result, the client that follows the Run
gets it in a ``coding_tasks`` frame, and what is left of it stays in the model's context.

Core runs the whole way of ``test_coding_agent`` and ``test_coding_model_calls``, over doubles of
the provider and of the sandbox service; the client's part is the SDK's.
"""

from __future__ import annotations

import dataclasses
import functools
import importlib
import io
import json
import logging

import pytest
from projectdavid.cli import code
from projectdavid.clients.synchronous_inference_wrapper import (
    SynchronousInferenceStream,
)
from projectdavid.events import CodingTasksEvent
from projectdavid_orm import Action, Message

from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.services import coding_condensation as condensation
from src.api.entities_api.services import coding_tasks, coding_tool

agent = importlib.import_module("test_coding_agent")
condensing = importlib.import_module("test_coding_condensation")
model_calls = importlib.import_module("test_coding_model_calls")
no_pause, sandbox = agent.no_pause, agent.sandbox
managed = condensing.managed
whole, LS, CAT = model_calls.whole, model_calls.LS, model_calls.CAT

CANARY = "task-canary-8b3e"
STEPS = [
    {"title": f"Read the failing test {CANARY}", "status": "done"},
    {"title": "Fix the parser", "status": "in_progress", "notes": "in cart.py"},
    {"title": "Run the tests", "status": "todo"},
]


def _plan(steps=STEPS, **more):
    return (
        "task_tracker",
        {"note": "keep the list", "command": "plan", "task_list": steps, **more},
    )


VIEW = ("task_tracker", {"note": "read the list", "command": "view"})


# --- what a call writes -----------------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-53")
def test_a_list_is_taken_with_the_words_that_models_use():
    tasks, refusal = coding_tasks.parse(
        {
            "task_list": [
                {"title": " One\nstep ", "status": "COMPLETED", "extra": 1},
                {"content": "Two", "status": "pending", "notes": "  "},
                {"title": "Three", "status": "doing", "notes": "a\u200bb"},
                {"title": "Four"},
            ]
        }
    )
    assert refusal is None
    assert tasks == [
        {"title": "One step", "status": "done"},
        {"title": "Two", "status": "todo"},
        {"title": "Three", "status": "in_progress", "notes": "ab"},
        {"title": "Four", "status": "todo"},
    ]
    assert coding_tasks.parse({"tasks": json.dumps(STEPS)})[0] is not None
    assert coding_tasks.parse({"task_list": []}) == ([], None)
    for odd in (
        {},
        {"task_list": "no json"},
        {"task_list": {"title": "x"}},
        {"task_list": ["x"]},
        {"task_list": [{"status": "todo"}]},
        {"task_list": [{"title": "x", "status": "blocked"}]},
        {"task_list": [{"title": "x", "status": 3}]},
    ):
        assert coding_tasks.parse(odd) == (None, coding_tasks.TEXT_SHAPE), odd
    long = [{"title": "x" * 500, "status": "todo", "notes": "y" * 900}]
    ((task), *_), _refusal = coding_tasks.parse({"task_list": long})
    assert (len(task["title"]), len(task["notes"])) == (200, 500)
    many = [{"title": "x", "status": "todo"}] * (coding_tasks.MOST + 1)
    assert coding_tasks.parse({"task_list": many})[1] == coding_tasks.TEXT_TOO_MANY.format(
        most=coding_tasks.MOST
    )
    assert coding_tasks.is_plan({"command": "plan"})
    assert coding_tasks.is_plan({"task_list": []})
    assert not coding_tasks.is_plan({"command": "view", "task_list": []})
    assert coding_tasks.view_text(None) == coding_tasks.TEXT_NONE
    kept = {coding_tasks.METADATA_KEY: [{"title": "x", "status": "todo"}]}
    assert coding_tasks.stored("tool", None, kept) == kept[coding_tasks.METADATA_KEY]
    # a result that a client sent has its sender, and brings no list
    assert coding_tasks.stored("tool", "user_1", kept) is None
    assert coding_tasks.stored("assistant", None, kept) is None
    tasks = coding_tasks.parse({"task_list": STEPS})[0]
    assert coding_tasks.view_text(tasks) == (
        "Task list (1 of 3 done, 1 in progress):\n"
        f"1. [done] Read the failing test {CANARY}\n"
        "2. [in progress] Fix the parser\n"
        "   in cart.py\n"
        "3. [todo] Run the tests"
    )
    assert coding_tasks.result_text([]) == coding_tasks.TEXT_EMPTIED


# --- the engine keeps it ----------------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-53")
@pytest.mark.invariant("INV-COD-10")
def test_a_written_list_is_kept_with_the_result_and_sent_to_the_client(
    db, make, sandbox, no_pause, caplog, capsys
):
    caplog.set_level(logging.DEBUG)
    double = sandbox()
    bundle = agent._bundle(db, make)
    script = [("call", *_plan()), ("call", *LS), ("call", *VIEW), ("answer",)]
    frames, run, _engine = agent._play(db, bundle, script)

    assert agent._status(run) == "completed"
    # Core's own tool: the sandbox sees no call for it
    assert [call.tool for call in double.calls] == ["terminal"]
    written, ran, viewed = agent._tool_messages(db, bundle.thread.id)
    tasks = coding_tasks.parse({"task_list": STEPS})[0]
    assert written.meta_data[coding_tasks.METADATA_KEY] == tasks
    assert written.content == "The task list is updated: 1 of 3 done, 1 in progress."
    assert viewed.content == coding_tasks.view_text(tasks)
    assert coding_tasks.METADATA_KEY not in viewed.meta_data
    assert coding_tasks.METADATA_KEY not in ran.meta_data

    listed = [f for f in frames if f["type"] == "coding_tasks"]
    assert [f["tasks"] for f in listed] == [tasks]
    # no call and result frames of its own, and no other frame holds a task
    others = [f for f in frames if f["type"] != "coding_tasks"]
    assert CANARY not in json.dumps([f for f in others if f["type"].startswith("coding_")])

    actions = (
        db.query(Action)
        .filter(Action.run_id == run.id, Action.tool_name == "task_tracker")
        .all()
    )
    assert [a.function_args for a in actions] == [{"operation": "tasks"}] * 2
    assert [a.result["outcome"] for a in actions] == ["ok", "ok"]
    assert CANARY not in json.dumps([a.result for a in actions])
    events = agent._events(db, run.id)
    assert CANARY not in "".join(str(e.details) for e in events)
    ended = [e.details for e in events if e.event_type == v.CODING_CALL_FINISHED]
    # the platform's own check before the Run ends is beside them (INV-COD-41)
    assert [
        (d["tool_name"], d["operation"])
        for d in ended
        if d["tool_name"] != v.CODING_CHECK
    ] == [
        ("task_tracker", "tasks"),
        ("terminal", "command"),
        ("task_tracker", "tasks"),
    ]
    logged = "\n".join(record.getMessage() for record in caplog.records)
    printed = capsys.readouterr()
    assert CANARY not in logged + printed.out + printed.err


@pytest.mark.invariant("INV-COD-53")
def test_a_call_that_is_no_list_is_refused_and_keeps_the_last_one(
    db, make, sandbox, no_pause
):
    double = sandbox()
    bundle = agent._bundle(db, make)
    bad = [{"title": "x", "status": "later"}]
    script = [
        ("call", "task_tracker", {"command": "add", "task_list": STEPS}),
        ("call", *VIEW),
        ("call", *_plan()),
        ("call", *_plan(bad)),
        ("call", *VIEW),
        ("answer",),
    ]
    frames, run, _engine = agent._play(db, bundle, script)
    assert agent._status(run) == "completed" and double.calls == []
    command, none, _written, shape, viewed = agent._tool_messages(db, bundle.thread.id)
    assert command.content == coding_tasks.TEXT_COMMAND
    assert none.content == coding_tasks.TEXT_NONE
    assert shape.content == coding_tasks.TEXT_SHAPE
    tasks = coding_tasks.parse({"task_list": STEPS})[0]
    assert viewed.content == coding_tasks.view_text(tasks)
    assert coding_tasks.METADATA_KEY not in shape.meta_data
    assert [f["tasks"] for f in frames if f["type"] == "coding_tasks"] == [tasks]
    actions = (
        db.query(Action)
        .filter(Action.run_id == run.id)
        .order_by(Action.turn_index)
        .all()
    )
    assert [a.result["outcome"] for a in actions] == [
        "refused",
        "ok",
        "ok",
        "refused",
        "ok",
    ]


@pytest.mark.invariant("INV-COD-53")
@pytest.mark.invariant("INV-COD-27")
@pytest.mark.invariant("INV-COD-41")
def test_it_waits_for_no_yes_and_counts_as_no_work(db, make, sandbox, no_pause):
    double = sandbox()
    bundle = agent._bundle(db, make, mode="approve")
    frames, run, _engine = agent._play(db, bundle, [("call", *_plan()), ("answer",)])
    assert agent._status(run) == "completed"
    assert not [f for f in frames if f["type"] == "coding_approval"]
    # the platform's check comes after work alone, and a list is none
    assert double.checks == []


@pytest.mark.invariant("INV-COD-53")
def test_a_view_in_the_same_reply_reads_the_list_that_was_just_written(
    db, make, sandbox, no_pause
):
    sandbox()
    bundle = agent._bundle(db, make)
    script = [("calls", [_plan(), VIEW]), ("answer",)]
    _frames, run, _engine = agent._play(db, bundle, script)
    assert agent._status(run) == "completed"
    _written, viewed = agent._tool_messages(db, bundle.thread.id)
    assert viewed.content == coding_tasks.view_text(
        coding_tasks.parse({"task_list": STEPS})[0]
    )


@pytest.mark.invariant("INV-COD-53")
@pytest.mark.invariant("INV-COD-37")
def test_the_model_is_told_of_open_steps_that_it_did_not_update(
    db, make, managed, monkeypatch
):
    looks = [("terminal", {"command": "ls " + "x" * n}) for n in range(1, 9)]
    script = [whole(None, _plan()), *[whole(None, call) for call in looks]]
    seen = model_calls._play(db, make, monkeypatch, managed, script)
    seen.go()
    assert model_calls._run(db, seen).status == "completed"
    said = coding_tool.TASKS_STALE.format(open=2)
    told = [said in json.dumps(call["messages"]) for call in seen.calls]
    assert told == [False] * 9 + [True]
    assert said in seen.calls[-1]["messages"][-1]["content"]


@pytest.mark.invariant("INV-COD-53")
@pytest.mark.invariant("INV-COD-37")
@pytest.mark.parametrize("own", [False, True])
def test_the_model_that_writes_no_list_is_asked_for_one(
    db, make, managed, monkeypatch, own
):
    looks = [("terminal", {"command": "ls " + "x" * n}) for n in range(1, 5)]
    script = [whole(None, call) for call in looks]
    seen = model_calls._play(db, make, monkeypatch, managed, script)
    if own:  # the Assistant's own function of that name: the coding tool keeps no list
        seen.bundle.assistant.tool_configs = [
            condensing.DECLARED,
            agent._function("task_tracker"),
        ]
        db.commit()
    seen.go()
    assert model_calls._run(db, seen).status == "completed"
    asked = coding_tool.TASKS_MISSING
    told = [asked in json.dumps(call["messages"]) for call in seen.calls]
    assert told == ([False] * 5 if own else [False] * 3 + [True] * 2)
    if not own:
        assert asked in seen.calls[3]["messages"][-1]["content"]


@pytest.mark.invariant("INV-COD-53")
def test_the_list_goes_on_into_the_next_run_of_the_thread(db, make, managed, monkeypatch):
    seen = model_calls._play(db, make, monkeypatch, managed, [whole(None, _plan())])
    seen.go()
    assert model_calls._run(db, seen).status == "completed"
    monkeypatch.setattr(managed.provider, "handler", None)
    after = model_calls._play(
        db, make, monkeypatch, managed, [whole(None, VIEW)], after=seen
    )
    after.go()
    viewed = after.calls[1]["messages"][-1]
    assert viewed["role"] == "tool"
    assert viewed["content"] == coding_tasks.view_text(
        coding_tasks.parse({"task_list": STEPS})[0]
    )


# --- what stays in the context ----------------------------------------------------------------------


def _items(tasks, after=0):
    """A thread whose first exchange wrote the list, then ``after`` exchanges of the terminal."""
    items = [condensation.Item("task", "user", {"role": "user", "content": "the task"})]
    calls = [("task_tracker", {"command": "plan"}), *[("terminal", {"command": "ls"})] * after]
    for n, (name, arguments) in enumerate(calls):
        call = json.loads(condensing._call_envelope(f"c{n}", name, arguments))[0]
        items.append(
            condensation.Item(
                f"a{n}",
                "assistant",
                {"role": "assistant", "content": "", "tool_calls": [call]},
            )
        )
        items.append(
            condensation.Item(
                f"t{n}",
                "tool",
                {"role": "tool", "tool_call_id": f"c{n}", "content": f"out {n}"},
                tasks=tasks if n == 0 else None,
            )
        )
    return items


SYSTEM = {"role": "system", "content": "s"}


@pytest.mark.invariant("INV-COD-53")
@pytest.mark.invariant("INV-COD-12")
def test_what_is_hidden_of_the_conversation_leaves_the_list_behind():
    tasks = coding_tasks.parse({"task_list": STEPS})[0]
    items = _items(tasks, after=3)
    said = f"{coding_tasks.AS_IT_STOOD}\n{coding_tasks.listed(tasks)}"
    restated = {"role": "user", "content": said}

    whole_one = condensation.Conversation(items, condensation.State())
    assert restated not in whole_one.build(SYSTEM)

    cut = condensation.State(cut_id="t1", cut_event_id=1)
    shorter = condensation.Conversation(items, cut)
    context = shorter.build(SYSTEM)
    assert context[2] == restated and len([m for m in context if m == restated]) == 1
    assert shorter.size(SYSTEM) == sum(map(shorter.measure.of, context))
    assert shorter.minimal_size(SYSTEM) >= shorter.measure.of(restated)

    summary = condensation.Summary("t2", "t1", "what was done", 1)
    summed = condensation.Conversation(items, condensation.State(summaries=(summary,)))
    assert summed.build(SYSTEM)[2:4] == [
        {"role": "user", "content": "what was done"},
        restated,
    ]

    # the newest of the hidden lists is the one, and an emptied list is not said again
    rewritten = _items(tasks, after=3)
    done = [{**task, "status": "done"} for task in tasks]
    rewritten[4] = dataclasses.replace(rewritten[4], tasks=done)
    context = condensation.Conversation(rewritten, cut).build(SYSTEM)
    assert context[2]["content"].endswith(coding_tasks.listed(done))
    for after in ([], None):
        emptied = _items(tasks, after=3)
        emptied[4] = dataclasses.replace(emptied[4], tasks=after)
        context = condensation.Conversation(emptied, cut).build(SYSTEM)
        assert (coding_tasks.AS_IT_STOOD in json.dumps(context)) is (after is None)
    context = condensation.Conversation(_items(None, after=3), cut).build(SYSTEM)
    assert coding_tasks.AS_IT_STOOD not in json.dumps(context)


def _told(items, turns, now, tracked=True, **more):
    return condensation.with_platform_lines(
        items,
        turns,
        now,
        lambda step: None,
        lambda reason, step: "",
        tasks_line=functools.partial(coding_tool.tasks_line, tracked=tracked),
        **more,
    )


@pytest.mark.invariant("INV-COD-53")
@pytest.mark.invariant("INV-COD-37")
def test_a_list_that_is_not_updated_is_named_every_eight_turns():
    tasks = coding_tasks.parse({"task_list": STEPS})[0]
    items = _items(tasks, after=20)
    turns = {f"a{n}": condensation.Turn(n + 1) for n in range(21)}
    lines = [item.line for item in _told(items, turns, None) if item.role == "tool"]
    said = coding_tool.TASKS_STALE.format(open=2)
    # at the result of the eighth turn after the one that wrote it, then every eight turns
    assert [n for n, line in enumerate(lines) if line] == [8, 16]
    assert lines[8] == lines[16] == said
    # each stays where it was first said, whatever comes after
    later = [item.line for item in _told(items[:-6], turns, None) if item.role == "tool"]
    assert later == lines[: len(later)]

    done = [{**task, "status": "done"} for task in tasks]
    assert not any(item.line for item in _told(_items(done, after=20), turns, None))
    line = functools.partial(coding_tool.tasks_line, tracked=True)
    assert line(2, 0, True) is None and line(0, 8, True) is None


@pytest.mark.invariant("INV-COD-53")
@pytest.mark.invariant("INV-COD-37")
def test_a_run_that_has_written_no_list_is_asked_to_write_it():
    turns = {f"a{n}": condensation.Turn(n + 1) for n in range(21)}
    items = _items(None, after=20)
    lines = [item.line for item in _told(items, turns, None) if item.role == "tool"]
    # at the result of its third turn, then every eight turns
    assert [n for n, line in enumerate(lines) if line] == [2, 10, 18]
    assert {line for line in lines if line} == {coding_tool.TASKS_MISSING}
    # each stays where it was first said, whatever comes after
    later = [item.line for item in _told(items[:-6], turns, None) if item.role == "tool"]
    assert later == lines[: len(later)]
    # a Run that keeps no list is asked for none
    assert not any(item.line for item in _told(items, turns, None, tracked=False))
    # nor is one asked that wrote its list, however long it then leaves it
    tasks = coding_tasks.parse({"task_list": STEPS})[0]
    lines = [i.line for i in _told(_items(tasks, after=20), turns, None) if i.role == "tool"]
    assert coding_tool.TASKS_MISSING not in lines and any(lines)

    # the list of an earlier Run of the thread is not this one's: it is asked for its own
    mine = {name: turn for name, turn in turns.items() if name != "a0"}
    lines = [i.line for i in _told(_items(tasks, after=20), mine, None) if i.role == "tool"]
    assert [n for n, line in enumerate(lines) if line] == [3, 11, 19]
    assert {line for line in lines if line} == {coding_tool.TASKS_MISSING}


# --- the client shows it ----------------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-53")
@pytest.mark.invariant("INV-COD-18")
def test_the_client_shows_what_is_done_and_what_is_not():
    frame = {
        "type": "coding_tasks",
        "run_id": "run_1",
        "action_id": "act_1",
        "tasks": [*STEPS, {"title": 3}, {"title": "x", "status": "later"}],
    }
    event = SynchronousInferenceStream(None)._map_chunk_to_event(frame)
    assert isinstance(event, CodingTasksEvent)
    assert event.tasks == STEPS and str(event) == "1 of 3 tasks done"
    assert event.to_dict()["type"] == "coding_tasks"

    out = io.StringIO()
    terminal = code.Terminal(out, io.StringIO(), io.StringIO(), interactive=True)
    terminal.show(event)
    terminal.show(event)  # the same list is shown once
    assert out.getvalue() == (
        "[tasks] 1 of 3 done\n"
        f"  [x] Read the failing test {CANARY}\n"
        "  [~] Fix the parser\n"
        "  [ ] Run the tests\n"
    )
    assert code.tasks_at_end(terminal.tasks) == [
        "Tasks: 1 of 3 done. Not done:",
        "  Fix the parser",
        "  Run the tests",
    ]
    done = [{**task, "status": "done"} for task in STEPS]
    assert code.tasks_at_end(done) == ["Tasks: all 3 done."]
    assert code.tasks_at_end([]) == []
    # a title that would act on the terminal is written out
    bad = [{"title": "a\x1b[2Jb", "status": "todo"}]
    assert code.task_lines(bad)[1] == "  [ ] a\\x1b[2Jb"
