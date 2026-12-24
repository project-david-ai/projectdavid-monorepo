# src/api/entities_api/orchestration/workers/base_workers/ergo_base.py
from __future__ import annotations

import asyncio
import json
import os
import uuid
from abc import ABC, abstractmethod
from contextlib import aclosing
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Dict, Optional, Union

from projectdavid import StreamEvent
from projectdavid_common.constants.ai_model_map import translate_model_id
from projectdavid_common.utilities.logging_service import LoggingUtility
from projectdavid_common.validation import StatusEnum

# --- DEPENDENCIES ---
from src.api.entities_api.cache.assistant_cache import AssistantCache
from src.api.entities_api.clients.inference_accounting_context import (
    managed_research_scope_matches,
)
from src.api.entities_api.clients.multimodal_utils import is_multimodal
from src.api.entities_api.dependencies import get_redis_sync
from src.api.entities_api.orchestration.engine.orchestrator_core import OrchestratorCore

# --- MIXINS ---
from src.api.entities_api.orchestration.mixins.provider_mixins import _ProviderMixins
from src.api.entities_api.services.coding_condensation import turn_note

LOG = LoggingUtility()


class ErgoBaseWorker(
    _ProviderMixins,
    OrchestratorCore,
    ABC,
):
    """Ergo model-family adapter using the existing orchestration and mixins.

    Text and native function tools only until additional modalities are verified.
    Provider connectivity remains the concrete subclass's responsibility.
    """

    _core_owns_research_output = True
    USE_NATIVE_TOOLS = True
    NATIVE_STREAM_ONLY = True
    DEFAULT_MAX_COMPLETION_TOKENS = 8192
    MAX_COMPLETION_TOKENS = 131072

    @classmethod
    def completion_limit(cls, value: int | None) -> int:
        if value is None:
            return cls.DEFAULT_MAX_COMPLETION_TOKENS
        # Require an exact int: bool and int subclasses are not valid limits.
        if type(value) is not int:  # noqa: E721
            raise ValueError("Invalid Ergo completion token limit")
        if not 1 <= value <= cls.MAX_COMPLETION_TOKENS:
            raise ValueError("Invalid Ergo completion token limit")
        return value

    def __init__(
        self,
        *,
        assistant_id: str | None = None,
        thread_id: str | None = None,
        redis=None,
        base_url: str | None = None,
        api_key: str | None = None,
        delete_ephemeral_thread: bool = False,
        assistant_cache_service: Optional[AssistantCache] = None,
        **extra,
    ) -> None:
        super().__init__(**extra)

        self.api_key = api_key or extra.get("api_key")
        # ephemeral worker config
        # These objects are used for deep search and engineering flows
        self.is_deep_research = None
        self._scratch_pad_thread = None
        self._batfish_owner_user_id: str | None = None
        self.is_engineer = None
        self._delete_ephemeral_thread = delete_ephemeral_thread or extra.get(
            "delete_ephemeral_thread"
        )
        self.ephemeral_supervisor_id = None
        self._research_worker_thread = None
        self._worker_thread = None

        self.redis = redis or get_redis_sync()

        if assistant_cache_service:
            self._assistant_cache = assistant_cache_service
        elif "assistant_cache" in extra and isinstance(
            extra["assistant_cache"], AssistantCache
        ):
            self._assistant_cache = extra["assistant_cache"]

        legacy_config = extra.get("assistant_config") or extra.get("assistant_cache")
        self.assistant_config: Dict[str, Any] = (
            legacy_config if isinstance(legacy_config, dict) else {}
        )

        self._david_client: Any = None
        self.assistant_id = assistant_id
        self.thread_id = thread_id
        self.base_url = base_url or os.getenv("BASE_URL")

        self.model_name = extra.get("model_name", "amazon.ergo-1.0")
        self.max_context_window = extra.get("max_context_window", 128000)
        self.threshold_percentage = extra.get("threshold_percentage", 0.8)

        self._current_tool_call_id: str | None = None
        self._pending_tool_payload: Optional[Dict[str, Any]] = None
        self._decision_payload: Optional[Dict[str, Any]] = None

        self.setup_services()

        LOG.debug(f"{self.__class__.__name__} ready (assistant={assistant_id})")

    @abstractmethod
    def _get_client_instance(self, api_key: str | None):
        pass

    async def stream(
        self,
        thread_id: str,
        message_id: str | None,
        run_id: str,
        assistant_id: str,
        model: Any,
        *,
        force_refresh: bool = False,
        stream_reasoning: bool = True,
        api_key: str | None = None,
        **kwargs,
    ) -> AsyncGenerator[Union[str, StreamEvent], None]:
        """Execute one Ergo inference turn; OrchestratorCore owns the loop."""

        # Ephemeral supervisor / delegation state

        self._run_user_id = None
        self.ephemeral_supervisor_id = None
        self._scratch_pad_thread = None
        # Check provider readiness before creating any supervisor or tool state.
        client = self._get_client_instance(api_key=api_key)
        stop_event = self.start_cancellation_monitor(run_id)

        # Capture original assistant_id BEFORE any identity swap
        # the swap may mutate self.assistant_id to the supervisor's ID,
        # and we need the original for cleanup / fallback.
        _original_assistant_id = assistant_id

        # --- 1. State Initialization ---
        self._current_tool_call_id = None
        self._decision_payload = None
        self._tool_queue = []
        accumulated: str = ""
        assistant_reply: str = ""
        decision_buffer: str = ""
        current_block: str | None = None
        pre_mapped_model = model

        # Preserve the Project David runtime model exactly as requested.
        # Provider-specific mapping below is local to this stream invocation;
        # delegated workers inherit the original runtime model identifier.
        self._inference_model = pre_mapped_model

        try:
            # --- 2. Model Resolution ---
            model = translate_model_id(model)

            self.assistant_id = assistant_id

            # Load the normalized config for the requested assistant from cache.
            # This populates self.assistant_config with metadata, flags, and settings.
            await self._ensure_config_loaded()

            # Read all role signals from the assistant's normalized config.
            # These are set via meta_data at ephemeral creation time (or via the
            # assistant record for standard assistants).

            self.is_deep_research = self.assistant_config.get("deep_research", False)
            self.is_engineer = self.assistant_config.get("is_engineer", False)

            agent_mode_setting = self.assistant_config.get("agent_mode", False)
            decision_telemetry = self.assistant_config.get("decision_telemetry", False)

            # Default web_access from config  may be overridden by role resolution below
            web_access_setting = self.assistant_config.get("web_access", False)

            # Extract from meta_data for dynamic ephemeral flags
            raw_meta = self.assistant_config.get("meta_data", {})

            # Worker role flags  mutually exclusive, enforced below
            is_worker_val = raw_meta.get(
                "is_research_worker", raw_meta.get("research_worker_calling", False)
            )
            research_worker_setting = str(
                is_worker_val
            ).lower() == "true" or self.assistant_config.get(
                "is_research_worker", False
            )

            # Check for "junior_engineer" (and fallback to "junior_engineer_calling" just in case)
            is_junior_val = raw_meta.get(
                "junior_engineer", raw_meta.get("junior_engineer_calling", False)
            )
            junior_engineer_setting = str(is_junior_val).lower() == "true"

            # Exactly one role is active per invocation.
            # Priority: Senior Engineer > Research Supervisor > Research Worker > Junior Engineer > Standard

            if self.is_engineer:
                web_access_setting = False
                research_worker_setting = False
                junior_engineer_setting = False
                self.is_deep_research = False

            elif self.is_deep_research:
                web_access_setting = False
                research_worker_setting = False
                junior_engineer_setting = False
                # Validate both request credentials; never persist them in Run
                # metadata. Delegation receives them through tool dispatch.
                if not kwargs.get("project_david_api_key"):
                    raise RuntimeError(
                        "Deep Research requires the caller Project David API key."
                    )
                if not api_key and not managed_research_scope_matches(
                    model=pre_mapped_model,
                    run_id=run_id,
                    thread_id=thread_id,
                    assistant_id=_original_assistant_id,
                ):
                    raise RuntimeError(
                        "Deep Research requires the caller provider API key."
                    )

                await self._native_exec.update_run_fields(
                    run_id, meta_data={"delegated_model": pre_mapped_model}
                )

            elif research_worker_setting:
                web_access_setting = True
                junior_engineer_setting = False

            elif junior_engineer_setting:
                web_access_setting = False
                research_worker_setting = False

            LOG.debug(
                "[ROLE CONFIG] "
                "SeniorEngineer=%s | "
                "DeepResearch=%s | "
                "ResearchWorker=%s | "
                "JuniorEngineer=%s | "
                "WebAccess=%s ",
                self.is_engineer,
                self.is_deep_research,
                research_worker_setting,
                junior_engineer_setting,
                web_access_setting,
            )

            # CAPTURE REAL USER ID

            run_instructions = None
            try:
                run = await self._native_exec.retrieve_run(run_id)
                run_instructions = run.instructions
                self._run_user_id = run.user_id

                meta = run.meta_data or {}

                meta_scratchpad = meta.get("scratch_pad_thread")

                if self._batfish_owner_user_id is None:
                    self._batfish_owner_user_id = run.user_id

                if self._scratch_pad_thread is None and meta_scratchpad:
                    self._scratch_pad_thread = meta_scratchpad

                LOG.info(
                    "STREAM  Captured run_user_id=%s | batfish_owner=%s | scratch_pad_thread=%s",
                    self._run_user_id,
                    self._batfish_owner_user_id,
                    self._scratch_pad_thread,
                )
            except Exception:
                self._run_user_id = None
                raise RuntimeError("Unable to resolve Run owner") from None

            await self._handle_role_based_identity_swap(
                requested_model=pre_mapped_model
            )

            if self.assistant_id != _original_assistant_id:
                LOG.info(
                    f"Identity swapped from {_original_assistant_id} to {self.assistant_id}. Reloading config."
                )
                await self._ensure_config_loaded()

            # SCRATCHPAD THREAD PINNING

            if not self._scratch_pad_thread:
                self._scratch_pad_thread = thread_id

            LOG.info(
                "STREAM  Scratchpad thread pinned to: %s", self._scratch_pad_thread
            )

            ctx = await self._set_up_context_window(
                assistant_id=self.assistant_id,
                thread_id=thread_id,
                run_instructions=(
                    run_instructions
                    if self.assistant_id == _original_assistant_id
                    else None
                ),
                trunk=True,
                structured_tool_call=self.USE_NATIVE_TOOLS,
                native_research_tool_protocol=self.USE_NATIVE_TOOLS,
                force_refresh=force_refresh,
                agent_mode=agent_mode_setting,
                decision_telemetry=decision_telemetry,
                web_access=web_access_setting,
                deep_research=self.is_deep_research,
                engineer=self.is_engineer,
                research_worker=research_worker_setting,
                junior_engineer=junior_engineer_setting,
            )

            yield json.dumps({"type": "status", "status": "started", "run_id": run_id})

            if is_multimodal(ctx):
                raise ValueError("Ergo currently supports text input only")

            # Extract tool definitions from the system message and pass them
            # natively to the provider via tools=. Required for providers that
            # no longer parse text-embedded tool definitions from the system prompt.
            # Falls back gracefully  if extraction yields nothing, tools=None
            # and the text-embedded definitions remain in the system prompt.

            native_tools = None
            if self.USE_NATIVE_TOOLS:
                ctx, native_tools = self.prepare_native_tool_context(ctx)
                if native_tools:
                    LOG.info(
                        "NATIVE TOOLS  Extracted %d tool(s) for native dispatch: %s",
                        len(native_tools),
                        [t.get("function", {}).get("name") for t in native_tools],
                    )
                else:
                    LOG.warning(
                        "NATIVE TOOLS  USE_NATIVE_TOOLS=True but no tools extracted "
                        "from system message  falling back to text-embedded definitions."
                    )

            payload = {
                "messages": ctx,
                "model": model,
                "max_completion_tokens": self.completion_limit(
                    self._completion_budget(model)
                ),
                "reasoning_effort": "medium",
            }
            if native_tools:
                payload["tools"] = native_tools
            raw_stream = await self._execute_stream_request(client, payload)

            structured_tool_calls: list[Dict[str, Any]] = []

            async with aclosing(raw_stream):
                async for chunk in self._provider_deltas(raw_stream, run_id):
                    if stop_event.is_set():
                        raise asyncio.CancelledError()

                    if chunk.get("type") == "tool_call":
                        structured_call = chunk.get("content")
                        if isinstance(structured_call, dict):
                            structured_tool_calls.append(structured_call)

                    (
                        current_block,
                        accumulated,
                        assistant_reply,
                        decision_buffer,
                        should_skip,
                    ) = self._handle_chunk_accumulation(
                        chunk,
                        current_block,
                        accumulated,
                        assistant_reply,
                        decision_buffer,
                    )
                    if should_skip:
                        continue

                    yield json.dumps(chunk)

            # Ensure any dangling XML tag is closed cleanly at end of stream
            if current_block:
                accumulated += f"</{current_block}>"

            if decision_buffer:
                try:
                    self._decision_payload = json.loads(decision_buffer.strip())
                except Exception:
                    LOG.warning("Failed to parse Ergo decision buffer")

            tool_calls_batch = []

            if structured_tool_calls:
                tool_calls_batch = self.set_structured_function_calls(
                    structured_tool_calls
                )
                if self.NATIVE_STREAM_ONLY and len(tool_calls_batch) != len(
                    structured_tool_calls
                ):
                    raise ValueError("Native tool routing lost a validated call")

            # Native transports never reinterpret assistant text as tool calls.
            if not tool_calls_batch and not self.NATIVE_STREAM_ONLY:
                tool_calls_batch = self.parse_and_set_function_calls(
                    accumulated, assistant_reply
                )

            message_to_save = assistant_reply
            final_status = StatusEnum.completed.value
            turn = self._judge_turn(run_id, assistant_reply, tool_calls_batch)

            if tool_calls_batch:
                self._tool_queue = tool_calls_batch
                final_status = StatusEnum.pending_action.value

                tool_calls_structure = []
                for tool in tool_calls_batch:
                    t_id = tool.get("id") or f"call_{uuid.uuid4().hex[:8]}"
                    tool_calls_structure.append(
                        {
                            "id": t_id,
                            "type": "function",
                            "function": {
                                "name": tool.get("name"),
                                "arguments": json.dumps(tool.get("arguments", {})),
                            },
                        }
                    )

                message_to_save = json.dumps(tool_calls_structure)

            yield json.dumps(
                {"type": "status", "status": "processing", "run_id": run_id}
            )

            defer_research_final = bool(
                getattr(self, "_research_output_role", None) and not tool_calls_batch
            )
            if message_to_save and not defer_research_final and turn.kept:
                await self.finalize_conversation(
                    message_to_save,
                    thread_id,
                    self.assistant_id,
                    run_id,
                    **turn_note(
                        getattr(self, "_coding", None),
                        assistant_reply,
                        tool_calls_batch,
                    ),
                )

            if not defer_research_final and turn.ends:
                await self._native_exec.update_run_status(run_id, final_status)

            if not tool_calls_batch and not defer_research_final and turn.ends:
                yield json.dumps(
                    {"type": "status", "status": "complete", "run_id": run_id}
                )

        finally:
            stop_event.set()

    def _runtime_timestamp(self) -> str:
        """Keep the automatic prompt cache prefix stable within each UTC hour."""
        return datetime.now(timezone.utc).strftime(
            "Today's date and time: %Y-%m-%d %H:00 UTC (hour precision)"
        )
