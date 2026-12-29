from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from contextlib import aclosing, asynccontextmanager
from typing import Any, AsyncGenerator, Callable, Dict, Optional

import httpx
from anyio import CancelScope
from projectdavid import ContentEvent, ReasoningEvent
from projectdavid.events import ScratchpadEvent, WebStatusEvent
from projectdavid_common.validation import StatusEnum

from src.api.entities_api.clients.inference_accounting_context import (
    managed_research_scope_matches,
)
from src.api.entities_api.services.native_execution_service import (
    NativeExecutionService,
)
from src.api.entities_api.utilities.assistant_manager import AssistantManager
from src.api.entities_api.utilities.safe_errors import SafeError

logger = logging.getLogger(__name__)


class DelegationAbort(SafeError):
    """A delegation that cannot start.

    Its words are authored for the caller and may be shown to it. The text of any other
    exception is not (INV-ARC-03): the handler of a failed delegation passes on the
    ``public_message`` of this class only.
    """


class _RegisteredProviderInferenceClient:
    """Per-child adapter to authenticated Core SSE (registered BYOK or managed)."""

    def __init__(
        self,
        *,
        base_url: str,
        core_api_key: str,
        provider_key_id: str | None = None,
        managed_model: str | None = None,
    ):
        if managed_model is not None:
            if provider_key_id is not None or not managed_model.startswith("bedrock/"):
                raise RuntimeError("Invalid managed delegation credential contract")
        elif not provider_key_id:
            raise RuntimeError(
                "Registered delegation requires a provider key reference"
            )
        self.base_url = base_url
        self.core_api_key = core_api_key
        self.provider_key_id = provider_key_id
        self.managed_model = managed_model

    async def stream_inference_response(
        self,
        *,
        model: str,
        thread_id: str,
        message_id: str,
        run_id: str,
        assistant_id: str,
        api_key: str | None = None,
        timeout: float = 600.0,
        **kwargs,
    ) -> AsyncGenerator[dict, None]:
        if api_key is not None:
            raise RuntimeError("Registered inference cannot accept a plaintext key")
        if self.managed_model is not None and model != self.managed_model:
            raise RuntimeError("Managed delegated model does not match parent")
        payload = {
            "model": model,
            "thread_id": thread_id,
            "message_id": message_id,
            "run_id": run_id,
            "assistant_id": assistant_id,
            "stream": True,
        }
        if self.provider_key_id is not None:
            payload["provider_key_id"] = self.provider_key_id
        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=10.0),
            headers={"X-API-Key": self.core_api_key},
        ) as client:
            async with client.stream(
                "POST", "/v1/completions", json=payload
            ) as response:
                response.raise_for_status()
                finished = False
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        finished = True
                        break
                    try:
                        chunk = json.loads(data)
                    except ValueError as exc:
                        raise RuntimeError(
                            "Invalid delegated inference stream frame"
                        ) from exc
                    if not isinstance(chunk, dict):
                        raise RuntimeError("Invalid delegated inference stream chunk")
                    if chunk.get("type") == "error":
                        raise RuntimeError("Delegated inference stream failed")
                    yield chunk
                if not finished:
                    raise RuntimeError(
                        "Delegated inference stream ended without completion"
                    )


_TERMINAL_RUN_STATES = {"completed", "failed", "cancelled", "expired"}

# What a model is told when it calls the engineer delegation, which the platform no longer has.
ENGINEER_DELEGATION_UNAVAILABLE = (
    "Error: the tool 'delegate_engineer_task' is not available on this platform. "
    "Do not call it again; continue without it."
)
_WORKER_RUN_TIMEOUT = 1200
_WORKER_POLL_INTERVAL = 2.0


#: The result of a delegation that was stopped before its worker finished.
TEXT_DELEGATION_STOPPED = (
    "The delegated research was stopped before it finished, so it has no result."
)


