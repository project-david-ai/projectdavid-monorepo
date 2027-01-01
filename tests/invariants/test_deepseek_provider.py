"""DeepSeek's own API on the caller's own key (specs/005-run-execution, FR-032, INV-RUN-26).

Its chat form is the one of the other providers, with rules of its own. A request with functions
must bring back the reasoning of every earlier reply, whichever Run made it, or it is refused;
thinking is chosen by effort; the provider may say nothing for minutes; an account can run dry; and
two models read different kinds of input. The proofs take the whole way of a deployment: the
messages and completions routes, the Run's admission, Core's own arbiter, selector and handler, the
worker that they build, its real client, the history cache and the usage ledger.

Only DeepSeek's endpoint is a double, and the Rust parser of text calls, which this suite does not
build. The endpoint refuses what the documentation says the API refuses, and where the documentation
leaves a question open it takes the stricter answer. Read on 2027-01-01 at
https://api-docs.deepseek.com: ``/api/create-chat-completion/``, ``/guides/thinking_mode/``,
``/guides/vision/``, ``/quick_start/pricing/`` and ``/quick_start/error_codes/``.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
import time
from types import SimpleNamespace

import httpx
import pytest
from projectdavid_common import ValidationInterface
from projectdavid_orm import Message, Run
from sqlalchemy import select

from src.api.entities_api.cache import message_cache
from src.api.entities_api.clients import deepseek_models, unified_async_client
from src.api.entities_api.clients.call_faults import broke_off
from src.api.entities_api.orchestration.engine import orchestrator_core
from src.api.entities_api.orchestration.mixins.context_mixin import ContextMixin
from src.api.entities_api.services import reply_reasoning
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.services.runs_service import RunService
from src.api.entities_api.utilities import deadlines, safe_errors

from invariant_support import SharedRedis, answer

chats = importlib.import_module("test_prompt_cache")
reply_ends = importlib.import_module("test_coding_reply_ends")
text_calls = importlib.import_module("test_tool_history")

FLASH, PRO = "deepseek-ai/deepseek-flash", "deepseek-ai/deepseek-v4-pro"
KEY = "sk-of-the-caller"
FIELD = "reasoning_content"
LOOKUP = {
    "type": "function",
    "function": {
        "name": "weather",
        "description": "The weather of a city.",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}},
    },
}

#: What the documentation lists of a request, as far as Core could send it.
_FIELDS = frozenset(
    "messages model thinking reasoning_effort max_tokens stream stream_options temperature "
    "top_p tools tool_choice".split()
)
_ROLES = frozenset({"system", "user", "assistant", "tool"})
_READS_IMAGES = {"deepseek-flash": True, "deepseek-v4-pro": False}
#: The real client, which each thread of a test gives its own network.
_CLIENT = httpx.AsyncClient


class DeepSeek:
    """The endpoint: it answers its ``script`` in order, and refuses a request that breaks a rule."""

    def __init__(self) -> None:
        self.script: list = []
        self.calls: list[dict] = []
        self.sent: list[httpx.Request] = []
        self.refused: list[str] = []
        #: What was still open when its reader went away.
        self.closed: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.sent.append(request)
        self.calls.append(body)
        if why := self._refusal(body):
            self.refused.append(why)
            return _error(400, why)
        return self.script.pop(0)(body)

    @staticmethod
    def _refusal(body: dict) -> str | None:
        thinks = body.get("thinking", {}).get("type", "enabled") == "enabled"
        if unknown := set(body) - _FIELDS:
            return f"Unknown fields: {sorted(unknown)}"
        if body["model"] not in _READS_IMAGES:
            return "Model Not Exist"
        if body.get("reasoning_effort", "high") not in ("low", "high", "max"):
            return "Invalid reasoning_effort"
        if not 1 <= body.get("max_tokens", 1) <= 393_216:
            return "Invalid max_tokens value, the valid range of max_tokens is [1, 393216]"
        if thinks and body.get("tool_choice", "auto") not in ("auto", "none"):
            return "deepseek-reasoner does not support this tool_choice"
        open_calls: list = []
        for message in body["messages"]:
            role, content = message["role"], message.get("content")
            if role not in _ROLES:
                return f"Unknown role {role}"
            if role == "tool":
                if message.get("tool_call_id") not in open_calls:
                    return "Messages with role 'tool' must be a response to a message with 'tool_calls'"
                open_calls.remove(message["tool_call_id"])
                continue
            if open_calls:
                return "An assistant message with 'tool_calls' must be followed by tool messages"
            open_calls = [call["id"] for call in message.get("tool_calls", ())]
            if isinstance(content, list) and not _READS_IMAGES[body["model"]]:
                return "This model does not support image input"
            if role == "assistant" and body.get("tools") and not message.get(FIELD):
                return (
                    "The reasoning_content in the thinking mode must be passed back to the API."
                )
            if role != "assistant" and FIELD in message:
                return "Only an assistant message has reasoning_content"
        return "An answer is missing" if open_calls else None


def _error(status: int, message: str) -> httpx.Response:
    kind = {"message": message, "type": "invalid_request_error", "param": None}
    return httpx.Response(status, json={"error": {**kind, "code": kind["type"]}})


USAGE = {
    "prompt_tokens": 1_200,
    "completion_tokens": 90,
    "total_tokens": 1_290,
    "prompt_cache_hit_tokens": 1_024,
    "prompt_cache_miss_tokens": 176,
    "completion_tokens_details": {"reasoning_tokens": 64},
}


def _stream(*frames: str, closed: list | None = None, rest=None) -> httpx.Response:
    """An answer as server-sent events; ``rest`` is awaited behind them."""

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            for frame in frames:
                yield frame.encode()
            if rest is not None:
                async for frame in rest():
                    yield frame.encode()

        async def aclose(self):
            if closed is not None:
                closed.append("closed")

    headers = {"content-type": "text/event-stream"}
    return httpx.Response(200, stream=Body(), headers=headers)


def _chunk(model: str, delta: dict | None, finish: str | None = None, usage=None) -> str:
    choice = {"index": 0, "delta": delta, "logprobs": None, "finish_reason": finish}
    frame = {
        "id": "b7c1",
        "object": "chat.completion.chunk",
        "created": 1_798_761_600,
        "model": model,
        "system_fingerprint": "fp_1",
        "choices": [choice] if delta is not None else [],
        "usage": usage,
    }
    return f"data: {json.dumps(frame)}\n\n"


def replies(text="", *, thinks="", calls=(), finish=None, ends=True):
    """An answer in the chunks of the API: its thoughts and its words in pieces, each call's name
    first and its arguments behind it, and the tokens in a chunk of their own."""

    def respond(body):
        model = body["model"]
        frames = [": keep-alive\n\n"] * 2
        frames.append(_chunk(model, {"role": "assistant", "content": None, FIELD: ""}))
        for name, said in ((FIELD, thinks), ("content", text)):
            other = {"content": None} if name == FIELD else {FIELD: None}
            for start in range(0, len(said), 7):
                frames.append(_chunk(model, {name: said[start : start + 7], **other}))
        for index, (function, arguments) in enumerate(calls):
            made = {"index": index, "id": f"call_{index}_{abs(hash((thinks, text)))}"}
            first = {"name": function, "arguments": ""}
            opens = {**made, "type": "function", "function": first}
            frames.append(_chunk(model, {"tool_calls": [opens]}))
            written = json.dumps(arguments) if isinstance(arguments, dict) else arguments
            for start in range(0, len(written), 5):
                piece = {"arguments": written[start : start + 5]}
                frames.append(
                    _chunk(model, {"tool_calls": [{"index": index, "function": piece}]})
                )
        if ends:
            last = finish or ("tool_calls" if calls else "stop")
            frames.append(_chunk(model, {"content": "", FIELD: None}, last))
            if body.get("stream_options", {}).get("include_usage"):
                frames.append(_chunk(model, None, usage=USAGE))
            frames.append("data: [DONE]\n\n")
        return _stream(*frames)

    return respond


class Chat:
    """A thread of one owner whose messages and Runs go the whole way of a deployment."""

    def __init__(self, db, make, monkeypatch, *, tools=(LOOKUP,), owner=None):
        self.db, self.monkeypatch = db, monkeypatch
        self.owner = owner or make.user()
        self.thread, self.assistant = (
            make.thread(self.owner),
            make.assistant(self.owner, model=FLASH),
        )
        self.assistant.tool_configs = list(tools)
        db.commit()
        self.project_key = ApiKeyService(db).create_key(self.owner.id)[0]
        self.lists = chats._Lists()
        self.cache = message_cache.MessageCache(redis=self.lists)
        self.deepseek = DeepSeek()
        self.others: list[dict] = []
        self.last_run = None
        monkeypatch.setattr(message_cache, "get_sync_message_cache", lambda: self.cache)
        monkeypatch.setattr(ContextMixin, "_message_cache", self.cache, raising=False)
        monkeypatch.setattr(unified_async_client, "_ACTIVE_CLIENTS", {})
        monkeypatch.setitem(sys.modules, "fc_parser", text_calls.FC_PARSER)
        monkeypatch.setattr(orchestrator_core, "time", chats._Time(chats.MORNING))
        monkeypatch.setenv("TOGETHER_BASE_URL", "https://together.example.invalid/v1")
        monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
        served = self._serve

        class Client(_CLIENT):
            def __init__(self, *args, **kwargs):
                transport = httpx.MockTransport(served)
                super().__init__(transport=transport, headers=kwargs.get("headers"))

        monkeypatch.setattr(httpx, "AsyncClient", Client)

    def _serve(self, request):
        if request.url.host == "together.example.invalid":
            self.others.append(json.loads(request.content))
            said = replies("Another model speaks.", thinks="A thought of another.")
            return said({"model": "another"})
        return self.deepseek(request)

    def post(self, content, *, role="user", route="create_message", **fields):
        """A message as a client posts it to Core's messages route."""
        routes = importlib.import_module("src.api.entities_api.routers.messages_router")
        message = ValidationInterface.MessageCreate(
            thread_id=self.thread.id,
            assistant_id=self.assistant.id,
            role=role,
            content=content,
            **fields,
        )
        return asyncio.run(
            getattr(routes, route)(
                message,
                redis=chats._AsyncLists(self.lists),
                auth_key=SimpleNamespace(user_id=self.owner.id, is_protected=False),
            )
        )

    def admit(self, **fields):
        create = ValidationInterface.RunCreate(
            id="run_client_chosen",
            assistant_id=self.assistant.id,
            thread_id=self.thread.id,
            created_at=0,
            expires_at=0,
            instructions="",
            **fields,
        )
        return RunService().create_run(create, user_id=self.owner.id)

    def run(self, *script, model=None, goes_on=False, asked=None, **fields):
        """A Run of the thread over DeepSeek's answers, or the last one going on; its stored row.
        ``fields`` are the Run's own, ``asked`` those of the request that executes it."""
        if not goes_on:
            self.last_run = self.admit(**({"model": model} if model else {}), **fields).id
        self.deepseek.script = list(script)
        routes = importlib.import_module("src.api.entities_api.routers.inference_router")
        request = {
            "api_key": KEY,
            "model": model or self.assistant.model,
            **(asked or {}),
        }

        async def go():
            response = await routes.completions(
                routes.StatefulCompletionRequest(
                    thread_id=self.thread.id,
                    message_id="message_any",
                    run_id=self.last_run,
                    assistant_id=self.assistant.id,
                    stream=True,
                    **request,
                ),
                redis=SharedRedis(),
                project_api_key=self.project_key,
            )
            return "".join([text async for text in response.body_iterator])

        self.said = asyncio.run(go())
        return self.stored()

    def stored(self) -> Run:
        self.db.expire_all()
        return self.db.get(Run, self.last_run)

    @property
    def frames(self) -> list[dict]:
        found = (line.removeprefix("data: ") for line in self.said.splitlines() if line)
        return [json.loads(line) for line in found if line != "[DONE]"]

    def messages(self) -> list[Message]:
        self.db.expire_all()
        rows = (
            select(Message)
            .where(Message.thread_id == self.thread.id)
            .order_by(Message.sequence_no)
        )
        return list(self.db.execute(rows).scalars())

    def answer(self, output):
        """The owner's program answers the call that the last Run waits for."""
        (call,) = json.loads(self.messages()[-1].content)
        self.post(
            output, role="tool", route="submit_tool_response", tool_call_id=call["id"]
        )


