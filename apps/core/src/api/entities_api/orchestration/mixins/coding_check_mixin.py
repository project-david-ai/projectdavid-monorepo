"""The end of a coding Run that may have changed its workspace (spec 016, INV-COD-41 to 43).

The first reply of the model without a tool call would end a Run. For a coding Run in build or
approve mode the engine keeps that reply back (``_judge_turn``) and asks here first:

1. has the Run made a call that can change the workspace, or did an earlier Run of the thread, whose
   work no check has passed? Without one it ends as before;
2. what is there to check: the sandbox compares the workspace with the state that was there before
   that work, and reads which command runs the project's tests. This is an Action of the platform's
   own (``coding.check``), which runs nothing of the project. Nothing changed: the Run ends as before;
3. once in the Run, before the tests, the change is read by a call of the model that has seen
   nothing of the Run (``coding_review``); what it finds sends the Run back to its work, and takes
   none of its tries;
4. the project's tests near the change, on the work and, where one fails, on the state that the
   thread began with. This is a ``terminal`` call of the platform: it stands in the thread and in the
   client's stream like any other, needs its owner's yes in approve mode, and its exit code says what
   came of it. No test runs again where nothing was done since a check that did not pass, whose
   result stands then, or where the work is still what the last check has passed.

What follows is decided by ``coding_check``. The reply is stored with a line of the platform below it
that says what the tests showed, and the Run completes, whatever that is. Only where a test that
passed before fails now, the model reads so first, once in a Run, in a message of the platform's (it
is never sent the call as one of its own, which it would write again:
``coding_condensation.PLATFORM_CALL``), and goes on: it repairs or says why, and its next reply
without a tool call ends the Run.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import json
import uuid
from typing import Any, AsyncGenerator, Dict, List, Mapping, Optional, Tuple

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
    coding_approval,
    coding_check,
    coding_progress,
    coding_review,
    coding_tool,
)
from src.api.entities_api.services.coding_condensation import PLATFORM_CALL, turn_note
from src.api.entities_api.services.logging_service import LoggingUtility
from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.utilities.safe_errors import TASK_LOOPING, fail_run

LOG = LoggingUtility()

#: The sandbox's name for the check. No model is offered it.
SANDBOX_TOOL = "check"


class CodingCheckMixin(CodingReviewMixin):
    """A coding Run ends with what the tests near its change showed below its reply."""

    #: The reply that would end the Run, until the tests have run; None for any other turn.
    _reply_to_check: Optional[str] = None
    #: The check or the reading sent the model back to its work: the Run goes on.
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
        """End the Run with the reply that was kept back and what the tests showed below it; or,
        once, send the model back to a test that fails now.

        Yields the client's frames. ``shown``: the client has the reply's words already; a worker
        that holds them back until its turn ends leaves them to the end of the Run, which is here.
        ``_back_to_work`` says afterwards that the Run goes on.
        """
        reply, harness = self._reply_to_check or "", self._native_exec.harness
        given = coding_check.reasons(reply)
        past = await run_tracked_sync(coding_check.past, run_id)
        plan: Optional[Dict[str, Any]] = {}
        if past.worked or past.from_run:
            plan = await self._plan_check(run_id, harness, past)
        # What an earlier Run left is told with this one's work, but its owner may have asked for
        # something else: a Run that changed nothing itself is not sent back to that work.
        own = (plan or {}).get("own") is not False
        # a test that fails now sends the model back once, and only while it has a step left
        asks = (
            own
            and past.returned < coding_check.RETURNS
            and turn < self._coding["steps"]
        )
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
        verdict: Optional[coding_check.Verdict] = None
        if plan is None:
            verdict = coding_check.CANNOT_RUN
        elif plan.get("documents"):
            verdict = coding_check.DOCUMENTS
        elif plan.get("touched") and coding_check.proven(past, plan):
            told = coding_check.earlier(past.level)
            verdict = coding_check.Verdict(told=told, checked=past.level)
        elif plan.get("touched"):
            verdicts: List[coding_check.Verdict] = []
            for attempt in range(coding_check.TRIES):
                if attempt:
                    # A fault of the platform's own: the tests run once more, and the model is not
                    # asked. The reply's words stand beside the first call already.
                    await self._pause(run_id, coding_check.WAIT_SECONDS)
                    verdicts.clear()
                async with contextlib.aclosing(
                    self._run_tests(
                        plan,
                        "" if attempt else reply,
                        given,
                        past,
                        verdicts,
                        thread_id=thread_id,
                        run_id=run_id,
                        asks=asks,
                        repeats=attempt + 1 < coding_check.TRIES,
                    )
                ) as frames:
                    async for frame in frames:
                        yield frame
                if not (verdicts and verdicts[0].platform):
                    break
            verdict = verdicts[0] if verdicts else coding_check.NOT_APPROVED

        if verdict is not None and not verdict.passed:
            LOG.info(
                "CODING ▸ [Run: %s] Turn %s: the tests do not bear the work out (%d before): %s",
                run_id,
                turn,
                past.returned,
                verdict.error,
            )
            if verdict.broke and asks:
                self._back_to_work = True
                # The turn ends like any other that had a call: with its checkpoint, and with the
                # owner's messages that came meanwhile (INV-HRN-04, PI-20).
                await harness.checkpoint(turn, "continue")
                steering = await self._take_in_steering(
                    harness, run_id, thread_id, turn
                )
                if steering is not None:
                    yield steering
                return

        unread = "" if shown else reply
        if verdict is not None:
            line = f"\n\n{verdict.line(own)}"
            reply += line
            unread += line
        if unread:
            yield json.dumps({"type": "content", "content": unread, "run_id": run_id})
        await self.finalize_conversation(reply, thread_id, self.assistant_id, run_id)
        await self._native_exec.update_run_status(run_id, StatusEnum.completed.value)
        for event in self._take_web_media_events():
            yield event
        # how much of the tests the platform saw pass, for a client that shows it (INV-COD-41)
        passed = verdict is not None and verdict.passed
        checked = {"checked": verdict.checked} if passed else {}
        yield json.dumps(
            {"type": "status", "status": "complete", "run_id": run_id, **checked}
        )

    async def _tell_unproven(self, *, thread_id: str, run_id: str) -> str:
        """Where the steps of a Run ran out before its work was verified, say so below it: the last
        words of its model may claim more than anything showed (INV-COD-41). The line, or "".
        """
        if self._coding.get("mode") not in coding_tool.WRITE_MODES:
            return ""
        line = coding_check.unproven(await run_tracked_sync(coding_check.past, run_id))
        if line:
            await self.finalize_conversation(line, thread_id, self.assistant_id, run_id)
        return line

    async def _stop_looping(
        self, stop: coding_progress.Looping, *, thread_id: str, run_id: str
    ) -> AsyncGenerator[str, None]:
        """End a Run that goes in circles (INV-COD-54): below its last reply stand why, and what
        of its work was not shown to hold, and it fails in fixed words. Yields the client's
        frames.
        """
        line = stop.line()
        try:
            if self._coding.get("mode") in coding_tool.WRITE_MODES:
                past = await run_tracked_sync(coding_check.past, run_id)
                unproven = coding_check.unproven(past, stopped=True)
                line = "\n\n".join(filter(None, [line, unproven]))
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
        """What there is to check, as the session says it; None when it does not answer. A session
        that has ended since the last call is opened again by the first try."""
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
                    {
                        "action": "plan",
                        "command": self._coding.get("test_command"),
                        "from_run": past.from_run,
                    },
                    action_id,
                ):
                    if message.get("type") == "result":
                        result = message
            except (httpx.HTTPError, ValueError, RuntimeError) as exc:
                LOG.warning(
                    "CODING ▸ the check of run %s has no plan: %s",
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

    async def _run_tests(
        self,
        plan: Mapping[str, Any],
        reply: str,
        given: Mapping[str, bool],
        past: coding_check.Past,
        verdicts: List[coding_check.Verdict],
        *,
        thread_id: str,
        run_id: str,
        asks: bool,
        repeats: bool = False,
    ) -> AsyncGenerator[str, None]:
        """Run the tests near the change as a call of the platform; its verdict goes into
        ``verdicts``, which stays empty when the owner did not say yes to it. With ``asks`` a test
        that fails now is told as something to put right. With ``repeats`` the platform runs them
        again when a fault of its own cut this run short."""
        stands = coding_check.standing(past, given)
        # Without a command, or with a result that stands, there is nothing to run and nothing to
        # approve: the plan is the result.
        runs = bool(plan.get("commands")) and stands is None
        command = (
            coding_check.command_of(plan) if stands is None else coding_check.NOT_AGAIN
        )
        call = {
            "id": f"{PLATFORM_CALL}{uuid.uuid4().hex}",
            "name": coding_tool.TERMINAL,
            "arguments": {"note": coding_check.NOTE, "command": command},
        }
        await self._store_check_call(call, reply, thread_id, run_id)

        def conclude(
            result: Dict[str, Any],
        ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
            verdict = stands or coding_check.verdict_of(result, given)
            verdicts.append(verdict)
            again = repeats and verdict.platform

            def words(of: coding_check.Verdict) -> str:
                if again:
                    return coding_check.again(of)
                own = plan.get("own") is not False
                return of.answer(asks and of.broke, own)

            return (
                {
                    **result,
                    **plan["opened"],
                    "text": words(verdict),
                    # the client has read the command's output already: not a second time
                    "told": words(dataclasses.replace(verdict, output="")),
                    "exit_code": 0 if verdict.passed else 1,
                },
                {"check": dict(verdict.kept or {})},
            )

        async for frame in self._run_coding_call(
            coding_tool.TERMINAL,
            call["arguments"],
            operation=coding_check.RUN,
            thread_id=thread_id,
            run_id=run_id,
            assistant_id=self.assistant_id,
            tool_call_id=call["id"],
            waits=runs and self._coding["mode"] == coding_approval.APPROVE,
            ask=(
                functools.partial(
                    self._ask_session,
                    run_id,
                    self._native_exec.harness,
                    SANDBOX_TOOL,
                    {
                        "action": "run",
                        "command": self._coding.get("test_command"),
                        "explained": dict(given),
                        # the tests near the change, never the whole suites
                        "whole": False,
                        "from_run": past.from_run,
                    },
                )
                if runs
                else functools.partial(_nothing_to_run, plan)
            ),
            conclude=conclude,
            # the request says which run of the tests it is: the one at the end of the Run
            asked={"check": "final"},
        ):
            yield frame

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


async def _nothing_to_run(
    plan: Mapping[str, Any], _action_id: Optional[str]
) -> AsyncGenerator[Dict[str, Any], None]:
    yield {"type": "result", "outcome": "ok", "check": {**plan, "suites": []}}
