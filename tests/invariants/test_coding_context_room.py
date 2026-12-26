"""Coding agent context where room is scarce (specs/016-coding-agent): INV-COD-12 and INV-COD-13.

A context has to fit whatever the thread holds, and what it costs to make it fit has to stay in
proportion (``specs/016-coding-agent/contracts/context-condensation.md``, sections 2 to 6 and 9).

* The results of one reply can be more than the model can be sent at once (GAP-124). What a call is
  sent of one tool exchange has a limit: its longest results are shown shorter, with a line that
  says what is missing, and read the same in every later call. The thread keeps all of them.
* What an earlier Run left never ends the next one: the end of the thread that always stays begins
  with the Run's own request until the Run has an exchange of its own.
* A summary is paid for when as much has come as the last one made room for, however much of the
  context the task takes (GAP-126). Until then room is made without a call, and nothing that was
  left out is missing in the next summary.
* A summary that was paid for and is of no use counts as a reply of no use: whoever pays for the Run
  pays for one further call in a row, of either sort, and room is made without a call instead.

The proofs act through production code, like those of ``test_coding_condensation.py`` and
``test_coding_model_calls.py``, whose doubles they use: the whole way of a managed model's Run, over
a scripted provider and sandbox; the engine's real context builder for a deployment's own model; and
the rules by themselves.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import re

import pytest
from projectdavid_orm import Message
from sqlalchemy import select

from src.api.entities_api.clients.call_faults import BrokenAnswer
from src.api.entities_api.harness import vocabulary
from src.api.entities_api.services import coding_condensation as condensation
from src.api.entities_api.services import coding_outside
from src.api.entities_api.utilities import safe_errors

agent = importlib.import_module("test_coding_agent")
condensing = importlib.import_module("test_coding_condensation")
model_calls = importlib.import_module("test_coding_model_calls")
reply_ends = importlib.import_module("test_coding_reply_ends")
managed = condensing.managed  # the managed path switched on, over a double provider

#: A deployment's own model that nobody gave a window: 32,768 tokens, 4,096 of them for its reply.
UNKNOWN = "vllm/test-org/unknown"
UNKNOWN_BUDGET = 32_768 - 4_096 - 1_024
LATIN = "x" * 39 + "\n"
CYRILLIC = "ж" * 39 + "\n"
SYSTEM = {"role": "system", "content": "You are a coding agent."}
#: What stands in place of the middle of a result.
MISSING = re.compile(r"\n\[\.\.\. ([\d,]+) characters omitted(;[^\]]*?)? \.\.\.\]\n")
ASK = "; ask for less at once to see them"


def _several(*calls):
    """A provider's answer with all of these calls in one reply."""

    def answer(body):
        made = [
            {
                "index": at,
                "id": f"call_{len(body['messages'])}_{at}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
            for at, (name, arguments) in enumerate(calls)
        ]
        return model_calls._answer(
            [
                model_calls._delta({"role": "assistant", "content": ""}),
                model_calls._delta({"tool_calls": made}),
                model_calls._delta({}, "tool_calls"),
                model_calls._usage(body),
            ]
        )

    return answer


def _views(count):
    return [
        ("file_editor", {"command": "view", "path": f"/workspace/f{at}.txt"})
        for at in range(count)
    ]


def _results(context):
    return [message["content"] for message in context if message["role"] == "tool"]


def _kept(shown):
    """The start and the end of a result that is shown shorter, and how many characters its line
    says are missing between them, and where they are."""
    line = MISSING.search(shown)
    assert line is not None, shown[:200]
    missing = int(line[1].replace(",", ""))
    return shown[: line.start()], shown[line.end() :], missing, line[2]


# --- INV-COD-12: the results of one reply ----------------------------------------------------------


@pytest.mark.invariant("INV-COD-12", "INV-COD-37")
@pytest.mark.parametrize(
    "count, line", [(4, LATIN), (1, CYRILLIC)], ids=["four_long", "one_of_other_letters"]
)
def test_a_reply_with_more_results_than_the_model_can_be_sent_ends_neither_run_nor_thread(
    db, make, managed, monkeypatch, count, line
):
    """GAP-124, the whole way of a managed vision model: pin the bound to 131,072 bytes here so
    four files of 30,000 characters, or one whose letters count as six bytes each, pass that.
    Core's own transport, which refuses a longer request, is the judge.
    """
    from src.api.entities_api.clients import managed_vision as mv

    monkeypatch.setattr(mv, "MAX_ESTIMATED_INPUT_TOKENS", 131_072)
    monkeypatch.setattr(
        condensation,
        "VISION",
        condensation.Measure(
            condensation.vision_estimate,
            131_072 // condensation.CHARS_PER_TOKEN - condensation.MIN_MARGIN,
        ),
    )
    text = (line * 750).strip()
    script = [
        _several(*_views(count)),
        model_calls.whole(model_calls.FOUND, model_calls.LS),
        model_calls.whole(None, model_calls.LS),
    ]
    seen = model_calls._play(db, make, monkeypatch, managed, script, family="kimi")

    def answer(tool, arguments):
        yield agent._result(text if tool == "file_editor" else "a.py\n[exit code: 0]")

    seen.sandbox.answer = answer
    said = seen.go()

    assert model_calls._run(db, seen).status == "completed", said
    assert len(seen.calls) == 4
    # the model reads the start and the end of each, and is told what is missing
    first = _results(seen.calls[1]["messages"])
    assert len(first) == count
    for shown in first:
        start, end, missing, where = _kept(shown)
        assert text.startswith(start) and text.endswith(end) and where == ASK
        assert len(start) + missing + len(end) == len(text)
    # together they take what one exchange may, half of the budget, and hardly less
    budget = condensation.VISION.most
    exchange = [m for m in seen.calls[1]["messages"] if m["role"] in ("assistant", "tool")]
    taken = sum(condensation.vision_estimate(message) for message in exchange)
    assert 0.49 * budget < taken <= 0.5 * budget
    # each later call begins with all that the call before it was sent, them among it
    for earlier, later in zip(seen.calls[1:], seen.calls[2:]):
        sent = earlier["messages"]
        assert later["messages"][: len(sent)] == sent
    # the thread keeps all of them
    stored = [m.content for m in model_calls._thread(db, seen) if m.role == "tool"]
    assert stored[:count] == [text] * count

    # and the owner's next message is answered, by a Run that reads the same
    again = model_calls._play(
        db, make, monkeypatch, managed, [], family="kimi", after=seen
    )
    said = again.go()
    assert model_calls._run(db, again).status == "completed", said
    assert _results(again.calls[0]["messages"])[:count] == first


def _store_reply(db, bundle, results, *, name="terminal", arguments=None):
    """One reply's calls and their results, stored as the engine stores them."""
    calls = [
        {
            "id": f"call_{next(condensing._COUNTER)}",
            "type": "function",
            "function": {
                "name": name,
                "arguments": json.dumps(arguments or {"command": f"cat {at}.log"}),
            },
        }
        for at in range(len(results))
    ]
    condensing._store(db, bundle, "assistant", json.dumps(calls))
    for call, text in zip(calls, results):
        condensing._store(db, bundle, "tool", text, tool_call_id=call["id"])
    db.commit()


def _engine(
    db, bundle, monkeypatch, asked=None, summary="The files were read.", counted=0
):
    """A worker of the Run, with a stand-in for the model that writes a summary, and for the
    provider, which counts ``counted`` tokens more than the estimate."""
    monkeypatch.delenv("MODEL_LIMITS", raising=False)
    condensing._two_tools_alone(monkeypatch)

    async def summariser(messages, max_tokens):
        if asked is not None:
            asked.append(messages[1]["content"].split(condensation.ASKED_NOTE)[0])
        return summary

    async def beyond(owner, run_id):
        return counted

    engine = condensing._new_engine(bundle, summariser=summariser)
    engine._condensation_delta = beyond
    condensing._prepare(engine, bundle)
    condensing._open_harness(engine, bundle.run)
    return engine


def _next_run(db, make, engine, bundle, text):
    """The Run ends, and the owner asks for more on the same thread."""
    condensing._end_run(engine, bundle)
    bundle.run = make.run(
        bundle.owner, bundle.thread, bundle.assistant, agent_mode="autonomous"
    )
    bundle.run.tools = [condensing.DECLARED]
    condensing._store(db, bundle, "user", text)
    db.commit()


@pytest.mark.invariant("INV-COD-12", "INV-COD-37")
def test_what_was_made_shorter_reads_the_same_until_the_context_is_condensed(
    db, make, monkeypatch
):
    """A deployment's own model of the default window, whose budget four results of 30,000
    characters pass as well. What one exchange may take does not follow how full the context is,
    and any worker that takes the Run over makes the same of it; masking then counts what the
    thread holds, not what was shown."""
    bundle = condensing._bundle(db, make, model=UNKNOWN)
    condensing._store(db, bundle, "user", condensing.TASK)
    text = (LATIN * 750).strip()
    _store_reply(db, bundle, [text] * 4)
    engine = _engine(db, bundle, monkeypatch)

    contexts = [condensing._context(engine, bundle)]
    assert condensing._size(contexts[0]) <= 0.8 * UNKNOWN_BUDGET
    shown = _results(contexts[0])
    assert all(_kept(result)[2] > 10_000 for result in shown)
    masked = condensation.MASK_OUTPUT.format(tool="terminal", chars=len(text))
    other = condensing._new_engine(bundle)  # a worker that takes the Run over
    condensing._prepare(other, bundle)
    assert condensing._context(other, bundle)[1:] == contexts[0][1:]
    for turn in range(40):
        _store_reply(db, bundle, [f"step {turn}\n" * 100])
        contexts.append(condensing._context(engine, bundle))
        if condensing._events(db, bundle.thread.id):
            break
        assert contexts[-1][1 : len(contexts[-2])] == contexts[-2][1:]
    assert len(contexts) > 5
    assert _results(contexts[-1])[:4] == [masked] * 4


# --- the rule by itself ------------------------------------------------------------------------------


def _items(*results, calls=None, lines=None):
    """A task, and one reply with these results."""
    calls = calls or [("terminal", {"command": f"cat {at}.log"}) for at in range(len(results))]
    made = [
        {"id": f"c{at}", "function": {"name": name, "arguments": json.dumps(arguments)}}
        for at, (name, arguments) in enumerate(calls)
    ]
    return [
        condensation.Item("t", "user", {"role": "user", "content": condensing.TASK}),
        condensation.Item(
            "a", "assistant", {"role": "assistant", "content": "", "tool_calls": made}
        ),
        *(
            condensation.Item(
                f"r{at}",
                "tool",
                {"role": "tool", "content": text, "tool_call_id": f"c{at}"},
                line=(lines or {}).get(at),
            )
            for at, text in enumerate(results)
        ),
    ]


def _sent(items, budget, measure=condensation.BY_WINDOW, system=SYSTEM):
    """The messages of the exchange as a call is sent them, and what they take."""
    conversation = condensation.Conversation(items, condensation.State(), measure)
    context = conversation.within(system, budget).build(system)
    exchange = context[2:]
    return exchange, sum(measure.of(message) for message in exchange)


FACTS = "[exit code: 1] [working directory: /workspace] [duration: 2.0 s]"
KEPT = "; the whole output is in /tmp/pd-output/7.txt"


@pytest.mark.invariant("INV-COD-12", "INV-COD-45")
@pytest.mark.parametrize("measure", [condensation.BY_WINDOW, condensation.VISION])
@pytest.mark.parametrize("line", [LATIN, CYRILLIC], ids=["latin", "cyrillic"])
def test_the_longest_results_give_way_first_and_say_what_is_missing_and_where(measure, line):
    """The short ones stay whole, and the long ones share evenly what these leave. The end says how
    a command went, and what the session left out of its answer before counts as missing too."""
    short, middling = "2 passed\n" + FACTS, line * 25
    long = line * 700 + FACTS
    cut = f"{line * 375}\n[... 123,456 characters omitted{KEPT} ...]\n{line * 375}{FACTS}"
    steps = "[steps left: 3 of 20, this reply included]"
    items = _items(short, long, middling, cut, lines={3: steps})
    before = [dict(item.payload) for item in items]

    exchange, taken = _sent(items, 20_000, measure)

    assert taken <= 10_000 and taken > 9_990  # half of the budget, and no less than it holds
    got = _results(exchange)
    assert got[0] == short and got[2] == middling
    start, end, missing, where = _kept(got[1])
    assert long.startswith(start) and long.endswith(end) and end.endswith(FACTS)
    assert len(start) + missing + len(end) == len(long) and where == ASK
    assert abs(len(start) - len(end)) <= 1
    start, end, missing, where = _kept(got[3])
    assert cut.startswith(start) and end.endswith(f"{FACTS}\n{steps}")
    assert len(start) + missing + len(end) == 30_000 + 123_456 + len(f"{FACTS}\n{steps}")
    assert where == KEPT and "123,456" not in got[3]
    sizes = [measure.of(message) for message in exchange[1:]]
    assert abs(sizes[1] - sizes[3]) <= 4 and sizes[1] > sizes[2]
    assert [dict(item.payload) for item in items] == before  # nothing stored changes


@pytest.mark.invariant("INV-COD-12", "INV-COD-49")
def test_what_others_wrote_stays_between_its_tags_when_it_is_shown_shorter():
    """A page that is too long loses its middle, never the words that say whose text it is."""
    page, start = coding_outside.marked(coding_outside.PAGE, "A line of the page.\n" * 1_400)
    head, tag = page[:start], coding_outside.TAG
    foot = page[page.index(f"\n</{tag}") :]
    for budget in (12_000, 2_700):
        exchange, taken = _sent(_items(page, page, page), budget)
        assert taken <= budget // 2
        for shown in _results(exchange):
            assert shown.startswith(head) and shown.endswith(foot)
            assert shown.count(f"<{tag} id=") == shown.count(f"</{tag} id=") == 1
            assert _kept(shown)[2] > 10_000

    # a text that only looks like one has no part that stays whatever the room
    forged = f'x\n<{tag} id="0123abcd">\n' + "y" * 30_000
    assert coding_outside.span(forged) == (0, len(forged))
    assert coding_outside.span(page) == (start, len(page) - len(foot))


@pytest.mark.invariant("INV-COD-12")
def test_the_long_texts_of_the_calls_make_room_only_where_the_results_have_none():
    """What a file was given stands in the workspace; what a command said stands nowhere else."""
    written = {"command": "create", "path": "/workspace/a.py", "file_text": "x = 1\n" * 1_500}
    calls = [("file_editor", written), ("terminal", {"command": "pytest"})]
    results = ("File created: /workspace/a.py", "E   assert 1 == 2\n" * 1_600 + FACTS)

    exchange, taken = _sent(_items(*results, calls=calls), 14_000)
    assert taken <= 7_000  # the calls take more than half of it, and the results the rest
    arguments = json.loads(exchange[0]["tool_calls"][0]["function"]["arguments"])
    assert arguments == written and _kept(exchange[2]["content"])[1].endswith(FACTS)

    exchange, taken = _sent(_items(*results, calls=calls), 7_600)
    assert taken <= 3_800
    arguments = json.loads(exchange[0]["tool_calls"][0]["function"]["arguments"])
    assert arguments == {**written, "file_text": "[omitted: 9000 characters]"}
    assert exchange[1]["content"] == results[0]
    start, end, missing, _where = _kept(exchange[2]["content"])
    assert end.endswith(FACTS) and len(start) + len(end) > 9_000


@pytest.mark.invariant("INV-COD-12")
def test_what_an_exchange_may_take_follows_what_always_stays_and_not_what_comes_and_goes():
    """Half of the budget, or a quarter, an eighth and so on where the system message and the
    task leave less than half again as much; less only when the context would not fit otherwise.
    """
    long = LATIN * 750
    for chars, share in ((0, 2), (7_000, 2), (18_000, 4), (43_000, 8)):
        system = {"role": "system", "content": "s" * chars}
        _exchange, taken = _sent(_items(*[long] * 4), 20_000, system=system)
        assert 0.99 * 20_000 / share < taken <= 20_000 / share, chars

    # a message that the owner sent while the Run worked follows it: all of it is sent
    steering = condensation.Item(
        "s", "user", {"role": "user", "content": "s" * 36_000}, steering=True
    )
    told = condensation.Conversation(
        [*_items(*[long] * 4), steering], condensation.State()
    )
    # what the provider counted less than the estimate makes no room of its own
    for conversation in (told.within(SYSTEM, 20_000), told.within(SYSTEM, 20_000, -9_000)):
        assert 4_900 < conversation.unit_size(conversation.units[1], False) <= 5_000
        assert conversation.minimal_size(SYSTEM) <= 20_000
        over = conversation.over(condensation.State(mask_id="t"))
        assert over.build(SYSTEM) == conversation.build(SYSTEM)
    # so is the summary that stands for what came before
    summary = condensation.Summary("s", "t", "s" * 44_000, 1)
    items = _items(*[long] * 4)
    items.append(
        condensation.Item("s", "user", {"role": "user", "content": summary.content})
    )
    summarised = condensation.Conversation(items, condensation.State((summary,)))
    summarised = summarised.within(SYSTEM, 20_000)
    assert 4_900 < summarised.unit_size(summarised.units[1], False) <= 5_000
    assert summarised.size(SYSTEM) <= 20_000
    # and what the provider counted beyond the estimate has its room too
    plain = condensation.Conversation(_items(*[long] * 4), condensation.State())
    counted = plain.within(SYSTEM, 20_000, 12_000)
    assert 4_900 < counted.unit_size(counted.units[1], False) <= 5_000
    assert plain.within(SYSTEM, 20_000, -12_000).most == 10_000
    # with next to nothing of its results a model cannot work: then the context does not fit
    system = {"role": "system", "content": "s" * 57_000}
    assert plain.within(system, 20_000).most >= condensation.LEAST_EXCHANGE
    assert plain.within(system, 20_000).minimal_size(system) > 20_000
    # an exchange that fits is sent as it is stored, whatever it is measured with
    small = _items("ok\n" * 1_000, FACTS)
    assert _sent(small, 20_000)[0] == [item.payload for item in small[1:]]


# --- INV-COD-12: what an earlier Run left -----------------------------------------------------------


@pytest.mark.invariant("INV-COD-12", "INV-COD-13")
def test_a_call_that_no_context_can_hold_ends_its_own_run_and_not_the_thread(
    db, make, monkeypatch
):
    """A command with a text of 120,000 characters in it: nothing of a command may be missing, so
    this Run cannot go on. The next one can: the exchange is history then, and is left out."""
    bundle = condensing._bundle(db, make, model=UNKNOWN)
    condensing._store(db, bundle, "user", condensing.TASK)
    script = {"command": "cat > a.sql <<'E'\n" + "insert into t values (1);\n" * 4_600 + "E"}
    _store_reply(db, bundle, [FACTS], arguments=script)
    engine = _engine(db, bundle, monkeypatch)
    with pytest.raises(safe_errors.SafeError, match=safe_errors.CONTEXT_EXHAUSTED):
        condensing._context(engine, bundle)

    _next_run(db, make, engine, bundle, condensing.REQUEST)
    context = condensing._context(_engine(db, bundle, monkeypatch), bundle)
    assert condensing._size(context) <= UNKNOWN_BUDGET
    users = [m["content"] for m in context if m["role"] == "user"]
    assert users[0].startswith(condensing.TASK) and users[-1].endswith(condensing.REQUEST)
    assert not any(message.get("tool_calls") for message in context)


@pytest.mark.invariant("INV-COD-12", "INV-COD-13")
def test_a_long_talk_after_the_last_exchange_does_not_end_the_thread(db, make, monkeypatch):
    """Questions and answers without a tool: all that came after the thread's newest exchange
    counted as its end, which always stays, and one day no Run could begin any more."""
    bundle = condensing._bundle(db, make, model=UNKNOWN)
    condensing._store(db, bundle, "user", condensing.TASK)
    _store_reply(db, bundle, [FACTS])
    for at in range(40):
        condensing._store(db, bundle, "assistant", f"Answer {at}. " + "It is so. " * 200)
        condensing._store(db, bundle, "user", f"Question {at}? " + "Tell me why. " * 40)
    db.commit()
    asked: list = []
    context = condensing._context(_engine(db, bundle, monkeypatch, asked), bundle)

    assert condensing._size(context) <= 0.8 * UNKNOWN_BUDGET
    assert context[-1]["content"].startswith("Question 39?")
    assert len(asked) == 1 and "Answer 20." in asked[0]
    assert context[1]["content"].startswith(condensing.TASK)


# --- INV-COD-13: the call that writes a summary ------------------------------------------------------


@pytest.mark.invariant("INV-COD-13")
def test_no_summary_is_paid_for_a_context_that_cannot_fit_with_it_either(
    db, make, monkeypatch
):
    """The provider counted far more than the estimate: what always stays does not fit then, and no
    step can help. The Run ends before any call, the one for a summary among them."""
    bundle = condensing._bundle(db, make, model=UNKNOWN)
    condensing._store(db, bundle, "user", condensing.TASK)
    for _step in range(20):
        _store_reply(db, bundle, ["ok\n" * 1_000])
    asked: list = []
    engine = _engine(db, bundle, monkeypatch, asked, counted=UNKNOWN_BUDGET - 1_000)
    with pytest.raises(safe_errors.SafeError, match=safe_errors.CONTEXT_EXHAUSTED):
        condensing._context(engine, bundle)
    assert asked == [] and condensing._events(db, bundle.thread.id) == []


@pytest.mark.invariant("INV-COD-13")
def test_a_summary_is_written_from_what_the_calls_were_sent():
    """The results as they were shown: all of them could be longer than the call for a summary
    may be, and its transcript would lose its beginning, the earlier summary first."""
    long = LATIN * 750
    items = [*_items(*[long] * 4), *_items(FACTS)[1:]]
    items = [
        condensation.Item(f"{at}", item.role, item.payload)
        for at, item in enumerate(items)
    ]
    conversation = condensation.Conversation(items, condensation.State())
    middle, _tail, _boundary = conversation.split(0)
    assert len(conversation.transcript(middle)) > 120_000
    within = conversation.within(SYSTEM, 20_000)
    transcript = within.transcript(within.split(0)[0])
    assert len(transcript) < 31_000 and len(MISSING.findall(transcript)) == 4


# --- INV-COD-13: what the summaries of a Run cost ----------------------------------------------------

#: What a test run prints that masking can take out of the context: 4,500 characters.
OUTPUT = ("y" * 59 + "\n") * 75
FINAL = "Done."


def _long_script(step):
    """A command that masking leaves whole: its text is all in the call."""
    lines = [f"printf 'row {step} {at}' >> /w/data{step}.txt" for at in range(110)]
    return {"command": "\n".join(lines)}


def _marks(calls):
    return "".join("S" if model_calls._is_summary(call) else "." for call in calls)


@pytest.mark.invariant("INV-COD-13", "INV-COD-37")
def test_a_long_task_text_does_not_buy_a_summary_at_every_step(
    db, make, managed, monkeypatch
):
    """GAP-126, the whole way of a managed vision model: pin the bound to 131,072 bytes here so
    a task of 60,000 characters takes half of its budget and exercises the condensation cadence."""
    from src.api.entities_api.clients import managed_vision as mv

    monkeypatch.setattr(mv, "MAX_ESTIMATED_INPUT_TOKENS", 131_072)
    monkeypatch.setattr(
        condensation,
        "VISION",
        condensation.Measure(
            condensation.vision_estimate,
            131_072 // condensation.CHARS_PER_TOKEN - condensation.MIN_MARGIN,
        ),
    )
    task = "A line of the failing build, which the agent is to repair.\n" * 1_000
    monkeypatch.setattr(model_calls, "TASK", task)

    def answer(body):
        if model_calls._is_summary(body):
            return model_calls.whole(model_calls.SUMMED)(body)
        step = _marks(seen.calls).count(".")
        command = ("terminal", {"command": f"pytest tests/t{step}.py"})
        return (
            model_calls.whole(FINAL if step > 24 else None, None if step > 24 else command)
        )(body)

    seen = model_calls._play(
        db, make, monkeypatch, managed, [answer] * 80, family="kimi", steps=30
    )

    def ran(tool, arguments):
        yield agent._result(OUTPUT * 2 + "[exit code: 0]")

    seen.sandbox.answer = ran
    said = seen.go()

    assert model_calls._run(db, seen).status == "completed", said
    marks = _marks(seen.calls)
    assert re.fullmatch(r"\.{4}(S\.{5}){4}S\.", marks), marks
    # as much came between two of them as a summary makes room for
    growth = 0.3 * condensation.VISION.most
    each = condensation.vision_estimate({"role": "tool", "content": OUTPUT * 2})
    assert 5 * each > growth
    # every request is one that Core sends, and begins with the one before it but behind a summary
    assert max(model_calls._sent_bytes(call) for call in seen.calls) <= 131_072
    for at in range(1, len(seen.calls) - 1):
        if "S" not in marks[at - 1 : at + 1]:
            sent = seen.calls[at - 1]["messages"]
            assert seen.calls[at]["messages"][: len(sent)] == sent
    assert managed.billing.count("settle") == len(seen.calls)


def _worked(
    db, make, monkeypatch, chars, steps, *, script=False, counted=0, summary="All was read."
):
    """Steps of a Run whose task has that many characters, as a worker of the default window makes
    their contexts. Returns what was done for each, the contexts and what the summary's calls got.
    ``script``: long commands, not long outputs. ``counted``: what the provider counts beyond the
    estimate."""
    bundle = condensing._bundle(db, make, model=UNKNOWN)
    condensing._store(db, bundle, "user", ("Make the tests pass. " * 4_000)[:chars])
    asked: list = []
    engine = _engine(db, bundle, monkeypatch, asked, summary, counted)
    done, contexts = [], []
    for step in range(steps):
        if script:
            _store_reply(db, bundle, ["ok"], arguments=_long_script(step))
        else:
            _store_reply(db, bundle, [f"step {step}\n{OUTPUT}"])
        contexts.append(condensing._context(engine, bundle))
        done.append("+".join(engine._condensation_outcome.steps))
        engine._lost_replies = 0  # as after each reply of use
    return done, contexts, asked


@pytest.mark.invariant("INV-COD-12", "INV-COD-13")
@pytest.mark.parametrize(
    "chars, counted, summary, masks",
    [
        # the end that stays beside a summary leaves room for all that comes before the next one,
        (45_000, 0, "All was read.", False),
        # with what the provider counts beyond the estimate, and with a summary that is as long as
        # its call can write
        (26_000, 5_000, "All was read.", False),
        (31_000, 0, "All was read. " * 860, False),
        # and where the task takes that room, old results are masked
        (55_000, 0, "All was read.", True),
        (45_000, 7_000, "All was read.", True),
        (62_000, 0, "All was read.", True),
        # (some 50 tokens short of where the masked context stops fitting: what the ids and the
        # date take of it differs by a few tokens from run to run)
        (67_620, 0, "All was read.", True),
    ],
)
def test_room_is_made_without_a_call_until_the_next_summary_is_due(
    db, make, monkeypatch, chars, counted, summary, masks
):
    """The task and the system message take from 42 to 93 percent of the budget. Before as much has
    come as a summary makes room for, old outputs are masked, those of the last ten steps too, and
    every step is a context that fits and that shows the newest exchange whole."""
    done, contexts, asked = _worked(
        db, make, monkeypatch, chars, 26, counted=counted, summary=summary
    )
    assert set(done) <= {"", "masked", "summarised"}, done
    at = [step for step, what in enumerate(done) if what == "summarised"]
    # each result takes about 1,540 tokens, and a summary makes room for 8,294
    assert {later - earlier for earlier, later in zip(at, at[1:])} == {6}, done
    assert len(at) == len(asked) >= 3
    for step, context in enumerate(contexts):
        assert condensing._size(context) + counted <= UNKNOWN_BUDGET
        assert context[-1]["content"] == f"step {step}\n{OUTPUT}".strip()
        # what is masked is the oldest part of what is shown
        shown = ["omitted" in result for result in _results(context)]
        assert shown == sorted(shown, reverse=True)
    assert ("masked" in done) == masks, done


@pytest.mark.invariant("INV-COD-12", "INV-COD-13")
@pytest.mark.parametrize("chars, every", [(55_000, 4), (62_000, 2), (68_000, 2)])
def test_where_masking_does_not_help_a_third_of_that_is_enough_and_no_step_is_forgotten(
    db, make, monkeypatch, chars, every
):
    """Commands that are long themselves stay whole when their exchanges are masked. The steps
    before the newest were left out then, each at its next call, and nothing stood for them."""
    done, contexts, asked = _worked(db, make, monkeypatch, chars, 26, script=True)
    at = [step for step, what in enumerate(done) if what == "summarised"]
    assert {later - earlier for earlier, later in zip(at, at[1:])} == {every}, done
    assert max(condensing._size(context) for context in contexts) <= UNKNOWN_BUDGET
    # what was left out before a summary was due is in the next one: each step is told once
    told = "\n".join(asked)
    for step in range(at[-1]):
        assert told.count(f"'row {step} 0'") == 1, step
    assert ("truncated" in done) == (chars == 68_000)
    # and the task, which every call is sent, does not come a second time
    assert "Make the tests pass." not in told


# --- INV-COD-13 and INV-COD-36: a summary that was paid for and is of no use -------------------------

SAID_NOTHING = model_calls.whole(None)
BROKE_OFF = model_calls.BROKEN["the stream ends without its end"]
AWAY = model_calls.BROKEN["the provider is away"]
CUT_OFF = reply_ends.cut_off(words=model_calls.SUMMED)
#: What a call for a summary got that its owner pays for, and that stands for nothing.
LOST_SUMMARIES = {
    "cut off": CUT_OFF,
    "broken off": BROKE_OFF,
    "empty": SAID_NOTHING,
    # 420,000 characters: no call could be sent beside it
    "too long": model_calls.whole("Every total was one too high. " * 14_000),
}


def _full(db, make, monkeypatch, managed, summaries, replies):
    """A Run whose stored history already passes the start of condensation, over a provider that
    gives these answers to its calls for a summary and for a reply, each in order, then a summary
    of use and "Done."."""
    summaries, replies = iter(summaries), iter(replies)

    def answer(body):
        if model_calls._is_summary(body):
            return next(summaries, model_calls.whole(model_calls.SUMMED))(body)
        return next(replies, model_calls.whole(FINAL))(body)

    seen = model_calls._play(
        db, make, monkeypatch, managed, [answer] * 60, family="gpt_oss"
    )
    for turn in range(21):
        condensing._store_command(db, seen.bundle, turn)
    seen.client = seen.go()
    seen.kinds = _marks(seen.calls)
    return seen


@pytest.mark.invariant("INV-COD-36", "INV-COD-13", "INV-COD-39")
@pytest.mark.parametrize("lost", sorted(LOST_SUMMARIES))
@pytest.mark.parametrize(
    "reply, reason",
    [
        (reply_ends.cut_off(family="gpt_oss"), safe_errors.REPLY_CUT_OFF),
        (BROKE_OFF, safe_errors.REPLY_BROKEN),
    ],
    ids=["reply_cut_off", "reply_broken_off"],
)
def test_a_lost_summary_and_a_lost_reply_behind_it_are_all_that_is_paid_for_in_a_row(
    db, make, managed, monkeypatch, lost, reply, reason
):
    """GAP-126: summaries were counted apart, so a summary, a reply, a summary and a reply of no use
    were four calls in a row that the owner paid for, and nothing of them was kept."""
    seen = _full(
        db, make, monkeypatch, managed, [LOST_SUMMARIES[lost]] * 9, [reply] * 9
    )
    run = model_calls._run(db, seen)
    assert (run.status, run.error) == ("failed", reason), seen.client
    assert seen.kinds == "S."
    assert managed.billing.count("admit") == 2
    # room was made without another call: the oldest exchanges were left out
    (cut,) = condensing._events(db, seen.bundle.thread.id)
    assert cut.event_type == vocabulary.CONTEXT_TRUNCATED
    assert cut.details["tokens_after"] <= 0.5 * condensation.input_budget(128_000, 2_048)


@pytest.mark.invariant("INV-COD-36", "INV-COD-13")
def test_a_reply_of_use_behind_a_lost_summary_begins_the_count_anew(
    db, make, managed, monkeypatch
):
    look = model_calls.whole(None, model_calls.LS)
    lost = reply_ends.cut_off(family="gpt_oss")
    seen = _full(db, make, monkeypatch, managed, [CUT_OFF], [look, lost, look])
    assert model_calls._run(db, seen).status == "completed", seen.client
    # and no other summary is asked for: the context was cut, and the steps are small
    assert seen.kinds == "S...."


@pytest.mark.invariant("INV-COD-36", "INV-COD-13")
def test_no_summary_is_asked_for_behind_a_lost_reply(db, make, managed, monkeypatch):
    """The provider was away for the summary, which costs nothing and is asked again at the next
    call. The reply before that call was cut off: the one further call that is paid for is the
    reply's, and the summary waits for a reply of use."""
    look = model_calls.whole(None, model_calls.LS)
    lost = reply_ends.cut_off(family="gpt_oss")
    seen = _full(db, make, monkeypatch, managed, [AWAY], [lost, look, look])
    assert model_calls._run(db, seen).status == "completed", seen.client
    assert seen.kinds == "S..S.."
    # and the Run that is cut off again ends, with no call for a summary in between
    seen = _full(db, make, monkeypatch, managed, [AWAY], [lost, lost])
    run = model_calls._run(db, seen)
    assert (run.status, run.error) == ("failed", safe_errors.REPLY_CUT_OFF), seen.client
    assert seen.kinds == "S.."


def _spaced(db, make, monkeypatch, answers, steps, *, task=condensing.TASK, counted=0):
    """Steps of a Run on a model of the default window: what was done at each, and at which of them
    a summary was asked for, with what it was to be written from. ``answers``: what the calls for
    one get, in order, the last again and again: a text or an error. ``counted``: what the provider
    counts beyond the estimate."""
    bundle = condensing._bundle(db, make, model=UNKNOWN)
    condensing._store(db, bundle, "user", task)
    engine = _engine(db, bundle, monkeypatch, counted=counted)
    asked, done = [], []

    async def summariser(messages, max_tokens):
        # the transcript, without the note of what was asked that follows it
        asked.append((len(done), messages[1]["content"].split(condensation.ASKED_NOTE)[0]))
        said = answers[min(len(asked), len(answers)) - 1]
        if isinstance(said, Exception):
            raise said
        return said

    engine._condensation_complete = summariser
    for step in range(steps):
        # long commands: masking takes nothing out of them
        _store_reply(db, bundle, ["ok"], arguments=_long_script(step))
        condensing._context(engine, bundle)
        done.append("+".join(engine._condensation_outcome.steps))
        engine._lost_replies = 0  # as after each reply of use
    return asked, done, bundle


@pytest.mark.invariant("INV-COD-13", "INV-COD-36")
def test_how_soon_a_summary_that_failed_is_asked_for_again(db, make, monkeypatch):
    """Behind one that was paid for the oldest exchanges are left out at once, which costs nothing,
    and the next one waits until as much has come as a summary makes room for. One that nobody
    answered costs nothing, and is asked for once more at the next call before that."""
    lost, away = BrokenAnswer("cut off"), RuntimeError("the provider is busy")

    def of(*answers, **more):
        asked, done, _bundle = _spaced(db, make, monkeypatch, answers, 30, **more)
        what = {"truncated": "cut", "summarised": "made"}
        return [(at - asked[0][0], what.get(done[at], "")) for at, _told in asked]

    # each step takes about 1,300 tokens of the 8,294 that a summary makes room for
    assert of(lost)[:3] == [(0, "cut"), (7, "cut"), (14, "cut")]
    assert of(away)[:4] == [(0, ""), (1, "cut"), (8, ""), (9, "cut")]
    assert of(away, "All was read.")[:3] == [(0, ""), (1, "made"), (11, "made")]
    # beside a task of 62,000 characters no cut comes to the target, and the next call for a summary
    # waits all the same
    task = ("Make the tests pass. " * 3_000)[:62_000]
    assert of(lost, task=task)[:3] == [(0, "cut"), (6, "cut"), (12, "cut")]
    assert [at for at, _ in of(away, task=task)[:4]] == [0, 1, 7, 8]


@pytest.mark.invariant("INV-COD-13")
def test_what_a_lost_summary_was_to_cover_is_in_the_next_one(db, make, monkeypatch):
    lost = BrokenAnswer("cut off")
    asked, done, _bundle = _spaced(db, make, monkeypatch, [lost, "All was read."], 30)
    assert [done[at] for at, _told in asked[:2]] == ["truncated", "summarised"]
    at, told = asked[1]
    # the newest steps stay beside it, and all that came before them stands in it once, but for the
    # task, which every call is sent
    kept = [step for step in range(at) if told.count(f"'row {step} 0'") == 1]
    assert kept == list(range(len(kept))) and at - len(kept) < 6
    assert condensing.TASK not in told


@pytest.mark.invariant("INV-COD-13", "INV-COD-12")
@pytest.mark.parametrize("chars, counted", [(91_000, 0), (52_000, 7_000)])
def test_a_summary_that_no_call_could_be_sent_beside_is_not_kept(
    db, make, monkeypatch, chars, counted
):
    """What is stored always stays in every later context, so a summary of 91,000 characters on a
    model of the default window ended its Run and each later one of the thread."""
    text = "All is well. " * (chars // 13)
    asked, done, bundle = _spaced(db, make, monkeypatch, [text], 24, counted=counted)
    assert len(asked) >= 2 and "truncated" in done
    made = condensing._events(db, bundle.thread.id)
    assert {event.event_type for event in made} == {vocabulary.CONTEXT_TRUNCATED}
    kept = db.execute(select(Message.content).where(Message.thread_id == bundle.thread.id))
    assert not any("All is well." in (text or "") for (text,) in kept)


@pytest.mark.invariant("INV-COD-13", "INV-COD-12")
def test_a_long_summary_makes_the_newest_results_shorter_and_not_itself_useless(
    db, make, monkeypatch
):
    """What one exchange may take follows what always stays, and that is more with the summary. One
    of 25,000 characters fits beside a result that is shown shorter once more."""
    bundle = condensing._bundle(db, make, model=UNKNOWN)
    condensing._store(db, bundle, "user", ("Make the tests pass. " * 4_000)[:33_000])
    engine = _engine(db, bundle, monkeypatch, summary="All was read. " * 1_800)
    for step in range(6):
        _store_reply(db, bundle, [f"step {step}\n{OUTPUT}"])
    _store_reply(db, bundle, [(LATIN * 750).strip()])
    context = condensing._context(engine, bundle)
    assert engine._condensation_outcome.steps == ["summarised"]
    assert condensing._size(context) <= UNKNOWN_BUDGET
    (shown,) = _results(context)
    assert _kept(shown)[2] > 15_000


@pytest.mark.invariant("INV-COD-13")
def test_a_smaller_budget_for_a_summary_is_told_as_fewer_words_on_a_model_that_reasons(
    db, make, managed, monkeypatch
):
    """Its call may write more than that, for what the model thinks first."""
    monkeypatch.setenv("CODING_SUMMARY_MAX_TOKENS", "1024")
    seen = _full(db, make, monkeypatch, managed, [], [])
    assert model_calls._run(db, seen).status == "completed", seen.client
    asked, _answered = seen.calls
    assert asked["max_completion_tokens"] == 16_000
    assert asked["messages"][0]["content"].endswith("in at most 375 words.")


# --- the rules by themselves ---------------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-13")
@pytest.mark.parametrize(
    "tokens, words", [(4_096, 1_500), (16_000, 1_500), (2_048, 750), (256, 93)]
)
def test_a_summary_is_asked_to_be_as_long_as_its_call_can_write(tokens, words):
    """Of 1,500 words a model of 2,048 output tokens writes the first two thirds, and a summary that
    is cut off is paid for and of no use."""
    assert condensation.summary_words(tokens) == words
    system, _transcript = condensation.summary_request("User:\nHello", words)
    assert system["content"] == f"{condensation.SUMMARY_INSTRUCTION} {words:,} words."
    # a word of English takes about four thirds of a token
    assert words * 4 / 3 < tokens


@pytest.mark.invariant("INV-COD-12")
def test_as_many_of_the_oldest_exchanges_are_masked_as_make_the_room():
    """Never the newest one: a Run that sees nothing of what it did last asks for it again."""
    items = _items()[:1]  # the task, then four exchanges
    for text in ("a", "b", "c", "d"):
        items += _items(text * 6_000)[1:]
    ends = ["2", "4", "6"]
    items = [
        condensation.Item(f"{at}", item.role, item.payload)
        for at, item in enumerate(items)
    ]
    conversation = condensation.Conversation(items, condensation.State())
    whole = conversation.size(SYSTEM)

    def masked(count):
        state = condensation.with_mask(conversation.state, ends[count - 1])
        return conversation.over(state).size(SYSTEM)

    sizes = [whole, masked(1), masked(2), masked(3)]
    assert sizes == sorted(sizes, reverse=True) and len(set(sizes)) == 4
    boundary = conversation.mask_boundary_within
    assert boundary(SYSTEM, whole) is None
    for count in (1, 2, 3):
        assert boundary(SYSTEM, sizes[count - 1] - 1) == ends[count - 1]
        assert boundary(SYSTEM, sizes[count]) == ends[count - 1]
    assert boundary(SYSTEM, 1) == ends[2]
    # of those that are masked already none is named again
    one = conversation.over(condensation.with_mask(conversation.state, ends[0]))
    assert one.mask_boundary_within(SYSTEM, sizes[1]) is None
    assert one.mask_boundary_within(SYSTEM, sizes[1] - 1) == ends[1]
    three = conversation.over(condensation.with_mask(conversation.state, ends[2]))
    assert three.mask_boundary_within(SYSTEM, 1) is None


@pytest.mark.invariant("INV-COD-13")
def test_what_has_come_since_a_summary_counts_as_calls_are_sent_it():
    """What a call is no longer sent has come all the same, and what every call is sent, as the
    owner's messages are, no summary can stand for."""
    items = _items()[:1]
    for text in ("a", "b", "c"):
        items += _items(text * 6_000)[1:]
    owners = {"role": "user", "content": "And the other tests too. " * 400}
    items.append(condensation.Item("u", "user", owners))
    items = [
        condensation.Item(f"{at}", item.role, item.payload)
        for at, item in enumerate(items)
    ]
    conversation = condensation.Conversation(items, condensation.State())
    since = conversation.grown_since
    of = condensation.estimate
    each = [of(items[at].payload) + of(items[at + 1].payload) for at in (1, 3, 5)]
    assert since("2") == each[1] + each[2] and since("4") == each[2] and since("7") == 0
    # there was no summary yet, or its message is not in the thread
    assert since(None) == since("gone") == float("inf")
    # masked, and left out
    masked = conversation.over(condensation.with_mask(conversation.state, "4"))
    assert masked.size(SYSTEM) < conversation.size(SYSTEM)
    assert masked.grown_since("2") == since("2")
    left_out = conversation.over(condensation.with_cut(conversation.state, "4", 1))
    assert left_out.size(SYSTEM) < conversation.size(SYSTEM)
    assert left_out.grown_since("2") == since("2")
