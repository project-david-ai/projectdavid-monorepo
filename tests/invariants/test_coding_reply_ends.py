"""Coding agent context (specs/016-coding-agent): INV-COD-39, how a model's reply ended and what the
Run does then; with INV-RUN-10, and with INV-COD-11, INV-COD-12, INV-COD-36 and PI-13 on every worker.

A coding Run goes on for as long as its model calls tools, and the first reply without a call ends
it. So a reply that is not a whole one must not pass for the model's last word:

* one that its limit of output tokens cut off before it called a tool is asked for again, and the
  model is told why (INV-COD-39); a call that came with it is refused (INV-COD-11);
* one that broke off is asked for again as it was, and nothing that came with it is kept or run
  (INV-COD-36);
* a call to the model that failed never leaves a completed Run, whatever the Run (INV-RUN-10).

The managed models' workers take calls as data alone. All others read them from the text, each in a
stream loop of its own, which is where they differed. The proofs play one model of every kind: the
completions route, the selector and worker that Core chooses for the model, its real client and
stream normaliser, the real engine and harness, and Core's admission of each sandbox call. Only the
provider's HTTP server, the sandbox service and the Rust parser of text calls, which this suite does
not build, are doubles.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import json
import logging
import re
import sys
import time
import types
import uuid
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from src.api.entities_api.clients import call_faults, ollama_client
from src.api.entities_api.clients import unified_async_client, vllm_raw_stream
from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.orchestration.engine import orchestrator_core
from src.api.entities_api.services import coding_condensation as condensation
from src.api.entities_api.services import coding_tool
from src.api.entities_api.services.runs_service import RunService
from src.api.entities_api.utilities import safe_errors

from invariant_support import SharedRedis

agent = importlib.import_module("test_coding_agent")
condensing = importlib.import_module("test_coding_condensation")
model_calls = importlib.import_module("test_coding_model_calls")
text_calls = importlib.import_module("test_tool_history")
managed = condensing.managed  # the managed path switched on, over a double provider

TASK = model_calls.TASK

#: One model of each worker that reads its calls from the text.
MODELS = {
    "bonsai": "together-ai/Prism-ML/Ternary-Bonsai-27B",
    "default": "together-ai/some-lab/coder-1",
    "deepseek": "together-ai/deepseek-ai/DeepSeek-V3",
    "gpt_oss": "together-ai/openai/gpt-oss-120b",
    "hermes": "together-ai/zai-org/GLM-4.6",
    "kimi": "together-ai/moonshotai/Kimi-K2-Instruct",
    "llama": "together-ai/meta-llama/Llama-3.3-70B-Instruct-Turbo",
    "nvidia": "together-ai/nvidia/Nemotron-Super",
    "ollama": "ollama/qwen3:8b",
    "qwen": "together-ai/Qwen/Qwen3-Coder",
    "servicenow": "together-ai/ServiceNow-AI/Apriel",
    "vllm": "vllm/test-org/coder",
}
WORKERS = sorted(MODELS)
#: Those whose worker offers the tools as data, so that their provider sends a call as data too. They
#: are played once more like that, for a model may still write its calls as it is told to.
AS_DATA = {f"{kind}_data": kind for kind in ("gpt_oss", "kimi", "llama", "qwen")}
MODELS |= {name: MODELS[kind] for name, kind in AS_DATA.items()}
#: The worker of DeepSeek's own API reads its calls as data alone.
MODELS["deepseek_own"] = "deepseek-ai/deepseek-flash"
#: So does the default worker in its other mode.
CALLS_ARE_DATA = {"bonsai", "deepseek_own", *AS_DATA}
#: Those whose worker keeps a turn in the thread as it was written, its calls inside the text.
KEEP_THE_TEXT = {"default", "deepseek", "nvidia", "servicenow"}
#: Those that run on the operator's own servers, without a provider's key.
LOCAL = {"ollama", "vllm"}


# --- the provider's server over a script ---------------------------------------------------------


def said(text=None, *, thinks=None, finish="stop", done=True, **more):
    """One answer of the server. ``more``: ``status`` (an HTTP error, of which it says the text),
    ``raises`` (no answer), ``broken`` (what ends the stream), ``silent`` (the rest never comes, and
    this is called with the Run), ``garbage`` (a frame that is no JSON), ``error`` (one that reports
    a failure), ``as_text`` (its calls stay text where they are due as data) and ``signs`` (its texts
    come sign by sign)."""
    fields = dict(status=200, raises=None, broken=None, silent=None, garbage="", error=None)
    fields |= dict(as_text=False, signs=False)
    return SimpleNamespace(
        **{**fields, **more}, text=text, thinks=thinks, finish=finish, done=done
    )


def call(name, **arguments):
    return f"<fc>{json.dumps({'name': name, 'arguments': arguments})}</fc>"


def shell(command):
    return call("terminal", command=command)


def _as_data(text):
    """A text's words, and its calls as the deltas of a provider that sends calls as data."""
    words, *written = (text or "").split("<fc>")
    deltas = []
    for index, block in enumerate(written):
        head, _, rest = block.removesuffix("</fc>").partition('"arguments": ')
        function = {"name": head.split('"')[3], "arguments": rest.removesuffix("}")}
        made = {"index": index, "id": f"call_{uuid.uuid4().hex[:8]}"}
        deltas.append([{**made, "type": "function", "function": function}])
    return words, [("tool_calls", delta) for delta in deltas]


