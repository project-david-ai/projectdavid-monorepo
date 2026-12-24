"""The owner's mark at the start of a request whose host keeps a prompt cache (INV-INF-18).

A provider's prompt cache serves a request that begins like an earlier one, and it keeps its
entries apart by account. A managed model has one account for every owner of the deployment, so
two owners whose requests begin alike would read each other's entries: the second could tell from
its usage, or from the time that its answer took, that somebody had sent the same text before.
Each such request therefore begins with its owner's mark, and no two owners' requests begin alike.

The mark is the same in every request of an owner, or nothing could be served again. It is a
digest, so the provider is not told an owner's id, and it is no secret: a caller who writes the
mark of another owner into a request still sends it behind the caller's own.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional, Tuple

_DOMAIN = b"projectdavid prompt cache owner\x00"
_MARK = "[cache mark {mark}: not part of the task]"


def owner_mark(owner_user_id: str) -> str:
    """The line that every request of this owner begins with."""
    if not isinstance(owner_user_id, str) or not owner_user_id:
        raise ValueError("A cached request needs its owner")
    digest = hashlib.sha256(_DOMAIN + owner_user_id.encode("utf-8")).hexdigest()
    return _MARK.format(mark=digest[:16])


def _marked_text(mark: str, content: Any) -> Any:
    """``content`` (a text, or a list of parts) with the mark before everything else.

    Where the first part is a text, the mark goes into it: a part may end what a host keeps (an
    explicit cache point), and the number of parts stays as the caller made it.
    """
    if isinstance(content, list):
        first = content[0] if content else None
        if isinstance(first, dict) and first.get("type") == "text":
            return [
                {**first, "text": f"{mark}\n\n{first.get('text') or ''}"},
                *content[1:],
            ]
        return [{"type": "text", "text": mark}, *content]
    return f"{mark}\n\n{content}" if content else mark


def mark_request(
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]],
    owner_user_id: str,
) -> Tuple[List[Dict[str, Any]], Optional[List[Dict[str, Any]]]]:
    """The messages and tools of a request, each beginning with the owner's mark.

    A chat template renders the tools before the messages or after them, and which of the two is
    not documented for every model, so both carry the mark: the first tool at the head of its
    description, and the messages at the head of the system message. A request without a system
    message gets one that says only the mark: a mark in a user's words could be taken for a part
    of them. The caller's lists are left as they are.
    """
    mark = owner_mark(owner_user_id)
    first = messages[0] if messages else {}
    if first.get("role") == "system":
        marked = [
            {**first, "content": _marked_text(mark, first.get("content"))},
            *messages[1:],
        ]
    else:
        marked = [{"role": "system", "content": mark}, *messages]
    if tools:
        function = dict(tools[0]["function"])
        # Its name, then the mark: a template that prints the fields in their order must not
        # print the parameters before it.
        named = {"name": function.pop("name")} if "name" in function else {}
        description = function.pop("description", None)
        named["description"] = f"{mark}\n{description}" if description else mark
        tools = [{**tools[0], "function": {**named, **function}}, *tools[1:]]
    return marked, tools
