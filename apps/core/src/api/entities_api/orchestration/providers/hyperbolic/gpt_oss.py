from __future__ import annotations

import json
import os
import uuid

import requests
from dotenv import load_dotenv
from projectdavid_common.utilities.logging_service import LoggingUtility
from projectdavid_common.validation import StatusEnum

from src.api.entities_api.dependencies import get_redis
from src.api.entities_api.orchestration.engine.orchestrator_core import \
    OrchestratorCore
# --- DIRECT IMPORTS ---
from src.api.entities_api.orchestration.mixins.assistant_cache_mixin import \
    AssistantCacheMixin
from src.api.entities_api.orchestration.mixins.code_execution_mixin import \
    CodeExecutionMixin
from src.api.entities_api.orchestration.mixins.consumer_tool_handlers_mixin import \
    ConsumerToolHandlersMixin
from src.api.entities_api.orchestration.mixins.conversation_context_mixin import \
    ConversationContextMixin
from src.api.entities_api.orchestration.mixins.file_search_mixin import \
    FileSearchMixin
from src.api.entities_api.orchestration.mixins.json_utils_mixin import \
    JsonUtilsMixin
from src.api.entities_api.orchestration.mixins.platform_tool_handlers_mixin import \
    PlatformToolHandlersMixin
from src.api.entities_api.orchestration.mixins.shell_execution_mixin import \
    ShellExecutionMixin
from src.api.entities_api.orchestration.mixins.tool_routing_mixin import \
    ToolRoutingMixin
from src.api.entities_api.orchestration.streaming.hyperbolic import \
    HyperbolicDeltaNormalizer

load_dotenv()
LOG = LoggingUtility()


class _ProviderMixins(
    AssistantCacheMixin,
    JsonUtilsMixin,
    ConversationContextMixin,
    ToolRoutingMixin,
    PlatformToolHandlersMixin,
    ConsumerToolHandlersMixin,
    CodeExecutionMixin,
    ShellExecutionMixin,
    FileSearchMixin,
):
    """Flat bundle for Hyperbolic GPT-OSS Provider."""


