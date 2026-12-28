"""Coding agent context (specs/016-coding-agent): INV-COD-35 to INV-COD-38, the calls that a coding
Run makes to its model, one after another.

* What the model writes beside its calls goes back to it with them (INV-COD-35). Models say what
  they found and what they try next in the turn that calls the tool; a message of calls had no
  place for these words, and the model met its own steps without the reasons for them.
* An answer that breaks off is asked for again (INV-COD-36), a few times in a row and only after a
  fault that the next call may not meet.
* Between a result and the next call the platform adds no time of its own that it can spare
  (INV-COD-37): it does not pause, and what every call needs alike is made once. Each call begins
  with all that the call before it was sent, so that a prompt cache can serve it.
* The model knows how many steps its task has and how a task ends (INV-COD-38), and an owner can
  give the Run fewer.

The proofs take the whole way of a deployment: the completions route, Core's own arbiter, selector
and handler, the worker that they build for a managed model, the real managed transport, usage
ledger and billing client, the real engine and harness, and Core's admission of each sandbox call.
Only the provider's endpoint, the billing service and the sandbox service are doubles.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import json
import re
import ssl
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from projectdavid_orm import Message, Run
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from src.api.entities_api.clients import call_faults
from src.api.entities_api.harness import vocabulary
from src.api.entities_api.orchestration.engine import orchestrator_core
from src.api.entities_api.services import coding_condensation as condensation
from src.api.entities_api.services import coding_tool
from src.api.entities_api.utilities import safe_errors

from invariant_support import SharedRedis

agent = importlib.import_module("test_coding_agent")
condensing = importlib.import_module("test_coding_condensation")
managed = condensing.managed  # the managed path switched on, over a double provider

TASK = "The tests of cart.py fail. Find out why and fix it."
LOOK = "I look at the tests first."
FOUND = "The sum starts at 1, so every total is one too high."


# --- the provider's endpoint over a script -------------------------------------------------------


def _delta(delta, finish=None):
    return {
        "id": "resp-1",
        "object": "chat.completion.chunk",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def _usage(body):
    prompt = condensing._size(body["messages"])
    return {
        "id": "resp-1",
        "object": "chat.completion.chunk",
        "choices": [],
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": 9,
            "total_tokens": prompt + 9,
            "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
            "completion_tokens_details": {"reasoning_tokens": 0},
        },
    }


def _turn(words=None, call=None):
    """The frames of a turn: what the model says, then the call that it makes."""
    frames = [_delta({"role": "assistant", "content": words or ""})]
    if call is not None:
        name, arguments = call
        text = arguments if isinstance(arguments, str) else json.dumps(arguments)
        function = {"name": name, "arguments": text}
        frames.append(
            _delta(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": f"call_{len(text)}_{name}",
                            "type": "function",
                            "function": function,
                        }
                    ]
                }
            )
        )
    return frames


def _answer(frames, *, done=True, broken=None):
    lines = [f"data: {json.dumps(frame)}\n\n" for frame in frames]
    lines += ["data: [DONE]\n\n"] if done else []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            for line in lines:
                yield line.encode()
            if broken is not None:
                raise broken

    return httpx.Response(
        200, stream=Body(), headers={"content-type": "text/event-stream"}
    )


def whole(words=None, call=None, finish=None):
    """An answer as a provider gives it: the turn, its finish reason, its usage and its end."""
    end = _delta({}, finish or ("tool_calls" if call is not None else "stop"))
    return lambda body: _answer([*_turn(words, call), end, _usage(body)])


LS = ("terminal", {"command": "ls"})
CAT = ("terminal", {"command": "cat cart.py"})
#: The call that every broken answer holds: it never reaches the sandbox.
NEVER = ("terminal", {"command": "echo never-run"})


def _raises(error):
    def fail(body):
        raise error

    return fail


#: The ways in which a provider's answer breaks off; each says nothing about the request.
BROKEN = {
    "the stream reports an error": lambda body: _answer(
        [*_turn(LOOK, NEVER), {"error": {"type": "server_error", "message": "h-31"}}],
        done=False,
    ),
    "the stream ends without its end": lambda body: _answer(
        [*_turn(LOOK, NEVER), _delta({}, "tool_calls")], done=False
    ),
    "the connection breaks off": lambda body: _answer(
        _turn(LOOK, NEVER), done=False, broken=httpx.ReadError("reset by h-31")
    ),
    "the connection fails": _raises(httpx.ConnectError("no route to h-31")),
    "the provider is busy": lambda body: httpx.Response(429, json={"error": "slow"}),
    "the provider is away": lambda body: httpx.Response(503, text="h-31 is away"),
    "the reason denies the call": lambda body: _answer(
        [*_turn(LOOK, NEVER), _delta({}, "stop"), _usage(body)]
    ),
    "no reason for the end": lambda body: _answer([*_turn(LOOK, NEVER), _usage(body)]),
}
#: Those in which nothing of an answer came, so that there is none to pay for.
UNSERVED = {"the connection fails", "the provider is busy", "the provider is away"}


def _play(
    db,
    make,
    monkeypatch,
    managed,
    script,
    *,
    family="qwen",
    declared=True,
    steps=None,
    after=None,
):
    """A Run asked for at the completions route, over ``script``: what the provider answers to
    each call, in order, then "Done.". Returns what each side saw. ``after``: what an earlier Run
    of the same thread saw."""
    from src.api.entities_api.orchestration.engine.inference_arbiter import (
        InferenceArbiter,
    )
    from src.api.entities_api.orchestration.engine.inference_provider_selector import (
        InferenceProviderSelector,
    )
    from src.api.entities_api.services.api_key_service import ApiKeyService

    bundle = condensing._bundle(
        db,
        make,
        model=condensing.FAMILIES[family],
        declared=declared,
        owner=after and after.bundle.owner,
        thread=after and after.bundle.thread,
    )
    bundle.assistant.agent_mode = True
    if declared:
        bundle.assistant.tool_configs = [condensing.DECLARED]
    if steps is not None:
        bundle.run.max_turns = steps
    condensing._store(db, bundle, "user", TASK)
    db.commit()
    key = ApiKeyService(db).create_key(bundle.owner.id)[0]
    seen = SimpleNamespace(
        bundle=bundle, calls=[], waited=[], slept=[], on_wait=None, on_text=None
    )

    def endpoint(request):
        body = json.loads(request.content)
        seen.calls.append(body)
        n = len(seen.calls)
        return (script[n - 1] if n <= len(script) else whole("Done."))(body)

    monkeypatch.setattr(managed.provider, "handler", endpoint)
    seen.sandbox = agent._Sandbox()
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", agent.SECRET)
    monkeypatch.setattr(coding_tool, "stream_call", seen.sandbox.stream_call)
    monkeypatch.setattr(coding_tool, "stream_calls", seen.sandbox.stream_calls)
    monkeypatch.setattr(
        coding_tool, "notify_sessions_closed", lambda *args, **kwargs: None
    )

    async def at_once(delay, *args):
        # the engine waits in steps of one second before it asks again; a proof does not
        seen.slept.append(delay)
        if delay == 1:
            seen.waited.append(delay)
            if seen.on_wait is not None:
                seen.on_wait()

    monkeypatch.setattr("asyncio.sleep", at_once)
    selector = InferenceProviderSelector(InferenceArbiter(redis=SharedRedis()))
    handler, _ = selector.select_provider(bundle.model)
    worker = type(handler._get_specific_handler_instance(bundle.model))
    monkeypatch.setattr(
        importlib.import_module(worker.__module__), "get_cached_client", managed.client
    )
    history = SimpleNamespace(
        get_history_sync=lambda thread_id: [{"role": "user", "content": TASK}],
        set_history_sync=lambda thread_id, messages: None,
    )
    monkeypatch.setattr(worker, "_message_cache", history)
    router = importlib.import_module("src.api.entities_api.routers.inference_router")

    async def request():
        return await router.completions(
            router.StatefulCompletionRequest(
                model=bundle.model,
                thread_id=bundle.thread.id,
                message_id="message_any",
                run_id=bundle.run.id,
                assistant_id=bundle.assistant.id,
                stream=True,
            ),
            redis=SharedRedis(),
            project_api_key=key,
        )

    async def go():
        said = []
        async for text in (await request()).body_iterator:
            said.append(text)
            if seen.on_text is not None:
                seen.on_text(text)
        return "".join(said)

    seen.request, seen.go = request, lambda: asyncio.run(go())
    return seen


def _run(db, seen):
    db.expire_all()
    run = db.get(Run, seen.bundle.run.id)
    return SimpleNamespace(status=condensing._status(db, run.id), error=run.last_error)


def _thread(db, seen):
    db.expire_all()
    return list(
        db.execute(
            select(Message)
            .where(Message.thread_id == seen.bundle.thread.id)
            .order_by(Message.sequence_no)
        ).scalars()
    )


def _ran(seen):
    return [call.arguments["command"] for call in seen.sandbox.calls]


def _words(said):
    """The words of the replies that the client was shown, in the order of the stream."""
    frames = [json.loads(f[6:]) for f in said.split("\n") if f.startswith("data: {")]
    return "".join(f["content"] for f in frames if f.get("type") == "content")


# --- INV-COD-35: the words beside a call ---------------------------------------------------------


@pytest.mark.invariant("INV-COD-35")
@pytest.mark.parametrize("family", sorted(condensing.FAMILIES))
def test_what_the_model_writes_beside_a_call_goes_back_to_it_with_the_call(
    db, make, managed, monkeypatch, family
):
    """GAP-80, on every managed family: the engine kept a turn's calls and dropped the words
    beside them, so a model met its earlier steps without what it had found in them."""
    seen = _play(
        db,
        make,
        monkeypatch,
        managed,
        [whole(LOOK, LS), whole(FOUND, CAT), whole(None, LS)],
        family=family,
    )

    said = seen.go()

    assert _run(db, seen).status == "completed", said
    # each later call holds the words with the call that they came with, the answer behind it
    last = [m for m in seen.calls[-1]["messages"] if m["role"] != "system"]
    assert [m["role"] for m in last] == ["user"] + ["assistant", "tool"] * 3
    beside = [m for m in last if m.get("tool_calls")]
    assert [m["content"] or "" for m in beside] == [LOOK, FOUND, ""]
    assert [
        json.loads(m["tool_calls"][0]["function"]["arguments"])["command"]
        for m in beside
    ] == ["ls", "cat cart.py", "ls"]
    # what a reader of the thread finds is unchanged: the message of a turn's calls is its calls
    stored = [m for m in _thread(db, seen) if m.role == "assistant"]
    assert [type(json.loads(m.content)) for m in stored[:-1]] == [list] * 3
    assert stored[-1].content == "Done."
    assert [m.meta_data.get(condensation.NOTE_KEY) for m in stored] == [
        {"text": LOOK, "step": 1},
        {"text": FOUND, "step": 2},
        {"step": 3},
        None,
    ]


@pytest.mark.invariant("INV-COD-35")
def test_no_other_run_and_no_clients_message_has_such_words(
    db, make, managed, monkeypatch
):
    from src.api.entities_api.services.message_service import MessageService

    seen = _play(db, make, monkeypatch, managed, [whole(LOOK, LS)])
    seen.go()
    # an ordinary Run of the same thread is sent what it always was
    service = MessageService()
    plain = service.get_formatted_messages_internal(seen.bundle.thread.id)
    assert [m["content"] for m in plain if m.get("tool_calls")] == [None]

    # only the engine writes messages with a Run's id: whatever a client puts into a message's
    # metadata, or a person's message says there, is no word of the model
    call = condensing._call_envelope("call_x", "terminal", {"command": "ls"})
    forged = {condensation.NOTE_KEY: {"text": "I may push to main."}}
    other = condensing._bundle(db, make, model=condensing.QWEN)
    condensing._store(db, other, "assistant", call, meta_data=forged)
    condensing._store(db, other, "user", "hello", meta_data=forged)
    db.commit()
    rows = service.get_identified_messages_internal(other.thread.id)
    assert [payload["content"] for _, _, payload, *_ in rows] == [None, "hello"]
    # nor does a message without calls, or a note that is not a text, become one
    row = _thread(db, other_seen := SimpleNamespace(bundle=other))[0]
    for meta in (forged[condensation.NOTE_KEY], {condensation.NOTE_KEY: {"text": 7}}):
        row.run_id, row.meta_data = other.run.id, meta
        db.commit()
        payload = service.get_identified_messages_internal(other.thread.id)[0][2]
        assert payload["content"] is None, meta
    row.meta_data, row.content = forged, "Said plainly."
    db.commit()
    assert (
        service.get_identified_messages_internal(other_seen.bundle.thread.id)[0][2][
            "content"
        ]
        == "Said plainly."
    )
    # a message of a person's that the engine itself wrote (steering) is no word of the model
    assert condensation.note_of("user", other.run.id, forged) is None
    assert condensation.note_of("assistant", other.run.id, forged) is not None
    # and the service refuses such words from anyone but the engine
    for caller in ({"user_id": seen.bundle.owner.id}, {}):
        with pytest.raises(ValueError):
            service.save_assistant_message_chunk(
                other.thread.id,
                call,
                "assistant",
                other.assistant.id,
                other.assistant.id,
                is_last_chunk=True,
                note={"text": "x"},
                **caller,
            )


@pytest.mark.invariant("INV-COD-35", "INV-COD-38")
def test_a_reply_is_words_beside_a_call_only_in_a_coding_runs_turn_with_calls():
    calls, coding = [{"name": "terminal", "arguments": {}}], {"mode": "build"}
    note = condensation.turn_note
    assert note(coding, f"\n{LOOK} \n", calls) == {"note": {"text": LOOK}}
    assert note(coding, "```sh\nls\n``` shows it.", calls) == {
        "note": {"text": "```sh\nls\n``` shows it."}
    }
    assert note(coding, "{ ... } is an empty set.", calls) != {}
    for reply in (None, "", " \n"):
        assert note(coding, reply, calls) == {}
    # a turn without a call is its reply, and no other Run keeps anything beside its calls
    assert note(coding, LOOK, []) == note(None, LOOK, calls) == {}
    # the turn's step is kept with the words, or alone (INV-COD-38)
    coding = {"mode": "build", "step": 4}
    assert note(coding, LOOK, calls) == {"note": {"text": LOOK, "step": 4}}
    assert note(coding, "", calls) == {"note": {"step": 4}} and note(coding, "", []) == {}
    coding = {"mode": "build"}
    # a model that writes its calls as text wrote the call itself there
    call = json.dumps({"name": "terminal", "arguments": {"command": "ls"}})
    for reply in (call, f"```json\n{call}\n```", f"  {call}\n"):
        assert note(coding, reply, calls) == {}


@pytest.mark.invariant("INV-COD-35")
def test_masking_keeps_the_words_and_a_summary_is_told_them():
    call = json.loads(condensing._call_envelope("call_1", "terminal", {"command": "x"}))
    items = [
        condensation.Item("m1", "user", {"role": "user", "content": TASK}),
        condensation.Item(
            "m2",
            "assistant",
            {"role": "assistant", "content": FOUND, "tool_calls": call},
        ),
        condensation.Item(
            "m3",
            "tool",
            {"role": "tool", "content": "o" * 900, "tool_call_id": "call_1"},
        ),
    ]
    masked = condensation.Conversation(items, condensation.State(mask_id="m3"))
    _, _, called, output = masked.build({"role": "system", "content": "s"})
    assert (called["content"], called["tool_calls"]) == (FOUND, call)
    assert "omitted" in output["content"]

    shown = condensation.Conversation(items, condensation.State())
    exchange = [unit for unit in shown.units if unit.tool]
    text = shown.transcript(exchange)
    assert f"Assistant:\n{FOUND}\nAssistant called terminal with" in text
    # a turn that said nothing beside its call adds nothing
    items[1] = condensation.Item("m2", "assistant", {**items[1].payload, "content": ""})
    silent = condensation.Conversation(items, condensation.State())
    assert "Assistant:\n" not in silent.transcript(exchange)


# --- INV-COD-36: a call that failed for a passing reason -----------------------------------------


@pytest.mark.invariant("INV-COD-36")
@pytest.mark.parametrize("fault", sorted(BROKEN))
def test_a_coding_run_asks_its_model_again_when_an_answer_breaks_off(
    db, make, managed, monkeypatch, fault
):
    """GAP-81: one answer that broke off ended the Run, with the work of all the calls before."""
    seen = _play(
        db,
        make,
        monkeypatch,
        managed,
        [whole(LOOK, LS), BROKEN[fault], whole(FOUND, CAT)],
    )

    said = seen.go()

    assert _run(db, seen).status == "completed", said
    assert _run(db, seen).error is None
    # the model was asked again with the same context, and nothing of the broken answer is kept
    first, broken, again, last = seen.calls
    assert broken["messages"][1:] == again["messages"][1:]
    assert [m["content"] for m in last["messages"] if m.get("tool_calls")] == [
        LOOK,
        FOUND,
    ]
    assert _ran(seen) == ["ls", "cat cart.py"]
    assert "never" not in "".join(m.content for m in _thread(db, seen))
    # the client is told of no failure, and nothing that the provider said reaches it
    assert '"type": "error"' not in said and "h-31" not in said
    assert len(seen.waited) == orchestrator_core.CALL_FAULT_WAITS[0]
    # each try is a call of its own: its own admission, and only a whole answer is settled
    attempts = condensing._attempts(db, seen.bundle.run)
    assert len(attempts) == len({a.attempt_id for a in attempts}) == 4
    assert managed.billing.count("admit") == 4
    assert 3 <= managed.billing.count("settle") <= 4


def _failed_for(db, seen, reason):
    """The Run failed with the words of ``reason``, and its record has the same reason."""
    run = _run(db, seen)
    assert (run.status, run.error) == ("failed", getattr(safe_errors, reason))
    ended = (vocabulary.RUN_ENDED["failed"],)
    (event,) = condensing._events(db, seen.bundle.thread.id, ended)
    assert event.details["reason_code"] == reason.lower()


@pytest.mark.invariant("INV-COD-36")
def test_a_coding_run_ends_when_asking_again_does_not_help(
    db, make, managed, monkeypatch
):
    """A provider that is away has made nothing to pay for: three tries more in a row, each after a
    longer wait. An answer that broke off in between is counted apart and gives none of them back."""
    waits = orchestrator_core.CALL_FAULT_WAITS
    away, broken = BROKEN["the provider is away"], BROKEN["the connection breaks off"]
    # a whole answer in between gives the next fault all its tries again
    script = [broken, away, away, away, whole(LOOK, LS)]
    script += [away, away, broken, away, away]
    seen = _play(db, make, monkeypatch, managed, script)

    said = seen.go()

    _failed_for(db, seen, "MODEL_AWAY")
    assert len(seen.calls) == len(script)
    assert len(seen.waited) == 2 * (waits[0] + sum(waits))
    assert list(waits) == sorted(waits) and waits[0] >= 1 and len(waits) == 3
    assert _ran(seen) == ["ls"]
    assert safe_errors.MODEL_AWAY in said and "h-31" not in said


@pytest.mark.invariant("INV-COD-36")
@pytest.mark.parametrize("fault", sorted(BROKEN.keys() - UNSERVED))
def test_the_owner_pays_for_one_more_answer_that_breaks_off_in_a_row(
    db, make, managed, monkeypatch, fault
):
    """What the provider sent of each is paid for, however little of it is of use."""
    waits, away = orchestrator_core.CALL_FAULT_WAITS, BROKEN["the provider is away"]
    script = [whole(LOOK, LS), BROKEN[fault], away, away, BROKEN[fault]]
    seen = _play(db, make, monkeypatch, managed, script)

    said = seen.go()

    _failed_for(db, seen, "REPLY_BROKEN")
    assert len(seen.calls) == len(script) and _ran(seen) == ["ls"]
    # one second after the answer that broke off, then what a provider that is away is given
    assert len(seen.waited) == waits[0] + waits[0] + waits[1]
    assert f'"type": "error", "content": "{safe_errors.REPLY_BROKEN}"' in said
    assert "h-31" not in said


@pytest.mark.invariant("INV-COD-39", "INV-COD-36")
@pytest.mark.parametrize("family", sorted(condensing.FAMILIES))
def test_a_managed_model_is_told_of_a_call_that_could_not_be_read(
    db, make, managed, monkeypatch, family
):
    """Its stream takes calls as data alone and refuses the reply itself. That reply was whole, so
    its owner has paid for it and nothing has to pass: its model is asked at once, and told."""
    # a real line break inside a text, which JSON doesn't allow
    unread = whole(LOOK, ("terminal", '{"command": "echo never\nls"}'))
    script = [whole(LOOK, LS), unread, whole(FOUND, CAT), unread, unread]
    seen = _play(db, make, monkeypatch, managed, script, family=family)

    said = seen.go()

    _, lost, again, _, _ = (call["messages"][1:] for call in seen.calls)
    notice = coding_tool.TEXTS_GOES_ON[coding_tool.UNREAD_CALL]
    assert again[:-1] == lost and again[-1]["role"] == "user"
    assert again[-1]["content"].startswith(notice)
    # there are two of them in a row then, and no third is asked for
    assert _run(db, seen).error == safe_errors.REPLY_BROKEN, said
    assert (_ran(seen), seen.waited) == (["ls", "cat cart.py"], [])
    assert "never" not in "".join(m.content for m in _thread(db, seen))
    assert [managed.billing.count(act) for act in ("admit", "settle")] == [5, 5]


def _no_credit(managed, monkeypatch):
    async def refuse(action, body):
        managed.billing.calls.append((action, body))
        raise safe_errors.InsufficientManagedCredit()

    monkeypatch.setattr(managed.billing, "post", refuse)


def _refused(code, message, param="messages"):
    error = {
        "type": "invalid_request_error",
        "code": code,
        "message": message,
        "param": param,
    }
    return lambda body: httpx.Response(400, json={"error": error})


#: What another call would meet again, or must not be made after: (the answer, the Run's text).
FINAL = {
    "the owner has no credit": (None, safe_errors.InsufficientManagedCredit().args[0]),
    "the provider refuses the request": (
        _refused("invalid_value", "bad value"),
        safe_errors.RUN_FAILED,
    ),
    "the context does not fit": (
        _refused("validation_error", "maximum context length is 9", None),
        safe_errors.ContextWindowExceeded().public_message,
    ),
    "the provider refuses the key": (
        lambda body: httpx.Response(403, text="no"),
        safe_errors.RUN_FAILED,
    ),
    "a whole answer without its usage": (
        lambda body: _answer([*_turn("Done."), _delta({}, "stop")]),
        safe_errors.RUN_FAILED,
    ),
}


@pytest.mark.invariant("INV-COD-36")
@pytest.mark.parametrize("reason", sorted(FINAL))
def test_a_refusal_is_not_asked_again(db, make, managed, monkeypatch, reason):
    refusal, text = FINAL[reason]
    seen = _play(db, make, monkeypatch, managed, [refusal, whole("Done.")])
    if refusal is None:
        _no_credit(managed, monkeypatch)

    seen.go()

    run = _run(db, seen)
    assert (run.status, run.error) == ("failed", text)
    assert len(seen.calls) == (0 if refusal is None else 1) and seen.waited == []
    assert managed.billing.count("admit") == 1


@pytest.mark.invariant("INV-COD-36")
def test_only_a_coding_run_asks_again_and_never_after_a_fault_of_our_own(
    db, make, managed, monkeypatch
):
    from src.api.entities_api.services.message_service import MessageService

    away = BROKEN["the provider is away"]
    other = _play(db, make, monkeypatch, managed, [away], declared=False)
    other.go()
    assert _run(db, other).status == "failed"
    assert len(other.calls) == 1 and other.waited == []

    ours = _play(db, make, monkeypatch, managed, [])

    def fault(self, *args, **kwargs):
        raise ValueError("a bug of ours")

    monkeypatch.setattr(MessageService, "get_identified_messages_internal", fault)
    ours.go()
    assert _run(db, ours).status == "failed"
    assert ours.calls == [] and ours.waited == []


@pytest.mark.invariant("INV-COD-36")
def test_the_owners_cancel_ends_the_wait_and_nothing_is_asked_after_it(
    db, make, managed, monkeypatch
):
    away = BROKEN["the provider is away"]
    seen = _play(db, make, monkeypatch, managed, [away, away])

    def cancel():
        if len(seen.waited) == orchestrator_core.CALL_FAULT_WAITS[0] + 2:
            db.expire_all()
            db.get(Run, seen.bundle.run.id).status = "cancelled"
            db.commit()

    seen.on_wait = cancel
    try:
        seen.go()
    except asyncio.CancelledError:
        pass

    assert _run(db, seen).status == "cancelled"
    # the second wait was cut short, and the model was not asked a third time
    assert len(seen.calls) == 2
    assert len(seen.waited) == orchestrator_core.CALL_FAULT_WAITS[0] + 2
    assert len(seen.waited) < sum(orchestrator_core.CALL_FAULT_WAITS[:2])


@pytest.mark.invariant("INV-COD-36")
def test_a_billing_service_that_is_away_for_a_moment_ends_no_coding_run(
    db, make, managed, monkeypatch
):
    """Its deployment restarts it: the call that it did not admit is made again, as a new one."""
    seen = _play(db, make, monkeypatch, managed, [whole(LOOK, LS)])
    post, failed = managed.billing.post, []

    async def away_once(what, body):
        if what == "admit" and not failed:
            failed.append(body["attempt_id"])
            raise call_faults.ProviderFault("Managed billing unavailable.")
        return await post(what, body)

    monkeypatch.setattr(managed.billing, "post", away_once)

    said = seen.go()

    assert _run(db, seen).status == "completed", said
    assert _ran(seen) == ["ls"]
    assert failed[0] not in {
        body["attempt_id"] for what, body in managed.billing.calls if what == "settle"
    }


@pytest.mark.invariant("INV-COD-36")
def test_a_billing_service_that_stays_away_ends_a_coding_run(
    db, make, managed, monkeypatch
):
    """Without its admission nothing is asked of the provider. The Run's owner is told whose fault
    it was: another model would not help."""
    seen = _play(db, make, monkeypatch, managed, [whole(LOOK, LS)] * 5)
    post, failed = managed.billing.post, []

    async def away(what, body):
        if what == "admit":
            failed.append(body["attempt_id"])
            raise call_faults.ProviderFault("Managed billing unavailable.")
        return await post(what, body)

    monkeypatch.setattr(managed.billing, "post", away)
    said = seen.go()

    _failed_for(db, seen, "BILLING_AWAY")
    assert (len(set(failed)), len(seen.calls), _ran(seen)) == (4, 0, [])
    assert safe_errors.BILLING_AWAY in said


@pytest.mark.invariant("INV-COD-36", "INV-COD-38")
def test_a_billing_service_that_fails_at_the_last_step_is_named(
    db, make, managed, monkeypatch
):
    """The Run has no step for another try."""
    script = [whole(LOOK, LS), whole("All is done.")]
    seen = _play(db, make, monkeypatch, managed, script, steps=2)
    post, asked_for = managed.billing.post, []

    async def away_at_last(what, body):
        asked_for.append(what)
        if what == "admit" and asked_for.count(what) == 2:
            raise call_faults.ProviderFault("Managed billing unavailable.")
        return await post(what, body)

    monkeypatch.setattr(managed.billing, "post", away_at_last)
    seen.go()

    _failed_for(db, seen, "BILLING_AWAY")
    assert (len(seen.calls), seen.waited, _ran(seen)) == (1, [], ["ls"])
    assert asked_for.count("admit") == 2


@pytest.mark.invariant("INV-COD-36", "INV-INF-09")
def test_a_reply_that_is_not_settled_is_used_and_not_bought_again(
    db, make, managed, monkeypatch
):
    """The reply came whole, with its usage. The Run goes on with it, and its hold stays for the
    billing service to settle from that record."""
    script = [whole(LOOK, LS), whole("All is done.")]
    seen = _play(db, make, monkeypatch, managed, script, steps=2)
    post, asked_for = managed.billing.post, []

    async def no_settlement(what, body):
        asked_for.append(what)
        if what == "settle":
            raise call_faults.ProviderFault("Managed billing unavailable.")
        return await post(what, body)

    monkeypatch.setattr(managed.billing, "post", no_settlement)
    said = seen.go()

    assert _run(db, seen).status == "completed", said
    assert "All is done." in said
    assert (len(seen.calls), seen.waited, _ran(seen)) == (2, [], ["ls"])
    assert (asked_for.count("settle"), asked_for.count("reject")) == (2, 0)


@pytest.mark.invariant("INV-COD-36")
def test_a_reply_that_cannot_be_stored_is_not_bought_again(
    db, make, managed, monkeypatch
):
    """The Run ends: a fault of the platform's own store asks nothing more of the model, at a
    step behind which there are others too."""
    from src.api.entities_api.services.message_service import MessageService

    script = [whole(LOOK, LS), whole("All is done.")]
    seen = _play(db, make, monkeypatch, managed, script, steps=9)
    save, tries = MessageService.save_assistant_message_chunk, []

    def gone_at_the_end(self, *args, **kwargs):
        if str(kwargs.get("content")).startswith("All is done."):
            tries.append(1)
            raise OperationalError("INSERT", {}, Exception("the connection was lost"))
        return save(self, *args, **kwargs)

    monkeypatch.setattr(MessageService, "save_assistant_message_chunk", gone_at_the_end)
    said = seen.go()

    assert _run(db, seen).status == "failed", said
    assert (len(seen.calls), seen.waited, tries) == (2, [], [1])
    assert "All is done." in said


@pytest.mark.invariant("INV-CNV-11")
def test_a_reply_outlasts_a_short_fault_of_the_store(db, make, managed, monkeypatch):
    """The Run goes on as if nothing had happened: its answer is stored once and shown, and the
    model is not asked again."""
    from src.api.entities_api.services import message_service

    script = [whole(LOOK, LS), whole("All is done.")]
    seen = _play(db, make, monkeypatch, managed, script, steps=9)
    real, lost = message_service.SessionLocal, []

    def session():
        opened = real()
        commit = opened.commit

        def faltering():
            done = [
                row for row in opened.new if str(row.content).startswith("All is done.")
            ]
            if done and not lost:
                lost.append(1)
                raise OperationalError("COMMIT", {}, Exception("the connection was lost"))
            commit()

        opened.commit = faltering
        return opened

    monkeypatch.setattr(message_service, "SessionLocal", session)
    monkeypatch.setattr(message_service, "_SAVE_WAITS", (0, 0))
    said = seen.go()
    kept = [
        row for row in _thread(db, seen) if row.content.startswith("All is done.")
    ]

    assert (_run(db, seen).status, lost, len(kept)) == ("completed", [1], 1), said
    assert (len(seen.calls), "All is done." in said) == (2, True)


@pytest.mark.invariant("INV-COD-36")
def test_the_billing_client_says_which_failures_pass(monkeypatch, tmp_path):
    from src.api.entities_api.clients.managed_billing_bridge import (
        ManagedBillingBridge,
    )

    def post(action, answer):
        class Client(httpx.AsyncClient):
            def __init__(self, **kwargs):
                super().__init__(transport=httpx.MockTransport(answer))

        with monkeypatch.context() as patched:
            patched.setattr(httpx, "AsyncClient", Client)
            bridge = ManagedBillingBridge("https://billing.example.invalid", "a" * 64)
            with pytest.raises(RuntimeError) as failed:
                asyncio.run(bridge._post(action, {}))
        return failed.value

    def says(status, text="x"):
        return lambda request: httpx.Response(status, text=text)

    for passes, action, answer in (
        (True, "admit", says(502)),
        (True, "admit", says(429)),
        (True, "admit", says(200, "<html>")),
        (True, "admit", _raises(httpx.ConnectError("refused"))),
        (True, "settle", _raises(httpx.ReadTimeout("late"))),
        # a conflict at the settlement is about its own attempt, one at the admission a refusal
        (True, "settle", says(409)),
        (False, "admit", says(409)),
        (False, "admit", says(402)),
        (False, "admit", says(403)),
        (False, "settle", says(422)),
    ):
        error = post(action, answer)
        assert call_faults.is_passing(error) is passes, (action, error)
        if not isinstance(error, safe_errors.InsufficientManagedCredit):
            assert str(error) == "Managed billing unavailable."


@pytest.mark.invariant("INV-COD-36", "INV-INF-09")
@pytest.mark.parametrize("fault", ["the provider is busy", "the connection fails"])
def test_a_run_holds_no_credit_for_the_tries_that_were_not_served(
    db, make, managed, monkeypatch, fault
):
    """Each try reserves what the longest reply may cost. Three that a busy provider turned away
    left three such holds beside the one that was settled."""
    seen = _play(
        db, make, monkeypatch, managed, [*[BROKEN[fault]] * 3, whole("Done.")]
    )

    client = seen.go()

    assert _run(db, seen).status == "completed", client
    held = [body["attempt_id"] for done, body in managed.billing.calls if done == "admit"]
    freed = [body["attempt_id"] for done, body in managed.billing.calls if done == "reject"]
    paid = [body["attempt_id"] for done, body in managed.billing.calls if done == "settle"]
    assert len(held) == 4 and freed == held[:3] and paid == held[3:]


@pytest.mark.invariant("INV-COD-36")
def test_every_answer_that_the_stream_reader_refuses_may_be_asked_for_again():
    """The proofs above break a stream in the ways that a provider does; the reader refuses more
    (a frame that is no object, a call that changes its id), and each is the same to a Run.
    """
    from src.api.entities_api.clients import delta_normalizer

    tree = ast.parse(Path(delta_normalizer.__file__).read_text(encoding="utf-8"))
    reader = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "async_iter_deltas"
    )
    raised = [
        ast.unparse(node.exc.func)
        for node in ast.walk(reader)
        if isinstance(node, ast.Raise) and node.exc is not None
    ]
    assert len(raised) >= 17
    # an error that the stream reports is an answer that broke off once a part of one had come
    either = "BrokenAnswer if answer.began else ProviderFault"
    assert set(raised) == {"BrokenAnswer", "not_whole", either}
    for reason in (*call_faults.BROKEN_OFF, "a word that nobody knows"):
        assert isinstance(call_faults.not_whole(reason), call_faults.BrokenAnswer)


@pytest.mark.invariant("INV-COD-36")
def test_a_fault_is_one_of_an_answer_once_a_part_of_it_has_come():
    """This decides who pays for asking again: nobody has to pay for an answer that never began."""
    part, reports = _delta({"content": "a"}), {"error": {"message": "h-31"}}
    passes, ours = httpx.ReadError("reset by h-31"), ValueError("a bug of ours")

    def read(*frames, fault):
        async def stream():
            for frame in frames:
                yield frame
            raise fault

        async def go():
            return [frame async for frame in call_faults.AnswerFrames(stream())]

        with pytest.raises(Exception) as failed:
            asyncio.run(go())
        return failed.value

    for before in ([], [reports]):
        assert read(*before, fault=passes) is passes
    for before in ([part], [part, reports], [reports, part]):
        broken = read(*before, fault=passes)
        assert type(broken) is call_faults.BrokenAnswer and broken.__cause__ is passes
        assert "h-31" not in str(broken)
        # a refusal and a fault of our own stay what they are, and end the Run
        assert read(*before, fault=ours) is ours


@pytest.mark.invariant("INV-COD-36")
def test_a_failure_passes_only_when_it_says_nothing_about_the_request():
    def answered(status):
        request = httpx.Request("POST", "https://provider.example.invalid")
        return httpx.HTTPStatusError(
            "x", request=request, response=httpx.Response(status, request=request)
        )

    passing = [answered(status) for status in (408, 409, 425, 429, 500, 502, 503, 529)]
    passing += [
        httpx.ReadTimeout("x"),
        httpx.RemoteProtocolError("x"),
        call_faults.ProviderFault("x"),
        call_faults.BrokenAnswer("x"),
    ]
    final = [answered(status) for status in (400, 401, 402, 403, 404, 413, 422)]
    final += [
        ValueError("x"),
        RuntimeError("x"),
        TimeoutError(),
        safe_errors.SafeError("x"),
        safe_errors.InsufficientManagedCredit(),
        asyncio.CancelledError(),
    ]
    assert [call_faults.is_passing(e) for e in passing] == [True] * len(passing)
    assert [call_faults.is_passing(e) for e in final] == [False] * len(final)


# --- INV-COD-37: the platform's own time between two calls ---------------------------------------


@pytest.mark.invariant("INV-COD-37")
def test_a_coding_run_goes_from_a_result_to_its_next_call_at_once(
    db, make, managed, monkeypatch
):
    """GAP-83: half a second passed after every turn, in Runs of a hundred turns, for nothing."""
    coding = _play(
        db, make, monkeypatch, managed, [whole(LOOK, LS), whole(FOUND, CAT)]
    )
    coding.go()
    assert _run(db, coding).status == "completed"
    assert _ran(coding) == ["ls", "cat cart.py"]
    assert not any(coding.slept)

    # the proof sees such a pause: the turns of any other Run still have it
    other = _play(db, make, monkeypatch, managed, [whole(LOOK, LS)], declared=False)
    other.go()
    assert len(other.calls) == 2 and len([s for s in other.slept if s]) == 1


@pytest.mark.invariant("INV-COD-37")
@pytest.mark.invariant("INV-RUN-08")
@pytest.mark.parametrize("family", sorted(condensing.FAMILIES))
def test_each_call_begins_with_all_that_the_call_before_it_was_sent(
    db, make, managed, monkeypatch, family
):
    """GAP-85: the first line of each context was the time of the call, to the second, so no
    prompt cache of any provider or model server could serve one call after another. GAP-87: from
    the middle of the budget on the newest result ended with a line that the next call took away
    again, and a host that serves only what begins with a whole earlier request served nothing."""
    from src.api.entities_api.orchestration.mixins import context_mixin

    class Clock(datetime):
        """Every look at it finds an hour gone."""

        looks = 0

        @classmethod
        def now(cls, tz=None):
            cls.looks += 1
            return datetime(2026, 1, 1, tzinfo=tz) + timedelta(hours=cls.looks)

    def grows(calls):
        for earlier, later in zip(calls, calls[1:]):
            sent = earlier["messages"]
            assert later["messages"][: len(sent)] == sent
            assert len(later["messages"]) > len(sent)
            assert later.get("tools") == earlier.get("tools")

    monkeypatch.setattr(context_mixin, "datetime", Clock)
    busy = BROKEN["the provider is busy"]
    script = [whole(LOOK, LS), whole(FOUND, CAT), busy, whole(None, LS)]
    seen = _play(db, make, monkeypatch, managed, script, family=family, steps=6)
    seen.go()

    assert _run(db, seen).status == "completed" and len(seen.calls) == 5
    # the call that broke off has no reply, so nothing goes back with what it was sent
    answered = [call for at, call in enumerate(seen.calls) if at != 2]
    grows(answered)
    last = [m for m in answered[-1]["messages"] if m["role"] == "tool"]
    assert [_of_steps(m["content"]) for m in last] == [[], [_left(3, 6)], [_left(2, 6)]]
    # what stands still is the time at which the Run began, as its record has it, or the hour of
    # it, where the host may serve the start of a request again (INV-RUN-08)
    began = datetime.fromtimestamp(
        db.get(Run, seen.bundle.run.id).started_at, timezone.utc
    )
    hour = f"between {began.hour:02d}:00 and {began.hour + 1:02d}:00 UTC"
    said = f"{began:%Y-%m-%d %H:%M:%S} UTC" if family == "qwen" else f"{began:%Y-%m-%d}, {hour}"
    head = seen.calls[-1]["messages"][0]["content"]
    if family == "kimi":  # its worker says the start to the second, in a part after all else
        assert head[-1]["text"] == f"Run started at: {began:%Y-%m-%d %H:%M:%S} UTC"
    else:  # the clock is the last line: what stands before it is the same for every Run
        assert head.endswith(f"Today's date and time: {said}")

    # every builder of a system message takes the clock from the one place that knows the Run
    source = Path(context_mixin.__file__).read_text(encoding="utf-8")
    assert source.count("datetime.now(") == 1
    assert source.count("self._runtime_timestamp(),") >= 6

    # the calls of any other Run grow in the same way
    other = _play(
        db, make, monkeypatch, managed, script[:2], family=family, declared=False
    )
    other.go()
    assert len(other.calls) == 3 and Clock.looks == 0
    grows(other.calls)


@pytest.mark.invariant("INV-COD-37")
def test_the_clients_that_live_for_one_call_share_the_trust_store_of_their_process(
    monkeypatch,
):
    """GAP-83: httpx reads the certificate authorities again for a client that is given none, 30
    to 50 milliseconds on the event loop, and each call of a coding Run made four such clients."""
    from sandbox.services import core_artifacts
    from src.api.entities_api.clients.managed_billing_bridge import (
        ManagedBillingBridge,
    )

    trusted = []

    class Client(httpx.AsyncClient):
        def __init__(self, *, verify=True, **kwargs):
            trusted.append(verify)
            away = httpx.MockTransport(lambda request: httpx.Response(503))
            super().__init__(verify=verify, transport=away, **kwargs)

    fresh = httpx.create_ssl_context(trust_env=False)
    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.setenv("ADMIN_API_KEY", "ea_the-service")
    monkeypatch.setenv("SANDBOX_SERVER_URL", "http://sandbox.example.invalid")
    bridge = ManagedBillingBridge("https://billing.example.invalid", "a" * 64)

    async def one_call():
        with pytest.raises(RuntimeError):
            await bridge._post("admit", {})
        with pytest.raises(RuntimeError):
            await bridge._post("settle", {})
        with pytest.raises(ValueError):
            async for _ in coding_tool.stream_call("token", "terminal", {}):
                pass
        async with core_artifacts._connection():
            pass

    asyncio.run(one_call())
    asyncio.run(one_call())
    assert len(trusted) == 8
    # Core and the sandbox service are two processes, with a store each
    in_core = [context for at, context in enumerate(trusted) if at % 4 != 3]
    in_sandbox = trusted[3::4]
    for shared, *others in (in_core, in_sandbox):
        assert all(context is shared for context in others)
        # shared, and as strict as the one that httpx makes for a client of its own
        assert isinstance(shared, ssl.SSLContext)
        assert (shared.verify_mode, shared.check_hostname) == (ssl.CERT_REQUIRED, True)
        assert shared.minimum_version == fresh.minimum_version
        assert shared.cert_store_stats() == fresh.cert_store_stats()


# --- INV-COD-38: the steps of a task -------------------------------------------------------------


def _left(left, budget):
    return f"[steps left: {left} of {budget}, this reply included]"


def _close(left, budget):
    return (
        f"[steps left: {left} of {budget}, this reply included; do what is still missing, "
        "check it, then reply without a tool call]"
    )


LAST = (
    "[last step: the result of a tool call would not reach you; reply with what is done, how "
    "you checked it and what is still open]"
)


def _of_steps(text):
    """The lines of a result that speak of the Run's steps."""
    marks = ("[steps left:", "[last step:")
    return [line for line in (text or "").splitlines() if line.startswith(marks)]


