"""What holds a long coding Run to its task (spec 016): the one reading of its change before the
tests run (INV-COD-55), the size that its context is kept to, what a summary keeps (INV-COD-12,
INV-COD-13), and what its terminal and its instructions no longer lose it time over.

The sandbox says the change and which new files look like leftovers (played on projects of their
own, with the check's guest), and Core, where the operator has switched it on, has the change read
once by a call of the Run's model that has seen nothing of the Run (played here: what that call is
answered is the test's).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import time
from types import SimpleNamespace

import pytest
from projectdavid_orm import Action

from src.api.entities_api.services import (
    coding_check,
    coding_condensation,
    coding_review,
    coding_tool,
)

agent = importlib.import_module("test_coding_agent")
check = importlib.import_module("test_coding_check")
condensing = importlib.import_module("test_coding_condensation")
no_pause = agent.no_pause
sandbox = agent.sandbox
steering_queue = agent.steering_queue
project = check.project

TASK = "Make add() add its two numbers."
DIFF = "--- a/calc.py\n+++ b/calc.py\n@@ -1 +1 @@\n-    return a - b\n+    return a + b\n"


@pytest.fixture
def reader(monkeypatch):
    """The reading switched on, and its call answered by ``replies`` one after the other, then
    with PASS; an exception among them is raised."""
    from src.api.entities_api.orchestration.mixins.condensation_mixin import (
        CondensationMixin,
    )

    monkeypatch.setenv("CODING_REVIEW", "on")
    played = SimpleNamespace(asked=[], replies=[])

    async def complete(self, messages, max_tokens):
        played.asked.append(messages)
        reply = played.replies.pop(0) if played.replies else "PASS"
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(CondensationMixin, "_condensation_complete", complete)
    return played


def _plan(**facts):
    """The check's plan of work that changed code, with its change."""
    return check._found(**{"diff": DIFF, "added": [], "loose": [], **facts})


def _bundle(db, make):
    bundle = agent._bundle(db, make)
    condensing._store(db, bundle, "user", TASK)
    db.commit()
    return bundle


EDIT, DONE = check.EDIT, check.DONE
AGAIN = ("answer", "Now it does.")


def _platform_messages(db, bundle):
    """What the model's next call reads of the platform's calls in the thread."""
    engine = condensing._new_engine(bundle)
    of = SimpleNamespace(run=bundle.run, owner=bundle.owner, model=condensing.QWEN)
    condensing._prepare(engine, of)
    return [
        m["content"]
        for m in condensing._context(engine, bundle)
        if m["role"] == "user" and str(m["content"]).startswith("Note from the platform")
    ]


# --- Core: what follows for the Run ------------------------------------------------------------


@pytest.mark.invariant("INV-COD-55", "INV-COD-41")
def test_a_fault_that_the_reading_names_goes_to_the_model_before_the_run_ends(
    db, make, sandbox, no_pause, steering_queue, reader
):
    double = sandbox(check=check._checks(_plan()))
    reader.replies = ["- calc.py: sub() is not asked for and was changed."]
    bundle = _bundle(db, make)
    frames, run, engine = agent._play(db, bundle, [EDIT, DONE, EDIT, AGAIN])

    assert agent._status(run) == "completed" and len(engine.played) == 4
    # the change was read once, and looked at again after the model had answered the reading
    assert check._asked(double) == ["plan", "plan"] and len(reader.asked) == 1
    told = check._told(db, bundle)[0]
    assert told == "- calc.py: sub() is not asked for and was changed."
    (seen,) = _platform_messages(db, bundle)[:1]
    assert seen.startswith(coding_condensation.PLATFORM_READ) and told in seen
    results = [f for f in frames if f["type"] == "coding_result"]
    assert results[1]["told"] == coding_condensation.PLATFORM_READ
    # nobody else runs the tests: what it changes then, the model is asked to test itself
    assert "run the tests near it again" in coding_condensation.PLATFORM_READ
    # the client sees the platform's call, with what it is for, and no exit code
    calls = [f for f in frames if f["type"] == "coding_call"]
    assert calls[1]["note"] == coding_review.NOTE
    assert calls[1]["command"] == coding_review.COMMAND
    assert results[1].get("exit_code") is None
    assert coding_check.past(run.id).reviewed
    reading = db.query(Action).order_by(Action.triggered_at).all()[2]
    assert reading.function_args == {"operation": "check", "review": True}
    assert reading.result["check"] == {"review": True}
    # neither the change nor what was found is in a record of the Run (INV-COD-10)
    kept = json.dumps([[a.function_args, a.result] for a in db.query(Action).all()])
    kept += json.dumps([e.details for e in agent._events(db, run.id)])
    assert "calc.py" not in kept and "sub()" not in kept


