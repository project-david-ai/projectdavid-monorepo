"""DeepSeek's own API on the caller's own key (specs/005-run-execution, FR-032).

One worker serves every model of it. What its API asks for beyond the chat form of the others is
here: the reasoning goes back with the thread, the thinking is chosen by effort, and a fault that
passes is told in words. Read on 2027-01-01 at https://api-docs.deepseek.com:
``/api/create-chat-completion/``, ``/guides/thinking_mode/`` and ``/quick_start/error_codes/``.
"""

from __future__ import annotations

import os
from contextlib import aclosing
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from projectdavid_common.constants.ai_model_map import translate_model_id

from src.api.entities_api.clients import deepseek_models
from src.api.entities_api.clients.bedrock_models import resolve_reasoning_effort
from src.api.entities_api.clients.call_faults import (
    BrokenAnswer,
    WithheldAnswer,
    is_passing,
)
from src.api.entities_api.clients.multimodal_utils import is_multimodal
from src.api.entities_api.clients.unified_async_client import get_cached_client
from src.api.entities_api.orchestration.workers.base_workers.qwen_base import (
    QwenBaseWorker,
)
from src.api.entities_api.services.reply_reasoning import KEY as REASONING
from src.api.entities_api.utilities.safe_errors import (
    PROVIDER_AWAY,
    PROVIDER_BROKE_OFF,
    PROVIDER_WITHHELD,
    SafeError,
)

#: What goes back with an earlier reply whose reasoning Core does not have: it was written without
#: thinking or by another model, or it left the context. The API refuses such a reply without the
#: field, and its documentation does not say that it takes an empty one.
NO_REASONING = " "


class DeepSeekWorker(QwenBaseWorker):
    """The engine's loop over DeepSeek's API: its calls and its reasoning come as data."""

    NATIVE_STREAM_ONLY = True
    KEEPS_REASONING = True
    #: A call beside the loop wants a text of a bounded length, not thoughts that use it up.
    PLAIN_CALL_OPTIONS = deepseek_models.thinking(deepseek_models.NO_THINKING)

    def _get_client_instance(self, api_key: str):
        return get_cached_client(
            api_key=api_key,
            base_url=os.getenv("DEEPSEEK_BASE_URL") or deepseek_models.BASE_URL,
        )

    async def _execute_stream_request(self, client: Any, payload: dict) -> Any:
        return client.stream_chat_completion(**payload)

    def _get_model_map(self, model: str) -> str:
        return translate_model_id(model)

    def _host_reuses_prompts(self) -> bool:
        # DeepSeek keeps an account's prompts for a while and charges less for what it has.
        return True

    async def stream(self, *args: Any, **kwargs: Any) -> AsyncGenerator[Any, None]:
        """One turn. A fault that passes ends an ordinary Run at once, so its caller is told what
        it was; a coding Run asks again (INV-COD-36)."""
        try:
            async with aclosing(super().stream(*args, **kwargs)) as turn:
                async for frame in turn:
                    yield frame
        except Exception as fault:
            if getattr(self, "_coding", None) or not is_passing(fault):
                raise
            if isinstance(fault, WithheldAnswer):
                words = PROVIDER_WITHHELD
            elif isinstance(fault, BrokenAnswer):
                words = PROVIDER_BROKE_OFF
            else:
                words = PROVIDER_AWAY
            raise SafeError(words) from fault

    # -- the request ------------------------------------------------------------------------------

    def _byok_request_options(
        self, options: Dict[str, Any], model: str, efforts: Dict[str, Any], ctx: List
    ) -> Dict[str, Any]:
        known = deepseek_models.deepseek_model(model)
        if known is not None and known.vision is False and is_multimodal(ctx):
            raise SafeError(deepseek_models.TEXT_NO_IMAGES)
        return {
            **options,
            "stream_options": {"include_usage": True},
            **deepseek_models.thinking(resolve_reasoning_effort(model, **efforts)),
        }

    # -- the reasoning that goes back with the thread -----------------------------------------------

    def _normalize_roles(self, msgs: List[Dict]) -> List[Dict]:
        """As for every model, and a reply keeps its reasoning where the request has functions:
        without one the API takes no notice of it, and it would only use up the context.
        """
        normalized = super()._normalize_roles(msgs)
        if getattr(self, "_shown_functions", None):
            for message, kept in zip(msgs, normalized):
                if message.get(REASONING):
                    kept[REASONING] = message[REASONING]
        return normalized

    def prepare_native_tool_context(
        self, context_window: List[Dict]
    ) -> Tuple[List[Dict], Optional[List[Dict]]]:
        """The functions as data, and then every reply with the field that the API looks for."""
        context, tools = super().prepare_native_tool_context(context_window)
        for message in context if tools else ():
            if message.get("role") == "assistant":
                message.setdefault(REASONING, NO_REASONING)
        return context, tools