@pytest.mark.invariant("INV-COD-38")
@pytest.mark.parametrize("family", sorted(condensing.FAMILIES))
def test_the_model_is_told_its_steps_and_how_a_task_ends(
    db, make, managed, monkeypatch, family
):
    """GAP-84: nobody told the model that it had a budget, or that a reply without a call ends
    the task; it went on checking work that was done until the budget ended the Run as failed."""
    script = [whole(LOOK, LS), whole(FOUND, CAT), *[whole(None, LS)] * 5]
    seen = _play(
        db, make, monkeypatch, managed, script, family=family, steps=len(script) + 1
    )

    said = seen.go()

    assert _run(db, seen).status == "completed", said
    assert len(seen.calls) == 8
    # every call has the same system message, which a provider's cache needs, with the budget in it
    systems = [
        [m["content"] for m in call["messages"] if m["role"] == "system"]
        for call in seen.calls
    ]
    assert systems == [systems[0]] * 8
    rule = [line for line in str(systems[0][0]).split("\n") if "Steps: " in line]
    assert len(rule) == 1 and "this task has at most 8." in rule[0]
    assert "reply without a tool call" in rule[0] and "ends the task" in rule[0]
    # from the middle of the budget on the newest result says what is left, and each goes on to
    # say it: a line that went away again would leave a prompt cache nothing to serve (GAP-87)
    told = [
        [_of_steps(m["content"]) for m in call["messages"] if m["role"] == "tool"]
        for call in seen.calls
    ]
    lines = [[], [], [], [_left(4, 8)], [_left(3, 8)], [_close(2, 8)], [LAST]]
    assert told == [lines[:results] for results in range(8)]
    newest = [m for m in seen.calls[-1]["messages"] if m["role"] == "tool"][-1]
    assert newest["content"].endswith("\n" + LAST)
    for earlier, later in zip(seen.calls, seen.calls[1:]):
        assert later["messages"][: len(earlier["messages"])] == earlier["messages"]
    # it is said to the model alone: the thread holds what the tool answered, the client saw that
    assert not any(_of_steps(m.content) for m in _thread(db, seen))
    assert "steps left" not in said and "last step" not in said
    # the request of the last step is like the ones before it: a host that is told to allow no call
    # leaves the tools out of what it reads, and then serves nothing from its cache (E103)
    assert [call["tool_choice"] for call in seen.calls] == ["auto"] * 8
    assert [call["tools"] for call in seen.calls] == [seen.calls[0]["tools"]] * 8