def _frames(path, answer, calls_are_data=False):
    """The body of an answer in the protocol of the endpoint that was asked."""

    def pieces(text):
        return list(text or "") if answer.signs else [text] if text else []

    words = [("reasoning_content", text) for text in pieces(answer.thinks)]
    words += [("content", text) for text in pieces(answer.text)]
    if path.endswith("/api/chat"):  # Ollama
        names = {"reasoning_content": "thinking", "content": "content"}
        lines = [
            {
                "message": {"role": "assistant", "content": "", names[name]: text},
                "done": False,
            }
            for name, text in words
        ]
        last = {"message": {"role": "assistant", "content": ""}, "done": True}
        end = [{**last, "done_reason": answer.finish} if answer.finish else last]
    elif path.endswith("/chat/completions"):
        finish = answer.finish
        if calls_are_data and not answer.as_text:
            text, calls = _as_data(answer.text)
            words = [("reasoning_content", answer.thinks), ("content", text), *calls]
            finish = "tool_calls" if calls and finish == "stop" else finish
        lines = [
            {"choices": [{"index": 0, "delta": {name: text}, "finish_reason": None}]}
            for name, text in words
            if text
        ]
        end = [{"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}]
    else:  # vLLM's text completions, where a model's thoughts are text between tags
        thought = f"<think>{answer.thinks}" if answer.thinks else ""
        thought += "</think>" if answer.thinks and answer.text else ""
        lines = [
            {"choices": [{"index": 0, "text": text, "finish_reason": None}]}
            for text in pieces(thought + (answer.text or ""))
        ]
        end = [{"choices": [{"index": 0, "text": "", "finish_reason": answer.finish}]}]
    rendered = [json.dumps(line) for line in lines]
    rendered += ["{" + answer.garbage] if answer.garbage else []
    rendered += [json.dumps({"error": answer.error})] if answer.error else []
    if path.endswith("/api/chat"):
        rendered += [json.dumps(line) for line in end] if answer.done else []
        return "\n".join(rendered) + "\n"
    rendered += [json.dumps(line) for line in end] if answer.finish else []
    rendered += ["[DONE]"] if answer.done else []
    return "".join(f"data: {line}\n\n" for line in rendered)


def _parse_function_calls(accumulated, reply):
    """``fc_parser``: the calls that a text holds in ``<fc>`` blocks."""
    return [
        {"id": f"call_{uuid.uuid4().hex[:8]}", **payload}
        for payload in text_calls.calls_in(accumulated)
    ]


def _output_of(tool, arguments):
    yield agent._result(f"output of {arguments['command']}", exit_code=0)


def play(db, make, monkeypatch, kind, script, *, coding=True, key="k", steps=None):
    """A Run asked for at the completions route, over ``script``: what the server answers to each
    call, in order, then "Done.". Returns what each side saw."""
    from src.api.entities_api.orchestration.mixins.context_mixin import ContextMixin
    from src.api.entities_api.services.api_key_service import ApiKeyService

    model = MODELS[kind]
    bundle = condensing._bundle(db, make, model=model, declared=coding)
    bundle.assistant.agent_mode = coding
    if coding:
        bundle.assistant.tool_configs = [condensing.DECLARED]
    if steps is not None:
        bundle.run.max_turns = steps
    condensing._store(db, bundle, "user", TASK)
    db.commit()
    if kind == "vllm":
        where = {"endpoint": model.removeprefix("vllm/"), "url": condensing.DEPLOYED}
        condensing._deploy(db, **where, max_model_len=65_536)
    owner_key = ApiKeyService(db).create_key(bundle.owner.id)[0]
    # ``waits``: how long the engine had waited in all when it made each call
    seen = SimpleNamespace(bundle=bundle, calls=[], waits=[], waited=0)

    def server(request):
        seen.calls.append(json.loads(request.content))
        seen.waits.append(seen.waited)
        n = len(seen.calls)
        answer = script[n - 1] if n <= len(script) else said("Done.")
        if answer.raises is not None:
            raise answer.raises
        if answer.status != 200:
            return httpx.Response(answer.status, text=answer.text or "h-31 is away")
        text = _frames(request.url.path, answer, kind in CALLS_ARE_DATA)

        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield text.encode()
                if answer.silent is not None:
                    run = bundle.run.id, bundle.owner.id
                    asyncio.get_running_loop().call_later(0.1, answer.silent, *run)
                    await asyncio.wait_for(asyncio.Event().wait(), 8)
                if answer.broken is not None:
                    raise answer.broken

        return httpx.Response(
            200, stream=Body(), headers={"content-type": "text/event-stream"}
        )

    class Client(httpx.AsyncClient):
        def __init__(self, *args, **kwargs):
            super().__init__(
                transport=httpx.MockTransport(server), headers=kwargs.get("headers")
            )

    async def at_once(delay, *args):
        seen.waited += delay

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.setattr(unified_async_client, "_ACTIVE_CLIENTS", {})
    monkeypatch.setenv("TOGETHER_BASE_URL", "https://together.example.invalid/v1")
    monkeypatch.setitem(
        sys.modules,
        "fc_parser",
        SimpleNamespace(parse_function_calls=_parse_function_calls),
    )
    monkeypatch.setattr("asyncio.sleep", at_once)
    seen.sandbox = agent._Sandbox(answer=_output_of)
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", agent.SECRET)
    monkeypatch.setattr(coding_tool, "stream_call", seen.sandbox.stream_call)
    monkeypatch.setattr(coding_tool, "stream_calls", seen.sandbox.stream_calls)
    monkeypatch.setattr(coding_tool, "notify_sessions_closed", lambda *a, **k: None)
    history = SimpleNamespace(
        get_history_sync=lambda thread_id: [{"role": "user", "content": TASK}],
        set_history_sync=lambda thread_id, messages: None,
    )
    monkeypatch.setattr(ContextMixin, "_message_cache", history, raising=False)
    router = importlib.import_module("src.api.entities_api.routers.inference_router")

    async def go():
        response = await router.completions(
            router.StatefulCompletionRequest(
                model=model,
                thread_id=bundle.thread.id,
                message_id="message_any",
                run_id=bundle.run.id,
                assistant_id=bundle.assistant.id,
                stream=True,
                **({"api_key": key} if key and kind not in LOCAL else {}),
            ),
            redis=SharedRedis(),
            project_api_key=owner_key,
        )
        return "".join([text async for text in response.body_iterator])

    seen.said = asyncio.run(go())
    seen.run = model_calls._run(db, seen)
    seen.thread = model_calls._thread(db, seen)
    seen.ran = [c.arguments["command"] for c in seen.sandbox.calls]
    return seen


def _sent(body):
    """What a call sends as its context: messages, or the prompt that Core writes of them."""
    return body["prompt"] if "prompt" in body else body["messages"]


def _text(body):
    return json.dumps(_sent(body), ensure_ascii=False)


# --- a coding Run on every worker ----------------------------------------------------------------

TALK = "I will look at the tests first, then at cart.py, and after that I will rewrite"
NOTICE = coding_tool.TEXTS_GOES_ON[coding_tool.CUT_OFF]
UNREAD_NOTICE = coding_tool.TEXTS_GOES_ON[coding_tool.UNREAD_CALL]

#: Replies that their limit of output tokens cut off before they called a tool.
CUT_OFF = {
    "cut off in its words": said(TALK, finish="length"),
    "cut off in its thoughts": said(thinks=TALK, finish="length"),
    "cut off before a word": said(finish="length"),
    "cut off in a call": said("I look. " + shell("echo never")[:-12], finish="length"),
    "cut off, by another word": said(TALK, finish="MAX_TOKENS"),
}
#: The same with a call that came whole.
CUT_OFF_BEHIND_A_CALL = {
    "cut off behind a call": said(shell("echo refused"), finish="length")
}
#: Answers that are only a part of a reply, or none; most hold a call that came whole.
BROKEN = {
    "a part was withheld": said(TALK, finish="content_filter"),
    "the provider gave up": said(shell("echo never"), finish="error"),
    "the provider ran out": said(TALK, finish="insufficient_system_resource"),
    "the request was dropped": said(TALK, finish="abort"),
    "the server ran out of time": said(shell("echo never"), finish="timeout"),
    "no reason and no end": said(TALK, finish=None, done=False),
    "a call and no end": said(shell("echo never"), finish=None, done=False),
    "a frame that is no JSON": said(shell("echo never"), garbage="no JSON"),
    "a frame that reports an error": said(
        shell("echo never"), finish=None, error={"message": "h-31", "code": 500}
    ),
    "the connection breaks off": said(
        TALK, finish=None, done=False, broken=httpx.ReadError("reset by h-31")
    ),
    "the server is away": said(status=503),
    "the server is slow": said(raises=httpx.ReadTimeout("h-31 is slow")),
    "there is no server": said(raises=httpx.ConnectError("no route to h-31")),
    "an error in the place of a reply": said(
        finish=None, done=False, error={"message": "h-31", "code": 503}
    ),
}
#: Those in which nothing of a reply came, so that there is none to pay for.
UNSERVED = {
    "the server is away",
    "the server is slow",
    "there is no server",
    "an error in the place of a reply",
}
#: Whole replies in which nothing is said.
EMPTY = {"only thoughts": said(thinks=TALK), "nothing at all": said()}
WITH_A_LINE_BREAK = shell("echo never\nls").replace("\\n", "\n")
#: Whole replies with a call that nobody can read, as models write them: the task was over with them.
UNREADABLE = {
    "a line break in a command": said(TALK + WITH_A_LINE_BREAK),
    "a brace too few": said(TALK + shell("echo never").replace("}}", "}")),
    "a whole call beside it": said(
        TALK + shell("echo never") + shell('echo "never"').replace('\\"', '"')
    ),
}


def _what_followed(seen, n):
    """What the model was asked after the answer to call ``n``, beside what that call was sent."""
    before, after = seen.calls[n], seen.calls[n + 1]
    waited = "after a wait" if seen.waits[n + 1] > seen.waits[n] else "at once"

    def newly(text):
        text = json.dumps(text)[1:-1]
        return _text(after).count(text) - _text(before).count(text)

    if newly(NOTICE) == 1:
        return f"told of its limit, {waited}"
    if newly(UNREAD_NOTICE) == 1:
        return f"told of its call, {waited}"
    if newly(coding_tool.TEXT_CUT_OFF) == 1:
        return f"the call refused, {waited}"
    return f"asked again, {waited}" if _sent(after) == _sent(before) else "gone on"


@pytest.mark.invariant("INV-COD-39", "INV-COD-36", "INV-COD-11", "PI-13")
@pytest.mark.parametrize("kind", sorted(MODELS))
def test_only_a_whole_reply_ends_a_coding_run(db, make, monkeypatch, caplog, kind):
    """GAP-92: a reply that was cut off, or that broke off, without a call ended the Run as done on
    each of these workers, and a call that was all there of an answer without its end was run.
    GAP-123: so did a reply with a call that could not be read. One Run meets every ending, each
    behind a call that is answered."""
    caplog.set_level(logging.WARNING)
    script, at = [], {}
    endings = {**CUT_OFF, **CUT_OFF_BEHIND_A_CALL, **BROKEN, **EMPTY, **UNREADABLE}
    for name, answer in endings.items():
        script.append(said(shell(f"echo before {name}")))
        at[name] = len(script)
        script.append(answer)

    seen = play(db, make, monkeypatch, kind, script)

    refused = dict.fromkeys(CUT_OFF_BEHIND_A_CALL, "the call refused, at once")
    if kind in CALLS_ARE_DATA:  # there from its first part on, and never as text
        refused["cut off in a call"] = "the call refused, at once"
    assert (seen.run.status, seen.run.error) == ("completed", None), seen.said
    assert {name: _what_followed(seen, n) for name, n in at.items()} == {
        **dict.fromkeys(CUT_OFF, "told of its limit, at once"),
        **dict.fromkeys(BROKEN, "asked again, after a wait"),
        **dict.fromkeys(EMPTY, "asked again, at once"),
        **dict.fromkeys(UNREADABLE, "told of its call, at once"),
        **refused,
    }
    # nothing of these replies is kept, sent back or run; a call that is refused has its answer
    assert seen.ran == [f"echo before {name}" for name in at]
    kept = " ".join(message.content for message in seen.thread) + _text(seen.calls[-1])
    assert TALK not in kept and "echo never" not in kept
    assert [m.role for m in seen.thread] == (
        ["user"] + ["assistant", "tool"] * (len(at) + len(refused)) + ["assistant"]
    )
    assert seen.thread[-1].content.endswith("Done.")
    # and the client hears of no failure, nor of what the server said of it, and of one end
    assert '"type": "error"' not in seen.said and "h-31" not in seen.said
    assert seen.said.count('"status": "complete"') == 1
    # whether a reply had come is what decides how often the Run may ask again
    counted = re.findall(
        r"asking again in 1 s \(failed in a row: (\d) calls, (\d) replies", caplog.text
    )
    assert dict(zip(BROKEN, counted, strict=True)) == {
        name: ("1", "0") if name in UNSERVED else ("0", "1") for name in BROKEN
    }


#: Replies that came and are of no use, one of each sort, and how a Run ends whose last one it was.
LOST = {
    "cut off": (CUT_OFF["cut off in its words"], "REPLY_CUT_OFF"),
    "cut off in its calls": (
        CUT_OFF_BEHIND_A_CALL["cut off behind a call"],
        "REPLY_CUT_OFF",
    ),
    "broken off": (BROKEN["a call and no end"], "REPLY_BROKEN"),
    "with a call that nobody can read": (
        UNREADABLE["a line break in a command"],
        "REPLY_BROKEN",
    ),
    "held back": (BROKEN["a part was withheld"], "REPLY_WITHHELD"),
    "empty": (EMPTY["only thoughts"], "EMPTY_REPLY"),
}
#: The same, and a server that gives no reply.
AT_LAST = {**LOST, "away": (BROKEN["the server is away"], "MODEL_AWAY")}


def _ended_after_its_last_reply(db, seen, script, reason):
    """The Run failed at the end of ``script``, with the words and the code of ``reason``."""
    text = getattr(safe_errors, reason)
    assert (seen.run.status, seen.run.error) == ("failed", text), seen.said
    assert len(seen.calls) == len(script)
    assert f'"type": "error", "content": "{text}"' in seen.said
    (ended,) = condensing._events(db, seen.bundle.thread.id, (v.RUN_ENDED["failed"],))
    assert ended.details["reason_code"] == reason.lower()


@pytest.mark.invariant("INV-COD-36", "INV-COD-39", "INV-COD-11", "PI-13")
@pytest.mark.parametrize("last", sorted(LOST))
@pytest.mark.parametrize("first", sorted(LOST))
def test_a_coding_run_asks_for_one_reply_more_in_a_row(db, make, monkeypatch, first, last):
    """Whoever pays for the Run pays for each of them, so there is no third, whatever was wrong
    with the two and whether the server was away in between. Only a reply of use begins the count
    anew."""
    (lost, _), (again, reason) = LOST[first], LOST[last]
    away = BROKEN["the server is away"]
    script = [lost, said(shell("ls")), lost, away, again]

    seen = play(db, make, monkeypatch, "default", script)

    _ended_after_its_last_reply(db, seen, script, reason)
    # nothing of the two is run, and a call that is kept has its answer, also at the end of the Run
    assert seen.ran == ["ls"]
    refused = [first, first, last].count("cut off in its calls")
    assert [m.role for m in seen.thread] == ["user"] + ["assistant", "tool"] * (refused + 1)


@pytest.mark.invariant("INV-COD-36", "INV-COD-39", "INV-RUN-26")
@pytest.mark.parametrize("last", ["cut off", "broken off"])
@pytest.mark.parametrize("kind", sorted(MODELS))
def test_every_worker_leaves_it_to_the_engine_how_often_it_asks(db, make, monkeypatch, kind, last):
    first = {"cut off": "broken off", "broken off": "cut off"}[last]
    script = [LOST[first][0], LOST[last][0]]
    seen = play(db, make, monkeypatch, kind, script)
    _ended_after_its_last_reply(db, seen, script, LOST[last][1])
    assert seen.ran == [] and [m.role for m in seen.thread] == ["user"]


@pytest.mark.invariant("INV-COD-36")
@pytest.mark.parametrize("kind", WORKERS)
def test_a_server_that_stays_away_is_named_as_the_cause(db, make, monkeypatch, kind):
    script = [BROKEN["there is no server"], BROKEN["the server is away"]] * 2
    seen = play(db, make, monkeypatch, kind, script)
    _ended_after_its_last_reply(db, seen, script, "MODEL_AWAY")
    assert seen.waited == sum(orchestrator_core.CALL_FAULT_WAITS)


@pytest.mark.invariant("INV-COD-36", "INV-COD-38", "INV-COD-39", "PI-13")
@pytest.mark.parametrize(
    "kind, last",
    [
        *(("default", last) for last in sorted(AT_LAST)),
        *((kind, last) for kind in WORKERS if kind != "default" for last in ("away", "cut off")),
    ],
)
def test_what_went_wrong_at_the_last_step_is_what_the_run_says(
    db, make, monkeypatch, kind, last
):
    """The Run named its budget, whatever had happened. There is no step for another try, so none is
    made and nothing is waited for."""
    answer, reason = AT_LAST[last]
    script = [said(shell("ls")), answer]
    seen = play(db, make, monkeypatch, kind, script, steps=2)
    _ended_after_its_last_reply(db, seen, script, reason)
    assert (seen.ran, seen.waited) == (["ls"], 0)


@pytest.mark.invariant("INV-COD-39", "INV-COD-36")
@pytest.mark.parametrize("kind", WORKERS)
def test_a_client_reads_the_replies_in_a_row_as_paragraphs(db, make, monkeypatch, kind):
    """What a client was shown of a reply stays on its screen when the model is asked again, and the
    next words followed it without a space. A turn that showed nothing leaves nothing to part."""
    script = [
        CUT_OFF["cut off in its words"],
        said(shell("ls")),
        CUT_OFF["cut off before a word"],
        said(shell("ls")),
        said("Half of", finish=None, done=False),
        said(shell("ls")),
    ]
    seen = play(db, make, monkeypatch, kind, script)
    frames = [
        json.loads(line.removeprefix("data: "))
        for line in seen.said.splitlines()
        if line.startswith("data: {")
    ]
    words = [f["content"] for f in frames if f.get("type") == "content"]
    assert "".join(words) == f"{TALK}\n\nHalf of\n\nDone."
    # it is for the client alone: the thread and the model are told nothing of it
    assert seen.thread[-1].content == "Done."
    assert all("Half of" not in _text(body) for body in seen.calls)


@pytest.mark.invariant("INV-COD-39")
def test_a_reply_with_its_end_and_no_reason_is_a_whole_one(db, make, monkeypatch):
    """Some servers send the end of the stream and no finish reason: that is no broken answer."""
    seen = play(db, make, monkeypatch, "default", [said("Done.", finish=None)])
    assert seen.run.status == "completed" and len(seen.calls) == 1


@pytest.mark.invariant("INV-COD-12", "INV-COD-35")
@pytest.mark.parametrize("kind", [*sorted(MODELS), "deepseek_openai"])
def test_every_model_is_sent_what_it_did_and_what_came_of_it(
    db, make, monkeypatch, kind
):
    """GAP-96: where the thread keeps a call as text, the results of a coding Run answered no call
    that the context knew, and were left out: the model never learned what its commands said.
    """
    if (
        kind == "deepseek_openai"
    ):  # what the worker offers to a model that takes it: none yet
        worker = importlib.import_module(
            "src.api.entities_api.orchestration.workers.base_workers.deepseek_base"
        )
        monkeypatch.setattr(worker.DeepSeekBaseWorker, "TOOL_MESSAGE_FORMAT", "openai")
    done = [
        (model_calls.LOOK, "ls"),
        (model_calls.FOUND, "cat cart.py"),
        ("I check.", "pwd"),
    ]
    script = [said(f"{words} {shell(command)}") for words, command in done]

    seen = play(db, make, monkeypatch, kind.partition("_openai")[0], script)

    assert seen.run.status == "completed", seen.said
    assert seen.ran == [command for _, command in done]
    for n, body in enumerate(seen.calls):
        since = _text(body).rpartition(TASK)[2]
        told = [
            t for words, command in done[:n] for t in (words, f"output of {command}")
        ]
        assert [since.count(text) for text in told] == [1] * len(told)
        assert [since.index(text) for text in told] == sorted(map(since.index, told))
        assert (
            since.count("output of") == n
            and condensation.ACTION_OUTCOME_UNKNOWN not in since
        )
    if kind != "vllm":
        # a call that stands there as text has its result as text: a message of a tool without
        # its call is refused by some servers, and means nothing to the others
        answers = "user" if kind in KEEP_THE_TEXT else "tool"
        roles = [m["role"] for m in seen.calls[-1]["messages"] if m["role"] != "system"]
        assert roles == ["user"] + ["assistant", answers] * len(done)
        for earlier, later in zip(seen.calls, seen.calls[1:]):
            sent = earlier["messages"]
            assert later["messages"][: len(sent)] == sent


@pytest.mark.invariant("INV-COD-38")
@pytest.mark.parametrize("kind", sorted(MODELS))
def test_a_call_in_the_last_reply_of_a_runs_steps_is_not_run(db, make, monkeypatch, kind):
    """No result of it would reach the model, and nothing would look at what it did."""
    script = [said(f"I look. {shell('ls')}"), said(f"I go on. {shell('pwd')}")]

    seen = play(db, make, monkeypatch, kind, script, steps=2)

    over = ("failed", "Maximum conversation turns exceeded")
    assert (seen.run.status, seen.run.error) == over
    assert len(seen.calls) == 2 and seen.ran == ["ls"]
    answers = [m.content for m in seen.thread if m.role == "tool"]
    assert answers == ["output of ls", coding_tool.TEXT_NO_STEP]
    # the request offers what the one before it did, and allows it (E103)
    first, last = ((c.get("tools"), c.get("tool_choice")) for c in seen.calls)
    assert last == first and last[1] != "none"


# --- any other Run -------------------------------------------------------------------------------

FAILED = {
    "the server is away": said(status=503),
    "the server refuses the request": said(status=400),
    "the connection breaks off": said(
        TALK, finish=None, done=False, broken=httpx.ReadError("reset by h-31")
    ),
}


@pytest.mark.invariant("INV-RUN-10")
@pytest.mark.parametrize("fault", sorted(FAILED))
@pytest.mark.parametrize("kind", WORKERS)
def test_a_run_whose_model_call_failed_is_never_completed(
    db, make, monkeypatch, kind, fault
):
    """GAP-93: six workers told the client of the failure themselves and ended as if they had
    answered, and the engine, which had seen no failure, completed the Run."""
    seen = play(db, make, monkeypatch, kind, [FAILED[fault]], coding=False)

    assert (seen.run.status, seen.run.error) == ("failed", safe_errors.RUN_FAILED)
    assert len(seen.calls) == 1
    assert [message.role for message in seen.thread] == ["user"]
    # the client is told in fixed words, once, and not that the Run is complete
    assert seen.said.count('"type": "error"') == 1 and "h-31" not in seen.said
    assert safe_errors.STREAM_FAILED in seen.said
    assert '"status": "complete"' not in seen.said


#: The workers that keep the words of a reply that a cancel ended. The others keep none of them.
KEEP_THE_WORDS = {"default", "hermes", "llama", "nvidia", "ollama", "servicenow", "vllm"}


@pytest.mark.invariant("INV-RUN-04", "INV-RUN-21", "INV-RUN-26")
@pytest.mark.parametrize("kind", [*WORKERS, "deepseek_own"])
def test_a_cancel_ends_the_wait_for_a_server_that_says_nothing_more(db, make, monkeypatch, kind):
    """GAP-269: a server can be silent for minutes, and a worker looked at the cancel only when the
    next part of the reply came. What it does with the words that it has is the same either way, and
    its reply ends as a cancelled one: the status that it writes behind them is refused."""

    def cancels(run_id, owner_id):
        began.append(time.monotonic())
        RunService().cancel_run(run_id, user_id=owner_id)

    began, silent = [], said(TALK, finish=None, done=False, silent=cancels)
    seen = play(db, make, monkeypatch, kind, [silent], coding=False)
    assert time.monotonic() - began[0] < 5
    assert (seen.run.status, len(seen.calls)) == ("cancelled", 1)
    kept = [message.content for message in seen.thread if message.role != "user"]
    assert kept == [TALK] * (kind in KEEP_THE_WORDS)
    *_, end, done = [line[6:] for line in seen.said.split("\n") if line.startswith("data: ")]
    assert (json.loads(end)["status"], done) == ("cancelled", "[DONE]")
    assert '"type": "error"' not in seen.said


@pytest.mark.invariant("INV-RUN-10", "INV-COD-36")
@pytest.mark.parametrize("kind", WORKERS)
def test_a_refusal_ends_a_coding_run_at_once(db, make, monkeypatch, kind):
    seen = play(db, make, monkeypatch, kind, [said(status=400)])
    assert (seen.run.status, seen.run.error) == ("failed", safe_errors.RUN_FAILED)
    assert len(seen.calls) == 1 and seen.waited == 0


@pytest.mark.invariant("INV-RUN-10")
@pytest.mark.parametrize("kind", sorted({*WORKERS} - LOCAL))
def test_a_run_without_the_key_of_its_provider_is_never_completed(
    db, make, monkeypatch, kind
):
    seen = play(db, make, monkeypatch, kind, [], coding=False, key=None)
    assert (seen.run.status, seen.run.error) == ("failed", "Missing API key.")
    assert seen.calls == [] and "Missing API key." in seen.said


@pytest.mark.invariant("INV-COD-39")
@pytest.mark.parametrize("lost", ["cut off in its words", "a line break in a command"])
@pytest.mark.parametrize("kind", ["deepseek", "hermes", "vllm"])
def test_any_other_run_ends_with_a_reply_that_is_not_whole(
    db, make, monkeypatch, kind, lost
):
    """A person reads that reply, and can ask for the rest."""
    answer = {**CUT_OFF, **UNREADABLE}[lost]
    seen = play(db, make, monkeypatch, kind, [answer], coding=False)
    assert seen.run.status == "completed" and len(seen.calls) == 1
    assert [message.role for message in seen.thread] == ["user", "assistant"]
    assert TALK in seen.thread[-1].content


# --- INV-COD-39: a call that nobody can read ------------------------------------------------------


@pytest.mark.invariant("INV-COD-39")
@pytest.mark.parametrize("kind", sorted(MODELS))
def test_a_call_with_a_brace_too_many_is_run_or_asked_for_again(
    db, make, monkeypatch, kind
):
    """Some workers read such a call and others do not. It is never lost without a word."""
    written = said(TALK + shell("echo once").replace("}}", "}}}"))
    seen = play(db, make, monkeypatch, kind, [written])
    assert seen.run.status == "completed" and len(seen.calls) == 2
    followed = _what_followed(seen, 0)
    if seen.ran:
        assert (seen.ran, followed) == (["echo once"], "gone on")
    else:
        assert followed in ("told of its call, at once", "asked again, after a wait")


BARE = '{"name": "terminal", "arguments": {"command": "echo never"}}'
#: Calls that are in a form of no model family, or not whole. Open-weight models write them, above
#: all where their own server was to read them and is not set up for it.
FORMS = {
    "JSON behind words": f"{TALK}\n{BARE}",
    "JSON in a fence behind words": f"{TALK}\n```json\n{BARE}\n```",
    "JSON that is not whole": BARE.replace("}}", "}"),
    "a tag that is never closed": f"{TALK} <tool_call>{BARE[:-2]}",
    "a tag that is never closed, and words": f"{TALK} <fc>{BARE} is what I ran.",
    "shown, then made": f"A call like {BARE} is read now, as here:\n{BARE}",
    "Llama, in Python": '<|python_tag|>brave_search.call(query="weather in Paris today")<|eom_id|>',
    "a function with tags of its own": "<function=terminal><command>ls -la /tmp</command></function>",
}
#: Calls as the template of a model family has them. Core reads them (INV-RUN-25).
NATIVE = {
    "Kimi": "<|tool_calls_section_begin|><|tool_call_begin|>functions.terminal:0"
    '<|tool_call_argument_begin|>{"command": "echo never"}<|tool_call_end|>'
    "<|tool_calls_section_end|>",
    "DeepSeek": "<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>terminal\n"
    '```json\n{"command": "echo never"}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>',
    "DeepSeek, newer": '<｜DSML｜function_calls>\n<｜DSML｜invoke name="terminal">\n'
    '<｜DSML｜parameter name="command" string="true">echo never</｜DSML｜parameter>\n'
    "</｜DSML｜invoke>\n</｜DSML｜function_calls>",
    "GPT-OSS": "<|channel|>commentary to=functions.terminal <|constrain|>json<|message|>"
    '{"command": "echo never"}<|call|>',
    "Llama": '<|python_tag|>{"name": "terminal", "parameters": {"command": "echo never"}}',
    "Mistral": f"[TOOL_CALLS][{BARE}]",
    "Qwen Coder": "<tool_call>\n<function=terminal>\n<parameter=command>\necho never\n"
    "</parameter>\n</function>\n</tool_call>",
    "Qwen Coder without its outer tags": "<function=terminal>\n<parameter=command>\n"
    "echo never\n</parameter>\n</function>",
    "GLM": "<tool_call>terminal\n<arg_key>command</arg_key>\n<arg_value>echo never</arg_value>\n"
    "</tool_call>",
    "Kimi K3": '<|open|>tools<|sep|><|open|>call tool="terminal" index="1"<|sep|><|open|>argument '
    'key="command" type="string"<|sep|>echo never<|close|>argument<|sep|><|close|>call<|sep|>'
    "<|close|>tools<|sep|>",
    "Gemma": '<|tool_call>call:terminal{command:<|"|>echo never<|"|>}<tool_call|>',
    "Nemotron": f"<TOOLCALL>[{BARE}]</TOOLCALL>",
    "Apriel": f"<tool_calls>[{BARE}]</tool_calls>",
}
#: Every form on a worker whose model has a name of its operator's choice, and each other worker that
#: reads its calls from the text with the form of its own models.
WRITTEN_BY = [
    *[("vllm", form) for form in NATIVE],
    ("deepseek", "DeepSeek, newer"),
    ("default", "Mistral"),
    ("gpt_oss", "GPT-OSS"),
    ("hermes", "GLM"),
    ("kimi", "Kimi"),
    ("llama", "Llama"),
    ("nvidia", "Nemotron"),
    ("ollama", "Qwen Coder"),
    ("qwen", "Qwen Coder"),
    ("servicenow", "Apriel"),
]


@pytest.mark.invariant("INV-COD-39")
@pytest.mark.parametrize("form", FORMS)
def test_a_call_in_a_form_that_nobody_reads_is_asked_for_again(
    db, make, monkeypatch, form
):
    seen = play(db, make, monkeypatch, "vllm", [said(FORMS[form]), said(shell("ls"))])
    assert (seen.run.status, seen.ran) == ("completed", ["ls"])
    assert _what_followed(seen, 0) == "told of its call, at once"


@pytest.mark.invariant("INV-RUN-25", "INV-COD-39")
@pytest.mark.parametrize("kind, form", WRITTEN_BY)
def test_calls_in_the_form_of_a_model_family_are_run(db, make, monkeypatch, kind, form):
    """Their model was told that its call could not be read, and wrote the next one the same way."""
    one = NATIVE[form]
    written = f"{TALK}\n{one}{one.replace('never', 'ever')}"
    script = [said(written), said(written[: written.index("never") + 2])]
    seen = play(db, make, monkeypatch, kind, script)

    assert (seen.run.status, sorted(seen.ran)) == ("completed", ["echo ever", "echo never"])
    # one that is not whole is never carried out
    followed = [_what_followed(seen, n) for n in range(2)]
    assert followed == ["gone on", "told of its call, at once"]
    # and the client is shown the words of both replies, without a tag of the calls
    frames = [f[6:] for f in seen.said.split("\n") if f.startswith("data: {")]
    shown = [f["content"] for f in map(json.loads, frames) if f["type"] == "content"]
    assert "".join(shown).split() == [*TALK.split(), *TALK.split(), "Done."]


#: What a call holds behind its command where it says how long to wait, in the forms that name no type.
WAITS = {
    "DeepSeek, newer": (
        "</｜DSML｜parameter>\n",
        '<｜DSML｜parameter name="timeout">30</｜DSML｜parameter>\n',
    ),
    "GLM": (
        "</arg_value>\n",
        "<arg_key>timeout</arg_key>\n<arg_value>30</arg_value>\n",
    ),
    "Qwen Coder": ("</parameter>\n", "<parameter=timeout>\n30\n</parameter>\n"),
}


@pytest.mark.invariant("INV-RUN-25", "INV-AUT-24")
@pytest.mark.parametrize(
    "kind",
    ["deepseek", "default", "hermes", "llama", "nvidia", "ollama", "qwen", "vllm"],
)
def test_a_value_written_without_its_type_reaches_the_tool_as_its_function_declares_it(
    db, make, monkeypatch, kind
):
    """A worker knows the functions that it has shown to its model. Without them the number would
    arrive as a text, and the call would be refused for it."""
    form = {"deepseek": "DeepSeek, newer", "hermes": "GLM"}.get(kind, "Qwen Coder")
    ends, more = WAITS[form]
    script = [said(NATIVE[form].replace(ends, ends + more))]
    seen = play(db, make, monkeypatch, kind, script)
    sent = [call.arguments for call in seen.sandbox.calls]
    assert sent == [{"command": "echo never", "timeout": 30}]


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("kind, form", [("vllm", "Kimi"), *WRITTEN_BY[len(NATIVE) :]])
def test_a_person_s_reply_ends_with_the_words_before_a_call_that_breaks_off(
    db, make, monkeypatch, kind, form
):
    """Nothing of such a call is kept, and no empty one in its place."""
    written = f"{TALK}\n{NATIVE[form]}"
    cut = said(written[: written.index("never") + 2], signs=True)
    seen = play(db, make, monkeypatch, kind, [cut], coding=False)
    assert (seen.run.status, len(seen.calls)) == ("completed", 1)
    assert seen.thread[-1].content.removeprefix("<think></think>").strip() == TALK


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("kind", sorted({*WORKERS} - {"bonsai", "deepseek"}))
def test_a_person_is_shown_what_a_model_writes_of_another_family_s_form(
    db, make, monkeypatch, kind
):
    """A worker says which model it asks. One that speaks of DeepSeek's markup calls nothing."""
    if kind in ("default", "vllm"):  # whose model above has a name that says of no family
        known = f"{MODELS[kind].partition('/')[0]}/mistralai/Mistral-Small-24B-Instruct"
        monkeypatch.setitem(MODELS, kind, known)
    written = f"DeepSeek writes {NATIVE['DeepSeek, newer']} there."
    seen = play(db, make, monkeypatch, kind, [said(written)], coding=False)
    assert (seen.run.status, len(seen.calls)) == ("completed", 1)
    assert written in seen.thread[-1].content


@pytest.mark.invariant("INV-COD-39")
@pytest.mark.parametrize("form", NATIVE)
def test_a_call_in_a_block_of_code_that_ends_the_reply_is_asked_for_again(
    db, make, monkeypatch, form
):
    """A form that stands in code is shown and not read. Where a reply ends with it, whatever it
    holds, its model meant the call."""
    call_made = NATIVE[form].replace("echo never", "cd src && python -m pytest -q tests")
    script = [said(f"{TALK}\n```\n{call_made}\n```"), said(shell("ls"))]
    seen = play(db, make, monkeypatch, "vllm", script)
    assert (seen.run.status, seen.ran) == ("completed", ["ls"])
    assert _what_followed(seen, 0) == "told of its call, at once"


@pytest.mark.invariant("INV-COD-36", "INV-COD-39")
@pytest.mark.parametrize(
    "written",
    [shell("echo never"), NATIVE["DeepSeek, newer"], WITH_A_LINE_BREAK],
    ids=["whole", "in DeepSeek's form", "with a line break"],
)
def test_a_model_that_writes_its_call_where_data_is_due_is_asked_once_more(
    db, make, monkeypatch, written
):
    """The default worker's other mode takes calls as data alone. One in the text failed the Run, or
    ended it as done."""
    script = [said(written, as_text=True), said(shell("ls"))]
    seen = play(db, make, monkeypatch, "bonsai", script)
    assert (seen.run.status, seen.ran) == ("completed", ["ls"])
    assert _what_followed(seen, 0) == "told of its call, at once"


#: Replies that speak of calls and make none, as those about the code of an agent do.
SPEAK_OF_CALLS = {
    "names the tags": "I read <tool_call> and </tool_call> now, and a lone <fc> as well.",
    "names Core's own tags": "I read <fc> and </fc> now, and a lone <tool_call> as well.",
    "names a form": "The reader knows [TOOL_CALLS] and <|python_tag|> now.",
    "shows a call and goes on": f"A call like {BARE} is read now.",
    "ends with other JSON": 'It prints this: {"name": "Ada", "total": 3}',
    "shows a call and ends with code": f"The parser now accepts {BARE} as well. I changed the "
    'table:\n\n```python\nCALLS = {\n    "terminal": run,\n}\n```',
    "names a form and ends with a bracket": "Qwen writes <function=name> blocks; the reader "
    "handles them now. [done]",
    "shows a call, in Chinese": f"解析器现在接受 {BARE}。现在可以了[1]",
    "names other forms and ends with a mark": "GLM writes a key, then </arg_key><arg_value>, and "
    'Kimi K3 begins with <|open|>call tool="x"<|sep|> and ends each part with <|sep|>',
}


@pytest.mark.invariant("INV-COD-39")
@pytest.mark.parametrize("words", SPEAK_OF_CALLS)
def test_a_reply_that_only_speaks_of_calls_ends_its_run(db, make, monkeypatch, words):
    seen = play(db, make, monkeypatch, "vllm", [said(SPEAK_OF_CALLS[words])])
    assert seen.run.status == "completed" and len(seen.calls) == 1


#: The forms in which a managed model writes a call into its words when its host did not make data
#: of it, its own and those of the text protocol.
IN_THE_WORDS = {
    "whole": shell("echo never"),
    "JSON behind words": FORMS["JSON behind words"],
    **{form: NATIVE[form] for form in ("Kimi", "Kimi K3", "GPT-OSS", "Qwen Coder", "GLM")},
}


@pytest.mark.invariant("INV-COD-39", "INV-COD-36")
@pytest.mark.parametrize("form", IN_THE_WORDS)
@pytest.mark.parametrize("family", sorted(condensing.FAMILIES))
def test_a_managed_model_that_writes_its_call_into_its_words_is_asked_once_more(
    db, make, managed, monkeypatch, family, form
):
    """The managed transport takes calls as data alone, so one in the words was the last word of its
    Run, which was completed with nothing done. Now it is a call that nobody could read."""
    written = model_calls.whole(IN_THE_WORDS[form])
    script = [written, model_calls.whole(None, model_calls.LS), written, written]
    seen = model_calls._play(db, make, monkeypatch, managed, script, family=family)

    client = seen.go()

    told = json.dumps(coding_tool.TEXTS_GOES_ON[coding_tool.UNREAD_CALL])[1:-1]
    asked = [json.dumps(call["messages"][-1]["content"]) for call in seen.calls]
    assert [told in text for text in asked] == [False, True, False, True]
    # the second one in a row ends the Run, in words that say what was wrong
    run = model_calls._run(db, seen)
    assert (run.status, run.error) == ("failed", safe_errors.REPLY_BROKEN), client
    assert model_calls._ran(seen) == ["ls"] and seen.waited == []
    stored = model_calls._thread(db, seen)
    assert [m.role for m in stored] == ["user", "assistant", "tool"]
    assert "echo never" not in "".join(m.content for m in stored)
    assert managed.billing.count("settle") == len(seen.calls) == 4


@pytest.mark.invariant("INV-COD-39")
@pytest.mark.parametrize("words", SPEAK_OF_CALLS)
def test_a_managed_models_reply_that_only_speaks_of_calls_ends_its_run(
    db, make, managed, monkeypatch, words
):
    script = [model_calls.whole(SPEAK_OF_CALLS[words])]
    seen = model_calls._play(db, make, monkeypatch, managed, script)
    seen.go()
    assert model_calls._run(db, seen).status == "completed" and len(seen.calls) == 1


@pytest.mark.invariant("INV-COD-39")
def test_a_call_that_a_managed_model_makes_and_writes_down_too_is_run_once(
    db, make, managed, monkeypatch
):
    script = [model_calls.whole(f"{TALK}\n{BARE}", model_calls.LS)]
    seen = model_calls._play(db, make, monkeypatch, managed, script)
    seen.go()
    assert model_calls._run(db, seen).status == "completed" and len(seen.calls) == 2
    assert model_calls._ran(seen) == ["ls"]


def _events(*deltas, finish="tool_calls", **options):
    """What the stream normaliser hands on of a reply, and what it says at the end of it."""
    steps = [({"delta": delta, "finish_reason": None}) for delta in deltas]
    steps.append({"delta": {}, "finish_reason": finish})

    async def frames():
        for step in steps:
            yield {"choices": [{"index": 0, **step}]}

    async def go():
        read = DeltaNormalizer.async_iter_deltas(frames(), "run_1", **options)
        return [event async for event in read]

    *events, end = asyncio.run(go())
    assert end["type"] == "provider_finish"
    return events, end


def _read(*deltas, finish="tool_calls"):
    """How many calls the reply began, as its end says, and how many are handed on."""
    events, end = _events(*deltas, finish=finish)
    return end.get("calls"), len([e for e in events if e["type"] == "tool_call"])


#: What servers write for the end of a reply where others write one of Core's words, and what is
#: raised for a reply that ended so: None for one that is whole or was cut off at its limit.
ENDS = {
    "stop": (None, ["stop", "STOP"]),
    "tool_calls": (None, ["tool_calls"]),
    "length": (
        None,
        ["length", "LENGTH", "max_tokens", "MAX_TOKENS", "max_output_tokens"]
        + ["model_length", "model_context_window_exceeded"],
    ),
    "a part of one": (
        "BrokenAnswer",
        ["abort", "error", "insufficient_system_resource", "network_error", "timeout"]
        + ["Timeout", "malformed_model_output", "malformed_tool_use"],
    ),
    "held back": (
        "WithheldAnswer",
        ["content_filter", "CONTENT_FILTER", "content_filtered", "guardrail_intervened"]
        + ["refusal", "safety", "sensitive"],
    ),
    # a server whose word for a whole reply nobody here knows can still serve a coding Run
    "a word that nobody knows": (None, ["eos", "a word that nobody knows"]),
}


@pytest.mark.invariant("INV-COD-36", "INV-COD-39")
@pytest.mark.parametrize("means", ENDS)
def test_the_end_of_a_reply_is_known_by_every_word_for_it(means):
    """A reply that ended with `max_tokens` or `timeout` was taken for a whole one, and the half of
    a reply completed its Run."""
    raised, words = ENDS[means]
    for word in words:
        end = _events({"content": "Half of"}, finish=word)[1]["reason"]
        assert call_faults.broke_off(end) is (raised is not None), word
        if raised:
            assert type(call_faults.not_whole(end)).__name__ == raised, word
        elif means != "a word that nobody knows":
            assert end == means, word
    # a server's word goes to the log no longer than any other thing that it says
    assert len(call_faults.finish_word("w" * 500)) == 80
    assert call_faults.finish_word(None) is None is call_faults.finish_word("")


@pytest.mark.invariant("INV-COD-36", "INV-COD-39")
def test_a_model_that_declines_in_the_field_for_it_has_not_said_that_it_is_done():
    """Some protocols have a field of its own for that, beside a finish reason like any other."""
    declines = {"refusal": "I can not help with that."}

    def end(*deltas, finish="stop", **options):
        return _events(*deltas, finish=finish, **options)[1]["reason"]

    assert end(declines, cut_off_calls=True) == "refusal"
    assert end({"content": ""}, declines, cut_off_calls=True) == "refusal"
    # words or a call beside it are a reply, an empty field says nothing, and a limit stays one
    assert end(declines, {"content": "I can not."}, cut_off_calls=True) == "stop"
    call_made = _part(0, "ls", '{"a": 1}')
    assert end(declines, call_made, finish="tool_calls", cut_off_calls=True) == "tool_calls"
    assert end(declines, call_made, cut_off_calls=True) == "stop"
    assert end({"refusal": None}, {"refusal": ""}, cut_off_calls=True) == "stop"
    assert end(declines, finish="length", cut_off_calls=True) == "length"
    # every Run but a coding Run ends with such a reply as before
    assert end(declines) == "stop"


def _part(index, name=None, arguments=""):
    function = {"name": name, "arguments": arguments}
    return {"tool_calls": [{"index": index, "function": function}]}


@pytest.mark.invariant("INV-COD-39")
@pytest.mark.parametrize(
    "deltas, begun, read",
    [
        ([{"content": "Done."}], None, 0),
        ([_part(0, "ls"), _part(1, "ls", '{"a": 1}')], 2, 2),
        ([_part(0, "ls", '{"a": '), _part(0, None, "1}")], 1, 1),
        # the same call twice: a worker runs it once
        ([_part(0, "ls", '{"a": 1}'), _part(1, "ls", '{"a":1}')], 1, 2),
        # one that came as data and stands in the text as well is one, and is handed on once
        ([_part(0, "ls", '{"a": 1}'), {"content": call("ls", a=1)}], 1, 1),
        # no JSON, no object, and no name
        ([_part(0, "ls", '{"a": 1'), _part(1, "ls", '{"b": 1')], 2, 2),
        ([_part(0, "ls", "[1]"), _part(1, None, '{"a": 1}')], 2, 1),
        # a slot that some servers leave empty beside the calls is none
        ([_part(0, "ls"), _part(1, None, "{}"), _part(2)], 1, 1),
        ([{"content": call("ls") + call("ls", a=1) + "<fc>{}</fc>"}], 3, 2),
    ],
)
def test_the_end_of_a_reply_says_how_many_calls_it_began(deltas, begun, read):
    """Each once, however it came, and those that cannot be read as well."""
    assert _read(*deltas) == (begun, read)
    # and so where the provider ends its stream without naming the calls as its reason
    assert _read(*deltas, finish="stop") == (begun, read)


@pytest.mark.invariant("INV-COD-39")
def test_the_compiled_reader_counts_the_calls_too(monkeypatch):
    """Core's image reads the tags with a compiled module, which this suite does not build. It
    hands over the text of each block, and Core reads the call."""
    blocks = [BARE, BARE[:-1], " and ", BARE.replace("never", "ever")]
    made = [
        {"type": "tool_call_raw_xml", "content": block, "run_id": "run_1"}
        for block in blocks
    ]
    states = {"content": 0}
    reader = SimpleNamespace(
        ST_CONTENT=0, process_buffer=lambda *a: (made, "", 0, 0, True, "")
    )
    module = "src.api.entities_api.clients.delta_normalizer"
    monkeypatch.setattr(f"{module}._RS_AVAILABLE", True)
    monkeypatch.setattr(f"{module}._RS", reader, raising=False)
    monkeypatch.setattr(f"{module}._PY_STATE_TO_INT", states, raising=False)
    monkeypatch.setattr(f"{module}._INT_TO_PY_STATE", {0: "content"}, raising=False)
    assert _read({"content": "read by the module"}, finish="stop") == (3, 2)


# --- INV-COD-39 on the managed families: what the model is told, and where -----------------------


def cut_off(words=None, call=None, thinks=TALK, family=None):
    """A managed model's answer that reached its limit of output tokens. GPT-OSS on Bedrock writes
    its reasoning into its text, in an envelope, and may reach the limit before it closes that."""
    thought = {"reasoning_content": thinks}
    if family == "gpt_oss":
        closed = "</reasoning>" if words or call else ""
        thought = {"content": f"<reasoning>{thinks}{closed}"}
    end = model_calls._delta({}, "length")
    turn = [model_calls._delta(thought), *model_calls._turn(words, call), end]
    return lambda body: model_calls._answer([*turn, model_calls._usage(body)])


def _notices(message):
    return str(message.get("content") or "").count(NOTICE)


@pytest.mark.invariant("INV-COD-39", "INV-COD-37")
@pytest.mark.parametrize("family", sorted(condensing.FAMILIES))
def test_the_model_is_told_that_its_reply_was_cut_off_and_goes_on_to_see_it(
    db, make, managed, monkeypatch, family
):
    """A model that thought until its limit was asked again with the same request and told nothing:
    eight times in one task of a public benchmark. What it is told stays where it was said, behind
    all that the call before was sent, so that a prompt cache can serve every later call.
    """
    script = [
        model_calls.whole(model_calls.LOOK, model_calls.LS),
        cut_off(family=family),
        model_calls.whole(model_calls.FOUND, model_calls.CAT),
        cut_off(words=TALK, family=family),
        model_calls.whole(None, model_calls.LS),
        cut_off(family=family),
    ]
    seen = model_calls._play(
        db, make, monkeypatch, managed, script, family=family, steps=8
    )

    client = seen.go()

    assert model_calls._run(db, seen).status == "completed", client
    assert model_calls._ran(seen) == ["ls", "cat cart.py", "ls"]
    asked = [call["messages"] for call in seen.calls]
    assert [sum(map(_notices, messages)) for messages in asked] == [0, 0, 1, 1, 2, 2, 3]
    # each call begins with the whole of the one before
    for n, (earlier, later) in enumerate(zip(asked, asked[1:]), start=1):
        assert later[: len(earlier)] == earlier and later != earlier, n
    # it is a message of its own behind the newest result, and says how many steps are left by
    # the rule of the results, whose own line stays what it was at the first of these replies
    told = [m for m in asked[-1] if _notices(m)]
    assert {m["role"] for m in told} == {"user"}
    left = [line for m in told for line in model_calls._of_steps(m["content"])]
    assert left == [model_calls._left(4, 8), model_calls._close(2, 8)]
    assert told[-1]["content"] == f"{NOTICE}\n{model_calls._close(2, 8)}"
    assert asked[-1][-1] == told[-1]
    results = [m["content"] for m in asked[-1] if m["role"] == "tool"]
    of_steps = [model_calls._of_steps(text) for text in results]
    assert of_steps == [[], [], [model_calls._left(3, 8)]]

    # it is said to the model alone. The thread holds nothing of the replies that were cut off,
    # and beside the next calls the engine keeps which steps they were and why the Run went on
    stored = model_calls._thread(db, seen)
    assert [m.role for m in stored] == ["user"] + ["assistant", "tool"] * 3 + [
        "assistant"
    ]
    contents = "".join(m.content for m in stored)
    assert NOTICE not in contents and TALK not in contents and NOTICE not in client
    beside = [
        m.meta_data.get(condensation.NOTE_KEY) for m in stored if m.role == "assistant"
    ]
    assert beside == [
        {"text": model_calls.LOOK, "step": 1},
        {"text": model_calls.FOUND, "step": 3, "went_on": [[2, "cut_off"]]},
        {"step": 5, "went_on": [[4, "cut_off"]]},
        None,
    ]
    assert '"type": "error"' not in client and seen.waited == []
    # every reply was made and is paid for, those that were cut off as well
    assert managed.billing.count("settle") == len(seen.calls) == 7


@pytest.mark.invariant("INV-COD-36")
@pytest.mark.parametrize("reason", ["stop", None])
def test_a_reply_whose_reasoning_never_ended_is_asked_for_again(
    db, make, managed, monkeypatch, reason
):
    """GPT-OSS on Bedrock: the answer calls itself whole, or says nothing of its end, and is not."""
    end = [model_calls._delta({}, reason)] if reason else []
    turn = [*model_calls._turn(f"<reasoning>{TALK}"), *end]
    script = [
        lambda body: model_calls._answer([*turn, model_calls._usage(body)]),
        model_calls.whole(None, model_calls.LS),
    ]
    seen = model_calls._play(
        db, make, monkeypatch, managed, script, family="gpt_oss"
    )
    client = seen.go()
    assert model_calls._run(db, seen).status == "completed", client
    assert len(seen.waited) == orchestrator_core.CALL_FAULT_WAITS[0]
    assert model_calls._ran(seen) == ["ls"] and len(seen.calls) == 3


@pytest.mark.invariant("INV-INF-09")
def test_reasoning_in_many_envelopes_is_not_the_reply_of_a_run(
    db, make, managed, monkeypatch
):
    """A Run reads GPT-OSS through the same reader as the route: what Bedrock wraps in envelopes
    of its own, one after another, is reasoning and is neither shown nor kept as the reply."""
    envelopes = [
        model_calls._delta({"content": f"<reasoning>{part}</reasoning>"})
        for part in ("Think ", "some more.")
    ]
    turn = [*envelopes, *model_calls._turn("The cart is fixed.")]
    turn.append(model_calls._delta({}, "stop"))
    script = [lambda body: model_calls._answer([*turn, model_calls._usage(body)])]
    seen = model_calls._play(db, make, monkeypatch, managed, script, family="gpt_oss")

    client = seen.go()

    assert model_calls._run(db, seen).status == "completed", client
    stored = model_calls._thread(db, seen)
    said = [m.content for m in stored if m.role == "assistant"]
    assert said == ["The cart is fixed."]
    assert "<reasoning>" not in client


@pytest.mark.invariant("INV-COD-39", "INV-COD-38")
def test_a_later_run_is_not_told_of_an_earlier_ones_cut_off_replies(
    db, make, managed, monkeypatch
):
    script = [cut_off(), model_calls.whole(None, model_calls.LS)]
    first = model_calls._play(db, make, monkeypatch, managed, script)
    first.go()
    again = model_calls._play(db, make, monkeypatch, managed, [], after=first)
    again.go()
    assert model_calls._run(db, again).status == "completed"
    assert sum(map(_notices, first.calls[-1]["messages"])) == 1
    assert sum(map(_notices, again.calls[0]["messages"])) == 0


@pytest.mark.invariant("INV-COD-39", "INV-COD-36")
def test_the_owner_pays_for_one_more_cut_off_reply_in_a_row(
    db, make, managed, monkeypatch
):
    """The Run ends in words that name the limit. What was away in between made nothing to pay for
    and has tries of its own."""
    waits = orchestrator_core.CALL_FAULT_WAITS
    away = model_calls.BROKEN["the provider is away"]
    script = [cut_off(), away, model_calls.whole(None, model_calls.LS)]
    script += [cut_off(words=TALK), away, away, away, cut_off()]
    seen = model_calls._play(db, make, monkeypatch, managed, script)

    client = seen.go()

    run = model_calls._run(db, seen)
    assert (run.status, run.error) == ("failed", safe_errors.REPLY_CUT_OFF), client
    assert len(seen.calls) == len(script)
    # only a call that failed is waited for, as long as its place among the tries says
    assert len(seen.waited) == waits[0] + sum(waits)
    assert f'"type": "error", "content": "{safe_errors.REPLY_CUT_OFF}"' in client
    # the four replies that came are paid for, the call of the third step and the four beside it
    assert managed.billing.count("settle") == len(script) - 4
    # what the model said last is not in the thread
    assert [m.role for m in model_calls._thread(db, seen)] == [
        "user",
        "assistant",
        "tool",
    ]
    assert "output tokens" in safe_errors.REPLY_CUT_OFF


@pytest.mark.invariant("INV-COD-39")
def test_the_budget_ends_a_run_whose_replies_are_cut_off(
    db, make, managed, monkeypatch
):
    """Each of them is a turn: it is told as one, and the last turn is the last."""
    script = [model_calls.whole(None, model_calls.LS), cut_off()]
    script += [model_calls.whole(None, model_calls.LS), cut_off()]
    seen = model_calls._play(db, make, monkeypatch, managed, script, steps=4)
    seen.go()
    run = model_calls._run(db, seen)
    assert (run.status, run.error) == ("failed", safe_errors.REPLY_CUT_OFF)
    assert len(seen.calls) == 4
    told = seen.calls[2]["messages"][-1]["content"]
    assert told == f"{NOTICE}\n{model_calls._left(2, 4)}"
    assert seen.calls[3]["messages"][-1]["content"].endswith(model_calls.LAST)


@pytest.mark.invariant("INV-COD-39")
def test_what_a_model_is_told_when_its_run_goes_on():
    say = coding_tool.goes_on_text
    assert say("cut_off", 3, 10) == NOTICE
    assert say("cut_off", 9, 10) == f"{NOTICE}\n{model_calls._close(2, 10)}"
    assert say("cut_off", None, None) == NOTICE
    assert say("unread_call", 9, 10) == f"{UNREAD_NOTICE}\n{model_calls._close(2, 10)}"
    # a reason that this version does not know (another one stored it) is not made up
    assert say("some_other", 3, 10) == ""
    for word in (
        "limit of output tokens",
        "cut off",
        "smaller steps",
        "call the next tool",
    ):
        assert word in NOTICE
    for word in (
        "could not be read",
        "no tool call of that reply was run",
        "one valid JSON object",
        r"a line break inside a text as \n",
        "reply in words alone",
    ):
        assert word in UNREAD_NOTICE


# --- INV-COD-39 in the condensed context ---------------------------------------------------------


def _item(name, role, *calls, content=None, **more):
    payload = {
        "role": role,
        "content": f"words of {name}" if content is None else content,
    }
    if role == "assistant" and calls:
        payload["tool_calls"] = [
            json.loads(condensing._call_envelope(call, "terminal", {"command": "x"}))[0]
            for call in calls
        ]
    elif role == "tool":
        payload["tool_call_id"] = calls[0] if calls else None
    return condensation.Item(name, role, payload, **more)


SYSTEM = {"role": "system", "content": "s"}


def _told(items, turns, now):
    return condensation.with_platform_lines(
        items, turns, now, "[step {}]".format, lambda reason, step: f"({reason} {step})"
    )


@pytest.mark.invariant("INV-COD-39", "INV-COD-38")
def test_a_masked_or_summarised_exchange_goes_without_what_the_platform_said_there():
    turn = condensation.Turn
    items = [
        _item("u0", "user"),
        _item("a1", "assistant", "c1"),
        _item("t1", "tool", "c1"),
        _item("a2", "assistant", "c2"),
        _item("t2", "tool", "c2"),
    ]
    turns = {"a1": turn(2, ((1, "cut"),)), "a2": turn(5, ((3, "cut"), (4, "cut")))}
    told = _told(items, turns, turn(7, ((6, "cut"),)))

    assert [item.before for item in told] == [
        (),
        ("(cut 2)",),
        (),
        ("(cut 4)", "(cut 5)"),
        (),
        (),
    ]
    # a result keeps the line of the first step after it, and what is said of the reply that is
    # asked for now is the end of the context, no message of the thread
    assert [item.line for item in told] == [
        None,
        None,
        "[step 3]",
        None,
        "[step 6]",
        None,
    ]
    assert told[-1].id not in {item.id for item in items} and told[-1].steering
    shown = condensation.Conversation(told, condensation.State())
    sent = [m["content"] for m in shown.build(SYSTEM)]
    assert sent == [
        "s",
        "words of u0",
        "(cut 2)",
        "words of a1",
        "words of t1\n[step 3]",
        "(cut 4)",
        "(cut 5)",
        "words of a2",
        "words of t2\n[step 6]",
        "(cut 7)",
    ]
    # it is counted where it stands, and is neither the task nor the request of the Run
    assert shown.size(SYSTEM) == sum(map(condensation.estimate, shown.build(SYSTEM)))
    assert [items[at].id for at in shown.head] == ["u0"]
    # the exchange that is masked goes without it, and so does what the summary is told
    masked = condensation.Conversation(told, condensation.State(mask_id="t1"))
    text = json.dumps(masked.build(SYSTEM))
    assert "(cut 2)" not in text and "(cut 4)" in text and "(cut 7)" in text
    transcript = shown.transcript([unit for unit in shown.units if unit.tool])
    assert "words of a2" in transcript and "(cut" not in transcript
    # without a turn that is asked for, a context outside a Run's loop, nothing is added
    assert len(_told(items, turns, None)) == len(items)


@pytest.mark.invariant("INV-COD-12")
def test_calls_that_are_kept_as_text_and_their_results_are_one_exchange():
    long = "x" * (condensation.ARGUMENT_LIMIT + 1)
    write = call(
        "file_editor", command="create", path="/workspace/a.py", file_text=long
    )
    items = [
        _item("u0", "user"),
        _item("a1", "assistant", content=f"I write it. {write}"),
        _item("t1", "tool", "call_1"),
        _item("a2", "assistant", content=f"Two. {shell('ls')} {shell('pwd')}"),
        _item("t2", "tool", "call_2"),
        _item("u3", "user"),
        _item("a4", "assistant", content=f"Three. {shell('cat a.py')}"),
    ]
    conversation = condensation.Conversation(items, condensation.State())
    assert [(u.start, u.end) for u in conversation.units if u.tool] == [
        (1, 3),
        (3, 5),
        (6, 7),
    ]
    sent = conversation.build(SYSTEM)
    # each result follows its call as text, and a call that has none is said to have none
    unknown = condensation.TEXT_RESULT.format(
        content=condensation.ACTION_OUTCOME_UNKNOWN
    )
    assert [(m["role"], m["content"]) for m in sent[1:]] == [
        ("user", "words of u0"),
        ("assistant", items[1].payload["content"]),
        ("user", "Tool output:\nwords of t1"),
        ("assistant", items[3].payload["content"]),
        ("user", "Tool output:\nwords of t2"),
        ("user", unknown),
        ("user", "words of u3"),
        ("assistant", items[6].payload["content"]),
        ("user", unknown),
    ]
    assert not any("tool_call_id" in message for message in sent)
    assert conversation.size(SYSTEM) == sum(map(condensation.estimate, sent))

    # masking shortens both sides of such an exchange, as it does where calls are data
    masked = condensation.Conversation(items, condensation.State(mask_id="t1"))
    _, _, wrote, answered, *rest = masked.build(SYSTEM)
    (short,) = text_calls.calls_in(wrote["content"])
    assert wrote["content"].startswith("I write it. ") and long not in wrote["content"]
    assert short["arguments"]["path"] == "/workspace/a.py"
    assert short["arguments"]["file_text"] == condensation.MASK_ARGUMENT.format(
        chars=len(long)
    )
    assert answered["content"].startswith("Tool output:\n[output of ")
    assert rest[0]["content"] == items[3].payload["content"]
    # a summary is told of both, and a result of no call at all stays out
    transcript = conversation.transcript([u for u in conversation.units if u.tool])
    assert "words of t1" in transcript and "words of t2" in transcript
    stray = [items[0], _item("t9", "tool", "call_9"), *items[1:3]]
    alone = condensation.Conversation(stray, condensation.State()).build(SYSTEM)
    assert "words of t9" not in json.dumps(alone)


# --- INV-RUN-10: no worker decides alone how a Run ends ------------------------------------------


def _base_workers():
    folder = Path(orchestrator_core.__file__).parents[1] / "workers" / "base_workers"
    trees = {
        path.stem: ast.parse(path.read_text(encoding="utf-8"))
        for path in sorted(folder.glob("*.py"))
        if path.stem != "__init__"
    }
    return {
        name: tree
        for name, tree in trees.items()
        if "async def stream" in ast.unparse(tree)
    }


@pytest.mark.invariant("INV-RUN-10", "INV-COD-39", "PI-13")
def test_every_worker_asks_the_engine_what_its_turn_was_and_raises_what_fails():
    """The proofs above play one model of each worker; this one finds a worker that they miss."""
    workers = _base_workers()
    assert len(workers) == 11
    for name, tree in workers.items():
        source = ast.unparse(tree)
        calls = [ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)]
        # asked once, before anything of the turn is saved or its status is written
        assert calls.count("self._judge_turn") == 1, name
        judged = source.index("self._judge_turn(")
        for does in ("self.finalize_conversation(", "_native_exec.update_run_status("):
            assert does in source and source.index(does) > judged, (name, does)
        assert "_flag_empty_turn" not in source, name
        # a failure is raised: no worker tells the client of one, or swallows it
        assert "'type': 'error'" not in source, name
        stream = next(
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.AsyncFunctionDef) and n.name == "stream"
        )
        guard = next(n for n in stream.body if isinstance(n, ast.Try) and n.finalbody)
        assert all(
            ast.unparse(caught.body[-1]) == "raise" for caught in guard.handlers
        ), name


