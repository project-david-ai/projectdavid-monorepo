"""The coding tool's two functions, ``terminal`` and ``file_editor`` (spec 016, phase 2a).

The dispatcher reaches these handlers only for a Run whose own snapshot declares the coding tool
(``self._coding``, read once per call from the Run; INV-COD-01). Each call:

1. is an Action of the Run whose stored arguments name the operation only, never a command, a
   path or content (INV-COD-10);
2. gets a token of its own, which names the Run, the attempt that executes it and the Action,
   and lives for 60 seconds; the sandbox service presents it to Core's admission, which decides
   under the Run's row lock (INV-COD-05, PI-16);
3. runs in the attempt's gVisor session of the thread's workspace, never anywhere else
   (INV-COD-02, INV-COD-03): this module never opens a path, starts a process or falls back to
   another tool;
4. sends the client of the request that drives the Run four kinds of frames, capped like the
   model's view and never stored or logged (INV-COD-18), and gives the model the text of the
   result (a capped output with its fact line, a numbered excerpt or a fixed refusal);
5. keeps what the result says of the commands in the background with its Action (INV-COD-46), and
   what the repository tells agents, which a session reads when it opens, with the result
   (``coding_guide``, INV-COD-48).

A call that the sandbox cannot answer gets a fixed text and is not tried again (INV-COD-07).

In approve mode (tasks T045) each call but a ``view`` first waits for its owner's decision,
bounded in time, with the Run waiting for its client meanwhile; a call that is declined, or that
nobody decides in time, is not run, and the model gets a fixed text (INV-COD-27).

The owner's messages to a working Run (steering, tasks T079) are taken in by the engine at a turn
boundary, after the turn's tool results and before its next model call (PI-20).

Calls of one reply that only read run at the same time (tasks T122, INV-COD-44): the dispatcher
finds them (``coding_together``) and hands them over as a group, which the session gets in one
request; their frames, results and records stay in the order of the calls.

A Run that declares explorers (tasks T081) is also offered ``explore``: its tasks become
explorers, Runs of the same owner that read the Run's workspace in plan mode, in parallel, and
whose reports are the call's answer (``coding_explore``, INV-COD-28).

A call of ``invoke_skill`` reads a skill of the repository through the session, as a view does
(INV-COD-52), and a session's first answer brings the list of them as it brings the guide.
``task_tracker`` is Core's own: it keeps the Run's task list with its result and sends it to the
client, with no session and no yes (INV-COD-53).

A web search, a web page and a tool of an MCP server (tasks T141), which a coding Run's Assistant
has when its owner switched them on, go the same way as a call in the session: ``coding_call``, the
owner's yes where the mode asks, an Action with the operation and the facts, ``coding_result``.
What comes back is marked for the model as others' words (``coding_outside``, INV-COD-49 to 51).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import os
import time
from typing import (
    Any,
    AsyncGenerator,
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

import httpx
from anyio import CancelScope
from projectdavid_common import UtilsInterface
from projectdavid_common.validation import StatusEnum
from redis.exceptions import RedisError

from src.api.entities_api.services import (
    coding_approval,
    coding_explore,
    coding_git,
    coding_guide,
    coding_outside,
    coding_skills,
    coding_steering,
    coding_tasks,
    coding_together,
    coding_tool,
)
from src.api.entities_api.services.logging_service import LoggingUtility
from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.utilities.content_free_log import content_free

LOG = LoggingUtility()

#: The facts of a call that its Action keeps (``result``) and the ledger records.
_FACTS = (
    "operation",
    "outcome",
    "exit_code",
    "output_chars",
    "truncated",
    "duration_ms",
    "background",
)

#: What the model is told of an approve-mode call that did not run, by the decision.
_NOT_RUN = {
    coding_approval.DECLINED: coding_approval.TEXT_DECLINED,
    coding_approval.EXPIRED: coding_approval.TEXT_NOT_DECIDED,
}

#: Makes of a session's result the one that the model reads, and the facts that its Action keeps.
_Conclude = Callable[[Dict[str, Any]], Tuple[Dict[str, Any], Dict[str, Any]]]

#: The arguments of a file_editor call that its approval frame shows, besides its path.
_PROPOSED = ("file_text", "old_str", "new_str", "insert_line")


def _refused_hosts(value: Any) -> list[str]:
    """At most five host names, each a bounded printable string (phase 2b)."""
    if not isinstance(value, list):
        return []
    return [
        host
        for host in value
        if isinstance(host, str) and 0 < len(host) <= 253 and host.isprintable()
    ][:5]


#: Room for the line that says how much was left out of a text.
_OMISSION_CHARS = 64


def _no_answer(outside: Optional[coding_outside.Call]) -> str:
    """What the model is told of a call that brought nothing."""
    return (
        coding_tool.TEXT_UNAVAILABLE if outside is None else coding_outside.TEXT_FAILED
    )


def _capped(text: str, limit: int) -> str:
    """At most ``limit`` characters, head and tail kept, like the model's view of output."""
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = limit - head
    omitted = len(text) - head - tail
    return f"{text[:head]}\n[... {omitted:,} characters omitted ...]\n{text[-tail:]}"


async def _refused(why: str) -> AsyncGenerator[Dict[str, Any], None]:
    """The answer to a call that is not made: for the model, and for whoever follows the Run."""
    yield {"type": "result", "outcome": "refused", "text": why, "rest": why}


class _Budget:
    """What one call may still show a client of its output (INV-COD-18)."""

    def __init__(self, limit: int) -> None:
        self.left = limit
        self.cut = False

    def take(self, text: str) -> str:
        if self.left <= 0:
            self.cut = self.cut or bool(text)
            return ""
        part = text[: self.left]
        self.left -= len(part)
        if len(part) < len(text):
            self.cut = True
        return part


