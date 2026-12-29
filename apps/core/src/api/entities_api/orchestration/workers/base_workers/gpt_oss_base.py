# src/api/entities_api/workers/gpt_oss_worker.py
from __future__ import annotations

import asyncio
import json
import logging
import os
import queue as _queue_mod
import re
import threading
import time
import uuid
from abc import ABC, abstractmethod
from typing import Any, AsyncGenerator, Dict, Generator, List, Optional, Union

from dotenv import load_dotenv
from projectdavid import StreamEvent
from projectdavid_common.validation import StatusEnum

from src.api.entities_api.cache.assistant_cache import AssistantCache
from src.api.entities_api.clients.inference_accounting_context import (
    managed_research_scope_matches,
)

# --- DEPENDENCIES ---
from src.api.entities_api.clients.multimodal_utils import (
    is_multimodal,
    normalise_for_chat,
)
from src.api.entities_api.dependencies import get_redis_sync
from src.api.entities_api.orchestration.engine.orchestrator_core import OrchestratorCore

# --- MIXINS ---
from src.api.entities_api.orchestration.mixins.provider_mixins import _ProviderMixins
from src.api.entities_api.platform_tools.delegated_model_map.delegation_model_map import (
    get_delegated_model,
)
from src.api.entities_api.services.coding_condensation import turn_note
from src.api.entities_api.services.run_settings import managed_sampling, sampling
from src.api.entities_api.utilities.safe_errors import SafeError

load_dotenv()
logger = logging.getLogger(__name__)


