"""Condensation of a coding Run's context: the engine's side (spec 016 phase 3).

The context builder (``ContextMixin._set_up_context_window``) hands the context of a coding Run's
call here instead of to the legacy truncation. The rules and the reads are in
``services/coding_condensation.py`` (contracts/context-condensation.md); this module:

1. measures the context: the provider's reported prompt size of the Run's previous call, corrected
   by the estimate of what changed since, or the estimate alone (a new worker, a takeover, or a
   provider whose calls are not accounted);
2. ends the Run before any call when the system message, the task, the request and the newest
   exchange alone do not fit, its results as short as they may be (``context_exhausted``,
   INV-COD-13);
3. when the size passes ``CODING_CONDENSE_AT`` of the input budget, moves the mask boundary, makes
   a summary with one call to the Run's model, or leaves out the oldest whole exchanges, and
   records each step in the Run's ledger through the harness, in the transaction that makes it
   (a summary's message and its event together).

The summary call goes through the same client as the Run's own calls, inside the turn's
accounting scope, so it is an accounted attempt of the Run's owner wherever the Run's calls are
(INV-COD-13). Nothing here logs or records a text: only ids, sizes and steps.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import time
from dataclasses import replace
from typing import Any, Dict, List, Mapping, Optional, Tuple

from projectdavid_common import UtilsInterface

from src.api.entities_api.clients.bedrock_models import managed_model
from src.api.entities_api.clients.call_faults import BrokenAnswer, broke_off
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.services import coding_condensation as condensation
from src.api.entities_api.services import (
    coding_guide,
    coding_progress,
    coding_skills,
    coding_tasks,
    coding_tool,
)
from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.utilities.conversation_truncator import ConversationTruncator
from src.api.entities_api.utilities.safe_errors import ContextWindowExceeded

logger = logging.getLogger(__name__)


def _now_us() -> int:
    return time.time_ns() // 1_000


def _with_session(work, *args):
    from src.api.entities_api.db.database import SessionLocal

    with SessionLocal() as db:
        return work(db, *args)


class CondensationMixin:
    """Builds a coding Run's context within its model's window (INV-COD-12, INV-COD-13)."""

    #: The model the Run was asked for, as the engine received it (``process_conversation``).
    _condensation_requested_model: Optional[str] = None
    #: The provider key the engine received for the Run's calls; the summary call uses it.
    _condensation_api_key: Optional[str] = None
    #: A local model's window from its deployment's record, set by the local workers.
    _condensation_window: Optional[int] = None
    #: The estimate of the context the previous call was sent, and when (microseconds).
    _condensation_sent: Optional[Tuple[int, int]] = None
    #: When a call of the Run's model that is none of its turns began after that one, or None:
    #: what the provider counts for it says nothing of the estimate of the Run's calls.
    _condensation_until: Optional[int] = None
    #: How many calls for a summary have failed in a row; a cut to the target begins anew.
    _condensation_failed: int = 0
    #: The newest message when the context was last cut because no summary could be had.
    _condensation_cut: Optional[str] = None
    #: What the latest preparation did (steps and sizes, no text), for logs and tests.
    _condensation_outcome: Optional[condensation.Outcome] = None

    # -- the entry point -------------------------------------------------------------------------

    async def _condensed_coding_context(
        self,
        system_msg: Mapping[str, Any],
        thread_id: str,
        *,
        managed_vision: bool = False,
    ) -> List[Dict[str, Any]]:
        """The context of the coding Run's next call, condensed when it must be."""
        config = condensation.settings()
        requested = self._condensation_requested_model or getattr(
            self, "_inference_model", None
        )
        window = condensation.context_window(
            requested, deployment_window=self._condensation_window, config=config
        )
        measure = condensation.VISION if managed_vision else condensation.BY_WINDOW
        budget = condensation.input_budget(
            window, self._completion_budget(requested), measure.most
        )
        run_id = getattr(self, "_active_run_id", None)
        owner = await self._condensation_owner(run_id)

        # The messages as the legacy path reads them: a managed model's images strictly, and a
        # managed vision model's only for the Run's authoritative owner.
        expected_owner = None
        if managed_vision:
            expected_owner = getattr(self, "_run_user_id", None)
            if not isinstance(expected_owner, str) or not expected_owner.strip():
                raise RuntimeError("Vision Run owner unavailable")
        rows = await self._native_exec.get_identified_messages(
            thread_id,
            run_id=run_id,
            strict_images=getattr(self, "MANAGED_BEDROCK", False) is True,
            expected_owner_id=expected_owner,
        )
        system = self._normalize_roles([dict(system_msg)])[0]
        items: List[condensation.Item] = []
        room = budget * condensation.CHARS_PER_TOKEN
        guide_chars = coding_guide.most_chars(room)
        skills_chars = min(coding_skills.max_chars(), room // coding_guide.BUDGET_SHARE)
        for message_id, _role, payload, steering, _turn, stored in rows:
            normalized = self._normalize_roles([payload])[0]
            if payload.get("tool_calls") and payload.get("content"):
                # What the model wrote beside its calls goes back with them (INV-COD-35).
                normalized["content"] = payload["content"]
            tasks = stored.get(coding_tasks.METADATA_KEY)
            items.append(
                condensation.Item(
                    message_id,
                    normalized["role"],
                    normalized,
                    steering=steering,
                    tasks=tasks,
                )
            )
            if tasks is not None and getattr(self, "_coding", None):
                # The list as it stands: the newest (INV-COD-53).
                self._coding["tasks"] = tasks
            guide = stored.get(coding_guide.METADATA_KEY)
            if guide is not None and guide_chars:
                # What the repository tells agents (INV-COD-48): behind the result that brought
                # it, where every later call finds it again (INV-COD-37). The answers of one turn
                # still stand together (``Conversation``).
                items.append(self._guide_item(message_id, guide, guide_chars))
            skills = stored.get(coding_skills.METADATA_KEY)
            if skills is not None and skills_chars:
                # And its skills, alike (INV-COD-52).
                items.append(self._skills_item(message_id, skills, skills_chars))
        # What the platform says to the model alone: the number of steps that are left, at the end
        # of the newest result (INV-COD-38), and why a reply did not end the Run (INV-COD-39).
        # Each still stands where an earlier reply of the Run was told it, so that the context
        # begins with all that the call before was sent (INV-COD-37). The stored messages stay
        # what they are.
        steps = getattr(self, "_research_turn_ceiling", None)
        mode = (getattr(self, "_coding", None) or {}).get("mode")
        turns = {message_id: turn for message_id, *_, turn, _stored in rows if turn}
        state = (
            await run_tracked_sync(
                _with_session, condensation.load_state, thread_id, owner, items
            )
            if owner
            else condensation.State()
        )
        # A Run that goes in circles is told, and then stopped before another call of its model is
        # paid for (INV-COD-54).
        progress = coding_progress.read(
            condensation.Conversation(items, state, measure),
            turns,
            (getattr(self, "_coding", None) or {}).setdefault("results", {}),
        )
        stuck = progress.stop()
        if stuck:
            raise stuck
        items = condensation.with_platform_lines(
            items,
            turns,
            self._coding_turn(),
            lambda step: coding_tool.steps_line(step, steps),
            lambda reason, step: coding_tool.goes_on_text(reason, step, steps),
            # Only where the Run may change something: an explorer and a plan never do.
            **(
                {"no_change": coding_tool.no_change_line}
                if mode in coding_tool.WRITE_MODES
                else {}
            ),
            repeats=progress.after.get,
            tasks_line=functools.partial(
                coding_tool.tasks_line,
                tracked=coding_tool.TASK_TRACKER
                in coding_tool.engine_tools(getattr(self, "_coding", None)),
            ),
        )
        # What the provider counted corrects an estimate of tokens. Core's own limit counts bytes.
        delta = (
            await self._condensation_delta(owner, run_id) if measure.most is None else 0
        )
        conversation = condensation.Conversation(items, state, measure).within(
            system, budget, delta
        )

        outcome = condensation.Outcome(budget=budget)
        size = conversation.size(system) + delta
        outcome.size_before = size
        minimal = conversation.minimal_size(system) + max(delta, 0)
        if minimal > budget:
            # Even the system message, the task, the request and the newest exchange do not
            # fit: no call is sent, and the engine ends the Run (INV-COD-13).
            logger.warning(
                "CONDENSATION ▸ [Run: %s] context exhausted: budget=%d minimal=%d",
                run_id,
                budget,
                minimal,
            )
            raise ContextWindowExceeded(condensation.TEXT_EXHAUSTED)
        working = condensation.working_budget(budget, minimal, config)
        if size > config.condense_at * working:
            conversation, size = await self._condense(
                conversation,
                system,
                size,
                delta,
                budget,
                window,
                config,
                outcome,
                owner,
                working,
            )

        context = conversation.build(system)
        if not managed_vision:
            # As the legacy path sends every other context: back-to-back plain messages of one
            # role (the task, the request and a summary) become one, for the providers whose
            # templates want the roles to alternate. Tool exchanges are never merged.
            context = ConversationTruncator.merge_consecutive_messages(context)
        self._condensation_sent = (conversation.size(system), _now_us())
        self._condensation_until = None
        outcome.size_after = size
        self._condensation_outcome = outcome
        if outcome.steps:
            logger.info(
                "CONDENSATION ▸ [Run: %s] %s budget=%d before=%d after=%d",
                run_id,
                "+".join(outcome.steps),
                budget,
                outcome.size_before,
                size,
            )
        return context

    def _guide_item(
        self, message_id: str, guide: Mapping[str, Any], limit: int
    ) -> condensation.Item:
        """What the repository tells agents, as a call is sent it. The Run remembers which text
        its thread holds, so that a session that opens later does not bring it once more.
        """
        if getattr(self, "_coding", None):
            self._coding["guide"] = guide["sha256"]
        return condensation.Item(
            f"{coding_guide.METADATA_KEY}:{message_id}",
            "user",
            {"role": "user", "content": coding_guide.message(guide, limit)},
            guide=True,
        )

    def _skills_item(
        self, message_id: str, skills: Mapping[str, Any], limit: int
    ) -> condensation.Item:
        """The repository's skills, as a call is sent their list (INV-COD-52). The Run
        remembers which list its thread holds, like its guide."""
        if getattr(self, "_coding", None):
            self._coding["skills"] = skills["sha256"]
        return condensation.Item(
            f"{coding_skills.METADATA_KEY}:{message_id}",
            "user",
            {"role": "user", "content": coding_skills.message(skills, limit)},
            guide=True,
            kind="skills",
        )

    # -- the steps -------------------------------------------------------------------------------

    async def _condense(
        self,
        conversation: condensation.Conversation,
        system: Mapping[str, Any],
        size: int,
        delta: int,
        budget: int,
        window: int,
        config: condensation.Settings,
        outcome: condensation.Outcome,
        owner: Optional[str],
        working: int,
    ) -> Tuple[condensation.Conversation, int]:
        """The steps of section 2, from ``working`` (``condensation.working_budget``), which is
        what the context is kept to; ``budget``, the most that a call may be sent, still says when
        a context must be cut.
        """
        harness = getattr(self._native_exec, "harness", None)
        start, target = config.condense_at * working, config.target * working
        # What a summary makes room for, and so what comes before the next one.
        growth = start - target
        may_ask, due = self._summary_is_due(conversation, growth)
        if not due and size <= budget:
            # None may be asked for yet. The context grows into the room that is left, and each call
            # begins with all that the last one was sent (INV-COD-37).
            return conversation, size

        # 1. Masking: no model call. Where no summary is due, of as many exchanges as it takes to
        # come back to where condensation starts.
        if due:
            boundary = conversation.mask_boundary(config.keep_recent)
        else:
            boundary = conversation.mask_boundary_within(system, start - delta)
        if boundary is not None:
            masked = conversation.over(
                condensation.with_mask(conversation.state, boundary)
            )
            after = masked.size(system) + delta
            if after < size and await self._record_boundary(
                harness, v.CONTEXT_MASKED, boundary, size, after
            ):
                conversation, size = masked, after
                outcome.steps.append("masked")
        if size <= (target if due else budget):
            return conversation, size

        # 2. A summary: one accounted call to the Run's model. What stays beside it leaves room for
        # as much to come as the next one waits for, where the newest exchange does.
        split = None
        if may_ask and harness is not None:
            room = working - growth - max(delta, 0) - conversation.always_size(system)
            room -= self._condensation_summary_share(config)
            # the line of edited files that the platform puts behind the summary
            line = condensation.edited_line(
                condensation.edited_files(conversation.items)
            )
            if line:
                room -= conversation.measure.of({"role": "user", "content": line})
            split = conversation.split(min(working // 4, int(room)))
        aim: float = budget
        if split is not None:
            summarised = await self._summarise(
                conversation,
                split,
                system,
                size,
                delta,
                budget,
                window,
                config,
                harness,
                owner,
            )
            if summarised is not None:
                self._condensation_failed = 0
                conversation, size = summarised
                outcome.steps.append("summarised")
            else:
                self._condensation_failed += 1
                if self._condensation_failed >= condensation.SUMMARY_TRIES:
                    # A fault that passes is over by now. A context that stayed this large would
                    # ask for a summary at each of its calls, and pay for each.
                    self._condensation_failed = 0
                    self._condensation_cut = conversation.items[-1].id
                    aim = target
        if size <= aim:
            return conversation, size

        # 3. The oldest whole exchanges after the head are left out.
        cut = conversation.truncation(system, aim - delta, budget - delta)
        if cut is None:
            logger.warning(
                "CONDENSATION ▸ [Run: %s] context exhausted after condensation: "
                "budget=%d size=%d",
                getattr(self, "_active_run_id", None),
                budget,
                size,
            )
            raise ContextWindowExceeded(condensation.TEXT_EXHAUSTED)
        boundary, estimate = cut
        after = estimate + delta
        event_id = await self._record_boundary(
            harness, v.CONTEXT_TRUNCATED, boundary, size, after
        )
        conversation = conversation.over(
            condensation.with_cut(
                conversation.state,
                boundary,
                event_id if event_id is not None else _now_us(),
            )
        )
        outcome.steps.append("truncated")
        return conversation, after

    def _summary_is_due(
        self, conversation: condensation.Conversation, growth: float
    ) -> Tuple[bool, bool]:
        """Whether a summary may be paid for at this call, and whether one is due.

        A summary makes room for about ``growth``, so the next one is due when as much has come
        since the last. Where the task leaves so little room that the context is full before that,
        one may be made when masking does not help, but not before a third of it has come. Where no
        summary could be had and the context was cut, none may before all of it has. Nor may one
        behind a reply of no use: the one further call that is paid for then is the reply's
        (INV-COD-36).
        """
        summary = conversation.state.summary
        since = conversation.grown_since(summary.message_id if summary else None)
        may = (
            not getattr(self, "_lost_replies", 0)
            and since >= growth / 3
            and conversation.grown_since(self._condensation_cut) >= growth
        )
        return may, may and since >= growth

    def _summary_is_lost(self, why: str) -> None:
        """A call for a summary whose answer had begun and is of no use is paid for like a reply of
        no use, and counts as one: a lost reply right behind it ends the Run (INV-COD-36). No other
        summary is tried: the context is cut instead, which costs nothing.
        """
        self._lost_replies = getattr(self, "_lost_replies", 0) + 1
        self._condensation_failed = condensation.SUMMARY_TRIES
        logger.warning(
            "CONDENSATION ▸ [Run: %s] a summary was paid for and is of no use: %s",
            getattr(self, "_active_run_id", None),
            why,
        )

    async def _summarise(
        self,
        conversation: condensation.Conversation,
        split: Tuple[list, list, str],
        system: Mapping[str, Any],
        size: int,
        delta: int,
        budget: int,
        window: int,
        config: condensation.Settings,
        harness: Any,
        owner: Optional[str],
    ) -> Optional[Tuple[condensation.Conversation, int]]:
        """Make, store and record a summary of the middle; None when it could not be made."""
        middle, _tail, boundary = split
        run_id = getattr(self, "_active_run_id", None)
        max_tokens = self._condensation_summary_tokens(config)
        words = condensation.summary_words(self._condensation_summary_share(config))
        whole = conversation.transcript(middle)
        instruction = condensation.summary_request(whole, words)[0]
        measure = conversation.measure
        asked = conversation.asked()
        noted = {"role": "user", "content": condensation.asked_note(asked)}
        transcript = condensation.clip_transcript(
            whole,
            condensation.input_budget(window, max_tokens, measure.most)
            - measure.of(instruction)
            - (measure.of(noted) if asked else 0),
            measure,
        )
        started = _now_us()
        try:
            text = await self._condensation_complete(
                condensation.summary_request(transcript, words, asked), max_tokens
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # The provider, the billing service or a cancellation: the fallback leaves old
            # exchanges out instead (section 6).
            if isinstance(exc, BrokenAnswer):
                self._summary_is_lost("it is not whole")
                return None
            logger.warning(
                "CONDENSATION ▸ [Run: %s] the summary call failed: %s",
                run_id,
                type(exc).__name__,
            )
            return None
        if not isinstance(text, str) or not text.strip():
            self._summary_is_lost("it says nothing")
            return None

        content = condensation.summary_content(
            text, condensation.edited_files(conversation.items)
        )
        attempt_id = (
            await run_tracked_sync(
                _with_session, condensation.call_attempt_id, owner, run_id, started
            )
            if run_id and owner
            else None
        )
        message_id = UtilsInterface.IdentifierService.generate_message_id()
        summary = condensation.Summary(message_id, boundary, content, 0)
        summarised = conversation.over(
            condensation.with_summary(conversation.state, summary)
        ).within(system, budget, delta)
        if summarised.minimal_size(system) + max(delta, 0) > budget:
            # No call could be sent beside it, and once it is stored no later Run could be either.
            self._summary_is_lost("it is too long")
            return None
        after = summarised.size(system) + delta
        now = int(time.time())
        event_id = await harness.record_context(
            v.CONTEXT_SUMMARISED,
            {
                "summary_message_id": message_id,
                "boundary_message_id": boundary,
                "tokens_before": size,
                "tokens_after": after,
                "turn": harness.turn,
                **({"usage_attempt_id": attempt_id} if attempt_id else {}),
            },
            summary={
                "id": message_id,
                "assistant_id": getattr(self, "assistant_id", None),
                "attachments": [],
                "completed_at": now,
                "content": content,
                "created_at": now,
                "meta_data": {
                    condensation.METADATA_KEY: {"boundary_message_id": boundary}
                },
                "object": "message",
                "role": "user",
                "run_id": run_id,
                "thread_id": getattr(harness, "thread_id", None),
            },
            evidence_sha256=condensation.digest(content),
        )
        if event_id is None:
            return None
        summary = replace(summary, event_id=event_id)
        return (
            summarised.over(condensation.with_summary(conversation.state, summary)),
            after,
        )

    async def _record_boundary(
        self, harness: Any, event_type: str, boundary: str, before: int, after: int
    ) -> Optional[int]:
        """Record a mask or truncation boundary; the event's id, or None when nothing was
        recorded (no harness, or the attempt is over)."""
        if harness is None:
            return None
        return await harness.record_context(
            event_type,
            {
                "boundary_message_id": boundary,
                "tokens_before": before,
                "tokens_after": after,
                "turn": harness.turn,
            },
        )

    # -- measures --------------------------------------------------------------------------------

    def _coding_turn(self) -> Optional[condensation.Turn]:
        """The turn of the Run that the next reply takes; None outside the Run's own loop."""
        step = getattr(self, "_research_turn_number", None)
        if not step:
            return None
        coding = getattr(self, "_coding", None) or {}
        return condensation.Turn(step, tuple(coding.get("went_on") or ()))

    async def _condensation_owner(self, run_id: Optional[str]) -> Optional[str]:
        owner = getattr(self, "_run_user_id", None)
        if isinstance(owner, str) and owner:
            return owner
        if not run_id:
            return None
        run = await self._native_exec.retrieve_run(run_id)
        return getattr(run, "user_id", None)

    async def _condensation_delta(
        self, owner: Optional[str], run_id: Optional[str]
    ) -> int:
        """What the provider's report of the previous call adds to the estimate: its reported
        prompt size less the estimate of what it was sent; 0 when either is unknown."""
        sent = self._condensation_sent
        if not sent or not run_id or not owner:
            return 0
        estimate, since = sent
        reported = await run_tracked_sync(
            _with_session,
            condensation.previous_call_size,
            owner,
            run_id,
            since,
            self._condensation_until,
        )
        return int(reported) - estimate if isinstance(reported, int) else 0

    def _condensation_beside_turns(self) -> None:
        """A call of the Run's model that is none of its turns begins: the correction of the
        estimate stays that of the Run's own previous call."""
        self._condensation_until = _now_us()

    def _condensation_summary_share(self, config: condensation.Settings) -> int:
        """What a summary may take of its call's output, whatever its model thinks before it."""
        return min(config.summary_max_tokens, self._condensation_summary_tokens(config))

    def _condensation_summary_tokens(self, config: condensation.Settings) -> int:
        """The summary's own budget, with room for the reasoning of a managed model that reasons."""
        limit = config.summary_max_tokens
        managed = managed_model(self._condensation_requested_model)
        if managed is not None and managed.reasoning_effort is not None:
            limit += condensation.SUMMARY_REASONING_TOKENS
        cap = coding_tool.completion_cap(self._condensation_requested_model)
        return min(limit, cap) if isinstance(cap, int) and cap > 0 else limit

    # -- the summary call ------------------------------------------------------------------------

    def _condensation_model(self) -> Optional[str]:
        model = self._condensation_requested_model
        if model and hasattr(self, "_get_model_map"):
            mapped = self._get_model_map(model)
            if mapped:
                model = mapped
        return model

    async def _condensation_complete(
        self, messages: List[Dict[str, Any]], max_tokens: int
    ) -> str:
        """One call to the Run's model with no tools: the text of its reply.

        Through the worker's own client, inside the turn's accounting scope, like the Run's
        calls. The local workers (vLLM and Ollama) override this with their own transport.
        """
        model = self._condensation_model()
        managed = managed_model(self._condensation_requested_model)
        client = self._get_client_instance(
            api_key=self._condensation_api_key if managed is None else None
        )
        if not model or not callable(getattr(client, "stream_chat_completion", None)):
            raise RuntimeError("The summary call has no client.")
        if managed is None:
            options = {
                "max_tokens": max_tokens,
                "stream": True,
                **getattr(self, "PLAIN_CALL_OPTIONS", {}),
            }
        else:
            # What the managed transport takes, for each family as the registry has it.
            options = {"max_completion_tokens": max_tokens}
            if managed.reasoning_effort is not None:
                options["reasoning_effort"] = managed.reasoning_effort
        raw = client.stream_chat_completion(messages=messages, model=model, **options)
        prepare = getattr(self, "_prepare_provider_stream", None)
        return await self._condensation_text(prepare(raw) if prepare else raw)

    async def _condensation_text(self, raw) -> str:
        """The text of the summary call's reply, which must be a whole one: a summary stands for
        what it covers in every later call, so one that was cut off or broke off is none.
        """
        parts: List[str] = []
        async for chunk in self._provider_deltas(raw, self._active_run_id):
            if chunk.get("type") == "content" and isinstance(chunk.get("content"), str):
                parts.append(chunk["content"])
        reason = self._provider_finish_reason
        if reason == "length" or broke_off(reason):
            raise BrokenAnswer(f"The summary call's reply is not whole ({reason})")
        return "".join(parts)
