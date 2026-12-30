"""Kimi on the managed native SSE path; registry commissioning is separate."""

import os
from datetime import datetime, timezone

from projectdavid_common.constants.ai_model_map import translate_model_id

from src.api.entities_api.clients.bedrock_models import MODELS, resolve_reasoning_effort
from src.api.entities_api.clients.bedrock_runtime_config import BedrockRuntimeConfig
from src.api.entities_api.clients.inference_accounting_context import (
    current_accounting_scope,
)
from src.api.entities_api.clients.unified_async_client import get_cached_client
from src.api.entities_api.orchestration.workers.base_workers.kimi_base import (
    KimiBaseWorker,
)


class BedrockKimiWorker(KimiBaseWorker):
    MANAGED_BEDROCK = True
    NATIVE_STREAM_ONLY = True

    def _runtime_timestamp(self) -> str:
        # Said after tool extraction, outside any breakpoint: _apply_managed_prompt_cache.
        return ""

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

    def _managed_request_options(self, model, max_tokens, reasoning_effort=None):
        spec = MODELS.get(model)
        if spec is None or spec.family != "kimi":
            raise ValueError("Unsupported Kimi model")
        limit = spec.completion_cap if max_tokens is None else max_tokens
        if type(limit) is not int:  # noqa: E721
            raise ValueError("Invalid Kimi completion token limit")
        if not 1 <= limit <= spec.completion_cap:
            raise ValueError("Invalid Kimi completion token limit")
        effective_effort = resolve_reasoning_effort(
            f"bedrock/{model}",
            request_effort=reasoning_effort,
        )
        options = {
            "max_completion_tokens": limit,
            "reasoning_effort": effective_effort,
        }
        # Only where a deployment asks for it: in this mode the host keeps nothing behind the
        # cache point, and each call of a Run pays in full for all that was said and done.
        if (
            spec.prompt_caching
            and os.getenv("BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE", "").strip().lower()
            == "true"
        ):
            options["prompt_cache_options"] = {"mode": "explicit", "ttl": "30m"}
        return options

    def _apply_managed_prompt_cache(self, ctx, request_options, *, run):
        """Say the time last, so that a request begins with the whole of the one before it."""
        first = ctx[0] if ctx else {}
        content = first.get("content")
        if (
            getattr(self, "_research_finalizing", False)
            or first.get("role") != "system"
            or not isinstance(content, str)
            or not content.strip()
        ):
            request_options.pop("prompt_cache_options", None)
            return ctx

        if "prompt_cache_options" not in request_options:
            # The host keeps each request whole, so the next Run of a chat may go on from it: the
            # clock is that of every such host.
            clock = super()._runtime_timestamp()
            return [{**first, "content": f"{content}\n\n{clock}"}, *ctx[1:]]

        # The orchestrator persists started_at once, before the first turn.
        # A missing lifecycle write must not turn creation time into "now".
        epoch = run.started_at
        label = "Run started at"
        if epoch is None:
            epoch = run.created_at
            label = "Run created at"
        instant = datetime.fromtimestamp(epoch, timezone.utc)
        timestamp = f"{label}: {instant:%Y-%m-%d %H:%M:%S} UTC"
        # Only instructions are reusable across Runs at this breakpoint.
        content = [
            {
                "type": "text",
                "text": content,
                "prompt_cache_breakpoint": {"mode": "explicit"},
            },
            {"type": "text", "text": timestamp},
        ]
        return [{**first, "content": content}, *ctx[1:]]

    async def _execute_stream_request(self, client, payload: dict):
        return client.stream_chat_completion(**payload)
