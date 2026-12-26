"""The end of a coding Run that may have changed its workspace (spec 016, INV-COD-41).

The first reply of the model without a tool call would end a Run. For a coding Run in build or
approve mode the engine keeps that reply back (``_judge_turn``) and asks here first:

1. has the Run made a call that can change the workspace, or did an earlier Run of the thread that
   did not complete? Without one it ends as before;
2. what was changed: the sandbox compares the workspace with the state that was there before that
   work. This is an Action of the platform's own (``coding.check``), which runs nothing of the
   project;
3. once in the Run, the change is read by a call of the model that has seen nothing of the Run
   (``coding_review``); what it finds sends the Run back to its work.

Then the reply is stored, with a line of the platform below it where a download of the work would
leave files out, and the Run completes. The platform runs no test: the model is asked to run the
tests near its change itself (``coding_tool.tests_rule``).
"""

from __future__ import annotations

import contextlib
import json
from typing import Any, AsyncGenerator, Dict, Mapping, Optional

import httpx
from projectdavid_common.validation import StatusEnum

from src.api.entities_api.harness.vocabulary import CODING_CHECK
from src.api.entities_api.orchestration.mixins.coding_review_mixin import (
    CodingReviewMixin,
)
from src.api.entities_api.orchestration.mixins.g97_native_history import (
    to_native_assistant_envelope,
)
from src.api.entities_api.services import (
    coding_check,
    coding_progress,
    coding_review,
    coding_tool,
)
from src.api.entities_api.services.coding_condensation import turn_note
from src.api.entities_api.services.logging_service import LoggingUtility
from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.utilities.safe_errors import TASK_LOOPING, fail_run

LOG = LoggingUtility()

#: The sandbox's name for the look at the change. No model is offered it.
SANDBOX_TOOL = "check"


class CodingCheckMixin(CodingReviewMixin):
    """A coding Run's change is looked at before its last reply ends it."""

    #: The reply that would end the Run, until its change was looked at; None for any other turn.
    _reply_to_check: Optional[str] = None
    #: The reading of the change sent the model back to its work: the Run goes on.
    _back_to_work: bool = False

    def _keep_for_check(self, reply: str) -> bool:
        """Keep back a reply that would end a Run whose calls may change the workspace. A Run in
        plan mode changes nothing, and neither does an explorer, which works in plan mode.
        """
        if self._coding.get("mode") not in coding_tool.WRITE_MODES:
            return False
        self._reply_to_check = reply
        return True

    async def _check_work(
        self, *, thread_id: str, run_id: str, turn: int, shown: bool
    ) -> AsyncGenerator[str, None]:
        """End the Run with the reply that was kept back; or, once, send the model back to what a
        reading of its change found.

        Yields the client's frames. ``shown``: the client has the reply's words already; a worker
        that holds them back until its turn ends leaves them to the end of the Run, which is here.
        ``_back_to_work`` says afterwards that the Run goes on.
        """
        reply, harness = self._reply_to_check or "", self._native_exec.harness
        past = await run_tracked_sync(coding_check.past, run_id)
        plan: Optional[Dict[str, Any]] = None
        if past.worked or past.from_run:
            plan = await self._plan_check(run_id, harness, past)
        read = past.reviewed or self._coding.get("read", False)
        if plan and coding_review.due(plan, read, self._coding["steps"], turn):
            async with contextlib.aclosing(
                self._read_change(
                    plan, reply, thread_id=thread_id, run_id=run_id, turn=turn
                )
            ) as frames:
                async for frame in frames:
                    yield frame
            if self._back_to_work:
                return

        unread = "" if shown else reply
        line = coding_check.left_out_line(plan) if plan and plan.get("touched") else ""
        if line:
            reply += f"\n\n{line}"
            unread += f"\n\n{line}"
        if unread:
            yield json.dumps({"type": "content", "content": unread, "run_id": run_id})
        await self.finalize_conversation(reply, thread_id, self.assistant_id, run_id)
        await self._native_exec.update_run_status(run_id, StatusEnum.completed.value)
        for event in self._take_web_media_events():
            yield event
        yield json.dumps({"type": "status", "status": "complete", "run_id": run_id})

    async def _stop_looping(
        self, stop: coding_progress.Looping, *, thread_id: str, run_id: str
    ) -> AsyncGenerator[str, None]:
        """End a Run that goes in circles (INV-COD-54): below its last reply stands why, and it
        fails in fixed words. Yields the client's frames.
        """
        line = stop.line()
        try:
            await self.finalize_conversation(line, thread_id, self.assistant_id, run_id)
        except Exception as exc:  # the Run ends all the same
            LOG.warning(
                "CODING ▸ Could not keep why the Run stopped: %s", type(exc).__name__
            )
        yield json.dumps(
            {"type": "content", "content": f"\n\n{line}", "run_id": run_id}
        )
        await fail_run(
            self._native_exec,
            run_id,
            TASK_LOOPING,
            incomplete_details=stop.details(),
        )
        yield json.dumps({"type": "error", "content": TASK_LOOPING, "run_id": run_id})

    async def _plan_check(
        self, run_id: str, harness: Any, past: coding_check.Past
    ) -> Optional[Dict[str, Any]]:
        """What was changed, as the session says it; None when it does not answer. A session that
        has ended since the last call is opened again by the first try."""
        for _try in range(2):
            action = await self._native_exec.create_action(
                tool_name=CODING_CHECK,
                run_id=run_id,
                function_args={"operation": coding_check.PLAN},
            )
            action_id = getattr(action, "id", None)
            result: Mapping[str, Any] = {}
            try:
                async for message in self._ask_session(
                    run_id,
                    harness,
                    SANDBOX_TOOL,
                    {"action": "plan", "from_run": past.from_run},
                    action_id,
                ):
                    if message.get("type") == "result":
                        result = message
            except (httpx.HTTPError, ValueError, RuntimeError) as exc:
                LOG.warning(
                    "CODING ▸ what run %s changed is not known: %s",
                    run_id,
                    type(exc).__name__,
                )
            facts = result.get("check")
            known = isinstance(facts, dict) and facts.get("unavailable") is False
            if action_id:
                await self._native_exec.update_action_status(
                    action_id,
                    StatusEnum.completed.value if known else StatusEnum.failed.value,
                    result=self._coding_facts(result, coding_check.PLAN),
                )
            if known:
                # The model does not read this answer: the next one tells it of a new session.
                new = result.get("session_opened") is True
                told = ("session_opened", "guide") if new else ()
                return {**facts, "opened": {k: result[k] for k in told if k in result}}
        return None

    async def _store_check_call(
        self, call: Dict[str, Any], reply: str, thread_id: str, run_id: str
    ) -> None:
        """The call stands in the thread as the call of this turn, with the reply's words beside it
        (INV-COD-35), before it runs: a worker that is lost meanwhile leaves a call that the next
        one can answer (INV-HRN-09)."""
        if getattr(self, "TOOL_MESSAGE_FORMAT", None) == "legacy":
            message = f"{reply}\n{self._legacy_tool_message([call])}"
            words = ""  # the text protocol's messages hold them already
        else:
            message, words = to_native_assistant_envelope([call]), reply
        note = turn_note(self._coding, words, [call])
        self.set_function_call_state([call])
        try:
            await self.finalize_conversation(
                message,
                thread_id,
                self.assistant_id,
                run_id,
                **note,
            )
        finally:
            self.set_function_call_state(None)
        self._coding.pop("went_on", None)