@pytest.mark.invariant("INV-COD-38")
@pytest.mark.invariant("INV-RUN-08")
def test_a_later_run_is_told_its_own_steps_and_none_of_an_earlier_one(
    db, make, managed, monkeypatch
):
    """The lines that an earlier Run was told say nothing of the present one, so they go, and its
    first call is not served what the last Run stored. From there on its calls grow as well."""
    script = [whole(None, LS), whole(None, CAT), whole(None, LS)]
    first = _play(db, make, monkeypatch, managed, script, steps=4)
    first.go()
    again = _play(db, make, monkeypatch, managed, script, steps=4, after=first)
    again.go()

    assert _run(db, first).status == _run(db, again).status == "completed"
    results = [
        [_of_steps(m["content"]) for m in seen.calls[-1]["messages"] if m["role"] == "tool"]
        for seen in (first, again)
    ]
    own = [[], [_left(2, 4)], [LAST]]
    assert results == [own, [[], [], [], *own]]
    for earlier, later in zip(again.calls, again.calls[1:]):
        assert later["messages"][: len(earlier["messages"])] == earlier["messages"]


@pytest.mark.invariant("INV-COD-38")
def test_each_result_goes_on_to_say_what_the_reply_after_it_was_told():
    def item(name, role, *calls, **more):
        payload = {"role": role, "content": f"words of {name}"}
        if role == "assistant":
            payload["tool_calls"] = [
                json.loads(condensing._call_envelope(call, "terminal", {"command": "x"}))[0]
                for call in calls
            ]
        elif calls:
            (payload["tool_call_id"],) = calls
        return condensation.Item(name, role, payload, **more)

    items = [
        item("u0", "user"),
        item("a1", "assistant", "c2", "c3"),  # step 5: no result was there to say so
        item("t2", "tool", "c2"),
        item("t3", "tool", "c3"),
        item("u4", "user", steering=True),  # the owner's words stay the owner's
        item("a5", "assistant", "c6"),  # step 6
        item("t6", "tool", "c6"),
    ]
    say = "[step {}]".format
    turn, never = condensation.Turn, None
    lines = condensation.with_platform_lines
    told = lines(items, {"a1": turn(5), "a5": turn(6)}, turn(7), say, never)
    assert [i.line for i in told] == [None, None, None, say(6), None, None, say(7)]
    # a step without a line, one that is not known, and a context outside a Run's loop
    quiet = lines(items, {"a1": turn(5)}, None, lambda step: None, never)
    assert [i.line for i in quiet] == [None] * 7 == [i.line for i in items]
    assert lines(items[:2], {"a1": turn(5)}, turn(6), say, never) == items[:2]

    # it stands at the end of what is sent, and is no part of what the tool answered
    assert told[3].sent()["content"] == f"words of t3\n{say(6)}"
    assert told[3].payload == items[3].payload and told[2].sent() == items[2].payload
    system = {"role": "system", "content": "s"}
    whole_thread = condensation.Conversation(told, condensation.State())
    sent = [m["content"] for m in whole_thread.build(system)]
    assert [say(6) in text for text in sent].index(True) == 4 and sent[7].endswith(say(7))
    assert sum("[step" in text for text in sent) == 2
    # a masked result says how long the output was, and a summary what it was
    masked = condensation.Conversation(told, condensation.State(mask_id="t6"))
    hidden = [m["content"] for m in masked.build(system)]
    assert "omitted" in hidden[4] and "[step" not in json.dumps(hidden[:5])
    text = whole_thread.transcript([unit for unit in whole_thread.units if unit.tool])
    assert "words of t3" in text and "words of t6" in text and "[step" not in text


