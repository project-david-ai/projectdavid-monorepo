"""Every tool call in a context has its result (specs/005-run-execution, PI-19).

A thread keeps what happened: a Run that waited for its client can be cancelled or removed before
the client answered, and a tool can be stopped before it wrote its result. Providers that hold to
the OpenAI chat form refuse a call without its answer, so a context that Core sends answers every
call, in fixed words where no answer came. Nothing stored is changed. A coding Run's context does
the same in ``coding_condensation`` (INV-COD-12).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from src.api.entities_api.utilities.safe_errors import ACTION_OUTCOME_UNKNOWN


def _call_ids(message: Dict[str, Any]) -> List[str]:
    calls = message.get("tool_calls") if message.get("role") == "assistant" else None
    ids = [c.get("id") for c in calls or () if isinstance(c, dict)]
    return list(dict.fromkeys(i for i in ids if isinstance(i, str) and i))


def complete_tool_exchanges(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """``messages`` with one answer for each call, directly after the message that made it.

    An answer belongs to the newest message before it that makes its call; one that names no call
    of the history, right behind a message with open calls, answers the first of them. The first
    answer counts. A tool message that answers no call that Core knows stays where it is.
    """
    answers: Dict[int, Dict[str, Dict[str, Any]]] = {}  # the caller's position
    made: Dict[str, int] = {}
    placed: Set[int] = set()
    before: Optional[int] = None  # the message before the answers, if it makes calls
    for position, message in enumerate(messages):
        if message.get("role") == "tool":
            call_id = message.get("tool_call_id")
            caller = made.get(call_id) if call_id else None
            if caller is None and before is not None:
                open_ids = [
                    i for i in _call_ids(messages[before]) if i not in answers[before]
                ]
                if open_ids:
                    caller, call_id = before, open_ids[0]
            if caller is not None:
                placed.add(position)
                answers[caller].setdefault(
                    call_id, {**message, "tool_call_id": call_id}
                )
            continue
        ids = _call_ids(message)
        before = position if ids else None
        if ids:
            answers[position] = {}
            made.update((i, position) for i in ids)

    complete: List[Dict[str, Any]] = []
    for position, message in enumerate(messages):
        if position in placed:
            continue
        complete.append(message)
        for call_id in _call_ids(message) if position in answers else ():
            complete.append(
                answers[position].get(call_id)
                or {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": ACTION_OUTCOME_UNKNOWN,
                }
            )
    return complete
