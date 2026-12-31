"""Refuse a value that its column cannot hold, before anything is written (INV-ARC-13, GAP-253).

MySQL refuses a whole row for one text that is too long, one that is no UTF-8 or one number that is
out of range. A route that meets this refusal can only answer that it failed itself (500), and its
caller learns neither which field was meant nor what the field may hold.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

from fastapi import HTTPException
from sqlalchemy import JSON, Integer, String, Text

#: What MySQL's TEXT holds, in bytes; a longer kind states its own length.
TEXT_BYTES = 65_535
#: The largest number of MySQL's INT.
INTEGER_MAX = 2**31 - 1

TEXT_NO_TEXT = "{field} must be text."
TEXT_BROKEN = "{field} has a broken character (half of a surrogate pair)."
TEXT_TOO_LONG = "{field} may have at most {limit} {unit}."
TEXT_NO_NUMBER = "{field} must be a whole number of at most {limit}."
TEXT_NO_JSON = (
    "{field} holds a broken character or a number that is not finite; JSON has neither."
)

#: A field whose column has another name.
_COLUMNS = {"tools": "tool_configs", "decision": "decision_payload"}


def refuse_unstorable(model: Any, values: Mapping[str, Any]) -> None:
    """Refuse with 422 the first of ``values`` that its column of ``model`` cannot hold.

    A client's value only: what Core writes by itself is Core's to keep short."""
    columns = model.__table__.columns
    for field, value in values.items():
        if value is None:
            continue
        kind = columns[field if field in columns else _COLUMNS[field]].type
        reason = _reason(kind, value)
        if reason is not None:
            raise HTTPException(
                status_code=422, detail=reason[0].format(field=field, **reason[1])
            )


def _reason(kind: Any, value: Any) -> tuple[str, dict] | None:
    if isinstance(kind, JSON):
        try:
            json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError):  # half of a surrogate pair is a ValueError too
            return TEXT_NO_JSON, {}
        return None
    if isinstance(kind, Integer):
        whole = isinstance(value, int) and not isinstance(value, bool)
        if whole and -INTEGER_MAX - 1 <= value <= INTEGER_MAX:
            return None
        return TEXT_NO_NUMBER, {"limit": INTEGER_MAX}
    if not isinstance(kind, String):
        raise TypeError(f"No limit is known for a column of {kind!r}")
    if not isinstance(value, str):
        return TEXT_NO_TEXT, {}
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        return TEXT_BROKEN, {}
    if isinstance(kind, Text):
        limit, unit = kind.length or TEXT_BYTES, "bytes of UTF-8"
    else:
        limit, unit, size = kind.length, "characters", len(value)
    return (TEXT_TOO_LONG, {"limit": limit, "unit": unit}) if size > limit else None