@pytest.mark.invariant("INV-COD-55", "INV-COD-12")
def test_what_the_reading_was_sent_does_not_correct_the_estimate_of_the_runs_calls(
    db, make, sandbox, no_pause, steering_queue, monkeypatch
):
    """The provider counts the reading's short prompt; the next context of the Run is not taken
    to be that short."""
    from projectdavid_orm.projectdavid_orm.inference_usage import InferenceUsageAttempt
    from src.api.entities_api.orchestration.mixins.condensation_mixin import (
        CondensationMixin,
    )

    monkeypatch.setenv("CODING_REVIEW", "on")

    def counted(run, attempt, tokens):
        now = time.time_ns() // 1_000
        db.add(
            InferenceUsageAttempt(
                attempt_id=attempt,
                owner_user_id=bundle.owner.id,
                provider="openai",
                requested_model="m",
                run_id=run,
                transport_status="completed",
                authority="provider_reported",
                usage_is_final=True,
                input_tokens=tokens,
                created_at_us=now,
                finished_at_us=now + 1,
            )
        )
        db.commit()

    marked = []

    async def complete(self, messages, max_tokens):
        marked.append(self._condensation_until)
        return "PASS"

    monkeypatch.setattr(CondensationMixin, "_condensation_complete", complete)
    sandbox(check=check._checks(_plan()))
    bundle = _bundle(db, make)
    _frames, run, _engine = agent._play(db, bundle, [EDIT, DONE])
    # the reading marks itself as a call beside the Run's turns before it is made
    assert agent._status(run) == "completed" and marked[0] is not None

    engine = condensing._new_engine(bundle)
    estimate, since = 10_000, time.time_ns() // 1_000
    engine._condensation_sent = (estimate, since)
    counted(run.id, "attempt_turn", estimate + 500)
    engine._condensation_beside_turns()
    counted(run.id, "attempt_reading", 1_500)
    assert asyncio.run(engine._condensation_delta(bundle.owner.id, run.id)) == 500
    # the next context of the Run is measured from its own calls again
    of = SimpleNamespace(run=bundle.run, owner=bundle.owner, model=condensing.QWEN)
    condensing._prepare(engine, of)
    condensing._context(engine, bundle)
    assert engine._condensation_until is None


@pytest.mark.invariant("INV-COD-55")
def test_the_reading_is_sent_the_task_and_the_change_and_nothing_of_the_run(
    db, make, sandbox, no_pause, reader
):
    sandbox(
        check=check._checks(_plan(added=["pkg/new_module.py"]))
    )
    bundle = _bundle(db, make)
    condensing._store(
        db,
        bundle,
        "user",
        f"{coding_condensation.SUMMARY_PREFIX}\n\nsummary-canary-7c1",
    )
    db.commit()
    agent._play(db, bundle, [EDIT, ("answer", "Done-canary-5ab.")])

    ((system, asked),) = reader.asked
    assert system == {"role": "system", "content": coding_review.INSTRUCTION}
    assert asked["role"] == "user"
    for part in (TASK, DIFF, "New files: pkg/new_module.py"):
        assert part in asked["content"]
    for part in ("Done-canary-5ab", "sed -i", "summary-canary-7c1"):
        assert part not in asked["content"]


@pytest.mark.invariant("INV-COD-55")
def test_the_reading_reads_the_reply_that_the_owners_newest_message_answers(
    db, make, sandbox, no_pause, reader
):
    sandbox(check=check._checks(_plan()))
    bundle = _bundle(db, make)
    condensing._store(db, bundle, "assistant", "Shall I change sub() as well?")
    condensing._store(db, bundle, "user", "Yes, do.")
    db.commit()
    agent._play(db, bundle, [EDIT, DONE])

    ((_system, asked),) = reader.asked
    assert "<replied>\nShall I change sub() as well?\n</replied>" in asked["content"]


