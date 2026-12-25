"""Unit tests for reasoning_effort forwarding in SDK inference transport."""

import pytest
from projectdavid_common.schemas.enums import ReasoningEffort

from projectdavid.clients.synchronous_inference_wrapper import (
    SynchronousInferenceStream,
)


def test_sync_stream_setup_and_stream_chunks_forward_reasoning_effort():
    stream = SynchronousInferenceStream.__new__(SynchronousInferenceStream)
    stream.setup(
        thread_id="thread_1",
        assistant_id="asst_1",
        message_id="msg_1",
        run_id="run_1",
        reasoning_effort=ReasoningEffort.high,
    )
    captured = {}

    class _FakeInferenceClient:
        def stream_inference_response(self, **kwargs):
            captured.update(kwargs)

            async def _gen():
                yield {"type": "status", "status": "complete"}

            return _gen()

    stream.inference_client = _FakeInferenceClient()
    list(stream.stream_chunks(model="projectdavid/kimi-k3.1"))
    assert captured["reasoning_effort"] == "high"

    # Per-call override wins over setup()
    captured.clear()
    list(
        stream.stream_chunks(
            model="projectdavid/kimi-k3.1", reasoning_effort=ReasoningEffort.max
        )
    )
    assert captured["reasoning_effort"] == "max"

    # Omitted on both setup and call -> omitted from transport kwargs
    captured.clear()
    stream.setup(
        thread_id="thread_1",
        assistant_id="asst_1",
        message_id="msg_1",
        run_id="run_1",
    )
    list(stream.stream_chunks(model="projectdavid/kimi-k3.1"))
    assert "reasoning_effort" not in captured


def test_sync_stream_keeps_invalid_effort_rejected_by_schema():
    stream = SynchronousInferenceStream.__new__(SynchronousInferenceStream)
    stream.setup(
        thread_id="thread_1",
        assistant_id="asst_1",
        message_id="msg_1",
        run_id="run_1",
        reasoning_effort="minimal",
    )
    from projectdavid.clients.inference_client import InferenceClient

    real_client = InferenceClient.__new__(InferenceClient)
    stream.inference_client = real_client
    with pytest.raises(ValueError):
        list(stream.stream_chunks(model="projectdavid/kimi-k3.1"))
