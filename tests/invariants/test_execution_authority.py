"""Execution authority context (spec 015): who decides what an agent execution may do.

The platform lets a model ask for tools, a client write into a Run, and an Assistant point at
other resources. None of those is an authority. These proofs drive the real dispatcher, the real
Run and Assistant services, the real signers and the real route table, and they read the
production source where the rule is "this code does not exist" (a fallback secret, an endpoint
read from a Run).

The decision itself lives in ``services/tool_authority.py`` and ``services/run_metadata_policy.py``;
nothing here depends on the agent harness (spec 014), which consumes them.
"""

from __future__ import annotations

import ast
import asyncio
import functools
import inspect
import json
import os
import re
import secrets
import time
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
from fastapi.routing import APIRoute
from projectdavid_common import ValidationInterface
from projectdavid_orm import Message, Run, VectorStore
from projectdavid_orm.enums import StatusEnum

from invariant_support import answer, app_routes, http_status, principal

validator = ValidationInterface()

CANARY = "UNIQUE-LEAK-TEXT-7731"

# What each routed tool name is dispatched to (the method of the real dispatcher's mixins).
HANDLERS = {
    "code_interpreter": "handle_code_interpreter_action",
    "computer": "handle_shell_action",
    "file_search": "handle_file_search",
    "read_web_page": "handle_read_web_page",
    "scroll_web_page": "handle_scroll_web_page",
    "search_web_page": "handle_search_web_page",
    "perform_web_search": "handle_perform_web_search",
    "delegate_research_task": "handle_delegate_research_task",
    "delegate_engineer_task": "handle_delegate_engineer_task",
    "read_scratchpad": "handle_read_scratchpad",
    "update_scratchpad": "handle_update_scratchpad",
    "append_scratchpad": "handle_append_scratchpad",
    "terminal": "handle_terminal",
    "file_editor": "handle_file_editor",
}
# The names that are dispatched to the platform only on a condition of the Run.
CONDITIONAL_HANDLERS = {
    "invoke_skill": "handle_invoke_skill",
    "task_tracker": "handle_task_tracker",
    "explore": "handle_explore",
    "save_memory": "handle_memory_call",
    "delete_memory": "handle_memory_call",
}


# What each platform tool type provides, and the orchestration tools a function may declare: written
# out here, so that the proofs do not read their expectations from the code they judge.
PROVIDED_BY_TYPE = {
    "code_interpreter": {"code_interpreter"},
    "computer": {"computer"},
    "file_search": {"file_search"},
    "web_search": {
        "read_web_page",
        "scroll_web_page",
        "search_web_page",
        "perform_web_search",
    },
    "scratchpad": {"read_scratchpad", "update_scratchpad", "append_scratchpad"},
}
ORCHESTRATION_BY_FUNCTION = {
    "scratchpad": {"read_scratchpad", "update_scratchpad", "append_scratchpad"},
    "delegation": {"delegate_research_task", "delegate_engineer_task"},
}
# The coding tool's two functions: no Assistant declaration authorises them, only the coding
# declaration of the Run's own snapshot (spec 016, INV-COD-01; tests in test_coding_agent.py).
CODING = {"terminal", "file_editor"}


# Arguments that each platform tool's parameters accept: these proofs are about who may call,
# and the dispatcher refuses a call whose arguments do not fit (INV-AUT-24).
ARGUMENTS = {
    "code_interpreter": {"code": "print(1)"},
    "computer": {"commands": ["ls"]},
    "file_search": {"query_text": "q"},
    "perform_web_search": {"query": "q"},
    "read_web_page": {"url": "https://example.com/"},
    "scroll_web_page": {"url": "https://example.com/", "page": 0},
    "search_web_page": {"url": "https://example.com/", "query": "q"},
    "update_scratchpad": {"content": "c"},
    "append_scratchpad": {"note": "n"},
    "save_memory": {"content": "c"},
    "delete_memory": {"memory_id": "mem_x"},
}


# --- the real dispatcher ---------------------------------------------------------------------


class _Config:
    """The Assistant cache the dispatcher reads its declaration from."""

    def __init__(self, config, *, fails=False):
        self.config, self.fails = config, fails

    async def retrieve(self, assistant_id):
        if self.fails:
            raise RuntimeError(f"cache unavailable {CANARY}")
        return self.config


def _engine_class(seen):
    from src.api.entities_api.orchestration.engine.orchestrator_core import (
        OrchestratorCore,
    )
    from src.api.entities_api.orchestration.mixins.native_exec_mixin import (
        NativeExecMixin,
    )

    def recorder(name):
        async def handler(self, *args, **kwargs):
            seen.append(name)
            return
            yield

        return handler

    async def consumer(self, *args, **kwargs):
        seen.append("CONSUMER:" + kwargs["content"]["name"])
        return
        yield

    class Engine(NativeExecMixin, OrchestratorCore):
        assistant_id = None
        _batfish_owner_user_id = None

        async def stream(self, *args, **kwargs):
            return
            yield

        def _get_client_instance(self, api_key):
            return object()

        def _execute_stream_request(self, client, payload):
            return iter(())

        def _get_mcp_tool_executor(self, tool_name):
            return None

    attrs = {
        method: recorder(name)
        for name, method in {**HANDLERS, **CONDITIONAL_HANDLERS}.items()
    }
    attrs["_handover_to_consumer"] = consumer

    async def memory(self, name, **kwargs):  # one method serves both names
        seen.append(name)
        return
        yield

    attrs["handle_memory_call"] = memory
    return type("DispatchEngine", (Engine,), attrs)


def _dispatch(
    db,
    make,
    tools,
    names,
    *,
    fails=False,
    coding=None,
    config=None,
    arguments=None,
    memory=None,
):
    """Hand ``names`` to the real dispatcher as one batch of the model's calls.

    Returns (names of the handlers that ran, the refusals the model was told).
    """
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant)
    seen: list = []
    config = {"tools": tools, **(config or {})}
    engine = _engine_class(seen)(
        assistant_id=assistant.id,
        thread_id=thread.id,
        assistant_cache_service=_Config(config, fails=fails),
        assistant_config=config,
    )
    engine.assistant_id = assistant.id
    engine._coding = coding
    engine._memory = memory
    engine._batfish_owner_user_id = owner.id
    engine._run_user_id = owner.id
    engine.get_assistant_cache = lambda: _Config(config, fails=fails)
    if arguments is None:
        arguments = [ARGUMENTS.get(name, {}) for name in names]
    engine.set_function_call_state(
        [
            {"id": f"call_{i}", "name": name, "arguments": value}
            for i, (name, value) in enumerate(zip(names, arguments))
        ]
    )

    async def go():
        async for _ in engine.process_tool_calls(thread.id, run.id, assistant.id, None):
            pass

    asyncio.run(go())
    db.expire_all()
    refusals = [
        message.content
        for message in db.query(Message)
        .filter(Message.thread_id == thread.id, Message.role == "tool")
        .all()
    ]
    return seen, refusals


