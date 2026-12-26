"""Coding agent (specs/016-coding-agent): INV-COD-54, a Run that goes in circles is stopped.

The whole Run is played as in ``test_coding_model_calls``: the real route, engine, worker, context
builder, ledger and stores, over a provider's endpoint that follows a script and a sandbox that
answers each command alike. What counts as something new is proven on the reading itself, over
threads written here; the words by which a wait is told apart come from the sandbox's own helper,
run here with a real bash (``terminal`` of ``test_coding_agent``).
"""

from __future__ import annotations

import importlib
import json

import pytest
from projectdavid_orm.projectdavid_orm.execution_ledger import ExecutionEvent
from sqlalchemy import select
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.services import coding_condensation as condensation
from src.api.entities_api.services import coding_explore, coding_progress
from src.api.entities_api.utilities import safe_errors
from test_coding_agent import helper, terminal  # noqa: F401 - used by their names

condensing = importlib.import_module("test_coding_condensation")
calls = importlib.import_module("test_coding_model_calls")
managed = condensing.managed  # the managed path switched on, over a double provider


def _sent(body) -> str:
    """The words at the end of what a call was sent."""
    return str(body["messages"][-1]["content"])


# --- the whole Run ----------------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-54")
def test_a_run_that_only_repeats_itself_is_told_and_then_stopped(
    db, make, managed, monkeypatch
):
    seen = calls._play(
        db, make, monkeypatch, managed, [calls.whole(None, calls.LS)] * 40
    )
    said = seen.go()

    stop, remind = coding_progress.STOP, coding_progress.REMIND
    # the first call brings something new, the next ``stop`` do not: no call follows them
    assert len(seen.calls) == stop + 1
    assert calls._ran(seen) == ["ls"] * (stop + 1)
    run = calls._run(db, seen)
    assert (run.status, run.error) == ("failed", safe_errors.TASK_LOOPING)
    # the model was told, each time so many more turns had brought nothing
    notes = {
        turns: coding_progress.note(turns) for turns in range(remind, stop, remind)
    }
    told = [
        (n, turns)
        for n, body in enumerate(seen.calls)
        for turns, note in notes.items()
        if note in _sent(body)
    ]
    assert told == [(turns + 1, turns) for turns in notes]
    # its owner reads why, with the call that was repeated, and the files stay
    line = coding_progress.Looping(stop, "`terminal ls`").line()
    # and that its work was not checked, without saying that its steps ran out
    unchecked = "the task was stopped before the finished work was checked."
    line += f"\n\nNot verified by the platform: {unchecked}"
    assert line in calls._words(said)
    stored = [str(m.content) for m in calls._thread(db, seen) if m.role == "assistant"]
    assert line in stored
    errors = [
        frame
        for frame in (
            json.loads(f[6:]) for f in said.split("\n") if f.startswith("data: {")
        )
        if frame.get("type") == "error"
    ]
    assert [f["content"] for f in errors] == [safe_errors.TASK_LOOPING]
    ended = db.execute(
        select(ExecutionEvent).where(ExecutionEvent.event_type == v.RUN_ENDED["failed"])
    ).scalar_one()
    assert ended.details["reason_code"] == "looping"


@pytest.mark.invariant("INV-COD-54")
def test_a_run_that_moves_on_is_never_stopped(db, make, managed, monkeypatch):
    """Editing and testing again, with a different edit each time, and reading new files: the
    Run ends when its model says so, however many calls that takes."""
    turns = []
    for n in range(1, 2 * coding_progress.STOP):
        turns.append(
            calls.whole(None, ("terminal", {"command": f"sed -i s/a{n}/b/ cart.py"}))
        )
        turns.append(calls.whole(None, ("terminal", {"command": "pytest -q"})))
    for n in range(coding_progress.STOP + 2):
        turns.append(calls.whole(None, ("terminal", {"command": f"cat part{n}.py"})))
    seen = calls._play(db, make, monkeypatch, managed, turns)
    seen.go()

    assert len(seen.calls) == len(turns) + 1
    assert calls._run(db, seen).status == "completed"
    assert not any("made only calls" in _sent(body) for body in seen.calls)