def _status(run) -> str:
    return getattr(run.status, "value", run.status)


def _brought_back(call) -> list:
    """The reasoning that a request brings back with each earlier reply."""
    return [m.get(FIELD) for m in call["messages"] if m["role"] == "assistant"]


# --- the reasoning goes back with the thread -------------------------------------------------------

FIRST = "The user asks for the weather in Paris.\nI have a function for that."
SECOND = "18 °C: say that it is mild."
THIRD = "Oslo now. «Cold», I guess."


@pytest.mark.invariant("INV-RUN-26")
@pytest.mark.parametrize("cache", ["warm", "expired"])
def test_each_earlier_reply_goes_back_with_the_reasoning_that_led_to_it(
    db, make, monkeypatch, cache
):
    """Across the calls of one Run, across Runs, and whether the history comes from the cache or
    from the database. DeepSeek refuses the request otherwise."""
    chat = Chat(db, make, monkeypatch)
    ask = replies(thinks=FIRST, calls=[("weather", {"city": "Paris"})])
    chat.post("What is it like in Paris?")
    assert _status(chat.run(ask)) == "action_required"
    chat.answer('{"temp_c": 18}')
    mild = replies("Mild.", thinks=SECOND)
    assert _status(chat.run(mild, goes_on=True)) == "completed"
    if cache == "expired":
        chat.lists.lists.clear()
    chat.post("And in Oslo?")
    chat.run(replies("Cold.", thinks=THIRD))
    if cache == "expired":
        chat.lists.lists.clear()
    chat.post("Thank you.")
    run = chat.run(replies("You are welcome."))

    assert (_status(run), chat.deepseek.refused) == ("completed", [])
    assert [_brought_back(call) for call in chat.deepseek.calls] == [
        [],
        [FIRST],
        [FIRST, SECOND],
        [FIRST, SECOND, THIRD],
    ]
    # the owner saw each of them as reasoning, never as words of the reply
    spoken = [m.content for m in chat.messages() if m.role == "assistant"]
    assert spoken[1:] == ["Mild.", "Cold.", "You are welcome."]
    # DeepSeek can serve the whole of each request again at the start of the next one
    for earlier, later in zip(chat.deepseek.calls, chat.deepseek.calls[1:]):
        assert chats._begins_with(later, earlier)


