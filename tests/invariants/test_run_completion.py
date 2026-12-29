"""Run execution context: no run is completed with nothing done (PI-13, INV-RUN-09).

PI-13: a model turn with no reply and no tool call completes no run. A model that thinks and then
stops, or whose stream has nothing in it, leaves nothing for the user to read and nothing to run.
Core used to save the empty ``<think></think>`` wrapper that it keeps in
place of the reasoning as the agent's message, put it into the thread's history and complete the
run (GAP-19). The rule has two halves, and each half has its own proofs:

* a worker saves nothing and completes nothing when a turn ends empty, and changes nothing for a
  turn that ends with a reply or a tool call (test_coding_reply_ends.py plays every worker);
* the engine asks the model once more, for each turn, and then fails the run in fixed words.

INV-RUN-09: a model is asked for its tool calls in the one form that its worker reads. A worker
that takes a call only as data from its provider leaves ``<fc>`` in a reply as text; Ergo's told
its model to write calls so, and a model that obeyed had given its last answer (GAP-91). The
managed families take the whole way of a deployment here, as in ``test_prompt_cache.py``.

Elsewhere the workers are the real classes over offline provider transcripts. Only their edges are
replaced: the provider client, the assistant's configuration, the context window, the execution
service (it records what a worker writes to the run), the write that saves a message (which is
also the write that adds it to the thread's history) and the tool-call parser, a Rust extension
that this suite does not build. The engine runs over the same database as the other proofs.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import re
import threading
import time
from types import SimpleNamespace

import pytest
from projectdavid_common.validation import StatusEnum
from projectdavid_orm import Message, Run
from sqlalchemy import select

from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer
from src.api.entities_api.orchestration.instructions.assembler import (
    assemble_instructions,
)
from src.api.entities_api.orchestration.instructions.definitions import (
    CORE_INSTRUCTIONS,
)
from src.api.entities_api.orchestration.instructions.include_lists import (
    TEXT_PROTOCOL_INSTRUCTIONS,
)
from src.api.entities_api.orchestration.mixins.context_mixin import ContextMixin
from src.api.entities_api.services.native_execution_service import (
    NativeExecutionService,
)
from src.api.entities_api.services.openai_compat_service import local_reply
from src.api.entities_api.utilities.safe_errors import EMPTY_REPLY

chats = importlib.import_module("test_prompt_cache")
model_calls = importlib.import_module("test_coding_model_calls")
managed = chats.managed  # the managed path switched on, over a double provider
whole = model_calls.whole

TERMINAL = {"completed", "failed", "cancelled", "expired"}
FC = '<fc>{"name": "perform_web_search", "arguments": {"query": "a"}}</fc>'
BASE_WORKERS = {
    "deepseek": "deepseek_base.DeepSeekBaseWorker",
    "default": "default_base.DefaultBaseWorker",
    "gpt_oss": "gpt_oss_base.GptOssBaseWorker",
    "hermes": "hermes_type_default_base.HermesDefaultBaseWorker",
    "llama": "DEPRECATED_llama_base.LlamaBaseWorker",
    "qwen": "qwen_base.QwenBaseWorker",
}
WORKERS = sorted(BASE_WORKERS)
# What each worker keeps of a turn that has a reply: DeepSeek and the default worker save the
# text with the empty wrapper that stands for the reasoning, the others save the reply alone.
KEEPS_THE_REASONING_WRAPPER = {"deepseek", "default"}


def _worker_class(name: str):
    module, base = BASE_WORKERS[name].split(".")
    package = "src.api.entities_api.orchestration.workers.base_workers"
    return getattr(importlib.import_module(f"{package}.{module}"), base)


# --- provider transcripts (OpenAI-style chunks) -----------------------------------------------


def _reasoning(text="Let me think about it."):
    return {"choices": [{"delta": {"reasoning_content": text}, "finish_reason": None}]}


def _says(text):
    return {"choices": [{"delta": {"content": text}, "finish_reason": None}]}


def _stops(reason="stop"):
    return {"choices": [{"delta": {}, "finish_reason": reason}]}


def _calls(index, name, *parts):
    """One call as data: its name first, its arguments in parts behind it."""
    first = {"id": f"call_{index}", "type": "function", "function": {"name": name}}
    rest = [{"function": {"arguments": part}} for part in parts]
    return [
        {"choices": [{"delta": {"tool_calls": [{"index": index, **delta}]}}]}
        for delta in (first, *rest)
    ]


# --- the workers --------------------------------------------------------------------------------


class _Execution:
    """The execution service of a run, reduced to what a worker writes to it."""

    def __init__(self):
        self.statuses = []
        self.status = "in_progress"

    async def assert_execution_active(self, run_id):
        if self.status in TERMINAL:
            raise asyncio.CancelledError("Execution is terminal")

    async def update_run_status(self, run_id, status):
        self.statuses.append(status)
        self.status = status


def _worker(name, chunks, *, role=None, tools=None):
    """The real worker ``name`` over one provider transcript, for one turn of ``stream``. With
    ``tools`` its context offers them, and it hands them to its provider as it does everywhere."""
    base = _worker_class(name)

    class Worker(base):
        USE_NATIVE_TOOLS = getattr(base, "USE_NATIVE_TOOLS", False) and bool(tools)

        def __init__(self):
            self.offered = None
            self.assistant_id = "assistant"
            self.assistant_config = {}
            self._native_exec_svc = _Execution()
            self.saved = []
            self._decision_payload = None
            self._batfish_owner_user_id = "owner"

        def _get_client_instance(self, api_key):
            return self

        def _execute_stream_request(self, client, payload):
            raise AssertionError("Unexpected transport")

        async def stream_chat_completion(self, **kwargs):
            self.offered = kwargs.get("tools")
            for chunk in chunks:
                yield chunk

        async def _ensure_config_loaded(self):
            pass

        async def _handle_role_based_identity_swap(self, **kwargs):
            pass

        async def _set_up_context_window(self, **kwargs):
            self._research_output_role = role
            told = f"Look it up.\ntools:\n{json.dumps(tools)}" if tools else "Look it up."
            return [
                {"role": "system", "content": told},
                {"role": "user", "content": "Is it generative recursion?"},
            ]

        def start_cancellation_monitor(self, run_id):
            return threading.Event()

        def _save_assistant_message(
            self, thread_id, assistant_id, run_id, content="", *, is_error, **kw
        ):
            self.saved.append(content)

        async def _resolve_authorized_consumer_tool_names(self, assistant_id):
            return frozenset()

        def _get_mcp_tool_executor(self, tool_name):
            return None

        def parse_and_set_function_calls(self, accumulated, assistant_reply):
            # The Rust parser is not built for this suite: read the one <fc> block of FC.
            found = re.search(r"<fc>(.*?)</fc>", accumulated, re.S)
            calls = [json.loads(found.group(1))] if found else []
            if calls:
                self.set_tool_response_state(True)
                self.set_function_call_state(calls)
            return calls

    return Worker()


def _one_turn(worker):
    async def go():
        return [
            json.loads(frame)
            async for frame in worker.stream(
                "thread", "message", "run", "assistant", "some/model", api_key="k"
            )
        ]

    return asyncio.run(go())


def _statuses(frames):
    return [f["status"] for f in frames if f.get("type") == "status"]


EMPTY_TURNS = {
    "reasoning only": [_reasoning(), _stops()],
    "nothing at all": [_stops()],
    "white space": [_says("\n\n"), _stops()],
    "a plan": [_says("<plan>Look it up first.</plan>"), _stops()],
}


@pytest.mark.invariant("PI-13")
@pytest.mark.parametrize("turn", sorted(EMPTY_TURNS))
@pytest.mark.parametrize("name", WORKERS)
def test_a_turn_with_no_reply_and_no_tool_call_saves_nothing_and_completes_no_run(
    name, turn
):
    worker = _worker(name, EMPTY_TURNS[turn])

    frames = _one_turn(worker)

    # nothing reached the thread or its history: not the wrapper, not a blank, not the plan
    assert worker.saved == []
    # the run was neither completed nor handed to a tool, and no frame says that it was
    assert worker._native_exec.statuses == []
    assert "complete" not in _statuses(frames)
    assert [f for f in frames if f.get("type") == "error"] == []
    # the engine is told, and asks again
    assert worker._empty_turn is True


@pytest.mark.invariant("PI-13")
@pytest.mark.parametrize("name", WORKERS)
def test_a_turn_with_a_reply_ends_the_way_it_always_did(name):
    worker = _worker(name, [_reasoning(), _says("Structural."), _stops()])

    frames = _one_turn(worker)

    wrapper = "<think></think>" if name in KEEPS_THE_REASONING_WRAPPER else ""
    assert worker.saved == [wrapper + "Structural."]
    assert worker._native_exec.statuses == [StatusEnum.completed.value]
    assert _statuses(frames).count("complete") == 1
    assert "".join(f["content"] for f in frames if f["type"] == "content") == (
        "Structural."
    )
    # the turn was not taken for an empty one (a worker without the flag never was)
    assert getattr(worker, "_empty_turn", False) is False


@pytest.mark.invariant("PI-13", "INV-RUN-09")
@pytest.mark.parametrize("text", [FC, FC.removesuffix("</fc>")], ids=["whole", "open"])
@pytest.mark.parametrize("name", WORKERS)
def test_a_turn_with_a_tool_call_and_no_text_is_handed_to_the_tool(name, text):
    """A model may leave the last tag of its call out: the end of its reply closes it."""
    worker = _worker(name, [_reasoning(), _says(text), _stops()])

    frames = _one_turn(worker)

    assert [call["name"] for call in worker.get_function_call_state()] == [
        "perform_web_search"
    ]
    assert worker.saved and all(text.strip() for text in worker.saved)
    # the call, not a completion, ends the turn
    assert worker._native_exec.statuses == [StatusEnum.pending_action.value]
    assert "complete" not in _statuses(frames)
    assert getattr(worker, "_empty_turn", False) is False


#: The workers that take the tools out of the system message and offer them as data.
OFFER_TOOLS_AS_DATA = [
    name for name in WORKERS if getattr(_worker_class(name), "USE_NATIVE_TOOLS", False)
]
TOOLS = [
    {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
    for name in ("perform_web_search", "get_weather")
]


@pytest.mark.invariant("INV-RUN-09")
@pytest.mark.parametrize("name", OFFER_TOOLS_AS_DATA)
def test_a_worker_that_offers_its_tools_as_data_takes_the_calls_that_come_as_data(name):
    """GAP-117: Llama's worker offered its tools as data and read its calls from the text alone. A
    provider answers in kind, so each call was lost, and the turn completed its run."""
    calls = [
        *_calls(0, "perform_web_search", '{"que', 'ry": "a"}'),
        *_calls(1, "get_weather", '{"city": "Oslo"}'),
    ]
    worker = _worker(name, [_says("I ask."), *calls, _stops("tool_calls")], tools=TOOLS)

    frames = _one_turn(worker)

    assert worker.offered == TOOLS
    asked = [("perform_web_search", {"query": "a"}), ("get_weather", {"city": "Oslo"})]
    state = worker.get_function_call_state()
    assert [(call["name"], call["arguments"]) for call in state] == asked
    # the calls are what the thread keeps of the turn, and they end it, not a completion
    (saved,) = worker.saved
    kept = [call["function"] for call in json.loads(saved)]
    assert [(f["name"], json.loads(f["arguments"])) for f in kept] == asked
    assert worker._native_exec.statuses == [StatusEnum.pending_action.value]
    assert "complete" not in _statuses(frames)


@pytest.mark.invariant("PI-13")
@pytest.mark.parametrize("name", ["deepseek", "qwen"])
def test_a_research_role_keeps_judging_its_own_turns(name):
    worker = _worker(name, [_reasoning(), _stops()], role="worker")

    frames = _one_turn(worker)

    # the research branch of the engine judges the output of a research role: the worker defers
    assert worker._empty_turn is False
    assert worker.saved == [] and worker._native_exec.statuses == []
    assert "complete" not in _statuses(frames)


# --- the engine ---------------------------------------------------------------------------------


class _Cache:
    async def retrieve(self, assistant_id):
        return {"agent_mode": False}


def _converse(db, make, turns, monkeypatch):
    """Run the real engine over ``turns``, each ``"empty"``, ``"answer"`` or ``"tool"``.

    Returns the frames of the conversation, the run as stored, the turns that were asked for
    and the number of rounds of tools that ran. The turn stands in for what a worker does:
    an empty one flags itself the way a worker does once its stream has ended.
    """
    from src.api.entities_api.orchestration.engine.orchestrator_core import (
        OrchestratorCore,
    )
    from src.api.entities_api.orchestration.mixins.native_exec_mixin import (
        NativeExecMixin,
    )

    asked, rounds = [], []

    class Engine(NativeExecMixin, OrchestratorCore):
        assistant_id = None

        async def stream(
            self, thread_id, message_id, run_id, assistant_id, model, **kw
        ):
            # a turn that the script did not plan is empty, so that asking too often shows
            asked.append(turns[len(asked)] if len(asked) < len(turns) else "extra")
            if asked[-1] in ("empty", "extra"):
                yield json.dumps(
                    {"type": "reasoning", "content": "Hm.", "run_id": run_id}
                )
                self._flag_empty_turn(run_id, "", [])
            elif asked[-1] == "answer":
                yield json.dumps(
                    {"type": "content", "content": "Done.", "run_id": run_id}
                )
                yield json.dumps(
                    {"type": "status", "status": "complete", "run_id": run_id}
                )
            else:
                call = {"name": "perform_web_search", "arguments": {"query": "a"}}
                self.set_tool_response_state(True)
                self.set_function_call_state([call])

        def _get_client_instance(self, api_key):
            return object()

        def _execute_stream_request(self, client, payload):
            return iter(())

        def _get_mcp_tool_executor(self, tool_name):
            return None

        async def _bounded_tool_calls(self, **kwargs):
            rounds.append(
                kwargs["run_id"]
            )  # the platform tool ran; its output is not at issue
            return
            yield

    async def at_once(delay, *args):
        return None

    monkeypatch.setattr("asyncio.sleep", at_once)

    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant, status="queued")
    engine = Engine(
        assistant_id=assistant.id,
        thread_id=thread.id,
        assistant_cache_service=_Cache(),
    )
    engine.assistant_id = assistant.id

    async def go():
        return [
            json.loads(frame)
            async for frame in engine.process_conversation(
                thread.id, None, run.id, assistant.id, "model-x"
            )
        ]

    frames = asyncio.run(go())
    db.expire_all()
    return frames, db.get(Run, run.id), asked, len(rounds)


def _errors(frames):
    return [f["content"] for f in frames if f.get("type") == "error"]


@pytest.mark.invariant("PI-13")
def test_the_engine_asks_once_more_and_then_fails_the_run_in_fixed_words(
    db, make, monkeypatch
):
    frames, run, asked, _ = _converse(db, make, ["empty", "empty"], monkeypatch)

    # asked once more, and not a third time
    assert asked == ["empty", "empty"]
    # the run is failed, not completed, and says why in the words that the product wrote
    assert str(run.status).endswith("failed")
    assert run.last_error == EMPTY_REPLY and run.completed_at is None
    assert _errors(frames) == [EMPTY_REPLY]
    assert "complete" not in _statuses(frames)


@pytest.mark.invariant("PI-13")
def test_a_second_try_that_answers_completes_the_run(db, make, monkeypatch):
    frames, run, asked, _ = _converse(db, make, ["empty", "answer"], monkeypatch)

    assert asked == ["empty", "answer"]
    assert str(run.status).endswith("completed")
    assert run.last_error is None and run.failed_at is None
    assert _errors(frames) == []
    assert _statuses(frames).count("complete") == 1


@pytest.mark.invariant("PI-13")
def test_each_turn_has_its_own_second_try(db, make, monkeypatch):
    frames, run, asked, rounds = _converse(
        db, make, ["empty", "tool", "empty", "answer"], monkeypatch
    )

    # the empty turn after a turn that gave something is asked again as well
    assert asked == ["empty", "tool", "empty", "answer"] and rounds == 1
    assert str(run.status).endswith("completed") and _errors(frames) == []


@pytest.mark.invariant("PI-13")
def test_an_empty_turn_that_is_the_second_in_a_row_fails_even_after_a_tool_ran(
    db, make, monkeypatch
):
    frames, run, asked, rounds = _converse(
        db, make, ["tool", "empty", "empty"], monkeypatch
    )

    assert asked == ["tool", "empty", "empty"] and rounds == 1
    assert str(run.status).endswith("failed") and run.last_error == EMPTY_REPLY
    assert _errors(frames) == [EMPTY_REPLY]


# --- the managed families, the whole way of a deployment ------------------------------------------


def _only_thinks(body):
    """An answer that holds the model's reasoning and a blank line."""
    frames = [{"role": "assistant", "reasoning_content": "Hm."}, {"content": "\n\n"}]
    return model_calls._answer(
        [
            *map(model_calls._delta, frames),
            model_calls._delta({}, "stop"),
            model_calls._usage(body),
        ]
    )