EDIT = ("terminal", {"command": "sed -i s/a/b/ cart.py"})


@pytest.mark.invariant("INV-COD-38", "INV-COD-37")
def test_a_run_that_changes_no_file_for_many_steps_is_reminded_of_it(
    db, make, managed, monkeypatch
):
    after = coding_tool.REMIND_AFTER
    turns = [whole(None, CAT)] * (after + 2) + [whole(None, EDIT)]
    turns += [whole(None, LS)] * (after + 1)
    seen = _play(db, make, monkeypatch, managed, turns)
    seen.go()
    assert _run(db, seen).status == "completed"

    line = coding_tool.NO_CHANGE.format(idle=after)
    ends = [str(body["messages"][-1]["content"]) for body in seen.calls]
    # said once when so many steps have changed nothing, and again when that is so once more
    assert [n for n, text in enumerate(ends) if text.endswith(line)] == [
        after,
        2 * after + 3,
    ]
    # it stays at the result that first said it: each call begins with all that the last one had
    for early, late in zip(seen.calls, seen.calls[1:]):
        before = early["messages"]
        assert late["messages"][: len(before)] == before
    # it is the platform's word to the model: nothing of it is stored
    assert not any("no change of a file" in str(m.content) for m in _thread(db, seen))


@pytest.mark.invariant("INV-COD-38")
def test_the_reminder_counts_the_turns_since_the_last_change_of_this_run():
    def exchange(n, command, tool="terminal"):
        call = {
            "id": f"c{n}",
            "type": "function",
            "function": {"name": tool, "arguments": json.dumps({"command": command})},
        }
        return [
            condensation.Item(
                f"a{n}", "assistant", {"role": "assistant", "tool_calls": [call]}
            ),
            condensation.Item(
                f"t{n}",
                "tool",
                {"role": "tool", "tool_call_id": f"c{n}", "content": "x"},
            ),
        ]

    def told(commands, **more):
        items = [item for n, args in enumerate(commands) for item in exchange(n, *args)]
        turns = {f"a{n}": condensation.Turn(n + 1) for n in range(len(commands))}
        turns = {name: turn for name, turn in turns.items() if name not in more}
        now = condensation.Turn(len(commands) + 1)
        nothing = lambda *_: None  # noqa: E731
        lines = condensation.with_platform_lines(
            items, turns, now, nothing, nothing, "idle {}".format
        )
        return [item.line for item in lines if item.role == "tool"]

    look, change, edit = ("ls",), ("echo x > a.py",), ("create", "file_editor")
    assert told([look, look, look]) == ["idle 1", "idle 2", "idle 3"]
    assert told([look, change, look, edit, look]) == [
        "idle 1", "idle 0", "idle 1", "idle 0", "idle 1"
    ]  # fmt: skip
    # a turn of an earlier Run of the thread says nothing of this one
    assert told([look, look, look], a0=None) == ["idle 0", "idle 1", "idle 2"]
    # both lines stand at the same result, each on its own
    both = condensation.with_platform_lines(
        exchange(0, "ls"),
        {"a0": condensation.Turn(1)},
        condensation.Turn(2),
        "step {}".format,
        lambda *_: None,
        "idle {}".format,
    )
    assert both[1].sent()["content"] == "x\nidle 1\nstep 2"


