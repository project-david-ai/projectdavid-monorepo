"""Tool exchanges in a prompt that Core renders itself (the vLLM text path).

The renderers in this package print each message's role and text. A call turn (an
assistant message with ``tool_calls``) has no text of its own, and six of the eight
renderers know no ``tool`` role, so a model saw neither its own call nor, in most
families, the result. This step rewrites an exchange into turns that every renderer
prints: each call in the ``<fc>`` form that Core's system prompt asks a model to write,
and each result as a user turn that names the tool it came from.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List


def _text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False)


def _call_name(call: Dict[str, Any]) -> str:
    function = call.get("function")
    name = function.get("name") if isinstance(function, dict) else call.get("name")
    return name if isinstance(name, str) else ""


def _call_text(call: Dict[str, Any]) -> str:
    function = call.get("function")
    source = function if isinstance(function, dict) else call
    arguments = source.get("arguments", {})
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            pass
    payload = {"name": _call_name(call), "arguments": arguments}
    return "<fc>" + json.dumps(payload, ensure_ascii=False) + "</fc>"


def text_protocol_history(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The messages with every tool call and tool result written as text.

    A call turn keeps its text and gains one ``<fc>`` block per call. Consecutive results
    become one user turn, each result under the name of the tool whose call it answers.
    Other messages pass unchanged, except that a missing text becomes empty (a renderer
    would otherwise print ``null``).
    """
    names: Dict[Any, str] = {}
    out: List[Dict[str, Any]] = []
    results_open = False
    for message in messages:
        role = message.get("role")
        calls = message.get("tool_calls") if role == "assistant" else None
        if calls:
            text = _text(message.get("content")).strip()
            parts = [text] if text else []
            for call in calls:
                names[call.get("id")] = _call_name(call)
                parts.append(_call_text(call))
            out.append({"role": "assistant", "content": "\n".join(parts)})
            results_open = False
        elif role == "tool":
            name = (
                names.get(message.get("tool_call_id")) or message.get("name") or "tool"
            )
            entry = f"Tool output ({name}):\n{_text(message.get('content'))}"
            if results_open:
                out[-1]["content"] += "\n\n" + entry
            else:
                out.append({"role": "user", "content": entry})
                results_open = True
        else:
            if message.get("content") is None:
                message = {**message, "content": ""}
            out.append(message)
            results_open = False
    return out
