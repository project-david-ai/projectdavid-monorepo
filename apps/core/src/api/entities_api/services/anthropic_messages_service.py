"""Anthropic's Messages API on the route: the request rules and the reply (spec 016, T076).

`POST /anthropic/v1/messages` is the route's third dialect, for clients that speak only Anthropic's
Messages API, such as Claude Code. It has a prefix of its own because `POST /v1/messages` is Core's
own messages route. A request is translated into the same checked request that Chat Completions
makes (`ChatRequest`), and from there it is the same completion: the one key check, the catalogue,
the checks before anything is spent, the owner's slot and one accounted attempt through the
managed transport, or a call to the deployment's own inference (INV-INF-08 to INV-INF-14). The
reply's events are written back as a Message object or as the Messages stream.

The route keeps no state (INV-INF-10), runs no tool and loads none on demand: it offers the
caller's own tools and returns the model's calls of them whole, each with its input as the JSON
object the model wrote (INV-INF-16). Nothing here keeps or logs a text of the request or of the
reply.
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass
from typing import Optional

from src.api.entities_api.clients.bedrock_models import valid_stop
from src.api.entities_api.services.openai_compat_service import (
    _CREDENTIALS,
    _TOOL_NAME,
    ChatRequest,
    CompatError,
    _count,
    _json_object,
    _one_of,
    _unset,
    invalid,
    max_messages,
    max_tools,
    read_json,
    unknown,
    unsupported,
    upstream_error,
)


# --------------------------------------------------------------------------- the switch
def anthropic_enabled() -> bool:
    """ANTHROPIC_COMPAT_ENABLED; when it is not `true` the dialect is not mounted."""
    return os.getenv("ANTHROPIC_COMPAT_ENABLED", "false").strip().lower() == "true"


# --------------------------------------------------------------------------- the request
_HONOURED = frozenset(
    {
        "model",
        "messages",
        "system",
        "max_tokens",
        "stream",
        "stop_sequences",
        "tools",
        "tool_choice",
        "thinking",
        "output_config",
        "context_management",
    }
)
# Accepted and not applied, as on Chat Completions; Claude Code sends `metadata.user_id` with
# every request (research O37).
IGNORED = frozenset(
    {
        "temperature",
        "top_p",
        "top_k",
        "metadata",
        "service_tier",
        "cache_control",
        "speed",
    }
)
# What only Anthropic's own service does: a code container, its MCP connector, a thread it keeps,
# a fallback to another of its models. Refused by name.
_REFUSED = frozenset({"container", "mcp_servers", "thread", "fallbacks"})
_ROLES = frozenset({"user", "assistant", "system"})
_THINKING = frozenset({"adaptive", "enabled", "disabled"})
_DISPLAY = frozenset({"summarized", "omitted"})
# The route's efforts are Chat Completions' three; the two above them ask for the most there is.
_EFFORTS = {
    "low": "low",
    "medium": "medium",
    "high": "high",
    "xhigh": "high",
    "max": "high",
}
_MEDIA = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})
# The one context edit that holds already: the route never sends earlier thinking to a model.
_CLEAR_THINKING = "clear_thinking_20251015"


@dataclass
class MessagesRequest:
    """A checked Messages request: the completion it asks for and whether thinking is shown."""

    chat: ChatRequest
    show_thinking: bool = False


def _keys(value: dict, allowed, where: str) -> None:
    extra = set(value) - set(allowed)
    if extra:
        raise unknown(f"{where}.{sorted(extra)[0]}")


def _text(value, where: str) -> str:
    if not isinstance(value, str):
        raise invalid(where)
    return value


def _text_block(block, where: str) -> dict:
    """A text block as a Chat Completions text part; `cache_control` has no effect."""
    _keys(block, ("type", "text", "cache_control", "citations"), where)
    if not _unset(block.get("citations")):
        raise unsupported(f"{where}.citations")  # the route writes no citations
    return {"type": "text", "text": _text(block.get("text"), f"{where}.text")}


def _image(block, where: str) -> dict:
    _keys(block, ("type", "source", "cache_control"), where)
    source = block.get("source")
    if not isinstance(source, dict):
        raise invalid(f"{where}.source")
    kind = source.get("type")
    if kind == "base64":
        _keys(source, ("type", "media_type", "data"), f"{where}.source")
        if not _one_of(source.get("media_type"), _MEDIA):
            raise invalid(f"{where}.source.media_type")
        data = _text(source.get("data"), f"{where}.source.data")
        url = f"data:{source['media_type']};base64,{data}"
    elif kind == "url":
        _keys(source, ("type", "url"), f"{where}.source")
        url = _text(source.get("url"), f"{where}.source.url")
    else:
        raise unsupported(f"{where}.source.type")  # a stored file: the route keeps none
    return {"type": "image_url", "image_url": {"url": url}}


def _system(content, where: str):
    """System text as a string or a list of text parts; empty is None."""
    if isinstance(content, str):
        return content or None
    if not isinstance(content, list):
        raise invalid(where)
    parts = []
    for index, block in enumerate(content):
        here = f"{where}.{index}"
        if not isinstance(block, dict):
            raise invalid(here)
        if block.get("type") != "text":
            raise unsupported(f"{here}.type")
        parts.append(_text_block(block, here))
    return parts or None


def _result(content, where: str) -> str:
    """A tool result's content as the text of a tool message.

    A Chat Completions tool message carries text only, so an image or a document is refused; so
    is a tool reference, which would load a tool on demand, as the route never does (research
    D83)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        raise invalid(f"{where}.content")
    texts = []
    for index, block in enumerate(content):
        here = f"{where}.content.{index}"
        if not isinstance(block, dict):
            raise invalid(here)
        if block.get("type") != "text":
            raise unsupported(f"{here}.type")
        texts.append(_text_block(block, here)["text"])
    return "".join(texts)