class DelegationMixin:
    """
    Ephemeral worker lifecycle management for multi-agent delegation flows.
    Handles research delegation and engineer delegation via spawned ephemeral
    assistants running on isolated threads and runs.

    Owns:
        __init__()                         cooperative, calls super().__init__().
                                            Only mixin in the stack with __init__
                                            participation. Initialises delegation
                                            state attributes.
        _stream_sync_generator()           bridges a blocking sync generator into
                                            an async generator via a daemon thread
                                            and asyncio.Queue
        _wait_for_run_completion()         async poller with configurable timeout
        _ephemeral_clean_up()              deletes ephemeral assistant and
                                            optionally the ephemeral thread
        _capture_tool_outputs()            async context manager that intercepts
                                            submit_tool_output calls into a dict
        create_ephemeral_worker_assistant()
        create_ephemeral_junior_engineer()
        create_ephemeral_thread()
        create_ephemeral_message()
        create_ephemeral_run()             factory helpers, all require
                                            self._run_user_id to be set first
        _fetch_worker_final_report()       fallback message retrieval, retained
                                            for other components
        handle_delegate_research_task()    async generator, full research
                                            delegation lifecycle
        handle_delegate_engineer_task()    async generator; the Network Engineer feature
                                            was backed out, so it answers in fixed words

    Requires on self:
        self._native_exec                  NativeExecMixin
        self._run_user_id                  set in QwenBaseWorker.stream() before
                                            delegation is triggered
        self.submit_tool_output()          ConsumerToolHandlersMixin
        self.project_david_client          ServiceRegistryMixin, used for
                                            synchronous_inference_stream
        self._assistant_manager            lazy property, self-initialising
                                            via AssistantManager()

    Instance state (set in __init__):
        self._delete_ephemeral_thread      bool, controls thread cleanup
        self._research_worker_thread       ephemeral thread id for research flow
        self._run_user_id                  owner resolved from run at stream time

    Contract:
        DelegationMixin is the only mixin in _ProviderMixins that calls
        super().__init__(). All other mixins are stateless at construction.
        Do not add __init__ to other mixins without updating the _ProviderMixins
        and OrchestratorCore contract comments.
        All factory methods guard on self._run_user_id via getattr and raise
        RuntimeError explicitly  this is the correct pattern for cross-mixin
        state access and should be followed in any new factory methods added here.
        Credential handoff is request-scoped. No plaintext credential is
        persisted in parent Run metadata or serialized into tool events.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._delete_ephemeral_thread = False
        self._research_worker_thread = None
        self._scratch_pad_thread = None
        self._run_user_id = None
        self._batfish_owner_user_id = None
        self._native_exec_svc: Optional[NativeExecutionService] = None

    @property
    def _assistant_manager(self) -> AssistantManager:
        if getattr(self, "_assistant_manager_svc", None) is None:
            self._assistant_manager_svc = AssistantManager()
        return self._assistant_manager_svc

    # ------------------------------------------------------------------
    # EMISSION HELPER
    # ------------------------------------------------------------------

    def _research_status(self, activity: str, state: str, run_id: str) -> str:
        return json.dumps(
            {
                "type": "research_status",
                "activity": activity,
                "state": state,
                "tool": "delegate_research_task",
                "run_id": run_id,
            }
        )

    # ------------------------------------------------------------------
    # HELPER: Bridges blocking generators to async loop
    # ------------------------------------------------------------------

    async def _stream_sync_generator(
        self, generator_func: Callable, *args, **kwargs
    ) -> AsyncGenerator[Any, None]:
        queue = asyncio.Queue()
        loop = asyncio.get_running_loop()
        stopped = threading.Event()

        def deliver(item):
            if not stopped.is_set():
                queue.put_nowait(item)

        def publish(item):
            if not stopped.is_set():
                try:
                    loop.call_soon_threadsafe(deliver, item)
                except RuntimeError:
                    stopped.set()  # consumer event loop already closed

        def producer():
            generator = None
            try:
                generator = iter(generator_func(*args, **kwargs))
                while not stopped.is_set():
                    try:
                        item = next(generator)
                    except StopIteration:
                        break
                    publish(item)
            except Exception as exc:
                if not stopped.is_set():
                    logger.error("[THREAD-ERR] %s", exc)
                    publish(exc)
            finally:
                # Close on the owning thread, never while next() is executing.
                close = getattr(generator, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:
                        logger.exception("[DELEGATE] Worker iterator cleanup failed")
                publish(None)

        threading.Thread(target=producer, daemon=True).start()
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            stopped.set()

    # ------------------------------------------------------------------
    # HELPER: Poll run status until terminal (Retained for other tasks)
    # ------------------------------------------------------------------

    async def _wait_for_run_completion(
        self,
        run_id: str,
        thread_id: str,
        timeout: float = _WORKER_RUN_TIMEOUT,
        poll_interval: float = _WORKER_POLL_INTERVAL,
    ) -> str:
        logger.info(
            " [DELEGATE] Waiting for worker run %s to complete (timeout=%ss)...",
            run_id,
            timeout,
        )
        elapsed = 0.0
        while elapsed < timeout:
            try:
                run = await self._native_exec.retrieve_run(run_id)
                status_value = (
                    run.status.value
                    if hasattr(run.status, "value")
                    else str(run.status)
                )
                logger.critical(
                    " [DELEGATE_POLL] run_id=%s status=%s elapsed=%.1fs ",
                    run_id,
                    status_value,
                    elapsed,
                )
                if status_value in _TERMINAL_RUN_STATES:
                    logger.critical(
                        " [DELEGATE_POLL] run_id=%s reached terminal state=%s ",
                        run_id,
                        status_value,
                    )
                    return status_value
            except Exception as e:
                logger.warning("[DELEGATE_POLL] Error polling run %s: %s", run_id, e)
            await asyncio.sleep(poll_interval)
            elapsed += poll_interval
        logger.error("[DELEGATE_POLL] run_id=%s timed out after %ss.", run_id, timeout)
        raise asyncio.TimeoutError(
            f"Worker run {run_id} did not complete within {timeout}s"
        )

    # ------------------------------------------------------------------
    # HELPER: Lifecycle cleanup
    # ------------------------------------------------------------------
    async def _ephemeral_clean_up(
        self, assistant_id: str, thread_id: Optional[str], delete_thread: bool = False
    ):
        logger.info(f"[CLEANUP] Assistant: {assistant_id} | Thread: {thread_id}")

        user_id = getattr(self, "_batfish_owner_user_id", None)

        if delete_thread and thread_id:
            try:
                if not user_id:
                    logger.warning(
                        " [CLEANUP] Cannot delete thread %s  user_id not resolved.",
                        thread_id,
                    )
                else:
                    await self._native_exec.delete_thread(thread_id, user_id=user_id)
            except Exception as e:
                logger.warning(f"[CLEANUP] Thread delete failed: {e}")

        if user_id and assistant_id:
            try:
                await self._assistant_manager.delete_assistant(
                    assistant_id=assistant_id, user_id=user_id, permanent=True
                )
            except Exception as e:
                logger.warning(f" [CLEANUP] Assistant delete failed: {e}")

    @asynccontextmanager
    async def _capture_tool_outputs(self, capture_dict: Dict[str, str]):
        original = self.submit_tool_output

        async def intercept(
            thread_id,
            assistant_id,
            tool_call_id,
            content,
            action=None,
            is_error=False,
            **kwargs,
        ):
            capture_dict[tool_call_id] = str(content)
            await original(
                thread_id,
                assistant_id,
                tool_call_id,
                content,
                action,
                is_error,
                **kwargs,
            )

        self.submit_tool_output = intercept
        try:
            yield
        finally:
            self.submit_tool_output = original

    # ------------------------------------------------------------------
    # EPHEMERAL FACTORIES
    # ------------------------------------------------------------------
    async def create_ephemeral_worker_assistant(self):
        user_id = getattr(self, "_batfish_owner_user_id", None)
        if not user_id:
            raise RuntimeError(
                "create_ephemeral_worker_assistant: _batfish_owner_user_id has not been "
                "resolved yet  ensure it is set before calling this method."
            )
        return await self._assistant_manager.create_ephemeral_worker_assistant(
            user_id=user_id
        )

    async def create_ephemeral_junior_engineer(self):
        user_id = getattr(self, "_batfish_owner_user_id", None)
        if not user_id:
            raise RuntimeError(
                "create_ephemeral_junior_engineer: _batfish_owner_user_id has not been "
                "resolved yet  ensure it is set before calling this method."
            )
        return await self._assistant_manager.create_ephemeral_junior_engineer(
            user_id=user_id
        )

    async def create_ephemeral_thread(self):
        user_id = getattr(self, "_batfish_owner_user_id", None)
        if not user_id:
            raise RuntimeError(
                "create_ephemeral_thread: _batfish_owner_user_id has not been "
                "resolved yet  ensure it is set before calling this method."
            )
        return await self._native_exec.create_thread(user_id=user_id)

    async def create_ephemeral_message(self, thread_id, content, assistant_id):
        return await self._native_exec.create_message(
            thread_id=thread_id,
            assistant_id=assistant_id,
            content=content,
        )

    async def create_ephemeral_run(
        self,
        assistant_id,
        thread_id,
        meta_data: Dict | None = None,
        model: Optional[str] = None,
        *,
        trusted_metadata: bool = False,
    ):
        user_id = getattr(self, "_batfish_owner_user_id", None)
        if not user_id:
            raise RuntimeError(
                "create_ephemeral_run: _batfish_owner_user_id has not been "
                "resolved yet  ensure it is set before calling this method."
            )
        # A cap that the caller set on this Run bounds its workers' calls too (INV-RUN-14).
        cap = (getattr(self, "_run_settings", None) or {}).get("max_completion_tokens")
        return await self._native_exec.create_run(
            assistant_id=assistant_id,
            thread_id=thread_id,
            user_id=user_id,
            meta_data=meta_data,
            model=model,
            trusted_metadata=trusted_metadata,
            **({"max_completion_tokens": cap} if cap else {}),
        )

    async def _fetch_worker_final_report(
        self,
        thread_id: str,
        max_attempts: int = 5,
        retry_delay: float = 3.0,
    ) -> str | None:
        """
        Retained as a fallback helper for other components if needed.
        Delegation handler now bypasses this completely in favor of stream capture.
        """
        for attempt in range(1, max_attempts + 1):
            try:
                messages = await self._native_exec.get_formatted_messages(thread_id)
                if not messages:
                    continue

                for idx, msg in enumerate(reversed(messages)):
                    role = msg.get("role")
                    content = msg.get("content")
                    tool_calls = msg.get("tool_calls")

                    if role != "assistant" or tool_calls:
                        continue
                    if not isinstance(content, str) or not content.strip():
                        continue

                    stripped = content.strip()
                    if stripped.startswith("[") and stripped.endswith("]"):
                        continue

                    return stripped
            except Exception as e:
                logger.exception(" [WORKER_FETCH] Error: %s", e)
            if attempt < max_attempts:
                await asyncio.sleep(retry_delay)

        return None

    # ------------------------------------------------------------------
    # HANDLER 1: Research Delegation
    # ------------------------------------------------------------------
    async def handle_delegate_engineer_task(
        self,
        thread_id,
        run_id,
        assistant_id,
        arguments_dict,
        tool_call_id,
        decision,
    ) -> AsyncGenerator[str, None]:
        """Answer a call to the removed engineer delegation in fixed words (INV-AUT-22).

        The Network Engineer feature was backed out of the platform in February 2026, but the
        dispatcher still routes the name and an Assistant that declares it still reaches this
        point. The call is recorded as a failed Action and the model is told, so the Run goes on
        instead of the dispatcher raising on a handler that does not exist.
        """
        await self._native_exec.submit_failed_tool_execution(
            tool_name="delegate_engineer_task",
            run_id=run_id,
            thread_id=thread_id,
            assistant_id=assistant_id,
            tool_call_id=tool_call_id,
            error_message=ENGINEER_DELEGATION_UNAVAILABLE,
            function_args=arguments_dict,
            decision=decision,
        )
        return
        yield  # an async generator, like the other handlers

    async def handle_delegate_research_task(
        self,
        thread_id,
        run_id,
        assistant_id,
        arguments_dict,
        tool_call_id,
        decision,
        *,
        inference_api_key: Optional[str] = None,
        provider_key_id: Optional[str] = None,
        project_david_api_key: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:

        self._scratch_pad_thread = thread_id
        logger.info(f"[DELEGATE] STARTING. Run: {run_id}")

        if isinstance(arguments_dict, str):
            try:
                args = json.loads(arguments_dict)
            except Exception:
                args = {"task": arguments_dict}
        else:
            args = arguments_dict

        yield self._research_status(
            "Initializing delegation worker...", "in_progress", run_id
        )

        action = None
        try:
            action = await self._native_exec.create_action(
                tool_name="delegate_research_task",
                run_id=run_id,
                tool_call_id=tool_call_id,
                function_args=arguments_dict,
                decision=decision,
            )
        except Exception as e:
            logger.error(f"[DELEGATE] Action creation failed: {e}")

        ephemeral_worker = None
        ephemeral_thread = None
        execution_had_error = False
        worker_failure_reason = None
        ephemeral_run = None
        delegation_succeeded = False

        try:
            if action is None:
                raise DelegationAbort(
                    "DELEGATE ABORT: No durable parent Action was created."
                )

            # All child requests authenticate as the original Project David caller.
            if not project_david_api_key:
                raise DelegationAbort(
                    "DELEGATE ABORT: Project David API key was not supplied to delegation."
                )

            origin_user_id = getattr(self, "_batfish_owner_user_id", None)

            if not origin_user_id:
                run_obj = await self._native_exec.retrieve_run(run_id)
                origin_user_id = run_obj.user_id
                self._batfish_owner_user_id = origin_user_id

            logger.info(
                "RESEARCH_DELEGATE  origin_user_id=%s | scratch_pad_thread=%s",
                origin_user_id,
                self._scratch_pad_thread,
            )

            # The delegated model can differ from the temporary Assistant
            # default. Resolve it before creating the child Run so the persisted
            # Run model and the SDK stream model always agree.
            parent_run = await self._native_exec.retrieve_run(run_id)
            parent_metadata = parent_run.meta_data or {}
            root_run_id = parent_metadata.get("root_run_id") or run_id
            inference_model = parent_metadata.get("delegated_model")
            if not isinstance(inference_model, str) or not inference_model.strip():
                raise DelegationAbort(
                    f"DELEGATE ABORT: No delegated model found in run {run_id} meta_data."
                )
            inference_model = inference_model.strip()
            managed_child = str(parent_run.model).startswith("bedrock/")
            if managed_child:
                # Never turn managed inference into BYOK or forward deployment
                # secrets. The child uses the same authenticated Core endpoint,
                # which independently validates ownership, routing and billing.
                if (
                    provider_key_id is not None
                    or inference_api_key is not None
                    or parent_run.id != run_id
                    or parent_run.thread_id != thread_id
                    or not parent_run.user_id
                    or origin_user_id != parent_run.user_id
                    or inference_model != parent_run.model
                    or not managed_research_scope_matches(
                        model=inference_model,
                        run_id=run_id,
                        thread_id=thread_id,
                        assistant_id=parent_run.assistant_id,
                        owner_user_id=parent_run.user_id,
                    )
                ):
                    raise DelegationAbort(
                        "DELEGATE ABORT: Managed parent inference authorization unavailable."
                    )
            elif inference_model.startswith("bedrock/"):
                raise DelegationAbort(
                    "DELEGATE ABORT: BYOK cannot delegate to managed inference."
                )
            elif not provider_key_id and not inference_api_key:
                raise DelegationAbort(
                    "DELEGATE ABORT: No credential was supplied to delegation."
                )
            if provider_key_id:
                # A single registered key cannot authorize a different provider.
                # The child endpoint also revalidates key ownership and provider.
                parent_provider = str(parent_run.model).strip().lower().split("/", 1)[0]
                child_provider = inference_model.lower().split("/", 1)[0]
                if parent_provider != child_provider:
                    raise DelegationAbort(
                        "DELEGATE ABORT: Delegated model requires a credential "
                        "registered for its own provider."
                    )

            ephemeral_worker = await self.create_ephemeral_worker_assistant()
            ephemeral_thread = await self.create_ephemeral_thread()
            self._research_worker_thread = ephemeral_thread

            logger.critical(
                " [WORKER_CREATED] id=%s name=%s deep_research=%s "
                "web_access=%s meta_data=%s ",
                ephemeral_worker.id,
                getattr(ephemeral_worker, "name", "?"),
                getattr(ephemeral_worker, "deep_research", "?"),
                getattr(ephemeral_worker, "web_access", "?"),
                getattr(ephemeral_worker, "meta_data", "?"),
            )

            prompt = f"TASK: {args.get('task')}\n" f"REQ: {args.get('requirements')}"

            msg = await self.create_ephemeral_message(
                ephemeral_thread.id, prompt, ephemeral_worker.id
            )

            ephemeral_run = await self.create_ephemeral_run(
                ephemeral_worker.id,
                ephemeral_thread.id,
                meta_data={
                    "batfish_owner_user_id": origin_user_id,
                    "scratch_pad_thread": self._scratch_pad_thread,
                    "root_run_id": root_run_id,
                    "parent_run_id": run_id,
                    "parent_action_id": action.id,
                },
                model=inference_model,
                trusted_metadata=True,
            )

            # Persist lineage before starting the worker stream.
            await self._native_exec.link_research_delegation(
                parent_run_id=run_id,
                child_run_id=ephemeral_run.id,
                parent_action_id=action.id,
                worker_assistant_id=ephemeral_worker.id,
                worker_model=inference_model,
            )

            await self._native_exec.update_action_status(action.id, "processing")

            yield self._research_status(
                "Worker active. Streaming...", "in_progress", run_id
            )

            user_project_david_client = self._create_project_david_client(
                api_key=project_david_api_key,
                base_url=os.getenv("ASSISTANTS_BASE_URL"),
            )

            sync_stream = user_project_david_client.synchronous_inference_stream
            sync_stream.setup(
                thread_id=ephemeral_thread.id,
                assistant_id=ephemeral_worker.id,
                message_id=msg.id,
                run_id=ephemeral_run.id,
                api_key=None if provider_key_id or managed_child else inference_api_key,
            )
            if provider_key_id or managed_child:
                # Preserve SDK stream_events semantics (tool validation, retries,
                # typed events) while replacing only its per-request HTTP transport.
                sync_stream.inference_client = _RegisteredProviderInferenceClient(
                    base_url=user_project_david_client.base_url,
                    core_api_key=project_david_api_key,
                    provider_key_id=provider_key_id,
                    **({"managed_model": inference_model} if managed_child else {}),
                )

            logger.critical(
                " WORKER STREAM STARTING - worker=%s thread=%s run=%s model=%s",
                ephemeral_worker.id,
                ephemeral_thread.id,
                ephemeral_run.id,
                inference_model,
            )

            captured_stream_content = ""
            raw_event_count = 0
            passed_guard1 = 0
            passed_guard2 = 0

            async with aclosing(
                self._stream_sync_generator(
                    sync_stream.stream_events,
                    model=inference_model,
                )
            ) as worker_stream:
                async for event in worker_stream:
                    raw_event_count += 1
                    event_type = type(event).__name__

                    logger.debug(
                        "[WORKER EVENT] event=%s type=%s",
                        raw_event_count,
                        event_type,
                    )

                    #  INTERCEPT: ScratchpadEvent
                    if isinstance(event, ScratchpadEvent):
                        # What a worker writes down, asks and hands back names the pages that
                        # it read: these lines hold numbers in its place (INV-TOL-06).
                        logger.critical(
                            " [WORKER SCRATCHPAD EVENT] Action: %s | State: %s | Entry: %d chars",
                            event.operation,
                            event.state,
                            len(event.entry or ""),
                        )

                        payload = {
                            "type": "scratchpad_status",
                            "run_id": run_id,
                            "operation": event.operation,
                            "state": event.state,
                            "origin": "research_worker",
                        }
                        if event.tool is not None:
                            payload["tool"] = event.tool
                        if event.activity is not None:
                            payload["activity"] = event.activity
                        if event.assistant_id is not None:
                            payload["assistant_id"] = event.assistant_id
                        entry_val = event.entry or event.content or ""
                        if entry_val:
                            payload["entry"] = entry_val

                        yield json.dumps(payload)
                        continue

                    # ----------------------------------------
                    # INTERCEPT: WebStatusEvent
                    #
                    # The delegated worker runs through its own
                    # Project David SDK stream. Relay its web
                    # lifecycle events back onto the parent run
                    # so the caller's SDK can observe them.
                    # ----------------------------------------
                    if isinstance(event, WebStatusEvent):
                        payload = {
                            "type": "web_status",
                            "run_id": run_id,
                            "status": event.status,
                        }

                        if event.message is not None:
                            payload["message"] = event.message

                        if event.tool is not None:
                            payload["tool"] = event.tool

                        # Preserve nested delegation provenance; older SDK events
                        # fall back to the actual immediate child Run identity.
                        payload["origin_run_id"] = (
                            getattr(event, "origin_run_id", None) or ephemeral_run.id
                        )
                        for field in ("tool_call_id", "url", "favicon"):
                            value = getattr(event, field, None)
                            if value is not None:
                                payload[field] = value

                        yield json.dumps(payload)
                        continue

                    #  GUARD 1: Status Events
                    guard1_triggered = (
                        hasattr(event, "tool")
                        or hasattr(event, "status")
                        or getattr(event, "type", "") == "status"
                    )
                    if guard1_triggered:
                        # ---> CATCH INSTANT FAILURE AND READ DB ERROR <---
                        if getattr(event, "status", None) == "failed":
                            execution_had_error = True

                            event_message = getattr(event, "message", None)
                            if (
                                event_message
                                and str(event_message).strip().lower() != "none"
                            ):
                                worker_failure_reason = str(event_message)

                            try:
                                failed_run_obj = await self._native_exec.retrieve_run(
                                    ephemeral_run.id
                                )

                                last_err = getattr(
                                    failed_run_obj,
                                    "last_error",
                                    None,
                                )

                                if hasattr(last_err, "model_dump"):
                                    last_err = last_err.model_dump()

                                if last_err:
                                    worker_failure_reason = str(last_err)

                                logger.critical(
                                    "FATAL RUN ERROR: worker=%s reason=%s",
                                    ephemeral_worker.id,
                                    worker_failure_reason,
                                )

                            except Exception as lifecycle_exc:
                                logger.critical(
                                    "Failed retrieving worker failure state: %s",
                                    lifecycle_exc,
                                )

                            if not worker_failure_reason:
                                worker_failure_reason = (
                                    "Delegated worker inference stream failed."
                                )
                        continue
                    passed_guard1 += 1

                    #  GUARD 2: Tool Call Payload
                    guard2_triggered = getattr(event, "tool_calls", None) or getattr(
                        event, "function_call", None
                    )
                    if guard2_triggered:
                        tool_calls = getattr(event, "tool_calls", [])
                        tc_list = (
                            tool_calls if isinstance(tool_calls, list) else [tool_calls]
                        )
                        for tc in tc_list:
                            func = getattr(tc, "function", None)
                            if func:
                                name = getattr(func, "name", "unknown")
                                logger.critical(
                                    "[WORKER EXECUTES TOOL] Worker %s called: %s",
                                    ephemeral_worker.id,
                                    name,
                                )
                        continue
                    passed_guard2 += 1

                    # Typed SDK events are the authority: ReasoningEvent also has
                    # a content attribute and must never be relabelled as prose.
                    if isinstance(event, ReasoningEvent):
                        chunk_reasoning = (
                            getattr(event, "reasoning", None) or event.content
                        )
                    else:
                        chunk_reasoning = None

                    if chunk_reasoning:
                        yield json.dumps(
                            {
                                "stream_type": "delegation",
                                "chunk": {
                                    "type": "reasoning",
                                    "content": chunk_reasoning,
                                    "run_id": run_id,
                                    "origin_run_id": ephemeral_run.id,
                                },
                            }
                        )

                    if not isinstance(event, ContentEvent):
                        continue
                    chunk_content = event.content
                    if chunk_content and isinstance(chunk_content, str):
                        captured_stream_content += chunk_content
                        yield json.dumps(
                            {
                                "stream_type": "delegation",
                                "chunk": {
                                    "type": "content",
                                    "content": chunk_content,
                                    "run_id": run_id,
                                    "origin_run_id": ephemeral_run.id,
                                },
                            }
                        )

            logger.critical(
                " [STREAM_SUMMARY] worker=%s | total_raw_events=%d | "
                "passed_guard1=%d | passed_guard2=%d | captured_content_length=%d ",
                ephemeral_worker.id,
                raw_event_count,
                passed_guard1,
                passed_guard2,
                len(captured_stream_content),
            )

            yield self._research_status(
                "Worker stream finished. Finalizing payload...", "in_progress", run_id
            )

            final_content = captured_stream_content.strip()

            # Streamed content alone does not prove child Run completion.
            child = await self._native_exec.retrieve_run(ephemeral_run.id)
            child_status = (
                child.status.value
                if hasattr(child.status, "value")
                else str(child.status)
            )
            if child_status != "completed":
                execution_had_error = True
                if not worker_failure_reason:
                    worker_failure_reason = (
                        "Delegated worker ended without a completed Run "
                        f"(status={child_status})."
                    )

            if execution_had_error:
                failure_reason = (
                    worker_failure_reason
                    or "Delegated worker failed before completing the task."
                )

                logger.error(
                    "[DELEGATE_FAILURE] worker=%s; discarding %d chars of partial stream content; reason=%s",
                    ephemeral_worker.id,
                    len(captured_stream_content),
                    failure_reason,
                )

                final_content = (
                    "Delegated worker failed before completing the task. "
                    + f"Reason: {failure_reason}"
                )

            elif not final_content:
                logger.critical(
                    "[DELEGATE_FALLBACK] Stream captured no text (raw_events=%d).",
                    raw_event_count,
                )
                final_content = (
                    "SYSTEM STATUS: The delegated worker successfully executed "
                    "its tools and finished its run, but failed to return a "
                    "textual summary. Please read the shared scratchpad "
                    "immediately to review the verified facts and data it "
                    "appended, then continue your synthesis."
                )

            else:
                logger.critical(
                    "[DELEGATE_SUCCESS] Captured %d chars directly from worker stream.",
                    len(final_content),
                )

            logger.critical(
                "[WORKER FINAL RETURN PAYLOAD] Worker %s hands %d chars back to the Supervisor "
                "via `delegate_research_task`.",
                ephemeral_worker.id,
                len(final_content),
            )

            await self.submit_tool_output(
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                content=final_content,
                action=action,
                is_error=execution_had_error,
            )

            delegation_succeeded = not execution_had_error

        except (asyncio.CancelledError, GeneratorExit):
            # Cancellation/closure must reach the durable child even when its
            # synchronous SDK iterator is blocked waiting for another frame.
            with CancelScope(shield=True):
                if ephemeral_run is not None:
                    try:
                        await self._native_exec.cancel_execution_tree(ephemeral_run.id)
                    except Exception:
                        logger.exception(
                            "[DELEGATE] Child cancellation persistence failed"
                        )
                # The research tool deadline stops a delegation and the supervisor goes on to
                # its report: the call that it made has its result (PI-19).
                if action is not None:
                    try:
                        await self.submit_tool_output(
                            thread_id=thread_id,
                            assistant_id=assistant_id,
                            tool_call_id=tool_call_id,
                            content=TEXT_DELEGATION_STOPPED,
                            action=action,
                            is_error=True,
                        )
                    except Exception:
                        logger.warning(
                            "[DELEGATE] The stopped delegation has no result"
                        )
            raise

        except Exception as exc:
            execution_had_error = True
            logger.error(
                "[DELEGATE] Research delegation failed: %s", exc, exc_info=True
            )
            safe_reason = (
                exc.public_message
                if isinstance(exc, DelegationAbort)
                else "Internal worker execution error; consult Core logs."
            )

            if ephemeral_run is not None:
                try:
                    failed_child = await self._native_exec.retrieve_run(
                        ephemeral_run.id
                    )
                    failed_state = (
                        failed_child.status.value
                        if hasattr(failed_child.status, "value")
                        else str(failed_child.status)
                    )
                    if failed_state not in _TERMINAL_RUN_STATES:
                        await self._native_exec.update_run_status(
                            ephemeral_run.id, StatusEnum.failed.value
                        )
                except Exception:
                    logger.error(
                        "[DELEGATE] Failed marking child Run failed",
                        exc_info=True,
                    )

            if action is not None:
                try:
                    await self.submit_tool_output(
                        thread_id=thread_id,
                        assistant_id=assistant_id,
                        tool_call_id=tool_call_id,
                        content=safe_reason,
                        action=action,
                        is_error=True,
                    )
                except Exception:
                    logger.error(
                        "[DELEGATE] Failed submitting error tool output",
                        exc_info=True,
                    )

            yield self._research_status(f"Error: {safe_reason}", "error", run_id)

        finally:
            # Preserve a worker that has not yet reached a terminal state.
            safe_to_cleanup = ephemeral_run is None
            if ephemeral_run is not None:
                try:
                    child = await self._native_exec.retrieve_run(ephemeral_run.id)
                    child_status = (
                        child.status.value
                        if hasattr(child.status, "value")
                        else str(child.status)
                    )

                    if child_status in _TERMINAL_RUN_STATES:
                        await self._native_exec.retire_research_worker_actor(
                            child_run_id=ephemeral_run.id,
                        )
                        safe_to_cleanup = True
                    else:
                        logger.warning(
                            "[DELEGATE] Preserving nonterminal worker %s "
                            "(run=%s state=%s)",
                            getattr(ephemeral_worker, "id", None),
                            ephemeral_run.id,
                            child_status,
                        )
                except Exception:
                    logger.error(
                        "[DELEGATE] Failed verifying/retiring worker actor",
                        exc_info=True,
                    )

            if action is not None:
                try:
                    await self._native_exec.update_action_status(
                        action.id,
                        (
                            StatusEnum.completed.value
                            if delegation_succeeded
                            else StatusEnum.failed.value
                        ),
                    )
                except Exception:
                    logger.error(
                        "[DELEGATE] Failed finalizing parent Action %s",
                        action.id,
                        exc_info=True,
                    )

            if ephemeral_worker is not None and safe_to_cleanup:
                try:
                    await self._ephemeral_clean_up(
                        ephemeral_worker.id,
                        ephemeral_thread.id if ephemeral_thread else None,
                        self._delete_ephemeral_thread,
                    )
                except Exception:
                    logger.error(
                        "[DELEGATE] Worker cleanup failed",
                        exc_info=True,
                    )

        yield self._research_status(
            "Delegation complete." if delegation_succeeded else "Delegation failed.",
            "completed" if delegation_succeeded else "error",
            run_id,
        )
