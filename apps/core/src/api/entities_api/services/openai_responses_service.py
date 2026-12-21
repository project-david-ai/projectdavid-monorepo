"""OpenAI's Responses API on the route: the request rules and the reply (spec 016, T048).

`POST /v1/responses` is the route's second dialect. A request is translated into the same checked
request that Chat Completions makes (`ChatRequest`), and from there it is the same completion: the
one key check, the catalogue, the checks before anything is spent, the owner's slot and one
accounted attempt through the managed transport, or a call to the deployment's own inference
(INV-INF-08 to INV-INF-14). The reply's events are written back as a Response object or as the
Responses stream.

The route keeps no state (INV-INF-10): a request that names stored state is refused by name, and
`store` is never applied. The caller's items reach the model in their order; each function call
keeps the caller's call id and name, and a function of a namespace keeps its namespace
(INV-INF-15). Nothing here keeps or logs a text of the request or of the reply.
"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from src.api.entities_api.services.openai_compat_service import (
    _CREDENTIALS,
    _EFFORTS,
    _TOOL_NAME,
    ChatRequest,
    CompatError,
    _count,
    _unset,
    invalid,
    max_messages,
    max_tools,
    unknown,
    unsupported,
)

# --------------------------------------------------------------------------- the request
_HONOURED = frozenset(
    {
        "model",
        "input",
        "instructions",
        "tools",
        "tool_choice",
        "stream",
        "max_output_tokens",
        "reasoning",
        "text",
        "store",
        "include",
        "truncation",
        "background",
        "stream_options",
    }
)
# Accepted and not applied, as on Chat Completions; Codex sends `client_metadata` and its
# conversation id as `prompt_cache_key` with every request (research O36).
IGNORED = frozenset(
    {
        "temperature",
        "top_p",
        "parallel_tool_calls",
        "user",
        "metadata",
        "service_tier",
        "prompt_cache_key",
        "prompt_cache_retention",
        "prompt_cache_options",
        "safety_identifier",
        "client_metadata",
        "max_tool_calls",
    }
)
# What only a service that keeps responses can do: refused by name (INV-INF-10, INV-INF-15).
_STATEFUL = frozenset({"previous_response_id", "conversation", "prompt"})
_REFUSED = frozenset(
    {
        "top_logprobs",
        "context_management",
        "moderation",
        "image",
        "background_options",
    }
)
# The hosted web search that Codex offers with every request: accepted and not applied, so the
# model is never offered it; any other hosted tool is refused (research D82).
_SEARCH = frozenset(
    {
        "web_search",
        "web_search_2025_08_26",
        "web_search_preview",
        "web_search_preview_2025_03_11",
    }
)
_ITEM_KEYS = {
    "message": frozenset({"type", "role", "content", "id", "status", "phase"}),
    "function_call": frozenset(
        {"type", "call_id", "name", "arguments", "id", "status", "namespace"}
    ),
    "function_call_output": frozenset({"type", "call_id", "output", "id", "status"}),
    "reasoning": frozenset(
        {"type", "id", "summary", "content", "encrypted_content", "status"}
    ),
}
_INPUT_ROLES = frozenset({"user", "assistant", "system", "developer"})
_SUMMARIES = frozenset({"auto", "concise", "detailed"})
_VERBOSITY = frozenset({"low", "medium", "high"})


@dataclass
class ResponsesRequest:
    """A checked Responses request: the completion it asks for and what its reply echoes."""

    chat: ChatRequest
    # The flat name the model is offered for each function of a namespace: (namespace, name).
    spaced: dict = field(default_factory=dict)
    instructions: Optional[str] = None
    max_output_tokens: Optional[int] = None
    tools: list = field(default_factory=list)
    tool_choice: Any = "auto"
    parallel_tool_calls: bool = True
    metadata: dict = field(default_factory=dict)
    summary: Optional[str] = None


def _text(value, where: str) -> str:
    if not isinstance(value, str):
        raise invalid(where)
    return value


def _part(part, here: str, role: str, ignored: set) -> dict:
    """One content part of a message, as a Chat Completions part."""
    if not isinstance(part, dict):
        raise invalid(here)
    kind = part.get("type")
    if role == "assistant":
        if kind == "output_text":
            extra = set(part) - {"type", "text", "annotations", "logprobs"}
            if extra:
                raise unknown(f"{here}.{sorted(extra)[0]}")
            for key in ("annotations", "logprobs"):
                if not _unset(part.get(key)):
                    ignored.add(f"input.{key}")
            return {"type": "text", "text": _text(part.get("text"), f"{here}.text")}
        if kind == "refusal":
            if set(part) - {"type", "refusal"}:
                raise unknown(here)
            return {
                "type": "text",
                "text": _text(part.get("refusal"), f"{here}.refusal"),
            }
        raise unsupported(f"{here}.type")
    if kind == "input_text":
        if set(part) - {"type", "text"}:
            raise unknown(here)
        return {"type": "text", "text": _text(part.get("text"), f"{here}.text")}
    if kind == "input_image" and role == "user":
        extra = set(part) - {"type", "image_url", "detail", "file_id"}
        if extra:
            raise unknown(f"{here}.{sorted(extra)[0]}")
        if part.get("file_id") is not None:
            raise unsupported(f"{here}.file_id")  # a stored file: the route keeps none
        image = {"url": _text(part.get("image_url"), f"{here}.image_url")}
        if part.get("detail") is not None:
            if part["detail"] not in ("auto", "low", "high"):
                raise invalid(f"{here}.detail")
            image["detail"] = part["detail"]
        return {"type": "image_url", "image_url": image}
    raise unsupported(f"{here}.type")


def _content(content, where: str, role: str, ignored: set) -> tuple[Any, bool]:
    """A message's content as Chat Completions content; return (content, has_images).

    A list of parts stays a list, as Chat Completions takes it; the model's own parts are text
    only and are joined, as most providers take an assistant turn."""
    if isinstance(content, str):
        return content, False
    if not isinstance(content, list) or not content:
        raise invalid(f"{where}.content")
    parts = [
        _part(part, f"{where}.content[{index}]", role, ignored)
        for index, part in enumerate(content)
    ]
    if role == "assistant":
        return "".join(part["text"] for part in parts), False
    return parts, any(part["type"] == "image_url" for part in parts)


def _output(output, where: str) -> str:
    """A function's output as the text of a tool message; images and files are refused."""
    if isinstance(output, str):
        return output
    if not isinstance(output, list):
        raise invalid(f"{where}.output")
    texts = []
    for index, part in enumerate(output):
        here = f"{where}.output[{index}]"
        if not isinstance(part, dict):
            raise invalid(here)
        if part.get("type") != "input_text":
            # A Chat Completions tool message carries text only (research D82).
            raise unsupported(f"{here}.type")
        if set(part) - {"type", "text"}:
            raise unknown(here)
        texts.append(_text(part.get("text"), f"{here}.text"))
    return "".join(texts)


