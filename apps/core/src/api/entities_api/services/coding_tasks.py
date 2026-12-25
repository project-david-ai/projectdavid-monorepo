"""The task list of a coding Run (spec 016, INV-COD-53; contracts/coding-tools.md, 15): the steps
of its task as the model keeps them with ``task_tracker``, so that whoever follows the work sees
what is done and what is not.

The tool is Core's own. It touches no workspace, so it needs no session and no approval. Each
``plan`` replaces the whole list. The list is kept with the call's result, in the message's
metadata under ``METADATA_KEY``: a Run that goes on, or a later Run of the thread, reads it
there, and the client that follows the Run gets it in a ``coding_tasks`` frame. The Action
keeps the operation and the outcome, never a task.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from src.api.entities_api.services import coding_guide

TOOL = "task_tracker"
#: The key of the list in the metadata of the tool message that it came with; only the engine
#: writes it, and a client that sends it is refused with 422 (``services/message_service.py``).
METADATA_KEY = "coding_tasks"
MOST = 50
TITLE_CHARS = 200
NOTES_CHARS = 500
TODO, IN_PROGRESS, DONE = "todo", "in_progress", "done"
STATUSES = (TODO, IN_PROGRESS, DONE)
#: Other words for a status, as models write them.
ALIASES = {
    "pending": TODO,
    "to_do": TODO,
    "not_started": TODO,
    "in-progress": IN_PROGRESS,
    "doing": IN_PROGRESS,
    "completed": DONE,
    "complete": DONE,
}
_SHOWN = {TODO: "todo", IN_PROGRESS: "in progress", DONE: "done"}

TEXT_COMMAND = (
    "Use the command plan, with task_list, to write the list, or view to read it."
)
TEXT_SHAPE = (
    "The list is not valid: task_list is a list of tasks, each with a title and a status of "
    "todo, in_progress or done."
)
TEXT_TOO_MANY = "The list has more than {most} tasks: keep it to the steps that matter."
TEXT_NONE = "There is no task list yet: write one with the command plan."
TEXT_EMPTIED = "The task list is empty now."
TEXT_UPDATED = "The task list is updated: {counts}."

#: What a task list leaves in the context once the calls that wrote it are no longer there.
AS_IT_STOOD = (
    "[From the platform, not from the user] Your task list as you had written it last before "
    "the part of the conversation that is summarised or left out:"
)


def definition(note: Mapping[str, Any]) -> Dict[str, Any]:
    """The function that the model is offered."""
    return {
        "type": "function",
        "function": {
            "name": TOOL,
            "description": (
                "Keep the list of your task's steps, which the user follows while you work. "
                "Use it when a task takes more than a couple of steps: write the list with the "
                "command plan before you start, mark the step you work on in_progress, and mark "
                "it done as soon as it is finished and checked, not before. plan replaces the "
                "whole list; view reads it. Send it in the same reply as your next call."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "note": dict(note),
                    "command": {"type": "string", "enum": ["view", "plan"]},
                    "task_list": {
                        "type": "array",
                        "maxItems": MOST,
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "status": {"type": "string", "enum": list(STATUSES)},
                                "notes": {"type": "string"},
                            },
                            "required": ["title", "status"],
                        },
                    },
                },
                "required": ["note", "command"],
            },
        },
    }


def _text(value: Any, limit: int) -> str:
    """One line of at most ``limit`` characters that can all be seen."""
    if not isinstance(value, str):
        return ""
    words = coding_guide.readable(value).split()
    return " ".join(words)[:limit]


def parse(
    arguments: Mapping[str, Any],
) -> Tuple[Optional[List[Dict[str, str]]], Optional[str]]:
    """The list that a plan call writes, cleaned and bounded, or what the model is told is
    wrong with it."""
    given = arguments.get("task_list", arguments.get("tasks"))
    if isinstance(given, str):  # some models write a list as its JSON text
        try:
            given = json.loads(given)
        except ValueError:
            return None, TEXT_SHAPE
    if not isinstance(given, list):
        return None, TEXT_SHAPE
    if len(given) > MOST:
        return None, TEXT_TOO_MANY.format(most=MOST)
    tasks = []
    for item in given:
        if not isinstance(item, Mapping):
            return None, TEXT_SHAPE
        title = _text(item.get("title") or item.get("content"), TITLE_CHARS)
        status = item.get("status") or TODO
        if isinstance(status, str):
            status = status.strip().lower()
            status = ALIASES.get(status, status)
        if not title or status not in STATUSES:
            return None, TEXT_SHAPE
        task = {"title": title, "status": status}
        notes = _text(item.get("notes"), NOTES_CHARS)
        if notes:
            task["notes"] = notes
        tasks.append(task)
    return tasks, None


def is_plan(arguments: Mapping[str, Any]) -> bool:
    """Whether a call writes the list: a plan, or a call that gives one without a command."""
    command = arguments.get("command")
    return command == "plan" or (
        command is None and ("task_list" in arguments or "tasks" in arguments)
    )


def counts(tasks: Sequence[Mapping[str, str]]) -> str:
    """``2 of 5 done, 1 in progress``."""
    done = sum(task["status"] == DONE for task in tasks)
    going = sum(task["status"] == IN_PROGRESS for task in tasks)
    said = f"{done} of {len(tasks)} done"
    return f"{said}, {going} in progress" if going else said


def open_count(tasks: Sequence[Mapping[str, str]]) -> int:
    return sum(task["status"] != DONE for task in tasks)


def listed(tasks: Sequence[Mapping[str, str]]) -> str:
    """The list as the model reads it."""
    lines = []
    for number, task in enumerate(tasks, 1):
        lines.append(f"{number}. [{_SHOWN[task['status']]}] {task['title']}")
        if task.get("notes"):
            lines.append(f"   {task['notes']}")
    return "\n".join(lines)


def view_text(tasks: Optional[Sequence[Mapping[str, str]]]) -> str:
    if not tasks:
        return TEXT_NONE
    return f"Task list ({counts(tasks)}):\n{listed(tasks)}"


def result_text(tasks: Sequence[Mapping[str, str]]) -> str:
    return TEXT_UPDATED.format(counts=counts(tasks)) if tasks else TEXT_EMPTIED


def stored(
    role: str, sender_id: Optional[str], meta_data: Any
) -> Optional[List[Dict[str, str]]]:
    """The list that the engine kept with a tool result, or None. A result that a client sent
    has its sender, and brings none whatever its metadata says."""
    if role != "tool" or sender_id or not isinstance(meta_data, Mapping):
        return None
    tasks = meta_data.get(METADATA_KEY)
    if not isinstance(tasks, list) or not all(
        isinstance(task, Mapping)
        and isinstance(task.get("title"), str)
        and task.get("status") in STATUSES
        for task in tasks
    ):
        return None
    return [dict(task) for task in tasks]