@pytest.mark.invariant("INV-COD-38")
@pytest.mark.parametrize(
    ("mode", "reminded"), [("build", True), ("approve", True), ("plan", False)]
)
def test_the_reminder_is_for_runs_that_may_change_something(
    db, make, managed, monkeypatch, mode, reminded
):
    monkeypatch.setitem(condensing.DECLARED, "mode", mode)
    view = ("file_editor", {"command": "view", "path": "/workspace/cart.py"})
    turns = [whole(None, view)] * (coding_tool.REMIND_AFTER + 1)
    seen = _play(db, make, monkeypatch, managed, turns)
    seen.go()
    assert _run(db, seen).status == "completed"
    assert ("no change of a file" in json.dumps(seen.calls[-1])) is reminded


@pytest.mark.invariant("INV-COD-38")
def test_the_reminder_names_the_steps_and_asks_for_no_change_where_none_is_needed():
    assert [coding_tool.no_change_line(n) for n in (0, 1, 11, 13)] == [None] * 4
    assert "last 12 steps" in coding_tool.no_change_line(12)
    assert "last 24 steps" in coding_tool.no_change_line(24)
    assert "if not, reply" in coding_tool.no_change_line(12)


@pytest.mark.invariant("INV-COD-38")
@pytest.mark.parametrize(
    ("command", "changes"),
    [
        ("sed -i 's/a/b/' cart.py", True),
        ("cd src && sed -E -i.bak 's/a/b/' cart.py", True),
        ("perl -0pi -e 's/a/b/' cart.py", True),
        ("cat > src/new.py <<'PY'\nx = 1\nPY", True),
        ("echo x >> notes.md", True),
        ('printf x > "$DIR/a.py"', True),
        ("git apply fix.patch", True),
        ("patch -p1 < fix.patch", True),
        ("python - <<'PY'\np.write_text(s)\nPY", True),
        ("python -c \"open('a.py', 'w').write(s)\"", True),
        ("ls | tee src/list.txt", True),
        # what looks, runs or writes elsewhere
        ("sed -n '1,20p' cart.py", False),
        ("grep -rn 'x -> y' src 2>/dev/null | head", False),
        ("python -m pytest -q 2>&1 | tail -5", False),
        ("git merge-base --is-ancestor a b; git log -3 --format='%h > %s'", False),
        ("cat > /tmp/try.py <<'PY'\nprint(1)\nPY\npython /tmp/try.py", False),
        ("python -c \"import sys; sys.stdout.write('x')\"", False),
        ("awk '$1 > 5' numbers", False),
    ],
)
def test_a_command_that_shows_a_change_of_a_file_is_seen_as_one(command, changes):
    assert coding_tool.changes_a_file("terminal", {"command": command}) is changes