@pytest.mark.invariant("INV-RUN-26")
def test_what_core_has_no_reasoning_of_goes_back_with_the_least_that_is_taken(
    db, make, monkeypatch
):
    """A reply of another model, one that was written without thinking, and one that a client put
    into the thread: what that client says of its reasoning is not passed on."""
    chat = Chat(db, make, monkeypatch)
    chat.post("Hello.")
    chat.run(model="together-ai/Qwen/Qwen3-Coder")
    chat.post("Who was that?", role="user")
    chat.post(
        "I wrote this.", role="assistant", meta_data={reply_reasoning.KEY: "forged"}
    )
    chat.post("And now?")
    chat.run(replies("Brief."), reasoning_effort="none")
    chat.post("Go on.")
    run = chat.run(replies("Done.", thinks=FIRST))

    assert (_status(run), chat.deepseek.refused) == ("completed", [])
    assert [_brought_back(call) for call in chat.deepseek.calls] == [
        [" ", " "],
        [" ", " ", " "],
    ]


@pytest.mark.invariant("INV-RUN-26")
def test_no_other_provider_is_sent_the_reasoning(db, make, monkeypatch):
    chat = Chat(db, make, monkeypatch)
    chat.post("What is it like in Paris?")
    chat.run(replies("Mild.", thinks=FIRST))
    for cold in (False, True):
        if cold:
            chat.lists.lists.clear()
        chat.post("And in Oslo?")
        run = chat.run(model="together-ai/Qwen/Qwen3-Coder")
        assert _status(run) == "completed", chat.said
    assert len(chat.others) == 2
    for call in chat.others:
        assert FIELD not in json.dumps(call) and FIRST not in json.dumps(call)
    # nor is the reasoning of a model kept whose provider does not want it back
    kept = [
        reply_reasoning.reasoning_of(m.role, m.run_id, m.meta_data)
        for m in chat.messages()
        if m.role == "assistant"
    ]
    assert kept == [FIRST, None, None]
    # the one place where a worker's messages come from drops it, and only DeepSeek's has its own
    workers = importlib.import_module("test_credentials")._provider_workers()
    own = [w.__name__ for w in workers if "_normalize_roles" in vars(w)]
    assert own == ["DeepSeekWorker"]
    message = {"role": "assistant", "content": "Mild.", FIELD: FIRST}
    assert ContextMixin._normalize_roles([message]) == [
        {"role": "assistant", "content": "Mild."}
    ]


