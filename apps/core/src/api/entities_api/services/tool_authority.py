"""Which tools an Assistant has authorised: the decision a model cannot make.

A model asks for a tool by name. The name is a request and never a grant: whether the call may
run is decided here, from the Assistant's own configuration (which only its owner writes),
before any handler runs. Every name that the dispatcher routes to a platform handler goes
through this one decision, so a handler cannot be added to the dispatcher and forgotten by the
gate. Nothing in this module reads the model's output, the arguments of a call or the metadata
of a Run (constitution XI).

An Assistant authorises a routed tool in one of two ways:

* it declares a platform tool type (``{"type": "web_search"}``), which authorises every function
  that type provides (``PLATFORM_TOOL_MAP``);
* it declares a function definition with exactly the name of an orchestration tool (the
  scratchpad and the delegation tools): the platform's own ephemeral assistants and the
  Network Engineer registries declare them that way.

A function definition never authorises a sandboxed or outbound tool (``code_interpreter``,
``computer``, ``file_search`` and the web tools): those need their platform type. The coding
tool's functions (``terminal`` and ``file_editor``) are routed and gated like the others, but
what authorises them is the Run's own snapshot, not the Assistant (spec 016, INV-COD-01).

The orchestration names are the platform's: a tenant that creates or changes an Assistant through
the API may not use one as the name of its own function, because the platform's handler would run
in place of the tenant's client (``reject_reserved_function_names``). The platform's own ephemeral
assistants are built inside Core and do not pass that check.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional

from fastapi import HTTPException

from src.api.entities_api.constants.tools import PLATFORM_TOOL_MAP

SCRATCHPAD_TOOL_NAMES: frozenset[str] = frozenset(
    {"read_scratchpad", "update_scratchpad", "append_scratchpad"}
)
DELEGATION_TOOL_NAMES: frozenset[str] = frozenset(
    {"delegate_research_task", "delegate_engineer_task"}
)

# Orchestration tools an Assistant may declare as a plain function definition.
FUNCTION_DECLARABLE_TOOL_NAMES: frozenset[str] = (
    SCRATCHPAD_TOOL_NAMES | DELEGATION_TOOL_NAMES
)

# The coding tool's two functions (spec 016). No declaration of an Assistant authorises them,
# neither a type nor a function definition: only the snapshot of an Agent Mode Run that declares
# the coding tool does (INV-COD-01), and the dispatcher reads that from the Run itself.
CODING_TOOL_NAMES: frozenset[str] = frozenset({"terminal", "file_editor"})


def _function_names(definition: Any) -> frozenset[str]:
    definitions = definition if isinstance(definition, (list, tuple)) else [definition]
    names: set[str] = set()
    for item in definitions:
        try:
            names.add(item["function"]["name"])
        except (KeyError, TypeError):
            continue
    return frozenset(names)


# Platform tool type -> the function names that type provides.
PLATFORM_TYPE_TOOL_NAMES: Mapping[str, frozenset[str]] = {
    tool_type: _function_names(definition)
    for tool_type, definition in PLATFORM_TOOL_MAP.items()
}

# Every name the dispatcher routes to a platform handler. The dispatcher, the MCP alias
# collision check and the tests all read this one set.
ROUTED_TOOL_NAMES: frozenset[str] = (
    frozenset().union(*PLATFORM_TYPE_TOOL_NAMES.values())
    | DELEGATION_TOOL_NAMES
    | CODING_TOOL_NAMES
)

# The names the dispatcher routes to a platform handler only on a condition of the Run (spec 015
# FR-025), each with its condition, which the dispatcher reads from here. For any other Run the
# name is not the platform's: a function of the Assistant that has it is the client's. A condition
# takes the coding tool's declaration as the engine read it from the Run (or None) and the
# platform names that the Run may call. The module imports nothing that runs (INV-AUT-10), so
# the names and the explorers' field are written out; the proofs hold them to the coding tool's.
CONDITIONAL_TOOL_NAMES: Mapping[
    str, Callable[[Optional[Mapping[str, Any]], frozenset[str]], bool]
] = {
    # the coding tool serves it, and the Assistant has no function of the name (INV-COD-52, 53)
    "invoke_skill": lambda coding, allowed: "invoke_skill" in allowed,
    "task_tracker": lambda coding, allowed: "task_tracker" in allowed,
    # the Run's own snapshot declares explorers (spec 016 T081)
    "explore": lambda coding, allowed: bool(coding) and coding.get("explore") is True,
    # the Run's memory may be written, and the Assistant has no function of the name
    # (spec 020, INV-MEM-01); the dispatcher reads that into what the Run may call
    "save_memory": lambda coding, allowed: "save_memory" in allowed,
    "delete_memory": lambda coding, allowed: "delete_memory" in allowed,
}


def routed_on_condition(
    name: str, coding: Optional[Mapping[str, Any]], allowed: frozenset[str]
) -> bool:
    """Whether this Run routes the conditional name ``name`` to the platform's handler."""
    condition = CONDITIONAL_TOOL_NAMES.get(name)
    return condition is not None and condition(coding, allowed)


def authorised_tool_names(tools: Any) -> frozenset[str]:
    """The routed tool names that this ``tools`` array of an Assistant authorises."""
    allowed: set[str] = set()
    for tool in tools if isinstance(tools, (list, tuple)) else ():
        if not isinstance(tool, dict):
            continue
        kind = tool.get("type")
        if isinstance(kind, str) and kind in PLATFORM_TYPE_TOOL_NAMES:
            allowed |= PLATFORM_TYPE_TOOL_NAMES[kind]
        elif kind == "function":
            function = tool.get("function")
            name = function.get("name") if isinstance(function, dict) else None
            if isinstance(name, str) and name in FUNCTION_DECLARABLE_TOOL_NAMES:
                allowed.add(name)
    return frozenset(allowed)


def switched_on_tool_names(config: Any) -> frozenset[str]:
    """The routed names that a switch of the Assistant authorises, beside its ``tools`` array.

    The web access switch offers the web tools to the model (the context builders add them), so it
    authorises them too (INV-AUT-23), except for the roles that are never offered them: a research
    supervisor, a senior engineer and a junior engineer. ``config`` is the Assistant's own
    configuration, which only its owner writes.
    """
    if not isinstance(config, Mapping) or not config.get("web_access"):
        return frozenset()
    if config.get("deep_research") or config.get("is_engineer"):
        return frozenset()
    meta = config.get("meta_data")
    meta = meta if isinstance(meta, Mapping) else {}
    junior = meta.get("junior_engineer", meta.get("junior_engineer_calling", False))
    if str(junior).lower() == "true":
        return frozenset()
    return PLATFORM_TYPE_TOOL_NAMES["web_search"]


def reject_reserved_function_names(tools: Any) -> None:
    """Refuse a tenant's function definition that takes the name of an orchestration tool.

    Called where a tenant creates or changes an Assistant through the API. A function with one of
    these names would be authorised by ``authorised_tool_names`` and run by the platform's handler
    instead of being handed to the tenant's client.
    """
    for tool in tools if isinstance(tools, (list, tuple)) else ():
        if not isinstance(tool, dict) or tool.get("type") != "function":
            continue
        function = tool.get("function")
        name = function.get("name") if isinstance(function, dict) else None
        if isinstance(name, str) and name in FUNCTION_DECLARABLE_TOOL_NAMES:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"The function name '{name}' is reserved for internal platform use. "
                    "Please choose a different name for your custom tool."
                ),
            )