# --- what the clients of the operator's own servers hand over ------------------------------------


def _client_of(monkeypatch, module, answer):
    class Client(httpx.AsyncClient):
        def __init__(self, *args, **kwargs):
            super().__init__(transport=httpx.MockTransport(answer))

    fake = types.SimpleNamespace(**{**vars(httpx), "AsyncClient": Client})
    monkeypatch.setattr(module, "httpx", fake)


def _normalised(stream):
    async def go():
        return [
            event async for event in DeltaNormalizer.async_iter_deltas(stream, "run_1")
        ]

    return asyncio.run(go())


READERS = ("_http_stream", "_http_stream_chat")


@pytest.mark.invariant("INV-COD-39", "INV-COD-36", "INV-RUN-10")
@pytest.mark.parametrize("reader", READERS)
def test_the_vllm_client_hands_over_how_a_reply_ended(monkeypatch, reader):
    """GAP-92: it gave the end of the stream a finish reason of its own ("stop"), and wrote what
    went wrong into the reply as if the model had said it."""
    path = (
        "/v1/chat/completions" if reader == "_http_stream_chat" else "/v1/completions"
    )
    read = getattr(vllm_raw_stream.VLLMRawStream(), reader)

    def ask(answer):
        body = _frames(path, answer)
        _client_of(
            monkeypatch,
            vllm_raw_stream,
            lambda request: httpx.Response(answer.status, text=body),
        )
        return _normalised(read(f"http://vllm.invalid{path}", {}))

    for reason in ("stop", "length", "abort", None):
        *words, end = ask(said("Hello", finish=reason))
        assert "".join(w["content"] for w in words if w["type"] == "content") == "Hello"
        # a stream with its end and no reason ended as streams do
        assert (end["type"], end["reason"]) == ("provider_finish", reason or "stop")
    assert ask(said("Hello", finish=None, done=False))[-1]["reason"] is None
    assert ask(said("Hello", garbage="no JSON"))[-1]["reason"] == "malformed_sse"
    # A frame that cannot be read leaves no whole reply, whatever word its server has for the
    # end; a reply that ran into its limit, or that says it broke off, keeps its word.
    for word, told in (
        ("eos", "malformed_sse"),
        ("end_turn", "malformed_sse"),
        ("length", "length"),
        ("abort", "abort"),
    ):
        answer = said("Hello", finish=word, garbage="no JSON")
        assert ask(answer)[-1]["reason"] == told, word
    for error in ({"message": "h-31"}, {"object": "error", "message": "h-31"}):
        frame = {"error": error} if "object" not in error else error
        body = f"data: {json.dumps(frame)}\n\ndata: [DONE]\n\n"
        _client_of(
            monkeypatch, vllm_raw_stream, lambda request: httpx.Response(200, text=body)
        )
        with pytest.raises(call_faults.ProviderFault):
            _normalised(read(f"http://vllm.invalid{path}", {}))
        # behind the first words of a reply it is that reply which broke off
        begun = f"{_frames(path, said('Hel', finish=None, done=False))}{body}"
        _client_of(
            monkeypatch, vllm_raw_stream, lambda request: httpx.Response(200, text=begun)
        )
        with pytest.raises(call_faults.BrokenAnswer):
            _normalised(read(f"http://vllm.invalid{path}", {}))
    for status, passes in ((503, True), (429, True), (400, False), (404, False)):
        with pytest.raises(RuntimeError) as failed:
            ask(said("h-31 has no memory left", status=status))
        assert str(failed.value) == f"vLLM answered with HTTP {status}."
        assert call_faults.is_passing(failed.value) is passes


