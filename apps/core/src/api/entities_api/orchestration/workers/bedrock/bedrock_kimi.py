"""Kimi on the managed native SSE path; registry commissioning is separate."""

from projectdavid_common.constants.ai_model_map import translate_model_id

from src.api.entities_api.clients.bedrock_models import MODELS
from src.api.entities_api.clients.bedrock_runtime_config import BedrockRuntimeConfig
from src.api.entities_api.clients.inference_accounting_context import (
    current_accounting_scope,
)
from src.api.entities_api.clients.unified_async_client import get_cached_client
from src.api.entities_api.orchestration.workers.base_workers.kimi_base import (
    KimiBaseWorker,
)
from src.api.entities_api.utilities.assistant_manager import RESEARCH_MAX_TOKENS


class BedrockKimiWorker(KimiBaseWorker):
    MANAGED_BEDROCK = True
    NATIVE_STREAM_ONLY = True

    def _get_model_map(self, model):
        return translate_model_id(model)

    def _get_client_instance(self, api_key):
        scope = current_accounting_scope()
        if (
            api_key is not None
            or scope is None
            or scope.closed
            or scope.identity.provider != "bedrock"
            or scope.identity.provider_key_id is not None
            or scope.durability is None
            or scope.durability.failed
        ):
            raise RuntimeError("Inference provider unavailable.")
        config = BedrockRuntimeConfig.load()
        return get_cached_client(
            api_key=config.api_key, base_url=config.base_url, enable_logging=False
        )

    def _managed_request_options(self, model, max_tokens):
        spec = MODELS.get(model)
        if spec is None or spec.family != "kimi":
            raise ValueError("Unsupported Kimi model")
        limit = min(2048, spec.completion_cap) if max_tokens is None else max_tokens
        # Both research actors inherit the shared generation allowance. Bound
        # that default before admission without clipping explicit chat limits.
        if (
            type(limit) is int  # noqa: E721
            and limit == RESEARCH_MAX_TOKENS
            and getattr(self, "_research_output_role", None) in ("supervisor", "worker")
        ):
            limit = min(limit, spec.completion_cap)
        if type(limit) is not int:  # noqa: E721
            raise ValueError("Invalid Kimi completion token limit")
        if not 1 <= limit <= spec.completion_cap:
            raise ValueError("Invalid Kimi completion token limit")
        return {"max_completion_tokens": limit, "reasoning_effort": "low"}

    async def _execute_stream_request(self, client, payload: dict):
        return client.stream_chat_completion(**payload)