@pytest.mark.invariant("INV-RUN-26")
def test_a_request_without_functions_carries_none_and_keeps_the_room(
    db, make, monkeypatch
):
    """The API takes no notice of the reasoning there, so it would only push messages out."""
    chat = Chat(db, make, monkeypatch, tools=())
    counted = []
    count = chats.ConversationTruncator._count_tokens_batch

    def counting(self, texts):
        counted.extend(texts)
        return count(self, texts)

    monkeypatch.setattr(chats.ConversationTruncator, "_count_tokens_batch", counting)
    chat.post("Tell me of Paris.")
    chat.run(replies("A city.", thinks=FIRST))
    chat.post("And of Oslo.")
    run = chat.run(replies("Another."))

    assert (_status(run), chat.deepseek.refused) == ("completed", [])
    for call in chat.deepseek.calls:
        assert "tools" not in call and FIELD not in json.dumps(call["messages"])
    assert FIRST not in "".join(counted)
    # it is kept all the same: the thread's next Assistant may have functions
    kept = chat.messages()[1]
    assert reply_reasoning.reasoning_of(kept.role, kept.run_id, kept.meta_data) == FIRST


@pytest.mark.invariant("INV-RUN-26", "INV-RUN-08")
def test_the_reasoning_that_goes_back_counts_as_a_part_of_the_context():
    truncator = chats.ConversationTruncator("none", 1_000, 0.8)
    truncator.tokenizer = None  # a token is four characters
    thought = {"role": "assistant", "content": "Yes.", FIELD: "x" * 2_000}
    talk = [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "a" * 1_000},
        thought,
        {"role": "user", "content": "b" * 1_000},
        thought,
        {"role": "user", "content": "c"},
    ]
    kept = truncator.truncate(talk)
    assert [m["content"][0] for m in kept] == ["B", "b", "Y", "c"]
    plain = [{k: v for k, v in m.items() if k != FIELD} for m in talk]
    assert truncator.truncate(plain) == plain
    # two replies that become one keep what led to each
    both = truncator.merge_consecutive_messages(
        [thought, {"role": "assistant", "content": "No.", FIELD: "y"}]
    )
    assert both == [
        {"role": "assistant", "content": "Yes.\nNo.", FIELD: "x" * 2_000 + "\ny"}
    ]


