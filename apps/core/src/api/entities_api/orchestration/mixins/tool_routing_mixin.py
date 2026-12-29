# src/api/entities_api/orchestration/mixins/tool_routing_mixin.py

from __future__ import annotations

import json
import logging
import uuid
from contextlib import aclosing
from typing import AsyncGenerator, Dict, List, Optional, Union

from projectdavid_common.validation import StatusEnum

from src.api.entities_api.services import (
    agent_memory,
    coding_explore,
    coding_outside,
    coding_together,
    coding_tool,
    tool_arguments,
)
from src.api.entities_api.services.tool_authority import (
    CODING_TOOL_NAMES,
    ROUTED_TOOL_NAMES,
    authorised_tool_names,
    routed_on_condition,
    switched_on_tool_names,
)

logger = logging.getLogger(__name__)


class ToolRoutingMixin:
    """
    High-level routing and dispatch of tool call batches.

    Owns:
        _tool_response           — bool flag, True when tool calls are pending
        _function_calls          — List[Dict] of parsed tool calls for current turn
        _tools_called            — List[str] of tool names dispatched this turn
        _refused_places          — places in the batch whose arguments were refused
        set/get_tool_response_state()
        set/get_function_call_state()
        reset/get_tools_called()
        parse_and_set_function_calls() — Rust-accelerated fc_parser, primary + loose fallback
        process_tool_calls()     — async generator, batch dispatcher

    Requires on self:
        self._batfish_owner_user_id           — set in DelegationMixin.__init__
                                               or QwenBaseWorker.stream()
        self.handle_code_interpreter_action() — CodeInterpreterMixin
        self.handle_shell_action()            — ShellExecutionMixin
        self.handle_file_search()             — FileSearchMixin
        self.handle_read_web_page()
        self.handle_scroll_web_page()
        self.handle_search_web_page()
        self.handle_perform_web_search()      — WebSearchMixin
        self.handle_delegate_research_task()
        self.handle_delegate_engineer_task()  — DelegationMixin
        self.handle_read_scratchpad()
        self.handle_update_scratchpad()
        self.handle_append_scratchpad()       — ScratchpadMixin
        self.handle_terminal()
        self.handle_file_editor()
        self.handle_invoke_skill()       — CodingMixin
        self.handle_task_tracker()       — CodingMixin
        self.handle_coding_calls_together()   — CodingMixin
        self.handle_memory_call()             — MemoryMixin
        self._handover_to_consumer()          — ConsumerToolHandlersMixin
        self.get_assistant_cache()            — AssistantCacheMixin
        self._native_exec                     — NativeExecMixin

    Contract:
        parse_and_set_function_calls() raises TypeError if JsonUtilsMixin is
        not in the MRO — this is intentional and is the gold-standard pattern
        for explicit cross-mixin dependency enforcement in this codebase.
        All other handler dependencies are resolved implicitly via _ProviderMixins
        composition. Turn state (_tool_response, _function_calls, _tools_called)
        must be reset at the start of each orchestration turn via
        OrchestratorCore.process_conversation() — do not reset inside this mixin.

    Platform tool gating:
        Every tool the dispatcher routes to a platform handler (code_interpreter,
        computer, file_search, the web_search suite, the scratchpad and the delegation
        tools) is gated at dispatch time against the assistant's declared tools array,
        by the one decision in services/tool_authority.py (spec 015). The coding tool's
        functions (terminal, file_editor) are gated by the Run's own snapshot instead
        (``self._coding``, spec 016, INV-COD-01).
        Models cannot fabricate access to platform tools that weren't declared —
        rejected calls return an error message to the model via
        submit_tool_output() so the next turn knows to stop attempting.
        The web access switch authorises the web tools that it offers (INV-AUT-23).
        User-defined functions are NOT gated here; they fall through to
        _handover_to_consumer() which routes back to the SDK.

    Arguments:
        Before a call runs or is handed to the client, its arguments are held against the
        parameters the tool declares (services/tool_arguments.py, INV-AUT-24). A refused call
        is answered to the model and its place in the batch is kept in _refused_places, so
        the engine hands nothing to the client for it. The coding tool checks its own calls.

    Parser:
        parse_and_set_function_calls() delegates to the fc_parser Rust extension
        (rust/fc_parser). Regex compilation, JSON repair, argument normalisation,
        plan-block stripping, and ID generation all execute in compiled Rust with
        no GIL contention. Build with: cd rust/fc_parser && maturin develop --release
    """

    _tool_response: bool = False
    _function_calls: List[Dict] = []
    _tools_called: List[str] = []
    _refused_places: frozenset = frozenset()

    # Names of all tool functions the dispatcher routes to a platform handler. One set,
    # derived from PLATFORM_TOOL_MAP plus the delegation tools in
    # services/tool_authority.py, so that a handler added to the dispatcher is gated
    # without anyone remembering to add its name here (INV-AUT-01).
    _PLATFORM_TOOL_NAMES: frozenset = ROUTED_TOOL_NAMES

    # ------------------------------------------------------------------
    # State Management
    # ------------------------------------------------------------------

    def set_tool_response_state(self, value: bool) -> None:
        logger.debug("TOOL-ROUTER ▸ set_tool_response_state(%s)", value)
        self._tool_response = value

    def get_tool_response_state(self) -> bool:
        return self._tool_response

    def set_function_call_state(
        self, value: Optional[Union[Dict, List[Dict]]] = None
    ) -> None:
        if value is None:
            self._function_calls = []
        elif isinstance(value, dict):
            self._function_calls = [value]
        else:
            self._function_calls = value

    def get_function_call_state(self) -> List[Dict]:
        return self._function_calls

    def set_structured_function_calls(self, calls: List[Dict]) -> List[Dict]:
        """Normalize provider tool calls and publish them to routing state."""
        normalized = self.normalize_structured_function_calls(calls)
        if normalized:
            self.set_tool_response_state(True)
            self.set_function_call_state(normalized)
        return normalized

    @staticmethod
    def normalize_structured_function_calls(calls: List[Dict]) -> List[Dict]:
        """Normalize provider tool calls without publishing them for dispatch.

        Structured ``tool_call`` events are authoritative when a provider or
        DeltaNormalizer has already identified the function call.  The legacy
        Rust ``<fc>`` parser remains the fallback for text-only providers.

        Duplicate payloads without call IDs are collapsed because some provider
        streams expose the same logical call through both textual and native
        tool-call representations. Calls carrying distinct IDs remain distinct.
        """
        normalized: List[Dict] = []
        seen = set()

        for raw in calls:
            if not isinstance(raw, dict):
                continue

            name = raw.get("name")
            arguments = raw.get("arguments", {})
            call_id = raw.get("id")

            if not isinstance(name, str) or not name:
                continue

            if isinstance(arguments, str):
                if not arguments.strip():
                    arguments = {}
                else:
                    try:
                        arguments = json.loads(arguments)
                    except json.JSONDecodeError:
                        logger.warning(
                            "TOOL-ROUTER structured call %s has invalid JSON arguments",
                            name,
                        )
                        continue

            if not isinstance(arguments, dict):
                logger.warning(
                    "TOOL-ROUTER structured call %s arguments must be an object",
                    name,
                )
                continue

            canonical_arguments = json.dumps(
                arguments,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )

            if isinstance(call_id, str) and call_id:
                identity = ("id", call_id)
            else:
                identity = ("payload", name, canonical_arguments)

            if identity in seen:
                logger.debug(
                    "TOOL-ROUTER dropping duplicate structured call: %s",
                    name,
                )
                continue

            seen.add(identity)

            if not isinstance(call_id, str) or not call_id:
                call_id = f"call_{uuid.uuid4().hex[:8]}"

            item = {
                "id": call_id,
                "name": name,
                "arguments": arguments,
            }

            normalized.append(item)

        return normalized

    def reset_tools_called(self) -> None:
        self._tools_called = []

    def get_tools_called(self) -> List[str]:
        return list(self._tools_called)

    # ------------------------------------------------------------------
    # Parser — Rust-accelerated
    # ------------------------------------------------------------------

    def parse_and_set_function_calls(
        self, accumulated_content: str, assistant_reply: str
    ) -> List[Dict]:
        from src.api.entities_api.orchestration.mixins.json_utils_mixin import (
            JsonUtilsMixin,
        )

        if not isinstance(self, JsonUtilsMixin):
            raise TypeError("ToolRoutingMixin must be mixed with JsonUtilsMixin")

        from fc_parser import parse_function_calls as _rust_parse

        results = _rust_parse(accumulated_content, assistant_reply)

        if results:
            logger.info(
                "L3-PARSER (Rust) ▸ Detected batch of %d tool(s).", len(results)
            )
            self.set_tool_response_state(True)
            self.set_function_call_state(results)
            return results

        logger.debug("L3-PARSER (Rust) ✗ nothing found")
        return []

    # ------------------------------------------------------------------
    # Platform Tool Gating
    # ------------------------------------------------------------------

    def _is_platform_tool(self, name: str) -> bool:
        """Return True if `name` is a platform-routed tool."""
        return name in self._PLATFORM_TOOL_NAMES

    async def _resolve_allowed_platform_tool_names(
        self, assistant_id: str
    ) -> frozenset:
        """
        Return the set of platform tool function names the given assistant
        has opted into via its tools array.

        Translates opted-in platform tool `type` strings into the actual
        function names that platform tool handlers expose. Example:
            assistant.tools = [{"type": "web_search"}]
            → allowed = {"read_web_page", "scroll_web_page",
                         "search_web_page", "perform_web_search"}

        The decision itself is services/tool_authority.authorised_tool_names; this
        method only loads the Assistant's configuration for it.

        Fails closed: any error loading the assistant config results in an
        empty allow-set, causing all platform tool calls to be rejected.
        """
        try:
            cache = self.get_assistant_cache()
            cfg = await cache.retrieve(assistant_id)
        except Exception as exc:
            logger.warning(
                "TOOL-ROUTER ▸ Failed to load assistant %s config for gating: %s. "
                "Failing closed — rejecting all platform tool calls.",
                assistant_id,
                exc,
            )
            return frozenset()

        allowed = set(authorised_tool_names(cfg.get("tools")))
        # And what a switch of the Assistant offers beside its tools array (INV-AUT-23).
        allowed |= switched_on_tool_names(cfg)

        # The coding tool's functions: only for a Run whose own snapshot declares the coding
        # tool (spec 016, INV-COD-01), which the engine read from the Run when it began.
        if getattr(self, "_coding", None):
            allowed |= CODING_TOOL_NAMES
            # And the two beside them that the Assistant has no function of its own for
            # (INV-COD-52, INV-COD-53).
            allowed |= coding_tool.engine_tools(self._coding)

        # The memory tools: only for a Run whose own memory may be written (spec 020), and
        # never in place of the Assistant's own function of the same name.
        memory = getattr(self, "_memory", None)
        if memory is not None and memory.writable:
            allowed |= agent_memory.TOOL_NAMES - set(
                tool_arguments.declared_parameters(cfg.get("tools"))
            )

        # A research worker is never allowed to write the scratchpad, whatever
        # its Assistant lists. The refusal in process_tool_calls says the same.
        if getattr(self, "_research_output_role", None) == "worker":
            allowed.discard("update_scratchpad")

        return frozenset(allowed)

    async def _declared_tool_parameters(self, assistant_id: str) -> Dict:
        """Function name -> parameters of each function the Assistant declares itself.

        An Assistant that cannot be read declares nothing: the gates fail closed on their own.
        """
        try:
            cfg = await self.get_assistant_cache().retrieve(assistant_id)
            return tool_arguments.declared_parameters(cfg.get("tools"))
        except Exception as exc:
            logger.warning(
                "TOOL-ROUTER ▸ Failed to read the parameters of assistant %s: %s",
                assistant_id,
                type(exc).__name__,
            )
            return {}

    def _argument_problem(
        self, name: str, args, declared: Dict, allowed: frozenset
    ) -> Optional[str]:
        """Why this call's arguments do not fit the tool it names, or None (INV-AUT-24).

        The coding tool checks its own calls, a coding Run's calls to the web and to MCP
        servers among them (INV-COD-50), and a call of the removed engineer delegation keeps
        its fixed answer (INV-AUT-22). A name that neither the Assistant nor the platform
        declares is left to the gates, which refuse it.
        """
        if name in CODING_TOOL_NAMES or name == "delegate_engineer_task":
            return None
        mcp = getattr(self, "_get_mcp_tool_executor", None)
        if getattr(self, "_coding", None) and (
            name in coding_outside.WEB_TOOLS or (mcp and mcp(name) is not None)
        ):
            return None
        if routed_on_condition(name, getattr(self, "_coding", None), allowed):
            # The names routed on a condition: the coding tool checks its own, and the
            # memory tools are held here to the platform's definitions.
            platform, parameters = True, agent_memory.parameters(name)
        else:
            platform = name in ROUTED_TOOL_NAMES
            parameters = declared.get(name)
            if parameters is None and platform:
                parameters = tool_arguments.PLATFORM_PARAMETERS.get(name)
        if parameters is None:
            return None
        return tool_arguments.argument_error(
            name, args, parameters, exact_strings=platform
        )

    async def _refuse_arguments(
        self,
        *,
        name: str,
        args,
        problem: str,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        tool_call_id: Optional[str],
        decision: Optional[Dict],
    ) -> None:
        """Record the refused call as a failed Action and tell the model what is wrong."""
        action_id = None
        try:
            # Never "pending": a client must not take it for a call it has to run.
            action = await self._native_exec.create_action(
                tool_name=name,
                run_id=run_id,
                tool_call_id=tool_call_id,
                function_args=args,
                decision=decision,
                status=StatusEnum.processing.value,
            )
            action_id = action.id
            await self._native_exec.update_action_status(
                action_id, StatusEnum.failed.value
            )
        except Exception as exc:
            logger.error(
                "TOOL-ROUTER ▸ Failed to record the refused call of %s: %s",
                name,
                type(exc).__name__,
            )
        try:
            await self._native_exec.submit_tool_output(
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                content=problem,
                action_id=action_id,
                is_error=True,
            )
        except Exception as exc:
            logger.error(
                "TOOL-ROUTER ▸ Failed to submit the refusal of %s: %s",
                name,
                type(exc).__name__,
            )

    @staticmethod
    def _refusal_text(name: str) -> str:
        """What the model is told when it names a routed tool that it may not call."""
        if name in CODING_TOOL_NAMES:
            # The names are the coding tool's (spec 016, research R1): say so, so that an
            # Assistant's own function of the same name is not a mystery.
            return (
                f"Error: the tool '{name}' is not available to this assistant. "
                "'terminal' and 'file_editor' belong to the coding tool, which this Run "
                "does not declare; a function of the Assistant cannot use these names. "
                "Do not attempt to call it again."
            )
        return (
            f"Error: the tool '{name}' is not available to this "
            f"assistant. It was not declared in the assistant's "
            f"tools configuration. Do not attempt to call it again."
        )

    # ------------------------------------------------------------------
    # Tool Processing & Dispatching (Level 3 Batch Enabled)
    # ------------------------------------------------------------------

    async def process_tool_calls(
        self,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        scratch_pad_thread: Optional[str] = None,
        tool_call_id: Optional[str] = None,
        *,
        model: str | None = None,
        api_key: str | None = None,
        provider_key_id: str | None = None,
        project_david_api_key: str | None = None,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator:
        """
        Orchestrates the execution of a detected batch of tool calls.
        Level 3: Iterates through the batch, propagating IDs for history linking.

        Platform tools are gated against the assistant's opted-in tools array;
        calls for undeclared platform tools are rejected with an error message
        back to the model.
        """
        logger.info("TOOL-ROUTER ▸ The scratchpad id: %s", scratch_pad_thread)
        logger.info("TOOL-ROUTER ▸ The Real OwnerID: %s", self._batfish_owner_user_id)

        batch = self.get_function_call_state()
        if not batch:
            return

        logger.info("TOOL-ROUTER ▸ Dispatching Turn Batch (%s total)", len(batch))

        # ------------------------------------------------------------------
        # Resolve the platform tools this assistant has opted into. A model
        # that fabricates a tool call for a platform tool it wasn't granted
        # (e.g. naming `code_interpreter` when the assistant only declared
        # `get_flight_times`) will be rejected here.
        # ------------------------------------------------------------------
        allowed_platform_tool_names = await self._resolve_allowed_platform_tool_names(
            assistant_id
        )
        declared_parameters = await self._declared_tool_parameters(assistant_id)
        refused_places: set = set()
        self._refused_places = refused_places

        # Neighbouring calls of a coding Run that only read run at the same time (INV-COD-44);
        # every other call, and one that has to pass a gate of its own, runs alone in its place.
        coding = getattr(self, "_coding", None)
        together = (
            coding_together.groups(batch, coding, self._coding_arguments)
            if coding
            and CODING_TOOL_NAMES <= allowed_platform_tool_names
            and not getattr(self, "_research_output_role", None)
            else {}
        )
        grouped = 0

        search_correction_pending = False
        for place, fc in enumerate(batch):
            if place < grouped:
                continue  # It ran with the calls before it.
            await self._native_exec.assert_execution_active(run_id)
            if place in together:
                members = together[place]
                grouped = place + len(members)
                logger.info(
                    "TOOL-ROUTER ▶ dispatching %s calls at the same time", len(members)
                )
                self._tools_called.extend(member.tool for member in members)
                async with aclosing(
                    self.handle_coding_calls_together(
                        members,
                        thread_id=thread_id,
                        run_id=run_id,
                        assistant_id=assistant_id,
                        decision=decision,
                    )
                ) as frames:
                    async for chunk in frames:
                        yield chunk
                continue
            name = fc.get("name")
            args = fc.get("arguments")
            current_call_id = tool_call_id or fc.get("id")

            if not name and decision:
                name = (
                    decision.get("tool")
                    or decision.get("function")
                    or decision.get("name")
                )
                if name and args is None:
                    args = fc

            if not name:
                logger.error(
                    "TOOL-ROUTER ▸ Failed to resolve tool name for item in batch."
                )
                continue

            # ----------------------------------------------------------
            # Reject platform tool calls the assistant has not opted into.
            # User-defined functions are not platform tools and are never
            # gated here — they fall through to _handover_to_consumer below.
            # ----------------------------------------------------------
            if self._is_platform_tool(name) and name not in allowed_platform_tool_names:
                reject_tool = True
            else:
                reject_tool = (
                    getattr(self, "_research_output_role", None) == "worker"
                    and name == "update_scratchpad"
                )
            if reject_tool:
                logger.warning(
                    "TOOL-ROUTER ▸ Rejecting unopted platform tool call: %s "
                    "(assistant=%s has not declared this tool in its tools array)",
                    name,
                    assistant_id,
                )
                try:
                    await self._native_exec.submit_tool_output(
                        thread_id=thread_id,
                        assistant_id=assistant_id,
                        tool_call_id=current_call_id,
                        content=self._refusal_text(name),
                        is_error=True,
                    )
                except Exception as exc:
                    logger.error(
                        "TOOL-ROUTER ▸ Failed to submit rejection for %s: %s",
                        name,
                        exc,
                    )
                continue

            problem = self._argument_problem(
                name, args, declared_parameters, allowed_platform_tool_names
            )
            if problem:
                logger.warning(
                    "TOOL-ROUTER ▸ Refused the arguments of %s (assistant=%s)",
                    name,
                    assistant_id,
                )
                refused_places.add(place)
                await self._refuse_arguments(
                    name=name,
                    args=args,
                    problem=problem,
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    tool_call_id=current_call_id,
                    decision=decision,
                )
                continue

            logger.info("TOOL-ROUTER ▸ scratchpad thread id: %s", scratch_pad_thread)
            if getattr(self, "_research_output_role", None):
                if search_correction_pending and name == "perform_web_search":
                    # The model has not seen the corrective response yet.
                    # Reject the rest of this batch's searches without treating
                    # them as a second decision to ignore the correction.
                    admission = {"allowed": False, "reason": "search_requires_read"}
                else:
                    admission = await self._native_exec.research_control(
                        run_id,
                        operation="tool",
                        tool_name=name,
                        arguments=args,
                        call_id=current_call_id,
                    )
                if getattr(self, "_research_finalizing", False) or not admission.get(
                    "allowed"
                ):
                    reason = admission.get("reason") or "synthesis"
                    if (
                        reason == "search_requires_read"
                        and not admission.get("closed")
                        and not getattr(self, "_research_finalizing", False)
                        and not getattr(self, "_research_force_synthesis", False)
                    ):
                        search_correction_pending = True
                        feedback = (
                            "Search limit reached: read a relevant result with "
                            "read_web_page before searching again. Search snippets "
                            "are not verified evidence."
                        )
                    else:
                        self._research_force_synthesis = True
                        feedback = "Research tool unavailable: " + str(reason)
                    logger.warning(
                        "RESEARCH_TOOL_BLOCKED run=%s tool=%s reason=%s",
                        run_id,
                        name,
                        reason,
                    )
                    await self._native_exec.submit_tool_output(
                        thread_id=thread_id,
                        assistant_id=assistant_id,
                        tool_call_id=current_call_id,
                        content=feedback,
                        is_error=True,
                    )
                    continue
            logger.info("TOOL-ROUTER ▶ dispatching: %s (ID: %s)", name, current_call_id)
            self._tools_called.append(name)

            # ----------------------------------------------------------
            # A coding Run's call to the web goes the way of its other calls
            # (spec 016, INV-COD-49 to 51)
            # ----------------------------------------------------------
            if getattr(self, "_coding", None) and name in coding_outside.WEB_TOOLS:
                async for chunk in self.handle_web_call(
                    name,
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            # ----------------------------------------------------------
            # Platform tools — explicit routing
            # ----------------------------------------------------------
            elif name == "code_interpreter":
                async for chunk in self.handle_code_interpreter_action(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            elif name == "computer":
                async for chunk in self.handle_shell_action(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            elif name == "file_search":
                async with aclosing(
                    self.handle_file_search(
                        thread_id=thread_id,
                        run_id=run_id,
                        assistant_id=assistant_id,
                        arguments_dict=args,
                        tool_call_id=current_call_id,
                        decision=decision,
                    )
                ) as search_stream:
                    async for chunk in search_stream:
                        yield chunk

            elif name == "read_web_page":
                async for chunk in self.handle_read_web_page(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            elif name == "scroll_web_page":
                async for chunk in self.handle_scroll_web_page(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            elif name == "search_web_page":
                async for chunk in self.handle_search_web_page(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            elif name == "perform_web_search":
                async for chunk in self.handle_perform_web_search(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            # ----------------------------------------------------------
            # Delegation / deep research / memory tools
            # ----------------------------------------------------------
            elif name == "delegate_research_task":
                async with aclosing(
                    self.handle_delegate_research_task(
                        thread_id=thread_id,
                        run_id=run_id,
                        assistant_id=assistant_id,
                        arguments_dict=args,
                        tool_call_id=current_call_id,
                        decision=decision,
                        inference_api_key=None if provider_key_id else api_key,
                        provider_key_id=provider_key_id,
                        project_david_api_key=project_david_api_key,
                    )
                ) as delegation:
                    async for chunk in delegation:
                        yield chunk

            elif name == "delegate_engineer_task":
                async for chunk in self.handle_delegate_engineer_task(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            elif name == "read_scratchpad":
                async for chunk in self.handle_read_scratchpad(
                    thread_id=thread_id,
                    scratch_pad_thread=scratch_pad_thread,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            elif name == "update_scratchpad":
                async for chunk in self.handle_update_scratchpad(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            elif name == "append_scratchpad":
                async for chunk in self.handle_append_scratchpad(
                    thread_id=thread_id,
                    scratch_pad_thread=scratch_pad_thread,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            # ----------------------------------------------------------
            # The coding tool (spec 016): the Run's gVisor session
            # ----------------------------------------------------------
            elif name == "terminal":
                async for chunk in self.handle_terminal(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            elif name == "file_editor":
                async for chunk in self.handle_file_editor(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            # The names routed on a condition of the Run (``CONDITIONAL_TOOL_NAMES``): a
            # skill of the repository and the task list (INV-COD-52, INV-COD-53), and below
            # them explorers. For any other Run the name stays the Assistant's own.
            elif name == coding_tool.INVOKE_SKILL and routed_on_condition(
                name, coding, allowed_platform_tool_names
            ):
                async for chunk in self.handle_invoke_skill(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            elif name == coding_tool.TASK_TRACKER and routed_on_condition(
                name, coding, allowed_platform_tool_names
            ):
                async for chunk in self.handle_task_tracker(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            # Memory across sessions (spec 020): a Run whose memory may be written.
            elif name in agent_memory.TOOL_NAMES and routed_on_condition(
                name, coding, allowed_platform_tool_names
            ):
                async for chunk in self.handle_memory_call(
                    name,
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=args,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

            # Explorer sub-runs (spec 016 T081): only for a Run whose own snapshot declares
            # them.
            elif name == coding_explore.TOOL and routed_on_condition(
                name, coding, allowed_platform_tool_names
            ):
                async with aclosing(
                    self.handle_explore(
                        thread_id=thread_id,
                        run_id=run_id,
                        assistant_id=assistant_id,
                        arguments_dict=args,
                        tool_call_id=current_call_id,
                        decision=decision,
                        model=model,
                        api_key=None if provider_key_id else api_key,
                        provider_key_id=provider_key_id,
                        project_david_api_key=project_david_api_key,
                    )
                ) as exploring:
                    async for chunk in exploring:
                        yield chunk

            # ----------------------------------------------------------
            # Consumer tools — handover to SDK
            # ----------------------------------------------------------
            else:
                async for chunk in self._handover_to_consumer(
                    thread_id=thread_id,
                    assistant_id=assistant_id,
                    content=fc,
                    run_id=run_id,
                    tool_call_id=current_call_id,
                    decision=decision,
                ):
                    yield chunk

        logger.info("TOOL-ROUTER ▸ Batch dispatch Turn complete.")