def _flat(space: Optional[str], name: str) -> str:
    """The name the model is offered for a function, with its namespace if it has one."""
    return name if space is None else f"{space}__{name}"


def _input(raw, instructions, spaced, limit) -> tuple[list, Optional[str], set]:
    """The caller's items as Chat Completions messages, in their order (INV-INF-15)."""
    if isinstance(raw, str):
        items = [{"type": "message", "role": "user", "content": raw}]
    elif isinstance(raw, list) and 1 <= len(raw) <= limit:
        items = raw
    else:
        raise invalid("input")
    messages: list = []
    if instructions:
        messages.append({"role": "system", "content": instructions})
    first_image = None
    ignored: set = set()
    answerable: set = set()
    flat_of = {pair: flat for flat, pair in spaced.items()}
    for index, item in enumerate(items):
        where = f"input[{index}]"
        if not isinstance(item, dict):
            raise invalid(where)
        kind = item.get("type", "message" if "role" in item else None)
        if not isinstance(kind, str):
            raise invalid(f"{where}.type")
        keys = _ITEM_KEYS.get(kind)
        if keys is None:
            # Stored items (`item_reference`), hosted tools' calls and custom tools' calls.
            raise unsupported(f"{where}.type")
        extra = set(item) - keys
        if extra:
            raise unknown(f"{where}.{sorted(extra)[0]}")
        if kind == "message":
            role = item.get("role")
            if role not in _INPUT_ROLES:
                raise invalid(f"{where}.role")
            if item.get("phase") is not None:
                if role != "assistant" or item["phase"] not in (
                    "commentary",
                    "final_answer",
                ):
                    raise invalid(f"{where}.phase")
                ignored.add("input.phase")
            content, has_images = _content(item.get("content"), where, role, ignored)
            if has_images and first_image is None:
                first_image = f"{where}.content"
            if role == "assistant":
                answerable = set()
            messages.append(
                {"role": "system" if role == "developer" else role, "content": content}
            )
        elif kind == "function_call":
            call_id = item.get("call_id")
            name = item.get("name")
            space = item.get("namespace")
            if not isinstance(call_id, str) or not 1 <= len(call_id) <= 256:
                raise invalid(f"{where}.call_id")
            if not isinstance(name, str) or not name:
                raise invalid(f"{where}.name")
            if space is not None and (
                not isinstance(space, str) or not _TOOL_NAME.fullmatch(space)
            ):
                raise invalid(f"{where}.namespace")
            arguments = _text(item.get("arguments", ""), f"{where}.arguments")
            call = {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": flat_of.get((space, name), _flat(space, name)),
                    "arguments": arguments,
                },
            }
            last = messages[-1] if messages else None
            if last is None or last["role"] != "assistant":
                # Calls that follow a tool's output, or open the input, start a turn.
                last = {"role": "assistant", "content": None}
                messages.append(last)
                answerable = set()
            last.setdefault("tool_calls", []).append(call)
            answerable.add(call_id)
        elif kind == "function_call_output":
            # An output must answer a call of the closest preceding turn of the model, as on
            # Chat Completions; a provider would refuse it only after the hold was admitted.
            call_id = item.get("call_id")
            if not isinstance(call_id, str) or call_id not in answerable:
                raise invalid(f"{where}.call_id")
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": _output(item.get("output"), where),
                }
            )
        else:
            # A reasoning item: the managed models are not sent their earlier reasoning.
            ignored.add("input.reasoning")
    return messages, first_image, ignored