@pytest.mark.invariant("INV-COD-55", "INV-COD-41")
@pytest.mark.parametrize("protocol", ["native", "legacy"])
def test_the_model_reads_no_call_of_the_platforms_not_even_in_a_summary(
    db, make, sandbox, no_pause, reader, monkeypatch, protocol
):
    """What a summary is made from is read by the model later in place of the calls."""
    if protocol == "legacy":
        from src.api.entities_api.orchestration.workers.base_workers.deepseek_base import (
            DeepSeekBaseWorker,
        )

        engine_class = agent._engine_class
        text = {
            "TOOL_MESSAGE_FORMAT": "legacy",
            "_legacy_tool_message": staticmethod(
                DeepSeekBaseWorker._legacy_tool_message
            ),
        }
        monkeypatch.setattr(
            agent, "_engine_class", lambda: type("Text", (engine_class(),), text)
        )
    sandbox(check=check._checks(_plan()))
    reader.replies = ["- calc.py: sub() is not asked for and was changed."]
    bundle = _bundle(db, make)
    _, run, _ = agent._play(db, bundle, [EDIT, DONE, EDIT, AGAIN])
    assert agent._status(run) == "completed"

    engine = condensing._new_engine(bundle)
    of = SimpleNamespace(run=run, owner=bundle.owner, model=condensing.QWEN)
    condensing._prepare(engine, of)
    built, build = [], coding_condensation.Conversation.build
    monkeypatch.setattr(
        coding_condensation.Conversation,
        "build",
        lambda self, system: built.append(self) or build(self, system),
    )
    sent = condensing._context(engine, bundle)[1:]
    assert not [
        m
        for m in sent
        if str(m.get("tool_call_id", "")).startswith("call_platform_")
    ]
    assert "has the change read once" not in json.dumps(sent)
    summed = built[-1].transcript(built[-1].visible())
    assert "has the change read once" not in summed
    assert summed.count("Note from the platform") == 1
    # in the thread the call stands: a client shows it, and a new worker answers it
    stored = [m.tool_call_id for m in agent._tool_messages(db, bundle.thread.id)]
    assert sum(str(i).startswith("call_platform_") for i in stored) == 1


@pytest.mark.invariant("INV-COD-55")
@pytest.mark.parametrize("reply", ["PASS", "PASS.", "Looks fine to me.", RuntimeError("down")])
def test_where_the_reading_names_nothing_the_run_ends_as_without_it(
    db, make, sandbox, no_pause, reader, reply
):
    double = sandbox(check=check._checks(_plan()))
    reader.replies = [reply]
    bundle = _bundle(db, make)
    _frames, run, engine = agent._play(db, bundle, [EDIT, DONE])

    assert agent._status(run) == "completed" and len(engine.played) == 2
    assert check._asked(double) == ["plan"] and len(reader.asked) == 1
    assert check._told(db, bundle) == []  # nothing was said to the model


@pytest.mark.invariant("INV-COD-55")
def test_a_new_file_that_looks_like_a_leftover_goes_to_the_model(
    db, make, sandbox, no_pause, steering_queue, reader
):
    plan = _plan(added=["repro.py"], loose=["repro.py"])
    double = sandbox(check=check._checks(plan))
    bundle = _bundle(db, make)
    _frames, run, engine = agent._play(db, bundle, [EDIT, DONE, EDIT, AGAIN])

    assert agent._status(run) == "completed" and len(engine.played) == 4
    assert check._asked(double) == ["plan", "plan"]
    assert check._told(db, bundle)[0] == "New files that look like leftovers: repro.py"




@pytest.mark.invariant("INV-COD-55")
@pytest.mark.parametrize(
    "plan, steps",
    [
        ({"diff": ""}, None),  # nothing to read
        ({"touched": False}, None),
        ({"documents": True}, None),
        ({"own": False}, None),  # an earlier Run's work, which this one did not change
        ({}, 9),  # seven steps are left, one fewer than a reading needs
    ],
)
def test_a_change_is_read_only_where_something_can_follow_from_it(
    db, make, sandbox, no_pause, reader, plan, steps
):
    sandbox(check=check._checks(_plan(**plan)))
    bundle = _bundle(db, make)
    if steps:
        bundle.run.max_turns = steps
        db.commit()
    agent._play(db, bundle, [EDIT, DONE])
    assert reader.asked == []


@pytest.mark.invariant("INV-COD-55")
def test_a_change_is_read_while_eight_steps_are_left(db, make, sandbox, no_pause, reader):
    sandbox(check=check._checks(_plan()))
    bundle = _bundle(db, make)
    bundle.run.max_turns = 10
    db.commit()
    agent._play(db, bundle, [EDIT, DONE])
    assert len(reader.asked) == 1


@pytest.mark.invariant("INV-COD-55")
def test_a_change_that_was_read_is_not_read_again_when_the_model_says_done_again(
    db, make, sandbox, no_pause, steering_queue, reader
):
    double = sandbox(check=check._checks(_plan()))
    reader.replies = ["- calc.py: wrong.", "- calc.py: still wrong."]
    bundle = _bundle(db, make)
    _frames, run, _engine = agent._play(db, bundle, [EDIT, DONE, EDIT, DONE])
    assert agent._status(run) == "completed" and len(reader.asked) == 1
    assert check._asked(double) == ["plan", "plan"]


@pytest.mark.invariant("INV-COD-55")
def test_a_worker_that_takes_a_run_over_does_not_read_what_its_record_says_was_read(
    db, make, sandbox, no_pause, reader
):
    double = sandbox(check=check._checks(_plan()))
    bundle = _bundle(db, make)
    reading = check._stored(db, make, bundle.run, "check", {"outcome": "ok"})
    reading.function_args = {"operation": "check", "review": True}
    db.commit()
    _frames, run, _engine = agent._play(db, bundle, [EDIT, DONE])
    assert agent._status(run) == "completed" and reader.asked == []
    assert check._asked(double) == ["plan"]