@pytest.mark.invariant("INV-COD-39", "INV-RUN-10")
def test_the_ollama_client_hands_over_how_a_reply_ended(monkeypatch):
    def ask(answer):
        body = _frames("/api/chat", answer)
        _client_of(
            monkeypatch,
            ollama_client,
            lambda request: httpx.Response(answer.status, text=body),
        )
        stream = ollama_client.stream_ollama_raw([{"role": "user", "content": "Hi"}])
        return _normalised(stream)

    for reason in ("stop", "length"):
        assert ask(said("Hello", finish=reason))[-1]["reason"] == reason
    assert ask(said("Hello", garbage="no JSON"))[-1]["reason"] == "malformed_sse"
    for status, passes in ((503, True), (400, False)):
        with pytest.raises(RuntimeError) as failed:
            ask(said("h-31 has no memory left", status=status))
        assert str(failed.value) == f"Ollama answered with HTTP {status}."
        assert call_faults.is_passing(failed.value) is passes


@pytest.mark.invariant("INV-COD-39")
@pytest.mark.parametrize("reason", ["stop", "length", "abort"])
def test_the_platforms_own_model_server_says_why_its_engine_ended_a_reply(
    monkeypatch, reason
):
    """GAP-92: it said "stop" of every reply. vLLM and Ray are doubles here."""
    for name, members in {
        "ray": {"serve": SimpleNamespace(deployment=lambda **_: lambda cls: cls)},
        "vllm": {"SamplingParams": SimpleNamespace},
    }.items():
        module = types.ModuleType(name)
        vars(module).update(members)
        monkeypatch.setitem(sys.modules, name, module)
    name = "src.api.training.inference_worker"
    monkeypatch.delitem(sys.modules, name, raising=False)
    server = importlib.import_module(name)
    monkeypatch.delitem(sys.modules, name)

    async def generate(*args, **kwargs):
        for text, end in (("Hel", None), ("Hello", reason)):
            output = SimpleNamespace(text=text, finish_reason=end)
            yield SimpleNamespace(outputs=[output])

    deployment = object.__new__(server.VLLMDeployment)
    deployment.model_endpoint, deployment._lora_requests = "org/model", {}
    deployment.engine = SimpleNamespace(generate=generate)

    def ask(stream):
        async def body():
            return {"prompt": "Say hello.", "stream": stream}

        return deployment(SimpleNamespace(json=body))

    async def go():
        streamed = (await ask(True)).body_iterator
        return await ask(False), "".join([part async for part in streamed])

    whole, streamed = asyncio.run(go())
    assert whole["choices"][0]["finish_reason"] == reason
    frames = [line.removeprefix("data: ") for line in streamed.split("\n\n") if line]
    assert frames.pop() == "[DONE]"
    choices = [json.loads(frame)["choices"][0] for frame in frames]
    assert "".join(choice["text"] for choice in choices) == "Hello"
    assert [choice["finish_reason"] for choice in choices] == [None, None, reason]