def _function(tool, where, names, *, space=None, about=None) -> tuple[dict, bool]:
    extra = set(tool) - {"type", "name", "description", "parameters", "strict"}
    if extra:
        raise unknown(f"{where}.{sorted(extra)[0]}")
    name = tool.get("name")
    if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name):
        raise invalid(f"{where}.name")
    flat = _flat(space, name)
    if not _TOOL_NAME.fullmatch(flat) or flat in names:
        raise invalid(f"{where}.name")
    names.add(flat)
    clean: dict = {"name": flat}
    description = tool.get("description")
    if description is not None and not isinstance(description, str):
        raise invalid(f"{where}.description")
    told = "\n\n".join(text for text in (about, description) if text)
    if told:
        clean["description"] = told
    parameters = tool.get("parameters")
    if parameters is not None:
        if not isinstance(parameters, dict):
            raise invalid(f"{where}.parameters")
        clean["parameters"] = parameters
    strict = tool.get("strict")
    if strict is not None and not isinstance(strict, bool):
        raise invalid(f"{where}.strict")
    return {"type": "function", "function": clean}, strict is True


def _tools(raw, limit: int) -> tuple[list, dict, set]:
    """Function tools and namespaces of them as Chat Completions tools; return the tools, the
    namespace and name of each flat name, and what was accepted and not applied."""
    if raw is None:
        return [], {}, set()
    if not isinstance(raw, list):
        raise invalid("tools")
    out: list = []
    names: set = set()
    spaced: dict = {}
    ignored: set = set()
    for index, tool in enumerate(raw):
        where = f"tools[{index}]"
        if not isinstance(tool, dict):
            raise invalid(where)
        kind = tool.get("type")
        if kind in _SEARCH:
            ignored.add(f"tools.{kind}")
            continue
        if kind == "function":
            function, strict = _function(tool, where, names)
            out.append(function)
        elif kind == "namespace":
            extra = set(tool) - {"type", "name", "description", "tools"}
            if extra:
                raise unknown(f"{where}.{sorted(extra)[0]}")
            space = tool.get("name")
            if not isinstance(space, str) or not _TOOL_NAME.fullmatch(space):
                raise invalid(f"{where}.name")
            about = tool.get("description")
            if about is not None and not isinstance(about, str):
                raise invalid(f"{where}.description")
            members = tool.get("tools")
            if not isinstance(members, list) or not members:
                raise invalid(f"{where}.tools")
            strict = False
            for number, member in enumerate(members):
                here = f"{where}.tools[{number}]"
                if not isinstance(member, dict):
                    raise invalid(here)
                if member.get("type") != "function":
                    raise unsupported(f"{here}.type")
                function, flagged = _function(
                    member, here, names, space=space, about=about
                )
                spaced[function["function"]["name"]] = (space, member["name"])
                out.append(function)
                strict = strict or flagged
        else:
            raise unsupported(f"{where}.type")
        if strict:
            ignored.add("strict")  # strict validation is not applied
        if len(out) > limit:
            raise invalid("tools")
    return out, spaced, ignored