@pytest.mark.invariant("INV-COD-55")
@pytest.mark.parametrize(
    "switch, readings",
    [(None, 0), ("", 0), ("off", 0), ("on", 1), (" TRUE ", 1)],
    ids=["unset", "blank", "off", "on", "true"],
)
def test_a_change_is_read_only_where_the_operator_switches_the_reading_on(
    db, make, sandbox, no_pause, reader, monkeypatch, switch, readings
):
    if switch is None:
        monkeypatch.delenv("CODING_REVIEW")
    else:
        monkeypatch.setenv("CODING_REVIEW", switch)
    # a file that looks like a leftover is named to nobody where the change is not read
    double = sandbox(check=check._checks(_plan(loose=["repro.py"])))
    bundle = _bundle(db, make)
    _frames, run, engine = agent._play(db, bundle, [EDIT, DONE, AGAIN])
    assert agent._status(run) == "completed" and len(reader.asked) == readings
    assert len(engine.played) == 2 + readings
    assert check._asked(double) == ["plan"] * (1 + readings)
    assert len(_platform_messages(db, bundle)) == readings


@pytest.mark.invariant("INV-COD-55", "INV-COD-41")
@pytest.mark.parametrize("result", [{"operation": "check", "outcome": "ok"}, None])
def test_a_reading_that_stands_in_the_record_counts_as_no_work_of_the_run(
    db, make, result
):
    bundle = agent._bundle(db, make)
    action = check._stored(db, make, bundle.run, "check", result)
    action.function_args = {"operation": "check", "review": True}
    db.commit()

    assert coding_check.past(bundle.run.id) == coding_check.Past(reviewed=True)


@pytest.mark.invariant("INV-COD-55", "PI-20")
def test_what_the_owner_writes_while_the_change_is_read_is_taken_in_behind_it(
    db, make, sandbox, no_pause, steering_queue, reader
):
    from src.api.entities_api.services import coding_steering

    sandbox(check=check._checks(_plan()))
    reader.replies = ["- calc.py: wrong."]
    bundle = _bundle(db, make)
    sent = []

    def on_frame(frame):
        if frame.get("operation") == "check" and not sent:
            sent.append(
                coding_steering.send(bundle.owner.id, bundle.run.id, "keep it short")
            )

    script = [EDIT, DONE, EDIT, DONE]
    frames, run, _ = agent._play(db, bundle, script, on_frame=on_frame)
    assert agent._status(run) == "completed"
    steered = [f["status"] for f in frames if f["type"] == "coding_steering"]
    assert steered == ["taken"]
    stored = agent._thread_messages(db, bundle.thread.id)
    said = [m.content for m in stored].index("keep it short")
    assert stored[said - 1].content == "- calc.py: wrong."


@pytest.mark.invariant("INV-COD-55", "INV-COD-48")
def test_a_session_that_is_new_when_the_platform_looks_is_told_with_the_readings_answer(
    db, make, sandbox, no_pause, steering_queue, reader
):
    """The look opens the session, and the model does not read its answer."""
    new = {"session_opened": True, "guide": {"file": "AGENTS.md", "text": "Use tox."}}
    looks = []

    def answer(arguments):
        looks.append(arguments["action"])
        yield {**agent._checked(**_plan()), **(new if len(looks) == 1 else {})}

    sandbox(check=answer)
    reader.replies = ["- calc.py: wrong."]
    bundle = _bundle(db, make)
    frames, run, _ = agent._play(db, bundle, [EDIT, DONE, EDIT, DONE])
    assert agent._status(run) == "completed" and looks == ["plan", "plan"]
    (told, _edit) = check._told(db, bundle)
    assert told == f"{coding_tool.TEXT_NEW_SESSION}\n- calc.py: wrong."
    results = [f for f in frames if f["type"] == "coding_result"]
    assert [f.get("new_session") for f in results] == [None, True, None]
    assert ["guide" in f for f in results] == [False, True, False]


# --- the reading's words -----------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-55")
@pytest.mark.parametrize(
    "reply, found",
    [
        ("PASS", []),
        ("**PASS**", []),
        ("No issues found.", []),
        ("The change is fine.", []),
        ("PASS\n- but not this", []),
        ("No issues found.\n- but not this", []),
        ("- a.py: wrong.\n- b.py: missing.", ["a.py: wrong.", "b.py: missing."]),
        ("1. a.py: wrong.\n* b.py: off.", ["a.py: wrong.", "b.py: off."]),
        ("- none\n- No faults.", []),
        ("Found:\n- a\n- b\n- c\n- d", ["a", "b", "c"]),
        # a verdict anywhere: what else the reply holds says how it was reached
        ("I checked:\n- add() handles two numbers\n- the test covers it\n\nPASS", []),
        ("- PASS: nothing is wrong.", []),
        ("1. add() is right.\n2. PASS", []),
        ("- add() is right.\nVerdict: PASS", []),
        ("- a.py: the flag is passed twice.", ["a.py: the flag is passed twice."]),
        ("- PASSWORD is written to the log.", ["PASSWORD is written to the log."]),
    ],
)
def test_the_faults_that_a_reading_names_are_read_from_its_lines(reply, found):
    assert coding_review.findings(reply) == found