@pytest.mark.invariant("INV-COD-54", "INV-COD-41")
def test_the_sdks_reader_tells_why_a_run_was_stopped():
    """A frame of an error says why in ``content``, and a client of the SDK reads it there."""
    from projectdavid.clients.synchronous_inference_wrapper import (
        SynchronousInferenceStream,
    )

    frame = {"type": "error", "content": safe_errors.TASK_LOOPING, "run_id": "run_a"}
    event = SynchronousInferenceStream(None)._map_chunk_to_event(frame)
    assert (event.status, event.message) == ("failed", safe_errors.TASK_LOOPING)


# --- what counts as something new ---------------------------------------------------------------

LS = ("terminal", {"command": "ls"}, "cart.py\n[exit code: 0] [duration: 0.1 s]")
CAT = ("terminal", {"command": "cat cart.py"}, "def total():\n[exit code: 0]")
TEST = ("terminal", {"command": "pytest -q"}, "1 failed, 2 passed\n[exit code: 1]")
EDIT = ("terminal", {"command": "sed -i s/a/b/ cart.py"}, "[exit code: 0]")
BACK = ("terminal", {"command": "git restore cart.py"}, "[exit code: 0]")
STILL = (
    "[still running after 30 s without new output] [it goes on as background command 1]"
)
ASKS = {"command": "", "background_id": 1}
WAIT = ("terminal", ASKS, STILL)
PRINTED = ("terminal", ASKS, "collected 12 items\n" + STILL)
SLEPT = (
    "terminal",
    {"command": "sleep 30; tail -1 build.log"},
    "cc lib.c\n[exit code: 0] [duration: 30.1 s]",
)
OWNER = object()  # a message of the owner that the Run took in while it worked


def _items(turns, ids="c"):
    """A thread of the given turns, each a list of (tool, arguments, result), as it is stored."""
    items, made = [], {}
    for n, turn in enumerate(turns):
        if turn is OWNER:
            payload = {"role": "user", "content": "try the other file"}
            items.append(condensation.Item(f"u{n}", "user", payload, steering=True))
            continue
        called = [
            {
                "id": f"{ids}{n}_{k}",
                "type": "function",
                "function": {"name": tool, "arguments": json.dumps(arguments)},
            }
            for k, (tool, arguments, _result) in enumerate(turn)
        ]
        payload = {"role": "assistant", "content": "", "tool_calls": called}
        items.append(condensation.Item(f"a{n}", "assistant", payload))
        made[f"a{n}"] = condensation.Turn(n + 1)
        for call, (_tool, _arguments, result) in zip(called, turn):
            answer = {"role": "tool", "tool_call_id": call["id"], "content": result}
            items.append(condensation.Item(f"t{call['id']}", "tool", answer))
    return items, made


def _read(*turns, state=None):
    items, made = _items(turns)
    return coding_progress.read(
        condensation.Conversation(items, state or condensation.State()), made
    )


@pytest.mark.invariant("INV-COD-54")
def test_a_turn_is_something_new_only_for_a_call_or_a_result_not_seen_before():
    assert _read([LS]).turns == 0
    assert _read([LS], [LS]).turns == 1
    # a cycle of any length, whatever the model said between
    cycle = [[LS], [CAT], [TEST]]
    assert _read(*cycle * 3).turns == 6
    assert _read(*cycle * 3).call == "`terminal pytest -q`"
    # the same call with another result, and another call with the same result
    other = (LS[0], LS[1], "cart.py\nnew.py\n[exit code: 0]")
    assert _read([LS], [other]).turns == 0
    assert _read([LS], [("terminal", {"command": "ls -a"}, LS[2])]).turns == 0
    # one new call among others makes its turn new
    assert _read([LS], [LS, CAT]).turns == 0
    assert _read([LS], [CAT], [LS, CAT]).turns == 1
    assert _read([LS], [LS], [TEST]) == coding_progress.Progress()
    told = _read(*[[LS]] * 6)
    assert told.after == {"a5": coding_progress.note(5)}