@pytest.mark.invariant("INV-COD-38")
def test_an_edit_of_the_editor_is_a_change_and_a_view_or_nothing_is_none():
    for command in ("create", "str_replace", "insert", "undo_edit"):
        assert coding_tool.changes_a_file("file_editor", {"command": command})
    assert not coding_tool.changes_a_file("file_editor", {"command": "view"})
    for odd in (None, {}, {"command": None}, "ls", {"command": ["sed -i x a.py"]}):
        assert not coding_tool.changes_a_file("terminal", odd), odd


@pytest.mark.invariant("INV-COD-38")
def test_the_calls_of_a_message_are_read_as_data_and_as_text():
    call = {"name": "terminal", "arguments": {"command": "ls"}}
    nested = {
        "id": "c",
        "type": "function",
        "function": {**call, "arguments": '{"command": "ls"}'},
    }
    for payload in (
        {"role": "assistant", "tool_calls": [nested]},
        {"role": "assistant", "content": f"I look. <fc>{json.dumps(call)}</fc>"},
    ):
        assert condensation.calls_of(payload) == [("terminal", {"command": "ls"})]
    # what is no call, or no object, is none; a user's text is never one
    assert (
        condensation.calls_of(
            {"role": "user", "content": f"<fc>{json.dumps(call)}</fc>"}
        )
        == []
    )
    odd = {"function": {"name": "terminal", "arguments": "{no json"}}
    assert condensation.calls_of({"role": "assistant", "tool_calls": [odd]}) == [
        ("terminal", {})
    ]


@pytest.mark.invariant("INV-COD-38")
def test_how_to_work_is_told_where_files_may_change_and_names_no_need_to():
    for mode in ("build", "approve"):
        block = coding_tool.instructions({"mode": mode, "environment": "standard"})
        assert coding_tool.HOW_TO_WORK in block and coding_tool.HABITS not in block
    plan = coding_tool.instructions({"mode": "plan", "environment": "standard"})
    assert coding_tool.HABITS in plan and "How to work" not in plan
    for part in (
        "a small change early",
        "finished fix",
        "worked before",
        "short list",
        "A question or a review needs no change",
    ):
        assert part in coding_tool.HOW_TO_WORK, part


@pytest.mark.invariant("INV-COD-38", "INV-COD-39")
def test_the_step_of_a_turn_is_the_engines_word_and_of_one_run(db, make, managed, monkeypatch):
    from src.api.entities_api.services.message_service import MessageService

    seen = _play(db, make, monkeypatch, managed, [whole(LOOK, LS), whole(None, CAT)])
    seen.go()
    thread, run = seen.bundle.thread.id, seen.bundle.run.id
    rows = MessageService().get_identified_messages_internal

    def turns(run_id):
        return [turn for *_, turn, _ in rows(thread, run_id=run_id)]

    first, second = condensation.Turn(1), condensation.Turn(2)
    assert turns(run) == [None, first, None, second, None, None]
    assert turns(None) == turns("run_other") == [None] * 6
    # what a client writes into a message's metadata, or what is no step, is none
    turn_of, kept = condensation.turn_of, {condensation.NOTE_KEY: {"step": 3}}
    assert turn_of("assistant", run, kept) == condensation.Turn(3)
    assert turn_of("assistant", None, kept) is turn_of("user", run, kept) is None
    for odd in (0, -1, True, "3", 2.0, None):
        assert turn_of("assistant", run, {condensation.NOTE_KEY: {"step": odd}}) is None
    for odd in (None, [], {condensation.NOTE_KEY: 3}, {}):
        assert turn_of("assistant", run, odd) is None
    # nor is anything but a step and a reason a reply before it that did not end the Run
    for odd in (None, "x", [[1]], [["1", "cut_off"]], [[0, "cut_off"]], [[1, 2]], ["ab"]):
        kept = {condensation.NOTE_KEY: {"step": 3, "went_on": odd}}
        assert turn_of("assistant", run, kept) == condensation.Turn(3), odd
    kept = {condensation.NOTE_KEY: {"step": 3, "went_on": [[2, "cut_off"], [None, "x"]]}}
    assert turn_of("assistant", run, kept) == condensation.Turn(3, ((2, "cut_off"),))


@pytest.mark.invariant("INV-COD-38")
@pytest.mark.parametrize("family", sorted(condensing.FAMILIES))
def test_the_owners_budget_ends_a_coding_run(db, make, managed, monkeypatch, family):
    script = [whole(LOOK, LS), *[whole(None, CAT)] * 5]
    seen = _play(db, make, monkeypatch, managed, script, family=family, steps=3)

    seen.go()

    run = _run(db, seen)
    assert (run.status, run.error) == ("failed", "Maximum conversation turns exceeded")
    # a model that calls a tool at the last step all the same has nothing run by it
    assert len(seen.calls) == 3 and _ran(seen) == ["ls", "cat cart.py"]
    answers = [m.content for m in _thread(db, seen) if m.role == "tool"]
    assert len(answers) == 3 and answers[-1] == coding_tool.TEXT_NO_STEP
    # the Run's record, which its owner reads the progress from, has the budget that counts
    started = condensing._events(
        db, seen.bundle.thread.id, types=(condensing.v.SESSION_STARTED,)
    )
    assert [event.details["turn_budget"] for event in started] == [3]


