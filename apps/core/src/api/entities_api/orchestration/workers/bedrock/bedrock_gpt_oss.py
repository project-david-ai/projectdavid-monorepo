"""Bedrock GPT-OSS over the existing managed native SSE transport."""

from projectdavid_common.constants.ai_model_map import translate_model_id

from src.api.entities_api.clients.bedrock_gpt_oss_stream import normalize_reasoning
from src.api.entities_api.clients.bedrock_models import MODELS
from src.api.entities_api.clients.bedrock_runtime_config import BedrockRuntimeConfig
from src.api.entities_api.clients.inference_accounting_context import (
    current_accounting_scope,
)
from src.api.entities_api.clients.unified_async_client import get_cached_client
from src.api.entities_api.orchestration.workers.base_workers.gpt_oss_base import (
    GptOssBaseWorker,
)


class BedrockGptOssWorker(GptOssBaseWorker):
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
        return get_cached_client(config.api_key, config.base_url, enable_logging=False)

    def _managed_request_options(self, model, max_tokens):
        spec = MODELS.get(model)
        if spec is None or spec.family != "gpt_oss":
            raise ValueError("Unsupported GPT-OSS model")
        limit = spec.completion_cap if max_tokens is None else max_tokens
        if (
            not isinstance(limit, int)
            or isinstance(limit, bool)
            or not 1 <= limit <= spec.completion_cap
        ):
            raise ValueError("Invalid GPT-OSS completion token limit")
        return {"max_completion_tokens": limit, "reasoning_effort": "medium"}

    def _prepare_provider_stream(self, raw_stream):
        return normalize_reasoning(raw_stream)

    async def _execute_stream_request(self, client, payload: dict):
        return client.stream_chat_completion(**payload)