# --- INV-RUN-11: what the log holds of a Run ------------------------------------------------------

#: What is said in a Run, from either side. The command's result repeats the command.
THOUGHT, WORDS = "perhaps the total begins at one", "I look for the start of the sum"
COMMAND, DECIDED = "grep -n start-of-total cart.py", "neither JSON nor a decision"
UNREAD, LAST = "echo half-a-call", "The sum began one too high"
SAID = [TASK, THOUGHT, WORDS, COMMAND, "output of", DECIDED, UNREAD, LAST]


def _logged(caplog, capsys):
    """All that Core's log says: its lines with their tracebacks, and what is printed beside it."""
    printed = capsys.readouterr()
    lines = [logging.Formatter().format(record) for record in caplog.records]
    return "\n".join([*lines, printed.out, printed.err])


@pytest.mark.invariant("INV-RUN-11", "INV-COD-10")
@pytest.mark.parametrize("kind", sorted(MODELS))
def test_the_log_holds_nothing_of_what_a_run_says_or_is_told(
    db, make, monkeypatch, caplog, capsys, kind
):
    """GAP-122: two workers wrote the whole conversation into the log with every call, and some a
    part of a call or of a decision that they could not read."""
    caplog.set_level(logging.DEBUG)
    unread = shell(UNREAD).replace("}}</fc>", "}</fc>")
    script = [
        said(f"{WORDS} {shell(COMMAND)}", thinks=THOUGHT),
        said(f"<decision>{DECIDED}</decision>{shell('ls')}"),
        said(shell("ls"), garbage=UNREAD),
        said(shell("ls")),
        said(f"{WORDS} {unread}"),
    ]
    seen = play(db, make, monkeypatch, kind, script)

    assert seen.ran[0] == COMMAND and TASK in _text(seen.calls[-1])
    logged = _logged(caplog, capsys)
    assert seen.bundle.run.id in logged
    assert [words for words in SAID if words in logged] == []