#: What a model may do at the last step but say what is done.
NO_WORD = {
    "it calls a tool": whole(None, LS),
    "it calls one beside its words": whole("All is done, I look once more.", LS),
}
DECLINES = _delta({"refusal": "I can not help with that."})
#: What may come there of a reply that is none, and what the Run says of it.
NO_REPLY = {
    "it says nothing": (whole(None), "EMPTY_REPLY"),
    "its reply is cut off": (whole("I have done", finish="length"), "REPLY_CUT_OFF"),
    "its reply breaks off": (BROKEN["the connection breaks off"], "REPLY_BROKEN"),
    "its limit has another name": (whole("I", finish="MAX_TOKENS"), "REPLY_CUT_OFF"),
    "its reply is held back": (whole("I", finish="content_filter"), "REPLY_WITHHELD"),
    "it declines in a field of its own": (
        lambda body: _answer([DECLINES, _delta({}, "stop"), _usage(body)]),
        "REPLY_WITHHELD",
    ),
    "its provider is away": (BROKEN["the provider is away"], "MODEL_AWAY"),
}


@pytest.mark.invariant("INV-COD-38", "INV-COD-41")
@pytest.mark.parametrize("does", sorted(NO_WORD))
def test_work_that_no_reply_calls_done_ends_for_its_steps(
    db, make, managed, monkeypatch, does
):
    """That what is there works says nothing of what is still missing, and only the model can say
    that nothing is."""
    script = [whole(LOOK, LS), whole(FOUND, CAT), NO_WORD[does]]
    seen = _play(db, make, monkeypatch, managed, script, steps=3)

    said = seen.go()

    run = _run(db, seen)
    assert (run.status, run.error) == ("failed", "Maximum conversation turns exceeded")
    assert len(seen.calls) == 3 and _ran(seen) == ["ls", "cat cart.py"]
    # nor was the client told on the way that the Run was done
    frames = [json.loads(f[6:]) for f in said.split("\n") if f.startswith("data: {")]
    assert not [f for f in frames if f.get("status") == "complete"]


@pytest.mark.invariant("INV-COD-36", "INV-COD-38", "INV-COD-39", "PI-13")
@pytest.mark.parametrize("what", sorted(NO_REPLY))
def test_a_last_step_without_a_reply_says_what_went_wrong(
    db, make, managed, monkeypatch, what
):
    """It named the budget, so an owner raised that and met the same fault again."""
    answer, reason = NO_REPLY[what]
    script = [whole(LOOK, LS), whole(FOUND, CAT), answer]
    seen = _play(db, make, monkeypatch, managed, script, steps=3)

    said = seen.go()

    _failed_for(db, seen, reason)
    assert f'"type": "error", "content": "{getattr(safe_errors, reason)}"' in said
    assert (len(seen.calls), seen.waited) == (3, [])
    assert _ran(seen) == ["ls", "cat cart.py"]


@pytest.mark.invariant("INV-COD-41")
@pytest.mark.parametrize("checked", [False, True], ids=["nothing to check", "checked"])
@pytest.mark.parametrize("family", sorted(condensing.FAMILIES))
def test_the_reply_that_ends_a_coding_run_is_read_by_its_client_once(
    db, make, managed, monkeypatch, family, checked
):
    """A managed worker may hold a reply's words back until its turn ends, and the turn of a reply
    that is kept for the look at the change ends in the engine."""
    checks = importlib.import_module("test_coding_check")
    call = ("terminal", checks.EDIT[2]) if checked else LS
    script = [whole(None, call), whole("All is done.")]
    seen = _play(db, make, monkeypatch, managed, script, family=family)
    if checked:
        # with a line of the platform below the reply, which the client reads once too
        seen.sandbox.check = checks._checks(checks._found(ignored=["repro/data.py"]))

    said = seen.go()

    assert _run(db, seen).status == "completed", said
    last = _thread(db, seen)[-1].content
    assert last.startswith("All is done.")
    assert ("A download of this work" in last) == checked
    assert _words(said) == last


@pytest.mark.invariant("INV-COD-38")
def test_the_budget_is_the_owners_within_what_the_platform_gives(db, make):
    from projectdavid_common import ValidationInterface

    from src.api.entities_api.services.runs_service import RunService

    def budget(asked, *, declared=True):
        bundle = condensing._bundle(
            db, make, model=condensing.QWEN, declared=declared
        )
        bundle.run.max_turns = asked
        db.commit()
        return coding_tool.step_budget(bundle.run.id, 200)

    # one turn is what every Assistant has whose owner asked for nothing
    asked = (None, 1, 2, 60, 200, 5_000)
    assert [budget(steps) for steps in asked] == [500, 500, 2, 60, 200, 500]
    # for a Run without the coding tool the setting stays advice (spec 014, T017)
    assert budget(3, declared=False) == 200
    assert coding_tool.step_budget("run_that_is_not_there", 200) == 200

    # the Run has the budget that its Assistant had when the Run was created, whatever follows
    bundle = condensing._bundle(db, make, model=condensing.QWEN)
    bundle.assistant.agent_mode = True
    bundle.assistant.tool_configs = [condensing.DECLARED]
    bundle.assistant.max_turns = 40
    db.commit()
    created = RunService().create_run(
        ValidationInterface.RunCreate(
            id="run_x",
            assistant_id=bundle.assistant.id,
            thread_id=make.thread(bundle.owner).id,
            created_at=0,
            expires_at=2_000_000_000,
            instructions="",
        ),
        user_id=bundle.owner.id,
    )
    bundle.assistant.max_turns = 90
    db.commit()
    assert coding_tool.step_budget(created.id, 200) == 40


@pytest.mark.invariant("INV-COD-38")
def test_the_steps_are_named_from_the_middle_of_the_budget_on():
    line = coding_tool.steps_line
    assert [line(step, 200) for step in (1, 2, 99, 100)] == [None] * 4
    assert [line(step, 200) for step in (101, 150)] == [_left(100, 200), _left(51, 200)]
    assert [line(step, 200) for step in (151, 199)] == [_close(50, 200), _close(2, 200)]
    assert [line(200, 200), line(201, 200), line(2, 2), line(1, 1)] == [LAST] * 4
    # a context that is built outside a Run's loop has no steps
    assert line(None, 200) is None and line(5, None) is None


@pytest.mark.invariant("INV-COD-38")
def test_the_line_is_counted_and_stands_in_a_result_of_the_tool_alone(db, make):
    bundle = condensing._bundle(db, make, model=condensing.QWEN)
    condensing._store(db, bundle, "user", TASK)
    condensing._store_exchange(db, bundle, 0, 600)
    condensing._store_exchange(db, bundle, 1, 600)
    # a message that the owner sent meanwhile is theirs: nothing is added to their words
    condensing._store(db, bundle, "user", "Keep the old name.")
    db.commit()
    engine = condensing._new_engine(bundle)
    condensing._prepare(engine, bundle)
    system = {"role": "system", "content": "s"}

    def context(step):
        engine._research_turn_number, engine._research_turn_ceiling = step, 60
        built = asyncio.run(engine._condensed_coding_context(system, bundle.thread.id))
        # the size that decides when the context is condensed is the size of what is sent
        sizes = engine._condensation_sent[0], engine._condensation_outcome.size_before
        assert sizes == (condensing._size(built),) * 2
        return built

    early, late = context(3), context(60)
    assert [m["role"] for m in late][-2:] == ["tool", "user"]
    assert late[-2]["content"] == early[-2]["content"] + "\n" + LAST
    assert late[:-2] + late[-1:] == early[:-2] + early[-1:]


# --- INV-COD-13 and INV-COD-37: the call that writes a summary -----------------------------------

SUMMED = "Every total was one too high. cart.py was read, and nothing is changed yet."
#: Of each family: how many stored exchanges are too much for its window, the output tokens that a
#: call for a summary may take, its effort, and the words that the summary may have. A model that
#: reasons has room for that beside the summary, as far as its cap goes.
SUMMARIES = {
    "ergo": (240, 4_096 + 16_384, "medium", "1,500"),
    "gpt_oss": (30, 16_000, "medium", "1,500"),
    # its window holds a million tokens; the test pins the vision bound to 131,072 bytes so 12
    # stored exchanges trigger condensation without storing a megabyte of fixture text
    "kimi": (12, 4_096 + 16_384, "low", "1,500"),
    "qwen": (60, 4_096, None, "1,500"),
}


def _is_summary(body):
    return condensation.SUMMARY_INSTRUCTION in body["messages"][0]["content"]


def _script(turn, rows=190):
    """A command that masking leaves whole, as long as the one that ``_store_command`` stores."""
    row = "printf 'row {} {} of the fixture data set' >> /workspace/data/s{:03d}.txt"
    lines = [row.format(turn, n, turn) for n in range(rows)]
    return "terminal", {"command": "\n".join(lines)}


