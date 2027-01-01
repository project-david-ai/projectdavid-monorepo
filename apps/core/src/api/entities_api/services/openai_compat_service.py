"""OpenAI-compatible chat completions: the request rules, the catalogue and the calls (spec 016).

The route is a client edge. It speaks OpenAI Chat Completions to the caller and runs each
completion of a managed model as one accounted attempt of the key's owner through the managed
transport, unchanged: the transport claims the attempt, asks the billing service to admit a hold,
dispatches, finalises and settles, and only then hands over its terminal marker (INV-INF-09). A
self-hosted deployment may also serve its own open models (the `local` source, INV-INF-13), through
the workers that the Run path uses for them.

Nothing here keeps or logs the text of a request or a reply (INV-INF-10), and every error is an
OpenAI error object with a fixed text (INV-INF-11).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import secrets
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from projectdavid_common.schemas.enums import StatusEnum
from projectdavid_orm.projectdavid_orm.models import BaseModel, InferenceDeployment

from src.api.entities_api.clients.bedrock_gpt_oss_stream import normalize_reasoning
from src.api.entities_api.clients.bedrock_models import (
    LISTED_SINCE,
    MODELS,
    permits_qwen_vl_commissioning,
    resolve_managed_model_id,
    valid_stop,
)
from src.api.entities_api.clients.bedrock_runtime_config import BedrockRuntimeConfig
from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer
from src.api.entities_api.clients.inference_accounting_context import (
    InferenceIdentity,
    _emit_observation,
    inference_accounting_scope,
)
from src.api.entities_api.clients.inference_usage import InferenceUsage
from src.api.entities_api.clients.managed_billing_bridge import ManagedBillingBridge
from src.api.entities_api.clients.managed_vision import (
    LIMIT,
    MAX_ESTIMATED_INPUT_TOKENS,
    ManagedVisionRefused,
    ManagedVisionTooLong,
)
from src.api.entities_api.clients.ollama_client import OllamaHistoryError
from src.api.entities_api.clients.unified_async_client import (
    ManagedContextLengthExceeded,
    ManagedRequestRejected,
    get_cached_client,
)
from src.api.entities_api.services.inference_resolver import (
    InferenceResolver,
    _model_hub_root,
    _registered_variant,
    usable_by,
)
from src.api.entities_api.services.model_limits import (
    LOCAL_DEFAULT_COMPLETION_CAP,
    LOCAL_PROVIDERS,
    ModelLimits,
    load_model_limits,
)
from src.api.entities_api.services.tool_arguments import declared_parameters
from src.api.entities_api.utilities.safe_errors import InsufficientManagedCredit

LOG = logging.getLogger("projectdavid.openai_compat")

# Reasoning text is returned as `reasoning_content` (research M9, as proposed: the caller pays
# for those tokens). It is never stored or logged.
FORWARD_REASONING = True


# --------------------------------------------------------------------------- switches
def _flag(name: str) -> bool:
    return os.getenv(name, "false").strip().lower() == "true"


def compat_enabled() -> bool:
    """OPENAI_COMPAT_ENABLED; when it is not `true` the routes are not mounted."""
    return _flag("OPENAI_COMPAT_ENABLED")


def sources() -> frozenset[str]:
    """OPENAI_COMPAT_SOURCES: `managed` by default; `local` is the operator's opt-in."""
    raw = os.getenv("OPENAI_COMPAT_SOURCES", "managed")
    return frozenset(
        name.strip().lower() for name in raw.split(",") if name.strip()
    ) & {"managed", "local"}


def managed_path_on() -> bool:
    return all(
        _flag(name)
        for name in (
            "BEDROCK_ENABLED",
            "MANAGED_BILLING_TRANSPORT_ENABLED",
            "MANAGED_BILLING_ROUTING_ENABLED",
        )
    )


def setting(name: str, default: int, *, low: int = 1, high: int = 1 << 31) -> int:
    """A positive integer setting; a malformed or out-of-range value keeps the default."""
    try:
        value = int(os.getenv(name, str(default)).strip())
    except ValueError:
        return default
    return value if low <= value <= high else default


def max_body_bytes() -> int:
    return setting("OPENAI_COMPAT_MAX_BODY_BYTES", 4 * 1024 * 1024)


def max_messages() -> int:
    return setting("OPENAI_COMPAT_MAX_MESSAGES", 4096)


def max_tools() -> int:
    return setting("OPENAI_COMPAT_MAX_TOOLS", 128)


def max_in_flight() -> int:
    return setting("OPENAI_COMPAT_MAX_IN_FLIGHT", 8)


def keepalive_seconds() -> int:
    return setting("OPENAI_COMPAT_KEEPALIVE_SECONDS", 15, high=3600)


def slot_seconds() -> int:
    return setting("OPENAI_COMPAT_SLOT_SECONDS", 3600)


# --------------------------------------------------------------------------- errors
class CompatError(Exception):
    """An OpenAI error object with a fixed text; never a provider's or an exception's text."""

    def __init__(
        self, status, error_type, code, message, param=None, headers=None, limit=None
    ):
        super().__init__(code)
        self.status = status
        self.error_type = error_type
        self.code = code
        self.message = message
        self.param = param
        self.headers = dict(headers or {})
        # A limit of Core's own that was met, in a sentence that each dialect adds to its text.
        self.limit = limit

    def body(self) -> dict:
        return {
            "error": {
                "message": " ".join(filter(None, (self.message, self.limit))),
                "type": self.error_type,
                "param": self.param,
                "code": self.code,
            }
        }