class GptOssBaseWorker(
    _ProviderMixins,
    OrchestratorCore,
    ABC,
):
    """
    Async Base for GPT-OSS Providers.
    Corrects Turn 2 latency by terminating consumer tool streams immediately.

    Vision support:
        Multimodal messages (hydrated image blocks) are automatically detected
        and normalised to the OpenAI image_url format before dispatch.
        Normalisation is applied to cleaned_ctx AFTER prepare_native_tool_context
        so the tool extraction step is unaffected.

    Provider image limits:
        VISION_MAX_IMAGES controls how many images are passed per request.
        Default is None (unlimited). Subclasses override for providers with
        per-request image caps.
    """

    # Override in subclasses for providers with per-request image caps.
    # None = unlimited.
    VISION_MAX_IMAGES: Optional[int] = None

    # The recursive Core loop owns research answer persistence and completion.
    _core_owns_research_output = True

    # Match Qwen: providers without native tool support can retain text schemas.
    USE_NATIVE_TOOLS: bool = True
    CAPTURE_RESEARCH_WIRE: bool = False
    EXPLICIT_HARMONY_STOP: bool = False
    RECOVER_TOGETHER_WIRE: bool = False
    MANAGED_BEDROCK: bool = False
    NATIVE_STREAM_ONLY: bool = False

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

        self.model_name = extra.get("model_name", "openai/gpt-oss-120b")
        self.max_context_window = extra.get("max_context_window", 131072)
        self.threshold_percentage = extra.get("threshold_percentage", 0.8)

        self._current_tool_call_id: str | None = None
        self._pending_tool_payload: Optional[Dict[str, Any]] = None
        self._decision_payload: Optional[Dict[str, Any]] = None

        self.setup_services()

        if not hasattr(self, "get_function_call_state"):
            logger.error("CRITICAL: ToolRoutingMixin failed to load.")
            self.get_function_call_state = lambda: None
            self.set_function_call_state = lambda x: None
            self.set_tool_response_state = lambda x: None

        logger.debug("%s ready (assistant=%s)", self.__class__.__name__, assistant_id)

    @abstractmethod
    def _get_client_instance(self, api_key: str):
        pass

    def _managed_request_options(self, model, max_tokens):
        raise RuntimeError("Managed inference unavailable.")

    def _prepare_provider_stream(self, raw_stream):
        return raw_stream

    async def stream(
        self,
        thread_id: str,
        message_id: str | None,
        run_id: str,
        assistant_id: str,
        model: Any,
        *,
        force_refresh: bool = False,
        stream_reasoning: bool = False,
        api_key: str | None = None,
        **kwargs,
    ) -> AsyncGenerator[Union[str, StreamEvent], None]:

        self._run_user_id = None
        self.ephemeral_supervisor_id = None
        self._scratch_pad_thread = None

        stop_event = self.start_cancellation_monitor(run_id)

        _original_assistant_id = assistant_id

        self._current_tool_call_id = None
        self._pending_tool_payload = None
        self._decision_payload = None
        self._tool_queue: List[Dict] = []

        accumulated: str = ""
        assistant_reply: str = ""
        decision_buffer: str = ""
        current_block: str | None = None

        pre_mapped_model = model
        self._inference_model = pre_mapped_model
        try:
            if hasattr(self, "_get_model_map") and (
                mapped := self._get_model_map(model)
            ):
                model = mapped

            self.assistant_id = assistant_id
            await self._ensure_config_loaded()

            # ------------------------------------------------------------------
            # 3. ROLE FLAG EXTRACTION
            # ------------------------------------------------------------------
            self.is_deep_research = self.assistant_config.get("deep_research", False)
            self.is_engineer = self.assistant_config.get("is_engineer", False)

            agent_mode_setting = self.assistant_config.get("agent_mode", False)
            decision_telemetry = self.assistant_config.get("decision_telemetry", False)

            web_access_setting = self.assistant_config.get("web_access", False)

            raw_meta = self.assistant_config.get("meta_data", {})

            is_worker_val = raw_meta.get(
                "is_research_worker", raw_meta.get("research_worker_calling", False)
            )
            research_worker_setting = str(
                is_worker_val
            ).lower() == "true" or self.assistant_config.get(
                "is_research_worker", False
            )

            is_junior_val = raw_meta.get(
                "junior_engineer", raw_meta.get("junior_engineer_calling", False)
            )
            junior_engineer_setting = str(is_junior_val).lower() == "true"

            # ------------------------------------------------------------------
            # 4. ROLE CONFLICT RESOLUTION
            # ------------------------------------------------------------------
            if self.is_engineer:
                web_access_setting = False
                research_worker_setting = False
                junior_engineer_setting = False
                self.is_deep_research = False

            elif self.is_deep_research:
                web_access_setting = False
                research_worker_setting = False
                junior_engineer_setting = False
                if not kwargs.get("project_david_api_key"):
                    raise RuntimeError(
                        "Deep Research requires the caller Project David API key."
                    )
                # A managed Run carries no provider's key: Core's own credential
                # and the Run's own admission stand for it.
                if not api_key and not managed_research_scope_matches(
                    model=pre_mapped_model,
                    run_id=run_id,
                    thread_id=thread_id,
                    assistant_id=_original_assistant_id,
                ):
                    raise RuntimeError(
                        "Deep Research requires the caller provider API key."
                    )
                delegation_model = get_delegated_model(requested_model=pre_mapped_model)
                await self._native_exec.update_run_fields(
                    run_id,
                    meta_data={"delegated_model": delegation_model},
                )

            elif research_worker_setting:
                web_access_setting = True
                junior_engineer_setting = False

            elif junior_engineer_setting:
                web_access_setting = False
                research_worker_setting = False

            logger.critical(
                "██████[ROLE CONFIG] "
                "SeniorEngineer=%s | "
                "DeepResearch=%s | "
                "ResearchWorker=%s | "
                "JuniorEngineer=%s | "
                "WebAccess=%s ██████",
                self.is_engineer,
                self.is_deep_research,
                research_worker_setting,
                junior_engineer_setting,
                web_access_setting,
            )

            # ------------------------------------------------------------------
            # CAPTURE REAL USER ID
            # ------------------------------------------------------------------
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

                logger.info(
                    "STREAM ▸ Captured run_user_id=%s | batfish_owner=%s | scratch_pad_thread=%s",
                    self._run_user_id,
                    self._batfish_owner_user_id,
                    self._scratch_pad_thread,
                )
            except Exception as e:
                self._run_user_id = None
                logger.warning(
                    "STREAM ▸ Could not resolve run_user_id: %s", type(e).__name__
                )

            # ------------------------------------------------------------------
            # 5. IDENTITY SWAP & RELOAD
            # ------------------------------------------------------------------
            await self._handle_role_based_identity_swap(
                requested_model=pre_mapped_model
            )

            if self.assistant_id != _original_assistant_id:
                logger.info(
                    f"Identity swapped from {_original_assistant_id} to {self.assistant_id}. Reloading config."
                )
                await self._ensure_config_loaded()

            # ------------------------------------------------------------------
            # SCRATCHPAD THREAD PINNING
            # ------------------------------------------------------------------
            if not self._scratch_pad_thread:
                self._scratch_pad_thread = thread_id

            logger.info(
                "STREAM ▸ Scratchpad thread pinned to: %s", self._scratch_pad_thread
            )

            # ------------------------------------------------------------------
            # 6. CONTEXT WINDOW CONSTRUCTION
            # ------------------------------------------------------------------
            raw_ctx = await self._set_up_context_window(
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

            # Extract only when native tool passing is enabled. Otherwise retain
            # the text-embedded schemas for the legacy parser.
            cleaned_ctx, extracted_tools = raw_ctx, None
            if self.USE_NATIVE_TOOLS:
                cleaned_ctx, extracted_tools = self.prepare_native_tool_context(raw_ctx)
                if extracted_tools:
                    logger.info(
                        "NATIVE TOOLS  Extracted %d tool(s) for native dispatch",
                        len(extracted_tools),
                    )
                else:
                    logger.warning(
                        "NATIVE TOOLS  No tools extracted from system message."
                    )

            # ------------------------------------------------------------------
            # 7. MULTIMODAL NORMALISATION
            # Applied to cleaned_ctx AFTER tool extraction so the system prompt
            # parsing in prepare_native_tool_context is unaffected.
            # Hydrated image blocks {"type": "image", "image": "data:..."} are
            # converted to OpenAI format {"type": "image_url", "image_url": {...}}.
            # Plain text contexts pass through untouched.
            # ------------------------------------------------------------------
            if is_multimodal(cleaned_ctx):
                if self.MANAGED_BEDROCK:
                    raise ValueError("This managed model supports text input only")
                logger.info(
                    "GptOssBaseWorker ▸ multimodal context detected — normalising to OpenAI "
                    "image_url format (max_images=%s).",
                    self.VISION_MAX_IMAGES,
                )
                cleaned_ctx = normalise_for_chat(
                    cleaned_ctx, max_images=self.VISION_MAX_IMAGES
                )

            if not api_key and not self.MANAGED_BEDROCK:
                raise SafeError("Missing API key.")

            client = self._get_client_instance(api_key=api_key)

            if not self.MANAGED_BEDROCK:
                logger.info("Inference context: %d messages", len(cleaned_ctx))

            _max_tokens = self._completion_budget(model)
            _temperature = sampling(self, "temperature", kwargs.get("temperature", 0.6))
            _top_p = sampling(self, "top_p")

            logger.info(
                "INFERENCE PARAMS ▸ max_tokens=%s | temperature=%s | top_p=%s",
                _max_tokens,
                _temperature,
                _top_p,
            )

            # A provider may emit final-channel prose before a later tool call.
            # For ordinary web-enabled turns, hold only answer content until
            # routing is resolved. Research and non-web streams keep their
            # existing lifecycle and token delivery.
            # Native web_search registration does not set the legacy
            # web_access flag. Use the actual functions exposed to the provider.
            native_web_search = any(
                tool.get("function", {}).get("name") == "perform_web_search"
                for tool in (extracted_tools or [])
            )
            defer_web_content = bool(
                (web_access_setting or native_web_search)
                and not self.is_engineer
                and not junior_engineer_setting
                and not self.is_deep_research
                and not research_worker_setting
                and not getattr(self, "_research_output_role", None)
            )
            # Together's existing Harmony policy also applies to ordinary native
            # web turns. Keep other providers and non-web roles unchanged.
            ordinary_web_wire = bool(
                defer_web_content and native_web_search and self.RECOVER_TOGETHER_WIRE
            )
            harmony_turn = bool(
                self.is_deep_research or research_worker_setting or ordinary_web_wire
            )

            # Harmony action boundaries apply to research synthesis as well as
            # tool-bearing turns. Enable explicit stops per provider.
            harmony_stop = bool(self.EXPLICIT_HARMONY_STOP and harmony_turn)
            stop_kwargs = {"stop": ["<|call|>", "<|return|>"]} if harmony_stop else {}
            if harmony_stop:
                logger.info("OSS_HARMONY_STOP_REQUEST run=%s model=%s", run_id, model)

            if self.MANAGED_BEDROCK:
                request_options = self._managed_request_options(model, _max_tokens)
                if sampled := managed_sampling(self, model):
                    request_options["sampling"] = sampled
            else:
                request_options = {
                    **stop_kwargs,
                    **({"max_tokens": _max_tokens} if _max_tokens is not None else {}),
                    **({"top_p": _top_p} if _top_p is not None else {}),
                    "stream": True,
                }
            raw_stream = self._prepare_provider_stream(
                client.stream_chat_completion(
                    messages=cleaned_ctx,
                    model=model,
                    **({"tools": extracted_tools} if extracted_tools else {}),
                    temperature=_temperature,
                    **request_options,
                )
            )

            wire_capture = None
            if self.CAPTURE_RESEARCH_WIRE and harmony_turn:
                from src.api.entities_api.clients.gpt_oss_wire import GptOssWireCapture

                wire_capture = GptOssWireCapture(
                    run_id,
                    extracted_tools,
                    allow_provider_recovery=self.RECOVER_TOGETHER_WIRE,
                )
                raw_stream = wire_capture.frames(raw_stream)

            yield json.dumps({"type": "status", "status": "started", "run_id": run_id})

            # ------------------------------------------------------------------
            # 8. STREAM LOOP
            # ------------------------------------------------------------------
            structured_tool_calls: List[Dict[str, Any]] = []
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
                    chunk, current_block, accumulated, assistant_reply, decision_buffer
                )

                if should_skip or (
                    defer_web_content and chunk.get("type") == "content"
                ):
                    continue

                yield json.dumps(chunk)

            # Cleanup open tags
            if current_block:
                accumulated += f"</{current_block}>"

            # ------------------------------------------------------------------
            # 9. POST-STREAM PROCESSING
            # ------------------------------------------------------------------
            if decision_buffer:
                try:
                    self._decision_payload = json.loads(decision_buffer.strip())
                    logger.info("Decision payload validated")
                except Exception as e:
                    logger.error(
                        "Failed to parse decision payload: %s", type(e).__name__
                    )

            yield json.dumps(
                {"type": "status", "status": "processing", "run_id": run_id}
            )

            tool_calls_batch = []
            recovered_wire = wire_capture is not None and wire_capture.recovered
            if recovered_wire:
                # Never merge speculative legacy text from the failed provider turn.
                tool_calls_batch = self.normalize_structured_function_calls(
                    wire_capture.calls
                )
                if len(tool_calls_batch) != 1:
                    raise ValueError("Recovered GPT-OSS call did not normalize")
                self.set_function_call_state(tool_calls_batch)
                self.set_tool_response_state(True)
                for call in tool_calls_batch:
                    yield json.dumps(
                        {
                            "type": "tool_call",
                            "run_id": run_id,
                            "content": {
                                **call,
                                "arguments": json.dumps(call["arguments"]),
                            },
                        }
                    )
            elif structured_tool_calls and wire_capture is None:
                tool_calls_batch = self.set_structured_function_calls(
                    structured_tool_calls
                )

            if self.NATIVE_STREAM_ONLY and len(tool_calls_batch) != len(
                structured_tool_calls
            ):
                raise ValueError("Native tool routing lost a validated call")

            if (
                not self.NATIVE_STREAM_ONLY
                and not recovered_wire
                and (not tool_calls_batch or wire_capture is not None)
            ):
                # GPT-OSS specific: sanitize malformed <fc> tags
                if "<fc>" in accumulated:
                    try:
                        fc_pattern = r"<fc>(.*?)</fc>"
                        matches = re.findall(fc_pattern, accumulated, re.DOTALL)
                        for original_content in matches:
                            try:
                                json.loads(original_content)
                                continue
                            except json.JSONDecodeError:
                                pass

                            fix_match = re.match(
                                r"^\s*([a-zA-Z0-9_]+)\s*(\{.*)",
                                original_content,
                                re.DOTALL,
                            )
                            if fix_match:
                                func_name, func_args = fix_match.group(
                                    1
                                ), fix_match.group(2)
                                try:
                                    parsed_args, _ = json.JSONDecoder().raw_decode(
                                        func_args
                                    )
                                    valid_payload = json.dumps(
                                        {"name": func_name, "arguments": parsed_args}
                                    )
                                    accumulated = accumulated.replace(
                                        f"<fc>{original_content}</fc>",
                                        f"<fc>{valid_payload}</fc>",
                                    )
                                except Exception:
                                    pass
                    except Exception as e:
                        logger.error(
                            "Error during tool call sanitization: %s", type(e).__name__
                        )

                legacy_calls = self.parse_and_set_function_calls(
                    accumulated, assistant_reply
                )
                if wire_capture is None:
                    tool_calls_batch = legacy_calls
                else:
                    from src.api.entities_api.clients.gpt_oss_wire import (
                        merge_mirrored_calls,
                    )

                    wire_calls = self.normalize_structured_function_calls(
                        wire_capture.calls
                    )
                    normalized_calls = self.normalize_structured_function_calls(
                        structured_tool_calls
                    )
                    tool_calls_batch = merge_mirrored_calls(
                        merge_mirrored_calls(wire_calls, normalized_calls), legacy_calls
                    )
                    self.set_function_call_state(tool_calls_batch)
                    self.set_tool_response_state(bool(tool_calls_batch))
                    logger.info(
                        "OSS_RESEARCH_PARSE run=%s wire=%d normalized=%d legacy=%d dispatched=%d",
                        run_id,
                        len(wire_calls),
                        len(normalized_calls),
                        len(legacy_calls),
                        len(tool_calls_batch),
                    )
                    # Existing normalized events were already streamed. Publish
                    # only newly recovered calls, retaining provider call IDs.
                    recovered = merge_mirrored_calls(normalized_calls, wire_calls)[
                        len(normalized_calls) :
                    ]
                    for call in recovered:
                        yield json.dumps(
                            {
                                "type": "tool_call",
                                "run_id": run_id,
                                "content": {
                                    **call,
                                    "arguments": json.dumps(call["arguments"]),
                                },
                            }
                        )
            message_to_save = assistant_reply
            final_status = StatusEnum.completed.value
            turn = self._judge_turn(run_id, assistant_reply, tool_calls_batch)

            if tool_calls_batch:
                self._tool_queue = tool_calls_batch
                final_status = StatusEnum.pending_action.value

                tool_calls_structure = []
                for tool in tool_calls_batch:
                    tool_id = tool.get("id") or f"call_{uuid.uuid4().hex[:8]}"
                    tool_calls_structure.append(
                        {
                            "id": tool_id,
                            "type": "function",
                            "function": {
                                "name": tool.get("name"),
                                "arguments": (
                                    json.dumps(tool.get("arguments", {}))
                                    if isinstance(tool.get("arguments"), dict)
                                    else tool.get("arguments")
                                ),
                            },
                        }
                    )

                message_to_save = json.dumps(tool_calls_structure)

                logger.info(
                    f"\n🚀[L3 AGENT MANIFEST] Turn 1 Batch of {len(tool_calls_structure)}"
                )

            defer_research_final = bool(
                getattr(self, "_research_output_role", None) and not tool_calls_batch
            )
            if defer_web_content and stop_event.is_set():
                raise asyncio.CancelledError()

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
                # Emit the same answer that was persisted, once. Tool-bearing
                # turns persist only their manifest and never publish their
                # speculative prose. A failed save must not release content.
                if defer_web_content and assistant_reply:
                    yield json.dumps(
                        {
                            "type": "content",
                            "content": assistant_reply,
                            "run_id": run_id,
                        }
                    )
                yield json.dumps(
                    {"type": "status", "status": "complete", "run_id": run_id}
                )

        except Exception as exc:
            logger.error("Stream failed: %s", type(exc).__name__)
            # OrchestratorCore owns run failure lifecycle.
            raise

        finally:
            stop_event.set()

    def stream_sync(
        self,
        thread_id: str,
        message_id: str | None,
        run_id: str,
        assistant_id: str,
        model: Any,
        *,
        force_refresh: bool = False,
        stream_reasoning: bool = False,
        api_key: str | None = None,
        **kwargs,
    ) -> Generator[str, None, None]:
        """
        Synchronous wrapper around the async stream() method.

        Supports two calling contexts:

          A) No running event loop (standard sync caller, CLI, Celery worker, test):
             Creates a dedicated event loop, drives the async generator to completion,
             then tears it down cleanly. Zero thread overhead.

          B) Running event loop already exists (sync function called from within a
             thread that shares a loop with async code):
             Spins up a fresh event loop in a background thread and uses a Queue to
             ferry yielded values back to the calling thread, keeping the two loops
             fully isolated.

        Yields the same JSON-serialised strings as stream().
        """
        kwargs.update(
            force_refresh=force_refresh,
            stream_reasoning=stream_reasoning,
            api_key=api_key,
        )

        # ------------------------------------------------------------------
        # Path A — no running loop in this thread
        # ------------------------------------------------------------------
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if running_loop is None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                agen = self.stream(
                    thread_id, message_id, run_id, assistant_id, model, **kwargs
                )
                while True:
                    try:
                        yield loop.run_until_complete(agen.__anext__())
                    except StopAsyncIteration:
                        break
            finally:
                try:
                    loop.run_until_complete(loop.shutdown_asyncgens())
                except Exception:
                    pass
                loop.close()
                asyncio.set_event_loop(None)
            return

        # ------------------------------------------------------------------
        # Path B — a loop is already running; isolate in a background thread
        # ------------------------------------------------------------------
        _SENTINEL = object()
        queue_ref: list = []

        def _run_in_thread() -> None:
            """Owns its own loop; pushes items onto a thread-safe queue."""
            new_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(new_loop)
            q: _queue_mod.Queue = _queue_mod.Queue()
            queue_ref.append(q)

            async def _drain() -> None:
                agen = self.stream(
                    thread_id, message_id, run_id, assistant_id, model, **kwargs
                )
                try:
                    async for item in agen:
                        q.put(item)
                finally:
                    q.put(_SENTINEL)

            try:
                new_loop.run_until_complete(_drain())
            finally:
                try:
                    new_loop.run_until_complete(new_loop.shutdown_asyncgens())
                except Exception:
                    pass
                new_loop.close()

        t = threading.Thread(target=_run_in_thread, daemon=True)
        t.start()

        while not queue_ref:
            time.sleep(0.001)

        q = queue_ref[0]
        while True:
            item = q.get()
            if item is _SENTINEL:
                break
            yield item

        t.join()
