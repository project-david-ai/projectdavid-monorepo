"""Prompt caching (specs/007-inference-accounting/contracts/prompt-caching.md): INV-RUN-08,
INV-CNV-10 and INV-INF-18.

A provider's prompt cache serves the start of a request again when an earlier request was all of
that start, and charges a fraction of its price for it. An agent sends its whole conversation with
every call, so this is most of what it pays for.

* What a Run's model is sent grows at its end (INV-RUN-08), from call to call and from one Run of a
  thread to the next: the clock stands still, and what no longer fits goes in large steps.
* The history that Redis holds of a thread is the thread, or its end (INV-CNV-10). It never comes
  back from an expiry with the newest message alone.
* One account serves every owner, so each request begins with its owner's mark, and what the cache
  served and stored is settled and shown (INV-INF-18).

The proofs take the whole way of a deployment: the messages and completions routes, Core's own
arbiter, selector and handler, the worker that they build for a managed model, the real history
cache, managed transport, usage ledger and billing client. Only the provider's endpoint, the
billing service and Redis are doubles.
"""

from __future__ import annotations

import asyncio
import copy
import importlib
import json
import re
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from projectdavid_common import ValidationInterface
from projectdavid_orm import Message, Run
from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from sqlalchemy import select

from src.api.entities_api.cache import message_cache
from src.api.entities_api.clients import bedrock_models, prompt_cache
from src.api.entities_api.orchestration.engine import orchestrator_core
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.utilities.conversation_truncator import (
    ConversationTruncator,
)

from invariant_support import SharedRedis, http_status

compat = importlib.import_module("test_openai_compat")
condensing = importlib.import_module("test_coding_condensation")
model_calls = importlib.import_module("test_coding_model_calls")
managed = condensing.managed  # the managed path switched on, over a double provider
world, claude = compat.world, compat.claude  # the compatible routes switched on
whole = model_calls.whole

FAMILIES = condensing.FAMILIES
#: The managed families whose host may serve the start of a request again, and the one whose
#: host keeps no prompt cache.
REUSED = sorted(set(FAMILIES) - {"qwen"})
MARK = re.compile(r"^\[cache mark [0-9a-f]{16}: not part of the task\]")
#: 2026-06-01, 09:00:05 UTC
MORNING = 1_780_304_405


class _Lists(Redis):
    """The deployment's Redis as the history cache uses it: lists that stay in this process."""

    def __init__(self) -> None:
        super().__init__()
        self.lists: dict = {}
        self.lives: dict = {}

    def lrange(self, key, start, end):
        assert (start, end) == (0, -1)
        return list(self.lists.get(key, []))

    def rpush(self, key, *values):
        self.lists.setdefault(key, []).extend(values)
        return len(self.lists[key])

    def rpushx(self, key, *values):
        return self.rpush(key, *values) if key in self.lists else 0

    def ltrim(self, key, start, end):
        assert end == -1
        self.lists[key] = self.lists.get(key, [])[start:]
        return True

    def expire(self, key, seconds):
        self.lives[key] = seconds
        return key in self.lists

    def delete(self, *keys):
        return sum(self.lists.pop(key, None) is not None for key in keys)

    def execute_command(self, *args, **options):
        raise AssertionError(f"This Redis command is not expected here: {args[0]}")


class _AsyncLists(AsyncRedis):
    """The same lists for a caller that awaits its commands."""

    def __init__(self, lists: _Lists) -> None:
        super().__init__()
        for name in ("lrange", "rpush", "rpushx", "ltrim", "expire", "delete"):
            setattr(self, name, self._awaited(getattr(lists, name)))

    @staticmethod
    def _awaited(command):
        async def call(*args):
            return command(*args)

        return call


class _Time:
    """The engine's clock: every look at it finds a second gone."""

    def __init__(self, now) -> None:
        self.now = now

    def time(self):
        self.now += 1
        return self.now - 1

    def __getattr__(self, name):
        return getattr(time, name)