def _tool_choice(raw, tools: list, spaced: dict):
    if raw is None:
        return None
    if raw in ("auto", "none"):
        return raw
    if raw == "required" and tools:
        return raw
    if isinstance(raw, dict) and raw.get("type") == "function":
        name = raw.get("name")
        offered = {tool["function"]["name"] for tool in tools}
        if set(raw) == {"type", "name"} and name in offered and name not in spaced:
            return {"type": "function", "function": {"name": name}}
        raise invalid("tool_choice")
    if isinstance(raw, dict) and isinstance(raw.get("type"), str):
        raise unsupported("tool_choice")  # hosted, custom and allowed-tools choices
    raise invalid("tool_choice")


def _reasoning(raw, ignored: list) -> tuple[Optional[str], Optional[str]]:
    """Return (effort, summary); the effort is honoured, a summary is not written."""
    if raw is None:
        return None, None
    if not isinstance(raw, dict):
        raise invalid("reasoning")
    extra = set(raw) - {"effort", "summary", "generate_summary"}
    if extra:
        raise unknown(f"reasoning.{sorted(extra)[0]}")
    effort = raw.get("effort")
    if effort is not None and effort not in _EFFORTS:
        raise invalid("reasoning.effort")
    summary = None
    for key in ("summary", "generate_summary"):
        value = raw.get(key)
        if value is not None:
            if value not in _SUMMARIES:
                raise invalid(f"reasoning.{key}")
            summary = value
            ignored.append(f"reasoning.{key}")
    return effort, summary


def _text_config(raw, ignored: list) -> None:
    if raw is None:
        return
    if not isinstance(raw, dict):
        raise invalid("text")
    extra = set(raw) - {"format", "verbosity"}
    if extra:
        raise unknown(f"text.{sorted(extra)[0]}")
    if raw.get("format") not in (None, {"type": "text"}):
        raise unsupported("text.format")  # structured output, as `response_format`
    verbosity = raw.get("verbosity")
    if verbosity is not None:
        if verbosity not in _VERBOSITY:
            raise invalid("text.verbosity")
        ignored.append("text.verbosity")