@pytest.mark.invariant("INV-RUN-26", "INV-COD-12")
def test_a_coding_run_brings_it_back_until_the_exchange_is_shortened(
    db, make, monkeypatch
):
    from src.api.entities_api.services import coding_condensation as condensation

    said, shell = reply_ends.said, reply_ends.shell
    script = [said(shell("ls"), thinks="Look."), said(shell("cat a"), thinks="Read.")]
    seen = reply_ends.play(db, make, monkeypatch, "deepseek_own", script)
    assert seen.run.status == "completed", seen.said
    assert [_brought_back(call) for call in seen.calls] == [
        [],
        ["Look."],
        ["Look.", "Read."],
    ]
    # an exchange that is sent in its short form keeps its calls alone
    replies_to = seen.calls[-1]["messages"][-2:]
    items = [
        condensation.Item(f"m{n}", message["role"], message)
        for n, message in enumerate(replies_to)
    ]
    unit = SimpleNamespace(start=0, end=2, tool=True)
    short = condensation.masked_unit(items, unit)
    assert FIELD not in short[0] and short[0]["tool_calls"]


@pytest.mark.invariant("INV-RUN-26")
def test_the_reasoning_of_a_turn_is_kept_once():
    """What the engine itself adds to a thread behind a reply is no second reply with the same
    thoughts."""
    from src.api.entities_api.orchestration.mixins.consumer_tool_handlers_mixin import (
        ConsumerToolHandlersMixin,
    )

    kept = []

    class Worker(ConsumerToolHandlersMixin):
        _turn_reasoning = ["A thought ", "in parts."]

        async def _transcript_assistant_id(self, thread_id, assistant_id, run_id):
            return assistant_id

        def get_function_call_state(self):
            return None

        def _save_assistant_message(self, *reply, reasoning=None, **options):
            kept.append((reply[-1], reasoning))

    worker = Worker()

    async def go():
        for said in ("", "The answer.", "A note of the engine."):
            await worker.finalize_conversation(said, "thread", "assistant", "run")

    asyncio.run(go())
    assert kept == [
        ("The answer.", "A thought in parts."),
        ("A note of the engine.", None),
    ]


@pytest.mark.invariant("INV-RUN-26", "INV-CNV-11")
def test_only_the_engine_writes_the_reasoning_of_a_reply(db, make, monkeypatch):
    chat = Chat(db, make, monkeypatch)
    service = MessageService()
    common = dict(
        thread_id=chat.thread.id,
        content="Mild.",
        assistant_id=chat.assistant.id,
        sender_id=chat.assistant.id,
        is_last_chunk=True,
        reasoning=FIRST,
    )
    for wrong in (
        dict(role="assistant", user_id=chat.owner.id, run_id="run_x"),
        dict(role="assistant"),
        dict(role="user", run_id="run_x"),
    ):
        with pytest.raises(ValueError):
            service.save_assistant_message_chunk(**common, **wrong)
    assert chat.messages() == []
    # and nothing that is not the engine's reply is read as one
    told = {reply_reasoning.KEY: FIRST}
    for role, run_id, kept in (
        ("user", "run_x", told),
        ("assistant", None, told),
        ("assistant", "run_x", {reply_reasoning.KEY: 7}),
        ("assistant", "run_x", json.dumps(told)),
        ("assistant", "run_x", None),
    ):
        assert reply_reasoning.reasoning_of(role, run_id, kept) is None
    assert reply_reasoning.reasoning_of("assistant", "run_x", told) == FIRST


# --- what a request asks for -----------------------------------------------------------------------


@pytest.mark.invariant("INV-RUN-26", "INV-RUN-14")
def test_thinking_is_asked_for_as_the_request_the_run_or_the_assistant_says(
    db, make, monkeypatch
):
    chat = Chat(db, make, monkeypatch)
    off, on = {"type": "disabled"}, {"type": "enabled"}
    cases = [
        # the Assistant's, the Run's, the request's; what DeepSeek is asked
        (None, None, None, (None, None)),  # its own default
        ("max", None, None, (on, "max")),
        ("max", "low", None, (on, "low")),
        ("max", "low", "high", (on, "high")),
        ("max", "none", None, (off, None)),
        ("none", None, None, (off, None)),
        ("none", None, "low", (on, "low")),
        ("medium", None, None, (None, None)),  # chosen for another model
    ]
    for of_assistant, of_run, of_request, asked in cases:
        chat.assistant.reasoning_effort = of_assistant
        db.commit()
        chat.post("Go on.")
        run = chat.run(
            replies("Done."),
            **({"reasoning_effort": of_run} if of_run else {}),
            asked={"reasoning_effort": of_request} if of_request else None,
        )
        assert _status(run) == "completed", (of_assistant, of_run, of_request, chat.said)
        call = chat.deepseek.calls[-1]
        assert (call.get("thinking"), call.get("reasoning_effort")) == asked
    # an effort that DeepSeek does not have is refused before anything is written
    status, said = answer(chat.admit, reasoning_effort="medium")
    assert status == 422 and "none, low, high, max" in said