@pytest.mark.invariant("PI-13")
@pytest.mark.parametrize("family", ["ergo", "kimi", "qwen"])
def test_a_managed_model_that_only_thinks_is_asked_once_more(
    db, make, managed, monkeypatch, family
):
    """GAP-91: Ergo's worker did not flag such a turn, and it completed the run."""
    chat = chats._Chat(db, make, monkeypatch, managed, family)

    def answers():
        said = Message.thread_id == chat.bundle.thread.id, Message.role == "assistant"
        return [m.content for m in db.execute(select(Message).where(*said)).scalars()]

    chat.post("Is it generative recursion?")
    asked = chat.run([_only_thinks, whole("Structural.")])
    # the same question again: nothing of the empty turn is in the thread or its history
    assert asked[0] == asked[1]
    assert (chat.status(), answers()) == ("completed", ["Structural."])
    assert chat.said.count('"status": "complete"') == 1

    chat.post("Are you sure?")
    chat.run([_only_thinks, _only_thinks])
    assert (chat.status(), answers()) == ("failed", ["Structural."])
    assert db.get(Run, chat.last_run.id).last_error == EMPTY_REPLY
    assert '"status": "complete"' not in chat.said


# --- INV-RUN-09: a model is asked for its calls in the one form that its worker reads -------------