def parse_responses_request(body: bytes) -> ResponsesRequest:
    """Check a Responses request body (INV-INF-11, INV-INF-15); nothing is spent on a refusal."""
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise invalid(None) from None
    if not isinstance(data, dict):
        raise invalid(None)
    ignored: list = []
    for key, value in data.items():
        if key in _HONOURED:
            continue
        if key in IGNORED:
            if value is not None:
                ignored.append(key)
            continue
        if key in _CREDENTIALS:
            raise unsupported(key)
        if key in _STATEFUL or key in _REFUSED:
            if _unset(value):
                continue
            raise unsupported(key)
        raise unknown(key)
    if data.get("background") not in (None, False):
        raise unsupported("background")
    store = data.get("store")
    if store not in (None, False, True):
        raise invalid("store")
    if store:
        ignored.append("store")  # nothing is stored, whatever `store` says
    include = data.get("include")
    if include is not None:
        if not isinstance(include, list) or not all(
            isinstance(name, str) for name in include
        ):
            raise invalid("include")
        if include:
            ignored.append("include")
    if data.get("truncation") not in (None, "disabled"):
        if data["truncation"] == "auto":
            raise unsupported("truncation")
        raise invalid("truncation")
    options = data.get("stream_options")
    if options is not None:
        if not isinstance(options, dict):
            raise invalid("stream_options")
        if set(options) - {"include_obfuscation"}:
            extra = sorted(set(options) - {"include_obfuscation"})[0]
            raise unknown(f"stream_options.{extra}")
        flag = options.get("include_obfuscation")
        if flag is not None and not isinstance(flag, bool):
            raise invalid("stream_options.include_obfuscation")
        if flag:
            ignored.append("stream_options.include_obfuscation")
    model = data.get("model")
    if not isinstance(model, str) or not 1 <= len(model) <= 256:
        raise invalid("model")
    instructions = data.get("instructions")
    if instructions is not None and not isinstance(instructions, str):
        raise invalid("instructions")
    tools, spaced, tools_ignored = _tools(data.get("tools"), max_tools())
    messages, first_image, input_ignored = _input(
        data.get("input"), instructions, spaced, max_messages()
    )
    tool_choice = _tool_choice(data.get("tool_choice"), tools, spaced)
    stream = data.get("stream", False)
    if stream is None:
        stream = False
    if not isinstance(stream, bool):
        raise invalid("stream")
    budget = _count(data.get("max_output_tokens"), "max_output_tokens")
    effort, summary = _reasoning(data.get("reasoning"), ignored)
    _text_config(data.get("text"), ignored)
    parallel = data.get("parallel_tool_calls")
    metadata = data.get("metadata")
    chat = ChatRequest(
        model=model,
        messages=messages,
        tools=tools,
        tool_choice=tool_choice,
        stream=stream,
        budget=budget,
        budget_param="max_output_tokens",
        reasoning_effort=effort,
        image_param=first_image,
        ignored=tuple(sorted(set(ignored) | tools_ignored | input_ignored)),
        effort_param="reasoning.effort",
        input_param="input",
    )
    return ResponsesRequest(
        chat=chat,
        spaced=spaced,
        instructions=instructions,
        max_output_tokens=budget,
        tools=list(data.get("tools") or []),
        tool_choice=data.get("tool_choice") or "auto",
        parallel_tool_calls=parallel if isinstance(parallel, bool) else True,
        metadata=metadata if isinstance(metadata, dict) else {},
        summary=summary,
    )


# --------------------------------------------------------------------------- the reply
def _ident(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(24)}"