def _tool_use(block, where: str) -> dict:
    """The model's earlier call, as Chat Completions carries it, under the caller's own id.

    A client may send a call back with the empty fields of Anthropic's own tool runners (a
    program that made the call, an MCP toolset); a call that one of them made is refused.
    """
    _keys(
        block,
        ("type", "id", "name", "input", "cache_control", "caller", "toolset_name"),
        where,
    )
    for key in ("caller", "toolset_name"):
        if not _unset(block.get(key)):
            raise unsupported(f"{where}.{key}")
    call_id = block.get("id")
    if not isinstance(call_id, str) or not 1 <= len(call_id) <= 256:
        raise invalid(f"{where}.id")
    name = block.get("name")
    if not isinstance(name, str) or not name:
        raise invalid(f"{where}.name")
    value = block.get("input")
    if not isinstance(value, dict):
        raise invalid(f"{where}.input")
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(value, ensure_ascii=False)},
    }


def _thinking_block(block, where: str) -> None:
    """Earlier thinking, checked and never sent: the models are not sent their reasoning."""
    if block["type"] == "thinking":
        _keys(block, ("type", "thinking", "signature"), where)
        _text(block.get("thinking"), f"{where}.thinking")
        _text(block.get("signature", ""), f"{where}.signature")
    else:
        _keys(block, ("type", "data"), where)
        _text(block.get("data"), f"{where}.data")


def _turn_effort(raw, where: str, ignored: set) -> bool:
    """A system message's own effort for the turns that follow: accepted and not applied."""
    if raw is None:
        return False
    if not isinstance(raw, dict):
        raise invalid(f"{where}.output_config")
    _keys(raw, ("effort",), f"{where}.output_config")
    if not _one_of(raw.get("effort"), _EFFORTS):
        raise invalid(f"{where}.output_config.effort")
    ignored.add("messages.output_config.effort")
    return True


