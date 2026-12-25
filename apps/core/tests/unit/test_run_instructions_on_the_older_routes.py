"""A Run's own instructions reach the older Llama, ServiceNow and Ollama workers too."""

import pytest

from src.api.entities_api.orchestration.workers.base_workers.DEPRECATED_llama_base import (
    LlamaBaseWorker,
)
from src.api.entities_api.orchestration.workers.base_workers.DEPRECATED_ollama_default_base import (
    OllamaDefaultBaseWorker,
)
from src.api.entities_api.orchestration.workers.base_workers.DEPRECATED_service_now_base import (
    ServiceNowBaseWorker,
)
from tests.unit.test_empty_turn import converse, worker_for


class _ContextAsked(Exception):
    """Ends the turn once the context window has been asked for."""


@pytest.mark.parametrize(
    "base", [LlamaBaseWorker, OllamaDefaultBaseWorker, ServiceNowBaseWorker]
)
@pytest.mark.parametrize("given", ["RUN-RULE", None], ids=["given", "omitted"])
def test_the_context_is_built_with_the_instructions_of_the_run(base, given):
    worker = worker_for(base, [])
    worker.redis = None  # the ServiceNow worker reads it before the context
    worker._native_exec.run.instructions = given
    asked = []

    async def window(*args, **kwargs):
        asked.append(kwargs)
        raise _ContextAsked

    worker._set_up_context_window = window
    try:
        converse(worker)
    except _ContextAsked:
        pass

    assert [call.get("run_instructions", "not passed") for call in asked] == [given]