#: How an Assistant gives its runs a role. Each is told to record its decisions as well.
ROLES = {
    "chat": {},
    "agent mode": {"agent_mode": True},
    "supervisor": {"deep_research": True},
    "research worker": {"meta_data": {"is_research_worker": "true"}},
    "senior engineer": {"engineer": True},
    "junior engineer": {"meta_data": {"junior_engineer": "true"}},
}
TAGS = "<fc>", "<plan>", "<decision>"


def _text_protocol(call):
    """What a request says of calls, plans and decisions as text: the blocks and the tags."""
    system = call["messages"][0]["content"]
    blocks = {k for k in TEXT_PROTOCOL_INSTRUCTIONS if CORE_INSTRUCTIONS[k] in system}
    return blocks | {tag for tag in TAGS if tag in json.dumps(call)}


async def _budget_left(self, run_id, **asked):
    end = time.time() + 300
    limits = {"closed": False, "reason": None, "deadline": end, "hard_deadline": end}
    return {"cancelled": False, "evidence": [], **limits}


@pytest.mark.invariant("INV-RUN-09")
@pytest.mark.parametrize("family", sorted(chats.FAMILIES))
def test_no_managed_model_is_told_to_write_its_calls_as_text(
    db, make, managed, monkeypatch, family
):
    # a supervisor on the managed GPT-OSS asks for a provider key of the caller's
    roles = set(ROLES) - ({"supervisor"} if family == "gpt_oss" else set())
    told = {role: set() for role in roles}
    for role in sorted(roles):
        settings = ROLES[role]
        chat = chats._Chat(db, make, monkeypatch, managed, family)
        for name, value in {"decision_telemetry": True, **settings}.items():
            setattr(chat.bundle.assistant, name, value)
        db.commit()
        chat.post("What is new?")
        # one that finds nothing out is told how to go on, and in the end it fails
        turns = {"supervisor": 3, "research worker": 2}.get(role, 1)
        with monkeypatch.context() as patch:
            if role == "research worker":
                # a worker's budget stands in the ledger of the run that gave it its task
                patch.setattr(NativeExecutionService, "research_control", _budget_left)
            calls = chat.run([whole("I look into it.")] * turns)
        # the tools are there as data, and nothing asks for a call in another form
        assert all(call["tools"] for call in calls)
        told[role].update(*map(_text_protocol, calls))

    assert told == {role: set() for role in roles}


