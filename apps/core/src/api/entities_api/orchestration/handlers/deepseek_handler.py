from contextlib import aclosing
from typing import Any, AsyncGenerator

from src.api.entities_api.clients.deepseek_models import deepseek_model
from src.api.entities_api.orchestration.engine.inference_arbiter import InferenceArbiter
from src.api.entities_api.orchestration.workers.deepseek.deepseek_native import (
    DeepSeekWorker,
)


class DeepSeekHandler:
    """Hand a request for a model of DeepSeek's own API to its worker."""

    def __init__(self, arbiter: InferenceArbiter):
        self.arbiter = arbiter

    def _get_specific_handler_instance(self, unified_model_id: str) -> Any:
        if deepseek_model(unified_model_id) is None:
            raise ValueError("Unsupported DeepSeek model")
        return self.arbiter.get_provider_instance(DeepSeekWorker)

    async def process_conversation(
        self, *, model: str, **asked: Any
    ) -> AsyncGenerator[str, None]:
        worker = self._get_specific_handler_instance(model)
        async with aclosing(worker.process_conversation(model=model, **asked)) as run:
            async for chunk in run:
                yield chunk

    async def stream(self, *, model: str, **asked: Any) -> AsyncGenerator[str, None]:
        worker = self._get_specific_handler_instance(model)
        async with aclosing(worker.stream(model=model, **asked)) as turn:
            async for chunk in turn:
                yield chunk