@pytest.mark.invariant("INV-RUN-11")
@pytest.mark.parametrize("kind", ["ollama", "servicenow"])
def test_the_log_holds_nothing_of_a_chat(db, make, monkeypatch, caplog, capsys, kind):
    """The two workers that wrote each conversation did so for a chat as well."""
    caplog.set_level(logging.DEBUG)
    script = [said(f"<decision>{DECIDED}</decision>{LAST}", thinks=THOUGHT)]
    chat = play(db, make, monkeypatch, kind, script, coding=False)

    assert chat.run.status == "completed" and TASK in _text(chat.calls[0])
    logged = _logged(caplog, capsys)
    assert chat.bundle.run.id in logged
    assert [words for words in SAID if words in logged] == []


@pytest.mark.invariant("INV-RUN-11", "INV-RUN-10")
@pytest.mark.parametrize("kind", WORKERS)
def test_the_log_holds_the_beginning_of_what_a_server_says_of_its_refusal(
    db, make, monkeypatch, caplog, capsys, kind
):
    """A server repeats what it was sent, and the key. The cloud's providers were quoted whole, in
    a text that the engine logs with every failure."""
    caplog.set_level(logging.DEBUG)
    key = "k-31-of-the-owner"
    refusal = f"no such field, key {key}, api_key: k-32, sent: {'.' * 400} {TASK}"
    seen = play(db, make, monkeypatch, kind, [said(refusal, status=400)], key=key)

    assert seen.run.status == "failed" and len(seen.calls) == 1
    logged = _logged(caplog, capsys)
    assert "HTTP 400" in logged and "no such field" in logged
    assert TASK not in logged and "k-32" not in logged
    assert kind in LOCAL or key not in logged