@pytest.mark.invariant("INV-RUN-09")
@pytest.mark.parametrize("family", sorted(chats.FAMILIES))
def test_a_coding_model_that_calls_as_it_is_told_gets_its_call_done(
    db, make, managed, monkeypatch, family
):
    """The fault as a benchmark task met it: the model planned, wrote its first command as it was
    told to, and the task was completed with nothing done."""
    name, arguments = model_calls.LS
    written = json.dumps({"name": name, "arguments": arguments})

    def as_told(body):
        if "<fc>" in body["messages"][0]["content"]:
            return whole(f"<plan>\n1. Look.\n</plan>\n\n<fc>\n{written}\n</fc>")(body)
        return whole("I look.", model_calls.LS)(body)

    seen = model_calls._play(db, make, monkeypatch, managed, [as_told], family=family)
    said = seen.go()

    assert model_calls._ran(seen) == ["ls"], said
    assert model_calls._run(db, seen).status == "completed", said


@pytest.mark.invariant("INV-RUN-09")
def test_the_managed_families_are_told_the_same_of_a_task(
    db, make, managed, monkeypatch
):
    """Ergo's instructions were five times as long as Qwen's, and asked for what nobody reads."""
    told = {}
    for family in chats.FAMILIES:
        seen = model_calls._play(db, make, monkeypatch, managed, [], family=family)
        seen.go()
        lines = chats._system(seen.calls[0]).splitlines()
        # but for the owner's mark, and the clock that a prompt cache needs (INV-RUN-08)
        own = [
            line
            for line in lines
            if chats.MARK.match(line)
            or "date and time" in line
            or line.startswith("Run started at:")
        ]
        assert len(own) == (2 if family in chats.REUSED else 1)
        told[family] = [line for line in lines if line and line not in own]

    assert len(told["qwen"]) > 5
    assert {family: told["qwen"] for family in chats.FAMILIES} == told


