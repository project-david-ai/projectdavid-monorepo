"""Explorer sub-runs of a coding Run (spec 016 T081, research D89; contracts/coding-tools.md, 10).

A Run whose snapshot declares ``{"type": "coding", ..., "explore": true}`` is also offered the
function ``explore``. Each of its tasks becomes an explorer: a Run of the same owner that searches
and reads the parent Run's workspace in plan mode and answers with a short report (INV-COD-28).

1. The engine records the call as one Action, and creates for it one Assistant that declares the
   coding tool in plan mode with the parent's environment, and for each task a thread, the task
   as its message and a Run whose engine-owned metadata (``coding_explorer``) names the parent
   Run and the call's Action. A client can never write that key (INV-AUT-03).
2. Each explorer runs through Core's own completions route, with its owner's key and the
   parent's model and provider credential, so that it is admitted, billed and recorded like any
   other Run of its owner. The explorers run in parallel, each for at most
   ``CODING_EXPLORER_SECONDS``; a stream that is closed early cancels its Run (research E31).
3. Core's admission gives an explorer's call a read-only session on its parent's workspace, with
   no network and no git, and only while the parent is in progress and its call is open.
4. The reports come back as the call's answer, each cut to its share of a call's output; the
   explorers' threads and the Assistant are deleted once the explorers' Runs have ended.

Nothing here keeps a task or a report beyond the threads it deletes: the Action and the ledger
hold the number of tasks, the explorers' Run ids and their outcomes (INV-COD-10).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable, Mapping, Optional

import httpx
from anyio import CancelScope

from src.api.entities_api.harness import vocabulary as v

log = logging.getLogger(__name__)

TOOL = v.CODING_EXPLORE
#: The declaration's field that offers the tool (a boolean).
FIELD = "explore"
#: The engine-owned Run metadata that makes a Run an explorer of another.
METADATA_KEY = "coding_explorer"
#: The name of a call's Assistant, which the engine deletes once its explorers have ended.
ASSISTANT_NAME = "coding explorer"
#: The Assistant's metadata, which keeps it out of its owner's list of Assistants while it
#: lives, as research's ephemeral Assistants are (presentation only, never access).
ASSISTANT_METADATA = {"is_coding_explorer": "true"}

#: How many explorers one call may start (``CODING_EXPLORERS``); 0 switches explorers off.
DEFAULT_EXPLORERS = 3
MAX_EXPLORERS = v.CODING_EXPLORERS_MAX
#: How long one explorer may run (``CODING_EXPLORER_SECONDS``), and the bounds.
DEFAULT_SECONDS = 600
MIN_SECONDS = 60
MAX_SECONDS = 3600
#: The longest task, in characters.
MAX_TASK_CHARS = 4000
#: How long the engine waits for an explorer that it stopped to end, before it leaves the
#: explorer's thread and Assistant in place rather than delete them under a working Run.
SETTLE_SECONDS = 10.0
SETTLE_POLL_SECONDS = 0.5
#: How often a call whose explorers work asks whether its Run has been cancelled.
ACTIVE_POLL_SECONDS = 1.0

#: The outcomes of one explorer (the ledger's vocabulary, ``CODING_EXPLORER_OUTCOMES``).
COMPLETED = "completed"
FAILED = "failed"
TIMED_OUT = "timed_out"
CANCELLED = "cancelled"
UNAVAILABLE = "unavailable"
OUTCOMES = v.CODING_EXPLORER_OUTCOMES

TERMINAL_RUN_STATUSES = frozenset({"completed", "failed", "cancelled", "expired"})

TEXT_FIELD = "The coding tool's explore field must be true or false."
TEXT_OFF = "Explorers are not enabled on this deployment."
TEXT_NAME_TAKEN = (
    "An Assistant that declares explorers cannot have a function named explore."
)
TEXT_TASKS = (
    "explore needs tasks: a list of 1 to {count} questions, each of 1 to "
    f"{MAX_TASK_CHARS} characters."
)
TEXT_UNAVAILABLE = "Explorers are not available now."
TEXT_ENGINE_ONLY = (
    "An explore call's Action is written only by the engine that runs it."
)
TEXT_COMPLETED = "Explorer {index} of {count} reports:"
TEXT_NO_REPORT = "Explorer {index} of {count} completed without a report."
TEXT_FAILED = "Explorer {index} of {count} ended without a report."
TEXT_TIMED_OUT = "Explorer {index} of {count} did not finish within {seconds} seconds."
TEXT_CANCELLED = "Explorer {index} of {count} was cancelled."
TEXT_NOT_STARTED = "Explorer {index} of {count} could not start."
TEXT_CUT = "[the rest of this report, {omitted:,} characters, was left out]"

#: What an explorer is told (its Assistant's instructions).
INSTRUCTIONS = (
    "You are an explorer: a read-only helper that a coding agent sent to answer one question "
    "about the code in the workspace. Search and read with the terminal (rg, ls, find, "
    "git log, sed -n) and the file editor's view; you cannot change files and there is no "
    "network. Work quickly and stop as soon as you can answer. End with a short report for "
    "the agent that sent you: the answer, the files and line numbers that show it, and what "
    "you could not find or are unsure of. Do not suggest edits unless the task asks for them."
)

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


# -- settings -----------------------------------------------------------------------------------


def _number(name: str, default: int, environ: Mapping[str, str] | None) -> int:
    raw = (os.environ if environ is None else environ).get(name)
    try:
        return int(str(raw).strip()) if raw is not None else default
    except ValueError:
        return default


def explorers(environ: Mapping[str, str] | None = None) -> int:
    """How many explorers one call may start, within 0 and 8 (the default when not valid)."""
    return min(
        max(_number("CODING_EXPLORERS", DEFAULT_EXPLORERS, environ), 0), MAX_EXPLORERS
    )


def explorer_seconds(environ: Mapping[str, str] | None = None) -> int:
    """How long one explorer may run, within the bounds (the default when not valid)."""
    return min(
        max(_number("CODING_EXPLORER_SECONDS", DEFAULT_SECONDS, environ), MIN_SECONDS),
        MAX_SECONDS,
    )


# -- the declaration and the offer -------------------------------------------------------------


def declared(coding: Optional[Mapping[str, Any]]) -> bool:
    """Whether a Run's declaration offers explorers."""
    return bool(coding) and coding.get(FIELD) is True