@pytest.mark.invariant("INV-COD-54")
@pytest.mark.parametrize(
    "first, again",
    [
        ("2 passed in 0.12s", "2 passed in 1.50s"),
        ("ran in 3 ms\n[duration: 0.1 s]", "ran in 12 ms\n[duration: 9.4 s]"),
        ("2024-01-01 10:20:30 ready", "2024-01-02T11:00:01.5Z ready"),
        ("took 0:01:05 at 10:00:00", "took 0:02:11 at 12:30:59"),
        ("<Cart at 0x7f3a21b0c4d0>", "<Cart at 0x55d0e1f2a3b4>"),
        ("/tmp/pytest-of-u/pytest-3/x.py", "/tmp/pytest-of-u/pytest-14/x.py"),
        ("# duration_ms 41.5", "# duration_ms 7"),
        (
            "the whole output is in /s/pd-output/1.txt",
            "the whole output is in /s/pd-output/12.txt",
        ),
        ("cannot open /tmp/tmpq3x_9aZb/a.py", "cannot open /tmp/tmp.Xk29dLq0/a.py"),
    ],
)
def test_how_long_and_when_are_nothing_new(first, again):
    call = ("terminal", {"command": "npm test"})
    assert _read([(*call, first)], [(*call, again)]).turns == 1


@pytest.mark.invariant("INV-COD-54")
@pytest.mark.parametrize(
    "first, again",
    [
        ("2 passed, 1 failed", "3 passed"),
        ("line 41", "line 42"),
        ("4 items", "5 items"),
        ("2024-01-01", "2024-01-02"),
        ("version 1.2.3", "version 1.2.4"),
    ],
)
def test_any_other_difference_in_a_result_is_something_new(first, again):
    call = ("terminal", {"command": "npm test"})
    assert _read([(*call, first)], [(*call, again)]).turns == 0


@pytest.mark.invariant("INV-COD-54")
def test_a_change_of_a_file_begins_anew_once_and_not_when_it_is_made_again():
    # an edit and a test run of it are new, though the test says what it said before
    assert _read([TEST], [EDIT], [TEST]).turns == 0
    # the same edit again, with what it said before, is not
    assert _read([TEST], [EDIT], [TEST], [EDIT]).turns == 1
    assert _read([TEST], [EDIT], [TEST], [EDIT], [TEST]).turns == 2
    # an edit that is made and taken back, over and over
    around = [[EDIT], [TEST], [BACK], [TEST]]
    assert _read(*around * 4).turns == 12
    # another edit every time is always something new
    edits = [
        [
            (
                "file_editor",
                {"command": "str_replace", "path": "a", "old_str": str(n)},
                "ok",
            )
        ]
        for n in range(20)
    ]
    assert _read(*[turn for edit in edits for turn in (edit, [TEST])]).turns == 0
    # reading a file changes nothing
    view = ("file_editor", {"command": "view", "path": "cart.py"}, "def total():")
    assert _read([view], [view], [view]).turns == 2


@pytest.mark.invariant("INV-COD-54")
def test_the_owners_words_begin_the_count_again():
    assert _read([LS], [LS], [LS], OWNER, [LS]).turns == 0
    assert _read([LS], [LS], OWNER, [LS], [LS]).turns == 1


@pytest.mark.invariant("INV-COD-54")
def test_a_result_that_the_model_cannot_read_any_more_may_be_asked_for_again():
    turns = ([LS], [CAT], [LS])
    assert _read(*turns).turns == 1
    # masked: only its length is sent
    masked = condensation.State(mask_id="tc0_0")
    assert _read(*turns, state=masked).turns == 0
    # left out, as after a summary
    left_out = condensation.State(cut_id="tc0_0", cut_event_id=1)
    assert _read(*turns, state=left_out).turns == 0
    # asked again since, it is in front of the model once more
    assert _read([LS], [CAT], [LS], [LS], state=masked).turns == 1