def usage_of(body) -> Optional[dict]:
    """The Responses usage object from the route's usage (the attempt's final usage)."""
    if body is None:
        return None
    return {
        "input_tokens": body["prompt_tokens"],
        "input_tokens_details": {
            "cached_tokens": body.get("prompt_tokens_details", {}).get(
                "cached_tokens", 0
            )
        },
        "output_tokens": body["completion_tokens"],
        "output_tokens_details": {
            "reasoning_tokens": body.get("completion_tokens_details", {}).get(
                "reasoning_tokens", 0
            )
        },
        "total_tokens": body["total_tokens"],
    }


_INCOMPLETE = {"length": "max_output_tokens", "content_filter": "content_filter"}


class ResponseReply:
    """The reply as a Response object, built from the route's events.

    `add` takes the events in their order and returns the stream's events that each one makes:
    text and reasoning are passed on as they arrive; each function call is written whole when
    the model's turn ends (the provider's deltas may come in any order); the terminal event
    comes only with the route's `done`, after the final usage and, for a managed model, after
    settlement (INV-INF-09). Nothing of a provider's frame is passed on as it came.
    """

    def __init__(self, asked: ResponsesRequest, model: str):
        self.asked = asked
        self.model = model
        self.id = _ident("resp")
        self.created_at = int(time.time())
        self.sequence = 0
        self.output: list = []
        self.current: Optional[dict] = None
        self.calls: dict = {}
        self.finish: Optional[str] = None
        self.usage: Optional[dict] = None

    # ----------------------------------------------------------------- the object
    def snapshot(self, status: str, error: Optional[CompatError] = None) -> dict:
        reason = _INCOMPLETE.get(self.finish) if status == "incomplete" else None
        return {
            "id": self.id,
            "object": "response",
            "created_at": self.created_at,
            "status": status,
            "background": False,
            "error": (
                None
                if error is None
                else {"code": error.code, "message": error.message}
            ),
            "incomplete_details": None if reason is None else {"reason": reason},
            "instructions": self.asked.instructions,
            "max_output_tokens": self.asked.max_output_tokens,
            "metadata": self.asked.metadata,
            "model": self.model,
            "output": list(self.output),
            "parallel_tool_calls": self.asked.parallel_tool_calls,
            "previous_response_id": None,
            "reasoning": {
                "effort": self.asked.chat.reasoning_effort,
                "summary": None,
            },
            "store": False,
            "temperature": None,
            "text": {"format": {"type": "text"}},
            "tool_choice": self.asked.tool_choice,
            "tools": self.asked.tools,
            "top_p": None,
            "truncation": "disabled",
            "usage": usage_of(self.usage) if status != "failed" else None,
            "user": None,
        }

    def status(self) -> str:
        return "incomplete" if self.finish in _INCOMPLETE else "completed"

    def body(self) -> dict:
        """The non-streamed reply."""
        return self.snapshot(self.status())

    # ----------------------------------------------------------------- the events
    def _event(self, kind: str, **body) -> dict:
        event = {"type": kind, "sequence_number": self.sequence, **body}
        self.sequence += 1
        return event

    def start(self) -> list:
        return [
            self._event("response.created", response=self.snapshot("in_progress")),
            self._event("response.in_progress", response=self.snapshot("in_progress")),
        ]

    def failed(self, error: CompatError) -> dict:
        """After the stream began: the one event of a failure, with a fixed text."""
        return self._event("response.failed", response=self.snapshot("failed", error))

    def _open(self, kind: str) -> list:
        index = len(self.output)
        if kind == "reasoning":
            item = {
                "id": _ident("rs"),
                "type": "reasoning",
                "summary": [],
                "content": [],
                "status": "in_progress",
            }
            part = {"type": "reasoning_text", "text": ""}
        else:
            item = {
                "id": _ident("msg"),
                "type": "message",
                "status": "in_progress",
                "role": "assistant",
                "content": [],
            }
            part = {
                "type": "output_text",
                "text": "",
                "annotations": [],
                "logprobs": [],
            }
        self.current = {"kind": kind, "index": index, "item": item, "text": []}
        self.output.append(item)
        return [
            self._event("response.output_item.added", output_index=index, item=item),
            self._event(
                "response.content_part.added",
                item_id=item["id"],
                output_index=index,
                content_index=0,
                part=part,
            ),
        ]

    def _close(self, status: str) -> list:
        current = self.current
        if current is None:
            return []
        self.current = None
        item, index = current["item"], current["index"]
        text = "".join(current["text"])
        if current["kind"] == "reasoning":
            part = {"type": "reasoning_text", "text": text}
            done = self._event(
                "response.reasoning_text.done",
                item_id=item["id"],
                output_index=index,
                content_index=0,
                text=text,
            )
        else:
            part = {
                "type": "output_text",
                "text": text,
                "annotations": [],
                "logprobs": [],
            }
            done = self._event(
                "response.output_text.done",
                item_id=item["id"],
                output_index=index,
                content_index=0,
                text=text,
                logprobs=[],
            )
        finished = {**item, "status": status, "content": [part]}
        self.output[index] = finished
        return [
            done,
            self._event(
                "response.content_part.done",
                item_id=item["id"],
                output_index=index,
                content_index=0,
                part=part,
            ),
            self._event("response.output_item.done", output_index=index, item=finished),
        ]

    def _delta(self, kind: str, text: str) -> list:
        events = []
        if self.current is None or self.current["kind"] != kind:
            events += self._close("completed")
            events += self._open(kind)
        current = self.current
        current["text"].append(text)
        name = (
            "response.reasoning_text.delta"
            if kind == "reasoning"
            else "response.output_text.delta"
        )
        extra = {} if kind == "reasoning" else {"logprobs": []}
        events.append(
            self._event(
                name,
                item_id=current["item"]["id"],
                output_index=current["index"],
                content_index=0,
                delta=text,
                **extra,
            )
        )
        return events

    def _function_calls(self) -> list:
        events = []
        for _, call in sorted(self.calls.items()):
            index = len(self.output)
            item = {
                "id": _ident("fc"),
                "type": "function_call",
                "status": "in_progress",
                "call_id": call["id"],
                "name": call["name"],
                "arguments": "",
            }
            pair = self.asked.spaced.get(call["name"])
            if pair is not None:
                # A function of a namespace is returned under its own name, with its namespace.
                item["namespace"], item["name"] = pair
            done = {**item, "status": "completed", "arguments": call["arguments"]}
            self.output.append(done)
            events += [
                self._event(
                    "response.output_item.added", output_index=index, item=item
                ),
                self._event(
                    "response.function_call_arguments.delta",
                    item_id=item["id"],
                    output_index=index,
                    delta=call["arguments"],
                ),
                self._event(
                    "response.function_call_arguments.done",
                    item_id=item["id"],
                    output_index=index,
                    name=done["name"],
                    arguments=call["arguments"],
                ),
                self._event("response.output_item.done", output_index=index, item=done),
            ]
        self.calls = {}
        return events

    def add(self, event) -> list:
        kind, value = event
        if kind in ("reasoning", "content"):
            return self._delta("reasoning" if kind == "reasoning" else "message", value)
        if kind == "tool_call":
            call = self.calls.setdefault(
                value["index"], {"id": value["id"], "name": "", "arguments": ""}
            )
            call["name"] += value["name"] or ""
            call["arguments"] += value["arguments"]
            return []
        if kind == "finish":
            self.finish = value
            cut = "incomplete" if value in _INCOMPLETE else "completed"
            return self._close(cut) + self._function_calls()
        if kind == "usage":
            self.usage = value
            return []
        if kind == "done":
            # The terminal event (INV-INF-09): after the final usage and the settlement.
            events = self._close("completed") + self._function_calls()
            status = self.status()
            name = (
                "response.incomplete"
                if status == "incomplete"
                else "response.completed"
            )
            return events + [self._event(name, response=self.snapshot(status))]
        return []