class _Socket:
    """The sandbox's end of a WebSocket: what it answers, in order, and then it is gone."""

    subprotocol = "projectdavid.code.v2"

    def __init__(self, frames):
        self.frames, self.sent = [json.dumps(frame) for frame in frames], []

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def recv(self):
        if not self.frames:
            raise ConnectionError("the sandbox is gone")
        return self.frames.pop(0)

    async def close(self):
        pass


#: How the sandbox quotes a code that it refuses: behind a colon, or on the next line.
QUOTED = {
    "behind a colon": f"Syntax Error during validation:\n{COMMAND}",
    "on the next line": f"Syntax Error during validation\n{COMMAND}: line 1",
}


@pytest.mark.invariant("INV-RUN-11")
@pytest.mark.parametrize("where", QUOTED)
def test_the_log_holds_nothing_of_what_a_runs_commands_are_and_print(
    monkeypatch, caplog, capsys, where
):
    """The computer's shell and the code interpreter: their code, what it prints, what the sandbox
    quotes of it, and the ticket that opens the room."""
    handlers = "src.api.entities_api.platform_tools.handlers"
    computer = importlib.import_module(f"{handlers}.computer.shell_command_client")
    interpreter = importlib.import_module(
        f"{handlers}.code_interpreter.code_execution_client"
    )
    caplog.set_level(logging.DEBUG)
    quoted = QUOTED[where]
    rooms = [
        _Socket([{"type": "shell_output", "content": LAST}, {"type": "x", "said": LAST}]),
        _Socket([{"type": "stdout", "content": LAST}, {"error": quoted}]),
    ]

    async def connect(address, **_kwargs):
        assert "ticket-1" in address
        return rooms.pop(0)

    monkeypatch.setattr(computer.websockets, "connect", connect)
    monkeypatch.setattr(interpreter.websockets, "connect", connect)

    async def go():
        told = []
        with pytest.raises(ConnectionError):  # when it asks for the files
            async for text in computer.run_commands([COMMAND], "room", "ticket-1"):
                told.append(text)
        async with interpreter.CodeExecutionClient("ticket-1") as client:
            with pytest.raises(ConnectionError):
                async for text in client.execute_code(COMMAND):
                    told.append(json.loads(text)["content"])
        return told

    assert asyncio.run(go()) == [LAST, "\n[Connection Error]\n", LAST, quoted]
    logged = _logged(caplog, capsys)
    assert "Syntax Error during validation" in logged  # the sandbox's own words are there
    assert [words for words in (*SAID, "ticket-1") if words in logged] == []