def _memory_of(*, writable):
    """The memory of a Run as the engine holds it (spec 020)."""
    from src.api.entities_api.services.agent_memory import RunMemory

    return RunMemory(
        user_id="u", run_id="r", thread_id="t", assistant_id="a", writable=writable
    )


def _routed():
    from src.api.entities_api.services.tool_authority import ROUTED_TOOL_NAMES

    return ROUTED_TOOL_NAMES


@pytest.mark.invariant("INV-AUT-01")
def test_a_model_cannot_run_a_platform_tool_its_assistant_did_not_declare(db, make):
    names = sorted(_routed())
    declares_something_else = [
        {"type": "function", "function": {"name": "my_function"}}
    ]

    for tools in ([], declares_something_else):
        ran, refusals = _dispatch(db, make, tools, names)
        assert ran == [], tools
        # the model is told, call by call, and is told to stop asking
        assert len(refusals) == len(names)
        assert all("not available to this assistant" in text for text in refusals)

    # an Assistant whose declaration cannot be read authorises nothing at all (fail closed)
    ran, refusals = _dispatch(db, make, [{"type": "scratchpad"}], names, fails=True)
    assert ran == [] and len(refusals) == len(names)
    assert not any(CANARY in text for text in refusals)

    # a name that is not routed to a platform handler is not decided here: it goes on to the
    # consumer gate, which authorises declared functions only (INV-AUT-09)
    ran, _ = _dispatch(db, make, [], ["some_unknown_tool"])
    assert ran == ["CONSUMER:some_unknown_tool"]


@pytest.mark.invariant("INV-AUT-01")
def test_a_declared_tool_type_authorises_exactly_the_functions_it_provides(db, make):
    names = sorted(_routed())
    assert set(names) == set(HANDLERS)

    for tool_type, provided in PROVIDED_BY_TYPE.items():
        ran, refusals = _dispatch(db, make, [{"type": tool_type}], names)
        assert sorted(ran) == sorted(provided), tool_type
        assert len(refusals) == len(names) - len(provided), tool_type

    # all five types together authorise every name that a platform type provides, and still not
    # the delegation tools, which no platform type provides, nor the coding tool's functions,
    # which only a Run's coding declaration authorises
    every_type = [{"type": tool_type} for tool_type in PROVIDED_BY_TYPE]
    ran, _ = _dispatch(db, make, every_type, names)
    assert sorted(ran) == sorted(
        set(names) - ORCHESTRATION_BY_FUNCTION["delegation"] - CODING
    )


@pytest.mark.invariant("INV-AUT-01")
def test_a_function_declaration_authorises_only_the_orchestration_tools(db, make):
    names = sorted(_routed())
    as_functions = [{"type": "function", "function": {"name": name}} for name in names]
    ran, refusals = _dispatch(db, make, as_functions, names)

    # the scratchpad and the delegation tools: the platform's own ephemeral assistants declare
    # them as plain function definitions
    orchestration = (
        ORCHESTRATION_BY_FUNCTION["scratchpad"]
        | ORCHESTRATION_BY_FUNCTION["delegation"]
    )
    assert sorted(ran) == sorted(orchestration)
    # a function that merely carries the name of a sandboxed or outbound tool authorises nothing
    assert len(refusals) == len(names) - len(ran)
    assert set(names) - set(ran) == {
        "code_interpreter",
        "computer",
        "file_search",
        "read_web_page",
        "scroll_web_page",
        "search_web_page",
        "perform_web_search",
        "terminal",
        "file_editor",
    }


@pytest.mark.invariant("INV-AUT-01")
def test_only_the_assistants_own_declaration_is_read_to_decide(db, make):
    # The decision is a function of the declared tools and of nothing else: not of the
    # arguments of the call, of the model's wording or of the Run's metadata.
    from src.api.entities_api.services.tool_authority import authorised_tool_names

    declared = [{"type": "scratchpad"}]
    assert authorised_tool_names(declared) == authorised_tool_names(list(declared))
    assert authorised_tool_names(None) == frozenset()
    assert authorised_tool_names("code_interpreter") == frozenset()
    assert authorised_tool_names([{"type": "code_interpreter"}, "x", None, 3]) == {
        "code_interpreter"
    }
    # malformed declarations authorise nothing and raise nothing
    malformed = [
        {"type": ["code_interpreter"]},
        {"type": "function", "function": "code_interpreter"},
        {"type": "function", "function": {"name": ["read_scratchpad"]}},
        {"function": {"name": "read_scratchpad"}},
    ]
    assert authorised_tool_names(malformed) == frozenset()

    # the arguments name the tool they want; they do not widen the declaration
    ran, _ = _dispatch(db, make, [], ["code_interpreter"])
    assert ran == []


@pytest.mark.invariant("INV-AUT-01")
def test_the_platforms_own_ephemeral_assistants_keep_the_tools_they_were_built_to_use():
    # The gate must not lock the platform's own roles out of their tools (deep research runs on
    # them). The real AssistantManager builds each role, a stand-in keeps what it was asked to
    # create, and what the role declares goes through the real decision. The expectations are
    # written out here, so that the proof does not read them from the code it judges.
    from src.api.entities_api.services.tool_authority import authorised_tool_names
    from src.api.entities_api.utilities.assistant_manager import AssistantManager

    declared = []

    class _Store:
        async def create_assistant(self, **kwargs):
            declared.append(kwargs["tools"])
            return SimpleNamespace(id="asst_ephemeral")

    manager = AssistantManager()
    manager._native_exec_svc = _Store()

    scratchpad = PROVIDED_BY_TYPE["scratchpad"]
    roles = (
        (
            "research supervisor",
            manager.create_ephemeral_research_supervisor,
            scratchpad | {"delegate_research_task"},
        ),
        (
            "research worker",
            manager.create_ephemeral_worker_assistant,
            scratchpad | PROVIDED_BY_TYPE["web_search"],
        ),
        ("primary assistant", manager.create_primary_assistant, scratchpad),
    )

    async def build():
        for _, create, _ in roles:
            await create("user_1")

    asyncio.run(build())

    assert len(declared) == len(roles)
    for (role, _, expected), tools in zip(roles, declared):
        assert authorised_tool_names(tools) == expected, role


# --- INV-AUT-02: one registry of routed names ------------------------------------------------


def _names_of(node, namespace):
    """The tool names that one side of a comparison stands for."""
    if isinstance(node, ast.Constant):
        value = node.value
    elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return set().union(set(), *(_names_of(item, namespace) for item in node.elts))
    elif isinstance(node, ast.Name) and node.id != "name":
        value = namespace.get(node.id)
    elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        value = getattr(namespace.get(node.value.id), node.attr, None)
    else:
        return set()
    if isinstance(value, str):
        return {value}
    if isinstance(value, (set, frozenset, tuple, list, dict)):
        return {item for item in value if isinstance(item, str)}
    return set()