class _Chat:
    """A thread whose messages and Runs go the whole way of a deployment."""

    def __init__(self, db, make, monkeypatch, managed, family, *, owner=None):
        self.db, self.make, self.monkeypatch, self.managed = (
            db,
            make,
            monkeypatch,
            managed,
        )
        self.bundle = condensing._bundle(
            db, make, model=FAMILIES[family], declared=False, owner=owner
        )
        # the Run that the bundle comes with is none of this chat's
        db.delete(self.bundle.run)
        db.commit()
        self.key = ApiKeyService(db).create_key(self.bundle.owner.id)[0]
        self.lists = _Lists()
        self.cache = message_cache.MessageCache(redis=self.lists)
        monkeypatch.setattr(message_cache, "get_sync_message_cache", lambda: self.cache)
        self.calls: list = []

    @property
    def history(self) -> str:
        return f"thread:{self.bundle.thread.id}:history"

    def post(self, content, *, role="user", route="create_message", **fields):
        """A message as a client posts it to Core's messages route."""
        routes = importlib.import_module("src.api.entities_api.routers.messages_router")
        message = ValidationInterface.MessageCreate(
            thread_id=self.bundle.thread.id,
            assistant_id=self.bundle.assistant.id,
            role=role,
            content=content,
            **fields,
        )
        caller = SimpleNamespace(user_id=self.bundle.owner.id, is_protected=False)
        return asyncio.run(
            getattr(routes, route)(
                message, redis=_AsyncLists(self.lists), auth_key=caller
            )
        )

    def run(self, script, *, at=MORNING, run=None):
        """A Run of this thread at the time ``at``, or a request that goes on with ``run``, over
        ``script``, the provider's answers in their order; what the provider was sent.
        """
        run = run or self.make.run(
            self.bundle.owner, self.bundle.thread, self.bundle.assistant
        )
        self.monkeypatch.setattr(orchestrator_core, "time", _Time(at))
        calls: list = []

        def endpoint(request):
            calls.append(json.loads(request.content))
            return script[len(calls) - 1](calls[-1])

        self.monkeypatch.setattr(self.managed.provider, "handler", endpoint)
        worker = self._worker()
        self.monkeypatch.setattr(
            importlib.import_module(worker.__module__),
            "get_cached_client",
            self.managed.client,
        )
        self.monkeypatch.setattr(worker, "_message_cache", self.cache)
        routes = importlib.import_module(
            "src.api.entities_api.routers.inference_router"
        )

        async def go():
            response = await routes.completions(
                routes.StatefulCompletionRequest(
                    model=self.bundle.model,
                    thread_id=self.bundle.thread.id,
                    message_id="message_any",
                    run_id=run.id,
                    assistant_id=self.bundle.assistant.id,
                    stream=True,
                ),
                redis=SharedRedis(),
                project_api_key=self.key,
            )
            return "".join([text async for text in response.body_iterator])

        self.said = asyncio.run(go())
        assert len(calls) == len(script), self.said
        self.calls += calls
        self.last_run = run
        return calls

    def answer(self, output):
        """The owner's program answers the call that the last Run waits for."""
        assert self.status() not in ("completed", "failed")
        rows = self.db.execute(
            select(Message)
            .where(
                Message.thread_id == self.bundle.thread.id, Message.role == "assistant"
            )
            .order_by(Message.sequence_no.desc())
        ).scalars()
        (call,) = json.loads(rows.first().content)
        route = "submit_tool_response"
        self.post(output, role="tool", route=route, tool_call_id=call["id"])

    def _worker(self):
        from src.api.entities_api.orchestration.engine.inference_arbiter import (
            InferenceArbiter,
        )
        from src.api.entities_api.orchestration.engine.inference_provider_selector import (
            InferenceProviderSelector,
        )

        selector = InferenceProviderSelector(InferenceArbiter(redis=SharedRedis()))
        handler, _ = selector.select_provider(self.bundle.model)
        return type(handler._get_specific_handler_instance(self.bundle.model))

    def status(self):
        self.db.expire_all()
        status = self.db.get(Run, self.last_run.id).status
        return getattr(status, "value", status)


def _spoken(call):
    """What a call says of the conversation: its messages without the system message."""
    return [m for m in call["messages"] if m["role"] != "system"]


def _system(call):
    """The text of a call's system message, also where it is sent in parts: Kimi's cache point
    stands between the instructions and the Run's start."""
    content = call["messages"][0]["content"]
    if isinstance(content, list):
        return "\n\n".join(part["text"] for part in content)
    return content


def _begins_with(later, earlier):
    """Whether a host that serves only whole earlier requests can serve all of ``earlier``."""
    sent = earlier["messages"]
    return (
        later["messages"][: len(sent)] == sent
        and len(later["messages"]) > len(sent)
        and later.get("tools") == earlier.get("tools")
    )


# --- INV-RUN-08: what a Run's model is sent grows at its end --------------------------------------


@pytest.mark.invariant("INV-RUN-08")
@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_each_run_of_a_chat_goes_on_from_all_that_the_one_before_was_sent(
    db, make, managed, monkeypatch, family
):
    """GAP-87: the clock stood still for coding Runs alone. In a chat each message is a Run of its
    own, and each began with a line that no request had begun with before, so a host with a prompt
    cache stored every conversation again at every message and served none of it."""
    chat = _Chat(db, make, monkeypatch, managed, family)
    chat.post("My name is Ada.")
    chat.run([whole("Hello Ada.")], at=MORNING)
    chat.post("Look it up.")
    chat.run([whole("I look.", model_calls.LS), whole("Done.")], at=MORNING + 600)
    chat.post("What is my name?")
    chat.run([whole("Ada.")], at=MORNING + 3_594)  # 09:59:59
    chat.post("And now?")
    chat.run([whole("Still Ada.")], at=MORNING + 3_595)  # 10:00:00

    goes_on = [
        _begins_with(later, earlier)
        for earlier, later in zip(chat.calls, chat.calls[1:])
    ]
    # The second call of the second Run always does. A Run does where the host may serve it, until
    # an hour ends; a host without a prompt cache has the clock of each Run to the second
    assert goes_on == (
        [False, True, False, False] if family == "qwen" else [True, True, True, False]
    )
    # and the clock, the last line of the system message, is all that ever changes: a host can
    # serve the instructions and tools again, and what was said is said again in the same words
    for earlier, later in zip(chat.calls, chat.calls[1:]):
        before, after = (_system(c).rsplit("\n\n", 1) for c in (earlier, later))
        assert before[0] == after[0] and earlier["tools"] == later["tools"]
        assert before[1].startswith("Today's date and time: ")
        said = _spoken(earlier)
        assert _spoken(later)[: len(said)] == said
    # no request asks its host to keep less than the whole of it
    assert "prompt_cache" not in json.dumps(chat.calls)