@pytest.mark.invariant("INV-RUN-26", "INV-RUN-14")
def test_a_request_says_what_was_chosen_and_nothing_that_the_api_does_not_know(
    db, make, monkeypatch
):
    chat = Chat(db, make, monkeypatch)
    chat.post("Hello.")
    chat.run(replies("Hi."), temperature=0.3, top_p=0.9, max_completion_tokens=500)
    chat.post("Hello again.")
    chat.run(replies("Hi again."), model=PRO)

    own, left = chat.deepseek.calls
    assert (own["model"], left["model"]) == ("deepseek-flash", "deepseek-v4-pro")
    assert (own["temperature"], own["top_p"], own["max_tokens"]) == (0.3, 0.9, 500)
    # the Assistant's, which nobody touched, and no limit but the model's own
    assert (left["temperature"], left["top_p"]) == (1.0, 1.0)
    assert "max_tokens" not in left
    for call, sent in zip(chat.deepseek.calls, chat.deepseek.sent, strict=True):
        assert str(sent.url) == "https://api.deepseek.com/chat/completions"
        assert sent.headers["authorization"] == f"Bearer {KEY}"
        assert call["stream"] is True
        assert call["stream_options"] == {"include_usage": True}
        # the functions go as data, and the model is told of no other form of a call
        assert call["tools"] == [LOOKUP] and call["tool_choice"] == "auto"
        assert "<fc>" not in json.dumps(call["messages"])


@pytest.mark.invariant("INV-RUN-26")
def test_a_deployment_may_reach_the_api_at_another_address(db, make, monkeypatch):
    chat = Chat(db, make, monkeypatch)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://gateway.example.invalid/deepseek/")
    chat.post("Hello.")
    chat.run(replies("Hi."))
    (sent,) = chat.deepseek.sent
    assert str(sent.url) == "https://gateway.example.invalid/deepseek/chat/completions"


@pytest.mark.invariant("INV-RUN-26")
def test_images_go_to_the_model_that_reads_them_and_no_other_is_asked(
    db, make, monkeypatch
):
    picture = "data:image/png;base64,iVBORw0KGgo="
    hydrated = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "What is this?"},
                {"type": "image", "image": picture},
            ],
        }
    ]
    chat = Chat(db, make, monkeypatch)
    chat.post("What is this?")
    monkeypatch.setattr(
        MessageService, "get_formatted_messages_internal", lambda *a, **k: hydrated
    )
    chat.cache.set_history_sync(
        chat.thread.id,
        [{"role": "user", "content": "What is this?", "attachments": [{"file_id": "f"}]}],
    )
    run = chat.run(replies("A dot."))
    assert _status(run) == "completed", chat.said
    (call,) = chat.deepseek.calls
    assert call["messages"][-1]["content"] == [
        {"type": "text", "text": "What is this?"},
        {"type": "image_url", "image_url": {"url": picture}},
    ]
    run = chat.run(model=PRO)
    assert (_status(run), run.last_error) == ("failed", deepseek_models.TEXT_NO_IMAGES)
    assert len(chat.deepseek.calls) == 1
    # of a model that is not known here DeepSeek says itself what it reads
    assert deepseek_models.deepseek_model("deepseek-ai/deepseek-v5").vision is None


# --- how a call can end ----------------------------------------------------------------------------


def fails(status, message="h-31 says no"):
    return lambda body: _error(status, message)


def raises(fault):
    def respond(body):
        raise fault

    return respond


def breaks_off(*frames, fault):
    async def rest():
        raise fault
        yield

    return lambda body: _stream(
        *(_chunk(body["model"], {"content": f}) for f in frames), rest=rest
    )


FAULTS = {
    "the key is wrong": (fails(401), "provider_config_error", None),
    "the account is empty": (
        fails(402),
        "provider_config_error",
        safe_errors.PROVIDER_UNPAID,
    ),
    "too many requests": (fails(429), None, safe_errors.PROVIDER_AWAY),
    "a server error": (fails(500), None, safe_errors.PROVIDER_AWAY),
    "the server is busy": (fails(503), None, safe_errors.PROVIDER_AWAY),
    "nobody answers": (
        raises(httpx.ConnectError("no route to h-31")),
        None,
        safe_errors.PROVIDER_AWAY,
    ),
    "the answer is late": (
        raises(httpx.ReadTimeout("h-31 is slow")),
        None,
        safe_errors.PROVIDER_AWAY,
    ),
    "the connection breaks off": (
        breaks_off("Mild, I th", fault=httpx.ReadError("reset by h-31")),
        None,
        safe_errors.PROVIDER_BROKE_OFF,
    ),
    "there is no end": (
        replies("Mild, I th", ends=False),
        None,
        safe_errors.PROVIDER_BROKE_OFF,
    ),
    "the servers are full": (
        replies("Mild, I th", finish="insufficient_system_resource"),
        None,
        safe_errors.PROVIDER_BROKE_OFF,
    ),
    "the provider gave up": (
        replies("Mild, I th", finish="aborted"),
        None,
        safe_errors.PROVIDER_BROKE_OFF,
    ),
    "the answer is withheld": (
        replies("Mild, I th", finish="content_filter"),
        None,
        safe_errors.PROVIDER_WITHHELD,
    ),
    "the request is wrong": (fails(422), None, safe_errors.RUN_FAILED),
}


