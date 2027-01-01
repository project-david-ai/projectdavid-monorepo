# src/api/entities_api/services/tool_arguments.py
"""The arguments of a tool call, held against the parameters that the tool declares.

A model writes them, so they are a request like the tool's name (services/tool_authority.py).
Before a platform handler runs a call, or the client is asked to, the arguments are an object,
every required parameter is given and each value has a type that the declaration allows. A call
that fails is neither run nor handed to the client: the model is told what is wrong and its next
turn may call again (INV-AUT-24).

The check is of the top level only, and is narrow on purpose. It changes no value. It reads
``type`` alone, so a parameter that a schema describes by other means (``$ref``, ``anyOf``) is
not checked, and ``enum``, ranges, ``additionalProperties`` and nested shapes stay the tool's own
to hold. What a tool of the client takes as a string, a number or a boolean is read as a client
would read it (a number for a string, ``"5"`` for an integer); the platform's handlers use a
string as a string, so they get nothing else. The text of a refusal names only parameters that the
declaration names, never a value that the model wrote.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Mapping, Optional

from src.api.entities_api.constants.tools import PLATFORM_TOOL_MAP

# At most this many faults are named in one refusal; the model needs no more to correct a call.
MAX_NAMED_FAULTS = 5

_INTEGER = re.compile(r"[+-]?\d+")

_WORDS = {
    "string": "a string",
    "integer": "an integer",
    "number": "a number",
    "boolean": "true or false",
    "array": "an array",
    "object": "an object",
    "null": "null",
}


def _platform_definitions() -> dict[str, Mapping[str, Any]]:
    found: dict[str, Mapping[str, Any]] = {}
    for definition in PLATFORM_TOOL_MAP.values():
        items = definition if isinstance(definition, (list, tuple)) else [definition]
        for item in items:
            function = item.get("function") or {}
            if function.get("name"):
                found[function["name"]] = function.get("parameters") or {}
    return found


# Function name -> parameters of every tool that a platform type provides.
PLATFORM_PARAMETERS: Mapping[str, Mapping[str, Any]] = _platform_definitions()


def declared_parameters(tools: Any) -> dict[str, Mapping[str, Any]]:
    """Function name -> ``parameters`` of each function that this ``tools`` array declares.

    Only the Assistant's own definitions: they are what the model was shown.
    """
    declared: dict[str, Mapping[str, Any]] = {}
    for tool in tools if isinstance(tools, (list, tuple)) else ():
        if not isinstance(tool, dict) or tool.get("type") != "function":
            continue
        function = tool.get("function")
        if not isinstance(function, dict) or not isinstance(function.get("name"), str):
            continue
        parameters = function.get("parameters")
        declared[function["name"]] = (
            parameters if isinstance(parameters, Mapping) else {}
        )
    return declared


def shown_functions(system_message: Any) -> dict[str, Mapping[str, Any]]:
    """Function name -> ``parameters`` of each function that a system message lists.

    The builders end a message with ``tools:`` and a JSON list on one line. A message without that
    list shows the model no function.
    """
    _, found, listed = str(system_message or "").rpartition("tools:\n")
    try:
        return declared_parameters(
            json.loads(listed.partition("\n")[0]) if found else []
        )
    except ValueError:
        return {}


def _types(schema: Any) -> tuple[str, ...]:
    if not isinstance(schema, Mapping):
        return ()
    kind = schema.get("type")
    if isinstance(kind, str):
        kinds = (kind,)
    elif isinstance(kind, (list, tuple)):
        kinds = tuple(item for item in kind if isinstance(item, str))
    else:
        return ()
    if schema.get("nullable") is True:
        kinds += ("null",)
    return kinds


def _fits(value: Any, kind: str, exact_strings: bool) -> bool:
    if kind == "null":
        return value is None
    if value is None:
        return False
    if kind == "string":
        return isinstance(value, str) or (
            not exact_strings and isinstance(value, (int, float, bool))
        )
    if kind in ("integer", "number"):
        if isinstance(value, bool):
            return False
        if isinstance(value, str):
            text = value.strip()
            if kind == "integer":
                return bool(_INTEGER.fullmatch(text))
            try:
                return math.isfinite(float(text))
            except ValueError:
                return False
        if not isinstance(value, (int, float)):
            return False
        return kind == "number" or isinstance(value, int) or value.is_integer()
    if kind == "boolean":
        return isinstance(value, bool) or (
            isinstance(value, str) and value.strip().lower() in ("true", "false")
        )
    if kind == "array":
        return isinstance(value, (list, tuple))
    if kind == "object":
        return isinstance(value, Mapping)
    return True  # a type that is not JSON Schema's is nothing to hold a value against


def _any_fits(value: Any, kinds: tuple[str, ...], exact_strings: bool) -> bool:
    return any(_fits(value, kind, exact_strings) for kind in kinds)


def _words(kinds: tuple[str, ...]) -> str:
    return " or ".join(_WORDS.get(kind, kind) for kind in kinds)


def _faults(
    arguments: Mapping[str, Any], parameters: Any, exact_strings: bool
) -> list[str]:
    schema = parameters if isinstance(parameters, Mapping) else {}
    properties = schema.get("properties")
    properties = properties if isinstance(properties, Mapping) else {}
    required = schema.get("required")
    required = required if isinstance(required, (list, tuple)) else ()

    faults: list[str] = []
    for key in required:
        if not isinstance(key, str):
            continue
        if key not in arguments:
            faults.append(f"'{key}' is required")
        elif arguments[key] is None and "null" not in _types(properties.get(key)):
            faults.append(f"'{key}' must not be null")

    for key, declaration in properties.items():
        value = arguments.get(key)
        kinds = _types(declaration)
        # A null that is not required says nothing: models send it for what they leave out.
        if value is None or not kinds:
            continue
        if not _any_fits(value, kinds, exact_strings):
            faults.append(f"'{key}' must be {_words(kinds)}")
            continue
        item_kinds = _types(declaration.get("items"))
        if (
            item_kinds
            and isinstance(value, (list, tuple))
            and not all(_any_fits(item, item_kinds, exact_strings) for item in value)
        ):
            faults.append(f"every item of '{key}' must be {_words(item_kinds)}")
    return faults


def argument_error(
    name: str, arguments: Any, parameters: Any, *, exact_strings: bool
) -> Optional[str]:
    """Why this call cannot run as written (the text is for the model), or None."""
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, Mapping):
        faults = ["the arguments must be a JSON object"]
    else:
        faults = _faults(arguments, parameters, exact_strings)
    if not faults:
        return None
    return (
        f"Error: invalid arguments for '{name}': {'; '.join(faults[:MAX_NAMED_FAULTS])}. "
        "Nothing ran. Correct the arguments and call the tool again."
    )