@pytest.mark.invariant("INV-RUN-08")
def test_where_only_the_instructions_are_kept_nothing_that_changes_stands_in_them(
    db, make, managed, monkeypatch
):
    """GAP-175: a deployment may ask Kimi's host for the explicit mode, in which it keeps a request
    up to the point that Core names and no more. The start of the Run stands behind the point."""
    monkeypatch.setenv("BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE", "true")
    chat = _Chat(db, make, monkeypatch, managed, "kimi")
    chat.post("Look it up.")
    chat.run([whole("I look.", model_calls.LS), whole("Done.")], at=MORNING)
    chat.post("And now?")
    chat.run([whole("Still done.")], at=MORNING + 600)

    asked, answered, next_run = chat.calls
    assert _begins_with(answered, asked) and not _begins_with(next_run, answered)
    for call in chat.calls:
        assert call["prompt_cache_options"] == {"mode": "explicit", "ttl": "30m"}
        kept, started = call["messages"][0]["content"]
        assert kept["prompt_cache_breakpoint"] == {"mode": "explicit"}
        assert kept == asked["messages"][0]["content"][0]
        assert call["tools"] == asked["tools"]
        assert started["text"].startswith("Run started at: 2026-06-01 09:")
        assert "prompt_cache_breakpoint" not in json.dumps([started, _spoken(call)])


@pytest.mark.invariant("INV-RUN-08")
@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_a_run_that_waited_for_its_client_goes_on_from_its_last_call(
    db, make, managed, monkeypatch, family
):
    """A Run that calls a function of its owner's ends its work there and goes on in another
    request, maybe in another process, once the owner's program has answered."""
    chat = _Chat(db, make, monkeypatch, managed, family)
    chat.post("What is it like in Paris?")
    ask = whole("I ask.", ("f", {"city": "Paris"}))
    chat.run([ask], at=MORNING)
    chat.answer('{"temp_c": 18}')
    # within an hour it is told the time at which it began
    chat.run([ask], at=MORNING + 3_590, run=chat.last_run)
    chat.answer('{"temp_c": 19}')
    # once its program has let it wait for a day it is told what day it is, at each call alike
    looks = whole("I look.", model_calls.LS)
    chat.run([looks, whole("Mild.")], at=MORNING + 86_400, run=chat.last_run)

    assert chat.status() == "completed"
    asked, again, next_day, answered = chat.calls
    assert _begins_with(again, asked) and _begins_with(answered, next_day)
    assert _spoken(next_day)[: len(_spoken(again))] == _spoken(again)
    assert [m["role"] for m in _spoken(answered)] == [
        "user",
        *["assistant", "tool"] * 3,
    ]
    assert not _begins_with(next_day, again)
    assert "time: 2026-06-01" in again["messages"][0]["content"]
    assert "time: 2026-06-02" in next_day["messages"][0]["content"]


@pytest.mark.invariant("INV-RUN-08")
def test_the_clock_is_the_runs_start_and_names_the_hour_where_a_prompt_is_served_again():
    from src.api.entities_api.orchestration.mixins.context_mixin import ContextMixin

    def clock(model, told=MORNING):
        context = ContextMixin()
        context._inference_model, context._run_clock = model, told
        return context._today()

    for model, spec in bedrock_models.MODELS.items():
        said = clock(f"bedrock/{model}")
        if spec.prompt_reuse:
            assert said == "2026-06-01, between 09:00 and 10:00 UTC", model
        else:
            assert said == "2026-06-01 09:00:05 UTC", model
    midnight = MORNING - 9 * 3_600 - 5
    for told, said in {
        midnight - 1: "2026-05-31, between 23:00 and 24:00 UTC",
        midnight: "2026-06-01, between 00:00 and 01:00 UTC",
    }.items():
        assert clock(FAMILIES["ergo"], told) == said
    # a model of another provider or of the deployment's own keeps the second, and so does one
    # that only sounds like a managed one
    for model in (
        "vllm/test-org/coder",
        "global.amazon.ergo-1.0",
        "together-ai/x",
        None,
    ):
        assert clock(model) == "2026-06-01 09:00:05 UTC", model
    # a context that is built outside a Run has no start to name
    now = datetime.now(timezone.utc)
    said = datetime.strptime(clock(None, None), "%Y-%m-%d %H:%M:%S UTC")
    assert abs((said.replace(tzinfo=timezone.utc) - now).total_seconds()) < 5


#: What an ordinary Run's history may take: the workers' window of 128,000 tokens times 0.8.
BUDGET = 102_400


@pytest.fixture
def four_characters(monkeypatch):
    """A token is four characters, as where no tokenizer can be loaded."""
    monkeypatch.setattr(
        ConversationTruncator,
        "_safe_load_tokenizer",
        classmethod(lambda cls, name: None),
    )


