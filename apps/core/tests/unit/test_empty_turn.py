"""A turn that ends with neither a reply nor a tool call is not a finished run.

A model that thinks and then stops, or that streams nothing at all, leaves nothing for the user.
Core used to save the empty ``<think></think>`` wrapper that it kept in place of the reasoning as
the agent's message, put it into the thread's history and complete the run. These tests drive the
real workers and the real engine over offline provider transcripts (no provider, database or
Redis); only what a turn writes (the run, the saved messages) is recorded.
"""

import asyncio
import json
import logging
import threading
from types import SimpleNamespace

import pytest
from projectdavid_common.validation import StatusEnum

from src.api.entities_api.orchestration.workers.base_workers.deepseek_base import (
    DeepSeekBaseWorker,
)
from src.api.entities_api.orchestration.workers.base_workers.default_base import (
    DefaultBaseWorker,
)
from src.api.entities_api.orchestration.workers.base_workers.gpt_oss_base import (
    GptOssBaseWorker,
)
from src.api.entities_api.orchestration.workers.base_workers.hermes_type_default_base import (
    HermesDefaultBaseWorker,
)
from src.api.entities_api.orchestration.workers.base_workers.DEPRECATED_llama_base import (
    LlamaBaseWorker,
)
from src.api.entities_api.orchestration.workers.base_workers.qwen_base import (
    QwenBaseWorker,
)
from src.api.entities_api.utilities.safe_errors import EMPTY_REPLY

TERMINAL = {"completed", "failed", "cancelled", "expired"}
FC = '<fc>{"name": "perform_web_search", "arguments": {"query": "a"}}</fc>'


class Native:
    """The execution service of a run, reduced to what the engine and a worker read and write."""

    def __init__(self):
        self.run = SimpleNamespace(
            current_turn=0,
            started_at=None,
            status="queued",
            instructions="",
            user_id="owner",
            meta_data={},
            last_error=None,
            incomplete_details=None,
        )
        self.statuses = []

    async def assert_execution_active(self, run_id):
        if self.run.status in TERMINAL:
            raise asyncio.CancelledError("Execution is terminal")

    async def retrieve_run(self, run_id):
        return self.run

    async def update_run_fields(self, run_id, **fields):
        for key, value in fields.items():
            setattr(self.run, key, value)

    async def update_run_status(self, run_id, status):
        self.statuses.append(status)
        self.run.status = status

    async def cancel_execution_tree(self, run_id):
        self.run.status = "cancelled"


def reasoning(text="Let me think about it."):
    return {"choices": [{"delta": {"reasoning_content": text}, "finish_reason": None}]}


def says(text):
    return {"choices": [{"delta": {"content": text}, "finish_reason": None}]}


def stops(reason="stop"):
    return {"choices": [{"delta": {}, "finish_reason": reason}]}


def worker_for(base, turns, *, role=None):
    """The real ``base`` worker over ``turns``: one list of provider chunks for each model call.

    Only the edges are replaced: the provider client, the assistant's configuration, the context
    window, the execution service and the write that saves a message (which is also the write
    that adds it to the thread's history).
    """

    class Worker(base):
        USE_NATIVE_TOOLS = False

        def __init__(self):
            self.assistant_id = "assistant"
            self.assistant_config = {}
            self._native_exec_svc = Native()
            self.saved = []
            self.payloads = []
            self.tool_rounds = 0
            self._decision_payload = None
            self._batfish_owner_user_id = "owner"

        def _get_client_instance(self, api_key):
            return self

        def _execute_stream_request(self, client, payload):
            raise AssertionError("Unexpected transport")

        async def stream_chat_completion(self, **kwargs):
            self.payloads.append(kwargs)
            for chunk in turns[len(self.payloads) - 1]:
                yield chunk

        async def _ensure_config_loaded(self):
            pass

        async def _handle_role_based_identity_swap(self, **kwargs):
            pass

        async def _set_up_context_window(self, **kwargs):
            self._research_output_role = role
            return [{"role": "user", "content": "Is it generative recursion?"}]

        def start_cancellation_monitor(self, run_id):
            return threading.Event()

        def _save_assistant_message(
            self, thread_id, assistant_id, run_id, content="", *, is_error, **kw
        ):
            self.saved.append(content)

        async def _resolve_authorized_consumer_tool_names(self, assistant_id):
            return frozenset()

        def _get_mcp_tool_executor(self, name):
            return None

        async def _bounded_tool_calls(self, **kwargs):
            # the platform tool ran; its output is not what these tests are about
            self.tool_rounds += 1
            return
            yield

    return Worker()


def converse(worker):
    async def go():
        return [
            json.loads(frame)
            async for frame in worker.process_conversation(
                "thread", "message", "run", "assistant", "some/model", api_key="k"
            )
        ]

    return asyncio.run(go())


def one_turn(worker):
    async def go():
        return [
            json.loads(frame)
            async for frame in worker.stream(
                "thread", "message", "run", "assistant", "some/model", api_key="k"
            )
        ]

    return asyncio.run(go())


def statuses(frames):
    return [f["status"] for f in frames if f.get("type") == "status"]


def errors(frames):
    return [f["content"] for f in frames if f.get("type") == "error"]


BASES = [
    DeepSeekBaseWorker,
    QwenBaseWorker,
    DefaultBaseWorker,
    GptOssBaseWorker,
    HermesDefaultBaseWorker,
    LlamaBaseWorker,
]
SAVES_ITS_REASONING_WRAPPER = {DeepSeekBaseWorker, DefaultBaseWorker}