@pytest.mark.invariant("INV-COD-55")
def test_what_a_reading_may_say_and_name_is_bounded():
    (long,) = coding_review.findings("- " + "x" * 5_000)
    assert len(long) == coding_review.FINDING_CHARS
    names = [f"tmp_{n}.py" for n in range(14)]
    said = coding_review.output([], names)
    assert "tmp_9.py and 4 more" in said and "tmp_10.py" not in said


@pytest.mark.invariant("INV-COD-55")
def test_the_reading_is_sent_the_reply_that_the_newest_message_answers():
    calls = [{"id": "c1", "function": {"name": "terminal", "arguments": "{}"}}]
    rows = [
        ("m1", "user", {"role": "user", "content": "the task"}),
        ("m2", "assistant", {"role": "assistant", "content": "an early reply"}),
        ("m3", "user", {"role": "user", "content": "go on"}),
        ("m4", "assistant", {"role": "assistant", "content": "Shall I also add sub()?"}),
        ("m5", "assistant", {"role": "assistant", "content": "note", "tool_calls": calls}),
        ("m6", "user", {"role": "user", "content": "yes, do that"}),
        ("m7", "assistant", {"role": "assistant", "content": "this Run's own reply"}),
    ]
    assert coding_review.replied(rows) == "Shall I also add sub()?"
    assert coding_review.replied(rows[:1]) == ""
    plan = {"diff": DIFF, "added": []}
    _system, user = coding_review.request(
        coding_review.asked(rows), plan, 90_000, coding_review.replied(rows)
    )
    assert "<replied>\nShall I also add sub()?\n</replied>" in user["content"]
    assert "early reply" not in user["content"] and "own reply" not in user["content"]
    _system, user = coding_review.request(["the task"], plan, 90_000)
    assert "<replied>" not in user["content"]


@pytest.mark.invariant("INV-COD-55")
def test_a_new_file_that_the_owner_asked_for_by_name_is_no_leftover():
    plan = {"loose": ["repro.py", "tools/scratch_notes.py"]}
    assert coding_review.leftovers(plan) == ["repro.py", "tools/scratch_notes.py"]
    told = ["Add a script repro.py that shows the fault."]
    assert coding_review.leftovers(plan, told) == ["tools/scratch_notes.py"]


@pytest.mark.invariant("INV-COD-55")
def test_the_task_that_a_reading_is_sent_keeps_its_first_and_its_newest_message():
    rows = [
        ("m1", "user", {"content": "the task: " + "a" * 5_000}),
        ("m2", "assistant", {"content": "not the owner's"}),
        ("m3", "user", {"content": [{"type": "text", "text": "older " + "b" * 9_000}]}),
        ("m4", "user", {"content": "newest wish"}),
    ]
    texts = coding_review.asked(rows)
    assert [t[:6] for t in texts] == ["the ta", "older ", "newest"]
    system, user = coding_review.request(texts, {"diff": DIFF, "added": []}, 90_000)
    assert "the task: aaa" in user["content"] and "newest wish" in user["content"]
    assert "not the owner's" not in user["content"]
    assert len(user["content"]) < coding_review.ASKED_CHARS + len(DIFF) + 500


@pytest.mark.invariant("INV-COD-55")
def test_a_change_is_cut_to_the_room_of_the_window_or_not_read():
    plan = {"diff": "+" * 30_000, "added": []}
    _system, user = coding_review.request(["task"], plan, 12_000)
    assert len(user["content"]) <= 12_000 and "left out" in user["content"]
    assert coding_review.request(["task" * 2_000], plan, 4_000) is None


# --- the sandbox's part: the change and the new files ------------------------------------------