class HyperbolicGptOss(_ProviderMixins, OrchestratorCore):
    """
    Specialized Provider for openai/gpt-oss-120b.
    """

    def __init__(
        self,
        *,
        assistant_id: str | None = None,
        thread_id: str | None = None,
        redis=None,
        base_url: str | None = None,
        api_key: str | None = None,
        assistant_cache: dict | None = None,
        **extra,
    ) -> None:
        self._assistant_cache: dict = (
            assistant_cache or extra.get("assistant_cache") or {}
        )
        self.redis = redis or get_redis()
        self.assistant_id = assistant_id
        self.thread_id = thread_id
        self.base_url = base_url or os.getenv("BASE_URL")
        self.api_key = api_key

        # Model Specs
        self.model_name = extra.get("model_name", "openai/gpt-oss-120b")
        self.max_context_window = extra.get("max_context_window", 131072)
        self.threshold_percentage = extra.get("threshold_percentage", 0.8)

        # State for Dialogue Binding
        self._current_tool_call_id: str | None = None

        self.setup_services()

        # Runtime Safety
        if not hasattr(self, "get_function_call_state"):
            LOG.error("CRITICAL: ToolRoutingMixin failed to load. Monkey-patching.")
            self.get_function_call_state = lambda: None
            self.set_function_call_state = lambda x: None
            self.set_tool_response_state = lambda x: None

        LOG.debug("Hyperbolic-GptOss provider ready (assistant=%s)", assistant_id)

    # ------------------------------------------------------------------
    # 🔒 NORMALIZATION FIX
    # ------------------------------------------------------------------
    def _normalize_native_tool_payload(self, accumulated: str | None) -> str | None:
        if not accumulated:
            return None
        try:
            payload = json.loads(accumulated)
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None

        name = payload.get("name")
        args = payload.get("arguments")
        if not name or args is None:
            return None

        if isinstance(args, str):
            try:
                parsed = json.loads(args)
                if (
                    isinstance(parsed, dict)
                    and "name" in parsed
                    and "arguments" in parsed
                ):
                    args = parsed["arguments"]
                else:
                    args = parsed
            except Exception:
                pass

        if not isinstance(args, dict):
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except:
                    pass
            if not isinstance(args, dict):
                return None

        canonical = {"name": name, "arguments": args}
        return json.dumps(canonical)

    @property
    def assistant_cache(self) -> dict:
        return self._assistant_cache

    @assistant_cache.setter
    def assistant_cache(self, value: dict) -> None:
        self._assistant_cache = value

    def get_assistant_cache(self) -> dict:
        return self._assistant_cache


    from typing import Generator, Optional, Any

    def stream(
            self,
            thread_id: str,
            message_id: Optional[str],
            run_id: str,
            assistant_id: str,
            model: Any,
            *,
            force_refresh: bool = False,
            stream_reasoning: bool = True,
            api_key: Optional[str] = None,
            **kwargs,
    ) -> Generator[str, None, None]:
        redis = get_redis()
        stream_key = f"stream:{run_id}"
        stop_event = self.start_cancellation_monitor(run_id)
        self._current_tool_call_id = None

        try:
            # 1. Model & Context Setup
            if isinstance(model, str) and model.startswith("hyperbolic/"):
                model = model.replace("hyperbolic/", "")
            if mapped := self._get_model_map(model):
                model = mapped

            raw_ctx = self._set_up_context_window(
                assistant_id, thread_id, trunk=True, tools_native=True, force_refresh=force_refresh
            )
            cleaned_ctx, extracted_tools = self.prepare_native_tool_context(raw_ctx)

            # 2. Direct Requests Configuration
            url = f"{os.getenv('HYPERBOLIC_BASE_URL', 'https://api.hyperbolic.xyz/v1')}/chat/completions"
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}"
            }
            payload = {
                "messages": cleaned_ctx,
                "tools": extracted_tools,
                "model": model,
                "temperature": kwargs.get("temperature", 0.4),
                "top_p": kwargs.get("top_p", 0.9),
                "max_tokens": kwargs.get("max_tokens", 4096),  # Room for reasoning + answer
                "stream": True
            }

            yield json.dumps({"type": "status", "status": "started", "run_id": run_id})

            # State Tracking
            assistant_reply = ""
            reasoning_reply = ""
            current_tool_name: str | None = None
            current_tool_args_buffer: str = ""
            accumulated = ""
            code_mode = False
            last_yielded_type = None

            # --- HOT CODE TRACKING STATE ---
            self._code_start_index = -1
            self._code_yielded_cursor = 0

            # 3. Execution using standard requests (Synchronous stream processing)
            with requests.post(url, headers=headers, json=payload, stream=True) as response:
                if response.status_code != 200:
                    raise Exception(f"Hyperbolic API Error ({response.status_code}): {response.text}")

                # Define a simple generator to feed the normalizer from the raw request lines
                def raw_line_generator():
                    for line in response.iter_lines():
                        if line:
                            decoded = line.decode('utf-8')
                            if decoded.startswith("data: ") and decoded != "data: [DONE]":
                                yield json.loads(decoded[6:])

                # 4. Process Deltas through our new lookahead normalizer
                for chunk in HyperbolicDeltaNormalizer.iter_deltas(raw_line_generator(), run_id):
                    if stop_event.is_set():
                        break

                    ctype, ccontent = chunk["type"], chunk["content"]

                    # Handle Transition UI logic: If we move from reasoning to content, signal the UI
                    if last_yielded_type == "reasoning" and ctype == "content":
                        transition_payload = {"type": "status", "status": "thinking_complete"}
                        yield json.dumps(transition_payload)

                    last_yielded_type = ctype

                    # A. REASONING
                    if ctype == "reasoning":
                        reasoning_reply += ccontent
                        yield json.dumps(chunk)
                        self._shunt_to_redis_stream(redis, stream_key, chunk)
                        continue

                    # B. TOOL CALLING
                    elif ctype == "tool_name":
                        current_tool_name = ccontent

                    elif ctype == "tool_call":
                        current_tool_name = ccontent.get("name")
                        args = ccontent.get("arguments", "")
                        current_tool_args_buffer = json.dumps(args) if isinstance(args, dict) else str(args)

                    elif ctype == "call_arguments":
                        current_tool_args_buffer += ccontent

                        # Logic for Hot Code Execution UI
                        if current_tool_name in ("code_interpreter", "python", "execute_code", "interpreter"):
                            if not code_mode:
                                code_mode = True
                                start_payload = {"type": "hot_code", "content": "```python\n"}
                                yield json.dumps(start_payload)
                                self._shunt_to_redis_stream(redis, stream_key, start_payload)

                            (self._code_start_index, self._code_yielded_cursor,
                             hc_payload) = self.process_hot_code_buffer(
                                buffer=current_tool_args_buffer,
                                start_index=self._code_start_index,
                                cursor=self._code_yielded_cursor,
                                redis_client=redis,
                                stream_key=stream_key,
                            )
                            if hc_payload:
                                yield hc_payload

                    # C. STANDARD CONTENT
                    elif ctype == "content":
                        assistant_reply += ccontent

                        # Detect if the model is writing code inside standard content
                        parse_ci = getattr(self, "parse_code_interpreter_partial", None)
                        if not code_mode and parse_ci:
                            if parse_ci(assistant_reply):
                                code_mode = True
                                start_p = {"type": "hot_code", "content": "```python\n"}
                                yield json.dumps(start_p)
                                self._shunt_to_redis_stream(redis, stream_key, start_p)

                        if code_mode:
                            if "```" in ccontent and "python" not in ccontent:
                                code_mode = False
                            hc_payload = {"type": "hot_code", "content": ccontent}
                            yield json.dumps(hc_payload)
                            self._shunt_to_redis_stream(redis, stream_key, hc_payload)
                            continue

                        yield json.dumps(chunk)
                        self._shunt_to_redis_stream(redis, stream_key, chunk)

        except Exception as exc:
            err = {"type": "error", "content": f"GPT-OSS stream error: {exc}"}
            yield json.dumps(err)
            self._shunt_to_redis_stream(redis, stream_key, err)
        finally:
            if current_tool_name:
                accumulated = json.dumps({"name": current_tool_name, "arguments": current_tool_args_buffer})
            stop_event.set()

        yield json.dumps({"type": "status", "status": "complete", "run_id": run_id})

        # --- PERSISTENCE ---
        # Finalize by saving to DB (This part remains unchanged but now receives "cleaned" replies)
        normalized_fc_str = self._normalize_native_tool_payload(accumulated)
        has_fc = self.parse_and_set_function_calls(normalized_fc_str if normalized_fc_str else accumulated,
                                                   assistant_reply)

        message_to_save = assistant_reply
        if has_fc:
            try:
                payload_dict = json.loads(normalized_fc_str)
                call_id = f"call_{uuid.uuid4().hex[:8]}"
                self._current_tool_call_id = call_id

                tool_calls_structure = [{
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": payload_dict.get("name"),
                        "arguments": str(payload_dict.get("arguments", {}))
                    }
                }]
                message_to_save = json.dumps(tool_calls_structure)
            except:
                message_to_save = normalized_fc_str

        if message_to_save:
            self.finalize_conversation(message_to_save, thread_id, assistant_id, run_id)

        # Update run status based on tool availability
        status = StatusEnum.pending_action.value if has_fc else StatusEnum.completed.value
        self.project_david_client.runs.update_run_status(run_id, status)



    def process_conversation(
        self,
        thread_id: str,
        message_id: Optional[str],
        run_id: str,
        assistant_id: str,
        model: Any,
        api_key: Optional[str] = None,
        **kwargs,
    ):

        yield from self.stream(
            thread_id,
            message_id,
            run_id,
            assistant_id,
            model,
            api_key=api_key,
            **kwargs,
        )

        has_tools = False
        if hasattr(self, "get_function_call_state"):
            has_tools = self.get_function_call_state()

        if has_tools:
            # Retrieve the ID generated inside stream()
            tool_call_id = getattr(self, "_current_tool_call_id", None)

            # --------------------------------------------------------------
            #  Tool calls dealt with here
            #  - Yields any interleaving chunks from function call handler
            # -----------------------------------------------------------

            yield from self.process_function_calls(
                thread_id,
                run_id,
                assistant_id,
                tool_call_id=tool_call_id,  # Pass it down
                model=model,
                api_key=api_key,
            )

            if hasattr(self, "set_tool_response_state"):
                self.set_tool_response_state(False)
            if hasattr(self, "set_function_call_state"):
                self.set_function_call_state(None)

            # Reset ID
            self._current_tool_call_id = None

            self._force_refresh = True

            # -----------------------------------
            # Turn 2 after a tool is triggered
            # - Force the redis cache to refresh
            # ------------------------------------
            yield from self.stream(
                thread_id,
                None,
                run_id,
                assistant_id,
                model,
                force_refresh=True,
                api_key=api_key,
                **kwargs,
            )