def _told(role, **worker):
    """What a worker tells its model in ``role``, without the arguments that ask for less."""

    async def retrieve(assistant_id):
        return {"instructions": "Be helpful.", "tools": []}

    mixin = type("Worker", (ContextMixin,), worker)()
    mixin.get_assistant_cache = lambda: SimpleNamespace(retrieve=retrieve)
    build = {
        "chat": mixin._build_system_message,
        "agent mode": mixin._build_system_message,
        "supervisor": mixin._build_research_supervisor_message,
        "research worker": mixin._build_research_worker_message,
        "senior engineer": mixin._build_senior_engineer_message,
        "junior engineer": mixin._build_junior_engineer_message,
    }[role]
    message = build("assistant", agent_mode=role == "agent mode")
    return asyncio.run(message)["content"]


@pytest.mark.invariant("INV-RUN-09")
@pytest.mark.parametrize("role", sorted(ROLES))
def test_a_worker_asks_for_calls_as_text_exactly_when_it_reads_them_there(role):
    wrapped = CORE_INSTRUCTIONS["FUNCTION_CALL_WRAPPING"]
    # every other worker reads its model's text for calls, whether it says so or not
    assert wrapped in _told(role)
    assert wrapped in _told(role, NATIVE_STREAM_ONLY=False)
    # a worker that never does cannot ask for them there, whichever message it chooses
    native = {"messages": [{"content": _told(role, NATIVE_STREAM_ONLY=True)}]}
    assert _text_protocol(native) == set()