@pytest.mark.invariant("INV-COD-55")
def test_the_plan_of_a_check_says_the_change_and_the_new_files(project):
    work = {
        "calc.py": check.FIXED,
        "pkg/made.py": "X = 1\n",
        "pkg/helper.py": "def helper():\n    return 1\n",
        "repro.py": "import calc\nprint(calc.add(1, 2))\n",
        "tests/test_add.py": check.NEW_TEST,
        "util/z.py": "Z = 3\n",
    }
    start = {**check.PROJECT, "pkg/old.py": "Y = 2\n"}
    facts = project(work=work, start=start).check(action="plan")
    assert facts["added"] == [
        "pkg/helper.py",
        "pkg/made.py",
        "repro.py",
        "tests/test_add.py",
        "util/z.py",
    ]
    # at the root of a project that keeps code in folders, or by its name
    assert facts["loose"] == ["repro.py"]
    diff = facts["diff"]
    assert "-    return a - b\n+    return a + b\n" in diff
    assert "+++ b/pkg/made.py" in diff and "--- /dev/null" in diff
    # the product's code comes first, the tests last
    assert diff.index("util/z.py") < diff.index("tests/test_add.py")


@pytest.mark.invariant("INV-COD-55")
def test_the_change_of_a_later_run_is_what_that_run_changed(project):
    work = project(work={"calc.py": check.FIXED})
    was = work.check("state")
    check._write(work.tree, {"calc.py": check.FIXED + "\n\ndef mul(a, b):\n    return 1\n"})
    facts = work.check(
        action="plan", before=was["state"], found=was["state"], held=was["held"]
    )
    # what the Run before repaired is no part of what this one is asked about
    assert "+def mul(a, b):" in facts["diff"]
    assert "-    return a - b" not in facts["diff"]


@pytest.mark.invariant("INV-COD-55")
def test_what_the_project_ignores_or_tools_write_is_not_read(project):
    start = {
        **check.PROJECT,
        ".gitignore": "*.log\n.env\nconftest.py\n*.gen.py\n",
        "__pycache__/calc.cpython-311.pyc": "\0old",
        ".coverage": "\0old",
        "run.log": "old\n",
        "old.log": "gone\n",
        ".env": "TOKEN=old\n",
        "made.gen.py": "GEN = 1\n",
    }
    work = {
        "calc.py": check.FIXED,
        "__pycache__/calc.cpython-311.pyc": "\0new",
        ".coverage": "\0new",
        "run.log": "new\n",
        "old.log": None,
        ".env": "TOKEN=new\n",
        "conftest.py": "import calc\n",
        "tests/test_add.py": check.NEW_TEST,
        "made.gen.py": "GEN = 2\n",
    }
    facts = project(work=work, start=start).check(action="plan")
    diff = facts["diff"]
    # settings of how tests run are read even where the repository ignores them
    assert "+++ b/conftest.py" in diff and "+++ b/calc.py" in diff
    assert "pyc" not in diff and ".log" not in diff and "TOKEN" not in diff
    # also where the project came with what a run of the tests writes anew
    assert ".coverage" not in diff
    # ignored code is named, so that it is not taken for undone, and nothing of it is sent
    assert "made.gen.py: changed, not shown: the repository ignores it" in diff
    assert "GEN = 2" not in diff
    assert facts["added"] == ["conftest.py", "tests/test_add.py"]


@pytest.mark.invariant("INV-COD-55")
def test_a_change_of_documents_sends_no_change(project):
    only = project(work={"README.md": "More.\n"}, name="docs").check(action="plan")
    assert only["documents"] is True and "diff" not in only


@pytest.mark.invariant("INV-COD-55")
def test_the_change_is_bounded_and_says_what_it_leaves_out(project):
    work = {f"m{n}.py": "x = 1\n" * 3_000 for n in range(8)}
    work["blob.bin"] = "a\0b"
    facts = project(work=work, start={"a.py": "", "pytest.ini": "[pytest]\n"}).check(
        action="plan"
    )
    diff = facts["diff"]
    assert len(diff) < 81_000 and "left out" in diff and "more files are left out" in diff
    assert "blob.bin: a binary file" in diff


@pytest.mark.invariant("INV-COD-55")
def test_the_reading_comes_to_what_tools_write_last(project):
    work = {"yarn.lock": "dep@1:\n", "zz.py": "Z = 1\n"}
    diff = project(work=work).check(action="plan")["diff"]
    assert diff.index("+++ b/zz.py") < diff.index("+++ b/yarn.lock")


@pytest.mark.invariant("INV-COD-55")
@pytest.mark.parametrize(
    "path, loose",
    [
        ("repro.py", True),
        ("fix_notes_repro.txt", True),
        ("debug.py", True),
        ("pkg/scratch_idea.py", True),
        ("pkg/module.py.orig", True),
        ("app.log", True),
        ("app/samples/answer.log", False),
        ("classes.dot", True),
        ("SUMMARY.md", True),
        ("IMPLEMENTATION_SUMMARY.md", True),
        ("notes.txt", True),
        ("pkg/debug.py", False),
        ("tests/test_debug.py", False),
        ("tests/tmp_path_test.py", False),
        ("tests/data/expected.out", False),
        ("tests/fixtures/app.log", False),
        ("docs/notes.md", False),
        ("MIGRATION.md", False),
        ("tsconfig.json", False),
        ("docker-compose.yml", False),
        ("Cargo.lock", False),
        ("build.rs", False),
        ("index.html", False),
        ("main.py", False),
        ("manage.py", False),
        ("README.md", False),
        ("Makefile", False),
        ("requirements-dev.txt", False),
        ("setup.py", False),
        ("conftest.py", False),
        (".gitignore", False),
        ("pkg/module.py", False),
        ("pkg/temperature.py", False),
    ],
)
def test_which_new_files_look_like_leftovers(path, loose):
    from sandbox.services.coding import check_guest

    had = {"pkg/a.py", "setup.py", "tests/test_a.py"}
    assert check_guest.is_leftover(path, had) is loose