@pytest.mark.parametrize("base", BASES)
def test_a_turn_of_reasoning_only_is_not_a_reply(base):
    worker = worker_for(base, [[reasoning(), stops()], [reasoning(), stops()]])

    frames = converse(worker)

    # nothing reached the thread or its history: not the wrapper, not any other text
    assert worker.saved == []
    # the run did not complete, and no frame says that it did
    run = worker._native_exec.run
    assert run.status == "failed" and "completed" not in worker._native_exec.statuses
    assert "complete" not in statuses(frames)
    # it fails in fixed words, in the stored reason and in the one error frame of the stream
    assert run.last_error == EMPTY_REPLY
    assert errors(frames) == [EMPTY_REPLY]
    # the model was asked once more, and not a third time
    assert len(worker.payloads) == 2


@pytest.mark.parametrize("base", BASES)
def test_a_second_try_that_answers_completes_the_run_with_that_answer(base):
    worker = worker_for(
        base, [[reasoning(), stops()], [reasoning(), says("Structural."), stops()]]
    )

    frames = converse(worker)

    # only the answer was kept; it carries the reasoning handling that it always did
    expected = (
        "<think></think>Structural."
        if base in SAVES_ITS_REASONING_WRAPPER
        else "Structural."
    )
    assert worker.saved == [expected]
    run = worker._native_exec.run
    assert run.status == "completed" and run.last_error is None
    # the empty turn completed nothing: the second try follows it, and only then the run ends
    assert worker._native_exec.statuses[:2] == ["in_progress", "in_progress"]
    assert "failed" not in worker._native_exec.statuses
    assert statuses(frames).count("complete") == 1 and errors(frames) == []
    assert "".join(f["content"] for f in frames if f["type"] == "content") == (
        "Structural."
    )
    assert len(worker.payloads) == 2


@pytest.mark.parametrize("base", BASES)
def test_a_stream_with_nothing_in_it_is_asked_again_and_then_fails(base):
    worker = worker_for(base, [[stops()], [stops()]])

    frames = converse(worker)

    assert worker.saved == []
    assert worker._native_exec.run.status == "failed"
    assert errors(frames) == [EMPTY_REPLY] and "complete" not in statuses(frames)
    assert len(worker.payloads) == 2


@pytest.mark.parametrize("base", BASES)
def test_a_reply_of_white_space_is_not_a_reply(base):
    worker = worker_for(
        base, [[says("\n\n"), stops()], [reasoning(), says(" "), stops()]]
    )

    frames = converse(worker)

    assert worker.saved == []
    assert worker._native_exec.run.last_error == EMPTY_REPLY
    assert errors(frames) == [EMPTY_REPLY]


@pytest.mark.parametrize("base", BASES)
def test_a_plan_is_not_a_reply(base):
    plan = [says("<plan>Look it up first.</plan>"), stops()]
    worker = worker_for(base, [plan, plan])

    frames = converse(worker)

    assert worker.saved == []
    assert worker._native_exec.run.last_error == EMPTY_REPLY
    assert errors(frames) == [EMPTY_REPLY] and "complete" not in statuses(frames)


@pytest.mark.parametrize("base", BASES)
def test_an_answer_after_reasoning_is_kept_as_before(base):
    worker = worker_for(base, [[reasoning(), says("Hello"), stops()]])

    frames = converse(worker)

    expected = (
        "<think></think>Hello" if base in SAVES_ITS_REASONING_WRAPPER else "Hello"
    )
    assert worker.saved == [expected]
    assert worker._native_exec.run.status == "completed"
    assert statuses(frames).count("complete") == 1 and errors(frames) == []
    assert len(worker.payloads) == 1


@pytest.mark.parametrize("base", BASES)
def test_a_turn_with_a_tool_call_and_no_text_is_not_empty(base):
    worker = worker_for(base, [[reasoning(), says(FC), stops()]])

    frames = one_turn(worker)

    assert worker._empty_turn is False
    assert [call["name"] for call in worker.get_function_call_state()] == [
        "perform_web_search"
    ]
    # the call, not a completion, ends the turn
    assert worker._native_exec.statuses == [StatusEnum.pending_action.value]
    assert "complete" not in statuses(frames) and errors(frames) == []


@pytest.mark.parametrize("base", BASES)
def test_each_turn_has_its_own_second_try(base, monkeypatch):
    async def at_once(delay, *args):
        return None

    monkeypatch.setattr("asyncio.sleep", at_once)
    worker = worker_for(
        base,
        [
            [reasoning(), stops()],  # empty, asked again
            [says(FC), stops()],  # a platform tool runs
            [reasoning(), stops()],  # empty again: a new turn, so a new second try
            [says("Done."), stops()],
        ],
    )

    frames = converse(worker)

    assert worker.tool_rounds == 1 and len(worker.payloads) == 4
    assert worker._native_exec.run.status == "completed"
    assert errors(frames) == []
    assert not any(text.strip() in ("", "<think></think>") for text in worker.saved)
    assert worker.saved[-1].endswith("Done.")


@pytest.mark.parametrize("base", [DeepSeekBaseWorker, QwenBaseWorker])
def test_a_research_role_keeps_judging_its_own_turns(base):
    worker = worker_for(base, [[reasoning(), stops()]], role="worker")

    frames = one_turn(worker)

    # research output is the engine's research branch to judge: the worker defers, as it did
    assert worker._empty_turn is False
    assert worker.saved == [] and worker._native_exec.statuses == []
    assert "complete" not in statuses(frames) and errors(frames) == []


def test_the_log_names_the_run_and_why_the_provider_stopped(caplog):
    worker = worker_for(
        DeepSeekBaseWorker,
        [[reasoning(), stops("length")], [reasoning(), stops("length")]],
    )

    with caplog.at_level(logging.WARNING):
        converse(worker)

    lines = [r.getMessage() for r in caplog.records if "EMPTY_TURN" in r.getMessage()]
    assert lines and all("run" in line for line in lines)
    assert any("length" in line for line in lines)