def _messages(raw, system, limit: int, ignored: set) -> tuple[list, Optional[str]]:
    """The system text and the caller's messages as Chat Completions messages, in their order
    (INV-INF-16); return the messages and the place of the first image."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= limit:
        raise invalid("messages")
    messages: list = []
    if system is not None:
        messages.append({"role": "system", "content": system})
    first_image = None
    answerable: set = set()
    for index, message in enumerate(raw):
        where = f"messages.{index}"
        if not isinstance(message, dict):
            raise invalid(where)
        role = message.get("role")
        if not _one_of(role, _ROLES):
            raise invalid(f"{where}.role")
        if role == "system":
            # A system message in the conversation (Claude Code sends them) keeps its place.
            _keys(message, ("role", "content", "output_config"), where)
            effort = _turn_effort(message.get("output_config"), where, ignored)
            content = message.get("content")
            if content in ("", []) and effort:
                continue  # an entry that carries only its effort
            text = _system(content, f"{where}.content")
            if text is None:
                raise invalid(f"{where}.content")
            messages.append({"role": "system", "content": text})
            continue
        _keys(message, ("role", "content"), where)
        content = message.get("content")
        if isinstance(content, str):
            if role == "assistant":
                answerable = set()
            messages.append({"role": role, "content": content})
            continue
        if not isinstance(content, list) or not content:
            raise invalid(f"{where}.content")
        if role == "assistant":
            texts, calls = [], []
            for number, block in enumerate(content):
                here = f"{where}.content.{number}"
                if not isinstance(block, dict):
                    raise invalid(here)
                kind = block.get("type")
                if kind == "text":
                    texts.append(_text_block(block, here)["text"])
                elif kind == "tool_use":
                    calls.append(_tool_use(block, here))
                elif kind in ("thinking", "redacted_thinking"):
                    _thinking_block(block, here)
                    ignored.add(f"messages.{kind}")
                else:
                    # Server tools' calls and results: only Anthropic's service runs those.
                    raise unsupported(f"{here}.type")
            turn: dict = {"role": "assistant", "content": "".join(texts)}
            if calls:
                turn["content"] = turn["content"] or None
                turn["tool_calls"] = calls
            answerable = {call["id"] for call in calls}
            messages.append(turn)
            continue
        results, parts = [], []
        for number, block in enumerate(content):
            here = f"{where}.content.{number}"
            if not isinstance(block, dict):
                raise invalid(here)
            kind = block.get("type")
            if kind == "tool_result":
                if parts:
                    # Results come first in their message; a model's tool messages follow its
                    # turn directly.
                    raise invalid(here)
                _keys(
                    block,
                    ("type", "tool_use_id", "content", "is_error", "cache_control"),
                    here,
                )
                # A result must answer a call of the closest preceding assistant message, as on
                # Chat Completions; a provider would refuse it only after the hold was admitted.
                call_id = block.get("tool_use_id")
                if not isinstance(call_id, str) or call_id not in answerable:
                    raise invalid(f"{here}.tool_use_id")
                failed = block.get("is_error")
                if failed is not None and not isinstance(failed, bool):
                    raise invalid(f"{here}.is_error")
                if failed:
                    ignored.add("is_error")  # a tool message has no such mark
                results.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": _result(block.get("content"), here),
                    }
                )
            elif kind == "text":
                parts.append(_text_block(block, here))
            elif kind == "image":
                parts.append(_image(block, here))
                if first_image is None:
                    first_image = f"{where}.content"
            else:
                # Documents, search results and stored files: the route takes none of them.
                raise unsupported(f"{here}.type")
        messages.extend(results)
        if parts:
            messages.append({"role": "user", "content": parts})
    return messages, first_image


def _tools(raw, limit: int) -> tuple[list, set]:
    """The caller's tools as Chat Completions tools; return them and what is not applied.

    A tool marked `defer_loading` is loaded only when a tool reference names it, and the route
    refuses tool references: it is never offered (research D83)."""
    if raw is None:
        return [], set()
    if not isinstance(raw, list):
        raise invalid("tools")
    out: list = []
    names: set = set()
    ignored: set = set()
    for index, tool in enumerate(raw):
        where = f"tools.{index}"
        if not isinstance(tool, dict):
            raise invalid(where)
        if tool.get("type", "custom") != "custom":
            # Anthropic's server tools (web search, code execution, the computer, the text
            # editor, tool search) run on Anthropic's own service.
            raise unsupported(f"{where}.type")
        _keys(
            tool,
            (
                "type",
                "name",
                "description",
                "input_schema",
                "cache_control",
                "defer_loading",
                "strict",
                "eager_input_streaming",
            ),
            where,
        )
        name = tool.get("name")
        if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name) or name in names:
            raise invalid(f"{where}.name")
        names.add(name)
        function: dict = {"name": name}
        description = tool.get("description")
        if description is not None:
            if not isinstance(description, str):
                raise invalid(f"{where}.description")
            function["description"] = description
        schema = tool.get("input_schema")
        if not isinstance(schema, dict):
            raise invalid(f"{where}.input_schema")
        function["parameters"] = schema
        for flag in ("defer_loading", "strict", "eager_input_streaming"):
            if tool.get(flag) is not None and not isinstance(tool[flag], bool):
                raise invalid(f"{where}.{flag}")
            if flag != "defer_loading" and tool.get(flag):
                ignored.add(flag)
        if tool.get("defer_loading"):
            continue
        out.append({"type": "function", "function": function})
        if len(out) > limit:
            raise invalid("tools")
    return out, ignored


def _tool_choice(raw, tools: list, ignored: set):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise invalid("tool_choice")
    kind = raw.get("type")
    allowed = ["type", "disable_parallel_tool_use"]
    if kind == "tool":
        allowed.append("name")
    _keys(raw, allowed, "tool_choice")
    flag = raw.get("disable_parallel_tool_use")
    if flag is not None and not isinstance(flag, bool):
        raise invalid("tool_choice.disable_parallel_tool_use")
    if flag:
        ignored.add("tool_choice.disable_parallel_tool_use")
    if kind in ("auto", "none"):
        return kind
    if kind == "any":
        if not tools:
            raise invalid("tool_choice")
        return "required"
    if kind == "tool":
        name = raw.get("name")
        if not _one_of(name, {tool["function"]["name"] for tool in tools}):
            raise invalid("tool_choice.name")
        return {"type": "function", "function": {"name": name}}
    raise invalid("tool_choice.type")


def _thinking(raw, ignored: set) -> bool:
    """Return whether the model's reasoning is shown, as thinking blocks.

    The route cannot make a model think or stop it: a model that reasons does so whatever
    `thinking` says. Reasoning is shown when thinking is asked for and not hidden."""
    if raw is None:
        return False
    if not isinstance(raw, dict):
        raise invalid("thinking")
    kind = raw.get("type")
    if not _one_of(kind, _THINKING):
        raise invalid("thinking.type")
    allowed = {"disabled": ("type",), "enabled": ("type", "budget_tokens", "display")}
    _keys(raw, allowed.get(kind, ("type", "display")), "thinking")
    if kind == "disabled":
        ignored.add("thinking.type")
        return False
    if kind == "enabled":
        if _count(raw.get("budget_tokens"), "thinking.budget_tokens") is None:
            raise invalid("thinking.budget_tokens")
        ignored.add("thinking.budget_tokens")
    display = raw.get("display")
    if display is not None and not _one_of(display, _DISPLAY):
        raise invalid("thinking.display")
    return display != "omitted"


def _output_config(raw) -> Optional[str]:
    """Return the route's effort for `output_config.effort`; structured output is refused."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise invalid("output_config")
    _keys(raw, ("effort", "format", "task_budget"), "output_config")
    for key in ("format", "task_budget"):
        if not _unset(raw.get(key)):
            raise unsupported(f"output_config.{key}")
    effort = raw.get("effort")
    if effort is None:
        return None
    if not _one_of(effort, _EFFORTS):
        raise invalid("output_config.effort")
    return _EFFORTS[effort]