@pytest.mark.invariant("INV-COD-55")
def test_a_project_whose_code_is_at_its_root_may_gain_files_there():
    from sandbox.services.coding import check_guest

    had = {"calc.py", "tests/test_calc.py", "README.md"}
    assert not check_guest.is_leftover("more.py", had)
    assert check_guest.is_leftover("tmp_more.py", had)
    served = {"server.go", "go.mod", "lib/store.go"}
    assert not check_guest.is_leftover("router.go", served)
    # a project that has only tests: nothing says where its code belongs
    assert not check_guest.is_leftover("more.py", {"tests/test_calc.py"})


@pytest.mark.invariant("INV-COD-55", "INV-COD-03")
def test_the_host_bounds_the_change_and_the_names_that_the_guest_sends():
    from sandbox.services.coding import check as work_check

    facts = {
        "touched": True,
        "diff": "d" * 90_000,
        "added": ["n" * 900] * 90,
        "loose": [1, "ok"],
    }
    facts["diff"] = "d" * 150_000
    clean = work_check.clean(facts)
    assert len(clean["diff"]) == 100_000
    assert len(clean["added"]) == 50 and len(clean["added"][0]) == 300
    assert clean["loose"] == ["ok"]


# --- INV-COD-12 and INV-COD-13: what a long Run's context is kept to ----------------------------

LONG = "vllm/test-org/long"
LONG_LIMITS = {LONG: {"context_window": 1_000_000, "max_completion_tokens": 2_048}}


@pytest.mark.invariant("INV-COD-12")
def test_the_working_size_is_the_budget_or_less_for_a_large_window(monkeypatch):
    monkeypatch.delenv("CODING_CONDENSE_WINDOW", raising=False)
    config = coding_condensation.settings()
    assert config.working_window == 400_000
    size = coding_condensation.working_budget
    assert size(900_000, 10_000, config) == 400_000
    assert size(27_648, 10_000, config) == 27_648
    # never less than twice what no step can leave out, and never more than the budget
    assert size(900_000, 300_000, config) == 600_000
    assert size(500_000, 300_000, config) == 500_000
    for value in ("many", "100", "99999"):
        read = coding_condensation.settings({"CODING_CONDENSE_WINDOW": value})
        assert read.working_window == 400_000
    read = coding_condensation.settings({"CODING_CONDENSE_WINDOW": "100000"})
    assert read.working_window == 100_000


@pytest.mark.invariant("INV-COD-12", "INV-COD-13")
def test_a_large_window_is_condensed_to_the_working_size_and_the_edited_files_stay(
    db, make, monkeypatch
):
    monkeypatch.setenv("MODEL_LIMITS", json.dumps(LONG_LIMITS))
    monkeypatch.setenv("CODING_CONDENSE_WINDOW", "100000")
    bundle = condensing._bundle(db, make, model=LONG)

    asked = []

    async def summariser(messages, max_tokens):
        asked.append(messages[1]["content"])
        return "The work goes on."

    condensing._store_all(db, bundle, condensing._user(TASK))
    engine = condensing._new_engine(bundle, summariser=summariser)
    condensing._prepare(engine, bundle)
    harness = condensing._open_harness(engine, bundle.run)
    sizes = []
    for turn in range(30):
        call_id = f"call_{turn:03d}"
        arguments = {
            "command": "str_replace",
            "path": f"/workspace/m{turn}.py",
            "old_str": "a",
            "new_str": "b",
        }
        envelope = condensing._call_envelope(call_id, "file_editor", arguments)
        condensing._store(db, bundle, "assistant", envelope)
        condensing._store_all(db, bundle, condensing._answer(call_id, "x\n" * 10_000))
        db.commit()
        asyncio.run(harness.turn_started(turn + 1, "in_progress"))
        context = condensing._context(engine, bundle)
        sizes.append(condensing._size(context))
    assert max(sizes) <= 100_000
    # each summary leaves room, down to the target's share of the working size
    drops = [after for before, after in zip(sizes, sizes[1:]) if after < before]
    assert drops and max(drops) <= 50_000
    (summary,) = [  # merged with the task, as every back-to-back user message is
        m["content"]
        for m in context
        if coding_condensation.SUMMARY_PREFIX in str(m.get("content"))
    ]
    named = "Files that the editor was asked to change, the newest last: "
    assert named in summary
    assert "/workspace/m0.py, /workspace/m1.py" in summary
    # the transcript does not hold the task, which stays in the context: each summary is told it
    note = coding_condensation.asked_note(TASK)
    assert asked and all(
        content.startswith(coding_condensation.TRANSCRIPT_HEADER) and content.endswith(note)
        for content in asked
    )