def declares_explorers(tools: Any) -> bool:
    """Whether a Run's snapshot of its tools declares the coding tool with explorers."""
    return isinstance(tools, list) and any(
        isinstance(tool, dict)
        and tool.get("type") == "coding"
        and tool.get(FIELD) is True
        for tool in tools
    )


def is_explore_call(action: Any, run: Any) -> bool:
    """Whether ``action`` is an explore call of a Run that declares explorers: the engine's
    alone to write, and never a client's to run (another Run's ``explore`` is a function of
    its Assistant, which its client runs as before)."""
    return getattr(action, "tool_name", None) == TOOL and declares_explorers(
        getattr(run, "tools", None)
    )


def declaration_refusal(
    entry: Mapping[str, Any],
    function_names: list[str],
    environ: Mapping[str, str] | None = None,
) -> Optional[str]:
    """The fixed text that refuses the declaration's ``explore`` field, or None."""
    if FIELD not in entry:
        return None
    value = entry.get(FIELD)
    if not isinstance(value, bool):
        return TEXT_FIELD
    if not value:
        return None
    if explorers(environ) == 0:
        return TEXT_OFF
    if TOOL in function_names:
        return TEXT_NAME_TAKEN
    return None


def tool_definition(count: int, seconds: int) -> dict[str, Any]:
    """The function that the model is offered: up to ``count`` tasks."""
    return {
        "type": "function",
        "function": {
            "name": TOOL,
            "description": (
                "Send read-only explorers to answer open questions about the code, in "
                "parallel. Each task becomes an explorer that searches and reads the "
                "workspace as it is now, cannot change it and has no network, and answers "
                "with a short report. Use it for questions that need many searches (where "
                "something is defined, how a part works, what calls a function); give each "
                "task everything it needs, as an explorer sees nothing of this "
                f"conversation. Up to {count} tasks run at once; an explorer stops after "
                f"{seconds} seconds."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tasks": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": MAX_TASK_CHARS,
                        },
                        "minItems": 1,
                        "maxItems": count,
                    }
                },
                "required": ["tasks"],
            },
        },
    }


def instruction_line(count: int) -> str:
    """What the coding tool's instruction block says of explorers."""
    return (
        "For an open question about the code that needs many searches, call explore with up "
        f"to {count} self-contained tasks: read-only explorers search the workspace in "
        "parallel and each answers with a short report."
    )