def _context_management(raw) -> None:
    """Only clearing earlier thinking is accepted: it holds already. Clearing tool results, or
    any other edit, would change what the model is sent, and the route does not do it.
    """
    if raw is None:
        return
    if not isinstance(raw, dict):
        raise invalid("context_management")
    _keys(raw, ("edits",), "context_management")
    edits = raw.get("edits")
    if edits is None:
        return
    if not isinstance(edits, list):
        raise invalid("context_management.edits")
    for index, edit in enumerate(edits):
        where = f"context_management.edits.{index}"
        if not isinstance(edit, dict):
            raise invalid(where)
        if edit.get("type") != _CLEAR_THINKING:
            raise unsupported(f"{where}.type")
        _keys(edit, ("type", "keep"), where)


def parse_messages_request(body: bytes) -> MessagesRequest:
    """Check a Messages request body (INV-INF-11, INV-INF-16); nothing is spent on a refusal."""
    data = _json_object(body)
    ignored: set = set()
    for key, value in data.items():
        if key in _HONOURED:
            continue
        if key in IGNORED:
            if value is not None:
                ignored.add(key)
            continue
        if key in _CREDENTIALS:
            raise unsupported(key)
        if key in _REFUSED:
            if _unset(value):
                continue
            raise unsupported(key)
        raise unknown(key)
    model = data.get("model")
    if not isinstance(model, str) or not 1 <= len(model) <= 256:
        raise invalid("model")
    budget = _count(data.get("max_tokens"), "max_tokens")
    if budget is None:
        raise invalid("max_tokens")  # required, as on Anthropic's own service
    system = data.get("system")
    if system is not None:
        system = _system(system, "system")
    tools, tools_ignored = _tools(data.get("tools"), max_tools())
    messages, first_image = _messages(
        data.get("messages"), system, max_messages(), ignored
    )
    tool_choice = _tool_choice(data.get("tool_choice"), tools, ignored)
    stream = data.get("stream", False)
    if stream is None:
        stream = False
    if not isinstance(stream, bool):
        raise invalid("stream")
    stop = data.get("stop_sequences")
    if _unset(stop):
        stop = ()
    elif not valid_stop(stop):
        raise invalid("stop_sequences")
    show = _thinking(data.get("thinking"), ignored)
    effort = _output_config(data.get("output_config"))
    _context_management(data.get("context_management"))
    chat = ChatRequest(
        model=model,
        messages=messages,
        tools=tools,
        tool_choice=tool_choice,
        stream=stream,
        budget=budget,
        budget_param="max_tokens",
        reasoning_effort=effort,
        stop=tuple(stop),
        image_param=first_image,
        ignored=tuple(sorted(ignored | tools_ignored)),
        effort_param="output_config.effort",
        effort_hint=True,
        input_param="messages",
        stop_param="stop_sequences",
    )
    return MessagesRequest(chat=chat, show_thinking=show)