@pytest.mark.invariant("INV-RUN-26", "INV-RUN-10")
def test_a_call_that_fails_ends_the_run_in_words_that_say_what_failed(
    db, make, monkeypatch
):
    for name, (fault, code, words) in FAULTS.items():
        chat = Chat(db, make, monkeypatch)
        chat.post("What is it like in Paris?")
        run = chat.run(fault)
        config = "Provider configuration error."
        assert _status(run) == "failed", name
        assert (run.last_error or "").startswith(words or config), (name, run.last_error)
        (error,) = (f for f in chat.frames if f.get("type") == "error")
        assert error.get("code") == code, name
        assert words == safe_errors.RUN_FAILED or (words or config) in json.dumps(error)
        assert "h-31" not in chat.said + str(run.last_error), name
        # nothing of it is kept, one call was made, and the thread is free for the next Run
        assert [m.role for m in chat.messages()] == ["user"], name
        assert len(chat.deepseek.calls) == 1, name
        assert _status(chat.run(replies("Mild."))) == "completed", name


@pytest.mark.invariant("INV-RUN-26")
def test_a_reply_that_reaches_its_limit_ends_with_the_words_that_it_has(
    db, make, monkeypatch
):
    chat = Chat(db, make, monkeypatch)
    chat.post("Tell me of Paris.")
    run = chat.run(replies("Paris is a", thinks=FIRST, finish="length"))
    assert (_status(run), chat.messages()[-1].content) == ("completed", "Paris is a")
    # one that is cut off in a call has nothing to end with, and runs nothing
    chat.post("And the weather?")
    cut = replies("I look.", calls=[("weather", '{"city": "Par')], finish="length")
    run = chat.run(cut)
    assert _status(run) == "failed"
    (error,) = (f for f in chat.frames if f.get("type") == "error")
    assert error["code"] == "output_limit_exceeded"
    assert chat.messages()[-1].role == "user"
    assert not broke_off("length")


@pytest.mark.invariant("INV-RUN-26", "INV-RUN-04")
def test_a_cancel_ends_a_call_while_the_provider_says_nothing(db, make, monkeypatch):
    """The API holds a request for up to ten minutes before the first word and sends only comments
    meanwhile. A cancel was seen when the next piece of the reply came."""
    chat = Chat(db, make, monkeypatch)
    chat.post("Hello.")
    service, started = RunService(), {}

    def silent(body):
        async def rest():
            started["at"] = time.monotonic()
            asyncio.get_running_loop().call_later(
                0.2,
                lambda: service.cancel_run(chat.last_run, user_id=chat.owner.id),
            )
            for _ in range(200):
                yield ": keep-alive\n\n"
                await asyncio.sleep(0.1)

        return _stream(rest=rest, closed=chat.deepseek.closed)

    run = chat.run(silent)
    took = time.monotonic() - started["at"]
    assert _status(run) in ("cancelled", "cancelling"), chat.said
    assert took < 5, f"the call went on for {took:.1f} s"
    assert chat.deepseek.closed == ["closed"]
    assert [m.role for m in chat.messages()] == ["user"]


@pytest.mark.invariant("INV-RUN-26", "INV-RUN-15")
def test_a_wait_ends_with_its_run_and_at_its_deadline_as_what_it_was():
    import threading

    async def silent():
        yield "a"
        await asyncio.sleep(30)
        yield "b"

    async def go(deadline, stop_after):
        stopped, got = threading.Event(), []
        if stop_after is not None:
            threading.Timer(stop_after, stopped.set).start()
        try:
            async for item in deadlines.before_deadline(silent(), deadline, stopped):
                got.append(item)
        except BaseException as ended:
            return got, type(ended)
        return got, None

    began = time.monotonic()
    late = deadlines.STOP_LOOK_SECONDS * 1.5
    for stop_after in (0.1, late):  # before the first look, and behind it
        ended = asyncio.run(go(None, stop_after))
        assert ended == (["a"], asyncio.CancelledError), stop_after
    assert asyncio.run(go(time.time() + 0.3, None)) == (["a"], TimeoutError)
    assert time.monotonic() - began < 5


# --- what a call is counted as, and the calls beside a Run's own ------------------------------------