@pytest.mark.invariant("INV-RUN-11")
@pytest.mark.parametrize("where", QUOTED)
def test_the_log_holds_nothing_of_what_the_interpreter_says_of_a_failure(
    monkeypatch, caplog, capsys, where
):
    mixin = importlib.import_module(
        "src.api.entities_api.orchestration.mixins.code_interpreter_mixin"
    )
    caplog.set_level(logging.DEBUG)
    quoted = QUOTED[where]
    frames = [
        {"type": "stderr", "content": LAST},
        {"type": "error", "content": quoted},
        {"type": "status", "content": "complete"},
    ]
    answered = {}

    async def done(*args, **kwargs):
        answered.update(kwargs)
        return SimpleNamespace(id="action_1")

    async def at_once(function, *args):
        return function(*args)

    service = mixin.CodeInterpreterMixin()
    service._native_exec = SimpleNamespace(
        create_action=done, submit_tool_output=done, update_action_status=done
    )
    service.code_execution_client = SimpleNamespace(
        stream_output=lambda code, token: map(json.dumps, frames)
    )
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", agent.SECRET)
    monkeypatch.setattr(mixin, "run_tracked_sync", at_once)

    async def go():
        call = service.handle_code_interpreter_action(
            "thread_1", "run_1", "asst_1", {"code": COMMAND}, tool_call_id="call_1"
        )
        return [json.loads(frame) async for frame in call]

    assert asyncio.run(go())
    # the model is told what the sandbox said, and the log only that something failed
    assert LAST in answered["content"] and quoted in answered["content"]
    logged = _logged(caplog, capsys)
    assert "Sandbox stderr" in logged and "Syntax Error during validation" in logged
    assert [words for words in SAID if words in logged] == []