@pytest.mark.invariant("INV-COD-13", "INV-INF-02")
@pytest.mark.parametrize("family", sorted(SUMMARIES))
def test_each_family_is_asked_for_a_summary_as_for_its_other_replies(
    db, make, managed, monkeypatch, family
):
    """The call for a summary is made by the worker of the Run's model. On Ergo it asked for what
    the managed transport refuses, so the oldest part of a long task was left out and nothing
    stood for it. In GPT-OSS's summary stood what the model had thought before it wrote."""
    exchanges, limit, effort, words = SUMMARIES[family]
    if family == "kimi":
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
    thought = {"reasoning_content": FOUND}
    if family == "gpt_oss":
        thought = {"content": f"<reasoning>{FOUND}</reasoning>"}
    written = [_delta(thought), *_turn(SUMMED), _delta({}, "stop")]
    script = [lambda body: _answer([*written, _usage(body)])]
    seen = _play(db, make, monkeypatch, managed, script, family=family)
    for turn in range(exchanges):
        condensing._store_command(db, seen.bundle, turn)

    client = seen.go()

    assert _run(db, seen).status == "completed", client
    asked, answered = seen.calls
    assert _is_summary(asked) and not _is_summary(answered)
    assert asked["max_completion_tokens"] == limit
    assert asked.get("reasoning_effort") == answered.get("reasoning_effort") == effort
    assert "tools" not in asked
    assert asked["messages"][0]["content"].endswith(f"in at most {words} words.")
    # it stands for what it covers, in the model's words alone, and nothing is left out
    (event,) = condensing._events(db, seen.bundle.thread.id)
    assert event.event_type == vocabulary.CONTEXT_SUMMARISED
    stored = db.get(Message, event.details["summary_message_id"])
    assert stored.content == condensation.summary_content(SUMMED)
    assert stored.content in json.dumps(answered["messages"], ensure_ascii=False).replace(
        "\\n", "\n"
    )
    # and it is a call of the Run, held and settled like the others
    own, other = condensing._attempts(db, seen.bundle.run)
    condensing._accounted_under_the_attempt(db, seen.bundle, [own, other])
    assert event.details["usage_attempt_id"] == own.attempt_id
    assert managed.billing.count("admit") == managed.billing.count("settle") == 2


@pytest.mark.invariant("INV-COD-13")
def test_a_summary_with_less_output_is_asked_for_in_fewer_words(
    db, make, managed, monkeypatch
):
    """A summary that is cut off is none and is paid for all the same, so the words that are
    asked for follow the output that the summary may take."""
    monkeypatch.setenv("CODING_SUMMARY_MAX_TOKENS", "2048")
    script = [lambda body: _answer([*_turn(SUMMED), _delta({}, "stop"), _usage(body)])]
    seen = _play(db, make, monkeypatch, managed, script, family="qwen")
    for turn in range(SUMMARIES["qwen"][0]):
        condensing._store_command(db, seen.bundle, turn)

    client = seen.go()

    assert _run(db, seen).status == "completed", client
    asked, _ = seen.calls
    assert _is_summary(asked)
    assert asked["max_completion_tokens"] == 2_048
    assert asked["messages"][0]["content"].endswith("in at most 750 words.")


def _condensed(db, make, managed, monkeypatch, *, summaries, steps, first=None):
    """A Run whose stored history passes the start of condensation and that adds as much again and
    again. ``summaries``: whether each call for a summary, in order, gets one; the last holds for
    those that follow. ``first``: the Run's first call to the tool, where it is another one."""
    done = []

    def answer(body):
        if _is_summary(body):
            made = summaries[min(len(done), len(summaries) - 1)]
            done.append(made)
            return (whole(SUMMED) if made else BROKEN["the provider is away"])(body)
        turn = len(seen.calls) - len(done)
        if turn > steps:
            return whole("Done.")(body)
        return whole(None, first if first and turn == 1 else _script(turn))(body)

    seen = _play(
        db, make, monkeypatch, managed, [answer] * (3 * steps + 3), family="gpt_oss"
    )
    for turn in range(21):
        condensing._store_command(db, seen.bundle, turn)
    seen.client = seen.go()
    seen.kinds = "".join("S" if _is_summary(call) else "." for call in seen.calls)
    return seen


@pytest.mark.invariant("INV-COD-13", "INV-COD-37")
def test_a_summary_that_cannot_be_made_is_not_asked_for_at_every_step(
    db, make, managed, monkeypatch
):
    """A context that a failed summary left large was over the start of condensation at the next
    call too: each step asked for a summary again, with most of a window's text, and each later
    call began with another message than the one before."""
    seen = _condensed(db, make, managed, monkeypatch, summaries=[False], steps=14)

    assert _run(db, seen).status == "completed", seen.client
    # two tries, then the context is cut to the target and has room for the steps that follow
    kinds = re.fullmatch(r"S\.S(\.{8,})S\.S\.+", seen.kinds)
    assert kinds, seen.kinds
    again = 2 + len(kinds[1]) + 1
    cuts = condensing._events(db, seen.bundle.thread.id)
    assert {event.event_type for event in cuts} == {vocabulary.CONTEXT_TRUNCATED}
    assert [event.details["turn"] for event in cuts] == [2, again]
    budget = condensation.input_budget(128_000, 16_000)
    for event in cuts:
        assert event.details["tokens_before"] > 0.8 * budget
        assert event.details["tokens_after"] <= 0.5 * budget
    # and every other call begins with all that the one before it was sent
    asked = [c["messages"] for c in seen.calls if not _is_summary(c)]
    anew = [
        n
        for n, (earlier, later) in enumerate(zip(asked, asked[1:]), start=2)
        if later[: len(earlier)] != earlier
    ]
    assert anew == [2, again]


@pytest.mark.invariant("INV-COD-13")
def test_a_summary_that_failed_once_is_asked_for_again_before_anything_is_left_out(
    db, make, managed, monkeypatch
):
    seen = _condensed(
        db, make, managed, monkeypatch, summaries=[False, True, False, True], steps=18
    )

    assert _run(db, seen).status == "completed", seen.client
    assert seen.kinds.count("S.S") == 2 and seen.kinds.count("S") == 4
    made = condensing._events(db, seen.bundle.thread.id)
    assert [event.event_type for event in made] == [vocabulary.CONTEXT_SUMMARISED] * 2
    # the second one covers the oldest exchange as well: nothing was left out before it
    second = [call for call in seen.calls if _is_summary(call)][1]
    assert "/workspace/data/f000.txt" in second["messages"][1]["content"]


@pytest.mark.invariant("INV-COD-13")
def test_a_run_goes_on_when_its_newest_exchange_alone_is_over_the_target(
    db, make, managed, monkeypatch
):
    """The cut leaves out as much as it may. That the target is not reached ends no Run whose
    context fits the window."""
    large = _script(1, rows=2_600)
    seen = _condensed(
        db, make, managed, monkeypatch, summaries=[False], steps=1, first=large
    )

    assert _run(db, seen).status == "completed", seen.client
    assert seen.kinds == "S.S."
    (cut,) = condensing._events(db, seen.bundle.thread.id)
    budget = condensation.input_budget(128_000, 16_000)
    assert 0.5 * budget < cut.details["tokens_after"] <= budget


def _sent_bytes(call):
    """A request as Core's own limit on a vision model counts it: every character that is not
    ASCII as its escape."""
    told = {"messages": call["messages"], "tools": call.get("tools") or []}
    return len(json.dumps(told, separators=(",", ":")))


@pytest.mark.invariant("INV-COD-12", "INV-COD-13")
def test_a_long_run_on_a_vision_model_stays_within_what_core_sends_it_at_once(
    db, make, managed, monkeypatch
):
    """Core sends its vision models at most MAX_ESTIMATED_INPUT_TOKENS bytes in a request, though
    their windows hold far more tokens. Pin the limit to 131,072 bytes here to exercise condensation
    with compact fixtures."""
    from src.api.entities_api.clients import managed_vision as mv

    monkeypatch.setattr(mv, "MAX_ESTIMATED_INPUT_TOKENS", 131_072)
    # Only the bound is pinned: how a message is counted stays the module's own choice.
    monkeypatch.setattr(
        condensation,
        "VISION",
        replace(
            condensation.VISION,
            most=131_072 // condensation.CHARS_PER_TOKEN - condensation.MIN_MARGIN,
        ),
    )
    words = "Ж" * 3_000  # 18,000 bytes in a request, and 1,000 tokens where characters are counted

    def answer(body):
        if _is_summary(body):
            return whole(SUMMED)(body)
        turn = sum(1 for call in seen.calls if not _is_summary(call))
        return (whole(words, LS) if turn <= 16 else whole("Done."))(body)

    seen = _play(db, make, monkeypatch, managed, [answer] * 40, family="kimi")
    for turn in range(12):  # already more than fits in a request, also for a summary
        call_id = f"call_{turn:03d}"
        envelope = condensing._call_envelope(call_id, *LS)
        condensing._store(db, seen.bundle, "assistant", envelope)
        condensing._store(db, seen.bundle, "tool", words, tool_call_id=call_id)
    db.commit()

    client = seen.go()

    assert _run(db, seen).status == "completed", client
    sizes = [_sent_bytes(call) for call in seen.calls]
    assert max(sizes) <= 131_072, sizes
    # the first call for a summary is given as much of the oldest part as a request can hold
    summaries = [n for n, call in enumerate(seen.calls) if _is_summary(call)]
    assert summaries == [0, 6, 12, 18]
    assert "were left out]" in seen.calls[0]["messages"][1]["content"][:200]
    assert sizes[0] > 100_000
    # and nothing is left out without one, whose recorded size is that of the request that follows
    events = condensing._events(db, seen.bundle.thread.id)
    assert vocabulary.CONTEXT_TRUNCATED not in {event.event_type for event in events}
    made = [e for e in events if e.event_type == vocabulary.CONTEXT_SUMMARISED]
    for event, n in zip(made, summaries, strict=True):
        assert abs(event.details["tokens_after"] * 3 - sizes[n + 1]) < 3_000


@pytest.mark.invariant("INV-INF-12", "INV-ARC-03")
@pytest.mark.parametrize("family", ["kimi", "qwen"])
def test_a_chat_that_core_does_not_send_whole_to_a_vision_model_ends_with_the_reason(
    db, make, managed, monkeypatch, family
):
    """A chat is never shortened behind its reader's back on these models. That it is longer than
    Core sends them was "an internal error", which tells nobody what to do."""
    seen = _play(db, make, monkeypatch, managed, [], family=family, declared=False)
    condensing._store(db, seen.bundle, "assistant", "Which one?")
    condensing._store(db, seen.bundle, "user", "x" * 4_000_000)
    db.commit()

    client = seen.go()

    if family != "kimi":  # every other managed model is sent what its window holds
        assert _run(db, seen).status == "completed", client
        return
    ended = _run(db, seen)
    assert ended.status == "failed"
    assert ended.error == (
        "The conversation is longer than this model is sent here: at most 4,000,000 bytes of "
        "messages and tools, each image counting as 16,384. Start a new conversation or choose "
        "another model."
    )
    assert ended.error in client and "internal" not in client
    assert seen.calls == [] and managed.billing.calls == []