def _compared_names(tree, namespace):
    """The tool names that ``name`` is compared with anywhere under ``tree``, whatever the form:
    either side, ``==`` or ``in``, a ``match``, a literal, a constant of a module or a collection
    of them. A local of the dispatcher (what a Run may call) names no tool."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            sides = [node.left, *node.comparators]
            if any(isinstance(s, ast.Name) and s.id == "name" for s in sides):
                for side in sides:
                    found |= _names_of(side, namespace)
        elif isinstance(node, ast.Match) and getattr(node.subject, "id", "") == "name":
            for case in node.cases:
                for pattern in ast.walk(case.pattern):
                    if isinstance(pattern, ast.MatchValue):
                        found |= _names_of(pattern.value, namespace)
    return found


def _dispatch_branches(tree):
    """The conditions of the dispatcher's branches: the if/elif chain whose last ``else`` hands
    the call to the client."""
    dispatcher = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "process_tool_calls"
    )
    for head in ast.walk(dispatcher):
        if not isinstance(head, ast.If):
            continue
        tests, link = [head.test], head
        while len(link.orelse) == 1 and isinstance(link.orelse[0], ast.If):
            link = link.orelse[0]
            tests.append(link.test)
        if any(
            isinstance(node, ast.Attribute) and node.attr == "_handover_to_consumer"
            for statement in link.orelse
            for node in ast.walk(statement)
        ):
            return tests
    raise AssertionError("the proof cannot find the dispatcher's branches")


def _dispatcher(code_root):
    """(the names the dispatcher compares ``name`` with, the conditions of its branches, the
    module's namespace)."""
    from src.api.entities_api.orchestration.mixins import tool_routing_mixin

    path = (
        code_root
        / "apps/core/src/api/entities_api/orchestration/mixins/tool_routing_mixin.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))
    namespace = vars(tool_routing_mixin)
    return _compared_names(tree, namespace), _dispatch_branches(tree), namespace


@pytest.mark.invariant("INV-AUT-02")
def test_the_dispatcher_the_gate_and_the_tool_lists_agree_on_one_set_of_names(
    code_root,
):
    from src.api.entities_api.clients import gpt_oss_wire
    from src.api.entities_api.constants import platform as platform_constants
    from src.api.entities_api.constants.tools import PLATFORM_TOOL_MAP
    from src.api.entities_api.orchestration.mixins.consumer_tool_handlers_mixin import (
        ConsumerToolHandlersMixin,
    )
    from src.api.entities_api.orchestration.mixins.tool_routing_mixin import (
        ToolRoutingMixin,
    )
    from src.api.entities_api.services.tool_authority import (
        CONDITIONAL_TOOL_NAMES,
        FUNCTION_DECLARABLE_TOOL_NAMES,
        PLATFORM_TYPE_TOOL_NAMES,
        ROUTED_TOOL_NAMES,
    )

    # every branch of the dispatcher is a name of the registry, and every name of the registry
    # has a branch: a handler cannot be routed without being gated, or gated without a handler
    compared, branches, namespace = _dispatcher(code_root)
    assert compared == set(ROUTED_TOOL_NAMES) | set(CONDITIONAL_TOOL_NAMES)
    assert not set(ROUTED_TOOL_NAMES) & set(CONDITIONAL_TOOL_NAMES)
    for test in branches:
        routed = _compared_names(test, namespace)
        # a branch that the proof cannot read could route a name that neither list holds
        assert routed, f"the proof cannot read the branch: {ast.unparse(test)}"
        # a branch for a conditional name takes its condition from the registry
        if routed & set(CONDITIONAL_TOOL_NAMES):
            assert "routed_on_condition(" in ast.unparse(test), ast.unparse(test)
    assert set(HANDLERS) == set(ROUTED_TOOL_NAMES)
    assert set(CONDITIONAL_HANDLERS) == set(CONDITIONAL_TOOL_NAMES)
    assert ToolRoutingMixin._PLATFORM_TOOL_NAMES == ROUTED_TOOL_NAMES
    # an MCP alias cannot take the name of a routed tool
    assert ConsumerToolHandlersMixin._MCP_RESERVED_ROUTED_NAMES == ROUTED_TOOL_NAMES

    # the lists that name platform tools elsewhere cannot drift away from it
    assert set(platform_constants.PLATFORM_TOOLS) - {"web_search"} == set(
        ROUTED_TOOL_NAMES
    )
    assert set(gpt_oss_wire._RESEARCH_TOOLS) <= set(ROUTED_TOOL_NAMES)
    provided = set().union(*PLATFORM_TYPE_TOOL_NAMES.values())
    assert provided <= set(ROUTED_TOOL_NAMES)
    assert set(ROUTED_TOOL_NAMES) - provided == {
        "delegate_research_task",
        "delegate_engineer_task",
        "terminal",
        "file_editor",
    }
    assert set(PLATFORM_TOOL_MAP) == set(PLATFORM_TYPE_TOOL_NAMES)
    # an assistant can declare a function with these names only for the orchestration tools
    assert FUNCTION_DECLARABLE_TOOL_NAMES <= set(ROUTED_TOOL_NAMES)


@pytest.mark.invariant("INV-AUT-02")
def test_a_conditionally_routed_name_is_the_platforms_only_on_its_condition(db, make):
    names = sorted(CONDITIONAL_HANDLERS)
    consumers = [f"CONSUMER:{name}" for name in names]

    # without the coding tool each name is the Assistant's own, whatever it declares
    ran, _ = _dispatch(db, make, [{"type": "code_interpreter"}], names)
    assert ran == consumers
    # a coding Run whose Assistant has functions of those names, and that declares no explorers
    ran, _ = _dispatch(db, make, [], names, coding={"own": names, "mode": "plan"})
    assert ran == consumers
    # a Run whose memory may not be written
    ran, _ = _dispatch(db, make, [], names, memory=_memory_of(writable=False))
    assert ran == consumers
    # a coding Run that serves all of its three, in a Run whose memory may be written
    ran, _ = _dispatch(
        db,
        make,
        [],
        names,
        coding={"explore": True, "mode": "plan"},
        memory=_memory_of(writable=True),
    )
    assert sorted(ran) == names

    # the registry asks of a declaration what the coding tool asks of it
    from src.api.entities_api.services import coding_explore
    from src.api.entities_api.services.tool_authority import routed_on_condition

    for coding in (None, {}, {"explore": False}, {"explore": "yes"}, {"explore": True}):
        assert routed_on_condition("explore", coding, frozenset()) is (
            coding_explore.declared(coding)
        ), coding


# --- INV-AUT-09: a consumer or MCP call needs the Assistant's declaration -----------------------------


class _Ledger:
    """Stands in for the native execution service: records what the consumer gate let through."""

    def __init__(self):
        self.actions, self.refusals, self.statuses, self.looked_up = [], [], [], []

    async def create_action(self, **kwargs):
        self.actions.append(kwargs)
        return SimpleNamespace(id="action_1")

    async def submit_tool_output(self, **kwargs):
        self.refusals.append(kwargs)

    async def update_run_status(self, run_id, status):
        self.statuses.append((run_id, status))


def _consumer_call(tools, name, *, fails=False):
    """Hand one call to the real consumer handover: (what it recorded, what the client was sent)."""
    from src.api.entities_api.orchestration.mixins.consumer_tool_handlers_mixin import (
        ConsumerToolHandlersMixin,
    )

    ledger = _Ledger()

    class Engine(ConsumerToolHandlersMixin):
        _native_exec = ledger

        def get_assistant_cache(self):
            return _Config({"tools": tools}, fails=fails)

        def _get_mcp_tool_executor(self, tool_name):
            ledger.looked_up.append(tool_name)
            return None

    sent: list = []
    call = {"name": name, "arguments": {"city": "Oslo"}}

    async def go():
        async for item in Engine()._handover_to_consumer(
            "thread_1", "asst_1", call, "run_1", tool_call_id="call_1"
        ):
            sent.append(item)

    asyncio.run(go())
    return ledger, sent


def _assert_refused(ledger, sent, name):
    # the model is told, in fixed words that name only the tool it asked for ...
    assert len(ledger.refusals) == 1
    refusal = ledger.refusals[0]
    assert refusal["is_error"] is True and refusal["tool_call_id"] == "call_1"
    assert f"the tool '{name}' is not available to this assistant" in refusal["content"]
    assert CANARY not in refusal["content"]
    # ... and nothing runs: no Action, no MCP lookup, nothing handed to a client, no status change
    assert ledger.actions == [] and ledger.looked_up == []
    assert sent == [] and ledger.statuses == []


@pytest.mark.invariant("INV-AUT-09")
def test_a_consumer_or_mcp_call_runs_only_when_the_assistant_declared_that_function():
    declared = [{"type": "function", "function": {"name": "get_weather"}}]

    # declared: the call becomes an Action and the client is handed it
    ledger, sent = _consumer_call(declared, "get_weather")
    assert [action["tool_name"] for action in ledger.actions] == ["get_weather"]
    assert ledger.refusals == []
    assert [json.loads(item)["type"] for item in sent] == ["tool_call_manifest"]
    assert ledger.statuses == [("run_1", StatusEnum.pending_action.value)]

    # another function, whatever the Assistant declared
    ledger, sent = _consumer_call(declared, "get_time")
    _assert_refused(ledger, sent, "get_time")

    # only the declaration of a function authorises a function: not a platform tool type, not
    # another type that happens to carry a function, not a name that is not a string
    not_a_declaration = [
        [],
        [{"type": "code_interpreter"}],
        [{"type": "mcp", "function": {"name": "get_weather"}}],
        [{"type": "file_search", "function": {"name": "get_weather"}}],
        [{"function": {"name": "get_weather"}}],
        [{"type": "function"}],
        [{"type": "function", "function": "get_weather"}],
        [{"type": "function", "function": {"name": ""}}],
        [{"type": "function", "function": {"name": ["get_weather"]}}],
        [None, "get_weather", 3],
    ]
    for tools in not_a_declaration:
        ledger, sent = _consumer_call(tools, "get_weather")
        _assert_refused(ledger, sent, "get_weather")


@pytest.mark.invariant("INV-AUT-09")
def test_an_assistant_whose_declaration_cannot_be_read_gets_no_consumer_call_through():
    ledger, sent = _consumer_call(
        [{"type": "function", "function": {"name": "get_weather"}}],
        "get_weather",
        fails=True,
    )
    _assert_refused(ledger, sent, "get_weather")


# --- INV-AUT-03: the engine's own bookkeeping in a Run -----------------------------------------


def _request(thread, assistant, **overrides):
    body = dict(
        id="run_client_chosen",
        assistant_id=assistant.id,
        thread_id=thread.id,
        created_at=0,
        expires_at=int(time.time()) + 10,
        instructions="",
    )
    body.update(overrides)
    return validator.RunCreate(**body)


def _runs(db, thread):
    db.expire_all()
    return db.query(Run).filter(Run.thread_id == thread.id).all()


def _reserved():
    from src.api.entities_api.services.run_metadata_policy import (
        ENGINE_OWNED_RUN_METADATA,
    )

    return sorted(ENGINE_OWNED_RUN_METADATA)


@pytest.mark.invariant("INV-AUT-03")
def test_a_client_cannot_write_the_engines_bookkeeping_into_a_run(db, make):
    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )
    from src.api.entities_api.services.runs_service import RunService

    owner = make.user()
    victim = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    service = RunService()

    assert _reserved() == [
        "batfish_owner_user_id",
        "coding_explorer",
        "conversation_deleted_at",
        "delegated_model",
        "execution_claim",
        "parent_action_id",
        "parent_run_id",
        "root_run_id",
        "scratch_pad_thread",
    ]

    for key in _reserved():
        spoof = {key: victim.id}
        # creating a Run
        created = answer(
            service.create_run,
            _request(thread, assistant, meta_data=spoof),
            user_id=owner.id,
        )
        assert created == (422, f"Reserved Run metadata: {key}"), key
        assert _runs(db, thread) == [], key

    # a client's own metadata is untouched: the portal and the SDK keep working
    benign = {
        "label": "nightly",
        "_q_local_model_capabilities": {"tools_enabled": True},
    }
    run = service.create_run(
        _request(thread, assistant, meta_data=benign), user_id=owner.id
    )
    stored = _runs(db, thread)[0]
    assert run.id == stored.id and stored.meta_data == benign

    for key in _reserved():
        spoof = {key: victim.id}
        # changing a Run through the routes: the metadata route and the field patch both carry
        # the caller, so both refuse
        assert answer(service.update_run, run.id, spoof, user_id=owner.id) == (
            422,
            f"Reserved Run metadata: {key}",
        ), key
        assert answer(
            service.update_run_fields, run.id, user_id=owner.id, meta_data=spoof
        ) == (422, f"Reserved Run metadata: {key}"), key
    db.expire_all()
    assert db.get(Run, run.id).meta_data == benign

    # the engine writes its own keys through the internal entry points, which carry no caller
    service.update_run_fields(run.id, meta_data={"delegated_model": "model-x"})
    service.update_run(run.id, {"root_run_id": run.id})

    # a delegated child Run: the engine's entry point creates it with the keys, and the same call
    # without the engine's mark is refused like a client's
    native = NativeExecutionService()
    bookkeeping = {"parent_run_id": run.id, "batfish_owner_user_id": owner.id}

    def delegate(child_thread, trusted):
        return asyncio.run(
            native.create_run(
                assistant.id,
                child_thread.id,
                owner.id,
                meta_data=bookkeeping,
                trusted_metadata=trusted,
            )
        )

    refused, _ = answer(delegate, make.thread(owner), False)
    assert refused == 422
    child = delegate(make.thread(owner), True)
    db.expire_all()
    assert db.get(Run, run.id).meta_data["delegated_model"] == "model-x"
    assert db.get(Run, child.id).meta_data["parent_run_id"] == run.id


@pytest.mark.invariant("INV-AUT-03")
def test_the_run_routes_refuse_a_reserved_key_before_anything_changes(db, make):
    from src.api.entities_api.routers.runs_router import (
        create_run,
        update_run_fields,
        update_run_metadata,
    )

    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    key = principal(owner.id)
    spoof = {"batfish_owner_user_id": make.user().id}

    # creating a Run through the route
    request = _request(thread, assistant, meta_data=spoof)
    assert http_status(create_run, request, auth_key=key) == 422
    assert _runs(db, thread) == []

    # changing a Run through the two routes that write its metadata, in both body shapes
    run = make.run(owner, thread, assistant)
    assert (
        http_status(update_run_fields, run.id, {"meta_data": spoof}, auth_key=key)
        == 422
    )
    assert http_status(update_run_metadata, run.id, spoof, auth_key=key) == 422
    assert (
        http_status(update_run_metadata, run.id, {"metadata": spoof}, auth_key=key)
        == 422
    )
    db.expire_all()
    assert "batfish_owner_user_id" not in (db.get(Run, run.id).meta_data or {})


@pytest.mark.invariant("INV-AUT-03")
def test_a_client_cannot_clear_the_engines_bookkeeping_with_a_null(db, make):
    """A patch that put a null in the place of the whole object named no key and took them all,
    the claim of the request that executes the Run among them (GAP-254)."""
    from src.api.entities_api.routers.runs_router import update_run_fields
    from src.api.entities_api.services.runs_service import RunService

    owner = make.user()
    run = make.run(owner, make.thread(owner), make.assistant(owner))
    claim = {"holder": "h", "seen_at": int(time.time())}
    RunService().update_run_fields(run.id, meta_data={"execution_claim": claim})
    patch = functools.partial(update_run_fields, run.id, auth_key=principal(owner.id))

    for nothing in (None, [], "", "x", 0):
        assert answer(patch, {"meta_data": nothing}) == (
            422,
            "meta_data must be an object.",
        ), nothing
        db.expire_all()
        assert db.get(Run, run.id).meta_data == {"execution_claim": claim}, nothing

    # an object is merged into what the Run has, as before; an empty one takes nothing away
    patch({"meta_data": {}})
    patch({"meta_data": {"label": "mine"}})
    db.expire_all()
    assert db.get(Run, run.id).meta_data == {"execution_claim": claim, "label": "mine"}


# --- INV-AUT-04: a Run's identity comes from the Run row ---------------------------------------


def _reads_of(path: Path, key: str):
    """Every place the file reads ``key`` out of a mapping: ``m.get(key)`` or ``m[key]``."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    reads = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == key
        ):
            reads.append(node.lineno)
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.ctx, ast.Load)
            and isinstance(node.slice, ast.Constant)
            and node.slice.value == key
        ):
            reads.append(node.lineno)
    return reads


@pytest.mark.invariant("INV-AUT-04")
def test_the_engine_takes_the_owner_of_a_run_from_the_run_row_only(code_root):
    core = code_root / "apps/core/src"
    stray = {
        path.relative_to(code_root).as_posix(): _reads_of(path, "batfish_owner_user_id")
        for path in sorted(core.rglob("*.py"))
        if _reads_of(path, "batfish_owner_user_id")
    }
    # the key is written by delegation (as the owner of the Run it delegates from) and is never
    # read back: every worker takes `run.user_id`
    assert stray == {}

    workers = code_root / (
        "apps/core/src/api/entities_api/orchestration/workers/base_workers"
    )
    captured = []
    for path in sorted(workers.glob("*_base.py")):
        text = path.read_text(encoding="utf-8-sig")
        if "self._batfish_owner_user_id = " in text:
            captured.append(path.name)
            assert re.search(
                r"self\._batfish_owner_user_id = run\.user_id\b", text
            ), path.name
    # every worker that captures an owner does it this way; there are ten of them
    assert len(captured) == 10, captured


# --- INV-AUT-05: the endpoint of a model is the operator's ---------------------------------------


def _vllm_worker(run_meta, seen):
    from src.api.entities_api.orchestration.workers.vllm.vllm_default import (
        VllmDefaultWorker,
    )

    class Native:
        async def retrieve_run(self, run_id):
            return SimpleNamespace(user_id="user_1", meta_data=run_meta)

        async def update_run_status(self, *args, **kwargs):
            return None

        async def update_run_fields(self, *args, **kwargs):
            return None

    class Worker(VllmDefaultWorker):
        def __init__(self):  # no services and no Redis: only the endpoint decision runs
            self.assistant_config = {}
            self._configured_max_context_window = 1000
            self.max_context_window = 1000
            self.base_url = "http://configured.invalid:8000"
            self._native = Native()

        @property
        def _native_exec(self):
            return self._native

        def start_cancellation_monitor(self, run_id):
            return asyncio.Event()

        async def _ensure_config_loaded(self):
            return None

        async def _handle_role_based_identity_swap(self, requested_model=None):
            return None

        async def _set_up_context_window(self, **kwargs):
            return [{"role": "user", "content": "hello"}]

        def parse_and_set_function_calls(self, accumulated, assistant_reply):
            return []  # there is no reply, and this suite builds no Rust parser

        async def _stream_vllm_raw(self, **kwargs):
            seen.append(kwargs.get("base_url"))
            return
            yield

    return Worker()


def _vllm_target(monkeypatch, model, run_meta, *, route=None, request_meta=None):
    from src.api.entities_api.services.inference_resolver import InferenceResolver

    monkeypatch.setattr(
        InferenceResolver,
        "resolve_vllm_route",
        staticmethod(lambda db, tag, **_: route),
    )
    seen: list = []
    worker = _vllm_worker(run_meta, seen)

    async def go():
        extra = {} if request_meta is None else {"meta_data": request_meta}
        async for _ in worker.stream(
            "thread_1", "msg_1", "run_1", "asst_1", model, **extra
        ):
            pass

    try:
        asyncio.run(go())
    except ValueError as refused:  # the model needs a route that the operator registered
        assert "MODEL_ROUTE_UNAVAILABLE" in str(refused)
    return seen


@pytest.mark.invariant("INV-AUT-05")
def test_a_runs_metadata_cannot_choose_where_the_server_sends_the_prompt(monkeypatch):
    attacker = "http://169.254.169.254:80/latest/vllm_dep_x"
    names_an_endpoint = {"vllm_base_url": attacker, "ollama_base_url": attacker}

    # a model that needs no registered route goes to the server the operator configured
    assert _vllm_target(monkeypatch, "vllm/org/some-model", names_an_endpoint) == [
        "http://configured.invalid:8000"
    ]
    # the request body cannot choose it either
    assert _vllm_target(
        monkeypatch, "vllm/org/some-model", {}, request_meta=names_an_endpoint
    ) == ["http://configured.invalid:8000"]
    # a registered model goes where the registry says
    registered = {
        "url": "http://inference_worker:8000/vllm_dep_Test",
        "max_model_len": 8192,
    }
    assert _vllm_target(
        monkeypatch, "vllm/opaque-id", names_an_endpoint, route=registered
    ) == ["http://inference_worker:8000/vllm_dep_Test"]
    # an opaque id with no registered route is refused: no request is made at all
    assert _vllm_target(monkeypatch, "vllm/opaque-id", names_an_endpoint) == []


# The one file that names the removed keys: the read-only audit of old Run metadata looks for the
# Runs that carry them. It prints no value (proved in test_execution_authority_boundaries.py).
AUDIT_PROGRAM = "apps/core/src/api/entities_api/daemons/run_metadata_audit.py"


@pytest.mark.invariant("INV-AUT-05")
def test_no_production_code_reads_a_model_endpoint_from_metadata(code_root):
    names = ("vllm_base_url", "ollama_base_url")
    roots = [code_root / "apps/core/src", code_root / "packages"]
    offenders = []
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            if "/tests/" in path.as_posix():
                continue
            if path.relative_to(code_root).as_posix() == AUDIT_PROGRAM:
                continue
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            for name in names:
                if name in text:
                    offenders.append((path.relative_to(code_root).as_posix(), name))
    assert offenders == []


# --- INV-AUT-06: an Assistant points only at what its owner owns ------------------------------------


def _store(db, owner):
    row = VectorStore(
        id=f"vs_{secrets.token_hex(6)}",
        name=f"private-{owner.id}",
        user_id=owner.id,
        collection_name=f"col_{secrets.token_hex(6)}",
        vector_size=8,
        distance_metric="Cosine",
        status=StatusEnum.active,
        file_count=3,
    )
    db.add(row)
    db.commit()
    return row


@pytest.mark.invariant("INV-AUT-06")
def test_an_assistant_update_never_reads_back_another_tenants_vector_store(db, make):
    from src.api.entities_api.services.assistants_service import AssistantService

    owner, other = make.user(), make.user()
    assistant = make.assistant(owner)
    mine, theirs = _store(db, owner), _store(db, other)
    service = AssistantService()

    # no list is kept, so none is taken: an own, a foreign and a missing id answer alike
    answers = [
        answer(
            service.update_assistant,
            assistant.id,
            validator.AssistantUpdate(vector_stores=ids),
            owner.id,
            asked=tuple(ids),
        )
        for ids in ([mine.id], [theirs.id], ["vs_missing"])
    ]
    assert answers[0] == answers[1] == answers[2] and answers[0][0] == 422
    named = validator.AssistantUpdate(vector_stores=[mine.id, theirs.id])
    assert http_status(service.update_assistant, assistant.id, named, owner.id) == 422

    # an empty list is what is already true
    read = service.update_assistant(
        assistant.id, validator.AssistantUpdate(vector_stores=[]), owner.id
    )
    assert read.vector_stores == []
    body = json.dumps(read.model_dump(mode="json"))
    assert theirs.id not in body
    assert f"private-{other.id}" not in body
    assert theirs.collection_name not in body

    # the other tenant's store is untouched
    db.expire_all()
    assert db.get(VectorStore, theirs.id).user_id == other.id


# --- INV-AUT-07: a signer has no default secret ------------------------------------------------------


@pytest.mark.invariant("INV-AUT-07")
def test_the_computer_ticket_signer_refuses_without_its_secret(monkeypatch):
    from src.api.entities_api.routers.sandbox_auth_router import (
        get_sandbox_connection_ticket,
    )
    from src.api.entities_api.utilities.mint_computer_ticket import (
        TicketSigningUnavailable,
        mint_computer_ticket,
    )

    monkeypatch.delenv("SANDBOX_AUTH_SECRET", raising=False)
    with pytest.raises(TicketSigningUnavailable):
        mint_computer_ticket(user_id="user_1", room_id="thread_1")
    # the route says nothing of why
    status, text = answer(
        get_sandbox_connection_ticket, room_id="thread_1", auth_key=principal("user_1")
    )
    assert (status, text) == (500, "Could not generate credentials")

    monkeypatch.setenv("SANDBOX_AUTH_SECRET", "configured-" + secrets.token_hex(8))
    token = mint_computer_ticket(user_id="user_1", room_id="thread_1")
    claims = jwt.decode(token, os.environ["SANDBOX_AUTH_SECRET"], algorithms=["HS256"])
    assert claims["sub"] == "user_1" and claims["room"] == "thread_1"
    # a ticket signed with the old, published default is not one this signer made
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(token, "dev_secret_key_change_this", algorithms=["HS256"])


def _secret_defaults(root: Path):
    """``os.getenv("..._SECRET", "literal")`` and its kin: a secret that has a default."""
    secret_name = re.compile(r"(SECRET|TOKEN|PASSWORD|API_KEY|_KEY)")
    found = []
    for path in sorted(root.rglob("*.py")):
        if "/tests/" in path.as_posix():
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or len(node.args) < 2:
                continue
            function = node.func
            owner = (
                ast.unparse(function.value)
                if isinstance(function, ast.Attribute)
                else ""
            )
            reads_environment = (
                isinstance(function, ast.Attribute)
                and (
                    (function.attr == "getenv" and owner.endswith("os"))
                    or (function.attr == "get" and owner.endswith("environ"))
                )
            ) or (isinstance(function, ast.Name) and function.id == "getenv")
            name, default = node.args[0], node.args[1]
            if (
                reads_environment
                and isinstance(name, ast.Constant)
                and isinstance(name.value, str)
                and secret_name.search(name.value)
                and isinstance(default, ast.Constant)
                and isinstance(default.value, str)
                and default.value
            ):
                found.append((path.as_posix(), node.lineno, name.value))
    return found


@pytest.mark.invariant("INV-AUT-07")
def test_no_production_secret_has_a_default_value(code_root):
    found = []
    for relative in (
        "apps/core/src",
        "packages/orm/src",
        "packages/common/src",
        "packages/services/src",
        "packages/platform",
    ):
        root = code_root / relative
        if root.exists():
            found += [
                (Path(p).relative_to(code_root).as_posix(), line, name)
                for p, line, name in _secret_defaults(root)
            ]
    assert found == []


# --- INV-AUT-08: every route authenticates or is on the closed public list ----------------------------


# Every route that does not carry an API-key dependency, with the reason that it is open.
PUBLIC_ROUTES = {
    ("GET", "/"): "greeting of the root; no data",
    ("GET", "/v1/health"): "liveness probe for the orchestrator of the containers",
    ("GET", "/openapi.json"): "the published API description (FastAPI)",
    ("GET", "/mydocs"): "the reference of the API, a page of Core's own (INV-ARC-17)",
    ("GET", "/mydocs/try"): "where the reference's calls can be tried (FastAPI)",
    ("GET", "/altredoc"): "leads to the reference",
    ("GET", "/docs/oauth2-redirect"): "documentation page helper (FastAPI)",
    (
        "GET",
        "/v1/files/download",
    ): "a signed link: the HMAC signature is the credential (PI-10)",
    (
        "POST",
        "/v1/completions",
    ): "authenticates inside the handler, before it looks anything up",
    (
        "GET",
        "/ws/computer",
    ): "a viewer's ticket: a signed token for one room that lives 30 s (INV-SBX-18)",
}


def _api_key_dependants(dependant, auth, seen=None):
    seen = seen if seen is not None else set()
    for sub in dependant.dependencies:
        if sub.call is not None:
            seen.add(sub.call)
        _api_key_dependants(sub, auth, seen)
    return seen & auth


@pytest.mark.invariant("INV-AUT-08")
def test_every_route_authenticates_its_caller_or_is_on_the_public_list():
    import importlib

    app_module = importlib.import_module("src.api.entities_api.app")
    dependencies = importlib.import_module("src.api.entities_api.dependencies")
    auth = {
        dependencies.get_api_key,
        dependencies.get_protected_service_key,
        # The sandbox's own key or an API key (INV-SBX-17).
        dependencies.get_sandbox_caller,
    }
    app = app_module.create_app(init_db=False)
    # The sandbox's key authenticates on its internal routes and on no other.
    assert all(
        route.path.startswith("/v1/internal/sandbox/")
        for route in app_routes(app)
        if isinstance(route.original_route, APIRoute)
        and _api_key_dependants(route.dependant, {dependencies.get_sandbox_caller})
    )

    open_routes = {}
    for route in app_routes(app):
        methods = sorted(getattr(route, "methods", None) or {"GET"} - {"HEAD"})
        methods = [m for m in methods if m not in {"HEAD", "OPTIONS"}]
        if isinstance(route.original_route, APIRoute):
            if _api_key_dependants(route.dependant, auth):
                continue
        for method in methods:
            open_routes[(method, route.path)] = True

    # a route added without authentication fails here until its author writes it on the list,
    # with the reason it is open; a route that gets authenticated leaves the list
    assert set(open_routes) == set(PUBLIC_ROUTES)
    assert all(PUBLIC_ROUTES.values())

    # the route that authenticates for itself does it in its handler; that it does so before it
    # looks anything up is proved by the inference route test of INV-IAM-08
    inference_router = importlib.import_module(
        "src.api.entities_api.routers.inference_router"
    )
    assert "get_api_key(" in inspect.getsource(inference_router.completions)


# --- INV-AUT-10: the decision depends on nothing that executes --------------------------------------

# The modules that hold the decision. They are leaves: every way of executing a Run is authorised
# by the same code, and a new way cannot carry a copy of its own.
DECISION_MODULES = (
    "apps/core/src/api/entities_api/services/tool_authority.py",
    "apps/core/src/api/entities_api/services/run_metadata_policy.py",
    "apps/core/src/api/entities_api/services/api_key_policy.py",
    "apps/core/src/api/entities_api/services/assistant_access.py",
)
# What a decision module may import from the platform itself: the tool definitions it derives its
# names from, and nothing else.
DECISION_MAY_IMPORT = {"src.api.entities_api.constants.tools"}


def _platform_imports(path):
    imported = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            # a relative import names the platform too
            imported.add("." * node.level + (node.module or ""))
    return {
        name
        for name in imported
        if name.startswith((".", "src.", "entities_api", "projectdavid_services"))
    }


@pytest.mark.invariant("INV-AUT-10")
def test_the_modules_that_decide_import_nothing_that_executes(code_root):
    for relative in DECISION_MODULES:
        path = code_root / relative
        assert path.is_file(), relative
        # no engine, harness, provider, router, client or service: only the tool definitions
        assert _platform_imports(path) <= DECISION_MAY_IMPORT, relative

    # and the code that executes reads the decision from them: the dispatcher, the Run service,
    # the message service and the key dependency
    callers = (
        (
            "apps/core/src/api/entities_api/orchestration/mixins/tool_routing_mixin.py",
            "services.tool_authority",
        ),
        (
            "apps/core/src/api/entities_api/services/runs_service.py",
            "services.run_metadata_policy",
        ),
        (
            "apps/core/src/api/entities_api/services/runs_service.py",
            "services.assistant_access",
        ),
        (
            "apps/core/src/api/entities_api/services/message_service.py",
            "services.assistant_access",
        ),
        (
            "apps/core/src/api/entities_api/dependencies.py",
            "services.api_key_policy",
        ),
    )
    for relative, module in callers:
        assert module in (code_root / relative).read_text(encoding="utf-8"), (
            relative,
            module,
        )


# --- INV-ARC-03: a failing store is not described to the model --------------------------------------


@pytest.mark.invariant("INV-ARC-03")
def test_a_vector_store_that_fails_is_not_described_in_what_file_search_returns(
    db, make, monkeypatch
):
    from src.api.entities_api.orchestration.mixins import file_search_mixin
    from src.api.entities_api.orchestration.mixins.file_search_mixin import (
        FileSearchMixin,
    )

    def explode(*args, **kwargs):
        raise RuntimeError(f"qdrant at 10.0.0.9:6333 refused {CANARY}")

    monkeypatch.setattr(file_search_mixin, "query_text_store", explode)
    monkeypatch.setattr(file_search_mixin, "VectorStoreManager", lambda: object())

    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant)
    # the real handler of the mixin, on the engine that the other proofs dispatch with
    search_engine = type("SearchEngine", (FileSearchMixin, _engine_class([])), {})
    engine = search_engine(
        assistant_id=assistant.id,
        thread_id=thread.id,
        assistant_cache_service=_Config({}),
        assistant_config={},
    )
    engine._run_user_id = owner.id

    async def stores(assistant_id):
        return ["vs_one", "vs_two"]

    engine._resolve_vector_store_ids = stores

    async def go():
        async for _ in engine.handle_file_search(
            thread.id,
            run.id,
            assistant.id,
            {"query_text": "anything"},
            "call_1",
        ):
            pass

    asyncio.run(go())
    db.expire_all()
    told = " ".join(
        message.content
        for message in db.query(Message).filter(Message.thread_id == thread.id).all()
        if message.content
    )
    assert "All vector store searches failed" in told
    assert CANARY not in told and "10.0.0.9" not in told and "qdrant" not in told


# --- INV-AUT-23: the web access switch -------------------------------------------------------


@pytest.mark.invariant("INV-AUT-23")
def test_the_web_switch_authorises_the_web_tools_it_offers(db, make):
    names = sorted(_routed())
    web = PROVIDED_BY_TYPE["web_search"]

    ran, refusals = _dispatch(db, make, [], names, config={"web_access": True})

    assert sorted(ran) == sorted(web)
    assert len(refusals) == len(names) - len(web)

    for off in ({}, {"web_access": False}, {"web_access": None}):
        ran, _ = _dispatch(db, make, [], names, config=off)
        assert ran == [], off


@pytest.mark.invariant("INV-AUT-23")
@pytest.mark.parametrize(
    "role",
    [
        {"deep_research": True},
        {"is_engineer": True},
        {"meta_data": {"junior_engineer": "true"}},
        {"meta_data": {"junior_engineer_calling": True}},
    ],
    ids=["research-supervisor", "senior-engineer", "junior", "junior-calling"],
)
def test_the_web_switch_authorises_nothing_for_a_role_that_is_never_offered_the_web(
    db, make, role
):
    ran, _ = _dispatch(
        db, make, [], sorted(_routed()), config={"web_access": True, **role}
    )

    assert ran == []


# --- INV-AUT-24: a call's arguments are held against the tool's parameters --------------------


def _status(row):
    return getattr(row.status, "value", row.status)


_WEATHER = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "parameters": {
            "type": "object",
            "properties": {
                "city": {"type": "string"},
                "count": {"type": "integer"},
                "note": {"type": ["string", "null"]},
                "days": {"anyOf": [{"type": "integer"}]},
                "live": {"type": "boolean"},
                "units": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["city"],
        },
    },
}
_EVERY_TYPE = [{"type": tool_type} for tool_type in PROVIDED_BY_TYPE]


@pytest.mark.invariant("INV-AUT-24")
def test_a_call_whose_arguments_do_not_fit_runs_nothing_and_the_model_is_told(db, make):
    from projectdavid_orm import Action

    refused = [
        ("code_interpreter", {}),
        ("code_interpreter", {"code": None}),
        ("computer", {"commands": "ls"}),
        ("computer", {"commands": ["ls", 5]}),
        ("file_search", {"query_text": 5}),
        ("get_weather", {"count": 1}),
        ("get_weather", {"city": {"x": CANARY}}),
        ("get_weather", {"city": "Oslo", "count": "many"}),
        ("get_weather", {"city": "Oslo", "count": 1.5}),
        ("get_weather", {"city": "Oslo", "count": True}),
        ("get_weather", {"city": "Oslo", "live": "maybe"}),
        ("get_weather", {"city": "Oslo", "units": "C"}),
        ("get_weather", f"not json {CANARY}"),
        ("get_weather", [CANARY]),
    ]

    ran, refusals = _dispatch(
        db,
        make,
        [*_EVERY_TYPE, _WEATHER],
        [name for name, _ in refused],
        arguments=[value for _, value in refused],
    )

    assert ran == []
    assert len(refusals) == len(refused)
    assert all("invalid arguments for" in text for text in refusals)
    # what the model wrote is not repeated to it or to anyone who reads the thread
    assert not any(CANARY in text for text in refusals)
    # every refused call is on record, and none of them is left for a client to run
    actions = db.query(Action).all()
    assert len(actions) == len(refused)
    assert {_status(action) for action in actions} == {"failed"}


@pytest.mark.invariant("INV-AUT-24")
def test_what_a_tool_can_take_goes_through(db, make):
    taken = [
        ("get_weather", {"city": "Paris", "count": "5", "live": "true"}),
        ("get_weather", {"city": 75, "count": 2.0, "note": None, "units": ["C"]}),
        ("get_weather", {"city": "Paris", "count": None, "days": "soon", "x": 1}),
        ("computer", {"commands": []}),
        ("file_search", {"query_text": "q", "top_k": "3"}),
    ]

    ran, refusals = _dispatch(
        db,
        make,
        [*_EVERY_TYPE, _WEATHER],
        [name for name, _ in taken],
        arguments=[value for _, value in taken],
    )

    assert ran == [
        "CONSUMER:get_weather",
        "CONSUMER:get_weather",
        "CONSUMER:get_weather",
        "computer",
        "file_search",
    ]
    assert refusals == []


@pytest.mark.invariant("INV-AUT-24")
def test_a_coding_runs_calls_outside_keep_the_coding_tools_own_checks():
    """A coding Run records, shows and refuses its calls to the web and to MCP servers itself
    (INV-COD-50), so the dispatcher's check leaves them to it, and nothing else."""
    from src.api.entities_api.orchestration.mixins.tool_routing_mixin import (
        ToolRoutingMixin,
    )

    # "lookup" is a tool of an MCP server: a declared function that Core runs itself.
    declared = {"lookup": _WEATHER["function"]["parameters"]}
    allowed = frozenset({"perform_web_search"})
    engine = ToolRoutingMixin.__new__(ToolRoutingMixin)
    engine._coding = None
    engine._get_mcp_tool_executor = {"lookup": object()}.get
    calls = ("perform_web_search", "lookup")
    assert all(engine._argument_problem(c, {}, declared, allowed) for c in calls)

    engine._coding = {"mode": "build"}
    assert not any(engine._argument_problem(c, {}, declared, allowed) for c in calls)
    # a client's own function is held to its parameters in a coding Run too
    engine._get_mcp_tool_executor = {}.get
    assert engine._argument_problem("lookup", {}, declared, allowed)


@pytest.mark.invariant("INV-AUT-24")
@pytest.mark.parametrize(
    "required, handed_off", [("query", True), ("city", False)], ids=["fits", "refused"]
)
def test_the_engine_hands_a_client_only_a_call_whose_arguments_fit(
    db, make, required, handed_off
):
    """A refused call is already answered: the Run goes on instead of waiting for a client that
    was asked for nothing."""
    from projectdavid_orm import Action

    import test_agent_harness as harness_proofs

    bundle = harness_proofs._bundle(make, agent_mode=False)
    engine = harness_proofs._engine(
        False,
        bundle.thread,
        bundle.assistant,
        ["client_tool", "answer"],
        real_tools=True,
    )
    config = {
        "agent_mode": False,
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "my_function",
                    "parameters": {"type": "object", "required": [required]},
                },
            }
        ],
    }
    engine.get_assistant_cache = lambda: _Config(config)
    engine.assistant_config = dict(config)

    async def go():
        async for _ in engine.process_conversation(
            bundle.thread.id, None, bundle.run.id, bundle.assistant.id, "model-x"
        ):
            pass

    asyncio.run(go())
    db.expire_all()

    action = db.query(Action).one()
    if handed_off:
        assert _status(action) == "pending"
        assert engine.played == ["client_tool"]
    else:
        assert _status(action) == "failed"
        # the model was asked again, told what was wrong, and answered
        assert engine.played == ["client_tool", "answer"]
        assert _status(db.get(Run, bundle.run.id)) == "completed"