def tasks_of(arguments: Mapping[str, Any], count: int) -> Optional[list[str]]:
    """The call's tasks, or None when they are not 1 to ``count`` texts of a valid length."""
    tasks = arguments.get("tasks")
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= count:
        return None
    found = []
    for task in tasks:
        if not isinstance(task, str) or not task.strip() or len(task) > MAX_TASK_CHARS:
            return None
        found.append(task.strip())
    return found


# -- an explorer Run's binding to its parent ---------------------------------------------------


def _identifier(value: Any) -> Optional[str]:
    if isinstance(value, str) and 0 < len(value) <= 64 and value.isprintable():
        return value
    return None


def metadata(parent_run_id: str, action_id: str, index: int) -> dict[str, Any]:
    """The engine-owned metadata of an explorer's Run."""
    return {
        METADATA_KEY: {
            "parent_run_id": parent_run_id,
            "action_id": action_id,
            "index": index,
        }
    }


def binding(run: Any) -> Optional[dict[str, str]]:
    """The parent Run and Action that a Run explores for, or None for any other Run.

    A Run whose ``coding_explorer`` entry is present but not valid is bound to nothing that
    exists, so that its calls are refused rather than run as an ordinary Run's.
    """
    meta = getattr(run, "meta_data", None)
    if not isinstance(meta, dict) or METADATA_KEY not in meta:
        return None
    entry = meta.get(METADATA_KEY)
    if not isinstance(entry, dict):
        return {"parent_run_id": "", "action_id": ""}
    return {
        "parent_run_id": _identifier(entry.get("parent_run_id")) or "",
        "action_id": _identifier(entry.get("action_id")) or "",
    }


# -- the explorers' Runs -----------------------------------------------------------------------


class Refused(ValueError):
    """Core's route did not take an explorer's Run (its owner's key, credit or credential)."""


@dataclass
class Explorer:
    """One explorer as the parent's call sees it."""

    index: int
    task: str
    run_id: Optional[str] = None
    thread_id: Optional[str] = None
    outcome: str = UNAVAILABLE
    report: str = ""
    #: Whether its Run has ended and its thread was let go, so that its Assistant may go too.
    ended: bool = False


@dataclass(frozen=True)
class Parent:
    """What an explorer takes from its parent's call."""

    owner_id: str
    run_id: str
    action_id: str
    model: str
    core_key: str
    base_url: str
    credential: Mapping[str, str]


def credential(
    model: str, *, api_key: Optional[str], provider_key_id: Optional[str]
) -> dict[str, str]:
    """The provider credential that an explorer's request names: the parent's own.

    Managed inference sends none: the route admits and bills the explorer's Run itself, and no
    key of the deployment is ever forwarded. A registered key goes by its id, never as text.
    """
    if model.startswith("bedrock/"):
        return {}
    if provider_key_id:
        return {"provider_key_id": provider_key_id}
    if api_key:
        return {"api_key": api_key}
    return {}


async def stream_run(
    parent: Parent, payload: Mapping[str, Any], seconds: int
) -> AsyncIterator[dict[str, Any]]:
    """The frames of one explorer's Run, from Core's own completions route.

    Raises ``Refused`` when the route does not take the Run, and ``httpx.HTTPError`` or
    ``ValueError`` when its stream breaks; closing the iteration closes the stream, which
    cancels the Run (research E31).
    """
    timeout = httpx.Timeout(seconds + 30, connect=10)
    async with httpx.AsyncClient(
        base_url=parent.base_url,
        timeout=timeout,
        headers={"X-API-Key": parent.core_key},
        follow_redirects=False,
        trust_env=False,
    ) as client:
        async with client.stream(
            "POST", "/v1/completions", json=dict(payload)
        ) as response:
            if response.status_code != 200:
                raise Refused("The route refused the explorer's Run.")
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                try:
                    frame = json.loads(data)
                except ValueError:
                    continue
                if isinstance(frame, dict):
                    if frame.get("type") == "error":
                        raise ValueError("The explorer's Run failed.")
                    yield frame
    raise ValueError("The explorer's stream ended early.")


def clean_report(text: str) -> str:
    """An explorer's last answer without any reasoning that its model wrote inline."""
    # Up to the last close only: past it, every open would be searched to the text's end.
    end = text.rfind("</think>") + len("</think>")
    return (_THINK.sub("", text[:end]) + text[end:]).strip()


def cut(text: str, limit: int) -> str:
    """At most ``limit`` characters of a report, its head kept and what was left out said."""
    if len(text) <= limit:
        return text
    return text[:limit] + "\n" + TEXT_CUT.format(omitted=len(text) - limit)