def _tokens(call):
    return sum(len(str(m["content"])) // 4 for m in call["messages"])


@pytest.mark.invariant("INV-RUN-08")
@pytest.mark.parametrize("family", ["ergo", "qwen"])
def test_a_chat_that_no_longer_fits_is_cut_in_steps_where_a_prompt_is_served_again(
    db, make, managed, monkeypatch, four_characters, family
):
    """GAP-87: once a conversation filled the budget, every call left out as much as it added, so
    each began at another message, and nothing of it could be served again."""
    chat = _Chat(db, make, monkeypatch, managed, family)
    for turn in range(19):
        role = "assistant" if turn % 2 else "user"
        condensing._store(db, chat.bundle, role, f"{turn:02d}" + "x" * 19_998)
    db.commit()
    for turn in range(19, 43, 2):
        chat.run([whole(f"{turn:02d}" + "y" * 19_998)], at=MORNING + turn)
        chat.post(f"{turn + 1:02d}" + "x" * 19_998)

    assert len(chat.calls) == 12
    starts = [_spoken(call)[0]["content"][:2] for call in chat.calls]
    goes_on = [
        _begins_with(later, earlier)
        for earlier, later in zip(chat.calls, chat.calls[1:])
    ]
    assert all(_tokens(call) <= BUDGET for call in chat.calls)
    # nothing is left out before it must be, and the newest message is always there
    assert starts[0] == "00" and len(_spoken(chat.calls[0])) == 19
    for at, call in enumerate(chat.calls):
        assert _spoken(call)[-1]["content"][:2] == f"{18 + 2 * at:02d}"
    if family == "qwen":
        # the budget is always full, and every call begins at another message
        assert starts == ["00", *[f"{first:02d}" for first in range(1, 23, 2)]]
        assert not any(goes_on)
        return
    # A quarter of the budget goes at once, five or six of these messages, and then nothing until
    # as much has been added again: here after two or three messages, each a twentieth of it.
    assert starts == [
        *["00"],
        *["06"] * 3,
        *["11"] * 2,
        *["16"] * 3,
        *["21"] * 2,
        *["26"],
    ]
    assert goes_on == [start == before for before, start in zip(starts, starts[1:])]
    assert all(_tokens(call) > BUDGET * 0.7 for call in chat.calls)


def _kept(roles, *, budget=400, sizes=None, in_steps=True):
    """The places of the messages that a cut to ``budget`` keeps, of messages with these roles
    and, where ``sizes`` does not say otherwise, ten tokens each."""
    conversation = [
        {
            "role": {"u": "user", "a": "assistant", "t": "tool"}[role],
            "content": f"{at:03d}".ljust(4 * (sizes or {}).get(at, 10), "."),
            **({"tool_call_id": "c"} if role == "t" else {}),
        }
        for at, role in enumerate(roles)
    ]
    cutter = ConversationTruncator("none", budget, 1.0)
    kept = cutter.truncate(copy.deepcopy(conversation), in_steps=in_steps)
    places = [int(m["content"][:3]) for m in kept]
    assert places == list(range(places[0], len(roles))), "only the oldest are left out"
    return places[0]


@pytest.mark.invariant("INV-RUN-08")
def test_a_cut_in_steps_leaves_out_whole_quarters_of_the_budget(four_characters):
    # one message more each time, over a budget that holds forty of them
    chat = "ua" * 36
    starts = [_kept(chat[:length]) for length in range(38, 73)]
    assert starts == [0] * 3 + [10] * 10 + [20] * 10 + [30] * 10 + [40] * 2
    # the exact cut, which a host without a prompt cache gets, begins elsewhere every time
    exact = [_kept(chat[:length], in_steps=False) for length in range(38, 73)]
    assert exact == [0] * 3 + list(range(1, 33))


@pytest.mark.invariant("INV-RUN-08")
def test_a_cut_in_steps_keeps_the_present_work_that_fits(four_characters):
    """The longer cut never leaves out a message of the present work that the exact one keeps, and
    what is kept never begins with a result whose call is gone."""
    # the request that a Run works on is kept as long as it fits, whatever the step would take
    assert _kept("ua" + "u" + "at" * 19) == 2
    assert _kept("ua" + "u" + "at" * 19, in_steps=False) == 1
    # a Run that outgrew its request goes on with whole exchanges, a quarter of the budget less
    longer = "u" + "at" * 30
    assert _kept(longer) == 31 and _kept(longer, in_steps=False) == 21
    assert longer[31] == "a" and longer[30] == "t"
    # its newest exchange stays, however long the result is
    big = "u" + "at" * 11
    assert _kept(big, sizes={22: 350}) == 21 and big[21:] == "at"
    # the results of one call go with it, however many there are
    several = "u" + "attt" * 12
    assert _kept(several) == 13 and _kept(several, in_steps=False) == 9
    assert several[10:14] == "ttta"
    # where nothing whole fits, it is the exact cut
    alone = "u" + "at" * 11
    assert (
        _kept(alone, sizes={22: 395})
        == 22
        == _kept(alone, sizes={22: 395}, in_steps=False)
    )


# --- INV-CNV-10: the history that Redis holds is the thread's ------------------------------------


@pytest.mark.invariant("INV-CNV-10")
@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_a_conversation_is_whole_again_after_a_pause(
    db, make, managed, monkeypatch, family
):
    """GAP-89: Redis lets go of a history an hour after its last message. The next message began
    a new one, and the model was sent that one message as if it were the whole conversation.
    """
    chat = _Chat(db, make, monkeypatch, managed, family)
    chat.post("My name is Ada.")
    chat.run([whole("Hello Ada.")], at=MORNING)
    if family != "kimi":  # a vision model's Runs read the thread itself
        assert chat.lists.lives[chat.history] == message_cache.REDIS_HISTORY_TTL
        assert chat.lists.delete(chat.history) == 1  # the hour is over
    chat.post("What is my name?")
    (call,) = chat.run([whole("Ada.")], at=MORNING + 7_200)

    assert [(m["role"], m["content"]) for m in _spoken(call)] == [
        ("user", "My name is Ada."),
        ("assistant", "Hello Ada."),
        ("user", "What is my name?"),
    ]


def _writers(chat):
    """Every way in which a message is added to a history that Redis holds."""
    thread = chat.bundle.thread.id
    awaited = message_cache.MessageCache(redis=_AsyncLists(chat.lists))
    said = {"role": "assistant", "content": "x"}
    return {
        "the messages route": lambda: chat.post("x"),
        "the route of a tool's output": lambda: chat.post(
            "x", role="tool", route="submit_tool_response", tool_call_id="call_1"
        ),
        "the engine": lambda: chat.cache.append_message_sync(thread, said),
        "a caller that awaits": lambda: asyncio.run(
            awaited.append_message(thread, said)
        ),
        "a caller that awaits another thread": lambda: asyncio.run(
            chat.cache.append_message(thread, said)
        ),
    }


@pytest.mark.invariant("INV-CNV-10")
def test_no_message_begins_a_history_and_every_one_goes_on_with_it(
    db, make, managed, monkeypatch
):
    chat = _Chat(db, make, monkeypatch, managed, "qwen")
    thread = chat.bundle.thread.id
    chat.post("My name is Ada.")
    for writer, write in _writers(chat).items():
        chat.lists.lists.clear()
        write()
        assert chat.lists.lists == {}, writer
        # the next reader takes the thread itself, and from then on each message is added to it
        read = len(chat.cache.get_history_sync(thread))
        assert read == len(chat.lists.lists[chat.history]) >= 1, writer
        write()
        assert len(chat.lists.lists[chat.history]) == read + 1, writer
        assert chat.lists.lives[chat.history] == message_cache.REDIS_HISTORY_TTL


@pytest.mark.invariant("INV-CNV-10")
@pytest.mark.invariant("INV-RUN-08")
@pytest.mark.parametrize("writer", ["the engine", "a caller that awaits", "the route"])
def test_a_long_history_is_the_threads_end_and_begins_at_the_same_message_for_a_while(
    writer,
):
    """Redis holds at most two hundred messages of a thread. They were left out one by one, so
    that every Run of a long chat began at another message, and nothing of it was served again.
    """
    from src.api.entities_api.routers.messages_router import _push_to_redis

    lists = _Lists()
    awaited = _AsyncLists(lists)
    cache = message_cache.MessageCache(redis=lists)

    def write(message):
        if writer == "the engine":
            cache.append_message_sync("t", message)
        elif writer == "a caller that awaits":
            asyncio.run(
                message_cache.MessageCache(redis=awaited).append_message("t", message)
            )
        else:
            row = SimpleNamespace(
                id="m",
                thread_id="t",
                model_dump=lambda exclude_unset: dict(message),
                **message,
            )
            asyncio.run(_push_to_redis(awaited, row))

    thread = [{"role": "user", "content": "0"}]
    cache.set_history_sync("t", thread)
    begins = []
    for number in range(1, 451):
        thread.append({"role": "user", "content": str(number)})
        write(thread[-1])
        held = cache.get_history_sync("t")
        assert held == thread[-len(held) :]
        assert (
            len(held) == len(thread) if len(thread) <= 200 else 151 <= len(held) <= 200
        )
        begins.append(int(held[0]["content"]))
        # a history that was read from the thread meanwhile begins with the same message
        read = message_cache.MessageCache(redis=_Lists())
        read.set_history_sync("t", thread)
        assert read.get_history_sync("t") == held
    assert begins == sorted(begins)
    assert sorted(set(begins)) == list(range(0, 301, 50))


def _held(lists, thread_id):
    return [json.loads(m)["content"] for m in lists.lrange(f"thread:{thread_id}:history", 0, -1)]


def _written(db, make, thread_owner):
    thread = make.thread(thread_owner)
    assistant = make.assistant(thread_owner)
    service = MessageService()
    return thread, [
        service.create_message(
            ValidationInterface.MessageCreate(
                thread_id=thread.id,
                assistant_id=assistant.id,
                role="user",
                content=content,
            ),
            user_id=thread_owner.id,
        )
        for content in ("my password is hunter2", "what did I say?")
    ]


@pytest.mark.invariant("INV-CNV-10")
def test_a_deleted_message_leaves_the_history_that_a_model_is_sent(
    db, make, monkeypatch
):
    """GAP-153: a deleted message stayed in the thread's copy in Redis, which each later message
    kept alive, so a password that its owner had deleted went on reaching the provider."""
    lists = _Lists()
    cache = message_cache.MessageCache(redis=lists)
    monkeypatch.setattr(message_cache, "get_sync_message_cache", lambda: cache)
    owner = make.user()
    thread, (secret, later) = _written(db, make, owner)
    cache.get_history_sync(thread.id)
    assert "my password is hunter2" in _held(lists, thread.id)

    MessageService().delete_message(secret.id, owner.id)
    assert _held(lists, thread.id) == []
    assert [m["content"] for m in cache.get_history_sync(thread.id)] == [later.content]
    cache.append_message_sync(thread.id, {"role": "user", "content": "more"})
    assert "my password is hunter2" not in _held(lists, thread.id)


@pytest.mark.invariant("INV-CNV-10")
def test_a_history_loaded_while_a_message_is_deleted_is_not_kept(db, make, monkeypatch):
    """A load that read the thread before the deletion was committed stores what it read after
    the deletion answered."""
    from src.api.entities_api.services.message_service import MessageService as Service

    lists = _Lists()
    cache = message_cache.MessageCache(redis=lists)
    monkeypatch.setattr(message_cache, "get_sync_message_cache", lambda: cache)
    owner = make.user()
    thread, (secret, later) = _written(db, make, owner)
    read = Service.get_raw_messages_internal

    def read_then_delete(self, thread_id):
        loaded = read(self, thread_id)
        Service().delete_message(secret.id, owner.id)
        return loaded

    monkeypatch.setattr(Service, "get_raw_messages_internal", read_then_delete)
    cache.get_history_sync(thread.id)
    monkeypatch.setattr(Service, "get_raw_messages_internal", read)
    assert "my password is hunter2" not in _held(lists, thread.id)
    assert [m["content"] for m in cache.get_history_sync(thread.id)] == [later.content]


@pytest.mark.invariant("INV-CNV-10")
def test_nothing_is_deleted_while_the_history_cannot_be_dropped(db, make, monkeypatch):
    class _Gone(_Lists):
        def rpush(self, key, *values):
            raise ConnectionError("Redis is away")

    cache = message_cache.MessageCache(redis=_Gone())
    monkeypatch.setattr(message_cache, "get_sync_message_cache", lambda: cache)
    owner = make.user()
    _, (secret, _) = _written(db, make, owner)
    assert http_status(MessageService().delete_message, secret.id, owner.id) == 503
    assert db.get(Message, secret.id) is not None


@pytest.mark.invariant("INV-IAM-16")
def test_an_erasure_fences_the_histories_that_it_takes_from(db, make, erase, monkeypatch):
    """A Run of another account that loads a kept thread while its owner is erased must not keep
    what it read."""
    lists = _Lists()
    owner, other = make.user(), make.user()
    thread = make.thread(owner, participants=[other])
    thread_id, owner_id = thread.id, owner.id
    erase.module.Redis.from_url = lambda *args, **kwargs: lists
    lists.scan_iter = lambda match, count: iter(())
    lists.close = lambda: None
    assert erase(owner_id) == (204, None)
    message_cache.MessageCache(redis=lists).set_history_sync(
        thread_id, [{"role": "user", "content": "the erased owner's words"}]
    )
    assert _held(lists, thread_id) == []


@pytest.mark.invariant("INV-IAM-16")
@pytest.mark.parametrize("family", ["qwen"])
def test_a_tool_message_of_a_chat_records_its_run(db, make, managed, monkeypatch, family):
    chat = _Chat(db, make, monkeypatch, managed, family)
    chat.post("Look it up.")
    chat.run([whole("I look.", model_calls.LS), whole("Done.")])
    (tool,) = db.execute(
        select(Message).where(
            Message.thread_id == chat.bundle.thread.id, Message.role == "tool"
        )
    ).scalars()
    assert tool.run_id == chat.last_run.id


# --- INV-INF-18: one cache, many owners ----------------------------------------------------------

#: The managed models, and whether the host of each may serve the start of a prompt again: what
#: contracts/prompt-caching.md says of them, and where it says how each is known.
HOSTS = {
    "global.amazon.ergo-1.0": True,
    "us.amazon.ergo-1.0": True,
    "global.moonshotai.kimi-k3.1": True,
    "global.moonshotai.kimi-k3": True,
    "openai.gpt-oss-120b-1:0": True,
    "openai.gpt-oss-20b-1:0": True,
    "qwen.qwen3-next-80b-a3b": False,
    "qwen.qwen3-coder-next": False,
    "qwen.qwen3-vl-235b-a22b": False,
}


@pytest.mark.invariant("INV-INF-18", "INV-RUN-08")
def test_every_managed_model_says_what_its_host_does():
    models = bedrock_models.MODELS
    assert {model: spec.prompt_reuse for model, spec in models.items()} == HOSTS
    assert {
        model for model in HOSTS if bedrock_models.may_reuse_prompts(f"bedrock/{model}")
    } == {model for model, reused in HOSTS.items() if reused}
    # a new model has no cache until someone has looked at its host and says so here
    assert bedrock_models.BedrockModel("x", 1, "x", ()).prompt_reuse is False


@pytest.mark.invariant("INV-INF-18")
@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_no_two_owners_requests_begin_alike_where_a_prompt_is_served_again(
    db, make, managed, monkeypatch, family
):
    """GAP-88: one account asks for every owner of the deployment, and a provider keeps a prompt
    cache for an account. Two owners whose requests began alike read each other's entries, and
    the second could tell from its usage that somebody had sent the same text before."""
    ada, bob = make.user(), make.user()
    said = []
    for owner in (ada, ada, bob):
        chat = _Chat(db, make, monkeypatch, managed, family, owner=owner)
        chat.post("My name is Ada.")
        chat.run([whole("I look.", model_calls.LS), whole("Done.")], at=MORNING)
        said.append(chat.calls)
    texts = [json.dumps(calls) for calls in said]

    if family == "qwen":
        # no cache, no mark: this host is sent what Core wrote, for every owner alike
        assert texts[0] == texts[1] == texts[2] and "cache mark" not in texts[0]
        return
    marks = [prompt_cache.owner_mark(owner.id) for owner in (ada, ada, bob)]
    assert marks[0] != marks[2] and not {ada.id, bob.id} & set(texts[0].split('"'))
    for mark, calls, text in zip(marks, said, texts):
        assert MARK.fullmatch(mark)
        for call in calls:
            # at the head of the messages and of the tools: no template puts anything of the
            # caller's before both of them
            assert call["messages"][0]["role"] == "system"
            assert _system(call).startswith(f"{mark}\n\n### ")
            function = call["tools"][0]["function"]
            assert list(function)[:2] == ["name", "description"]
            assert function["description"].startswith(mark)
        # there and nowhere else
        assert text.count("cache mark") == 2 * len(calls) == text.count(mark)
    # every request of an owner has the same one, and without it the owners' requests are alike
    assert texts[0] == texts[1]
    assert texts[0].replace(marks[0], "") == texts[2].replace(marks[2], "")


@pytest.mark.invariant("INV-INF-18")
def test_a_request_with_an_explicit_cache_point_has_the_mark_before_it(
    db, make, managed, monkeypatch
):
    """Kimi may be asked to keep the prompt up to a point that Core names, after the
    instructions. The mark stands in that part, so what such a host keeps is the owner's."""
    monkeypatch.setenv("BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE", "true")
    owner = make.user()
    chat = _Chat(db, make, monkeypatch, managed, "kimi", owner=owner)
    chat.post("My name is Ada.")
    (call,) = chat.run([whole("Hello Ada.")], at=MORNING)
    mark = prompt_cache.owner_mark(owner.id)

    assert call["prompt_cache_options"] == {"mode": "explicit", "ttl": "30m"}
    stable, started = call["messages"][0]["content"]
    assert stable["prompt_cache_breakpoint"] == {"mode": "explicit"}
    assert stable["text"].startswith(f"{mark}\n\n### ")
    assert started["text"].startswith("Run started at: ")
    assert call["tools"][0]["function"]["description"].startswith(mark)


@pytest.mark.invariant("INV-INF-18")
def test_the_call_that_writes_a_summary_has_its_owners_mark_too(
    db, make, managed, monkeypatch
):
    """The one call that Core makes for itself in a Run, with instructions that are the same for
    every owner: a coding Run's context is summarised."""
    seen = model_calls._play(
        db, make, monkeypatch, managed, [whole("All tests pass.")], family="gpt_oss"
    )
    for turn in range(30):
        condensing._store_command(db, seen.bundle, turn)

    said = seen.go()

    assert condensing._status(db, seen.bundle.run.id) == "completed", said
    asked, answered = seen.calls
    mark = prompt_cache.owner_mark(seen.bundle.owner.id)
    assert asked["messages"][0]["content"] == (
        f"{mark}\n\n{condensing.condensation.SUMMARY_INSTRUCTION} 1,500 words."
    )
    assert answered["messages"][0]["content"].startswith(f"{mark}\n\n")
    assert "All tests pass." in json.dumps(answered["messages"])


ROUTES = {
    "chat completions": lambda world, **fields: compat._complete(world, **fields),
    "responses": lambda world, **fields: compat._respond(world, **fields),
    "messages": lambda world, **fields: compat._message(world, **fields),
}


def _with_tariffs(world):
    """The billing service with the tariff of each family."""
    billing = condensing._ManagedBilling()
    world.billing.post = billing.post
    return billing


@pytest.mark.invariant("INV-INF-18")
@pytest.mark.parametrize("route", sorted(ROUTES))
@pytest.mark.parametrize("family", REUSED)
def test_a_callers_request_begins_with_the_mark_of_its_keys_owner(
    claude, family, route
):
    world, model = claude, FAMILIES[family]
    _with_tariffs(world)
    world.provider.frames = _usage(cached_tokens=0, cache_write_tokens=0)
    mark = prompt_cache.owner_mark(world.owner.id)
    # whatever a caller writes stands behind the caller's own mark
    forged = prompt_cache.owner_mark("user_other")
    system = f"{forged}\n\nBe brief."
    said = {
        "chat completions": {
            "messages": [{"role": "system", "content": system}, *compat.OK_PROMPT]
        },
        "responses": {"instructions": system},
        "messages": {"system": system},
    }[route]

    assert ROUTES[route](world, model=model, **said).status_code == 200
    assert ROUTES[route](world, model=model).status_code == 200

    marked, bare = world.provider.calls
    user = {"role": "user", "content": "Say hello."}
    assert marked["messages"] == [
        {"role": "system", "content": f"{mark}\n\n{forged}\n\nBe brief."},
        user,
    ]
    # a request without a system message gets one that says the mark and nothing else
    assert bare["messages"] == [{"role": "system", "content": mark}, user]


@pytest.mark.invariant("INV-INF-18")
def test_the_mark_stands_first_and_changes_nothing_else():
    mark = prompt_cache.owner_mark("user_1")
    assert MARK.fullmatch(mark) and "user_1" not in mark
    assert (
        prompt_cache.owner_mark("user_1") == mark != prompt_cache.owner_mark("user_2")
    )
    for nobody in (None, "", 7):
        with pytest.raises(ValueError):
            prompt_cache.owner_mark(nobody)

    parts = [{"type": "text", "text": "Be brief."}]
    user = {"role": "user", "content": "hello"}
    look = {
        "type": "function",
        "function": {"parameters": {"type": "object"}, "name": "look"},
    }
    push = {"type": "function", "function": {"name": "push", "description": "Pushes."}}
    kept = copy.deepcopy((parts, user, look, push))

    def marked(messages, tools=None):
        return prompt_cache.mark_request(messages, tools, "user_1")

    # a text, a list of parts, a system message without a word, and none
    for content, begins in {
        "Be brief.": f"{mark}\n\nBe brief.",
        "": mark,
        None: mark,
    }.items():
        system = {"role": "system", "content": content, "name": "s"}
        assert marked([system, user]) == ([{**system, "content": begins}, user], None)
        assert system["content"] == content
    # parts keep their number, for a part may end what a host keeps: the mark goes into the first
    # text, and stands alone where the first part is none
    more = [*parts, {"type": "text", "text": "Run started at: then"}]
    point = {**parts[0], "prompt_cache_breakpoint": {"mode": "explicit"}}
    picture = {"type": "image_url", "image_url": {"url": "data:,"}}
    for content, begins in (
        (parts, [{"type": "text", "text": f"{mark}\n\nBe brief."}]),
        (
            [point, more[1]],
            [{**point, "text": f"{mark}\n\nBe brief."}, more[1]],
        ),
        ([picture, *parts], [{"type": "text", "text": mark}, picture, *parts]),
        ([], [{"type": "text", "text": mark}]),
    ):
        kept_parts = copy.deepcopy(content)
        messages, _ = marked([{"role": "system", "content": content}, user])
        assert messages[0]["content"] == begins
        assert content == kept_parts
    for without in ([user], []):
        assert marked(without) == (
            [{"role": "system", "content": mark}, *without],
            None,
        )
    # a system message further on is not the start of the request
    later = [user, {"role": "system", "content": "Be brief."}]
    assert marked(later)[0] == [{"role": "system", "content": mark}, *later]

    # the first tool alone, its name and then the mark before everything else
    _, tools = marked([user], [look, push])
    assert json.dumps(tools[0]["function"]) == json.dumps(
        {"name": "look", "description": mark, "parameters": {"type": "object"}}
    )
    assert tools[0]["type"] == "function" and tools[1] == push
    _, tools = marked([user], [push, look])
    assert tools == [
        {
            "type": "function",
            "function": {"name": "push", "description": f"{mark}\nPushes."},
        },
        look,
    ]
    assert marked([user], [])[1] == []
    assert (parts, user, look, push) == kept


def _usage(**details):
    """A whole reply whose prompt of 100 tokens the host served and stored in part."""
    frames = compat.Provider.reply("Hello!")
    frames[-1]["usage"] = {
        "prompt_tokens": 100,
        "completion_tokens": 9,
        "total_tokens": 109,
        "prompt_tokens_details": details,
        "completion_tokens_details": {"reasoning_tokens": 0},
    }
    return frames


@pytest.mark.invariant("INV-INF-18")
@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_what_a_host_served_and_stored_is_settled_and_shown_apart(claude, family):
    world = claude
    billing = _with_tariffs(world)

    def ask(route, **fields):
        return ROUTES[route](world, model=FAMILIES[family], **fields)

    # GPT-OSS has a price for all its input, and none for a token that is stored
    stored = 0 if family == "gpt_oss" else 30
    world.provider.frames = _usage(cached_tokens=60, cache_write_tokens=stored)
    replies = {route: ask(route) for route in sorted(ROUTES)}
    if family == "qwen":
        # A host that is taken to keep no prompt cache: its requests had no mark, and no price
        # was agreed. The call is not settled, and what it reported stays for a person to look at.
        assert {reply.status_code for reply in replies.values()} == {502}
        assert (billing.count("admit"), billing.count("settle")) == (3, 0)
        rows = compat._attempts(world)
        assert {
            (row.cached_input_tokens, row.cache_write_input_tokens) for row in rows
        } == {(60, 30)}
        world.provider.frames = _usage(cached_tokens=0, cache_write_tokens=30)
        assert ask("chat completions").status_code == 502
        world.provider.frames = _usage(cached_tokens=0, cache_write_tokens=0)
        assert ask("chat completions").status_code == 200
        assert (billing.count("admit"), billing.count("settle")) == (5, 1)
        return

    assert {reply.status_code for reply in replies.values()} == {200}
    apart = {"cached_tokens": 60, "cache_write_tokens": stored}
    usage = {route: reply.json()["usage"] for route, reply in replies.items()}
    chat = usage["chat completions"]
    assert (chat["prompt_tokens"], chat["prompt_tokens_details"]) == (100, apart)
    responses = usage["responses"]
    assert (responses["input_tokens"], responses["input_tokens_details"]) == (
        100,
        apart,
    )
    assert usage["messages"] == {
        "input_tokens": 40 - stored,
        "cache_creation_input_tokens": stored,
        "cache_read_input_tokens": 60,
        "output_tokens": 9,
    }
    # in a stream as in a whole reply
    text = ask(
        "chat completions", stream=True, stream_options={"include_usage": True}
    ).text
    frames = [
        json.loads(line[6:]) for line in text.split("\n\n") if line[:7] == "data: {"
    ]
    assert frames[-1]["usage"] == chat
    *_, last = compat._response_events(ask("responses", stream=True))
    assert last["response"]["usage"] == responses
    *_, told, _ = compat._response_events(ask("messages", stream=True))
    assert told["usage"] == usage["messages"]
    # the billing service reads the counts from the attempt's own record
    rows = compat._attempts(world)
    assert len(rows) == billing.count("admit") == billing.count("settle") == 6
    assert {
        (row.cached_input_tokens, row.cache_write_input_tokens) for row in rows
    } == {(60, stored)}
    if family == "gpt_oss":
        world.provider.frames = _usage(cached_tokens=60, cache_write_tokens=30)
        assert ask("chat completions").status_code == 502
        assert (billing.count("admit"), billing.count("settle")) == (7, 6)