@pytest.mark.invariant("INV-RUN-09")
def test_every_instruction_with_a_tag_of_the_text_protocol_is_known_as_one():
    tagged = {
        key
        for key, text in CORE_INSTRUCTIONS.items()
        if any(tag in text for tag in TAGS)
    }
    # and two that say how a call is written without showing the tag
    untagged = {"TOOL_USAGE_PROTOCOL", "FUNCTION_CALL_FORMATTING"}
    assert len(tagged) == 6 and TEXT_PROTOCOL_INSTRUCTIONS == tagged | untagged

    told = ContextMixin._operational_protocols
    reads = SimpleNamespace(NATIVE_STREAM_ONLY=False)
    takes = SimpleNamespace(NATIVE_STREAM_ONLY=True)
    # these are left out and no other, and only for a worker that takes its calls as data
    for key in CORE_INSTRUCTIONS:
        alone = assemble_instructions(include_keys=[key])
        known = key in TEXT_PROTOCOL_INSTRUCTIONS
        assert told(reads, [key]) == alone
        assert told(takes, [key]) == ("" if known else alone)


# --- a reply that opens with a brace (INV-RUN-22) ----------------------------------------------

#: Replies that open with a brace and are no calls: JSON that was asked for, and prose.
OPENS_WITH_A_BRACE = {
    "an object": '{"city": "Paris", "population": 2102650}',
    "a name without arguments": '{"name": "Alice", "age": 30}',
    "an object and words": '{"ok": true}\n\nThat is the object you asked for.',
    "prose": "{name}, your report is ready.",
}
BARE_CALL = '{"name": "perform_web_search", "arguments": {"query": "a } b"}}'


