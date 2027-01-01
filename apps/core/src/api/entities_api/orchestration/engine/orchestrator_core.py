"""
orchestrator_core.py
src/api/entities_api/orchestration/engine/orchestrator_core.py

The root orchestration class.

AssistantCacheMixin owns assistant-cache resolution.

Execution ledger:
- One durable supervisor actor slot per root Run epoch.
- Assistant identity restored across inference turns and SDK continuations.
- No supervisor deletion during nonterminal SDK handoff.
- Terminal cleanup records actor retirement before Assistant soft-deletion.

Agent Harness (specs/014-agent-harness):
- A Run that was created in Agent Mode holds a harness session while this engine executes it:
  a lease on its newest execution attempt, a record of every turn, Action and checkpoint in the
  execution ledger, and a fence that stops a worker that a newer attempt superseded.
- Ordinary chat gets no session and nothing in this loop differs for it.
- The session adds no tool path and no provider call: tools and providers are what they were.

Coding tool (specs/016-coding-agent, phase 2a):
- An Agent Mode Run whose own snapshot declares the coding tool (``self._coding``, read once per
  call from the Run) is offered ``terminal`` and ``file_editor`` and may call them; any other
  Run is offered nothing new and is refused both names by the gate that exists.
- A reply that its completion budget cut off executes none of its tool calls (INV-COD-11), on
  every worker: the turn's finish reason comes from ``_provider_deltas`` or from the frame that
  a worker passes on (``_note_provider_finish``). One that called no tool does not end the Run:
  the model is asked again, and told why (INV-COD-39). A reply that began a call which nobody can
  read does not end it either, and none of its other calls runs.
- A coding Run whose model call failed for a passing reason asks its model again: up to three times
  in a row while nothing of an answer has come (the provider was away), and once in a row after a
  reply that came and is of no use, because that one is paid for (INV-COD-36).
- Every worker asks ``_judge_turn`` what to do with a turn whose stream has ended, before it saves
  anything, and raises what fails: how a Run ends is decided here (INV-RUN-10).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from abc import ABC, abstractmethod
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Dict, List, NamedTuple, Optional, Union
from urllib.parse import urldefrag

from anyio import CancelScope
from projectdavid import StreamEvent
from projectdavid_common.validation import StatusEnum

from src.api.entities_api.cache.assistant_cache import AssistantCache
from src.api.entities_api.clients.call_faults import (
    BillingFault,
    BrokenAnswer,
    UnreadCall,
    WithheldAnswer,
    broke_off,
    is_passing,
    not_whole,
)
from src.api.entities_api.clients.inference_accounting_context import (
    bind_accounting_harness,
    bind_accounting_supervisor,
    inference_accounting_turn,
)
from src.api.entities_api.constants.platform import PLATFORM_TOOLS
from src.api.entities_api.dependencies import get_redis_sync
from src.api.entities_api.harness.errors import HarnessBusy, HarnessFenced
from src.api.entities_api.harness.session import RECOVERED
from src.api.entities_api.harness.session import open_session as open_harness_session
from src.api.entities_api.orchestration.mixins.assistant_cache_mixin import (
    AssistantCacheMixin,
)
from src.api.entities_api.orchestration.mixins.code_interpreter_mixin import (
    CodeInterpreterMixin,
)
from src.api.entities_api.orchestration.mixins.coding_check_mixin import (
    CodingCheckMixin,
)
from src.api.entities_api.orchestration.mixins.coding_mixin import CodingMixin
from src.api.entities_api.orchestration.mixins.condensation_mixin import (
    CondensationMixin,
)
from src.api.entities_api.orchestration.mixins.consumer_tool_handlers_mixin import (
    ConsumerToolHandlersMixin,
)
from src.api.entities_api.orchestration.mixins.context_mixin import ContextMixin
from src.api.entities_api.orchestration.mixins.json_utils_mixin import JsonUtilsMixin
from src.api.entities_api.orchestration.mixins.memory_mixin import (
    MemoryMixin,
    memory_status,
)
from src.api.entities_api.orchestration.mixins.platform_tool_handlers_mixin import (
    PlatformToolHandlersMixin,
)
from src.api.entities_api.orchestration.mixins.service_registry_mixin import (
    ServiceRegistryMixin,
)
from src.api.entities_api.orchestration.mixins.shell_execution_mixin import (
    ShellExecutionMixin,
)
from src.api.entities_api.orchestration.mixins.streaming_mixin import StreamingMixin
from src.api.entities_api.orchestration.mixins.tool_routing_mixin import (
    ToolRoutingMixin,
)
from src.api.entities_api.platform_tools.delegated_model_map.delegation_model_map import (
    get_delegated_model,
)
from src.api.entities_api.services import coding_progress, coding_together, coding_tool
from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.utilities.assistant_manager import AssistantManager
from src.api.entities_api.utilities.deadlines import before_deadline
from src.api.entities_api.utilities.safe_errors import (
    BILLING_AWAY,
    EMPTY_REPLY,
    MODEL_AWAY,
    REPLY_BROKEN,
    REPLY_CUT_OFF,
    REPLY_WITHHELD,
    RESEARCH_NOT_AVAILABLE,
    RUN_ALREADY_EXECUTING,
    RUN_FAILED,
    RUN_SUPERSEDED,
    STREAM_FAILED,
    InsufficientManagedCredit,
    OutputLimitExceeded,
    SafeError,
    fail_run,
    public_text,
    terminal_error_code,
)

logger = logging.getLogger(__name__)

# A reply that is of no use is paid for all the same, so a Run asks for only one more in a row and
# then fails. For every Run that is a reply that says nothing and calls nothing (PI-13), and for a
# coding Run also one that broke off (INV-COD-36) or was cut off (INV-COD-11, INV-COD-39).
LOST_REPLY_RETRIES = 1

# A coding Run whose model call failed for a passing reason before a reply began asks again: how many
# seconds it waits before each further try in a row, after which the failure ends the Run
# (INV-COD-36). After a reply that broke off it waits as before the first of them.
CALL_FAULT_WAITS = (1, 5, 20)


class TurnEnd(NamedTuple):
    """What a worker does with a model turn whose stream has ended (``_judge_turn``)."""

    #: What the model said goes into the thread.
    kept: bool
    #: The Run takes the status that the turn gives it (it waits for its calls, or it is
    #: completed), and the client is told when that was the last. When not, the Run stays in
    #: progress and the engine asks the model again.
    ends: bool


@dataclass
class StreamState:
    """Mutable state during streaming."""

    accumulated: str = ""
    assistant_reply: str = ""
    reasoning_reply: str = ""
    decision_buffer: str = ""
    plan_buffer: str = ""
    current_block: str | None = None


def _what_failed(fault: Exception) -> str:
    """The fixed words for a coding Run whose model's last call failed with ``fault``, one that another
    call might not have met."""
    if isinstance(fault, BillingFault):
        return BILLING_AWAY
    if isinstance(fault, WithheldAnswer):
        return REPLY_WITHHELD
    return REPLY_BROKEN if isinstance(fault, BrokenAnswer) else MODEL_AWAY


def _holds_words(chunk: Any) -> bool:
    """Whether a worker's frame shows the client words of the model's reply."""
    return isinstance(chunk, str) and '"type": "content"' in chunk


def _blank_line(run_id: str) -> str:
    """The frame that parts a reply which the model is asked for again from the next one: a client
    has shown the words of the first, and writes those of the next right behind them."""
    return json.dumps({"type": "content", "content": "\n\n", "run_id": run_id})


def _should_handoff_to_sdk_user_tool(
    *,
    tool_name: Optional[str],
    platform_tools: Any,
    mcp_executor: Any,
    authorized_consumer_tool_names: frozenset[str],
) -> bool:
    """
    Only authorized SDK consumer tools may trigger an SDK handoff.

    Unknown or hallucinated tool names remain inside Core so their
    persisted rejection can drive another inference turn.
    """
    return bool(
        tool_name
        and tool_name not in platform_tools
        and mcp_executor is None
        and tool_name in authorized_consumer_tool_names
    )


class OrchestratorCore(
    ServiceRegistryMixin,
    AssistantCacheMixin,
    JsonUtilsMixin,
    ContextMixin,
    ToolRoutingMixin,
    PlatformToolHandlersMixin,
    ConsumerToolHandlersMixin,
    StreamingMixin,
    CodeInterpreterMixin,
    ShellExecutionMixin,
    CodingMixin,
    CodingCheckMixin,
    CondensationMixin,
    MemoryMixin,
    ABC,
):
    def __init__(
        self,
        *,
        assistant_id: str | None = None,
        thread_id: str | None = None,
        redis=None,
        base_url: str | None = None,
        api_key: str | None = None,
        assistant_cache_service: Optional[AssistantCache] = None,
        **extra,
    ) -> None:
        self.is_deep_research = None
        self._scratch_pad_thread = None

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

        self._current_tool_call_id: Optional[str] = None
        self._decision_payload: Any = None

        # Ledger references are request-scoped; the database is durable.
        self._ledger_epoch_id: Optional[str] = None
        self._ledger_actor_id: Optional[str] = None
        self._active_run_id: Optional[str] = None

    tool_response: Optional[bool] = None
    function_call: Optional[dict] = None
    _cancelled: bool = False
    code_mode: bool = False
    # Set by a worker when its last model turn ended with no reply and no tool call.
    _empty_turn: bool = False
    # Why a coding Run goes on after its last model turn, of which nothing is kept (INV-COD-39): one
    # of the reasons in ``coding_tool.TEXTS_GOES_ON``, or None.
    _goes_on: Optional[str] = None
    # How many tool calls the last model turn began, those that nobody can read among them.
    _calls_begun: int = 0

    # ------------------------------------------------------------------
    # Abstract provider interface
    # ------------------------------------------------------------------

    @abstractmethod
    def _get_client_instance(self, api_key: str):
        """Return the provider-specific client."""
        pass

    @abstractmethod
    def _execute_stream_request(self, client, payload: dict) -> Any:
        """Execute the provider-specific streaming request."""
        pass

    @abstractmethod
    async def stream(
        self,
        thread_id: str,
        message_id: str,
        run_id: str,
        assistant_id: str,
        model: Any,
        *,
        force_refresh: bool = False,
        stream_reasoning: bool = False,
        api_key: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """Provider-specific streaming implementation."""
        yield ""

    # ------------------------------------------------------------------
    # Assistant configuration
    # ------------------------------------------------------------------

    async def load_assistant_config(self):
        if not self.assistant_config and self.assistant_id:
            self.assistant_config = (
                await self.assistant_cache.retrieve(self.assistant_id) or {}
            )
            logger.debug(f"Loaded config for {self.assistant_id}")

    # ------------------------------------------------------------------
    # Durable role-based supervisor identity
    # ------------------------------------------------------------------

    async def _handle_role_based_identity_swap(
        self,
        requested_model: Any,
        *,
        run_id: Optional[str] = None,
    ) -> None:
        """
        Resolve one supervisor identity per root-Run execution epoch.

        The ledger is authoritative across provider turns and SDK
        continuations.

        A previously activated actor is reused. If its Assistant has
        been deleted or become unavailable, fail rather than silently
        assigning a different identity to the same actor.
        """
        is_engineer_active = bool(getattr(self, "is_engineer", False))

        if self.is_deep_research and is_engineer_active:
            logger.error(
                "CRITICAL: Assistant configured with BOTH Deep Research "
                "and Engineer. Defaulting to Engineer."
            )
            self.is_deep_research = False

        if not self.is_deep_research and not is_engineer_active:
            return

        user_id = getattr(self, "_run_user_id", None)

        if not user_id:
            raise RuntimeError(
                "Supervisor reservation requires the authenticated " "Run owner."
            )

        # Older provider streams call this method without run_id.
        # Resolve only from the current process_conversation invocation;
        # never fall back to an assistant or cross-run identity.
        active_run_id = self._active_run_id
        if run_id is not None and active_run_id is not None and run_id != active_run_id:
            raise RuntimeError("Supervisor reservation run_id differs from active Run.")
        if run_id is None:
            run_id = active_run_id
        if not run_id:
            raise RuntimeError("Supervisor reservation requires run_id.")

        role = "research_supervisor" if self.is_deep_research else "senior_engineer"

        reservation = await self._native_exec.reserve_execution_actor(
            run_id=run_id,
            slot="supervisor",
            execution_role=role,
            ephemeral=True,
        )

        epoch = reservation["epoch"]
        actor = reservation["actor"]

        self._ledger_epoch_id = epoch["id"]
        self._ledger_actor_id = actor["id"]

        if epoch["run_id"] != run_id or epoch["root_run_id"] != run_id:
            raise RuntimeError("Supervisor identity swap is only valid for a root Run.")

        if actor["state"] == "retired":
            raise RuntimeError(
                "Execution actor was retired; a new execution " "attempt is required."
            )

        assistant_manager = AssistantManager()
        supervisor_id = actor.get("assistant_id_snapshot")

        if supervisor_id:
            # Existing epoch: restore the recorded identity.
            ephemeral_lead = await self._native_exec.retrieve_assistant(supervisor_id)

            if (
                not ephemeral_lead
                or getattr(
                    ephemeral_lead,
                    "deleted_at",
                    None,
                )
                is not None
            ):
                raise RuntimeError(
                    "Previously recorded supervisor Assistant is "
                    "unavailable; explicit epoch recovery is required."
                )

            logger.info(
                "ORCHESTRATOR ▸ Reusing supervisor %s (epoch=%s)",
                supervisor_id,
                epoch["id"],
            )

        else:
            # No Assistant identity has yet been attached to this slot.
            # Assistant creation happens before ledger activation.
            #
            # A concurrent creator could win the write-once activation.
            # If that happens, reconcile to the winning identity.

            if role == "research_supervisor":
                ephemeral_lead = (
                    await assistant_manager.create_ephemeral_research_supervisor(
                        user_id=user_id
                    )
                )
            else:
                ephemeral_lead = (
                    await assistant_manager.create_ephemeral_senior_engineer(
                        user_id=user_id
                    )
                )

            try:
                activated = await self._native_exec.activate_execution_actor(
                    actor_id=actor["id"],
                    assistant_id=ephemeral_lead.id,
                    model=(
                        requested_model
                        if role == "research_supervisor"
                        else getattr(ephemeral_lead, "model", None)
                    ),
                )

                recorded_id = activated["assistant_id_snapshot"]

            except Exception:
                # Activation may have committed before its response
                # failed, or another process may have activated first.
                #
                # Read the durable identity before attempting cleanup.

                try:
                    refreshed = await self._native_exec.reserve_execution_actor(
                        run_id=run_id,
                        slot="supervisor",
                        execution_role=role,
                        ephemeral=True,
                    )

                    recorded_id = refreshed["actor"].get("assistant_id_snapshot")

                except Exception:
                    logger.warning(
                        "ORCHESTRATOR ▸ Unable to reconcile supervisor "
                        "activation for epoch %s; preserving Assistant "
                        "%s for operator recovery.",
                        epoch["id"],
                        ephemeral_lead.id,
                    )
                    raise

                if not recorded_id:
                    logger.error(
                        "ORCHESTRATOR ▸ Supervisor activation unresolved "
                        "for epoch %s; Assistant %s requires "
                        "reconciliation.",
                        epoch["id"],
                        ephemeral_lead.id,
                    )
                    raise RuntimeError(
                        "Supervisor activation did not persist " "an identity."
                    )

            if recorded_id != ephemeral_lead.id:
                # The other creator won. Delete only our losing
                # Assistant, never the identity recorded in the ledger.
                try:
                    await assistant_manager.delete_assistant(
                        assistant_id=ephemeral_lead.id,
                        user_id=user_id,
                        permanent=True,
                    )
                except Exception as cleanup_exc:
                    logger.warning(
                        "ORCHESTRATOR ▸ Losing supervisor cleanup " "failed: %s",
                        cleanup_exc,
                    )

                ephemeral_lead = await self._native_exec.retrieve_assistant(recorded_id)

                if (
                    not ephemeral_lead
                    or getattr(
                        ephemeral_lead,
                        "deleted_at",
                        None,
                    )
                    is not None
                ):
                    raise RuntimeError("Winning supervisor Assistant is not available.")

            logger.info(
                "ORCHESTRATOR ▸ Supervisor identity activated: %s "
                "(epoch=%s, role=%s)",
                recorded_id,
                epoch["id"],
                role,
            )

        # Apply the identity only after resolving its durable snapshot.
        self.assistant_id = ephemeral_lead.id
        self.ephemeral_supervisor_id = ephemeral_lead.id
        bind_accounting_supervisor(
            run_id=run_id,
            owner_user_id=user_id,
            epoch_id=epoch["id"],
            actor_id=actor["id"],
            assistant_id=ephemeral_lead.id,
        )

        # Reload the supervisor's own prompt and tool configuration.
        self.assistant_config = {}
        await self._ensure_config_loaded()

        self._delegation_model = get_delegated_model(requested_model=requested_model)

    # ------------------------------------------------------------------
    # Chunk accumulation
    # ------------------------------------------------------------------

    def _handle_chunk_accumulation(
        self,
        chunk: Dict[str, Any],
        current_block: str | None,
        accumulated: str,
        assistant_reply: str,
        decision_buffer: str = "",
    ) -> tuple[str | None, str, str, str, bool]:
        ctype = chunk.get("type")
        ccontent = chunk.get("content") or ""
        should_skip = False

        if ctype == "content":
            if current_block:
                accumulated += f"</{current_block}>"
                current_block = None
            assistant_reply += ccontent
            accumulated += ccontent

        elif ctype == "call_arguments":
            # An empty piece says only that more of a call is on its way.
            if ccontent and current_block != "fc":
                if current_block:
                    accumulated += f"</{current_block}>"
                accumulated += "<fc>"
                current_block = "fc"
            accumulated += ccontent
            should_skip = True

        elif ctype == "tool_call":
            # The stream normaliser reports a call when the call's closing tag arrives.
            # Close its block, so that a next call opens its own: two calls written
            # back to back would otherwise share one <fc> block that the parser cannot
            # split, and both would be lost.
            if current_block == "fc":
                accumulated += "</fc>"
                current_block = None

        elif ctype == "reasoning":
            if current_block != "think":
                if current_block:
                    accumulated += f"</{current_block}>"
                accumulated += "<think>"
                current_block = "think"
            accumulated += ccontent

        elif ctype == "plan":
            if current_block != "plan":
                if current_block:
                    accumulated += f"</{current_block}>"
                accumulated += "<plan>"
                current_block = "plan"
            accumulated += ccontent

        elif ctype == "decision":
            if current_block != "decision":
                if current_block:
                    accumulated += f"</{current_block}>"
                accumulated += "<decision>"
                current_block = "decision"
            accumulated += ccontent
            decision_buffer += ccontent

        return (
            current_block,
            accumulated,
            assistant_reply,
            decision_buffer,
            should_skip,
        )

    def _update_stream_state(
        self,
        chunk: dict,
        state: StreamState,
    ) -> None:
        ctype = chunk.get("type")
        ccontent = chunk.get("content") or ""

        if ctype == "content":
            if state.current_block == "fc":
                state.accumulated += "</fc>"
            elif state.current_block == "think":
                state.accumulated += "</think>"
            elif state.current_block == "plan":
                state.accumulated += "</plan>"

            state.current_block = None
            state.assistant_reply += ccontent
            state.accumulated += ccontent

        elif ctype == "call_arguments":
            if ccontent and state.current_block != "fc":
                if state.current_block == "think":
                    state.accumulated += "</think>"
                elif state.current_block == "plan":
                    state.accumulated += "</plan>"

                state.accumulated += "<fc>"
                state.current_block = "fc"

            state.accumulated += ccontent

        elif ctype == "tool_call":
            # As in _handle_chunk_accumulation: a finished call closes its block.
            if state.current_block == "fc":
                state.accumulated += "</fc>"
                state.current_block = None

        elif ctype == "reasoning":
            if state.current_block != "think":
                if state.current_block == "fc":
                    state.accumulated += "</fc>"
                elif state.current_block == "plan":
                    state.accumulated += "</plan>"

                state.accumulated += "<think>"
                state.current_block = "think"

            state.reasoning_reply += ccontent

        elif ctype == "plan":
            if state.current_block != "plan":
                if state.current_block == "fc":
                    state.accumulated += "</fc>"
                elif state.current_block == "think":
                    state.accumulated += "</think>"

                state.accumulated += "<plan>"
                state.current_block = "plan"

            state.plan_buffer += ccontent
            state.accumulated += ccontent

        elif ctype == "decision":
            state.decision_buffer += ccontent

            if state.current_block == "fc":
                state.accumulated += "</fc>"
            elif state.current_block == "think":
                state.accumulated += "</think>"
            elif state.current_block == "plan":
                state.accumulated += "</plan>"

            state.current_block = "decision"

    def _note_provider_finish(self, chunk: Any) -> None:
        """Keep what the normaliser's last frame says of a turn whose worker passes it on: its
        finish reason and how many calls it began.

        ``_provider_deltas`` keeps them for the workers that read the stream through it; the
        workers that read the normaliser themselves pass the frame on instead, so the engine
        reads it here, and the cut-off rule holds whatever the worker (INV-COD-11).
        """
        if not isinstance(chunk, str) or '"provider_finish"' not in chunk:
            return
        try:
            frame = json.loads(chunk)
        except ValueError:
            return
        if isinstance(frame, dict) and frame.get("type") == "provider_finish":
            self._provider_finish_reason = frame.get("reason")
            self._calls_begun = frame.get("calls") or 0

    def _flag_empty_turn(self, run_id: str, reply: str, tool_calls_batch: Any) -> bool:
        """
        Report a model turn that ended with no reply and no tool call.

        A worker asks this once its stream has ended, with the visible reply of
        the turn and the tool calls that it parsed. Reasoning alone, a stream
        with nothing in it and a reply of white space are all empty: the user
        has nothing to read and nothing is waiting to run.

        The worker then saves nothing, so nothing reaches the thread or its
        history, and does not complete the run. ``process_conversation`` asks
        the model once more and fails the run in fixed words if that turn ends
        empty too. The engine's own research branch judges the turns of a
        research role, so those are never flagged here.
        """
        if tool_calls_batch or reply.strip():
            return False

        if getattr(self, "_core_owns_research_output", False) and getattr(
            self, "_research_output_role", None
        ):
            return False

        self._empty_turn = True
        logger.warning(
            "EMPTY_TURN ▸ run=%s model=%s finish_reason=%r: the turn ended with "
            "no reply and no tool call",
            run_id,
            getattr(self, "_inference_model", None),
            getattr(self, "_provider_finish_reason", None),
        )
        return True

    def _judge_turn(self, run_id: str, reply: str, tool_calls_batch: Any) -> TurnEnd:
        """
        What the worker does with a model turn whose stream has ended.

        Every worker asks this once, with the visible reply of the turn and the tool calls that
        it parsed, before it saves anything. A turn without a reply and without a call is no turn
        of any Run (``_flag_empty_turn``).

        A coding Run goes on for as long as its model calls tools, and the first reply without a
        call ends it. So for a coding Run the finish reason is asked first:

        - a reply that is only a part of one is a call that failed, whatever came with it: a call
          in it is not executed and its words are not kept (INV-COD-36);
        - a reply that the limit of output tokens cut off before it called a tool says nothing of
          the end of the task. Nothing of it is kept, and the Run goes on (INV-COD-39). With a
          call it goes to the engine, which refuses the call (INV-COD-11);
        - a reply that began more calls than the worker could read lost one of them. Its model would
          wait for a result that nobody owes it, or take the command as done, and a reply that
          seems to call no tool would end the Run. Nothing of it is kept or run (INV-COD-39).

        A whole reply without a call would end the Run. When the Run may have changed its workspace,
        the engine keeps the reply and looks at the change first (``_check_work``, INV-COD-41).
        """
        if getattr(self, "_coding", None):
            reason = getattr(self, "_provider_finish_reason", None)
            if broke_off(reason):
                raise not_whole(reason)
            if reason == "length":
                if not tool_calls_batch:
                    self._goes_on = coding_tool.CUT_OFF
                    return TurnEnd(kept=False, ends=False)
                return TurnEnd(kept=True, ends=True)
            if self._calls_begun > len(tool_calls_batch or ()):
                self._goes_on = coding_tool.UNREAD_CALL
                return TurnEnd(kept=False, ends=False)
        if self._flag_empty_turn(run_id, reply, tool_calls_batch):
            return TurnEnd(kept=False, ends=False)
        if (
            getattr(self, "_coding", None)
            and not tool_calls_batch
            and self._keep_for_check(reply)
        ):
            return TurnEnd(kept=False, ends=False)
        return TurnEnd(kept=True, ends=True)

    def _ask_for_another_reply(self) -> bool:
        """
        Whether the Run may ask for one more reply after one that is of no use.

        Whoever pays for the Run's calls pays for such a reply too, and so for at most one further
        one in a row, whatever was wrong with each and whatever failed in between: only a reply
        that is of use begins the count anew. Behind the last step there is none for another reply.
        """
        if self._last_step or self._lost_replies >= LOST_REPLY_RETRIES:
            return False
        self._lost_replies += 1
        return True

    def _wait_before_asking_again(self, fault: Exception) -> Optional[int]:
        """
        How long a coding Run waits before it asks its model again after ``fault``; None ends it.

        A task is many calls, one after another, so one answer that broke off must not end the
        work of all the calls before it (INV-COD-36). Only a fault that the next call may not
        meet is asked again (``clients/call_faults.py``), only so many times in a row and only while
        the Run has steps: a refusal, a cancel, a wrong setting and a fault of our own end the Run as
        they always did.
        """
        if not self._coding or self._last_step or not is_passing(fault):
            return None
        if isinstance(fault, BrokenAnswer):
            if not self._ask_for_another_reply():
                return None
            return 0 if isinstance(fault, UnreadCall) else CALL_FAULT_WAITS[0]
        if self._call_faults >= len(CALL_FAULT_WAITS):
            return None
        self._call_faults += 1
        return CALL_FAULT_WAITS[self._call_faults - 1]

    async def _pause(self, run_id: str, seconds: int) -> None:
        """Wait, but no longer than the Run may be executed: a cancel ends the wait."""
        for _ in range(seconds):
            await asyncio.sleep(1)
            await self._native_exec.assert_execution_active(run_id)

    async def _was_cancelled(self, run_id: str) -> bool:
        """Whether the Run was cancelled. Where nobody can say so, it was not."""
        try:
            run = await self._native_exec.retrieve_run(run_id)
        except Exception:
            return False
        return run.status == StatusEnum.cancelled.value

    # ------------------------------------------------------------------
    # Assistant configuration loading
    # ------------------------------------------------------------------

    async def _ensure_config_loaded(self):
        if not self.assistant_id:
            logger.warning("⚠️ Cannot load config: No assistant_id provided.")
            return

        try:
            config_loaded = False

            cached_data = await self.assistant_cache.retrieve(self.assistant_id)

            if cached_data:
                self.assistant_config = cached_data
                config_loaded = True

                logger.info(
                    f"✅ Config Loaded for {self.assistant_id} | "
                    f"AgentMode: "
                    f"{self.assistant_config.get('agent_mode')}"
                )

            else:
                logger.warning(
                    f"⚠️ Cache Miss for {self.assistant_id} — " f"fetching from source"
                )

                fresh_config = await self._fetch_assistant_config_from_db(
                    self.assistant_id
                )

                if fresh_config:
                    self.assistant_config = fresh_config
                    config_loaded = True

                    await self.assistant_cache.store(
                        self.assistant_id,
                        fresh_config,
                    )

                    logger.info(
                        f"✅ Config rehydrated from DB " f"for {self.assistant_id}"
                    )

                else:
                    logger.error(
                        f"❌ FATAL: No config found anywhere "
                        f"for {self.assistant_id}"
                    )

        except Exception as e:
            logger.error(f"❌ Error loading assistant config: {e}")

        if config_loaded:
            self.refresh_mcp_runtime_bindings(self.assistant_id)

    def _build_tool_structure(self, batch):
        structure = []

        for tool in batch:
            tool_id = tool.get("id") or (f"call_{uuid.uuid4().hex[:8]}")

            structure.append(
                {
                    "id": tool_id,
                    "type": "function",
                    "function": {
                        "name": tool.get("name"),
                        "arguments": (
                            json.dumps(tool.get("arguments", {}))
                            if isinstance(
                                tool.get("arguments"),
                                dict,
                            )
                            else tool.get("arguments")
                        ),
                    },
                }
            )

        return structure

    # ------------------------------------------------------------------
    # Recursive orchestration loop
    # ------------------------------------------------------------------

    async def process_conversation(
        self,
        thread_id: str,
        message_id: Optional[str],
        run_id: str,
        assistant_id: str,
        model: Any,
        api_key: Optional[str] = None,
        max_turns: int = 200,
        **kwargs,
    ) -> AsyncGenerator[Union[str, StreamEvent, Dict[str, Any]], None]:
        """
        Level 3 Recursive Orchestrator (Batch-Aware).

        Run lifecycle guarantees:
        - run_id: durable logical execution identity
        - started_at: written once
        - current_turn: durable across continuation boundaries
        - status: canonical transition through RunService
        - completed_at: derived from completed status
        - failed_at: derived from failed status
        - last_error: written before failure transition
        - incomplete_details: written on max-turn failure

        The execution ledger does not replace RunService.

        Agent Mode (spec 014): when the Run was created in Agent Mode the engine opens a
        harness session before the first turn and closes it when it stops executing. The
        session records each turn, Action and checkpoint, renews the Run's lease while this
        worker is alive and fences this worker out if a newer attempt takes the Run over.
        """

        self._scratch_pad_thread = None
        self._ledger_epoch_id = None
        self._ledger_actor_id = None
        self.ephemeral_supervisor_id = None
        self._active_run_id = run_id
        # Every tool message that this Run writes records it (INV-IAM-16).
        self._native_exec.run_id = run_id
        # The context builder resolves the effective role after the provider
        # has loaded the Assistant. Keep the turn policy request-scoped.
        self._research_turn_number = None
        # The Run's own settings, as its admission recorded them (INV-RUN-14).
        self._run_settings = {}
        self._research_turn_ceiling = max_turns
        self._research_turn_state_loaded = False
        self._research_turn_state_persisted = False
        self._research_finalizing = False
        self._research_output_role = None
        self._research_budget = None
        self._research_force_synthesis = False
        self._research_protocol_retries = 0
        self._research_candidate_text = ""
        self._research_synthesis_retries = 0
        self._research_synthesis_retry_pending = False
        self._research_synthesis_retry_reason = ""
        self._empty_turn = False
        self._goes_on = None
        self._call_faults = self._lost_replies = 0
        self._last_step = False
        # The time that the model is told, one for all the calls that follow (INV-RUN-08).
        self._run_clock = None
        # The coding tool's declaration from the Run's own snapshot (spec 016); set below,
        # once the harness has opened the Run's attempt.
        self._coding = None
        # The notes of the Run's end user, where its Assistant has memory (spec 020).
        self._memory = None
        # The places of a batch whose arguments the dispatcher refused (INV-AUT-24).
        self._refused_places = frozenset()
        # Condensation of a coding Run's context (spec 016 phase 3): the model and key that the
        # summary call uses, and what the previous call was sent.
        self._condensation_requested_model = model if isinstance(model, str) else None
        self._condensation_api_key = api_key
        self._condensation_sent = None
        self._condensation_until = None
        # Non-secret child-inference reference; do not forward to provider clients.
        provider_key_id = kwargs.pop("provider_key_id", None)

        _original_assistant_id = assistant_id

        # The call names its Assistant: the arbiter builds each worker without one, and what
        # follows (is this an Agent Mode Run?) is decided from that Assistant's settings.
        self.assistant_id = assistant_id
        await self._ensure_config_loaded()

        # Resume turn accounting from the durable Run.
        try:
            persisted_run = await self._native_exec.retrieve_run(run_id)

            turn_count = int(
                getattr(
                    persisted_run,
                    "current_turn",
                    0,
                )
                or 0
            )

            started_at = getattr(
                persisted_run,
                "started_at",
                None,
            )
            self._research_turn_state_loaded = True

        except Exception as lifecycle_exc:
            logger.warning(
                "ORCHESTRATOR ▸ Failed to hydrate persisted Run "
                "lifecycle (non-fatal): %s",
                lifecycle_exc,
            )

            turn_count = 0
            started_at = None

        # What the Run records for its model calls (INV-RUN-14). Without it the Assistant's
        # values apply.
        try:
            self._run_settings = await self._native_exec.run_settings_of(run_id)
        except Exception as settings_exc:
            logger.warning(
                "ORCHESTRATOR ▸ Failed to read the Run's settings (non-fatal): %s",
                settings_exc,
            )

        current_message_id = message_id

        clean_exit = False
        stream_failed = False
        harness = None

        try:
            # Agent Mode (spec 014). Ordinary chat gets no session: ``harness`` stays None and
            # every harness line below is skipped. The assistant's setting is read once per call
            # and only spares ordinary chat the database read that opening a session makes (an
            # Assistant switched off in the middle of a Run opens no session for the next call,
            # research M3); whether this Run is an Agent Mode Run is decided by its own snapshot
            # (``open_session``). A Run that another worker is executing is refused here,
            # before this engine touches anything.
            if self.assistant_config.get("agent_mode"):
                # A coding Run has the budget that its owner set, if they set one (INV-COD-38).
                max_turns = await run_tracked_sync(
                    coding_tool.step_budget, run_id, max_turns
                )
                self._research_turn_ceiling = max_turns
            opened = (
                await open_harness_session(run_id, budget=max_turns)
                if self.assistant_config.get("agent_mode")
                else None
            )
            if opened is not None:
                harness = opened.session
                self._native_exec.harness = harness
                harness.start_heartbeat()
                # The attempt's model calls are claimed under its harness actor: the usage
                # ledger verifies a root Run's calls under the actor its scope is bound to
                # (INV-INF-02; a supervisor that a role activates replaces the binding).
                bind_accounting_harness(
                    run_id=run_id,
                    owner_user_id=harness.owner_id,
                    epoch_id=harness.epoch_id,
                    actor_id=harness.actor_id,
                    assistant_id=harness.assistant_id,
                )
                # The coding tool exists only for an Agent Mode Run whose own snapshot
                # declares it (INV-COD-01): read from the Run, never from a request.
                self._coding = await run_tracked_sync(
                    coding_tool.load_run_declaration, run_id
                )
                if self._coding:
                    # The instruction block names the budget (INV-COD-38), and how many calls
                    # that only read run at the same time (INV-COD-44).
                    self._coding["steps"] = max_turns
                    self._coding["together"] = coding_together.limit()
                if self._coding and opened.superseded_attempt_id:
                    # The lost worker's sessions end with its attempt (INV-COD-05).
                    coding_tool.notify_sessions_closed(
                        run_id,
                        "attempt_superseded",
                        attempt_id=opened.superseded_attempt_id,
                    )
                # The durable turn counter: the Run's record, read above, may be behind it.
                turn_count = max(turn_count, harness.turn)
                if opened.kind == RECOVERED:
                    # A worker was lost mid-Action: the tools are not run again; the model
                    # and the ledger are told that their outcome is unknown.
                    authorized = await self._resolve_authorized_consumer_tool_names(
                        assistant_id
                    )
                    await harness.resolve_unresolved(
                        self._native_exec,
                        opened.unresolved,
                        is_client_tool=lambda name: _should_handoff_to_sdk_user_tool(
                            tool_name=name,
                            platform_tools=PLATFORM_TOOLS,
                            mcp_executor=self._get_mcp_tool_executor(name),
                            authorized_consumer_tool_names=authorized,
                        ),
                    )

            # A research report is judged by this engine, on the workers that leave it the
            # reply to store. On any other the Run is refused before a model is asked
            # (INV-RUN-15). An engineer's Assistant is no research Run.
            if self.assistant_config.get("deep_research") and not (
                getattr(self, "_core_owns_research_output", False)
                or self.assistant_config.get("is_engineer")
            ):
                raise SafeError(RESEARCH_NOT_AVAILABLE)

            # Memory across sessions (spec 020): read once per execution, so that every turn
            # shows the model the same notes. A Run without memory says why.
            self._memory = await self._load_memory(run_id)
            if self._memory is not None and not self._memory.active:
                yield memory_status(run_id, "off", reason=self._memory.off)

            while turn_count < max_turns or self._research_synthesis_retry_pending:
                await self._native_exec.assert_execution_active(run_id)
                self._research_synthesis_retry_pending = False
                turn_count += 1
                self._last_step = turn_count >= max_turns
                self._research_turn_number = turn_count
                if self._coding:
                    # Kept beside the calls that this turn makes (INV-COD-38).
                    self._coding["step"] = turn_count
                self._research_turn_state_persisted = False
                self._research_finalizing = False
                self._research_output_role = None

                logger.info(
                    f"ORCHESTRATOR ▸ Turn {turn_count} start " f"[Run: {run_id}]"
                )

                # ------------------------------------------------------
                # Persist durable turn lifecycle
                # ------------------------------------------------------

                # Admission is mandatory: do not dispatch a provider turn
                # if the durable status transition is rejected or unavailable.
                await self._native_exec.update_run_status(
                    run_id,
                    StatusEnum.in_progress.value,
                )

                try:
                    fields = {"current_turn": turn_count}

                    if started_at is None:
                        started_at = int(time.time())
                        fields["started_at"] = started_at
                    if self._run_clock is None:
                        # When the Run began; or the present, for one that goes on an hour or
                        # more later, once its client has answered.
                        now = int(time.time())
                        self._run_clock = started_at if now - started_at < 3600 else now

                    await self._native_exec.update_run_fields(
                        run_id,
                        **fields,
                    )
                    self._research_turn_state_persisted = True

                except Exception as lifecycle_exc:
                    logger.warning(
                        "ORCHESTRATOR ▸ Failed to write turn " "state (non-fatal): %s",
                        lifecycle_exc,
                    )

                if harness is not None:
                    await harness.turn_started(turn_count, StatusEnum.in_progress.value)

                # ------------------------------------------------------
                # Reset per-turn state
                # ------------------------------------------------------

                self.set_tool_response_state(False)
                self.set_function_call_state(None)
                self._current_tool_call_id = None
                self._pending_web_media_events = []
                self._empty_turn = False
                self._goes_on = None
                self._reply_to_check = None
                self._back_to_work = False
                # Each turn reports its own finish reason (the cut-off rule reads it) and calls.
                self._provider_finish_reason, self._calls_begun = None, 0
                # Whether the client was shown words of this turn.
                shown = False

                # ------------------------------------------------------
                # Inference turn
                # ------------------------------------------------------

                final_content_frames = []
                final_text_parts = []
                try:
                    async with (
                        inference_accounting_turn(),
                        aclosing(
                            self.stream(
                                thread_id=thread_id,
                                message_id=current_message_id,
                                run_id=run_id,
                                assistant_id=assistant_id,
                                model=model,
                                force_refresh=(turn_count > 1),
                                api_key=api_key,
                                **kwargs,
                            )
                        ) as provider_stream,
                    ):
                        async for chunk in provider_stream:
                            self._note_provider_finish(chunk)
                            # Research text from a tool-bearing turn is not a final
                            # answer. The opted-in adapters leave final persistence
                            # and completion to this loop.
                            if (
                                getattr(self, "_core_owns_research_output", False)
                                and self._research_output_role
                            ):
                                frame = (
                                    json.loads(chunk)
                                    if isinstance(chunk, str)
                                    else (
                                        chunk.model_dump()
                                        if hasattr(chunk, "model_dump")
                                        else chunk
                                    )
                                )
                                if isinstance(frame, dict):
                                    kind = frame.get("type")
                                    if kind == "content":
                                        content = frame.get("content")
                                        if isinstance(content, str):
                                            final_text_parts.append(content)
                                            final_content_frames.append(chunk)
                                        continue
                                    if kind in ("error", "failed") or (
                                        kind == "status"
                                        and frame.get("status") in ("failed", "error")
                                    ):
                                        raise SafeError(
                                            "Research provider stream failed"
                                        )
                                    if kind == "status" and frame.get("status") in (
                                        "complete",
                                        "completed",
                                    ):
                                        continue
                            if self._pending_web_media_events:
                                for event in self._web_media_before_completion(chunk):
                                    yield event
                            yield chunk
                            shown = shown or _holds_words(chunk)

                except coding_progress.Looping as looping:
                    # The Run only repeats itself: no further call is sent (INV-COD-54).
                    logger.warning(
                        "CODING ▸ [Run: %s] Turn %s: stopped after %d turns with nothing new",
                        run_id,
                        turn_count,
                        looping.turns,
                    )
                    async with aclosing(
                        self._stop_looping(looping, thread_id=thread_id, run_id=run_id)
                    ) as ending:
                        async for frame in ending:
                            yield frame
                    stream_failed = True
                    break

                except TimeoutError:
                    if not self._research_output_role:
                        raise
                    if not self._research_finalizing:
                        self._research_force_synthesis = True
                        current_message_id = None
                        continue
                    raise SafeError("Research synthesis deadline exceeded")
                except Exception as stream_exc:
                    if await self._was_cancelled(run_id):
                        # No failure: a worker that keeps the words of a reply that a cancel cut
                        # is refused the status that it writes behind them.
                        raise asyncio.CancelledError() from None

                    logger.error(
                        "ORCHESTRATOR ▸ [Run: %s] Turn %s stream failed: %s",
                        run_id,
                        turn_count,
                        stream_exc,
                        exc_info=True,
                    )

                    wait = self._wait_before_asking_again(stream_exc)
                    if wait is not None:
                        # The turn saved nothing, so the model is asked with the same context:
                        # a call of its own, with its own admission, and a turn of the budget.
                        if isinstance(stream_exc, UnreadCall):
                            # The worker refused the reply itself; only what was wrong is told.
                            self._coding.setdefault("went_on", []).append(
                                (turn_count, coding_tool.UNREAD_CALL)
                            )
                        logger.warning(
                            "ORCHESTRATOR ▸ [Run: %s] Turn %s: the model call failed (%s); "
                            "asking again in %d s (failed in a row: %d calls, %d replies)",
                            run_id,
                            turn_count,
                            type(stream_exc).__name__,
                            wait,
                            self._call_faults,
                            self._lost_replies,
                        )
                        if shown:
                            yield _blank_line(run_id)
                        await self._pause(run_id, wait)
                        continue

                    if self._coding and is_passing(stream_exc):
                        words = _what_failed(stream_exc)
                        raise SafeError(words) from stream_exc

                    authored = public_text(stream_exc, "")
                    await fail_run(self._native_exec, run_id, authored or RUN_FAILED)

                    stream_failed = True

                    err_code = terminal_error_code(stream_exc)
                    yield json.dumps(
                        {
                            "type": "error",
                            "content": (
                                authored
                                if isinstance(stream_exc, InsufficientManagedCredit)
                                else (
                                    f"Stream failure: {authored}"
                                    if authored
                                    else STREAM_FAILED
                                )
                            ),
                            **({"code": err_code} if err_code is not None else {}),
                            "run_id": run_id,
                        }
                    )

                    break

                reason = self._provider_finish_reason
                cut_off = bool(self._coding) and reason == "length"
                if not (cut_off or self._goes_on or self._empty_turn):
                    # A reply of use: the next call that fails has all its tries.
                    self._call_faults = self._lost_replies = 0

                if self._goes_on is not None:
                    if not self._ask_for_another_reply():
                        cut = self._goes_on == coding_tool.CUT_OFF
                        if cut:
                            raise OutputLimitExceeded(REPLY_CUT_OFF)
                        raise SafeError(REPLY_BROKEN)
                    # A coding Run's reply of which nothing is kept and that does not end the Run:
                    # the model is asked again, a turn of the budget, and its context says why
                    # (INV-COD-39).
                    logger.warning(
                        "ORCHESTRATOR ▸ [Run: %s] Turn %s is not kept and does not end "
                        "the Run: %s",
                        run_id,
                        turn_count,
                        self._goes_on,
                    )
                    self._coding.setdefault("went_on", []).append(
                        (turn_count, self._goes_on)
                    )
                    if shown:
                        yield _blank_line(run_id)
                    continue

                # ------------------------------------------------------
                # Determine whether the model produced tool calls
                # ------------------------------------------------------

                batch: List[Dict] = self.get_function_call_state()

                if self._research_finalizing and batch:
                    # Legacy/text providers can still emit tool requests even
                    # without schemas. Never dispatch them during synthesis.
                    logger.warning(
                        "RESEARCH_BUDGET ▸ synthesis emitted %d tool request(s); rejecting",
                        len(batch),
                    )
                    for call in batch:
                        call_id = call.get("id")
                        if not call_id:
                            continue
                        await self._native_exec.submit_tool_output(
                            thread_id=thread_id,
                            assistant_id=self.assistant_id,
                            tool_call_id=call_id,
                            content="Research is closed; tools are unavailable in synthesis.",
                            is_error=True,
                        )
                    if self._schedule_research_synthesis_retry(
                        run_id,
                        "tool_requests",
                        "The last response contained tool requests. Tools remain closed. "
                        "Return the actual report as plain text, without a scratchpad write.",
                    ):
                        current_message_id = None
                        continue
                    raise SafeError(
                        "Research synthesis returned tool requests instead of a final answer"
                    )

                if (
                    not batch
                    and getattr(self, "_core_owns_research_output", False)
                    and self._research_output_role
                ):
                    final_text = "".join(final_text_parts)
                    if not self._research_finalizing:
                        evidence = await self._native_exec.research_control(run_id)
                        # A plan or commentary is not a final research result.
                        # In particular, no parsed calls + nonempty text must
                        # not close the tool phase before any source is read.
                        if not final_text.strip() or not evidence.get("evidence"):
                            self._research_protocol_retries += 1
                            logger.warning(
                                "RESEARCH_RECOVERY run=%s role=%s turn=%s evidence=%d retry=%d",
                                run_id,
                                self._research_output_role,
                                turn_count,
                                len(evidence.get("evidence") or []),
                                self._research_protocol_retries,
                            )
                            if self._research_protocol_retries > 2:
                                raise SafeError(
                                    "Research made no usable progress after two recovery attempts"
                                )
                        else:
                            self._research_candidate_text = final_text
                            self._research_force_synthesis = True
                        current_message_id = None
                        continue
                    logger.info(
                        "RESEARCH_OUTPUT ▸ role=%s turn=%s synthesis=%s chars=%s",
                        self._research_output_role,
                        turn_count,
                        self._research_finalizing,
                        len(final_text.strip()),
                    )
                    if not final_text.strip():
                        raise SafeError("Research ended without final answer text")
                    # Do not accept literal protocol blocks as an answer.
                    if any(
                        tag in final_text.lower()
                        for tag in (
                            "<fc>",
                            "</fc>",
                            "<think>",
                            "</think>",
                            "<plan>",
                            "</plan>",
                        )
                    ):
                        raise SafeError(
                            "Research final answer contains protocol markup"
                        )
                    await self._native_exec.assert_execution_active(run_id)
                    evidence = await self._native_exec.research_control(run_id)
                    citation_failure = self._research_citation_failure(
                        final_text, evidence["evidence"]
                    )
                    if citation_failure:
                        code, instruction, error = citation_failure
                        if self._schedule_research_synthesis_retry(
                            run_id, code, instruction
                        ):
                            self._research_candidate_text = final_text
                            current_message_id = None
                            continue
                        raise SafeError(error)
                    if re.match(
                        r"\s*(I'll|I will|Let me|I am going to|I'm going to)\b",
                        final_text,
                        re.I,
                    ):
                        raise SafeError(
                            "Research synthesis contains progress commentary instead of an answer"
                        )
                    await self.finalize_conversation(
                        final_text, thread_id, self.assistant_id, run_id
                    )
                    await self._native_exec.update_run_status(
                        run_id, StatusEnum.completed.value
                    )
                    clean_exit = True
                    for frame in final_content_frames:
                        yield frame
                    yield json.dumps(
                        {"type": "status", "status": "complete", "run_id": run_id}
                    )
                    break

                # ------------------------------------------------------
                # A turn with no reply and no tool call finishes nothing
                # ------------------------------------------------------

                if not batch and self._empty_turn:
                    # The worker saved nothing and did not complete the Run.
                    # Ask once more: the thread is unchanged, so the model sees
                    # the same context. An empty turn again fails the Run, in
                    # words of our own.
                    if not self._ask_for_another_reply():
                        logger.warning(
                            "ORCHESTRATOR ▸ [Run: %s] Turn %s ended with no reply "
                            "and no tool call again; failing the Run",
                            run_id,
                            turn_count,
                        )
                        if self._provider_finish_reason == "length":
                            raise OutputLimitExceeded(EMPTY_REPLY)
                        raise SafeError(EMPTY_REPLY)

                    logger.warning(
                        "ORCHESTRATOR ▸ [Run: %s] Turn %s ended with no reply "
                        "and no tool call; asking once more",
                        run_id,
                        turn_count,
                    )
                    continue

                if self._reply_to_check is not None and not batch:
                    # A coding Run that may have changed its workspace ends here, unless the one
                    # reading of its change sends it back to its work (INV-COD-41, INV-COD-55).
                    async with aclosing(
                        self._check_work(
                            thread_id=thread_id,
                            run_id=run_id,
                            turn=turn_count,
                            shown=shown,
                        )
                    ) as check:
                        async for frame in check:
                            yield frame
                    if self._back_to_work:
                        current_message_id = None
                        continue

                if self._coding:
                    # What went before a turn with calls was stored beside them.
                    self._coding.pop("went_on", None)

                if not batch:
                    logger.info(
                        "ORCHESTRATOR ▸ Turn %s completed with text.",
                        turn_count,
                    )

                    try:
                        await self._native_exec.update_run_status(
                            run_id,
                            StatusEnum.completed.value,
                        )

                    except Exception as lifecycle_exc:
                        if await self._was_cancelled(run_id):
                            # Its worker ended the turn without a word of the cancel.
                            raise asyncio.CancelledError() from None

                        logger.warning(
                            "ORCHESTRATOR ▸ Failed to mark Run "
                            "completed (non-fatal): %s",
                            lifecycle_exc,
                        )

                    else:
                        # Providers without a terminal status frame still deliver
                        # persisted media before the HTTP stream's [DONE] sentinel.
                        for event in self._take_web_media_events():
                            yield event
                        if self._coding and harness is not None:
                            # The owner's messages that came after the last boundary are
                            # named, never taken in by a Run that has ended (PI-20).
                            left = await self._steering_left(harness, run_id)
                            if left is not None:
                                yield left
                    clean_exit = True
                    break

                # ------------------------------------------------------
                # A coding Run's reply that its completion budget cut off
                # ------------------------------------------------------

                if cut_off:
                    # Its tool calls may be incomplete: none of them is executed, and the
                    # model is told to work in smaller steps (INV-COD-11). The turn counts.
                    await self._refuse_cut_off_calls(
                        thread_id=thread_id,
                        run_id=run_id,
                        turn=turn_count,
                        batch=batch,
                        harness=harness,
                    )
                    if not self._ask_for_another_reply():
                        raise SafeError(REPLY_CUT_OFF)
                    current_message_id = None
                    continue

                if self._coding and turn_count >= max_turns:
                    # No result would reach the model any more (INV-COD-38).
                    await self._refuse_cut_off_calls(
                        thread_id=thread_id,
                        run_id=run_id,
                        turn=turn_count,
                        batch=batch,
                        harness=harness,
                        text=coding_tool.TEXT_NO_STEP,
                    )
                    continue

                # ------------------------------------------------------
                # Detect authorized SDK handoffs
                # ------------------------------------------------------

                # The places in the batch that are a client's to run, if its arguments
                # are accepted (the dispatcher checks them, INV-AUT-24).
                sdk_places = set()

                authorized_consumer_tool_names = (
                    await self._resolve_authorized_consumer_tool_names(assistant_id)
                )

                for place, call in enumerate(batch):
                    if "function" in call and isinstance(
                        call["function"],
                        dict,
                    ):
                        tool_name = call["function"].get("name")
                    else:
                        tool_name = call.get("name")

                    mcp_executor = self._get_mcp_tool_executor(tool_name)

                    if _should_handoff_to_sdk_user_tool(
                        tool_name=tool_name,
                        platform_tools=PLATFORM_TOOLS,
                        mcp_executor=mcp_executor,
                        authorized_consumer_tool_names=(authorized_consumer_tool_names),
                    ):
                        sdk_places.add(place)

                # ------------------------------------------------------
                # Execute the tool batch
                # ------------------------------------------------------

                # No tool starts under an attempt that a newer one superseded.
                if harness is not None:
                    await harness.assert_current()

                async with aclosing(
                    self._bounded_tool_calls(
                        thread_id=thread_id,
                        scratch_pad_thread=self._scratch_pad_thread,
                        run_id=run_id,
                        assistant_id=self.assistant_id,
                        tool_call_id=self._current_tool_call_id,
                        model=model,
                        api_key=api_key,
                        provider_key_id=provider_key_id,
                        project_david_api_key=kwargs.get("project_david_api_key"),
                        decision=self._decision_payload,
                    )
                ) as tool_stream:
                    async for chunk in tool_stream:
                        yield chunk

                # ------------------------------------------------------
                # Decide whether to return control to the SDK
                # ------------------------------------------------------

                # A call whose arguments were refused is already answered: there is
                # nothing for the client to run.
                if sdk_places - self._refused_places:
                    logger.info(
                        "ORCHESTRATOR ▸ SDK tool detected. " "Handing control to SDK."
                    )

                    # Returning from an async generator still runs
                    # finally. Supervisor cleanup below checks the
                    # authoritative Run status before deleting it.
                    if harness is not None:
                        await harness.checkpoint(turn_count, "handoff")
                        await harness.release(StatusEnum.pending_action.value)
                    return

                logger.info(
                    "ORCHESTRATOR ▸ Platform batch %s complete. "
                    "Looping internally...",
                    turn_count,
                )

                if harness is not None:
                    await harness.checkpoint(turn_count, "continue")

                if self._coding and harness is not None:
                    # A coding Run takes in its owner's waiting messages here, after every
                    # tool result of the turn and before its next model call (PI-20).
                    steering = await self._take_in_steering(
                        harness, run_id, thread_id, turn_count
                    )
                    if steering is not None:
                        yield steering

                if self._research_output_role:
                    self._research_protocol_retries = 0
                if not self._coding:
                    # Nothing that a turn writes needs time to settle: every write of a turn is
                    # committed before this line. A coding Run makes a hundred short calls in a
                    # row and goes on at once (INV-COD-37); the other Runs keep their pause.
                    await asyncio.sleep(0.5)

                current_message_id = None
                continue

            # ----------------------------------------------------------
            # Max-turn failsafe
            # ----------------------------------------------------------

            if turn_count >= max_turns and not clean_exit and not stream_failed:
                logger.error("ORCHESTRATOR ▸ Max turns reached.")

                try:
                    details = (
                        f"Max turns ({max_turns}) reached without "
                        f"clean completion. Last tool batch size: "
                        f"{len(self.get_function_call_state() or [])}."
                    )

                    await fail_run(
                        self._native_exec,
                        run_id,
                        "Maximum conversation turns exceeded",
                        incomplete_details=details,
                    )

                except Exception as lifecycle_exc:
                    logger.warning(
                        "ORCHESTRATOR ▸ Failed to write max-turns "
                        "state (non-fatal): %s",
                        lifecycle_exc,
                    )

                yield json.dumps(
                    {
                        "type": "error",
                        "content": ("Maximum conversation turns exceeded"),
                        "run_id": run_id,
                    }
                )

        # --------------------------------------------------------------
        # Outer exception guard
        # --------------------------------------------------------------

        except HarnessBusy:
            # A live worker executes this Run. Leave the Run exactly as it is: failing or
            # cancelling it here would stop the worker that owns it.
            logger.warning(
                "ORCHESTRATOR ▸ [Run: %s] already executed by a live worker", run_id
            )
            yield json.dumps(
                {"type": "error", "content": RUN_ALREADY_EXECUTING, "run_id": run_id}
            )

        except HarnessFenced:
            # A newer attempt took the Run over while this worker was presumed lost. The Run,
            # its Actions and the thread belong to that attempt: stop without writing to them.
            logger.warning(
                "ORCHESTRATOR ▸ [Run: %s] superseded by a newer attempt", run_id
            )
            yield json.dumps(
                {"type": "error", "content": RUN_SUPERSEDED, "run_id": run_id}
            )

        except (asyncio.CancelledError, GeneratorExit):
            # A closed consumer is not a successful execution. Preserve already
            # terminal Runs; stop ledger-linked descendants before unwinding.
            # Shielded, like the steps below: the request of a client that went away is
            # cancelled again at every wait, not once.
            with CancelScope(shield=True):
                try:
                    await self._native_exec.cancel_execution_tree(run_id)
                except Exception:
                    logger.exception(
                        "ORCHESTRATOR ▸ Cancellation persistence failed: %s", run_id
                    )
            raise

        except Exception as exc:
            logger.error(
                "ORCHESTRATOR ▸ [Run: %s] Unhandled exception: %s",
                run_id,
                exc,
                exc_info=True,
            )

            authored = public_text(exc, "")
            await fail_run(self._native_exec, run_id, authored or RUN_FAILED)

            code = terminal_error_code(exc)
            yield json.dumps(
                {
                    "type": "error",
                    "content": authored or STREAM_FAILED,
                    **({"code": code} if code is not None else {}),
                    "run_id": run_id,
                }
            )

        # --------------------------------------------------------------
        # Supervisor lifecycle finalization
        # --------------------------------------------------------------

        finally:
            # A client that went away cuts none of these steps short. A lease whose session was
            # never closed, for one, would be renewed for ever.
            with CancelScope(shield=True):
                # SDK tool handoff is not a terminal Run outcome.
                # The durable actor and Assistant must survive it.

                if (
                    self.ephemeral_supervisor_id
                    and self._ledger_epoch_id
                    and self._ledger_actor_id
                ):
                    try:
                        persisted = await self._native_exec.retrieve_run(run_id)

                        raw_status = getattr(
                            persisted,
                            "status",
                            None,
                        )

                        run_status = str(
                            getattr(
                                raw_status,
                                "value",
                                raw_status,
                            )
                        )

                        if run_status in {
                            "completed",
                            "failed",
                            "cancelled",
                            "expired",
                        }:
                            # Record retirement before deleting the
                            # Assistant, preserving forensic identity.
                            #
                            # If ledger finalization fails, do not
                            # delete the Assistant. Leave it available
                            # for explicit recovery.

                            await self._native_exec.retire_execution_actor(
                                actor_id=self._ledger_actor_id
                            )

                            await self._native_exec.complete_execution_epoch(
                                epoch_id=self._ledger_epoch_id,
                                terminal_status=run_status,
                            )

                            await self._ephemeral_clean_up(
                                assistant_id=(self.ephemeral_supervisor_id),
                                thread_id=thread_id,
                                delete_thread=False,
                            )

                        else:
                            logger.info(
                                "ORCHESTRATOR ▸ Supervisor retained at "
                                "nonterminal Run status %s (epoch=%s)",
                                run_status,
                                self._ledger_epoch_id,
                            )

                    except Exception as lifecycle_exc:
                        logger.warning(
                            "ORCHESTRATOR ▸ Supervisor finalization "
                            "deferred for recovery (Run=%s): %s",
                            run_id,
                            lifecycle_exc,
                        )

                # What still waits for a coding Run that has ended is dropped (PI-20).
                if self._coding and harness is not None:
                    await self._discard_steering(harness, run_id)

                await self._end_mcp_run_sessions(run_id)

                # Stop renewing the lease. The Run's ledger attempt was ended by whoever moved
                # the Run to a terminal status, and a handoff released it.
                if harness is not None:
                    self._native_exec.harness = None
                    try:
                        await harness.close()
                    except Exception as harness_exc:
                        logger.warning(
                            "ORCHESTRATOR ▸ Harness close failed (Run=%s): %s",
                            run_id,
                            harness_exc,
                        )

            # Only clear request-scoped Python state.
            # This does not delete ledger records or Assistants.

            self.assistant_id = _original_assistant_id
            self.ephemeral_supervisor_id = None
            self._ledger_epoch_id = None
            self._ledger_actor_id = None
            self._active_run_id = None
            self._research_turn_number = None
            self._research_turn_ceiling = None
            self._research_turn_state_loaded = False
            self._research_turn_state_persisted = False
            self._research_finalizing = False
            self._research_output_role = None
            self._research_budget = None
            self._research_synthesis_retry_pending = False
            self._research_synthesis_retry_reason = ""
            self._research_synthesis_retries = 0

    def _web_media_before_completion(self, chunk: Any) -> List[Dict[str, Any]]:
        """Drain persisted selections once, ahead of a provider completion frame."""
        if isinstance(chunk, str):
            try:
                chunk = json.loads(chunk)
            except ValueError:
                return []
        if (
            isinstance(chunk, dict)
            and chunk.get("type") == "status"
            and chunk.get("status") in ("complete", "completed")
        ):
            return self._take_web_media_events()
        if isinstance(chunk, dict) and (
            chunk.get("type") in ("error", "failed")
            or (
                chunk.get("type") == "status"
                and chunk.get("status") in ("failed", "error")
            )
        ):
            self._take_web_media_events()
        return []

    def _take_web_media_events(self) -> List[Dict[str, Any]]:
        events = getattr(self, "_pending_web_media_events", [])
        self._pending_web_media_events = []
        return events

    @staticmethod
    def _research_citation_failure(final_text, evidence):
        """Validate retrieval membership; never accept an uncited factual report."""
        if final_text.strip() == "NO_VERIFIED_FINDINGS" or not evidence:
            raise SafeError(
                "Research has no successfully retrieved sources supporting findings"
            )
        urls = re.findall(r"https?://[^\s<>\[\]()]+", final_text)
        urls = [url.rstrip(".,;:") for url in urls]
        if not urls:
            return (
                "missing_citations",
                "Correct the draft: cite at least one successfully read source supporting a finding, "
                "or return exactly NO_VERIFIED_FINDINGS.",
                "Research synthesis has no citations to retrieved evidence",
            )
        if any(
            hashlib.sha256(urldefrag(url)[0].encode()).hexdigest() not in evidence
            for url in urls
        ):
            return (
                "unsupported_citations",
                "Correct the draft: remove URLs not successfully read in the permitted scope "
                "and claims depending on them. If no supported finding remains, "
                "return exactly NO_VERIFIED_FINDINGS.",
                "Research synthesis cites a URL that was not successfully retrieved",
            )
        return None

    def _schedule_research_synthesis_retry(self, run_id, code, instruction):
        """One correction-only inference, never another tool or a deadline extension."""
        budget = self._research_budget
        if (
            not self._research_finalizing
            or not self._research_output_role
            or self._research_synthesis_retries >= 1
            or not budget
            or time.time() >= budget["hard_deadline"]
        ):
            return False
        self._research_synthesis_retries += 1
        self._research_synthesis_retry_pending = True
        self._research_synthesis_retry_reason = instruction
        self._research_force_synthesis = True
        logger.warning(
            "RESEARCH_SYNTHESIS_RETRY run=%s role=%s reason=%s",
            run_id,
            self._research_output_role,
            code,
        )
        return True

    async def _bounded_tool_calls(self, **kwargs):
        from contextlib import aclosing

        budget = self._research_budget
        # Workers may synthesize for 90 seconds after research closes; the
        # root retains a separate 120-second synthesis reservation.
        deadline = (
            (
                budget["deadline"]
                + (90 if self._research_output_role == "supervisor" else 0)
            )
            if budget
            else None
        )
        try:
            async with aclosing(self.process_tool_calls(**kwargs)) as execution:
                async for chunk in before_deadline(execution, deadline):
                    yield chunk
        except TimeoutError:
            if not budget:
                raise
            self._research_force_synthesis = True

            logger.info(
                "RESEARCH_BUDGET ▸ tool deadline reached; forcing synthesis run=%s",
                kwargs.get("run_id"),
            )
