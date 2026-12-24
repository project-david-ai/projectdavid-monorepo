"""Coding agent context where room is scarce (specs/016-coding-agent): INV-COD-12 and INV-COD-13.

A context has to fit whatever the thread holds, and what it costs to make it fit has to stay in
proportion (``specs/016-coding-agent/contracts/context-condensation.md``, sections 2, 4 and 6).

* The results of one reply can be more than the model can be sent at once (GAP-124). What a call is
  sent of one tool exchange has a limit: its longest results are shown shorter, with a line that
  says what is missing, and read the same in every later call. The thread keeps all of them.
* What an earlier Run left never ends the next one: the end of the thread that always stays begins
  with the Run's own request until the Run has an exchange of its own.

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

from src.api.entities_api.services import coding_condensation as condensation
from src.api.entities_api.services import coding_outside
from src.api.entities_api.utilities import safe_errors

agent = importlib.import_module("test_coding_agent")
condensing = importlib.import_module("test_coding_condensation")
model_calls = importlib.import_module("test_coding_model_calls")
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
    """GAP-124, the whole way of a managed vision model, which Core sends 131,072 bytes at once:
    four files of 30,000 characters, or one whose letters count as six bytes each, passed that,
    the newest exchange was never cut, and the Run failed before any further call, as did every
    later Run of the thread. Core's own transport, which refuses a longer request, is the judge.
    """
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


def _engine(db, bundle, monkeypatch, asked=None):
    """A worker of the Run, with a stand-in for the model that writes a summary."""
    monkeypatch.delenv("MODEL_LIMITS", raising=False)

    async def summariser(messages, max_tokens):
        if asked is not None:
            asked.append(messages[1]["content"])
        return "The files were read, and the tests ran."

    engine = condensing._new_engine(bundle, summariser=summariser)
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
    engine = _engine(db, bundle, monkeypatch, asked)

    async def counted(owner, run_id):
        return UNKNOWN_BUDGET - 1_000

    engine._condensation_delta = counted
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
