"""The end of a coding Run that may have changed its workspace (spec 016, INV-COD-41 to 43).

The first reply of the model without a tool call ends a Run. For a coding Run in build or approve
mode the engine keeps that reply back (``_judge_turn``) and asks here first:

1. has the Run made a call that can change the workspace, or did an earlier Run of the thread, whose
   work no check has passed? Without one it ends as before;
2. what is there to check: the sandbox compares the workspace with the state that was there before
   that work, and reads which command runs the project's tests. This is an Action of the platform's
   own (``coding.check``), which runs nothing of the project. Nothing changed: the Run ends as before;
3. once in the Run, before the tests, the change is read by a call of the model that has seen
   nothing of the Run (``coding_review``); what it finds sends the Run back to its work, and takes
   none of its tries;
4. the project's tests, on the work and, where one fails, on the state that the thread began with.
   This is a ``terminal`` call of the platform: it stands in the thread and in the client's stream
   like any other, needs its owner's yes in approve mode, and its exit code says what came of it.
   No test runs again where nothing was done since a check that did not pass, whose result stands
   then, or where the work is still what the last check has passed.

What follows is decided by ``coding_check``. When the work passed, the reply is stored with a line
of the platform below it and the Run completes. When not, the model reads why, in a message of the
platform's (it is never sent the call as one of its own, which it would write again:
``coding_condensation.PLATFORM_CALL``), and goes on; a Run that is not put right within the tries,
or that cannot be checked, ends as failed with a text that says "Not verified". No path here ends a
Run as completed without the check.

A model that never says that it is done is not waited for until its steps are used up: when their last
quarter begins, the work of a Run that was not checked yet is checked as it is (``_check_ahead``), and
the model reads what is missing while it can still do it.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import json
import uuid
from typing import Any, AsyncGenerator, Dict, List, Mapping, Optional, Sequence, Tuple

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
from src.api.entities_api.utilities.safe_errors import TASK_LOOPING, SafeError, fail_run

LOG = LoggingUtility()

#: The sandbox's name for the check. No model is offered it.
SANDBOX_TOOL = "check"


class CodingCheckMixin(CodingReviewMixin):
    """No coding Run ends as completed before the check of its work has passed."""

    #: The reply that would end the Run, until the check has passed; None for any other turn.
    _reply_to_check: Optional[str] = None
    #: The check sent the model back to its work: the Run goes on with the next turn.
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
        """End the Run with the reply that was kept back, or send the model back to its work.

        Yields the client's frames. ``shown``: the client has the reply's words already; a worker
        that holds them back until its turn ends leaves them to the end of the Run, which is here.
        ``_back_to_work`` says afterwards that the Run goes on; a Run whose work is not verified
        ends here with a ``SafeError``.
        """
        reply, harness = self._reply_to_check or "", self._native_exec.harness
        given = coding_check.reasons(reply)
        past = await run_tracked_sync(coding_check.past, run_id)
        plan: Optional[Dict[str, Any]] = {}
        if past.worked or past.from_run:
            plan = await self._plan_check(run_id, harness, past)
        # What an earlier Run left is this one's to prove too, but its owner may have asked for
        # something else: a Run that changed nothing itself is sent to that work only once.
        own = (plan or {}).get("own") is not False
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
            told = self._coding.get("told") or coding_check.earlier(past.level)
            level = self._coding.get("checked") or past.level
            verdict = coding_check.Verdict(told=told, checked=level)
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
                        repeats=attempt + 1 < coding_check.TRIES,
                    )
                ) as frames:
                    async for frame in frames:
                        yield frame
                if not (verdicts and verdicts[0].platform):
                    break
            verdict = verdicts[0] if verdicts else coding_check.NOT_APPROVED
            if verdict.platform:
                # nothing that the model does would change that: the Run ends
                verdict = dataclasses.replace(verdict, final=True)

        if verdict is not None and not verdict.passed:
            LOG.warning(
                "CODING ▸ [Run: %s] Turn %s: the check of the work did not pass (%d before): %s",
                run_id,
                turn,
                past.returned,
                verdict.error,
            )
            returns = coding_check.RETURNS if own else coding_check.RETURNS_IDLE
            left = returns - past.returned
            if left > 0 and not verdict.final and turn < self._coding["steps"]:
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
        if verdict is not None and not verdict.passed:
            raise SafeError(verdict.error)
        await self._native_exec.update_run_status(run_id, StatusEnum.completed.value)
        for event in self._take_web_media_events():
            yield event
        # how much of the tests the platform saw, for a client that shows it (INV-COD-41)
        checked = {} if verdict is None else {"checked": verdict.checked}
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

    async def _check_ahead(
        self,
        *,
        thread_id: str,
        run_id: str,
        turn: int,
        calls: Sequence[Mapping[str, Any]],
    ) -> AsyncGenerator[str, None]:
        """Check the work of a Run that has not said that it is done, once, when the last quarter
        of its steps begins; where there is nothing to check then, behind the next ``calls`` that
        show a change. Yields the client's frames; the Run goes on in any case.

        It takes none of the tries that a reply has. A Run that was checked already knows what is
        missing, and one that changed nothing itself is not told of earlier work here.
        """
        coding = self._coding
        if (
            coding.get("mode") not in coding_tool.WRITE_MODES
            or turn + 1 >= coding["steps"]
            or not coding_tool.closing(turn + 1, coding["steps"])
        ):
            return
        changes = (
            coding_tool.changes_a_file(call.get("name"), call.get("arguments"))
            for call in calls
        )
        if coding.get("looked") and not any(changes):
            return
        coding["looked"] = True
        past = await run_tracked_sync(coding_check.past, run_id)
        if past.checked or not past.worked:
            return
        plan = await self._plan_check(run_id, self._native_exec.harness, past)
        if (
            not plan
            or plan.get("documents")
            or not plan.get("touched")
            or plan.get("own") is False
        ):
            return
        async with contextlib.aclosing(
            self._run_tests(
                plan, None, {}, past, [], thread_id=thread_id, run_id=run_id
            )
        ) as frames:
            async for frame in frames:
                yield frame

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
        reply: Optional[str],
        given: Mapping[str, bool],
        past: coding_check.Past,
        verdicts: List[coding_check.Verdict],
        *,
        thread_id: str,
        run_id: str,
        repeats: bool = False,
    ) -> AsyncGenerator[str, None]:
        """Run the project's tests as a call of the platform; its verdict goes into ``verdicts``,
        which stays empty when the owner did not say yes to it. Without a ``reply`` nobody has asked
        for this check (``_check_ahead``). With ``repeats`` the platform runs them again when a fault
        of its own cut this run short."""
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
            verdict = stands or coding_check.verdict_of(result, given, past.ended)
            verdicts.append(verdict)
            if verdict.passed:
                self._coding["told"] = verdict.told
                self._coding["checked"] = verdict.checked
            ahead = reply is None
            again = repeats and verdict.platform

            def words(of: coding_check.Verdict) -> str:
                if again:
                    return coding_check.again(of)
                if ahead:
                    return of.ahead()
                own = plan.get("own") is not False
                return of.answer(past.returned + 1, own)

            return (
                {
                    **result,
                    **plan["opened"],
                    "text": words(verdict),
                    # the client has read the command's output already: not a second time
                    "told": words(dataclasses.replace(verdict, output="")),
                    "exit_code": 0 if verdict.passed else 1,
                },
                {
                    "check": {
                        **(verdict.kept or {}),
                        **({"ahead": True} if ahead else {}),
                        **({"again": True} if again else {}),
                    }
                },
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
                        "whole": not past.ended,
                        "from_run": past.from_run,
                    },
                )
                if runs
                else functools.partial(_nothing_to_run, plan)
            ),
            conclude=conclude,
            # what a "no" does: none to the early run changes anything, one to the last fails the Run
            asked={"check": "early" if reply is None else "final"},
            # also where it ends with no result, a no or a lost worker, it takes no try
            noted={"ahead": True} if reply is None else None,
        ):
            yield frame

    async def _store_check_call(
        self, call: Dict[str, Any], reply: Optional[str], thread_id: str, run_id: str
    ) -> None:
        """The call stands in the thread as the call of this turn, with the reply's words beside it
        (INV-COD-35), before it runs: a worker that is lost meanwhile leaves a call that the next
        one can answer (INV-HRN-09). One that no reply has asked for is no step of the model's, so
        nothing is kept beside it."""
        if getattr(self, "TOOL_MESSAGE_FORMAT", None) == "legacy":
            message = f"{reply or ''}\n{self._legacy_tool_message([call])}"
            words = ""  # the text protocol's messages hold them already
        else:
            message, words = to_native_assistant_envelope([call]), reply or ""
        note = {} if reply is None else turn_note(self._coding, words, [call])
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
