import asyncio
import json
import re
from contextlib import suppress
from typing import Any, Dict, Generator, List, Optional, Union, cast

import nest_asyncio
from projectdavid_common import ToolValidator, UtilsInterface

from projectdavid.events import (
    CodeExecutionGeneratedFileEvent,
    CodeExecutionOutputEvent,
    CodeStatusEvent,
    CodingApprovalEvent,
    CodingCallEvent,
    CodingEditEvent,
    CodingExploreEvent,
    CodingOutputEvent,
    CodingResultEvent,
    CodingSteeringEvent,
    CodingStreamEvent,
    CodingTasksEvent,
    ComputerExecutionOutputEvent,
    ComputerGeneratedFileEvent,
    ContentEvent,
    DecisionEvent,
    EngineerStatusEvent,
    FileSearchStatusEvent,
    HotCodeEvent,
    MemoryStatusEvent,
    PlanEvent,
    ReasoningEvent,
    ResearchStatusEvent,
    ScratchpadEvent,
    ShellStatusEvent,
    StreamEvent,
    ToolCallRequestEvent,
    ToolInterceptEvent,
    WebMediaEvent,
    WebMediaResult,
    WebStatusEvent,
)

LOG = UtilsInterface.LoggingUtility()

# The frames of the coding tool's calls (spec 016, INV-COD-18).
_CODING_FRAMES = frozenset(
    {
        "coding_call",
        "coding_output",
        "coding_edit",
        "coding_result",
        "coding_approval",
        "coding_steering",
        "coding_stream",
        "coding_explore",
        "coding_tasks",
    }
)
# The fields of one push in a coding result (phase 2c); an entry of another shape is skipped.
_PUSH_FIELDS = ("branch", "outcome", "old_commit", "new_commit")


def _coding_pushes(value: Any) -> List[Dict[str, Optional[str]]]:
    """The call's pushes, each with its four fields as text or ``None``."""
    found = []
    for entry in value if isinstance(value, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("outcome"), str):
            continue
        found.append(
            {
                key: entry.get(key) if isinstance(entry.get(key), str) else None
                for key in _PUSH_FIELDS
            }
        )
    return found


def _coding_background(value: Any) -> List[Dict[str, Any]]:
    """The commands in the background, each by the call that started it and its number."""
    found = []
    for entry in value if isinstance(value, list) else []:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("action_id"), str)
            or not isinstance(entry.get("state"), str)
        ):
            continue
        command = {"action_id": entry["action_id"], "state": entry["state"]}
        for key in ("number", "exit_code", "duration_ms"):
            number = entry.get(key)
            known = isinstance(number, int) and not isinstance(number, bool)
            command[key] = number if known else None
        found.append(command)
    return found


def _coding_guide(value: Any) -> Optional[Dict[str, Any]]:
    """The repository's file for agents that the model was given: its name and its size."""
    if not isinstance(value, dict) or not isinstance(value.get("file"), str):
        return None
    chars = value.get("chars")
    known = isinstance(chars, int) and not isinstance(chars, bool)
    return {
        "file": value["file"],
        "chars": chars if known else None,
        "truncated": value.get("truncated") is True,
    }


def _coding_skills(value: Any) -> Optional[Dict[str, Any]]:
    """The repository's skills that the model was given the list of: how many and their names."""
    if not isinstance(value, dict) or not isinstance(value.get("names"), list):
        return None
    names = [name for name in value["names"] if isinstance(name, str)]
    return {"count": len(names), "names": names} if names else None


def _coding_tasks(value: Any) -> List[Dict[str, str]]:
    """A task list: each entry with its title and status, and its notes where it has them."""
    found = []
    for entry in value if isinstance(value, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("title"), str):
            continue
        if entry.get("status") not in ("todo", "in_progress", "done"):
            continue
        task = {"title": entry["title"], "status": entry["status"]}
        if isinstance(entry.get("notes"), str):
            task["notes"] = entry["notes"]
        found.append(task)
    return found