def invalid_api_key() -> CompatError:
    return CompatError(
        401,
        "invalid_request_error",
        "invalid_api_key",
        "Invalid or inactive API Key.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def permission_denied() -> CompatError:
    return CompatError(
        403, "invalid_request_error", "permission_denied", "This API key is read-only."
    )


def model_not_found() -> CompatError:
    return CompatError(
        404,
        "invalid_request_error",
        "model_not_found",
        "The model does not exist or you do not have access to it.",
        param="model",
    )


def unsupported(param: str) -> CompatError:
    return CompatError(
        400,
        "invalid_request_error",
        "unsupported_parameter",
        "This parameter is not supported.",
        param=param,
    )


def unknown(param: str) -> CompatError:
    return CompatError(
        400,
        "invalid_request_error",
        "unknown_parameter",
        "Unrecognized request argument supplied.",
        param=param,
    )


def invalid(
    param: Optional[str], why: str = "Invalid value for this parameter."
) -> CompatError:
    return CompatError(400, "invalid_request_error", "invalid_value", why, param=param)


def request_too_large() -> CompatError:
    return CompatError(
        413,
        "invalid_request_error",
        "request_too_large",
        "The request body is too large.",
    )


def rate_limited(retry_after: int = 2) -> CompatError:
    return CompatError(
        429,
        "rate_limit_exceeded",
        "rate_limit_exceeded",
        "Too many completions in flight for this account.",
        headers={"Retry-After": str(retry_after)},
    )


def insufficient_quota() -> CompatError:
    return CompatError(
        402,
        "insufficient_quota",
        "insufficient_quota",
        "Insufficient credit for this request.",
    )


def provider_rejected() -> CompatError:
    return CompatError(
        400,
        "invalid_request_error",
        "provider_rejected",
        "The model provider refused the request.",
    )


def context_length_exceeded(
    param: str = "messages", limit: Optional[str] = None
) -> CompatError:
    return CompatError(
        400,
        "invalid_request_error",
        "context_length_exceeded",
        "The messages and the requested completion exceed the model's maximum"
        " context length.",
        param=param,
        limit=limit,
    )


def upstream_error() -> CompatError:
    return CompatError(
        502,
        "server_error",
        "upstream_error",
        "The model provider failed to complete the request.",
    )


def service_unavailable() -> CompatError:
    return CompatError(
        503, "server_error", "service_unavailable", "The service is unavailable."
    )


def client_closed() -> CompatError:
    """Nobody reads this answer: the caller of a reply that is not streamed has gone away."""
    return CompatError(
        499,
        "invalid_request_error",
        "client_closed_request",
        "The client closed the request before the reply was complete.",
    )


class ProviderProtocolError(Exception):
    """A provider stream that cannot be read strictly. Carries no provider text."""


# --------------------------------------------------------------------------- the request
_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_ROLES = frozenset({"system", "developer", "user", "assistant", "tool"})
_EFFORTS = frozenset({"none", "low", "medium", "high", "xhigh", "max"})
# What a model takes that takes an effort and lists no values of its own (Ergo, GPT-OSS).
_PLAIN_EFFORTS = ("low", "medium", "high")
_HONOURED = frozenset(
    {
        "model",
        "messages",
        "tools",
        "tool_choice",
        "stream",
        "stream_options",
        "max_completion_tokens",
        "max_tokens",
        "reasoning_effort",
        "stop",
        "n",
        "response_format",
    }
)
# Accepted and not applied: the managed transport keeps each model's verified provider defaults.
# The prompt cache and safety hints replace `user` in OpenAI's API; OpenHands sends
# `prompt_cache_key` (its conversation id) with every request (research O23, D43).
IGNORED = frozenset(
    {
        "temperature",
        "top_p",
        "presence_penalty",
        "frequency_penalty",
        "seed",
        "parallel_tool_calls",
        "user",
        "metadata",
        "store",
        "service_tier",
        "prompt_cache_key",
        "prompt_cache_retention",
        "safety_identifier",
    }
)
_REFUSED = frozenset(
    {
        "logprobs",
        "top_logprobs",
        "logit_bias",
        "prediction",
        "modalities",
        "audio",
        "web_search_options",
        "functions",
        "function_call",
    }
)
# A provider credential is never taken from a request, whatever it is called (INV-INF-08).
_CREDENTIALS = frozenset(
    {
        "api_key",
        "provider_key_id",
        "provider_api_key",
        "aws_access_key_id",
        "aws_secret_access_key",
        "aws_session_token",
    }
)


def _unset(value: Any) -> bool:
    return value is None or value is False or value == [] or value == ""


def _one_of(value: Any, names) -> bool:
    """Whether a JSON value is one of ``names``. A list or an object is not, and cannot even be
    looked up in a set."""
    return isinstance(value, str) and value in names


# How many lists and objects a JSON text may hold inside each other: far more than a tool's schema
# needs, and well inside of what Python can write back, wherever it is asked to.
MAX_NESTING = 200


def _number(text: str) -> float:
    """A number of a JSON text. `NaN`, `Infinity` and one beyond a double's range (`1e999`) are
    none: a provider could not read them, and no reply could repeat them."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("Not a number that JSON can hold.")
    return value


def read_json(text) -> Any:
    """A JSON value that can be written again as it was read, or ValueError."""
    try:
        value = json.loads(text, parse_float=_number, parse_constant=_number)
    except RecursionError:
        raise ValueError("Nested too deep.") from None
    level = [value] if isinstance(value, (dict, list)) else []
    for _ in range(MAX_NESTING):
        # what the lists and objects of this level hold of further ones
        level = [
            inner
            for outer in level
            for inner in (outer.values() if isinstance(outer, dict) else outer)
            if isinstance(inner, (dict, list))
        ]
        if not level:
            return value
    raise ValueError("Nested too deep.")


def _json_object(body: bytes) -> dict:
    """The request body as the JSON object that it must be. What a reply could not repeat is
    refused here, before anything is spent (INV-INF-11)."""
    try:
        data = read_json(body)
    except ValueError:
        raise invalid(None) from None
    if not isinstance(data, dict):
        raise invalid(None)
    return data


@dataclass
class ChatRequest:
    model: str
    messages: list
    tools: list = field(default_factory=list)
    tool_choice: Any = None
    stream: bool = False
    include_usage: bool = False
    budget: Optional[int] = None
    budget_param: str = "max_completion_tokens"
    reasoning_effort: Optional[str] = None
    stop: tuple = ()
    image_param: Optional[str] = None
    ignored: tuple = ()
    # The names of the dialect that the caller speaks, for the errors that name a field.
    effort_param: str = "reasoning_effort"
    input_param: str = "messages"
    stop_param: str = "stop"
    # An effort that is a hint in the caller's dialect: on a model that takes none, it is
    # accepted and named instead of refused (Anthropic's `output_config.effort`, research D83).
    effort_hint: bool = False

    def text_messages(self) -> list:
        """The messages with every list of parts joined into text (no image parts)."""
        out = []
        for message in self.messages:
            content = message.get("content")
            if isinstance(content, list):
                message = {
                    **message,
                    "content": "".join(
                        part["text"] for part in content if part["type"] == "text"
                    ),
                }
            out.append(message)
        return out


def _text_parts(content, where: str, *, images: bool) -> tuple[Any, bool]:
    """Check a list of content parts; return (parts, has_images)."""
    if not content:
        raise invalid(where)
    parts = []
    has_images = False
    for index, part in enumerate(content):
        here = f"{where}[{index}]"
        if not isinstance(part, dict):
            raise invalid(here)
        kind = part.get("type")
        if kind == "text":
            if set(part) - {"type", "text", "cache_control"}:
                raise unknown(here)
            if not isinstance(part.get("text"), str):
                raise invalid(here)
            # cache_control is accepted and has no effect.
            parts.append({"type": "text", "text": part["text"]})
        elif kind == "image_url" and images:
            image = part.get("image_url")
            if set(part) - {"type", "image_url"} or not isinstance(image, dict):
                raise invalid(here)
            if not isinstance(image.get("url"), str):
                raise invalid(here)
            parts.append({"type": "image_url", "image_url": dict(image)})
            has_images = True
        else:
            raise unsupported(here)
    return parts, has_images


def _tool_call(call, where: str) -> dict:
    if not isinstance(call, dict) or set(call) - {"id", "type", "function"}:
        raise invalid(where)
    function = call.get("function")
    if (
        call.get("type", "function") != "function"
        or not isinstance(call.get("id"), str)
        or not 1 <= len(call["id"]) <= 256
        or not isinstance(function, dict)
        or set(function) - {"name", "arguments"}
        or not isinstance(function.get("name"), str)
        or not function["name"]
        or not isinstance(function.get("arguments", ""), str)
    ):
        raise invalid(where)
    return {
        "id": call["id"],
        "type": "function",
        "function": {
            "name": function["name"],
            "arguments": function.get("arguments", ""),
        },
    }


def _messages(raw, limit: int) -> tuple[list, Optional[int], set]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= limit:
        raise invalid("messages")
    out = []
    first_image = None
    ignored: set = set()  # accepted and not applied
    answerable: set = set()
    for index, message in enumerate(raw):
        where = f"messages[{index}]"
        if not isinstance(message, dict):
            raise invalid(where)
        role = message.get("role")
        if role == "function":
            raise unsupported(f"{where}.role")
        if not _one_of(role, _ROLES):
            raise invalid(f"{where}.role")
        for key, value in message.items():
            if key in ("role", "content", "name", "tool_calls", "tool_call_id"):
                continue
            if value is None:
                continue
            if key in ("function_call", "audio"):
                raise unsupported(f"{where}.{key}")
            if key == "reasoning_content" and role == "assistant":
                # The route's own reply, sent back as it came: no model is shown it again.
                if not isinstance(value, str):
                    raise invalid(f"{where}.{key}")
                ignored.add("messages.reasoning_content")
                continue
            raise unknown(f"{where}.{key}")
        if message.get("name") is not None:
            if not isinstance(message["name"], str):
                raise invalid(f"{where}.name")
            ignored.add("name")
        content = message.get("content")
        clean = {"role": "system" if role == "developer" else role}
        if isinstance(content, str):
            clean["content"] = content
        elif isinstance(content, list):
            parts, has_images = _text_parts(
                content, f"{where}.content", images=(role == "user")
            )
            if has_images and first_image is None:
                first_image = index
            clean["content"] = parts
        elif content is None and role == "assistant":
            clean["content"] = None
        else:
            raise invalid(f"{where}.content")
        calls = message.get("tool_calls")
        if role == "assistant":
            answerable = set()
            if calls is not None:
                if not isinstance(calls, list):
                    raise invalid(f"{where}.tool_calls")
                clean_calls = [
                    _tool_call(call, f"{where}.tool_calls[{n}]")
                    for n, call in enumerate(calls)
                ]
                if clean_calls:
                    clean["tool_calls"] = clean_calls
                answerable = {call["id"] for call in clean_calls}
            if clean["content"] is None and "tool_calls" not in clean:
                clean["content"] = ""
        elif calls is not None:
            raise invalid(f"{where}.tool_calls")
        if role == "tool":
            # A result must answer a call of the closest preceding assistant message; a provider
            # would refuse it only after the hold was admitted.
            call_id = message.get("tool_call_id")
            if not isinstance(call_id, str) or call_id not in answerable:
                raise invalid(f"{where}.tool_call_id")
            if not isinstance(clean["content"], (str, list)):
                raise invalid(f"{where}.content")
            clean["tool_call_id"] = call_id
        elif message.get("tool_call_id") is not None:
            raise invalid(f"{where}.tool_call_id")
        if clean["content"] is None and role != "assistant":
            raise invalid(f"{where}.content")
        out.append(clean)
    return out, first_image, ignored


def _tools(raw, limit: int) -> tuple[list, bool]:
    if raw is None:
        return [], False
    if not isinstance(raw, list) or len(raw) > limit:
        raise invalid("tools")
    out = []
    names = set()
    strict = False
    for index, tool in enumerate(raw):
        where = f"tools[{index}]"
        if not isinstance(tool, dict):
            raise invalid(where)
        if tool.get("type") != "function":
            raise unsupported(f"{where}.type")
        if set(tool) - {"type", "function"}:
            raise unknown(where)
        function = tool.get("function")
        if not isinstance(function, dict):
            raise invalid(f"{where}.function")
        extra = set(function) - {"name", "description", "parameters", "strict"}
        if extra:
            raise unknown(f"{where}.function.{sorted(extra)[0]}")
        name = function.get("name")
        if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name) or name in names:
            raise invalid(f"{where}.function.name")
        names.add(name)
        clean = {"name": name}
        description = function.get("description")
        if description is not None:
            if not isinstance(description, str):
                raise invalid(f"{where}.function.description")
            clean["description"] = description
        parameters = function.get("parameters")
        if parameters is not None:
            if not isinstance(parameters, dict):
                raise invalid(f"{where}.function.parameters")
            clean["parameters"] = parameters
        if function.get("strict") is not None:
            if not isinstance(function["strict"], bool):
                raise invalid(f"{where}.function.strict")
            strict = True  # accepted and not applied
        out.append({"type": "function", "function": clean})
    return out, strict


def _tool_choice(raw, tools: list):
    if raw is None:
        return None
    names = {tool["function"]["name"] for tool in tools}
    if raw in ("auto", "none"):
        return raw
    if raw == "required" and tools:
        return raw
    if (
        isinstance(raw, dict)
        and set(raw) == {"type", "function"}
        and raw["type"] == "function"
        and isinstance(raw["function"], dict)
        and set(raw["function"]) == {"name"}
        and _one_of(raw["function"]["name"], names)
    ):
        return {"type": "function", "function": {"name": raw["function"]["name"]}}
    raise invalid("tool_choice")


def _count(value, param: str) -> Optional[int]:
    if value is None:
        return None
    if type(value) is not int or value < 1:  # noqa: E721
        raise invalid(param)
    return value


def _stop(value) -> tuple:
    """The stop sequences: one string or a list of up to four; none when unset."""
    if _unset(value):
        return ()
    sequences = [value] if isinstance(value, str) else value
    if not valid_stop(sequences):
        raise invalid("stop")
    return tuple(sequences)


def parse_request(body: bytes) -> ChatRequest:
    """Check a request body (INV-INF-11, INV-INF-12). Nothing is spent on a refusal."""
    data = _json_object(body)
    ignored = []
    for key, value in data.items():
        if key in _HONOURED:
            continue
        if key in IGNORED:
            if value is not None:
                ignored.append(key)
            continue
        if key in _CREDENTIALS:
            raise unsupported(key)
        if key in _REFUSED:
            if _unset(value):
                continue
            raise unsupported(key)
        raise unknown(key)
    if data.get("n") not in (None, 1):
        raise unsupported("n")
    if data.get("response_format") not in (None, {"type": "text"}):
        raise unsupported("response_format")
    model = data.get("model")
    if not isinstance(model, str) or not 1 <= len(model) <= 256:
        raise invalid("model")
    messages, first_image, left_out = _messages(data.get("messages"), max_messages())
    tools, strict = _tools(data.get("tools"), max_tools())
    tool_choice = _tool_choice(data.get("tool_choice"), tools)
    stream = data.get("stream", False)
    if stream is None:
        stream = False
    if not isinstance(stream, bool):
        raise invalid("stream")
    options = data.get("stream_options")
    include_usage = False
    if options is not None:
        if not isinstance(options, dict):
            raise invalid("stream_options")
        if set(options) - {"include_usage"}:
            raise unknown(
                f"stream_options.{sorted(set(options) - {'include_usage'})[0]}"
            )
        flag = options.get("include_usage")
        if flag is not None and not isinstance(flag, bool):
            raise invalid("stream_options.include_usage")
        include_usage = bool(flag)
    completion = _count(data.get("max_completion_tokens"), "max_completion_tokens")
    legacy = _count(data.get("max_tokens"), "max_tokens")
    if completion is not None and legacy is not None and completion != legacy:
        raise invalid("max_tokens")
    budget = completion if completion is not None else legacy
    budget_param = "max_completion_tokens" if completion is not None else "max_tokens"
    effort = data.get("reasoning_effort")
    if effort is not None and not _one_of(effort, _EFFORTS):
        raise invalid("reasoning_effort")
    stop = _stop(data.get("stop"))
    ignored.extend(left_out)
    if strict:
        ignored.append("strict")
    return ChatRequest(
        model=model,
        messages=messages,
        tools=tools,
        tool_choice=tool_choice,
        stream=stream,
        include_usage=include_usage,
        budget=budget,
        budget_param=budget_param,
        reasoning_effort=effort,
        stop=stop,
        image_param=None if first_image is None else f"messages[{first_image}].content",
        ignored=tuple(sorted(ignored)),
    )


# --------------------------------------------------------------------------- the catalogue
@dataclass(frozen=True)
class CatalogueEntry:
    id: str
    source: str  # "managed" or "local"
    cap: int
    context_window: Optional[int] = None
    # What Core sends the model at most in one request, whatever its window holds.
    max_input_bytes: Optional[int] = None
    created: int = LISTED_SINCE
    tools: bool = True
    vision: bool = False
    reasoning_effort: Optional[str] = None
    supported_reasoning_efforts: tuple = ()
    stop: bool = False
    # Internal routing identity (`bedrock/<upstream>`) for managed entries.
    # Customer-facing responses always serialize `id`, never `internal_id`.
    internal_id: Optional[str] = None

    def efforts(self) -> tuple:
        """The reasoning efforts that the model takes."""
        if self.reasoning_effort is None:
            return ()
        return self.supported_reasoning_efforts or _PLAIN_EFFORTS

    def describe(self) -> dict:
        body = {
            "id": self.id,
            "object": "model",
            "created": self.created,
            "owned_by": "projectdavid",
        }
        if self.context_window is not None:
            body["context_window"] = self.context_window
        if self.max_input_bytes is not None:
            body["max_input_bytes"] = self.max_input_bytes
        body["max_completion_tokens"] = self.cap
        if self.source == "managed":
            body["supports_tools"] = self.tools
            body["supports_vision"] = self.vision
            body["supports_reasoning_effort"] = self.reasoning_effort is not None
            if self.efforts():
                body["supported_reasoning_efforts"] = list(self.efforts())
        return body


def _managed_entries(owner_user_id: str) -> list:
    if "managed" not in sources() or not managed_path_on():
        return []
    entries = []
    for name, spec in MODELS.items():
        internal_id = f"bedrock/{name}"
        if not spec.public and not permits_qwen_vl_commissioning(
            internal_id, owner_user_id
        ):
            continue
        entries.append(
            CatalogueEntry(
                id=spec.public_id or internal_id,
                source="managed",
                cap=spec.completion_cap,
                context_window=spec.context_window,
                max_input_bytes=MAX_ESTIMATED_INPUT_TOKENS if spec.vision else None,
                created=spec.created,
                tools=spec.tools,
                vision=spec.vision,
                reasoning_effort=spec.reasoning_effort,
                supported_reasoning_efforts=spec.supported_reasoning_efforts,
                stop=spec.stop,
                internal_id=internal_id,
            )
        )
    return entries


def _window(value) -> Optional[int]:
    try:
        window = int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
    return window if window is not None and window > 0 else None


def _local_entries(db, owner_user_id: str, limits: Mapping[str, ModelLimits]) -> list:
    """The deployment's own open models that the owner may use (INV-INF-13, INV-TRN-03)."""
    if "local" not in sources():
        return []
    try:
        root = _model_hub_root()
    except ValueError:
        root = None
    windows: dict = {}
    variants: dict = {}
    rows = (
        usable_by(
            db.query(InferenceDeployment, BaseModel.endpoint).outerjoin(
                BaseModel, BaseModel.id == InferenceDeployment.base_model_id
            ),
            owner_user_id,
        )
        .filter(InferenceDeployment.status == StatusEnum.active)
        .order_by(InferenceDeployment.last_seen.desc())
        .all()
    )
    for deployment, endpoint in rows:
        if not deployment.internal_hostname:
            continue  # the resolver does not route to it yet
        window = _window(getattr(deployment, "max_model_len", None))
        if deployment.fine_tuned_model_id is not None:
            windows.setdefault(f"vllm/{deployment.fine_tuned_model_id}", window)
            continue
        if not endpoint:
            continue
        variant = _registered_variant(endpoint, root) if root else None
        if variant is not None:
            variants.setdefault(variant, []).append(window)
        elif not endpoint.startswith("/"):
            windows.setdefault(f"vllm/{endpoint}", window)
    for variant, found in variants.items():
        if len(found) == 1:  # an ambiguous variant is not routed, so it is not listed
            windows.setdefault(f"vllm/{variant}", found[0])
    for model_id in limits:
        if model_id in windows or model_id.split("/", 1)[0] not in LOCAL_PROVIDERS:
            continue
        if model_id.startswith("vllm/") and InferenceResolver.requires_registered_route(
            model_id
        ):
            try:
                routed = InferenceResolver.resolve_vllm_url(
                    db, model_id, owner_user_id=owner_user_id
                )
            except ValueError:
                routed = None
            if not routed:
                continue
        windows[model_id] = None
    entries = []
    for model_id in sorted(windows):
        limit = limits.get(model_id, ModelLimits())
        entries.append(
            CatalogueEntry(
                id=model_id,
                source="local",
                cap=limit.max_completion_tokens or LOCAL_DEFAULT_COMPLETION_CAP,
                context_window=limit.context_window or windows[model_id],
            )
        )
    return entries


def list_models(db, owner_user_id: str) -> list:
    """Every model the owner may use through the route, managed first (INV-INF-08, 13)."""
    return _managed_entries(owner_user_id) + _local_entries(
        db, owner_user_id, load_model_limits()
    )


def find_model(db, owner_user_id: str, model_id: str) -> CatalogueEntry:
    """The listed entry; anything else is `model_not_found`, without saying why."""
    if (
        model_id.startswith(("bedrock/", "projectdavid/"))
        and "managed" in sources()
        and not managed_path_on()
    ):
        raise service_unavailable()
    target_internal = resolve_managed_model_id(model_id)
    for entry in list_models(db, owner_user_id):
        if entry.id == model_id or (
            entry.source == "managed"
            and target_internal is not None
            and entry.internal_id == target_internal
        ):
            return entry
    raise model_not_found()


def check_for_model(request: ChatRequest, entry: CatalogueEntry) -> int:
    """The checks that depend on the model; return the completion budget.

    An effort that is only a hint is dropped from the request, and named, when the model takes
    none."""
    budget = entry.cap if request.budget is None else request.budget
    if budget > entry.cap:
        raise invalid(request.budget_param)
    if request.reasoning_effort is not None and entry.reasoning_effort is None:
        if not request.effort_hint:
            raise unsupported(request.effort_param)
        request.reasoning_effort = None
        request.ignored = tuple(sorted({*request.ignored, request.effort_param}))
    # Anthropic's two highest levels ask for the most there is: the model's `high` where it
    # lists neither.
    if (
        request.effort_hint
        and request.reasoning_effort in ("xhigh", "max")
        and request.reasoning_effort not in entry.efforts()
    ):
        request.reasoning_effort = "high"
    if (
        request.reasoning_effort is not None
        and request.reasoning_effort not in entry.efforts()
    ):
        raise invalid(request.effort_param)
    if request.stop and not entry.stop:
        raise unsupported(request.stop_param)
    if request.image_param is not None and not entry.vision:
        raise unsupported(request.image_param)
    if request.tools and not entry.tools:
        raise unsupported("tools")
    return budget


# --------------------------------------------------------------------------- replies
def usage_body(raw) -> dict:
    """The OpenAI usage object from a provider's usage, checked like the meter checks it."""
    try:
        usage = InferenceUsage.from_provider(raw)
    except ValueError:
        raise ProviderProtocolError from None
    if None in (usage.input_tokens, usage.output_tokens, usage.total_tokens):
        raise ProviderProtocolError
    prompt_details = {"cached_tokens": usage.cached_input_tokens or 0}
    if usage.cache_write_input_tokens is not None:
        # The part that the host wrote to its prompt cache, which costs more than other input.
        prompt_details["cache_write_tokens"] = usage.cache_write_input_tokens
    body = {
        "prompt_tokens": usage.input_tokens,
        "completion_tokens": usage.output_tokens,
        "total_tokens": usage.total_tokens,
        "prompt_tokens_details": prompt_details,
    }
    if usage.reasoning_output_tokens is not None:
        body["completion_tokens_details"] = {
            "reasoning_tokens": usage.reasoning_output_tokens
        }
    return body


_FINISH = frozenset({"stop", "length", "tool_calls", "content_filter"})


class ManagedReply:
    """Read the managed transport's frames strictly into the route's own events.

    Content, reasoning and tool-call deltas pass on as they arrive; the finish reason and the
    usage are held until the transport's terminal marker, which it hands over only after the
    attempt is finalised and settled. Nothing of a provider frame is passed on as it came.
    """

    def __init__(self):
        self.finish_reason = None
        self.usage = None
        self.calls: dict = {}
        self.done = False

    def read(self, frame) -> list:
        if self.done or not isinstance(frame, dict):
            raise ProviderProtocolError
        if frame.get("_projectdavid_sse_done") is True:
            if frame.get("malformed_frame") or self.usage is None:
                # Never a terminal marker without the final usage (INV-INF-09).
                raise ProviderProtocolError
            self.done = True
            finish = self.finish_reason or ("tool_calls" if self.calls else "stop")
            return [("finish", finish), ("usage", self.usage), ("done", None)]
        if frame.get("_projectdavid_sse_malformed") is True or frame.get("error"):
            raise ProviderProtocolError
        choices = frame.get("choices")
        if not isinstance(choices, list):
            raise ProviderProtocolError
        events = []
        if not choices:
            # A usage frame: the transport settles only on a terminal one that it accepts.
            if frame.get("usage") is not None:
                self.usage = usage_body(frame["usage"])
                events.append(("usage_seen", None))
            return events
        if frame.get("usage") is not None:
            try:
                self.usage = usage_body(frame["usage"])
            except ProviderProtocolError:
                pass  # a partial count on a delta frame is not the final usage
        if len(choices) != 1 or not isinstance(choices[0], dict):
            raise ProviderProtocolError
        choice = choices[0]
        delta = choice.get("delta") or {}
        reason = choice.get("finish_reason")
        if (
            not isinstance(delta, dict)
            or self.finish_reason is not None
            or (reason is not None and reason not in _FINISH)
        ):
            raise ProviderProtocolError
        reasoning = delta.get("reasoning_content")
        if reasoning is None:
            reasoning = delta.get("thinking")
        if reasoning is None:
            reasoning = delta.get("reasoning")
        content = delta.get("content")
        calls = delta.get("tool_calls")
        if (
            (reasoning is not None and not isinstance(reasoning, str))
            or (content is not None and not isinstance(content, str))
            or (calls is not None and not isinstance(calls, list))
        ):
            raise ProviderProtocolError
        if reasoning and FORWARD_REASONING:
            events.append(("reasoning", reasoning))
        if content:
            events.append(("content", content))
        for call in calls or ():
            events.append(("tool_call", self._call(call)))
        if reason is not None:
            self.finish_reason = reason
        return events

    def _call(self, call) -> dict:
        if (
            not isinstance(call, dict)
            or type(call.get("index")) is not int  # noqa: E721
            or call["index"] < 0
            or call.get("type", "function") not in ("function", None)
        ):
            raise ProviderProtocolError
        function = call.get("function") or {}
        name = function.get("name") if isinstance(function, dict) else None
        arguments = function.get("arguments") if isinstance(function, dict) else None
        call_id = call.get("id")
        if (
            not isinstance(function, dict)
            or (name is not None and not isinstance(name, str))
            or (arguments is not None and not isinstance(arguments, str))
            or (call_id is not None and (not isinstance(call_id, str) or not call_id))
        ):
            raise ProviderProtocolError
        index = call["index"]
        known = self.calls.get(index)
        if known is None:
            known = self.calls[index] = {
                "id": call_id or f"call_{secrets.token_hex(12)}"
            }
            first = True
        else:
            if call_id is not None and call_id != known["id"]:
                raise ProviderProtocolError
            first = False
        return {
            "index": index,
            "id": known["id"] if first else None,
            "name": name or None,
            "arguments": arguments or "",
        }


async def _local_frames(raw, state: dict):
    """Pass a local worker's frames on; a provider error frame ends the reply, unread."""
    async with aclosing(raw):
        async for frame in raw:
            if isinstance(frame, dict):
                if frame.get("error"):
                    raise ProviderProtocolError
                choices = frame.get("choices")
                if isinstance(choices, list) and choices:
                    choice = choices[0] if isinstance(choices[0], dict) else {}
                    reason = choice.get("finish_reason")
                    if reason == "error":
                        # The worker's error frame carries the server's words; never pass them on.
                        raise ProviderProtocolError
                    if reason:
                        state.setdefault("finish", reason)
                if frame.get("done") and frame.get("done_reason"):
                    state.setdefault("finish", frame["done_reason"])
            yield frame


def _text_call(text: str) -> dict:
    try:
        data = json.loads(text.strip())
    except ValueError:
        raise ProviderProtocolError from None
    if not isinstance(data, dict):
        raise ProviderProtocolError
    return data


def _call_event(index: int, call: dict) -> tuple:
    name = call.get("name")
    arguments = call.get("arguments", {})
    if isinstance(arguments, (dict, list)):
        arguments = json.dumps(arguments)
    if not isinstance(name, str) or not name or not isinstance(arguments, str):
        raise ProviderProtocolError
    return (
        "tool_call",
        {
            "index": index,
            "id": f"call_{secrets.token_hex(12)}",
            "name": name,
            "arguments": arguments,
        },
    )


async def local_reply(raw, request_id: str, model: Optional[str] = None, tools=None):
    """Read a local worker's stream into the route's events, as the Run path reads it."""
    state: dict = {}
    structured = []
    blocks: list = []
    in_block = False
    unread = 0
    async for event in DeltaNormalizer.async_iter_deltas(
        _local_frames(raw, state),
        request_id,
        model=model,
        functions=declared_parameters(tools),
    ):
        kind = event.get("type")
        text = event.get("content")
        if kind == "call_arguments":
            # A text tool call (`<fc>`): its pieces form one block, as the Run path joins them.
            # An empty one says only that more of a call is on its way.
            if text and not in_block:
                blocks.append("")
                in_block = True
            if text:
                blocks[-1] += text
            continue
        in_block = False
        if kind in ("content", "plan", "decision") and isinstance(text, str) and text:
            yield ("content", text)
        elif kind == "reasoning" and isinstance(text, str) and text:
            if FORWARD_REASONING:
                yield ("reasoning", text)
        elif kind == "tool_call":
            if not isinstance(text, dict):
                raise ProviderProtocolError
            structured.append(text)
        elif kind == "error":
            raise ProviderProtocolError
        elif kind == "provider_finish":
            unread = event.get("unread") or 0
    if unread > (0 if structured else len(blocks)):
        # The text held a call that nobody can read. The client must not take the rest for all.
        raise ProviderProtocolError
    calls = structured or [_text_call(block) for block in blocks]
    for index, call in enumerate(calls):
        yield _call_event(index, call)
    if calls:
        finish = "tool_calls"
    else:
        finish = "length" if state.get("finish") == "length" else "stop"
    yield ("finish", finish)
    yield ("done", None)


# --------------------------------------------------------------------------- the calls
@dataclass
class Observation:
    """What the request's log line may say: never a text of the request or the reply."""

    attempt_id: Optional[str] = None
    usage: Optional[dict] = None

    def sink(self, identity, meter):
        self.attempt_id = meter.attempt_id
        _emit_observation(identity, meter)


def _local_worker(model: str):
    """The worker that the Run path uses for the model, from the operator's configuration."""
    from src.api.entities_api.dependencies import get_redis_sync
    from src.api.entities_api.orchestration.engine.inference_arbiter import (
        InferenceArbiter,
    )
    from src.api.entities_api.orchestration.engine.inference_provider_selector import (
        InferenceProviderSelector,
    )

    selector = InferenceProviderSelector(InferenceArbiter(redis=get_redis_sync()))
    return selector.select_provider_worker(model)


def _managed_payload(request: ChatRequest, name: str, spec, budget: int) -> dict:
    messages = request.messages if spec.vision else request.text_messages()
    payload = {
        "messages": messages,
        "model": name,
        "max_completion_tokens": budget,
        "stream_options": {"include_usage": True},
    }
    if request.tools:
        payload["tools"] = request.tools
        if request.tool_choice is not None:
            payload["tool_choice"] = request.tool_choice
    effort = request.reasoning_effort or spec.reasoning_effort
    if effort is not None:
        payload["reasoning_effort"] = effort
    if request.stop:
        payload["stop"] = list(request.stop)
    return payload


async def managed_events(entry, request, budget, owner_user_id, observation):
    """One accounted attempt of the owner through the managed transport (INV-INF-09)."""
    internal_id = entry.internal_id or entry.id
    name = internal_id.removeprefix("bedrock/")
    spec = MODELS[name]
    try:
        config = (
            BedrockRuntimeConfig.load_for_model(name)
            if spec.runtime_region is not None
            else BedrockRuntimeConfig.load()
        )
        ManagedBillingBridge.load()
    except RuntimeError:
        raise service_unavailable() from None
    client = get_cached_client(config.api_key, config.base_url, enable_logging=False)
    reply = ManagedReply()
    identity = InferenceIdentity(
        owner_user_id=owner_user_id, requested_model=internal_id
    )
    try:
        async with inference_accounting_scope(identity, sink=observation.sink):
            raw = client.stream_chat_completion(
                **_managed_payload(request, name, spec, budget)
            )
            if spec.family == "gpt_oss":
                raw = normalize_reasoning(raw)
            async with aclosing(raw):
                async for frame in raw:
                    for event in reply.read(frame):
                        if event[0] == "usage":
                            observation.usage = event[1]
                        yield event
                    if reply.done:
                        break
    except InsufficientManagedCredit:
        raise insufficient_quota() from None
    except ManagedContextLengthExceeded:
        raise context_length_exceeded(request.input_param) from None
    except ManagedVisionTooLong:
        raise context_length_exceeded(
            request.input_param, f"This model is sent {LIMIT}."
        ) from None
    except ManagedVisionRefused as exc:
        # An image that Core itself keeps from the model, in Core's own words.
        raise invalid(
            request.image_param or request.input_param, f"{exc.public_message}."
        ) from None
    except ManagedRequestRejected:
        raise provider_rejected() from None
    except CompatError:
        raise
    except Exception:
        raise upstream_error() from None
    if not reply.done:
        raise upstream_error()


async def local_events(entry, request, budget, owner_user_id, request_id, db_factory):
    """A call to the deployment's own inference, never the managed transport (INV-INF-13)."""
    worker, provider_model = _local_worker(entry.id)
    messages = request.text_messages()
    tools = request.tools or None
    identity = InferenceIdentity(owner_user_id=owner_user_id, requested_model=entry.id)
    try:
        # Accounted as the Run path accounts a local call: the scope is opened for the owner,
        # and local providers are outside the accounting rollout, so it records nothing.
        async with inference_accounting_scope(identity):
            if hasattr(worker, "_stream_vllm_raw"):
                with db_factory() as db:
                    route = InferenceResolver.resolve_vllm_route(
                        db, entry.id, owner_user_id=owner_user_id
                    )
                target = route.get("url") if route else None
                if not target and InferenceResolver.requires_registered_route(entry.id):
                    raise model_not_found()
                raw = worker._stream_vllm_raw(
                    messages=messages,
                    model=provider_model,
                    max_tokens=budget,
                    think=False,
                    tools=tools,
                    base_url=target or worker.base_url,
                )
            elif hasattr(worker, "_stream_ollama_raw"):
                raw = worker._stream_ollama_raw(
                    messages,
                    provider_model,
                    max_tokens=budget,
                    think=False,
                    tools=tools,
                )
            else:
                raise model_not_found()
            async for event in local_reply(raw, request_id, entry.id, tools):
                yield event
    except CompatError:
        raise
    except OllamaHistoryError:
        # Ollama's chat API takes a call's arguments only as a JSON object, and refuses the
        # request before the model runs; so does Ollama's own OpenAI-compatible endpoint.
        raise invalid(request.input_param) from None
    except Exception:
        raise upstream_error() from None


# --------------------------------------------------------------------------- the producer
_END = object()
_RUNNING: set = set()


class CompletionProducer:
    """Run one completion in its own task and hand its events over through a queue.

    The task owns the accounting scope from start to end, so a client that goes away does not
    tear it down half way. A managed call is never cut short when the caller leaves: it runs
    to its end and settles (chat-completions.md, section 4, decided on 2026-12-18), and its
    task keeps the owner's slot until then, so a call nobody reads still counts against the
    owner's limit. A local call holds no credit and is cancelled. The slot is released when the
    task ends.
    """

    def __init__(self, source, *, on_end, managed=False):
        self._queue: asyncio.Queue = asyncio.Queue()
        self.final_usage = False
        self._on_end = on_end
        self._released = False
        self._managed = managed
        self._abandoned = False
        self._task = asyncio.get_running_loop().create_task(self._run(source))
        _RUNNING.add(self._task)
        self._task.add_done_callback(_RUNNING.discard)

    async def _release(self):
        # The slot is given back before the caller hears that the completion ended.
        if not self._released:
            self._released = True
            await self._on_end()

    async def _run(self, source):
        try:
            async with aclosing(source):
                async for event in source:
                    if event[0] == "usage_seen":
                        self.final_usage = True
                        continue
                    if event[0] == "done":
                        await self._release()
                    if not self._abandoned:
                        self._queue.put_nowait(event)
        except CompatError as exc:
            await self._release()
            self._queue.put_nowait(exc)
        except Exception:
            LOG.error("OPENAI_COMPAT completion failed")
            await self._release()
            self._queue.put_nowait(upstream_error())
        finally:
            self._queue.put_nowait(_END)
            await self._release()

    async def next(self, timeout: Optional[float] = None):
        """The next event, a CompatError, or None at the end; TimeoutError when none is due."""
        if timeout is None:
            item = await self._queue.get()
        else:
            item = await asyncio.wait_for(self._queue.get(), timeout)
        return None if item is _END else item

    def abandon(self) -> None:
        """The caller went away: keep no more events; cancel only a local call."""
        self._abandoned = True
        if not self._task.done() and not self._managed:
            self._task.cancel()

    async def wait(self) -> None:
        await asyncio.gather(self._task, return_exceptions=True)