@pytest.mark.invariant("INV-COD-54")
def test_the_platforms_own_check_and_an_earlier_runs_calls_are_not_counted():
    items, made = _items([[LS]])
    check, checked = _items([[LS]], ids=condensation.PLATFORM_CALL)
    again, repeated = _items([[LS]], ids="d")
    for n, item in enumerate(check):
        check[n] = condensation.Item(f"x{n}", item.role, item.payload)
    for n, item in enumerate(again):
        again[n] = condensation.Item(f"y{n}", item.role, item.payload)
    turns = {
        **made,
        "x0": condensation.Turn(2),
        "y0": condensation.Turn(3),
    }
    thread = condensation.Conversation(items + check + again, condensation.State())
    assert coding_progress.read(thread, turns).turns == 1  # two, were the check counted
    # the calls of a turn that is not this Run's are not this Run's to repeat
    assert coding_progress.read(thread, {"y0": condensation.Turn(1)}).turns == 0


@pytest.mark.invariant("INV-COD-54")
def test_explorers_given_the_same_task_again_are_nothing_new():
    task = {"tasks": ["find where the total is summed"]}
    first = (coding_explore.TOOL, task, "It is in cart.py.")
    again = (coding_explore.TOOL, task, "The sum is made in cart.py, line 4.")
    assert _read([first], [again]).turns == 1
    other = (coding_explore.TOOL, {"tasks": ["find the tests"]}, "tests/")
    assert _read([first], [other]).turns == 0


@pytest.mark.invariant("INV-COD-54")
def test_what_the_repository_tells_agents_between_two_answers_hides_neither():
    other = ("terminal", {"command": "cat b.py"}, "B = 2")
    items, made = _items([[CAT, other], [CAT, other]])
    guide = {"role": "user", "content": "the repository's guide"}
    items.insert(2, condensation.Item("g1", "user", guide, guide=True))
    thread = condensation.Conversation(items, condensation.State())
    assert coding_progress.read(thread, made).turns == 1
    changed = (other[0], other[1], "B = 3")
    items, made = _items([[CAT, other], [CAT, changed]])
    items.insert(5, condensation.Item("g1", "user", guide, guide=True))
    thread = condensation.Conversation(items, condensation.State())
    assert coding_progress.read(thread, made).turns == 0


@pytest.mark.invariant("INV-COD-54")
def test_calls_that_a_model_wrote_as_text_count_alike():
    call = json.dumps({"name": "terminal", "arguments": {"command": "ls"}})
    items = []
    for n in range(3):
        payload = {"role": "assistant", "content": f"I look.\n<fc>{call}</fc>"}
        items.append(condensation.Item(f"a{n}", "assistant", payload))
        answer = {"role": "tool", "content": "cart.py"}
        items.append(condensation.Item(f"t{n}", "tool", answer))
    turns = {f"a{n}": condensation.Turn(n + 1) for n in range(3)}
    thread = condensation.Conversation(items, condensation.State())
    assert coding_progress.read(thread, turns).turns == 2