def answer(explorers: list[Explorer], seconds: int, limit: int) -> str:
    """The call's answer: each explorer's report or the fixed text of its outcome."""
    count = len(explorers)
    share = max(limit // max(count, 1), 1000)
    parts = []
    for explorer in explorers:
        values = {"index": explorer.index, "count": count, "seconds": seconds}
        if explorer.outcome == COMPLETED and explorer.report:
            parts.append(
                TEXT_COMPLETED.format(**values) + "\n" + cut(explorer.report, share)
            )
        elif explorer.outcome == COMPLETED:
            parts.append(TEXT_NO_REPORT.format(**values))
        elif explorer.outcome == TIMED_OUT:
            parts.append(TEXT_TIMED_OUT.format(**values))
        elif explorer.outcome == CANCELLED:
            parts.append(TEXT_CANCELLED.format(**values))
        elif explorer.outcome == FAILED:
            parts.append(TEXT_FAILED.format(**values))
        else:
            parts.append(TEXT_NOT_STARTED.format(**values))
    return "\n\n".join(parts)


def facts(explorers: list[Explorer], outcome: str, duration_ms: int) -> dict[str, Any]:
    """The content-free facts of a call that its Action and the ledger keep."""
    return {
        "operation": TOOL,
        "outcome": outcome,
        "duration_ms": max(int(duration_ms), 0),
        "explorers": [
            {
                "run_id": explorer.run_id,
                "outcome": explorer.outcome,
                "report_chars": len(explorer.report),
            }
            for explorer in explorers
        ],
    }


Event = Callable[[dict[str, Any]], None]
Stream = Callable[[Parent, Mapping[str, Any], int], AsyncIterator[dict[str, Any]]]


async def _settled(native_exec: Any, run_id: str) -> Optional[str]:
    """The explorer Run's status once it has ended, or None when it has not in time."""
    deadline = time.monotonic() + SETTLE_SECONDS
    while True:
        try:
            run = await native_exec.retrieve_run(run_id)
            status = str(getattr(run.status, "value", run.status))
        except Exception:
            status = ""
        if status in TERMINAL_RUN_STATUSES:
            return status
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(SETTLE_POLL_SECONDS)


async def _start(
    native_exec: Any, parent: Parent, explorer: Explorer, assistant_id: str
) -> Any:
    """Create the explorer's thread, its task's message and its Run, each id kept on
    ``explorer`` as soon as it exists; the message is returned."""
    thread = await native_exec.create_thread(user_id=parent.owner_id)
    explorer.thread_id = thread.id
    message = await native_exec.create_message(
        thread_id=thread.id, assistant_id=assistant_id, content=explorer.task
    )
    run = await native_exec.create_run(
        assistant_id=assistant_id,
        thread_id=thread.id,
        user_id=parent.owner_id,
        meta_data=metadata(parent.run_id, parent.action_id, explorer.index),
        model=parent.model,
        trusted_metadata=True,
    )
    explorer.run_id = run.id
    return message


async def run_explorer(
    native_exec: Any,
    parent: Parent,
    explorer: Explorer,
    *,
    assistant_id: str,
    seconds: int,
    on_event: Event,
    stream: Optional[Stream] = None,
) -> None:
    """Run one explorer to its end, then delete its thread once its Run has ended.

    The outcome, the report and whether the Run ended land on ``explorer``; every failure is
    an outcome, never a raise, except the parent's own cancellation, which cancels the
    explorer's Run first.
    """
    starting = asyncio.ensure_future(
        _start(native_exec, parent, explorer, assistant_id)
    )
    try:
        # Shielded: a cancel that comes while the explorer is created waits for what is
        # being created, so that its Run is cancelled and its thread deleted all the same.
        message = await asyncio.shield(starting)
    except asyncio.CancelledError:
        await asyncio.gather(starting, return_exceptions=True)
        explorer.outcome = CANCELLED
        await asyncio.shield(_end(native_exec, parent, explorer))
        raise
    except Exception as exc:
        log.warning("Explorer %s did not start: %s", explorer.index, type(exc).__name__)
        explorer.outcome = UNAVAILABLE
        await _finish(native_exec, parent, explorer, on_event)
        return
    on_event(
        {
            "event": "explorer_started",
            "explorer": explorer.index,
            "explorer_run_id": explorer.run_id,
        }
    )
    payload = {
        "model": parent.model,
        "thread_id": explorer.thread_id,
        "message_id": message.id,
        "run_id": explorer.run_id,
        "assistant_id": assistant_id,
        "stream": True,
        **parent.credential,
    }
    text: list[str] = []

    async def follow() -> None:
        frames = (stream or stream_run)(parent, payload, seconds)
        try:
            async for frame in frames:
                kind = frame.get("type")
                if kind == "content":
                    piece = frame.get("content")
                    if isinstance(piece, str):
                        text.append(piece)
                elif kind == "coding_call":
                    # What came before a call was not the explorer's last answer.
                    text.clear()
                    on_event(_call_event(explorer.index, frame))
                elif kind == "status" and frame.get("status") == "started":
                    # A model call begins. Text of the one before was kept only if it ended the
                    # Run or came with a call: a reply that was cut off is asked for again.
                    text.clear()
        finally:
            close = getattr(frames, "aclose", None)
            if close is not None:
                await close()

    try:
        await asyncio.wait_for(follow(), timeout=seconds)
        explorer.report = clean_report("".join(text))
        explorer.outcome = COMPLETED
    except asyncio.TimeoutError:
        explorer.outcome = TIMED_OUT
    except asyncio.CancelledError:
        explorer.outcome = CANCELLED
        await asyncio.shield(_end(native_exec, parent, explorer))
        raise
    except Refused:
        explorer.outcome = UNAVAILABLE
    except Exception as exc:
        log.warning("Explorer %s failed: %s", explorer.index, type(exc).__name__)
        explorer.outcome = FAILED
    await _finish(native_exec, parent, explorer, on_event)


async def _finish(
    native_exec: Any, parent: Parent, explorer: Explorer, on_event: Event
) -> None:
    await _end(native_exec, parent, explorer)
    on_event(
        {
            "event": "explorer_finished",
            "explorer": explorer.index,
            "outcome": explorer.outcome,
            "report_chars": len(explorer.report),
        }
    )


def _call_event(index: int, frame: Mapping[str, Any]) -> dict[str, Any]:
    event: dict[str, Any] = {
        "event": "explorer_call",
        "explorer": index,
        "tool": frame.get("tool"),
        "operation": frame.get("operation"),
    }
    for name in ("note", "command", "path", "background", "background_id"):
        if frame.get(name) is not None:
            event[name] = frame[name]
    return event


async def _end(native_exec: Any, parent: Parent, explorer: Explorer) -> None:
    """Cancel the explorer's Run if it still works, and delete its thread once it has ended."""
    if explorer.run_id is not None:
        try:
            await native_exec.cancel_execution_tree(explorer.run_id)
        except Exception:
            log.warning("Explorer %s was not cancelled.", explorer.index)
        status = await _settled(native_exec, explorer.run_id)
        if status is None:
            return
        if explorer.outcome == COMPLETED and status != "completed":
            explorer.outcome = FAILED if status != "cancelled" else CANCELLED
    if explorer.thread_id is not None:
        try:
            await native_exec.delete_thread(explorer.thread_id, user_id=parent.owner_id)
        except Exception:
            log.warning("Explorer %s's thread was not deleted.", explorer.index)
    explorer.ended = True


async def create_assistant(
    native_exec: Any, *, owner_id: str, model: str, environment: str, steps: int
) -> Any:
    """The call's Assistant: the coding tool in plan mode, with the parent's environment and as
    many steps for each explorer as the parent has (``steps``).

    Shielded like an explorer's start: a cancel that comes while it is created deletes it once
    it exists.
    """
    creating = asyncio.ensure_future(
        native_exec.create_assistant(
            user_id=owner_id,
            name=ASSISTANT_NAME,
            model=model,
            description="Ephemeral explorer of a coding Run",
            instructions=INSTRUCTIONS,
            tools=[{"type": "coding", "mode": "plan", "environment": environment}],
            meta_data=dict(ASSISTANT_METADATA),
            agent_mode=True,
            max_turns=steps,
        )
    )
    try:
        return await asyncio.shield(creating)
    except asyncio.CancelledError:
        # The request of a client that went away is cancelled again at every wait.
        with CancelScope(shield=True):
            created = (await asyncio.gather(creating, return_exceptions=True))[0]
            if not isinstance(created, BaseException):
                await delete_assistant(native_exec, owner_id, created.id)
        raise


async def delete_assistant(native_exec: Any, owner_id: str, assistant_id: str) -> None:
    try:
        await native_exec.delete_assistant(
            assistant_id=assistant_id, user_id=owner_id, permanent=True
        )
    except Exception:
        log.warning("An explorers' Assistant was not deleted.")