@pytest.mark.invariant("INV-RUN-26", "INV-INF-02")
def test_the_tokens_of_a_call_are_recorded_with_their_parts(db, make, monkeypatch):
    from projectdavid_orm.projectdavid_orm.inference_usage import InferenceUsageAttempt

    monkeypatch.setenv("INFERENCE_USAGE_PERSISTENCE", "1")
    chat = Chat(db, make, monkeypatch)
    chat.post("Hello.")
    run = chat.run(replies("Hi.", thinks=FIRST))
    assert _status(run) == "completed", chat.said
    db.expire_all()
    (attempt,) = db.query(InferenceUsageAttempt).all()
    assert (attempt.provider, attempt.run_id) == ("deepseek-ai", run.id)
    assert (attempt.input_tokens, attempt.output_tokens, attempt.total_tokens) == (
        1_200,
        90,
        1_290,
    )
    assert attempt.cached_input_tokens == 1_024
    assert attempt.reasoning_output_tokens == 64


@pytest.mark.invariant("INV-RUN-26")
def test_a_call_beside_the_loop_is_answered_without_thinking(monkeypatch):
    """A summary or a plain completion has a short limit, which the thinking would use up."""
    from src.api.entities_api.orchestration.mixins.condensation_mixin import (
        CondensationMixin,
    )
    from src.api.entities_api.orchestration.workers.deepseek.deepseek_native import (
        DeepSeekWorker,
    )
    from src.api.entities_api.services.stateless_inference_service import (
        StatelessInferenceService,
    )

    asked = []

    class Worker(CondensationMixin):
        PLAIN_CALL_OPTIONS = DeepSeekWorker.PLAIN_CALL_OPTIONS
        _condensation_requested_model = FLASH
        _condensation_api_key = KEY

        def _get_client_instance(self, api_key):
            assert api_key == KEY
            return self

        def stream_chat_completion(self, **kwargs):
            asked.append(kwargs)

            async def frames():
                yield {"choices": [{"delta": {"content": "Short."}}]}

            return frames()

        async def _condensation_text(self, raw):
            return "".join([f["choices"][0]["delta"]["content"] async for f in raw])

    worker = Worker()
    talk = [{"role": "user", "content": "Hello."}]
    assert asyncio.run(worker._condensation_complete(talk, 300)) == "Short."
    selector = SimpleNamespace(
        select_provider_worker=lambda model: (worker, "deepseek-flash")
    )
    plain = StatelessInferenceService(selector=selector).create_completion(
        model=FLASH,
        messages=talk,
        provider_api_key=KEY,
        max_tokens=50,
        temperature=0.2,
        top_p=1.0,
    )
    assert asyncio.run(plain) == "Short."
    assert [call["thinking"] for call in asked] == [{"type": "disabled"}] * 2
    assert [call["max_tokens"] for call in asked] == [300, 50]


# --- the models -------------------------------------------------------------------------------------


@pytest.mark.invariant("INV-RUN-26", "INV-RUN-10")
def test_a_name_is_served_unless_deepseek_ended_it_or_never_had_it():
    refusal = deepseek_models.refusal
    for served in (FLASH, PRO, "deepseek-ai/deepseek-v5", f" {FLASH} "):
        assert refusal(served) is None, served
        assert deepseek_models.deepseek_model(served) is not None, served
    for ended in ("deepseek-chat", "deepseek-reasoner"):
        said = refusal(f"deepseek-ai/{ended}")
        assert ended in said and "2026-07-24" in said and FLASH in said
        assert deepseek_models.deepseek_model(f"deepseek-ai/{ended}") is None
    for unknown in ("DeepSeek-V3", "deepseek", "", "gpt-5", "deepseek-flash/x"):
        assert refusal(f"deepseek-ai/{unknown}") == deepseek_models.TEXT_UNKNOWN
        assert deepseek_models.deepseek_model(f"deepseek-ai/{unknown}") is None
    assert refusal("DeepSeek-AI/deepseek-flash") == deepseek_models.TEXT_UNKNOWN
    for other in ("together-ai/deepseek-ai/DeepSeek-V3", "vllm/deepseek", None, 7):
        assert refusal(other) is None and not deepseek_models.is_deepseek(other)
        assert deepseek_models.deepseek_model(other) is None


@pytest.mark.invariant("INV-RUN-26", "INV-COD-12")
def test_a_coding_run_has_the_room_that_deepseek_documents():
    from src.api.entities_api.services import coding_condensation, coding_tool

    for model in (FLASH, PRO):
        assert coding_tool.completion_cap(model) == 393_216
        assert coding_condensation.context_window(model) == 1_048_576
    # of a model that came out later Core claims nothing
    usual = coding_condensation.settings().default_window
    for model in ("deepseek-ai/deepseek-v5", "together-ai/deepseek-ai/DeepSeek-V3"):
        assert coding_tool.completion_cap(model) is None
        assert coding_condensation.context_window(model) == usual