@pytest.mark.invariant("INV-COD-54")
def test_waiting_is_counted_apart_and_stops_far_later():
    stop, remind = coding_progress.WAIT_STOP, coding_progress.WAIT_REMIND
    assert stop > coding_progress.STOP
    waited = _read(*[[WAIT]] * (stop - 1))
    assert (waited.turns, waited.waits, waited.stop()) == (0, stop - 1, None)
    assert list(waited.after) == [f"a{n - 1}" for n in range(remind, stop, remind)]
    assert waited.after[f"a{remind - 1}"] == coding_progress.wait_note(remind)
    hung = _read(*[[WAIT]] * stop).stop()
    assert hung.waited and hung.turns == stop
    assert "waited" in hung.line() and "call repeated" not in hung.line()
    assert "only waited" in hung.details()
    # a line that a command had not printed before is new
    assert _read(*[[WAIT]] * 5, [PRINTED], [PRINTED], [WAIT]).waits == 2
    # a look after a sleep that shows what it showed is a wait, one that shows more is not
    slept = _read(*[[SLEPT]] * 4)
    assert (slept.turns, slept.waits) == (0, 3)
    assert slept.call == "`terminal sleep 30; tail -1 build.log`"
    more = (SLEPT[0], SLEPT[1], "cc main.c\n[exit code: 0] [duration: 30.1 s]")
    assert _read([SLEPT], [SLEPT], [more]).waits == 0
    # a wait neither adds to a streak of repeated calls nor ends it
    mixed = _read([LS], [LS], [WAIT], [LS], [WAIT])
    assert (mixed.turns, mixed.waits) == (2, 2)
    # and a turn that repeats a call beside its wait is one of repeated calls
    assert _read([LS], [LS, WAIT]).turns == 1


@pytest.mark.invariant("INV-COD-54")
def test_a_wait_that_only_prints_again_what_was_printed_is_a_wait():
    loop = {"command": "while true; do echo PENDING; sleep 1; done"}
    began = ("terminal", loop, "PENDING\nPENDING\n" + STILL)

    def wait(said):
        return ("terminal", {"command": ""}, said + "\n" + STILL)

    told = _read([began], *[[wait("PENDING\nPENDING\nPENDING")]] * 4)
    assert (told.turns, told.waits) == (0, 4)
    # a chunk may begin or end within a line
    assert _read([began], [wait("DING\nPENDING\nPEND")]).waits == 1
    assert _read([began], [wait("PEND")]).waits == 1
    assert _read([began], [wait("DING")]).waits == 1
    assert _read([began], [wait("PENDING\nDING\nPENDING")]).waits == 0
    assert _read([began], [wait("PENDING\nREADY\nPENDING")]).waits == 0
    # the time in a line is not new, and the sandbox's own line is none of the command's
    clock = ("terminal", loop, "12:00:01 still waiting\n" + STILL)
    assert _read([clock], [wait("12:00:31 still waiting")]).waits == 1
    cut = "PENDING\n[... 1,204 characters omitted, all in /s/pd-output/3.txt ...]\nPENDING"
    assert _read([began], [wait(cut)]).waits == 1
    # after a change of a file the same lines say something anew
    edited = _read([began], [EDIT], [wait("PENDING")])
    assert (edited.turns, edited.waits) == (0, 0)
    # and lines that the model can no longer see are not known to it
    masked = condensation.State(mask_id="tc0_0")
    assert _read([began], [wait("PENDING")], state=masked).waits == 0


@pytest.mark.invariant("INV-COD-54")
@pytest.mark.parametrize(
    "arguments, result",
    [
        ({"command": ""}, "[no command is running]"),
        ({"command": "", "reset": True}, "[the shell was reset]"),
        ({"command": "y", "is_input": True}, STILL),
        ({"command": "npm start"}, STILL),
    ],
)
def test_only_a_call_that_sends_nothing_to_a_running_command_is_a_wait(
    arguments, result
):
    read = _read(*[[("terminal", arguments, result)]] * 3)
    assert (read.turns, read.waits) == (2, 0)


