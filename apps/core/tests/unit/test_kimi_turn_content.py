"""Exercise actual Qwen/Kimi stream orchestration with scripted provider deltas."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer
from src.api.entities_api.orchestration.workers.base_workers.qwen_base import (
    QwenBaseWorker,
)
from src.api.entities_api.orchestration.workers.hyperbolic.hb_kimi import (
    HyperbolicKimiWorker,
)
from src.api.entities_api.orchestration.workers.togeterai.together_kimi import (
    TogetherKimiWorker,
)
from src.api.entities_api.orchestration.workers.togeterai.together_qwen import (
    TogetherQwenWorker,
)

TOOLS = [{"type": "function", "function": {"name": "add_numbers"}}]
CALL = {"id": "add_numbers_0", "name": "add_numbers", "arguments": {"a": 2, "b": 3}}


def frame(delta, finish=None):
    return {"choices": [{"delta": delta, "finish_reason": finish}]}


def frames(tool=False, done=True, empty=False):
    result = [frame({"reasoning_content": "Thinking"})]
    if not empty:
        result.extend([frame({"content": "First "}), frame({"content": "answer"})])
    if tool:
        result.extend(
            [
                frame(
                    {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": CALL["id"],
                                "type": "function",
                                "function": {"name": CALL["name"], "arguments": ""},
                            }
                        ]
                    }
                ),
                frame(
                    {
                        "tool_calls": [
                            {"index": 0, "function": {"arguments": '{"a": 2, '}}
                        ]
                    }
                ),
                frame(
                    {"tool_calls": [{"index": 0, "function": {"arguments": '"b": 3}'}}]}
                ),
            ]
        )
    result.append(frame({}, "tool_calls" if tool else "stop"))
    result.append({"choices": [], "usage": {"total_tokens": 10}})
    if done:
        result.append({"_projectdavid_sse_done": True})
    return result


def worker(
    *,
    managed=True,
    tools=True,
    tool=False,
    done=True,
    cancel=False,
    fail=False,
    empty=False,
):
    w = SimpleNamespace(
        MANAGED_BEDROCK=managed,
        NATIVE_STREAM_ONLY=managed,
        USE_NATIVE_TOOLS=True,
        KEEPS_REASONING=QwenBaseWorker.KEEPS_REASONING,
        assistant_config={},
        _batfish_owner_user_id=None,
        _research_output_role=None,
        _core_owns_research_output=True,
        _empty_turn=False,
        _ensure_config_loaded=AsyncMock(),
        _handle_role_based_identity_swap=AsyncMock(),
        _set_up_context_window=AsyncMock(return_value=[]),
        prepare_native_tool_context=Mock(return_value=([], TOOLS if tools else [])),
        _native_exec=SimpleNamespace(
            retrieve_run=AsyncMock(
                return_value=SimpleNamespace(
                    user_id="user", meta_data={}, instructions=None
                )
            ),
            update_run_status=AsyncMock(),
        ),
        _managed_request_options=Mock(
            return_value={"max_completion_tokens": 2048, "reasoning_effort": "low"}
        ),
        set_structured_function_calls=Mock(return_value=[CALL]),
        parse_and_set_function_calls=Mock(return_value=[]),
    )
    w._normalize_byok_top_p = QwenBaseWorker._normalize_byok_top_p.__get__(w)
    w._apply_managed_prompt_cache = QwenBaseWorker._apply_managed_prompt_cache.__get__(
        w
    )
    w._flag_empty_turn = QwenBaseWorker._flag_empty_turn.__get__(w)
    w._judge_turn = QwenBaseWorker._judge_turn.__get__(w)
    w._completion_budget = QwenBaseWorker._completion_budget.__get__(w)
    w._byok_request_options = QwenBaseWorker._byok_request_options.__get__(w)
    w.events = []
    w.stop = asyncio.Event()
    w.start_cancellation_monitor = Mock(return_value=w.stop)
    w._handle_chunk_accumulation = QwenBaseWorker._handle_chunk_accumulation.__get__(w)

    async def raw():
        for item in frames(tool, done, empty):
            yield item

    w._get_client_instance = Mock(
        return_value=SimpleNamespace(
            stream_chat_completion=Mock(side_effect=lambda **kw: raw())
        )
    )

    async def deltas(stream, run_id):
        async for chunk in DeltaNormalizer.async_iter_deltas(
            stream, run_id, native_only=managed
        ):
            if chunk["type"] != "provider_finish":
                yield chunk
        if cancel:
            w.stop.set()

    async def save(*args):
        w.before_save = list(w.events)
        if fail:
            raise RuntimeError("save failed")

    w._provider_deltas = deltas
    w.finalize_conversation = AsyncMock(side_effect=save)
    return w


async def collect(w, model="model"):
    async for item in QwenBaseWorker.stream(
        w,
        "thread",
        None,
        "run",
        "assistant",
        model,
        api_key=None if w.MANAGED_BEDROCK else "test-key",
    ):
        w.events.append(json.loads(item))


def answers(events):
    return [event["content"] for event in events if event["type"] == "content"]


def test_managed_tool_turn_discards_prose():
    w = worker(tool=True)
    asyncio.run(collect(w))
    assert answers(w.events) == []
    assert any(event["type"] == "reasoning" for event in w.events)
    w.set_structured_function_calls.assert_called_once()
    received = w.set_structured_function_calls.call_args.args[0][0]
    assert received["id"] == CALL["id"]
    assert json.loads(received["arguments"]) == CALL["arguments"]
    manifest = json.loads(w.finalize_conversation.call_args.args[0])
    assert manifest[0]["id"] == CALL["id"]
    assert json.loads(manifest[0]["function"]["arguments"]) == CALL["arguments"]
    assert w._native_exec.update_run_status.call_args.args[1] == "action_required"
    w.parse_and_set_function_calls.assert_not_called()


def test_managed_final_published_once_after_persistence():
    w = worker()
    asyncio.run(collect(w))
    assert answers(w.before_save) == []
    assert answers(w.events) == ["First answer"]
    assert w.finalize_conversation.call_args.args[0] == "First answer"
    assert w.events[-1]["status"] == "complete"


@pytest.mark.parametrize(
    "options,error",
    [
        ({"done": False}, ValueError),
        ({"cancel": True}, asyncio.CancelledError),
        ({"fail": True}, RuntimeError),
    ],
)
def test_managed_failed_turn_never_publishes_answer(options, error):
    w = worker(**options)
    with pytest.raises(error):
        asyncio.run(collect(w))
    assert answers(w.events) == []
    assert not any(event.get("status") == "complete" for event in w.events)
    w._native_exec.update_run_status.assert_not_called()
    if not options.get("fail"):
        w.finalize_conversation.assert_not_called()


@pytest.mark.parametrize("options", [{"managed": False}, {"tools": False}])
def test_unaffected_streams_keep_live_content(options):
    w = worker(**options)
    asyncio.run(collect(w))
    assert "".join(answers(w.before_save)) == "First answer"
    assert "".join(answers(w.events)) == "First answer"


@pytest.mark.parametrize("managed", [True, False])
def test_reasoning_only_turn_remains_open_for_retry(managed):
    w = worker(managed=managed, empty=True)
    asyncio.run(collect(w))
    assert w._empty_turn is True
    assert answers(w.events) == []
    assert any(event["type"] == "reasoning" for event in w.events)
    assert not any(event.get("status") == "complete" for event in w.events)
    w.finalize_conversation.assert_not_called()
    w._native_exec.update_run_status.assert_not_called()


TOGETHER_KIMI_MODEL = "moonshotai/Kimi-K3.1-Pro"


@pytest.mark.parametrize(
    "requested,expected",
    [
        (0, 0.95),
        (0.35, 0.95),
        (0.85, 0.95),
        (0.95, 0.95),
        (0.98, 0.98),
        (1.0, 1.0),
        (None, None),
    ],
)
def test_together_kimi_outbound_sampling(requested, expected):
    w = worker(managed=False)
    w._normalize_byok_top_p = TogetherKimiWorker._normalize_byok_top_p.__get__(w)
    w.assistant_config.update(top_p=requested, temperature=0.35, max_tokens=1024)
    asyncio.run(collect(w, TOGETHER_KIMI_MODEL))
    outbound = (
        w._get_client_instance.return_value.stream_chat_completion.call_args.kwargs
    )
    if expected is None:
        assert "top_p" not in outbound
    else:
        assert outbound["top_p"] == expected
    assert outbound["temperature"] == 0.35
    assert outbound["max_tokens"] == 1024
    assert outbound["tools"] == TOOLS
    assert w.assistant_config["top_p"] == requested


@pytest.mark.parametrize(
    "invalid", [-0.01, 1.01, True, "0.85", float("nan"), float("inf")]
)
def test_together_kimi_invalid_top_p_not_sent(invalid):
    w = worker(managed=False)
    w._normalize_byok_top_p = TogetherKimiWorker._normalize_byok_top_p.__get__(w)
    w.assistant_config["top_p"] = invalid
    with pytest.raises(ValueError, match="top_p"):
        asyncio.run(collect(w, TOGETHER_KIMI_MODEL))
    w._get_client_instance.return_value.stream_chat_completion.assert_not_called()


@pytest.mark.parametrize(
    "worker_cls,model",
    [
        (TogetherKimiWorker, "moonshotai/Kimi-K2.5"),
        (TogetherQwenWorker, "Qwen/Qwen3-32B"),
        (HyperbolicKimiWorker, "kimi-k3"),
    ],
)
def test_other_byok_models_preserve_sampling(worker_cls, model):
    w = worker(managed=False)
    w._normalize_byok_top_p = worker_cls._normalize_byok_top_p.__get__(w)
    w.assistant_config["top_p"] = 0.85
    asyncio.run(collect(w, model))
    outbound = (
        w._get_client_instance.return_value.stream_chat_completion.call_args.kwargs
    )
    assert outbound["top_p"] == 0.85


def test_managed_sampling_bypasses_byok_normalization():
    w = worker()
    w._normalize_byok_top_p = Mock(side_effect=AssertionError("BYOK hook called"))
    w.assistant_config["top_p"] = 0.85
    asyncio.run(collect(w, "global.moonshotai.kimi-k3.1"))
    w._normalize_byok_top_p.assert_not_called()
    outbound = (
        w._get_client_instance.return_value.stream_chat_completion.call_args.kwargs
    )
    assert "top_p" not in outbound
    assert outbound["max_completion_tokens"] == 2048
    assert outbound["reasoning_effort"] == "low"
