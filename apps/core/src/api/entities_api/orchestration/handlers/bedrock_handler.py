from contextlib import aclosing
from typing import Any, AsyncGenerator, Optional

from projectdavid_common.constants.ai_model_map import translate_model_id

from src.api.entities_api.clients.bedrock_models import MODELS
from src.api.entities_api.orchestration.engine.inference_arbiter import InferenceArbiter
from src.api.entities_api.orchestration.workers.bedrock.bedrock_ergo import (
    BedrockErgoWorker,
)
from src.api.entities_api.orchestration.workers.bedrock.bedrock_gpt_oss import (
    BedrockGptOssWorker,
)
from src.api.entities_api.orchestration.workers.bedrock.bedrock_kimi import (
    BedrockKimiWorker,
)
from src.api.entities_api.orchestration.workers.bedrock.bedrock_qwen import (
    BedrockQwenWorker,
)


class BedrockHandler:
    """Dispatch supported Bedrock model families to isolated workers."""

    def __init__(self, arbiter: InferenceArbiter):
        self.arbiter = arbiter

    def _get_specific_handler_instance(self, unified_model_id: str) -> Any:
        model = unified_model_id.strip()
        if not model.startswith("bedrock/"):
            raise ValueError("Invalid Bedrock model identifier")
        upstream_model = translate_model_id(model)
        spec = MODELS.get(upstream_model)
        workers = {
            "ergo": BedrockErgoWorker,
            "gpt_oss": BedrockGptOssWorker,
            "kimi": BedrockKimiWorker,
            "qwen": BedrockQwenWorker,
        }
        if spec is None or spec.family not in workers:
            raise ValueError("Unsupported Bedrock model family")
        return self.arbiter.get_provider_instance(workers[spec.family])

    async def process_conversation(
        self,
        thread_id: str,
        message_id: Optional[str],
        run_id: str,
        assistant_id: str,
        model: Any,
        stream_reasoning: bool = False,
        api_key: Optional[str] = None,
        **kwargs,
    ) -> AsyncGenerator[str, None]:
        worker = self._get_specific_handler_instance(model)
        async with aclosing(
            worker.process_conversation(
                thread_id=thread_id,
                message_id=message_id,
                run_id=run_id,
                assistant_id=assistant_id,
                model=model,
                stream_reasoning=stream_reasoning,
                api_key=api_key,
                **kwargs,
            )
        ) as stream:
            async for chunk in stream:
                yield chunk

    async def stream(
        self,
        thread_id: str,
        message_id: Optional[str],
        run_id: str,
        assistant_id: str,
        model: Any,
        stream_reasoning: bool = False,
        api_key: Optional[str] = None,
        **kwargs,
    ) -> AsyncGenerator[str, None]:
        worker = self._get_specific_handler_instance(model)
        async with aclosing(
            worker.stream(
                thread_id=thread_id,
                message_id=message_id,
                run_id=run_id,
                assistant_id=assistant_id,
                model=model,
                stream_reasoning=stream_reasoning,
                api_key=api_key,
                **kwargs,
            )
        ) as stream:
            async for chunk in stream:
                yield chunk

    async def process_function_calls(
        self,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        model: Any = None,
        api_key: Optional[str] = None,
        **kwargs,
    ) -> AsyncGenerator[str, None]:
        # No direct tool execution while this provider is uncommissioned.
        raise RuntimeError("Inference provider unavailable.")
        yield  # Preserve the async generator interface.