class CodingMixin:
    """Handlers of the coding tool's functions; ``self._coding`` is the Run's declaration."""

    _coding: Optional[Dict[str, str]] = None

    def _completion_budget(self, model: Any) -> Optional[int]:
        """The completion budget of a model call of this Run.

        The Assistant's maximum when it sets one; for a coding Run that leaves it on Auto, the
        model's completion cap (FR-021), because the worker's default is too small to write a
        file; otherwise Auto, as before. A ``max_completion_tokens`` that the Run request set
        bounds each of them (specs/005 INV-RUN-14).
        """
        configured = self.assistant_config.get("max_tokens", None)
        if configured is None and getattr(self, "_coding", None):
            configured = coding_tool.completion_cap(model)
        asked = (getattr(self, "_run_settings", None) or {}).get(
            "max_completion_tokens"
        )
        if asked is None:
            return configured
        limit = configured or coding_tool.completion_cap(model)
        return asked if limit is None else min(asked, limit)

    async def _refuse_cut_off_calls(
        self,
        *,
        thread_id: str,
        run_id: str,
        turn: int,
        batch: List[Dict[str, Any]],
        harness: Any,
        text: str = coding_tool.TEXT_CUT_OFF,
    ) -> None:
        """A reply that its completion budget cut off executes none of its tool calls, and neither
        does one at the last step of the Run, whose results would reach nobody.

        Each call gets a fixed text as its tool answer, the one that asks for smaller steps or
        ``text``, so the thread stays whole; nothing reaches the sandbox (INV-COD-11, INV-COD-38).
        The turn ends with its checkpoint like any other (INV-HRN-04).
        """
        LOG.warning(
            "CODING ▸ [Run: %s] Turn %s: its %d tool call(s) are not executed: %s",
            run_id,
            turn,
            len(batch),
            text,
        )
        for call in batch:
            call_id = call.get("id") or self._current_tool_call_id
            if not call_id:
                continue
            await self._native_exec.submit_tool_output(
                thread_id=thread_id,
                assistant_id=self.assistant_id,
                tool_call_id=call_id,
                content=text,
                is_error=True,
            )
        if harness is not None:
            await harness.checkpoint(turn, "continue")

    @staticmethod
    def _coding_frame(
        kind: str, run_id: str, action_id: Optional[str], **fields
    ) -> str:
        return json.dumps(
            {"type": kind, "run_id": run_id, "action_id": action_id, **fields}
        )

    async def handle_terminal(
        self,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: Any,
        tool_call_id: Optional[str] = None,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator[str, None]:
        async for chunk in self._handle_coding_call(
            coding_tool.TERMINAL,
            thread_id=thread_id,
            run_id=run_id,
            assistant_id=assistant_id,
            arguments_dict=arguments_dict,
            tool_call_id=tool_call_id,
            decision=decision,
        ):
            yield chunk

    async def handle_file_editor(
        self,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: Any,
        tool_call_id: Optional[str] = None,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator[str, None]:
        async for chunk in self._handle_coding_call(
            coding_tool.FILE_EDITOR,
            thread_id=thread_id,
            run_id=run_id,
            assistant_id=assistant_id,
            arguments_dict=arguments_dict,
            tool_call_id=tool_call_id,
            decision=decision,
        ):
            yield chunk

    async def handle_invoke_skill(
        self,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: Any,
        tool_call_id: Optional[str] = None,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator[str, None]:
        """A skill of the repository, read through the session like a view of a file."""
        async for chunk in self._handle_coding_call(
            coding_tool.INVOKE_SKILL,
            thread_id=thread_id,
            run_id=run_id,
            assistant_id=assistant_id,
            arguments_dict=arguments_dict,
            tool_call_id=tool_call_id,
            decision=decision,
        ):
            yield chunk

    async def handle_task_tracker(
        self,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: Any,
        tool_call_id: Optional[str] = None,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator[str, None]:
        """The Run's task list, written or read (INV-COD-53). Core keeps it with the call's
        result: there is no session, and nothing of it reaches the workspace. A written list
        goes to the client in a ``coding_tasks`` frame."""
        arguments = self._coding_arguments(arguments_dict)
        coding = getattr(self, "_coding", None)
        harness = getattr(self._native_exec, "harness", None)
        stored = {"operation": coding_tool.operation(coding_tool.TASK_TRACKER, {})}
        if coding is None or harness is None:
            await self._native_exec.submit_failed_tool_execution(
                tool_name=coding_tool.TASK_TRACKER,
                run_id=run_id,
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                error_message=coding_tool.TEXT_UNAVAILABLE,
                function_args=stored,
                decision=decision,
            )
            return

        await self._native_exec.update_run_status(run_id, StatusEnum.in_progress.value)
        action = await self._native_exec.create_action(
            tool_name=coding_tool.TASK_TRACKER,
            run_id=run_id,
            tool_call_id=tool_call_id,
            function_args=stored,
            decision=decision,
        )
        action_id = getattr(action, "id", None)
        tasks, outcome = None, "ok"
        if coding_tasks.is_plan(arguments):
            tasks, refusal = coding_tasks.parse(arguments)
            if tasks is None:
                text, outcome = refusal, "refused"
            else:
                coding["tasks"] = tasks
                text = coding_tasks.result_text(tasks)
                yield self._coding_frame("coding_tasks", run_id, action_id, tasks=tasks)
        elif arguments.get("command") == "view":
            text = coding_tasks.view_text(coding.get("tasks"))
        else:
            text, outcome = coding_tasks.TEXT_COMMAND, "refused"
        await self._native_exec.submit_tool_output(
            thread_id=thread_id,
            assistant_id=assistant_id,
            tool_call_id=tool_call_id,
            content=text,
            action_id=action_id,
            is_error=outcome != "ok",
            coding_tasks=tasks,
        )
        if action_id:
            await self._native_exec.update_action_status(
                action_id,
                StatusEnum.completed.value,
                result={
                    "operation": stored["operation"],
                    "outcome": outcome,
                    "output_chars": len(text),
                    "truncated": False,
                    "duration_ms": 0,
                },
            )

    async def handle_web_call(
        self,
        name: str,
        *,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: Any,
        tool_call_id: Optional[str] = None,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator[str, None]:
        """A coding Run's call of one of the platform's web tools (INV-COD-49 to 51).

        The tool itself is the one of every Assistant. It is given what the call names and
        nothing else, and it opens a page only at an address that is known.
        """
        arguments = self._coding_arguments(arguments_dict)
        operation = coding_outside.WEB_TOOLS[name]
        asked, refusal = coding_outside.parameters(operation, arguments)
        if refusal is None and "url" in asked:
            found = await run_tracked_sync(
                coding_outside.known, run_id, thread_id, asked["url"]
            )
            if found is None:
                refusal = coding_outside.TEXT_ADDRESS
            else:
                asked["url"] = found
        given = dict(asked)
        if operation == coding_outside.WEB_READ and isinstance(
            arguments.get("force_refresh"), bool
        ):
            given["force_refresh"] = arguments["force_refresh"]

        async def answer(action: Any) -> AsyncGenerator[Dict[str, Any], None]:
            kept = coding_outside.Kept(action)
            async for frame in self._execute_web_tool_logic(
                tool_name=name,
                required_keys=list(coding_outside.NEEDS[operation]),
                thread_id=thread_id,
                run_id=run_id,
                assistant_id=assistant_id,
                arguments_dict=given,
                tool_call_id=tool_call_id,
                decision=decision,
                keeper=kept,
            ):
                yield {"type": "frame", "frame": frame}
            yield {"type": "result", "text": kept.text, "is_error": kept.is_error}

        async for chunk in self._handle_coding_call(
            name,
            thread_id=thread_id,
            run_id=run_id,
            assistant_id=assistant_id,
            arguments_dict=arguments,
            tool_call_id=tool_call_id,
            decision=decision,
            outside=coding_outside.Call(
                operation=operation,
                shown=asked,
                source=coding_outside.SOURCES[operation],
                answer=answer,
                refusal=refusal,
            ),
        ):
            yield chunk

    async def handle_mcp_call(
        self,
        executor: Any,
        call: Any,
        *,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator[str, None]:
        """A coding Run's call of a tool of an MCP server (INV-COD-49, INV-COD-50).

        The Run stays in progress while the server works: nobody but the engine answers it.
        """
        server, tool = (
            " ".join(coding_outside.clean(name).split())
            for name in (executor.server_name, executor.tool.remote_name)
        )
        asked = coding_outside.written(call.arguments)
        if not coding_approval.asks(
            getattr(self, "_coding", None), coding_outside.MCP_CALL
        ):  # nobody decides by what they are shown of it
            asked = _capped(asked, coding_tool.max_output_chars())

        async def answer(action: Any) -> AsyncGenerator[Dict[str, Any], None]:
            with content_free():
                result = await self._execute_mcp_tool_with_run_cancellation(
                    executor=executor, call=call, action=action
                )
            if result is None:
                yield {"type": "cancelled"}
                return
            yield {
                "type": "result",
                "text": result.content,
                "is_error": result.is_error,
            }

        async for chunk in self._handle_coding_call(
            call.name,
            thread_id=call.thread_id,
            run_id=call.run_id,
            assistant_id=call.assistant_id,
            arguments_dict=call.arguments,
            tool_call_id=call.tool_call_id,
            decision=decision,
            outside=coding_outside.Call(
                operation=coding_outside.MCP_CALL,
                shown={
                    "server": server,
                    "name": tool,
                    "arguments": asked,
                },
                source=coding_outside.MCP_SOURCE.format(server=server),
                answer=answer,
            ),
        ):
            yield chunk

    async def _handle_coding_call(
        self,
        tool: str,
        *,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: Any,
        tool_call_id: Optional[str],
        decision: Optional[Dict],
        outside: Optional[coding_outside.Call] = None,
    ) -> AsyncGenerator[str, None]:
        arguments = self._coding_arguments(arguments_dict)
        if outside is None:
            operation = coding_tool.operation(tool, arguments)
            stored = coding_tool.stored_arguments(tool, arguments)
        else:
            operation = outside.operation
            stored = {"operation": operation}
        coding = getattr(self, "_coding", None)
        harness = getattr(self._native_exec, "harness", None)

        if coding is None or harness is None:
            # The gate refuses these names for any other Run; this is the second lock.
            await self._native_exec.submit_failed_tool_execution(
                tool_name=tool,
                run_id=run_id,
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                error_message=_no_answer(outside),
                function_args=stored,
                decision=decision,
            )
            return

        # Nobody is asked about a call that is not made, and none is made that its owner would have
        # to be asked about without being shown all of it.
        refusal = outside.refusal if outside is not None else None
        waits = refusal is None and coding_approval.asks(coding, operation)
        if waits and coding_approval.too_long(
            self._proposed(tool, arguments) if outside is None else outside.shown
        ):
            waits, refusal = False, coding_approval.TEXT_TOO_LONG
        ask = None
        if waits and operation in ("command", "input"):
            # Whoever says yes to a command says it for the shell that the last ones left, in the
            # folder where they have seen it. The session can end while they decide.
            shell, gone = await run_tracked_sync(
                coding_approval.written_for, run_id, harness.turn
            )
            if gone:
                waits, refusal = False, gone
            ask = functools.partial(
                self._ask_session, run_id, harness, tool, arguments, follows=shell
            )
        async for chunk in self._run_coding_call(
            tool,
            arguments,
            operation=operation,
            thread_id=thread_id,
            run_id=run_id,
            assistant_id=assistant_id,
            tool_call_id=tool_call_id,
            waits=waits,
            decision=decision,
            ask=ask,
            outside=outside,
            refusal=refusal,
        ):
            yield chunk

    async def _run_coding_call(
        self,
        tool: str,
        arguments: Mapping[str, Any],
        *,
        operation: str,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        tool_call_id: Optional[str],
        waits: bool,
        decision: Optional[Dict] = None,
        ask: Optional[Callable[[Optional[str]], AsyncGenerator]] = None,
        conclude: Optional[_Conclude] = None,
        outside: Optional[coding_outside.Call] = None,
        refusal: Optional[str] = None,
        noted: Optional[Mapping[str, Any]] = None,
    ) -> AsyncGenerator[str, None]:
        """One call as its Action, its frames and its answer.

        A model's call asks the session for what its arguments say, or through ``ask``, which gets
        the Action's id and gives the session's messages. One with ``outside`` asks elsewhere
        (INV-COD-50), and one with a ``refusal`` is answered with that text and asks nobody. The
        platform's one reading of a change (INV-COD-55) gives ``conclude`` beside ``ask``, which
        makes of the result what the model reads. ``noted`` is what its Action keeps beside the
        operation, from the start on.
        """
        harness = self._native_exec.harness
        # A worker ends a turn with calls by leaving the Run waiting for their answers
        # (``action_required``), and Core's admission says yes only to a Run in progress
        # (INV-COD-05). The attempt puts its Run back in progress first, under the Run's row
        # lock, and like a platform tool's own status write this one must succeed before the
        # call has an Action (GAP-56). A call that waits for its owner's yes (approve mode)
        # leaves the Run waiting for its client until the yes comes (INV-COD-27).
        await self._native_exec.update_run_status(
            run_id,
            StatusEnum.pending_action.value if waits else StatusEnum.in_progress.value,
        )

        action = await self._native_exec.create_action(
            tool_name=tool,
            run_id=run_id,
            tool_call_id=tool_call_id,
            function_args={"operation": operation, **(noted or {})},
            decision=decision,
        )
        action_id = getattr(action, "id", None)
        limit = coding_tool.max_output_chars()
        yield self._coding_call_frame(
            run_id, action_id, tool, operation, arguments, outside, whole=waits
        )

        if waits:
            approval = coding_approval.REQUIRED
            if action_id:
                await self._native_exec.update_action_status(
                    action_id,
                    StatusEnum.pending.value,
                    result={"operation": operation, "approval": approval},
                )
                yield self._coding_frame(
                    "coding_approval",
                    run_id,
                    action_id,
                    tool=tool,
                    operation=operation,
                    seconds=coding_approval.approval_seconds(),
                    **(
                        outside.shown
                        if outside is not None
                        else {
                            **self._about(tool, arguments),
                            **self._proposed(tool, arguments),
                        }
                    ),
                )
                approval = await self._coding_decision(run_id, action_id)
            # The wait is over, whatever its end: the attempt works again, and an approved
            # call runs as in build mode.
            await self._native_exec.update_run_status(
                run_id, StatusEnum.in_progress.value
            )
            if approval != coding_approval.APPROVED:
                async for frame in self._not_run(
                    run_id,
                    thread_id=thread_id,
                    assistant_id=assistant_id,
                    tool_call_id=tool_call_id,
                    action_id=action_id,
                    operation=operation,
                    approval=approval,
                    outside=outside,
                ):
                    yield frame
                return

        if refusal is not None:
            messages = _refused(refusal)
        elif outside is not None:
            messages = self._outside_answer(outside, action, limit)
        else:
            ask = ask or functools.partial(
                self._ask_session, run_id, harness, tool, arguments
            )
            messages = ask(action_id)
        async for frame in self._coding_outcome(
            messages,
            thread_id=thread_id,
            run_id=run_id,
            assistant_id=assistant_id,
            tool_call_id=tool_call_id,
            action_id=action_id,
            operation=operation,
            added={"approval": coding_approval.APPROVED} if waits else {},
            conclude=conclude,
            outside=outside,
        ):
            yield frame

    async def handle_coding_calls_together(
        self,
        members: List[coding_together.Member],
        *,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator[str, None]:
        """Calls of one reply that only read, run at the same time (INV-COD-44).

        Each is an Action of its own, admitted, recorded and answered like any other call, and
        the session gets them in one request. The client's frames and the thread's results come
        in the order of the calls, one call's after another's, whichever ended first: what a
        call says while an earlier one is not through waits for its turn.
        """
        harness = self._native_exec.harness
        # As for a single call, the Run is in progress before a call has its Action (GAP-56).
        await self._native_exec.update_run_status(run_id, StatusEnum.in_progress.value)
        operations = [
            coding_tool.operation(member.tool, member.arguments) for member in members
        ]
        actions = [
            await self._native_exec.create_action(
                tool_name=member.tool,
                run_id=run_id,
                tool_call_id=member.call_id,
                function_args={"operation": operation},
                decision=decision,
            )
            for member, operation in zip(members, operations)
        ]
        action_ids = [getattr(action, "id", None) for action in actions]
        async with contextlib.aclosing(
            self._ask_session_together(run_id, harness, members, action_ids)
        ) as messages:
            answers = coding_together.Answers(messages, len(members))
            for place, member in enumerate(members):
                if place:
                    # As between two calls that run one after another: a Run that has ended
                    # meanwhile gets no more results.
                    await self._native_exec.assert_execution_active(run_id)
                yield self._coding_call_frame(
                    run_id,
                    action_ids[place],
                    member.tool,
                    operations[place],
                    member.arguments,
                )
                async for frame in self._coding_outcome(
                    answers.of(place),
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    tool_call_id=member.call_id,
                    action_id=action_ids[place],
                    operation=operations[place],
                    added={"together": len(members)},
                    beside=action_ids,
                ):
                    yield frame

    @staticmethod
    async def _ask_session(
        run_id: str,
        harness: Any,
        tool: str,
        arguments: Mapping[str, Any],
        action_id: Optional[str],
        *,
        follows: Optional[str] = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """The session's messages of one call, asked for with the call's own token; one that
        ``follows`` another call runs only in that one's session (INV-COD-27)."""
        if not action_id:
            raise ValueError("The call has no Action.")
        token = coding_tool.mint_token(
            run_id=run_id, attempt_id=harness.epoch_id, action_id=action_id
        )
        async for message in coding_tool.stream_call(token, tool, arguments, follows):
            yield message

    async def _ask_session_together(
        self,
        run_id: str,
        harness: Any,
        members: List[coding_together.Member],
        action_ids: List[Optional[str]],
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """The session's messages of calls that run at the same time, each with its call's
        place, asked for with one token that names every call's Action."""
        token = coding_tool.mint_token(
            run_id=run_id, attempt_id=harness.epoch_id, action_ids=action_ids
        )
        try:
            async for message in coding_tool.stream_calls(
                token, [member.request() for member in members]
            ):
                yield message
        except coding_tool.CallsNotServed:
            # A sandbox service of an older release: nothing has run, and the calls run there
            # one after another.
            for place, member in enumerate(members):
                async for message in self._ask_session(
                    run_id, harness, member.tool, member.arguments, action_ids[place]
                ):
                    yield {**message, "call": place}

    def _coding_call_frame(
        self,
        run_id: str,
        action_id: Optional[str],
        tool: str,
        operation: str,
        arguments: Mapping[str, Any],
        outside: Optional[coding_outside.Call] = None,
        *,
        whole: bool = False,
    ) -> str:
        """The frame that names a call to the client, with its command or its path, or with what a
        call outside the session asks: ``whole`` where its owner decides on it."""

        def text(name: str, limit: int) -> str:
            value = arguments.get(name)
            value = value if isinstance(value, str) else ""
            return value if whole else _capped(value, limit)

        fields: Dict[str, Any] = {
            "tool": tool,
            "operation": operation,
            "mode": self._coding.get("mode"),
            **(self._about(tool, arguments) if outside is None else outside.shown),
        }
        if tool == coding_tool.TERMINAL:
            fields["command"] = text("command", coding_tool.max_output_chars())
        elif tool == coding_tool.INVOKE_SKILL:
            fields["name"] = text("name", 64)
        elif outside is None:
            fields["path"] = text("path", 4096)
        return self._coding_frame("coding_call", run_id, action_id, **fields)

    @staticmethod
    def _about(tool: str, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        """What the call is for, in the model's own words (INV-COD-47), and what it has to do with
        the background: whoever follows or approves the work sees both."""
        note = coding_tool.note(arguments)
        return {
            **({"note": note} if note else {}),
            **coding_tool.background_of(tool, arguments),
        }

    async def _coding_outcome(
        self,
        messages: AsyncGenerator[Dict[str, Any], None],
        *,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        tool_call_id: Optional[str],
        action_id: Optional[str],
        operation: str,
        added: Mapping[str, Any],
        beside: Sequence[Optional[str]] = (),
        conclude: Optional[_Conclude] = None,
        outside: Optional[coding_outside.Call] = None,
    ) -> AsyncGenerator[str, None]:
        """What a call shows and leaves behind: its output as it comes, then its result, for the
        client, the thread, its Action and the ledger. ``added`` joins the facts that its Action
        keeps; ``beside`` are the Actions of the calls that run at the same time; ``outside`` is
        the call itself where it asked outside the session.
        """
        coding = self._coding
        harness = self._native_exec.harness
        limit = coding_tool.max_output_chars()
        result: Optional[Dict[str, Any]] = None
        budget = _Budget(limit)
        try:
            async for message in messages:
                kind = message.get("type")
                if outside is not None and kind == "frame":
                    yield message["frame"]
                elif outside is not None and kind == "cancelled":
                    return
                elif kind == "output":
                    data = message.get("data")
                    piece = budget.take(data if isinstance(data, str) else "")
                    if piece:
                        yield self._coding_frame(
                            "coding_output", run_id, action_id, content=piece
                        )
                elif kind == "result":
                    result = message
                    break
        except (httpx.HTTPError, ValueError, RuntimeError) as exc:
            # Only the kind of failure is logged: never the call, its output or its path.
            LOG.warning(
                "CODING ▸ call of run %s failed: %s", run_id, type(exc).__name__
            )
            result = None

        if result is None:
            result = {
                "outcome": "failed",
                "text": _no_answer(outside),
                "rest": "",
                "exit_code": None,
                "output_chars": 0,
                "truncated": False,
                "duration_ms": 0,
                "still_running": False,
                "edit": None,
                "background": [],
            }
        if conclude is not None:
            result, kept = conclude(result)
            added = {**added, **kept}

        rest = result.get("rest")
        if isinstance(rest, str) and rest:
            piece = budget.take(rest)
            if piece:
                yield self._coding_frame(
                    "coding_output", run_id, action_id, content=piece
                )

        edit = result.get("edit")
        if isinstance(edit, Mapping) and isinstance(edit.get("diff"), str):
            yield self._coding_frame(
                "coding_edit",
                run_id,
                action_id,
                path=_capped(str(edit.get("path") or ""), 4096),
                operation=operation,
                diff=_capped(edit["diff"], limit),
            )

        facts = {**self._coding_facts(result, operation), **added}
        if result.get("new_shell") is True:
            facts["new_shell"] = True
        frame_fields: Dict[str, Any] = {}
        if facts.get("background"):
            frame_fields["background"] = facts["background"]
        # What the repository tells agents, unless the thread was told this very text before.
        guide = coding_guide.accept(
            result.get("guide"), coding.get("guide"), coding_guide.max_chars()
        )
        if guide is not None:
            coding["guide"] = guide["sha256"]
            frame_fields["guide"] = facts["guide"] = coding_guide.facts(guide)
        # The repository's skills, unless the thread was told this very list before, or the Run
        # is offered no invoke_skill of the coding tool's (INV-COD-52).
        skills = (
            coding_skills.accept(
                result.get("skills"), coding.get("skills"), coding_skills.max_chars()
            )
            if coding_tool.INVOKE_SKILL in coding_tool.engine_tools(coding)
            else None
        )
        if skills is not None:
            coding["skills"] = skills["sha256"]
            frame_fields["skills"] = coding_skills.shown(skills)
            facts["skills"] = coding_skills.facts(skills)
        new_session = (
            result.get("session_opened") is True
            and facts["outcome"] != "failed"
            and await run_tracked_sync(
                coding_tool.called_before, thread_id, [action_id, *beside]
            )
        )
        if new_session:
            frame_fields["new_session"] = facts["new_session"] = True
        # What the model is told of a call of the platform's own, for its owner.
        told = result.get("told")
        if isinstance(told, str) and told:
            frame_fields["told"] = _capped(told, limit)
        if outside is None and coding.get("git") in (coding_git.FETCH, coding_git.PUSH):
            # The pushes that the session made during the call (phase 2c), read from the git
            # proxy once the call has ended: their facts join the Action, and the ledger
            # records one event each in the transaction that ends it (INV-COD-24); the client
            # also sees the branch, which nothing stores.
            pushes = await self._coding_pushes(run_id, harness)
            if pushes:
                facts["pushes"] = [
                    {key: value for key, value in push.items() if key != "branch"}
                    for push in pushes
                ]
            frame_fields["pushes"] = [
                {
                    "branch": push.get("branch"),
                    "outcome": push["outcome"],
                    "old_commit": push.get("old_commit"),
                    "new_commit": push.get("new_commit"),
                }
                for push in pushes
            ]
        yield self._coding_frame(
            "coding_result",
            run_id,
            action_id,
            outcome=facts["outcome"],
            exit_code=facts.get("exit_code"),
            duration_ms=facts["duration_ms"],
            truncated=facts["truncated"] or budget.cut,
            # The hosts that the egress proxy refused during the call (phase 2b): for the
            # client's view only, never the Action or the ledger (INV-COD-10).
            refused_hosts=_refused_hosts(result.get("refused_hosts")),
            **frame_fields,
        )

        text = result.get("text")
        skill = result.get("skill")
        if isinstance(skill, Mapping) and facts["outcome"] == "ok":
            text = coding_skills.answer(skill, text if isinstance(text, str) else "")
        elif not isinstance(text, str) or not text:
            text = _no_answer(outside)
        if new_session:
            text = f"{coding_tool.TEXT_NEW_SESSION}\n{text}"
        failed = facts["outcome"] == "failed"
        await self._native_exec.submit_tool_output(
            thread_id=thread_id,
            assistant_id=assistant_id,
            tool_call_id=tool_call_id,
            content=text,
            action_id=action_id,
            is_error=facts["outcome"] in ("failed", "refused"),
            coding_guide=guide,
            coding_skills=skills,
            coding_outside=outside
            and {**coding_outside.beside(outside), **result.get("place", {})},
        )
        if action_id:
            await self._native_exec.update_action_status(
                action_id,
                StatusEnum.failed.value if failed else StatusEnum.completed.value,
                result=facts,
            )

    @staticmethod
    async def _outside_answer(
        outside: coding_outside.Call, action: Any, limit: int
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """What a call outside the session brings, in the shape in which the sandbox answers."""
        if not getattr(action, "id", None):
            raise ValueError("The call has no Action.")
        started = time.monotonic()
        async for message in outside.answer(action):
            if message["type"] != "result":
                yield message
                continue
            text, most = message["text"], limit - _OMISSION_CHARS
            yield {
                "type": "result",
                "output_chars": len(text),
                "truncated": len(text) > most,
                "duration_ms": int((time.monotonic() - started) * 1000),
                **coding_outside.answered(
                    outside, _capped(text, most), is_error=message["is_error"]
                ),
            }

    async def handle_explore(
        self,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: Any,
        tool_call_id: Optional[str] = None,
        decision: Optional[Dict] = None,
        *,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        provider_key_id: Optional[str] = None,
        project_david_api_key: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """An ``explore`` call: its tasks become explorers, whose reports are its answer.

        The call is one Action whose stored arguments hold the number of tasks only, never a
        task (INV-COD-10). Each explorer is a Run of the Run's owner, with the Run's model and
        provider credential, run through Core's own completions route with the owner's key: it
        is admitted, billed and recorded like any other Run, and Core's admission gives its
        calls a read-only session on this Run's workspace while this call is open
        (INV-COD-28). The client of the request sees ``coding_explore`` frames: the call's
        start, each explorer's start, calls and end, and the call's end. A call needs no
        approval in approve mode: its explorers change nothing.
        """
        arguments = self._coding_arguments(arguments_dict)
        coding = getattr(self, "_coding", None)
        harness = getattr(self._native_exec, "harness", None)
        count = coding_tool.explorer_count(coding)
        tasks = coding_explore.tasks_of(arguments, count) if count else None
        stored = {"operation": coding_explore.TOOL, "tasks": len(tasks or ())}

        if harness is None or count == 0:
            # The dispatcher routes the name only for a Run that declares explorers; a
            # deployment that switched them off since the Run began gets the fixed text.
            await self._native_exec.submit_failed_tool_execution(
                tool_name=coding_explore.TOOL,
                run_id=run_id,
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                error_message=coding_explore.TEXT_UNAVAILABLE,
                function_args=stored,
                decision=decision,
            )
            return

        # Like a coding call, the call has its Action only once the Run is in progress again
        # (GAP-56): an explorer's admission reads both.
        await self._native_exec.update_run_status(run_id, StatusEnum.in_progress.value)
        action = await self._native_exec.create_action(
            tool_name=coding_explore.TOOL,
            run_id=run_id,
            tool_call_id=tool_call_id,
            function_args=stored,
            decision=decision,
        )
        action_id = getattr(action, "id", None)
        started = time.monotonic()

        def frame(event: str, **fields: Any) -> str:
            return self._coding_frame(
                "coding_explore", run_id, action_id, event=event, **fields
            )

        if tasks is None:
            yield frame("refused")
            await self._native_exec.submit_tool_output(
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                content=coding_explore.TEXT_TASKS.format(count=count),
                action_id=action_id,
                is_error=True,
            )
            if action_id:
                await self._native_exec.update_action_status(
                    action_id,
                    StatusEnum.completed.value,
                    result=coding_explore.facts([], "refused", 0),
                )
            return

        explorers = [
            coding_explore.Explorer(index=index, task=task)
            for index, task in enumerate(tasks, 1)
        ]
        seconds = coding_explore.explorer_seconds()
        yield frame("started", tasks=len(explorers))
        # Closed with the call: a stream that closes stops the explorers at once (E31).
        async with contextlib.aclosing(
            self._explore(
                run_id,
                action_id,
                explorers,
                seconds=seconds,
                model=model,
                api_key=api_key,
                provider_key_id=provider_key_id,
                project_david_api_key=project_david_api_key,
                frame=frame,
            )
        ) as exploring:
            async for chunk in exploring:
                yield chunk

        outcome = (
            "ok"
            if any(
                explorer.outcome == coding_explore.COMPLETED and explorer.report
                for explorer in explorers
            )
            else "failed"
        )
        yield frame(
            "finished",
            outcome=outcome,
            explorers=[
                {"explorer": explorer.index, "outcome": explorer.outcome}
                for explorer in explorers
            ],
        )
        await self._native_exec.submit_tool_output(
            thread_id=thread_id,
            assistant_id=assistant_id,
            tool_call_id=tool_call_id,
            content=coding_explore.answer(
                explorers, seconds, coding_tool.max_output_chars()
            ),
            action_id=action_id,
            is_error=outcome != "ok",
        )
        if action_id:
            await self._native_exec.update_action_status(
                action_id,
                (
                    StatusEnum.completed.value
                    if outcome == "ok"
                    else StatusEnum.failed.value
                ),
                result=coding_explore.facts(
                    explorers, outcome, int((time.monotonic() - started) * 1000)
                ),
            )

    async def _explore(
        self,
        run_id: str,
        action_id: Optional[str],
        explorers: List[Any],
        *,
        seconds: int,
        model: Optional[str],
        api_key: Optional[str],
        provider_key_id: Optional[str],
        project_david_api_key: Optional[str],
        frame: Any,
    ) -> AsyncGenerator[str, None]:
        """Run the explorers in parallel, passing on their frames as they come: with this
        request's model, which the route stored on the Run before it began."""
        base_url = os.getenv("ASSISTANTS_BASE_URL")
        if not action_id or not project_david_api_key or not base_url:
            # Nothing to run them with: each says that it could not start.
            return
        try:
            run = await self._native_exec.retrieve_run(run_id)
            model = (
                model.strip()
                if isinstance(model, str) and model.strip()
                else str(run.model or "").strip()
            )
            owner_id = run.user_id
            if not model or not owner_id:
                raise ValueError("The Run has no model or no owner.")
            assistant = await coding_explore.create_assistant(
                self._native_exec,
                owner_id=owner_id,
                model=model,
                environment=self._coding.get(
                    "environment", coding_tool.DEFAULT_ENVIRONMENT
                ),
                steps=self._coding["steps"],
            )
        except Exception as exc:
            LOG.warning(
                "CODING ▸ [Run: %s] explorers not started: %s",
                run_id,
                type(exc).__name__,
            )
            return
        parent = coding_explore.Parent(
            owner_id=owner_id,
            run_id=run_id,
            action_id=action_id,
            model=model,
            core_key=project_david_api_key,
            base_url=base_url.rstrip("/"),
            credential=coding_explore.credential(
                model, api_key=api_key, provider_key_id=provider_key_id
            ),
        )
        events: asyncio.Queue = asyncio.Queue()
        workers = [
            asyncio.ensure_future(
                coding_explore.run_explorer(
                    self._native_exec,
                    parent,
                    explorer,
                    assistant_id=assistant.id,
                    seconds=seconds,
                    on_event=events.put_nowait,
                )
            )
            for explorer in explorers
        ]
        ask_at = time.monotonic() + coding_explore.ACTIVE_POLL_SECONDS
        getter: Optional[asyncio.Future] = None
        try:
            while True:
                while not events.empty():
                    event = events.get_nowait()
                    yield frame(event.pop("event"), **event)
                waiting = [worker for worker in workers if not worker.done()]
                if not waiting:
                    break
                if time.monotonic() >= ask_at:
                    await self._still_exploring(run_id)
                    ask_at = time.monotonic() + coding_explore.ACTIVE_POLL_SECONDS
                getter = asyncio.ensure_future(events.get())
                done, _ = await asyncio.wait(
                    [getter, *waiting],
                    timeout=max(0.0, ask_at - time.monotonic()),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if getter in done:
                    event = getter.result()
                    yield frame(event.pop("event"), **event)
                else:
                    # Not waited for: a cancel that came in that moment would be lost.
                    getter.cancel()
        finally:
            if getter is not None:
                getter.cancel()
            for worker in workers:
                if not worker.done():
                    worker.cancel()
            # Shielded: the request of a client that went away is cancelled again at every
            # wait, and would leave the Assistant behind.
            with CancelScope(shield=True):
                await asyncio.gather(*workers, return_exceptions=True)
                if all(explorer.ended for explorer in explorers):
                    # Every explorer's Run has ended, also when the stream closed: their
                    # Assistant goes too.
                    await coding_explore.delete_assistant(
                        self._native_exec, owner_id, assistant.id
                    )

    async def _still_exploring(self, run_id: str) -> None:
        """Stop here when the Run has been cancelled, as every other wait of a Run does.

        A failure to ask is no answer: the explorers go on, and the next beat asks again.
        """
        try:
            await self._native_exec.assert_execution_active(run_id)
        except Exception as exc:
            LOG.warning(
                "CODING ▸ [Run: %s] the Run's state could not be read: %s",
                run_id,
                type(exc).__name__,
            )

    @staticmethod
    def _proposed(tool: str, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        """What an approve-mode call would do, for its owner's eyes only (INV-COD-18).

        The command or the typed input of a terminal call; the path of a file_editor call and
        the text that it would write or replace. Whole: a text that is cut here is one that runs
        without having been shown (``coding_approval.too_long``).
        """
        if tool == coding_tool.TERMINAL:
            command = arguments.get("command")
            return {"command": command if isinstance(command, str) else ""}
        path = arguments.get("path")
        proposed: Dict[str, Any] = {"path": path if isinstance(path, str) else ""}
        for key in _PROPOSED:
            value = arguments.get(key)
            if key == "insert_line":
                if isinstance(value, int) and not isinstance(value, bool):
                    proposed[key] = value
            elif isinstance(value, str):
                proposed[key] = value
        return proposed

    async def _coding_decision(self, run_id: str, action_id: str) -> str:
        """Wait for the owner's decision on a call: approved, declined, or expired at the end.

        The wait is bounded (``CODING_APPROVAL_SECONDS``); a Run that is cancelled meanwhile
        stops here like any other, and its stream's end cancels it as before (research E31).
        """
        deadline = time.monotonic() + coding_approval.approval_seconds()
        while True:
            decided = await asyncio.to_thread(coding_approval.decided, action_id)
            if decided is not None:
                return decided
            if time.monotonic() >= deadline:
                return await asyncio.to_thread(coding_approval.close_wait, action_id)
            await self._native_exec.assert_execution_active(run_id)
            await asyncio.sleep(coding_approval.POLL_SECONDS)

    async def _not_run(
        self,
        run_id: str,
        *,
        thread_id: str,
        assistant_id: str,
        tool_call_id: Optional[str],
        action_id: Optional[str],
        operation: str,
        approval: str,
        outside: Optional[coding_outside.Call] = None,
    ) -> AsyncGenerator[str, None]:
        """A call that waited and that its owner declined, or that nobody decided in time."""
        approval = (
            approval
            if approval in (coding_approval.DECLINED, coding_approval.EXPIRED)
            else coding_approval.EXPIRED
        )
        yield self._coding_frame(
            "coding_result",
            run_id,
            action_id,
            outcome=approval,
            exit_code=None,
            duration_ms=0,
            truncated=False,
            refused_hosts=[],
        )
        await self._native_exec.submit_tool_output(
            thread_id=thread_id,
            assistant_id=assistant_id,
            tool_call_id=tool_call_id,
            content=_NOT_RUN[approval],
            action_id=action_id,
            is_error=True,
            coding_outside=outside and coding_outside.beside(outside),
        )
        if action_id:
            await self._native_exec.update_action_status(
                action_id,
                (
                    StatusEnum.cancelled.value
                    if approval == coding_approval.DECLINED
                    else StatusEnum.expired.value
                ),
                result={
                    "operation": operation,
                    "outcome": approval,
                    "output_chars": 0,
                    "truncated": False,
                    "duration_ms": 0,
                    "approval": approval,
                },
            )

    async def _take_in_steering(
        self, harness: Any, run_id: str, thread_id: str, turn: int
    ) -> Optional[str]:
        """Take in the owner's waiting messages at a turn boundary (PI-20).

        The engine calls this after every tool result of the turn and before the next model
        call: the messages become ``user`` messages of the thread, in the order they were sent,
        written with the ledger's record of them by the attempt that holds the Run. A write that
        fails, as a superseded attempt's does, puts them back for the attempt that holds the Run
        and the failure goes on; an attempt that is over names them as not taken in. A queue that
        cannot be read is read again at the next boundary.
        """
        owner = getattr(harness, "owner_id", None)
        if not owner:
            return None
        # A Run that has ended takes nothing in: it stops here, and what waits is dropped.
        await self._native_exec.assert_execution_active(run_id)
        try:
            messages = await run_tracked_sync(coding_steering.take, owner, run_id)
        except RedisError:
            LOG.warning("CODING ▸ [Run: %s] steering queue unavailable", run_id)
            return None
        if not messages:
            return None
        rows = coding_steering.message_rows(
            messages,
            run_id=run_id,
            thread_id=thread_id,
            assistant_id=getattr(self, "assistant_id", None),
            message_id=UtilsInterface.IdentifierService.generate_message_id,
        )
        try:
            taken = await harness.take_in(rows, turn)
        except BaseException:
            # The messages left the queue and nothing was written, whatever stopped the write: a
            # superseded attempt (HarnessFenced), a database that failed, a Run that was
            # cancelled. They are put back for the attempt that holds the Run, and the failure
            # goes on.
            try:
                await run_tracked_sync(coding_steering.requeue, owner, run_id, messages)
            except RedisError:
                LOG.warning("CODING ▸ [Run: %s] steering not put back", run_id)
            raise
        return self._coding_frame(
            "coding_steering",
            run_id,
            None,
            status="taken" if taken else "left",
            ids=[message["id"] for message in messages],
        )

    async def _steering_left(self, harness: Any, run_id: str) -> Optional[str]:
        """Name the messages that the Run did not take in before it ended (PI-20)."""
        owner = getattr(harness, "owner_id", None)
        if not owner:
            return None
        try:
            messages = await run_tracked_sync(coding_steering.take, owner, run_id)
        except RedisError:
            return None
        if not messages:
            return None
        return self._coding_frame(
            "coding_steering",
            run_id,
            None,
            status="left",
            ids=[message["id"] for message in messages],
        )

    async def _discard_steering(self, harness: Any, run_id: str) -> None:
        """Drop what still waits for the Run once it has ended (a Run that goes on keeps it)."""
        owner = getattr(harness, "owner_id", None)
        if not owner:
            return
        try:
            await run_tracked_sync(coding_steering.discard_if_ended, owner, run_id)
        except Exception as exc:
            LOG.warning(
                "CODING ▸ [Run: %s] steering not discarded: %s",
                run_id,
                type(exc).__name__,
            )

    @staticmethod
    async def _coding_pushes(run_id: str, harness: Any) -> List[Dict[str, Any]]:
        """The attempt's pushes since the last read; none when the proxy cannot say."""
        attempt_id = getattr(harness, "epoch_id", None)
        if not attempt_id:
            return []
        try:
            return await asyncio.to_thread(coding_git.take_pushes, run_id, attempt_id)
        except Exception as exc:  # the record is best effort; the call's result stands
            LOG.warning(
                "CODING ▸ pushes of run %s not read: %s", run_id, type(exc).__name__
            )
            return []

    @staticmethod
    def _coding_arguments(arguments_dict: Any) -> Dict[str, Any]:
        if isinstance(arguments_dict, dict):
            return arguments_dict
        if isinstance(arguments_dict, str):
            try:
                parsed = json.loads(arguments_dict)
            except ValueError:
                return {}
            return parsed if isinstance(parsed, dict) else {}
        return {}

    @staticmethod
    def _coding_facts(result: Mapping[str, Any], operation: str) -> Dict[str, Any]:
        """The content-free facts of a call: what its Action and the ledger keep."""

        def count(value: Any) -> int:
            if isinstance(value, bool) or not isinstance(value, int):
                return 0
            return max(value, 0)

        outcome = result.get("outcome")
        if outcome not in ("ok", "refused", "failed"):
            outcome = "failed"
        if outcome == "ok" and result.get("still_running") is True:
            outcome = "running"
        facts: Dict[str, Any] = {
            "operation": operation,
            "outcome": outcome,
            "output_chars": count(result.get("output_chars")),
            "truncated": result.get("truncated") is True,
            "duration_ms": count(result.get("duration_ms")),
        }
        exit_code = result.get("exit_code")
        if isinstance(exit_code, int) and not isinstance(exit_code, bool):
            facts["exit_code"] = exit_code
        background = coding_tool.background_facts(result.get("background"))
        if background:
            facts["background"] = background
        return {key: facts[key] for key in _FACTS if key in facts}