@pytest.mark.invariant("INV-COD-54")
def test_the_sandboxes_own_answers_to_a_wait_are_read_as_waiting(
    terminal, monkeypatch  # noqa: F811
):
    monkeypatch.setattr(helper, "FIRST_SECONDS", 0.1)
    terminal(f"echo building; {terminal.held}; echo built", background=True)
    terminal(background_id=1, silence=0.2)  # what it had said before this wait
    silent = [terminal(background_id=1, silence=0.2)["text"] for _ in range(3)]
    silent.append(terminal(background_id=1, timeout=1)["text"])
    turns = [[("terminal", ASKS, text)] for text in silent]
    read = _read(*turns)
    assert (read.turns, read.waits) == (0, len(silent))

    terminal("while [ ! -e go ]; do echo tick; sleep 0.1; done", background=True)
    ticking = terminal(background_id=2, timeout=1)["text"]
    assert ticking.startswith("tick\n")
    other = {"command": "", "background_id": 2}
    assert _read(*turns, [("terminal", other, ticking)]).waits == 0
    more = terminal(background_id=2, timeout=1)["text"]
    assert "tick" in more
    assert _read([("terminal", other, ticking)], [("terminal", other, more)]).waits == 1

    terminal.go()
    terminal.pause(lambda: not terminal.shell.beside[1].shell.running)
    ended = terminal(background_id=1)["text"]
    assert _read(*turns, [("terminal", ASKS, ended)]).waits == 0


@pytest.mark.invariant("INV-COD-54")
def test_the_words_beside_a_call_its_timeout_and_a_pause_make_it_no_other_call():
    def look(command, **more):
        said = "PENDING\n[exit code: 0] [duration: 0.1 s]"
        return ("terminal", {"command": command, **more}, said)

    noted = [
        [look("sh status.sh", note=f"check {n}", timeout=10 + n)] for n in range(4)
    ]
    assert _read(*noted).turns == 3
    paused = _read(
        noted[0],
        [look("sleep 10; sh status.sh")],
        [look("sleep 30s && sh status.sh")],
        [look("sh status.sh; sleep 5")],
    )
    assert (paused.turns, paused.waits) == (0, 3)
    # pauses of any length, with nothing else, are one call too
    assert _read([look("sleep 5")], [look("sleep 60")]).waits == 1
    # a nap that has not ended when its call returns is a wait for a command made before
    napping = ("terminal", {"command": "sleep 30; sh status.sh"}, STILL)
    assert _read(noted[0], [napping]).waits == 1
    assert _read([napping]).waits == 0 and _read([napping], [napping]).waits == 1
    # an edit made again under other words is no new change of a file
    again = [("terminal", {**EDIT[1], "note": f"try {n}"}, EDIT[2]) for n in (1, 2)]
    assert _read([LS], [again[0]], [LS], [again[1]], [LS]).turns == 2


@pytest.mark.invariant("INV-COD-54")
def test_a_change_of_the_task_list_counts_neither_way():
    def plan(status):
        listed = [{"title": "find it", "status": status}]
        asked = {"command": "plan", "task_list": listed}
        return ("task_tracker", asked, f"The task list is updated: {status}.")

    changed = _read([LS], [LS], [plan("todo")], [plan("in_progress")], [LS])
    assert (changed.turns, changed.waits) == (2, 0)
    assert _read([LS], [LS], [plan("todo"), LS]).turns == 2
    assert _read([LS], [plan("todo"), CAT]).turns == 0
    # the same list sent again is a call made again
    assert _read([plan("todo")], [plan("todo")], [plan("todo")]).turns == 2


@pytest.mark.invariant("INV-COD-54")
def test_the_model_is_told_after_so_many_turns_and_again():
    note, remind = coding_progress.note, coding_progress.REMIND
    assert [n for n in range(3 * remind + 1) if note(n)] == [
        remind,
        2 * remind,
        3 * remind,
    ]
    assert note(0) is None and coding_progress.wait_note(0) is None
    assert str(coding_progress.STOP) in note(remind) and str(remind) in note(remind)
    stopped = coding_progress.Looping(15, "`terminal ls`")
    assert str(stopped) == safe_errors.TASK_LOOPING == stopped.public_message
    assert "`terminal ls`" in stopped.line()
    assert "call repeated last" not in coding_progress.Looping(15, "").line()
    long = coding_progress._shown("terminal", {"command": "echo `a`\n" + "x" * 500})
    assert "`" not in long[1:-1] and "\n" not in long and len(long) < 210