@pytest.mark.invariant("INV-COD-13")
def test_the_files_that_a_summary_names_are_read_from_the_editors_calls():
    def item(*calls):
        return coding_condensation.Item(
            "m",
            "assistant",
            {"role": "assistant", "content": "", "tool_calls": list(calls)},
        )

    def call(command, path, name="file_editor"):
        arguments = json.dumps({"command": command, "path": path})
        return {"id": "c", "function": {"name": name, "arguments": arguments}}

    items = [
        item(call("create", "a.py"), call("view", "seen.py")),
        item(call("insert", "b.py")),
        item(call("undo_edit", "a.py"), call("create", "c.py", name="terminal")),
    ]
    assert coding_condensation.edited_files(items) == ["b.py", "a.py"]
    many = [f"f{n}.py" for n in range(60)]
    content = coding_condensation.summary_content("Done so far.", many)
    assert "(10 earlier ones), f10.py" in content and "f9.py," not in content
    assert coding_condensation.summary_content("Done.", []).endswith("Done.")
    # long names: the newest that fit, however many there are
    long = [f"{n}/" + "d" * 290 for n in range(50)]
    line = coding_condensation.edited_line(long)
    assert len(line) < coding_condensation.EDITED_CHARS + 200
    assert line.endswith(long[-1]) and "(44 earlier ones), 44/" in line


@pytest.mark.invariant("INV-COD-13")
def test_what_a_summary_is_told_that_was_asked_is_bounded():
    text = "a" * 20_000 + "z" * 20_000
    items = [coding_condensation.Item("m", "user", {"role": "user", "content": text})]
    asked = coding_condensation.Conversation(items, coding_condensation.State()).asked()
    assert len(asked) < coding_condensation.ASKED_CHARS + 20
    assert asked.startswith("aaa") and asked.endswith("zzz")


@pytest.mark.invariant("INV-COD-13")
def test_a_summary_is_asked_for_what_a_long_task_needs():
    for part in (
        "each requirement, marked done or open",
        "functions and classes",
        "failing tests",
        "did not work",
        "next step",
    ):
        assert part in coding_condensation.SUMMARY_INSTRUCTION, part


# --- the terminal and the instructions ----------------------------------------------------------


@pytest.mark.invariant("INV-COD-06")
def test_the_padding_of_pytests_progress_lines_is_not_sent():
    from sandbox.services.coding import helper

    line = b"tests/test_a.py ....F.." + b" " * 150 + b"[ 42%]\r\n"
    verbose = b"tests/test_a.py::test_b PASSED" + b" " * 40 + b"\x1b[32m[100%]\x1b[0m\r\n"
    # Only the blanks before a share that ends its line: not in a line of a file that was printed.
    other = b'\ttab   [7%] x    [no] y\r\nshare = "   [ 50%]"\r\n'
    shown = helper.Cleaner().feed(line + verbose + other, final=True)
    assert shown == (
        "tests/test_a.py ....F.. [ 42%]\n"
        "tests/test_a.py::test_b PASSED [100%]\n"
        '\ttab   [7%] x    [no] y\nshare = "   [ 50%]"\n'
    )
    # The terminal is read in pieces: the blanks and the share may come apart.
    cleaner = helper.Cleaner()
    parts = [b"a.py ....", b" " * 60, b" " * 20 + b"[ 4", b"2%]\r", b"\n$ ", b"x [", b"a]\r\n"]
    read = [cleaner.feed(part) for part in parts] + [cleaner.feed(b"", final=True)]
    assert "".join(read) == "a.py .... [ 42%]\n$ x [a]\n"
    # a long run of blanks is read once, not once from each of its blanks
    began = time.perf_counter()
    assert helper.Cleaner().feed(b" " * 30_000 + b"x", final=True).endswith(" x")
    assert time.perf_counter() - began < 2


@pytest.mark.invariant("INV-COD-38")
def test_the_model_is_told_to_tidy_up_before_it_says_that_it_is_done():
    for mode in ("build", "approve"):
        block = coding_tool.instructions({"mode": mode, "environment": "standard"})
        for part in ("delete scratch files", "linter", "formatter only on files that"):
            assert part in block
    assert "scratch" not in coding_tool.instructions(
        {"mode": "plan", "environment": "standard"}
    )