def _pieces(text, size=5):
    return [_says(text[i : i + size]) for i in range(0, len(text), size)]


def _words(frames, kind="content"):
    return "".join(f["content"] for f in frames if f["type"] == kind)


def _normalized(chunks):
    """The normaliser's events of a stream, each with how much of the stream had come by then."""
    came = [0]

    async def raw():
        for chunk in chunks:
            came[0] += 1
            yield chunk

    async def go():
        return [
            (came[0], event)
            async for event in DeltaNormalizer.async_iter_deltas(raw(), "run")
        ]

    return asyncio.run(go())


@pytest.mark.invariant("INV-RUN-22")
@pytest.mark.parametrize("reply", sorted(OPENS_WITH_A_BRACE))
@pytest.mark.parametrize("name", WORKERS)
def test_a_reply_that_opens_with_a_brace_is_saved_as_written_and_completes_its_run(
    name, reply
):
    text = OPENS_WITH_A_BRACE[reply]
    worker = _worker(name, [_reasoning(), *_pieces(text), _stops()])

    frames = _one_turn(worker)

    wrapper = "<think></think>" if name in KEEPS_THE_REASONING_WRAPPER else ""
    assert worker.saved == [wrapper + text]
    assert _words(frames) == text
    assert worker._native_exec.statuses == [StatusEnum.completed.value]
    assert getattr(worker, "_empty_turn", False) is False


@pytest.mark.invariant("INV-RUN-22")
@pytest.mark.parametrize("name", WORKERS)
def test_a_call_written_bare_is_handed_to_the_tool(name):
    worker = _worker(name, [_reasoning(), *_pieces(BARE_CALL), _stops()])

    frames = _one_turn(worker)

    assert [call["name"] for call in worker.get_function_call_state()] == [
        "perform_web_search"
    ]
    assert not _words(frames)
    assert worker._native_exec.statuses == [StatusEnum.pending_action.value]


@pytest.mark.invariant("INV-RUN-22")
@pytest.mark.parametrize(
    "call",
    [
        '{"name": "terminal", "arguments": {"command": "a\nb"}}',
        '{"name": "terminal", "arguments": {"command": "ls"',
        '{"arguments": {"text": "' + "x" * 6000 + '"}, "name": "write_file"}',
    ],
    ids=["a line break in a string", "never closed", "long"],
)
def test_a_call_that_was_meant_does_not_pass_for_the_reply(call):
    events = [event for _, event in _normalized([*_pieces(call, 50), _stops()])]

    assert _words(events, "call_arguments") == call
    assert not _words(events)


@pytest.mark.invariant("INV-RUN-22")
def test_a_long_answer_in_json_reaches_its_reader_before_it_is_whole():
    text = json.dumps({"rows": [f"row {number}" for number in range(1000)]})
    pieces = _pieces(text, 50)

    read = _normalized([*pieces, _stops()])

    assert _words([event for _, event in read]) == text
    first = next(came for came, event in read if event["type"] == "content")
    assert first < len(pieces) / 2


@pytest.mark.invariant("INV-RUN-22")
@pytest.mark.parametrize("reply", sorted(OPENS_WITH_A_BRACE))
def test_the_local_models_route_hands_a_brace_back_as_the_reply(reply):
    text = OPENS_WITH_A_BRACE[reply]

    async def raw():
        for chunk in [*_pieces(text), _stops()]:
            yield chunk

    async def go():
        return [event async for event in local_reply(raw(), "request")]

    events = asyncio.run(go())

    assert "".join(said for kind, said in events if kind == "content") == text
    assert [kind for kind, _ in events if kind != "content"] == ["finish", "done"]
    assert ("finish", "stop") in events
