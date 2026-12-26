"""The tool calls of a saved reply.

A reply in which the model asked for tools is saved with those calls as its content: a JSON
list of objects, each with its ``id`` and its ``function``.
"""

from __future__ import annotations

import json
from typing import List


def call_ids(content: object) -> List[str]:
    """The ids of the calls that a saved reply asked for; none for a reply that asked for none."""
    try:
        calls = json.loads(content) if isinstance(content, str) else None
    except ValueError:
        return []
    if not isinstance(calls, list) or not all(
        isinstance(call, dict) and "function" in call for call in calls
    ):
        return []
    return [str(call["id"]) for call in calls if call.get("id")]