# --------------------------------------------------------------------------- the errors
_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    402: "billing_error",
    403: "permission_error",
    404: "not_found_error",
    413: "request_too_large",
    429: "rate_limit_error",
}
# The words that Anthropic's clients act on: an unknown field, and a prompt too long for the
# model, which Claude Code answers by compacting the conversation (research O37).
_WORDS = {
    "unknown_parameter": "Extra inputs are not permitted",
    "context_length_exceeded": "prompt is too long: the messages and max_tokens exceed the"
    " model's context window",
}


def error_object(error: CompatError) -> dict:
    """The route's refusal in Anthropic's shape, with the same fixed text and field."""
    text = _WORDS.get(error.code, error.message)
    if error.param and error.code != "context_length_exceeded":
        text = f"{error.param}: {text}"
    if error.limit:
        text = f"{text}. {error.limit}"
    return {"type": _TYPES.get(error.status, "api_error"), "message": text}


def error_body(error: CompatError, request_id: str) -> dict:
    return {"type": "error", "error": error_object(error), "request_id": request_id}


# --------------------------------------------------------------------------- the reply
def usage_of(body) -> dict:
    """Anthropic's usage from the route's usage: the input that the host's prompt cache served and
    the input that it wrote there apart, as Anthropic counts them.

    A local model's reply has no counts (INV-INF-13); its usage is zero."""
    if body is None:
        return {
            "input_tokens": 0,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
            "output_tokens": 0,
        }
    details = body.get("prompt_tokens_details", {})
    cached = details.get("cached_tokens", 0) or 0
    written = details.get("cache_write_tokens", 0)
    return {
        "input_tokens": max(body["prompt_tokens"] - cached - written, 0),
        "cache_creation_input_tokens": written,
        "cache_read_input_tokens": cached,
        "output_tokens": body["completion_tokens"],
    }