class SynchronousInferenceStream:
    """
    A per-request inference stream.

    IMPORTANT — Thread Safety:
    --------------------------
    This class must be instantiated fresh for every request. It must NOT be
    stored as a shared singleton on the client (e.g. as a cached property).
    Sharing an instance across concurrent requests causes .setup() to race-
    overwrite thread_id, run_id, and other fields mid-stream.

    Correct usage in Flask route:
        sync_stream = SynchronousInferenceStream.for_request(
            inference=client.inference,
            runs_client=client.runs,
            actions_client=client.actions,
            messages_client=client.messages,
            assistants_client=client.assistants,
        )
        sync_stream.setup(thread_id=..., assistant_id=..., message_id=...,
                          run_id=..., api_key=..., meta_data=...)
        for event in sync_stream.stream_events(model=...):
            ...
    """

    def __init__(self, inference) -> None:
        self.inference_client = inference
        self.user_id: Optional[str] = None
        self.thread_id: Optional[str] = None
        self.assistant_id: Optional[str] = None
        self.message_id: Optional[str] = None
        self.run_id: Optional[str] = None
        self.api_key: Optional[str] = None
        self.provider_key_id: Optional[str] = None
        self.meta_data: Optional[Dict[str, Any]] = None

        self.runs_client: Any | None = None
        self.actions_client: Any | None = None
        self.messages_client: Any | None = None
        self.assistants_client: Any | None = None

        self.validator = ToolValidator()

    # ── Factory ────────────────────────────────────────────────────────────────

    @classmethod
    def for_request(
        cls,
        inference: Any,
        runs_client: Any,
        actions_client: Any,
        messages_client: Any,
        assistants_client: Any,
    ) -> "SynchronousInferenceStream":
        instance = cls(inference)
        instance.bind_clients(
            runs_client=runs_client,
            actions_client=actions_client,
            messages_client=messages_client,
            assistants_client=assistants_client,
        )
        return instance

    def setup(
        self,
        thread_id: str,
        assistant_id: str,
        message_id: str,
        run_id: str,
        api_key: Optional[str] = None,
        meta_data: Optional[Dict[str, Any]] = None,
        provider_key_id: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
    ) -> None:
        """Configure a request using a direct or registered provider credential.

        api_key is a direct provider key, not the Project David API key.
        provider_key_id selects a registered credential owned by the caller.
        Omit both for inference that does not require a BYOK credential.
        """
        if api_key is not None and provider_key_id is not None:
            raise ValueError("Provide api_key or provider_key_id, not both")

        self.thread_id = thread_id
        self.assistant_id = assistant_id
        self.message_id = message_id
        self.run_id = run_id
        self.api_key = api_key
        self.provider_key_id = provider_key_id
        self.reasoning_effort = reasoning_effort
        self.meta_data = meta_data

    def bind_clients(
        self,
        runs_client: Any,
        actions_client: Any,
        messages_client: Any,
        assistants_client: Any,
    ) -> None:
        self.runs_client = runs_client
        self.actions_client = actions_client
        self.messages_client = messages_client
        self.assistants_client = assistants_client

    # ── Raw chunk streaming ────────────────────────────────────────────────────

    def stream_chunks(
        self,
        model: str,
        *,
        api_key: Optional[str] = None,
        meta_data: Optional[Dict[str, Any]] = None,
        timeout_per_chunk: float = 600.0,
        suppress_fc: bool = True,
        keep_running: bool = False,
        with_ids: bool = False,
        reasoning_effort: Optional[str] = None,
    ) -> Generator[Any, None, None]:
        """The Run's stream, chunk by chunk. ``keep_running`` (a coding Run only, spec 016 T080):
        the Run goes on when the stream closes, and a lost connection is followed again; see
        ``InferenceClient.stream_inference_response``. ``with_ids`` (only with ``keep_running``,
        spec 016 P1): each item is ``(frame_id, chunk)``, the id being what ``follow_chunks``
        takes as ``after``."""
        resolved_api_key = api_key or self.api_key
        resolved_meta_data = meta_data or self.meta_data
        if resolved_api_key is not None and self.provider_key_id is not None:
            raise ValueError("Provide api_key or provider_key_id, not both")

        # Preserve the transport contract for callers that do not use BYOK IDs.
        credential_kwargs: Dict[str, Any] = (
            {"provider_key_id": self.provider_key_id}
            if self.provider_key_id is not None
            else {}
        )

        # Only a request that asks for it carries it, as before.
        if keep_running:
            credential_kwargs["keep_running"] = True
        if with_ids:
            # The client refuses it without keep_running; only a request that asks carries it.
            credential_kwargs["with_ids"] = True
        effective_reasoning_effort = (
            reasoning_effort
            if reasoning_effort is not None
            else getattr(self, "reasoning_effort", None)
        )
        if effective_reasoning_effort is not None:
            credential_kwargs["reasoning_effort"] = getattr(
                effective_reasoning_effort, "value", effective_reasoning_effort
            )

        thread_id = self.thread_id
        message_id = self.message_id
        run_id = self.run_id
        assistant_id = self.assistant_id

        agen = self.inference_client.stream_inference_response(
            model=model,
            api_key=resolved_api_key,
            thread_id=thread_id,
            message_id=message_id,
            run_id=run_id,
            assistant_id=assistant_id,
            meta_data=resolved_meta_data,
            timeout=timeout_per_chunk,
            **credential_kwargs,
        ).__aiter__()
        yield from self._drive(
            agen, run_id, timeout_per_chunk, suppress_fc, with_ids=with_ids
        )

    def follow_chunks(
        self,
        *,
        after: Optional[str] = None,
        timeout_per_chunk: float = 600.0,
        suppress_fc: bool = True,
        with_ids: bool = False,
    ) -> Generator[Any, None, None]:
        """Follow the stream of this coding Run, which keeps running when its stream closes (spec
        016 T080), after the frame ``after`` or from its start; see
        ``InferenceClient.follow_run_stream``. With ``with_ids`` each item is
        ``(frame_id, chunk)`` (spec 016 P1)."""
        agen = self.inference_client.follow_run_stream(
            self.run_id, after=after, timeout=timeout_per_chunk, with_ids=with_ids
        ).__aiter__()
        yield from self._drive(
            agen, self.run_id, timeout_per_chunk, suppress_fc, with_ids=with_ids
        )

    def follow_events(
        self,
        *,
        after: Optional[str] = None,
        timeout_per_chunk: float = 280.0,
    ) -> Generator[StreamEvent, None, None]:
        """``follow_chunks`` as the typed events of ``stream_events``."""
        for chunk in self.follow_chunks(
            after=after, timeout_per_chunk=timeout_per_chunk, suppress_fc=True
        ):
            event = self._map_chunk_to_event(chunk)
            if event is not None:
                yield event

    def _drive(
        self,
        agen: Any,
        run_id: Optional[str],
        timeout_per_chunk: float,
        suppress_fc: bool,
        with_ids: bool = False,
    ) -> Generator[Any, None, None]:
        """Read an asynchronous stream of chunks from synchronous code; with ``with_ids`` the
        stream's items are ``(frame_id, chunk)``, and so are the items this yields."""
        active_loop = None
        is_new_loop = False

        try:
            active_loop = asyncio.get_running_loop()
            nest_asyncio.apply(active_loop)
        except RuntimeError:
            active_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(active_loop)
            is_new_loop = True

        try:
            while True:
                try:
                    item = active_loop.run_until_complete(
                        asyncio.wait_for(agen.__anext__(), timeout=timeout_per_chunk)
                    )
                    frame_id, chunk = item if with_ids else (None, item)
                    if chunk.get("type") == "web_media":
                        # Do not overwrite server correlation on native media.
                        if chunk.get("run_id") != run_id:
                            LOG.warning(
                                "[SyncStream] Ignoring mismatched web_media run"
                            )
                            continue
                    else:
                        chunk["run_id"] = run_id
                    if suppress_fc and chunk.get("type") == "call_arguments":
                        continue
                    yield (frame_id, chunk) if with_ids else chunk

                except StopAsyncIteration:
                    break
                except Exception as exc:
                    LOG.error(f"[SyncStream] Streaming error: {exc}", exc_info=True)
                    raise
        finally:
            try:
                if active_loop and not active_loop.is_closed():
                    active_loop.run_until_complete(agen.aclose())
            finally:
                if is_new_loop and active_loop and not active_loop.is_closed():
                    pending = asyncio.all_tasks(active_loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        active_loop.run_until_complete(
                            asyncio.gather(*pending, return_exceptions=True)
                        )
                    active_loop.run_until_complete(active_loop.shutdown_asyncgens())
                    active_loop.close()
                    asyncio.set_event_loop(None)

    # ── Event streaming ────────────────────────────────────────────────────────

    def stream_events(
        self,
        model: str,
        *,
        meta_data: Optional[Dict[str, Any]] = None,
        timeout_per_chunk: float = 280.0,
        max_turns: int = 10,
        keep_running: bool = False,
        reasoning_effort: Optional[str] = None,
    ) -> Generator[Union[StreamEvent, Any], None, None]:

        schemas_unavailable = False
        if self.assistant_id and self.assistants_client:
            try:
                ast = self.assistants_client.retrieve_assistant(self.assistant_id)
                tools = (
                    getattr(ast, "tools", [])
                    if not isinstance(ast, dict)
                    else ast.get("tools", [])
                )
                self.validator.build_registry_from_assistant(tools)
            except Exception as e:
                schemas_unavailable = True
                LOG.warning(
                    f"[SyncStream] Failed to retrieve Assistant tool schemas: {e}"
                )

        turn_count = 0
        while turn_count < max_turns:
            turn_count += 1
            last_tool_call: Optional[ToolCallRequestEvent] = None
            validation_failed_this_turn = False

            for chunk in self.stream_chunks(
                model=model,
                meta_data=meta_data or self.meta_data,
                timeout_per_chunk=timeout_per_chunk,
                suppress_fc=True,
                keep_running=keep_running,
                reasoning_effort=reasoning_effort,
            ):
                event = self._map_chunk_to_event(chunk)
                if not event:
                    continue

                if isinstance(event, ToolCallRequestEvent):
                    if schemas_unavailable:
                        raise ValueError(
                            "Cannot validate tool call: Assistant tool schemas "
                            "could not be retrieved."
                        )
                    error_msg = self.validator.validate_args(
                        event.tool_name, event.args
                    )
                    if error_msg:
                        LOG.warning(f"[SDK] Intercepted invalid tool call: {error_msg}")
                        self.messages_client.submit_tool_output(
                            thread_id=self.thread_id,
                            content=error_msg,
                            role="tool",
                            assistant_id=self.assistant_id,
                            tool_id=event.action_id,
                        )
                        event.executed = True
                        last_tool_call = event
                        validation_failed_this_turn = True
                        break

                yield event
                if isinstance(event, ToolCallRequestEvent):
                    last_tool_call = event

            if validation_failed_this_turn or (
                last_tool_call and last_tool_call.executed
            ):
                LOG.info(
                    f"[SyncStream] Self-Correction triggered. Turn {turn_count + 1}"
                )
                continue

            break

    # ── Chunk → Event mapping ──────────────────────────────────────────────────

    def _map_chunk_to_event(self, chunk: dict) -> Optional[StreamEvent]:
        """
        Maps raw API chunks to typed Event instances.

        Unwrap order
        ────────────
        1. Unwrap mixin JSON encoded inside a content chunk (legacy path).
           Shell mixin yields JSON strings; the inference transport wraps them
           in {"type":"content","content":"<json>"}.  Step 1 unwraps them when
           the embedded JSON contains "stream_type" or a recognised type key.

        2. Unwrap stream_type envelopes.
           Sets _from_shell_envelope=True when stream_type=="shell" so step 3
           can suppress PTY-text inner types that must NOT reach the SSE stream.

        3. Dispatch on c_type → typed Event | None.

        Shell envelope suppression
        ──────────────────────────
        The shell mixin wraps all PTY output as:
            {"stream_type": "shell", "chunk": {"type": "shell_output", ...}}
        and its final aggregated summary as:
            {"stream_type": "shell", "chunk": {"type": "content", ...}}

        After step 1+2 unwrap, these arrive with generic type names that
        collide with top-level event types:

            shell_output  → ComputerExecutionOutputEvent → Flask "computer_output"
                          → useChat codeOutput.output → code-interpreter panel  ❌
            content       → ContentEvent → Flask "content"
                          → useChat updateBot(text) → "pwd" in main chat        ❌

        xterm reads all PTY text directly from the sandbox WebSocket
        (CollapsibleXtermTerminal) so suppressing these from SSE is both
        correct and complete.  The only shell inner types that must survive are:
            computer_file  — file download attachments for the UI
            shell_status   — arrives bare (no envelope), routes normally
        """

        # Core emits selected media as a bare transport event only. Handle it
        # before the legacy content/envelope unwrapping paths.
        if chunk.get("type") == "web_media":
            return self._map_web_media(chunk)

        # ── 1. Unwrap mixin JSON embedded in a content chunk ──────────────────
        if chunk.get("type") == "content" and isinstance(chunk.get("content"), str):
            text = chunk["content"].strip()
            if text.startswith("{") and text.endswith("}"):
                with suppress(Exception):
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        inner = parsed.get("chunk")
                        if parsed.get("type") == "web_media" or (
                            isinstance(inner, dict) and inner.get("type") == "web_media"
                        ):
                            return ContentEvent(
                                run_id=str(self.run_id or ""),
                                content=chunk["content"],
                            )
                        if (
                            parsed.get("type")
                            in {
                                "web_status",
                                "file_search_status",
                                "research_status",
                                "scratchpad_status",
                                "code_status",
                                "shell_status",
                                "engineer_status",
                                "tool_intercept",
                                "memory_status",
                                "status",
                                "error",
                            }
                            or "stream_type" in parsed
                        ):
                            chunk = parsed

        # ── 2. Unwrap stream_type envelopes ───────────────────────────────────
        _from_shell_envelope = False

        stream_type = chunk.get("type", chunk.get("stream_type"))
        if stream_type in {
            "code_execution",
            "computer_execution",
            "delegation",
            "shell",
        }:
            if stream_type == "shell":
                _from_shell_envelope = True
            payload = chunk.get("chunk", {})
            if isinstance(payload, dict):
                payload.setdefault("run_id", chunk.get("run_id"))
                chunk = payload

        c_type = chunk.get("type")
        run_id = chunk.get("run_id")

        # ── 3. Type dispatch ──────────────────────────────────────────────────

        if c_type == "tool_call_manifest":
            raw_args = chunk.get("args", {})
            if isinstance(raw_args, str):
                try:
                    match = re.search(r"(\{.*\}|\[.*\])", raw_args, re.DOTALL)
                    if match:
                        raw_args = json.loads(match.group(1))
                except Exception:
                    LOG.warning(f"[SDK] Stage 1 Healing failed for args: {raw_args}")

            return ToolCallRequestEvent(
                run_id=str(self.run_id or ""),
                tool_name=chunk.get("tool", "unknown_tool"),
                args=raw_args,
                action_id=chunk.get("action_id"),
                tool_call_id=chunk.get("tool_call_id"),
                thread_id=str(self.thread_id or ""),
                assistant_id=str(self.assistant_id or ""),
                _runs_client=self.runs_client,
                _actions_client=self.actions_client,
                _messages_client=self.messages_client,
            )

        elif c_type == "content":
            if _from_shell_envelope:
                # Shell mixin's final PTY summary. Suppressed — the LLM receives
                # this via submit_tool_output; xterm has it via WebSocket.
                LOG.debug("[SyncStream] Suppressing shell envelope 'content' chunk.")
                return None
            return ContentEvent(
                run_id=str(self.run_id or ""), content=chunk.get("content", "")
            )

        elif c_type == "reasoning":
            return ReasoningEvent(
                run_id=str(self.run_id or ""), content=chunk.get("content", "")
            )

        elif c_type == "decision":
            return DecisionEvent(
                run_id=str(self.run_id or ""), content=chunk.get("content", "")
            )

        elif c_type == "plan":
            return PlanEvent(
                run_id=str(self.run_id or ""), content=chunk.get("content", "")
            )

        elif c_type == "hot_code":
            return HotCodeEvent(
                run_id=str(self.run_id or ""), content=chunk.get("content", "")
            )

        elif c_type == "hot_code_output":
            return CodeExecutionOutputEvent(
                run_id=str(self.run_id or ""), content=chunk.get("content", "")
            )

        elif c_type == "scratchpad_status":
            return ScratchpadEvent(
                run_id=str(self.run_id or ""),
                operation=chunk.get("operation", "unknown"),
                state=chunk.get("state", "in_progress"),
                activity=chunk.get("activity"),
                tool=chunk.get("tool"),
                entry=chunk.get("entry"),
                content=chunk.get("content"),
                assistant_id=chunk.get("assistant_id"),
            )

        elif c_type in ("computer_output", "shell_output", "shell_error"):
            if _from_shell_envelope:
                # PTY text from the shell session, arriving via stream_type="shell"
                # envelope.  Suppressed — xterm receives these via WebSocket and
                # does not need a second copy via SSE.  Forwarding causes output
                # to appear in the code-interpreter execution panel.
                LOG.debug("[SyncStream] Suppressing shell envelope '%s' chunk.", c_type)
                return None
            # Bare computer_output (non-shell path) still routes normally.
            return ComputerExecutionOutputEvent(
                run_id=str(self.run_id or ""), content=chunk.get("content", "")
            )

        elif c_type == "code_status":
            return CodeStatusEvent(
                run_id=str(self.run_id or ""),
                activity=chunk.get("activity", ""),
                state=chunk.get("state", "in_progress"),
                tool=chunk.get("tool"),
            )

        elif c_type == "shell_status":
            # Always arrives bare (no stream_type wrapper) so
            # _from_shell_envelope is always False here — routes normally.
            return ShellStatusEvent(
                run_id=str(self.run_id or ""),
                activity=chunk.get("activity", ""),
                state=chunk.get("state", "in_progress"),
                tool=chunk.get("tool"),
            )

        elif c_type in _CODING_FRAMES:
            return self._map_coding(c_type, chunk)

        elif c_type == "code_interpreter_file":
            return CodeExecutionGeneratedFileEvent(
                run_id=str(self.run_id or ""),
                filename=chunk.get("filename", "unknown"),
                file_id=str(chunk.get("file_id") or ""),
                base64_data=str(chunk.get("base64") or ""),
                mime_type=str(chunk.get("mime_type", "application/octet-stream")),
                url=str(chunk.get("url") or ""),
            )

        elif c_type == "computer_file":
            # The only shell inner type that MUST survive the envelope —
            # provides file download links rendered in the frontend.
            return ComputerGeneratedFileEvent(
                run_id=str(self.run_id or ""),
                filename=str(chunk.get("filename", "unknown")),
                file_id=str(chunk.get("file_id") or ""),
                mime_type=str(chunk.get("mime_type", "application/octet-stream")),
                url=str(chunk.get("url") or ""),
                base64_data=str(chunk.get("base64") or ""),
                context=str(chunk.get("context") or ""),
            )

        elif c_type == "research_status":
            return ResearchStatusEvent(
                run_id=str(self.run_id or ""),
                activity=str(chunk.get("activity", "")),
                state=str(chunk.get("state", "in_progress")),
                tool=str(chunk.get("tool") or ""),
            )

        elif c_type == "web_status":
            return WebStatusEvent(
                run_id=str(self.run_id or ""),
                status=str(chunk.get("status", "running")),
                tool=str(chunk.get("tool") or ""),
                message=str(chunk.get("message") or ""),
                tool_call_id=chunk.get("tool_call_id"),
                origin_run_id=chunk.get("origin_run_id"),
                url=chunk.get("url"),
                favicon=chunk.get("favicon"),
            )

        elif c_type == "file_search_status":
            return FileSearchStatusEvent(
                run_id=str(self.run_id or ""),
                status=str(chunk.get("status", "running")),
                tool=str(chunk.get("tool") or ""),
                message=str(chunk.get("message") or ""),
                tool_call_id=chunk.get("tool_call_id"),
                origin_run_id=chunk.get("origin_run_id"),
            )

        elif c_type == "engineer_status":
            return EngineerStatusEvent(
                run_id=str(self.run_id or ""),
                activity=str(chunk.get("activity") or chunk.get("message", "")),
                state=str(chunk.get("state") or chunk.get("status", "in_progress")),
                tool=str(chunk.get("tool") or ""),
            )

        elif c_type == "memory_status":
            return MemoryStatusEvent(
                run_id=str(self.run_id or ""),
                state=str(chunk.get("state") or ""),
                memory_id=chunk.get("memory_id"),
                content=chunk.get("content"),
                reason=chunk.get("reason"),
            )

        elif c_type == "tool_intercept":
            return ToolInterceptEvent(
                run_id=str(self.run_id or ""),
                tool_name=str(chunk.get("tool_name", "")),
                args=dict(chunk.get("args", {})),
                action_id=str(chunk.get("action_id") or ""),
                origin=str(chunk.get("origin") or ""),
                thread_id=str(chunk.get("thread_id") or ""),
                tool_call_id=str(chunk.get("tool_call_id") or ""),
                origin_run_id=str(chunk.get("origin_run_id") or ""),
                origin_assistant_id=str(chunk.get("origin_assistant_id") or ""),
            )

        elif c_type == "error":
            return WebStatusEvent(
                run_id=str(self.run_id or ""),
                status="failed",
                tool=str(chunk.get("tool")),
                # Core's engine names the reason `content`, its route `message`.
                message=str(
                    chunk.get("error")
                    or chunk.get("message")
                    or chunk.get("content")
                    or "The Run failed."
                ),
            )

        return None

    def _map_coding(self, c_type: str, chunk: dict) -> Optional[StreamEvent]:
        """The coding frames (spec 016, INV-COD-18); a frame of the wrong shape is skipped."""
        run_id = str(self.run_id or chunk.get("run_id") or "")
        action_id = chunk.get("action_id")
        action_id = action_id if isinstance(action_id, str) else None

        def text(key: str) -> Optional[str]:
            value = chunk.get(key)
            return value if isinstance(value, str) else None

        def number(key: str) -> Optional[int]:
            value = chunk.get(key)
            if isinstance(value, bool) or not isinstance(value, int):
                return None
            return value

        def outside() -> dict:
            """What a call asks outside of the session: the web, or an MCP server."""
            texts = ("query", "url", "server", "name", "arguments")
            return {**{key: text(key) for key in texts}, "page": number("page")}

        if c_type == "coding_call":
            return CodingCallEvent(
                run_id=run_id,
                action_id=action_id,
                tool=text("tool") or "",
                operation=text("operation") or "",
                mode=text("mode") or "",
                command=text("command"),
                path=text("path"),
                note=text("note"),
                background=chunk.get("background") is True,
                background_id=number("background_id"),
                **outside(),
            )
        if c_type == "coding_output":
            return CodingOutputEvent(
                run_id=run_id, action_id=action_id, content=text("content") or ""
            )
        if c_type == "coding_edit":
            return CodingEditEvent(
                run_id=run_id,
                action_id=action_id,
                path=text("path") or "",
                operation=text("operation") or "",
                diff=text("diff") or "",
            )
        if c_type == "coding_approval":
            return CodingApprovalEvent(
                run_id=run_id,
                action_id=action_id,
                tool=text("tool") or "",
                operation=text("operation") or "",
                seconds=number("seconds"),
                command=text("command"),
                path=text("path"),
                file_text=text("file_text"),
                old_str=text("old_str"),
                new_str=text("new_str"),
                insert_line=number("insert_line"),
                note=text("note"),
                check=text("check"),
                background=chunk.get("background") is True,
                background_id=number("background_id"),
                **outside(),
            )
        if c_type == "coding_tasks":
            return CodingTasksEvent(
                run_id=run_id,
                action_id=action_id,
                tasks=_coding_tasks(chunk.get("tasks")),
            )
        if c_type == "coding_stream":
            return CodingStreamEvent(
                run_id=run_id,
                status=text("status") or "",
                frames=number("frames"),
                size=number("bytes"),
            )
        if c_type == "coding_explore":
            return CodingExploreEvent(
                run_id=run_id,
                action_id=action_id,
                event=text("event") or "",
                tasks=number("tasks"),
                explorer=number("explorer"),
                explorer_run_id=text("explorer_run_id"),
                tool=text("tool"),
                operation=text("operation"),
                command=text("command"),
                path=text("path"),
                outcome=text("outcome"),
                report_chars=number("report_chars"),
                note=text("note"),
                background=chunk.get("background") is True,
                background_id=number("background_id"),
            )
        if c_type == "coding_steering":
            ids = chunk.get("ids")
            return CodingSteeringEvent(
                run_id=run_id,
                status=text("status") or "",
                ids=[
                    value
                    for value in (ids if isinstance(ids, list) else [])
                    if isinstance(value, str)
                ],
            )
        hosts = chunk.get("refused_hosts")
        return CodingResultEvent(
            run_id=run_id,
            action_id=action_id,
            outcome=text("outcome") or "",
            exit_code=number("exit_code"),
            duration_ms=number("duration_ms"),
            truncated=chunk.get("truncated") is True,
            refused_hosts=[
                host
                for host in (hosts if isinstance(hosts, list) else [])
                if isinstance(host, str)
            ][:5],
            pushes=_coding_pushes(chunk.get("pushes")),
            background=_coding_background(chunk.get("background")),
            new_session=chunk.get("new_session") is True,
            guide=_coding_guide(chunk.get("guide")),
            told=text("told"),
            skills=_coding_skills(chunk.get("skills")),
        )

    def _map_web_media(self, chunk: dict) -> Optional[WebMediaEvent]:
        run_id = chunk.get("run_id")
        origin_run_id = chunk.get("origin_run_id")
        tool_call_id = chunk.get("tool_call_id")
        results = chunk.get("results")
        if (
            not isinstance(run_id, str)
            or not run_id
            or not isinstance(origin_run_id, str)
            or not origin_run_id
            or not isinstance(tool_call_id, str)
            or not tool_call_id
            or (self.run_id is not None and run_id != self.run_id)
            or not isinstance(results, list)
            or not results
        ):
            LOG.warning("[SyncStream] Ignoring malformed web_media event")
            return None

        records: list[WebMediaResult] = []
        for record in results:
            if not isinstance(record, dict):
                return None
            kind = record.get("type")
            if kind == "image_result":
                target = "image_url"
            elif kind == "video_result":
                target = "video_url"
            else:
                return None
            required = (
                "id",
                "type",
                "title",
                "engine",
                "source_url",
                "action_id",
                "tool_call_id",
                target,
            )
            if (
                not all(isinstance(record.get(key), str) for key in required)
                or not all(
                    record[key] for key in ("id", "source_url", "action_id", target)
                )
                or record["tool_call_id"] != tool_call_id
            ):
                return None
            clean = {key: record[key] for key in required}
            if isinstance(record.get("thumbnail_url"), str):
                clean["thumbnail_url"] = record["thumbnail_url"]
            records.append(cast(WebMediaResult, clean))

        return WebMediaEvent(
            run_id=run_id,
            origin_run_id=origin_run_id,
            tool_call_id=tool_call_id,
            results=records,
        )