class MessageReply:
    """The reply as a Message, built from the route's events.

    `add` takes the events in their order and returns the stream's events that each one makes:
    text, and reasoning when it is shown, are passed on as they arrive; each tool call is written
    whole when the model's turn ends (the provider's deltas may come in any order), with its
    input as the JSON object the model wrote, never one the route makes up; the stop reason and
    the usage (`message_delta`) and `message_stop` come only with the route's `done`, after the
    final usage and, for a managed model, after settlement (INV-INF-09). Nothing of a provider's
    frame is passed on as it came.
    """

    def __init__(self, asked: MessagesRequest, model: str):
        self.asked = asked
        self.model = model
        self.id = f"msg_{secrets.token_hex(12)}"
        self.content: list = []
        self.current: Optional[dict] = None
        self.calls: dict = {}
        self.wrote_calls = False
        self.finish: Optional[str] = None
        self.usage: Optional[dict] = None

    def stop_reason(self) -> str:
        if self.finish == "length":
            return "max_tokens"
        if self.finish == "content_filter":
            return "refusal"
        return "tool_use" if self.wrote_calls else "end_turn"

    def message(self, *, done: bool) -> dict:
        return {
            "id": self.id,
            "type": "message",
            "role": "assistant",
            "model": self.model,
            "content": list(self.content) if done else [],
            "stop_reason": self.stop_reason() if done else None,
            "stop_sequence": None,
            "usage": usage_of(self.usage if done else None),
        }

    def body(self) -> dict:
        """The reply that is not streamed."""
        return self.message(done=True)

    # ----------------------------------------------------------------- the events
    def start(self) -> list:
        return [{"type": "message_start", "message": self.message(done=False)}]

    @staticmethod
    def failed(error: CompatError) -> dict:
        """After the stream began: the one event of a failure, with a fixed text."""
        return {"type": "error", "error": error_object(error)}

    def _open(self, kind: str) -> list:
        index = len(self.content)
        if kind == "thinking":
            block = {"type": "thinking", "thinking": "", "signature": ""}
        else:
            block = {"type": "text", "text": ""}
        self.current = {"kind": kind, "index": index, "text": []}
        self.content.append(dict(block))
        return [{"type": "content_block_start", "index": index, "content_block": block}]

    def _close(self) -> list:
        current = self.current
        if current is None:
            return []
        self.current = None
        index, text = current["index"], "".join(current["text"])
        if current["kind"] == "thinking":
            # The route signs nothing; a thinking block sent back is never sent to a model.
            self.content[index] = {
                "type": "thinking",
                "thinking": text,
                "signature": "",
            }
        else:
            self.content[index] = {"type": "text", "text": text}
        return [{"type": "content_block_stop", "index": index}]

    def _delta(self, kind: str, text: str) -> list:
        events = []
        if self.current is None or self.current["kind"] != kind:
            events += self._close()
            events += self._open(kind)
        current = self.current
        current["text"].append(text)
        if kind == "thinking":
            delta = {"type": "thinking_delta", "thinking": text}
        else:
            delta = {"type": "text_delta", "text": text}
        events.append(
            {"type": "content_block_delta", "index": current["index"], "delta": delta}
        )
        return events

    def _tool_uses(self) -> list:
        events = []
        for _, call in sorted(self.calls.items()):
            arguments = call["arguments"]
            try:
                value = read_json(arguments) if arguments.strip() else {}
            except ValueError:
                value = None
            if not isinstance(value, dict):
                if self.finish == "length":
                    continue  # a call the cut-off left unfinished; the stop reason says so
                # The dialect carries a call's input as a JSON object; the route never makes
                # one up.
                raise upstream_error()
            index = len(self.content)
            self.content.append(
                {
                    "type": "tool_use",
                    "id": call["id"],
                    "name": call["name"],
                    "input": value,
                }
            )
            self.wrote_calls = True
            events += [
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {
                        "type": "tool_use",
                        "id": call["id"],
                        "name": call["name"],
                        "input": {},
                    },
                },
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {
                        "type": "input_json_delta",
                        "partial_json": json.dumps(value, ensure_ascii=False),
                    },
                },
                {"type": "content_block_stop", "index": index},
            ]
        self.calls = {}
        return events

    def add(self, event) -> list:
        kind, value = event
        if kind == "reasoning":
            return self._delta("thinking", value) if self.asked.show_thinking else []
        if kind == "content":
            return self._delta("text", value)
        if kind == "tool_call":
            call = self.calls.setdefault(
                value["index"], {"id": value["id"], "name": "", "arguments": ""}
            )
            call["name"] += value["name"] or ""
            call["arguments"] += value["arguments"]
            return []
        if kind == "finish":
            self.finish = value
            return self._close() + self._tool_uses()
        if kind == "usage":
            self.usage = value
            return []
        if kind == "done":
            # The stop reason, the usage and the end (INV-INF-09): after the final usage and
            # the settlement.
            events = self._close() + self._tool_uses()
            return events + [
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": self.stop_reason(), "stop_sequence": None},
                    "usage": usage_of(self.usage),
                },
                {"type": "message_stop"},
            ]
        return []
