"""Coding agent context (specs/016-coding-agent, phase 2a): INV-COD-01..11, INV-COD-18, PI-16.

Three kinds of proof, each over production code:

* Core. The real engine (``OrchestratorCore.process_conversation``) runs an Agent Mode Run over a
  scripted model, with the real gate, dispatcher and coding handlers, the real harness and the
  suite's database. Only the sandbox service is replaced: ``coding_tool.stream_call`` becomes a
  recording double that presents the call's token to Core's real admission
  (``_admit_coding_call``), as the sandbox service does, and answers what the test scripted.
* The sandbox service. ``CodingService`` with a stand-in runtime that starts the real guest helper
  as an ordinary process of the test, and the helper's editor in this process over a scratch
  workspace. The stand-in isolates nothing: the isolation of a session (gVisor, no network, no
  credential, its own workspace only, the read-only mount of plan mode, closing kills every
  process) is proven under the real runtime by ``apps/core/tests/sandbox_isolation/
  test_coding_sessions.py`` (CI job ``probes``, required there).
* Routes and rules: the declaration at the Assistant and Run routes, the workspace routes,
  Core's admission of a call and the session events the sandbox reports.
* Deployment files. The compose files that the platform ships keep the workspaces on a volume
  that only the sandbox mounts, and the sandbox image gives that volume to the service user
  (INV-COD-04); the image job of the workflow ``sandbox-isolation`` proves the same on a real
  engine, across two containers.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import configparser
import contextlib
import errno
import importlib
import io
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import httpx
import jwt
import pytest
import yaml
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from projectdavid_common import ValidationInterface
from projectdavid_orm import Action, Base, Message, Run
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy import select

from src.api.entities_api.harness import lease
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.session import open_session
from src.api.entities_api.services import coding_tool
from src.api.entities_api.utilities import safe_errors

from invariant_support import COMPOSE_SOURCES, SharedRedis, answer, principal

#: The checkout itself, for the files that the copied trees of a mutant run do not hold.
REPO_ROOT = Path(__file__).resolve().parents[2]

validator = ValidationInterface()

SECRET = "coding-suite-secret-0123456789abcdef"
# Text that a call carries in and out. The record of a call keeps its facts only: these strings
# reach the model's view or the stream, never a table, a ledger event or a log line.
COMMAND_CANARY = "canary-cmd-4f1a"
PATH_CANARY = "canary-path-77c2"
CONTENT_CANARY = "canary-content-a0d9"
FRAME_CANARY = "canary-frame-5be3"
EDIT_CANARY = "canary-diff-91ee"
CANARIES = (COMMAND_CANARY, PATH_CANARY, CONTENT_CANARY, FRAME_CANARY, EDIT_CANARY)


# --- the engine over a scripted model ------------------------------------------------------------


class _Cache:
    def __init__(self, agent_mode: bool):
        self.agent_mode = agent_mode

    async def retrieve(self, assistant_id):
        return {"agent_mode": self.agent_mode}


def _engine_class():
    from src.api.entities_api.orchestration.engine.orchestrator_core import (
        OrchestratorCore,
    )
    from src.api.entities_api.orchestration.mixins.native_exec_mixin import (
        NativeExecMixin,
    )

    class Engine(NativeExecMixin, OrchestratorCore):
        assistant_id = None
        script: list = []
        played: list = []
        _batfish_owner_user_id = None
        # The Assistant's cached config (``_AssistantConfig``), in place of Redis.
        stub_config = None
        # Called at each model call, before the scripted turn plays (``_play(on_turn=...)``).
        on_turn = None

        @property
        def assistant_cache(self):
            return self.stub_config

        def get_assistant_cache(self):
            return self.stub_config

        async def stream(
            self, thread_id, message_id, run_id, assistant_id, model, **kw
        ):
            n = len(self.played)
            turn = self.script[n] if n < len(self.script) else ("answer",)
            self.played.append(turn)
            if self.on_turn is not None:
                self.on_turn(n + 1)
            kind = turn[0]
            if kind == "answer":
                # As every worker ends a turn without calls: the engine says what becomes of it.
                reply = turn[1] if len(turn) > 1 else "Done."
                yield json.dumps(
                    {"type": "content", "content": reply, "run_id": run_id}
                )
                self._provider_finish_reason = "stop"
                end = self._judge_turn(run_id, reply, [])
                if end.kept and self._coding:
                    await self.finalize_conversation(
                        reply, thread_id, self.assistant_id, run_id
                    )
                if end.ends:
                    yield json.dumps(
                        {"type": "status", "status": "complete", "run_id": run_id}
                    )
                return
            if kind == "hang":
                # a model whose reply does not come
                await asyncio.Event().wait()
            calls = turn[1] if kind == "calls" else [(turn[1], turn[2])]
            if kind == "cut":
                # the provider said the reply ended at its completion budget, and the worker
                # kept the reason as ``_provider_deltas`` does
                self._provider_finish_reason = "length"
            if kind == "cut-passed-on":
                # the same, from a worker that reads the stream normaliser itself and passes
                # its last frame on (vLLM, Ollama, Together's default worker and others)
                yield json.dumps(
                    {"type": "provider_finish", "reason": "length", "run_id": run_id}
                )
            self.set_tool_response_state(True)
            self.set_function_call_state(
                [
                    {"id": f"call_{n}_{i}", "name": name, "arguments": arguments}
                    for i, (name, arguments) in enumerate(calls)
                ]
            )
            # As every worker ends a turn with calls: the Run waits for their answers.
            await self._native_exec.update_run_status(
                run_id, ValidationInterface.StatusEnum.pending_action.value
            )

        def _get_client_instance(self, api_key):
            return object()

        def _execute_stream_request(self, client, payload):
            return iter(())

        def _get_mcp_tool_executor(self, tool_name):
            return None

        async def _resolve_authorized_consumer_tool_names(self, assistant_id):
            return frozenset()

    return Engine


@pytest.fixture
def no_pause(monkeypatch):
    """The engine pauses half a second between turns; a proof does not wait."""

    async def at_once(delay, *args):
        return None

    monkeypatch.setattr("asyncio.sleep", at_once)


class _Bundle(SimpleNamespace):
    pass


def _bundle(db, make, *, mode="build", agent_mode=True, declared=True):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(
        owner, thread, assistant, agent_mode="autonomous" if agent_mode else None
    )
    if declared:
        run.tools = [{"type": "coding", "mode": mode}]
        db.commit()
    return _Bundle(owner=owner, thread=thread, assistant=assistant, run=run)


def _play(db, bundle, script, *, agent_mode=True, on_frame=None, on_turn=None):
    """Run the real engine over ``script``; returns (frames, run as stored, engine).

    ``on_frame`` sees each frame as the stream gives it, while the engine waits for the next;
    ``on_turn(n)`` is called at the n-th model call, before its turn plays.
    """
    attrs = {
        "script": list(script),
        "played": [],
        "on_turn": staticmethod(on_turn) if on_turn is not None else None,
    }
    engine = type("ScriptedEngine", (_engine_class(),), attrs)(
        assistant_id=bundle.assistant.id,
        thread_id=bundle.thread.id,
        assistant_cache_service=_Cache(agent_mode),
        assistant_config={"agent_mode": agent_mode},
    )
    engine.assistant_id = bundle.assistant.id
    # The Assistant's cached config lists the declaration whatever the Run says: what decides
    # is the Run's own snapshot (INV-COD-01).
    engine.stub_config = _AssistantConfig([DECLARED], agent_mode=agent_mode)
    frames: list = []

    async def go():
        async for frame in engine.process_conversation(
            bundle.thread.id, None, bundle.run.id, bundle.assistant.id, "model-x"
        ):
            frames.append(json.loads(frame))
            if on_frame is not None:
                on_frame(frames[-1])

    asyncio.run(go())
    db.expire_all()
    return frames, db.get(Run, bundle.run.id), engine


def _admit(claims):
    """Core's admission of a call, as the sandbox service asks for it."""
    from src.api.entities_api.routers.sandbox_auth_router import _admit_coding_call

    try:
        admitted = _admit_coding_call(claims)
    except HTTPException as refused:
        return ("denied", refused.status_code)
    if isinstance(admitted, JSONResponse):
        return ("closed", json.loads(admitted.body)["close"])
    return admitted


def _claims(run_id, attempt_id, action_id, **extra):
    return {
        "sub": f"run_{run_id}",
        "type": "coding",
        "scopes": ["coding"],
        "attempt_id": attempt_id,
        "action_id": action_id,
        **extra,
    }


class _Sandbox:
    """The sandbox service as Core sees it: every call's token goes to Core's admission, and
    an admitted call answers what the test scripted (output lines, then the result)."""

    def __init__(self, answer=None, fail=None, check=None, together=None):
        self.calls: list = []
        self.answer = answer or _ok
        self.fail = fail
        #: The platform's own check before a Run may end (INV-COD-41), apart from the model's
        #: calls. Unless a test says otherwise it finds that the Run changed nothing.
        self.checks: list = []
        self.check = check or _nothing_changed
        #: The calls of one reply that run at the same time (INV-COD-44): a list for each
        #: request. ``together`` gives their messages, each with the place of its call; unless a
        #: test says otherwise the last call answers first.
        self.groups: list = []
        self.together = together or self._last_first

    async def stream_call(self, token, tool, arguments, follows=None):
        claims = jwt.decode(token, SECRET, algorithms=["HS256"])
        admitted = _admit(claims)
        checks = tool == "check"
        (self.checks if checks else self.calls).append(
            SimpleNamespace(
                claims=claims,
                tool=tool,
                arguments=dict(arguments),
                admitted=admitted,
                follows=follows,
            )
        )
        if self.fail is not None:
            raise self.fail
        if not isinstance(admitted, dict):
            raise ValueError("The sandbox refused the call.")
        for message in (
            self.check(dict(arguments))
            if checks
            else self.answer(tool, dict(arguments))
        ):
            yield message

    async def stream_calls(self, token, calls):
        claims = jwt.decode(token, SECRET, algorithms=["HS256"])
        admitted = _admit(claims)
        group = [
            SimpleNamespace(claims=claims, admitted=admitted, **call) for call in calls
        ]
        self.calls += group
        self.groups.append(group)
        if self.fail is not None:
            raise self.fail
        if not isinstance(admitted, dict):
            raise ValueError("The sandbox refused the call.")
        for message in self.together(calls):
            yield message

    def _last_first(self, calls):
        answers = [
            list(self.answer(call["tool"], dict(call["arguments"]))) for call in calls
        ]
        for place in reversed(range(len(calls))):
            for message in answers[place]:
                yield {**message, "call": place}


def _checked(**facts):
    """The answer of the sandbox to the platform's check, with these facts."""
    return _result("", check={"unavailable": False, "touched": False, **facts})


def _nothing_changed(arguments):
    yield _checked()


def _result(text, **facts):
    base = {
        "type": "result",
        "outcome": "ok",
        "text": text,
        "rest": "",
        "exit_code": None,
        "output_chars": len(text),
        "truncated": False,
        "duration_ms": 7,
        "still_running": False,
        "edit": None,
    }
    base.update(facts)
    return base


def _ok(tool, arguments):
    if tool == "terminal":
        yield {"type": "output", "data": "hello\n"}
        yield _result("hello\n[exit code: 0]", exit_code=0)
    else:
        yield _result("     1\tprint('hi')\n")


@pytest.fixture
def sandbox(monkeypatch):
    """Install a recording sandbox double; ``sandbox(answer=..., fail=...)`` replaces it."""
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", SECRET)
    monkeypatch.delenv("CODING_MAX_OUTPUT_CHARS", raising=False)
    closed: list = []
    monkeypatch.setattr(
        coding_tool,
        "notify_sessions_closed",
        lambda run_id, reason, *, attempt_id=None: closed.append(
            (run_id, reason, attempt_id)
        ),
    )

    def install(**kwargs):
        double = _Sandbox(**kwargs)
        double.closed = closed
        monkeypatch.setattr(coding_tool, "stream_call", double.stream_call)
        monkeypatch.setattr(coding_tool, "stream_calls", double.stream_calls)
        return double

    install.closed = closed
    install.default = install()
    return install


def _status(run):
    return getattr(run.status, "value", run.status)


def _events(db, run_id):
    return list(
        db.execute(
            select(ExecutionEvent)
            .where(ExecutionEvent.origin_run_id == run_id)
            .order_by(ExecutionEvent.id)
        ).scalars()
    )


def _tool_messages(db, thread_id):
    return (
        db.query(Message)
        .filter(Message.thread_id == thread_id, Message.role == "tool")
        .order_by(Message.sequence_no)
        .all()
    )


def _stored(db) -> str:
    """Everything every table holds, as one text."""
    rows = []
    for table in Base.metadata.sorted_tables:
        for row in db.execute(table.select()).all():
            rows.append(repr(tuple(row)))
    return "\n".join(rows)


def _coding_frames(frames):
    return [f for f in frames if str(f.get("type", "")).startswith("coding_")]


# --- INV-COD-01: offered and executed only for a declared Agent Mode Run ------------------------


DECLARED = {"type": "coding", "mode": "build"}


def _function(name):
    return {
        "type": "function",
        "function": {"name": name, "parameters": {"type": "object", "properties": {}}},
    }


@pytest.mark.invariant("INV-COD-01")
@pytest.mark.parametrize(
    "tools, agent_mode, text",
    [
        ([DECLARED], True, None),
        ([{"type": "coding", "mode": "plan"}], True, None),
        ([DECLARED], False, coding_tool.TEXT_NEEDS_AGENT_MODE),
        ([DECLARED], None, coding_tool.TEXT_NEEDS_AGENT_MODE),
        ([{"type": "coding"}], True, coding_tool.TEXT_MODE),
        ([{"type": "coding", "mode": "auto"}], True, coding_tool.TEXT_MODE),
        ([DECLARED, {"type": "coding", "mode": "plan"}], True, coding_tool.TEXT_ONCE),
        ([{**DECLARED, "sudo": True}], True, coding_tool.TEXT_FIELD),
        ([{**DECLARED, "environment": "gpu"}], True, coding_tool.TEXT_ENVIRONMENT),
        ([{**DECLARED, "network": "allowlist"}], True, coding_tool.TEXT_NETWORK),
        ([{**DECLARED, "allowed_hosts": ["pypi.org"]}], True, coding_tool.TEXT_NETWORK),
        ([DECLARED, _function("terminal")], True, coding_tool.TEXT_NAME_TAKEN),
        ([DECLARED, _function("file_editor")], True, coding_tool.TEXT_NAME_TAKEN),
        ([_function("get_weather")], False, None),
    ],
)
def test_the_declaration_needs_agent_mode_an_explicit_mode_and_nothing_else(
    tools, agent_mode, text, monkeypatch
):
    monkeypatch.delenv("CODING_ENVIRONMENTS", raising=False)
    assert coding_tool.declaration_refusal(tools, agent_mode=agent_mode) == text


@pytest.mark.invariant("INV-COD-01")
def test_the_assistant_routes_refuse_a_declaration_the_rules_do_not_allow(
    db, make, monkeypatch
):
    from projectdavid_orm import Assistant

    from src.api.entities_api.routers.assistants_router import (
        create_assistant,
        update_assistant,
    )

    monkeypatch.delenv("CODING_ENVIRONMENTS", raising=False)
    owner = make.user()
    caller = principal(owner.id)

    body = validator.AssistantCreate(name="coder", model="model-x", tools=[DECLARED])
    assert answer(create_assistant, body, auth_key=caller) == (
        422,
        coding_tool.TEXT_NEEDS_AGENT_MODE,
    )
    body = validator.AssistantCreate(
        name="coder", model="model-x", tools=[{"type": "coding"}], agent_mode=True
    )
    assert answer(create_assistant, body, auth_key=caller) == (
        422,
        coding_tool.TEXT_MODE,
    )
    db.expire_all()
    assert db.query(Assistant).count() == 0

    created = create_assistant(
        validator.AssistantCreate(
            name="coder", model="model-x", tools=[DECLARED], agent_mode=True
        ),
        auth_key=caller,
    )
    # an update cannot leave the tool declared without Agent Mode
    change = validator.AssistantUpdate(agent_mode=False)
    assert answer(update_assistant, created.id, change, auth_key=caller) == (
        422,
        coding_tool.TEXT_NEEDS_AGENT_MODE,
    )
    db.expire_all()
    assert db.get(Assistant, created.id).agent_mode is True


@pytest.mark.invariant("INV-COD-01")
def test_no_run_request_switches_the_tool_on_or_changes_it(db, make):
    from src.api.entities_api.services.runs_service import RunService

    owner = make.user()
    thread = make.thread(owner)
    plain = make.assistant(owner)
    coder = make.assistant(owner)
    coder.tool_configs = [DECLARED]
    coder.agent_mode = True
    db.commit()

    def request(assistant, **extra):
        return SimpleNamespace(
            assistant_id=assistant.id,
            thread_id=extra.get("thread", thread).id,
            meta_data={},
            model=None,
            instructions=None,
            tools=extra.get("tools"),
            temperature=None,
            top_p=None,
            tool_resources=None,
            parallel_tool_calls=True,
            response_format="text",
            truncation_strategy=None,
        )

    service = RunService()
    for assistant, tools in (
        (plain, [DECLARED]),  # switch it on
        (coder, [{"type": "coding", "mode": "plan"}]),  # change its mode
        (coder, [{**DECLARED, "environment": "other"}]),  # change its environment
    ):
        assert answer(
            service.create_run, request(assistant, tools=tools), user_id=owner.id
        ) == (422, coding_tool.TEXT_RUN_OVERRIDE)
    assert db.query(Run).count() == 0

    # the API's request has no tools at all: what it sends is ignored, and the snapshot is the
    # Assistant's
    body = validator.RunCreate(
        id="run_x",
        assistant_id=plain.id,
        thread_id=thread.id,
        created_at=0,
        expires_at=int(time.time()) + 10,
        instructions="",
        tools=[DECLARED],
    )
    run = service.create_run(body, user_id=owner.id)
    db.expire_all()
    assert coding_tool.run_declaration(db.get(Run, run.id)) is None

    # leaving the tool out is allowed (on another thread: the first Run is still open)
    left_out = service.create_run(
        request(coder, tools=[], thread=make.thread(owner)), user_id=owner.id
    )
    db.expire_all()
    assert coding_tool.run_declaration(db.get(Run, left_out.id)) is None


@pytest.mark.invariant("INV-COD-01")
def test_the_tool_and_deep_research_are_never_together(db, make, monkeypatch):
    """Deep research hands work to workers of its own, which the tool's rules do not reach."""
    from projectdavid_orm import Assistant

    from src.api.entities_api.routers.assistants_router import (
        create_assistant,
        update_assistant,
    )
    from src.api.entities_api.services.runs_service import RunService

    monkeypatch.delenv("CODING_ENVIRONMENTS", raising=False)
    refused = (422, coding_tool.TEXT_NO_RESEARCH)
    both = dict(tools=[DECLARED], agent_mode=True, deep_research=True)
    assert coding_tool.declaration_refusal(
        [DECLARED], agent_mode=True, deep_research=True
    ) == (coding_tool.TEXT_NO_RESEARCH)
    assert not coding_tool.declaration_refusal(
        [_function("get_weather")], agent_mode=True, deep_research=True
    )
    owner = make.user()
    caller = principal(owner.id)
    body = validator.AssistantCreate(name="coder", model="model-x", **both)
    assert answer(create_assistant, body, auth_key=caller) == refused

    coder, researcher = (
        create_assistant(
            validator.AssistantCreate(name=name, model="model-x", **fields),
            auth_key=caller,
        )
        for name, fields in (
            ("coder", dict(tools=[DECLARED], agent_mode=True)),
            ("researcher", dict(agent_mode=True, deep_research=True)),
        )
    )
    for assistant, change in (
        (coder, {"deep_research": True}),
        (researcher, {"tools": [DECLARED]}),
    ):
        update = validator.AssistantUpdate(**change)
        assert (
            answer(update_assistant, assistant.id, update, auth_key=caller) == refused
        )

    # one that was stored with both before starts no Run with them; without the tool it may
    stored = db.get(Assistant, coder.id)
    stored.deep_research = True
    db.commit()
    body = validator.RunCreate(
        id="run_both",
        assistant_id=coder.id,
        thread_id=make.thread(owner).id,
        created_at=0,
        expires_at=int(time.time()) + 10,
        instructions="",
    )
    assert answer(RunService().create_run, body, user_id=owner.id) == refused
    assert db.query(Run).count() == 0


class _AssistantConfig:
    """The cached Assistant config the context builders read."""

    def __init__(self, tools, *, agent_mode=True):
        self.tools, self.agent_mode = tools, agent_mode

    async def retrieve(self, assistant_id):
        return {
            "instructions": "",
            "tools": list(self.tools),
            "agent_mode": self.agent_mode,
        }

    async def store(self, assistant_id, payload):
        return None


def _context(db, bundle, *, coding, tools_enabled=None):
    """The context the engine would send for ``bundle``'s Run, with ``coding`` as read."""
    engine = type("ContextEngine", (_engine_class(),), {"script": [], "played": []})(
        assistant_id=bundle.assistant.id,
        thread_id=bundle.thread.id,
        assistant_cache_service=_Cache(True),
        assistant_config={"agent_mode": True},
    )
    engine._coding = coding
    # The Assistant's cached config lists the declaration too: only the Run's snapshot
    # (``coding``) may add the definitions, never the cached entry.
    engine.stub_config = _AssistantConfig([DECLARED])
    engine._message_cache = SimpleNamespace(
        get_history_sync=lambda thread_id: [{"role": "user", "content": "fix it"}],
        set_history_sync=lambda thread_id, messages: None,
    )
    return asyncio.run(
        engine._set_up_context_window(
            bundle.assistant.id,
            bundle.thread.id,
            trunk=False,
            agent_mode=True,
            tools_enabled=tools_enabled,
        )
    )


def _offered(system_message):
    listed = system_message["content"].rsplit("tools:\n", 1)
    if len(listed) != 2:
        return {}
    return {
        tool["function"]["name"]: tool["function"]
        for tool in json.loads(listed[1].splitlines()[0])
        if isinstance(tool, dict) and isinstance(tool.get("function"), dict)
    }


@pytest.mark.invariant("INV-COD-01")
@pytest.mark.invariant("INV-COD-09")
def test_only_a_declared_agent_mode_run_is_offered_the_tools_in_its_own_mode(db, make):
    declared = _bundle(db, make)
    plan = _bundle(db, make, mode="plan")
    standard = _bundle(db, make, agent_mode=False)
    undeclared = _bundle(db, make, declared=False)

    # the declaration is read from the Run's own snapshot, and only for Agent Mode
    assert coding_tool.run_declaration(declared.run) == {
        "mode": "build",
        "environment": "standard",
        "network": "none",
    }
    assert coding_tool.run_declaration(plan.run)["mode"] == "plan"
    assert coding_tool.run_declaration(standard.run) is None
    assert coding_tool.run_declaration(undeclared.run) is None

    build = _context(db, declared, coding=coding_tool.run_declaration(declared.run))
    offered = _offered(build[0])
    assert {"terminal", "file_editor"} <= set(offered)
    assert offered["file_editor"]["parameters"]["properties"]["command"]["enum"] == [
        "view",
        "create",
        "str_replace",
        "insert",
        "undo_edit",
    ]
    assert "### CODING WORKSPACE" in build[0]["content"]
    assert "build mode" in build[0]["content"]

    read_only = _offered(
        _context(db, plan, coding=coding_tool.run_declaration(plan.run))[0]
    )
    assert read_only["file_editor"]["parameters"]["properties"]["command"]["enum"] == [
        "view"
    ]

    # a Run without the declaration is offered nothing new
    nothing = _context(db, undeclared, coding=None)
    assert not {"terminal", "file_editor"} & set(_offered(nothing[0]))
    assert "CODING WORKSPACE" not in nothing[0]["content"]


@pytest.mark.invariant("INV-COD-01")
def test_the_model_is_told_the_folder_that_its_runs_environment_has(
    db, make, monkeypatch
):
    """GAP-82: the block named /workspace also where an operator's environment has another
    folder, so the model's first commands failed there."""
    roots = {
        "standard": {"root": "/opt/coding-environments/standard"},
        "repo": {"root": "/srv/roots/repo", "workspace_path": "/testbed/"},
    }
    monkeypatch.setenv("CODING_ENVIRONMENTS", json.dumps(roots))
    bundle = _bundle(db, make)
    declared = coding_tool.run_declaration(bundle.run)

    def told(environment):
        coding = {**declared, "environment": environment}
        block = _context(db, bundle, coding=coding)[0]["content"]
        return block.split("### CODING WORKSPACE\n", 1)[1].split(". ", 1)[0]

    assert told("standard") == "The workspace is at /workspace"
    assert told("repo") == "The workspace is at /testbed"
    monkeypatch.delenv("CODING_ENVIRONMENTS")
    assert told("standard") == "The workspace is at /workspace"
    # what the sandbox would refuse to start with names no folder, and breaks no context
    for entry in ({}, {"workspace_path": ""}, {"workspace_path": 7}, "/testbed", None):
        environ = {"CODING_ENVIRONMENTS": json.dumps({"repo": entry})}
        assert coding_tool.workspace_path("repo", environ) == "/workspace", entry
    for broken in ("", "{", "[]", "7"):
        environ = {"CODING_ENVIRONMENTS": broken}
        assert coding_tool.workspace_path("repo", environ) == "/workspace", broken


@pytest.mark.invariant("INV-COD-01")
def test_a_coding_run_cannot_be_driven_by_a_route_that_cannot_call_tools(db, make):
    bundle = _bundle(db, make)
    coding = coding_tool.run_declaration(bundle.run)
    with pytest.raises(safe_errors.SafeError) as refused:
        _context(db, bundle, coding=coding, tools_enabled=False)
    assert str(refused.value) == coding_tool.TEXT_CHAT_ONLY


def _provider_turn(*deltas, finish):
    """One streamed answer of a provider's chat completions endpoint, as its client gives it."""
    return [
        {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
        for delta in deltas
    ] + [
        {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
        {"_projectdavid_sse_done": True},
    ]


@pytest.mark.invariant("INV-COD-01")
@pytest.mark.invariant("INV-HRN-01")
def test_a_coding_run_asked_for_at_the_route_reaches_its_model_and_its_sandbox(
    db, make, sandbox, no_pause, monkeypatch
):
    """The whole way of a deployment: the completions route, Core's own arbiter, selector and
    provider handler, and the worker they build. Only the provider's endpoint is scripted, and
    the parser of calls written as text, a Rust extension that is not built for this suite.
    """
    from src.api.entities_api.orchestration.workers.togeterai.together_qwen import (
        TogetherQwenWorker,
    )
    from src.api.entities_api.services.api_key_service import ApiKeyService

    inference_router = importlib.import_module(
        "src.api.entities_api.routers.inference_router"
    )
    double = sandbox()
    bundle = _bundle(db, make)
    bundle.assistant.agent_mode = True
    bundle.assistant.tool_configs = [DECLARED]
    db.commit()
    key = ApiKeyService(db).create_key(bundle.owner.id)[0]
    call = {"name": "terminal", "arguments": json.dumps({"command": "ls"})}
    turns = [
        _provider_turn(
            {"content": "I will look."},
            {
                "tool_calls": [
                    {"index": 0, "id": "call_ls", "type": "function", "function": call}
                ]
            },
            finish="tool_calls",
        ),
        _provider_turn({"content": "All done."}, finish="stop"),
    ]
    requests: list = []

    class Provider:
        async def stream_chat_completion(self, **request):
            requests.append(request)
            for frame in turns[len(requests) - 1]:
                yield frame

    monkeypatch.setattr(
        TogetherQwenWorker, "_get_client_instance", lambda self, api_key: Provider()
    )
    # this provider writes no call as text
    parser = SimpleNamespace(parse_function_calls=lambda accumulated, reply: [])
    monkeypatch.setitem(sys.modules, "fc_parser", parser)
    # what an ordinary Run is sent (a coding Run's messages come from the database)
    history = SimpleNamespace(
        get_history_sync=lambda thread_id: [{"role": "user", "content": "fix it"}],
        set_history_sync=lambda thread_id, messages: None,
    )
    monkeypatch.setattr(TogetherQwenWorker, "_message_cache", history)

    async def go():
        response = await inference_router.completions(
            inference_router.StatefulCompletionRequest(
                model="together-ai/Qwen/Qwen3-Coder-Next-FP8",
                api_key="provider-key",
                thread_id=bundle.thread.id,
                message_id="message_any",
                run_id=bundle.run.id,
                assistant_id=bundle.assistant.id,
                stream=True,
            ),
            redis=SharedRedis(),
            project_api_key=key,
        )
        return "".join([text async for text in response.body_iterator])

    said = asyncio.run(go())

    db.expire_all()
    assert _status(db.get(Run, bundle.run.id)) == "completed", said
    asked, answered = requests
    for request in (asked, answered):
        assert {"terminal", "file_editor"} <= {
            tool["function"]["name"] for tool in request.get("tools", ())
        }
    # the call ran in the sandbox under the attempt that the harness began, and the model saw it
    (ran,) = double.calls
    assert (ran.tool, ran.arguments) == ("terminal", {"command": "ls"})
    attempt = db.execute(select(RunExecutionEpoch)).scalar_one()
    assert (attempt.run_id, attempt.state) == (bundle.run.id, "completed")
    assert ran.claims["attempt_id"] == attempt.id
    assert "hello" in str(answered["messages"][-1]["content"])
    assert '"type": "coding_result"' in said


@pytest.mark.invariant("INV-COD-01")
@pytest.mark.parametrize("which", ["undeclared", "standard"])
def test_a_run_that_does_not_declare_the_tool_is_refused_both_names(
    db, make, sandbox, no_pause, which
):
    bundle = (
        _bundle(db, make, declared=False)
        if which == "undeclared"
        else _bundle(db, make, agent_mode=False)
    )
    script = [
        ("call", "terminal", {"command": f"echo {COMMAND_CANARY}"}),
        ("call", "file_editor", {"command": "view", "path": "/workspace"}),
        ("answer",),
    ]
    frames, run, engine = _play(db, bundle, script, agent_mode=which != "standard")

    assert _status(run) == "completed"
    assert sandbox.default.calls == []  # nothing reached the sandbox
    assert _coding_frames(frames) == []
    assert db.query(Action).count() == 0
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert len(told) == 2
    for text in told:
        assert "belong to the coding tool, which this Run does not declare" in text


@pytest.mark.invariant("INV-COD-01")
@pytest.mark.invariant("PI-16")
def test_a_declared_agent_mode_run_runs_its_calls_under_its_current_attempt(
    db, make, sandbox, no_pause
):
    bundle = _bundle(db, make)
    frames, run, engine = _play(
        db,
        bundle,
        [
            ("call", "terminal", {"command": "ls"}),
            ("call", "file_editor", {"command": "view", "path": "/workspace/a.py"}),
            ("answer",),
        ],
    )

    assert _status(run) == "completed"
    calls = sandbox.default.calls
    assert [c.tool for c in calls] == ["terminal", "file_editor"]
    epoch = db.execute(
        select(RunExecutionEpoch).where(RunExecutionEpoch.run_id == run.id)
    ).scalar_one()
    actions = [db.get(Action, c.claims["action_id"]) for c in calls]
    assert [a.tool_name for a in actions] == ["terminal", "file_editor"]
    for call, action in zip(calls, actions):
        # each token names this Run, its current attempt and the call's own Action, for 60 s
        assert call.claims["sub"] == f"run_{run.id}"
        assert call.claims["attempt_id"] == epoch.id
        assert call.claims["action_id"] == action.id
        assert call.claims["exp"] - call.claims["iat"] == coding_tool.TOKEN_SECONDS
        # and Core's admission answered from the Run, nothing from the caller
        assert call.admitted == {
            "owner_id": bundle.owner.id,
            "thread_id": bundle.thread.id,
            "run_id": run.id,
            "attempt_id": epoch.id,
            "action_id": action.id,
            "mode": "build",
            "environment": "standard",
            "egress": {"network": "none"},
        }
    assert [a.status for a in actions] == ["completed", "completed"]
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told == ["hello\n[exit code: 0]", "     1\tprint('hi')\n"]


# --- INV-COD-05 and PI-16: admission by attempt -------------------------------------------------


def _admission_bundle(db, make, *, mode="build"):
    from projectdavid_orm.enums import StatusEnum

    bundle = _bundle(db, make, mode=mode)
    opened = asyncio.run(open_session(bundle.run.id, budget=200))
    bundle.session = opened.session
    db.expire_all()
    run = db.get(Run, bundle.run.id)
    run.status = StatusEnum.in_progress
    db.commit()
    bundle.action = _open_action(bundle, bundle.session, "terminal", "call_a")
    return bundle


def _open_action(
    bundle, session, tool, call_id, *, processing=False, operation="command"
):
    from src.api.entities_api.services.actions_service import ActionService

    service = ActionService()
    action = service.create_action(
        validator.ActionCreate(
            tool_name=tool,
            run_id=bundle.run.id,
            tool_call_id=call_id,
            function_args={"operation": operation},
        ),
        harness_epoch_id=session.epoch_id,
    )
    if processing:
        service.update_action_status(
            action.id,
            validator.ActionUpdate(status="processing"),
            harness_epoch_id=session.epoch_id,
        )
    return action


def _set(db, row_class, row_id, **fields):
    db.expire_all()
    row = db.get(row_class, row_id)
    for name, value in fields.items():
        setattr(row, name, value)
    db.commit()


@pytest.mark.invariant("INV-COD-04")
@pytest.mark.invariant("INV-COD-05")
@pytest.mark.invariant("PI-16")
def test_a_call_is_admitted_only_while_its_attempt_is_the_runs_current_one(db, make):
    from projectdavid_orm.enums import StatusEnum

    bundle = _admission_bundle(db, make, mode="plan")
    run, session, action = bundle.run, bundle.session, bundle.action
    good = _claims(run.id, session.epoch_id, action.id)
    assert _admit(good) == {
        "owner_id": bundle.owner.id,
        "thread_id": bundle.thread.id,
        "run_id": run.id,
        "attempt_id": session.epoch_id,
        "action_id": action.id,
        "mode": "plan",
        "environment": "standard",
        "egress": {"network": "none"},
    }

    # a token of another kind, scope or shape is denied, and so is an Action of another Run
    other = _admission_bundle(db, make)
    for claims in (
        {**good, "type": "computer"},
        {**good, "scopes": ["execute"]},
        {**good, "sub": run.id},
        {**good, "attempt_id": None},
        _claims(run.id, session.epoch_id, other.action.id),
        _claims(run.id, session.epoch_id, "act_missing"),
    ):
        assert _admit(claims) == ("denied", 403)

    # a Run that is not running now admits nothing, and keeps its session
    for status in ("queued", "action_required", "pending"):
        _set(db, Run, run.id, status=StatusEnum(status))
        assert _admit(good) == ("denied", 403), status
    _set(db, Run, run.id, status=StatusEnum.in_progress)

    # an Action that has ended admits nothing
    from src.api.entities_api.services.actions_service import ActionService

    ActionService().update_action_status(
        action.id,
        validator.ActionUpdate(status="completed"),
        harness_epoch_id=session.epoch_id,
    )
    assert _admit(good) == ("denied", 403)

    # a Run whose snapshot does not declare the tool admits nothing
    fresh = _admission_bundle(db, make)
    _set(db, Run, fresh.run.id, tools=[])
    assert _admit(_claims(fresh.run.id, fresh.session.epoch_id, fresh.action.id)) == (
        "denied",
        403,
    )

    # a thread that its Run's owner does not own admits nothing
    stranger = make.user()
    moved = _admission_bundle(db, make)
    _set(db, type(moved.thread), moved.thread.id, owner_id=stranger.id)
    assert _admit(_claims(moved.run.id, moved.session.epoch_id, moved.action.id)) == (
        "denied",
        403,
    )


@pytest.mark.invariant("INV-COD-05")
@pytest.mark.invariant("PI-16")
@pytest.mark.parametrize(
    "ending, reason",
    [("cancelled", "cancelled"), ("completed", "run_ended"), ("failed", "run_ended")],
)
def test_a_run_that_ended_refuses_its_calls_and_closes_their_session(
    db, make, ending, reason
):
    from projectdavid_orm.enums import StatusEnum

    bundle = _admission_bundle(db, make)
    _set(db, Run, bundle.run.id, status=StatusEnum(ending))
    claims = _claims(bundle.run.id, bundle.session.epoch_id, bundle.action.id)
    assert _admit(claims) == (
        "closed",
        {"run_id": bundle.run.id, "attempt_id": None, "reason": reason},
    )


@pytest.mark.invariant("INV-COD-05")
@pytest.mark.invariant("PI-16")
def test_a_superseded_attempt_executes_nothing_and_its_session_closes(db, make):
    bundle = _admission_bundle(db, make)
    lost = bundle.session
    _set(
        db,
        RunExecutionEpoch,
        lost.epoch_id,
        last_seen_at=int(time.time()) - lease.stall_seconds() - 5,
    )
    taken = asyncio.run(open_session(bundle.run.id, budget=200))
    assert taken.superseded_attempt_id == lost.epoch_id

    # the lost worker's call names its own attempt: refused, and its session is closed
    claims = _claims(bundle.run.id, lost.epoch_id, bundle.action.id)
    assert _admit(claims) == (
        "closed",
        {
            "run_id": bundle.run.id,
            "attempt_id": lost.epoch_id,
            "reason": "attempt_superseded",
        },
    )
    # the newer attempt's own call is admitted
    from projectdavid_orm.enums import StatusEnum

    _set(db, Run, bundle.run.id, status=StatusEnum.in_progress)
    newer = _open_action(bundle, taken.session, "terminal", "call_b")
    admitted = _admit(_claims(bundle.run.id, taken.session.epoch_id, newer.id))
    assert admitted["attempt_id"] == taken.session.epoch_id


@pytest.mark.invariant("INV-COD-04")
@pytest.mark.invariant("INV-COD-05")
def test_an_owner_under_erasure_gets_no_call_and_their_sessions_close(db, make):
    bundle = _admission_bundle(db, make)
    make.receipt(bundle.owner, "pending")
    claims = _claims(bundle.run.id, bundle.session.epoch_id, bundle.action.id)
    assert _admit(claims) == (
        "closed",
        {"run_id": bundle.run.id, "attempt_id": None, "reason": "erasure"},
    )


@pytest.mark.invariant("PI-16")
def test_the_sandbox_is_told_to_close_a_runs_sessions_once_its_end_commits(
    db, make, sandbox
):
    from src.api.entities_api.services.runs_service import RunService

    coding = _bundle(db, make)
    plain = _bundle(db, make, declared=False)
    service = RunService()
    service.update_run_status(coding.run.id, "in_progress")
    service.update_run_status(plain.run.id, "in_progress")
    assert sandbox.closed == []

    service.update_run_status(coding.run.id, "cancelled")
    service.update_run_status(plain.run.id, "completed")
    assert sandbox.closed == [(coding.run.id, "cancelled", None)]

    other = _bundle(db, make)
    service.update_run_status(other.run.id, "in_progress")
    service.update_run_status(other.run.id, "completed")
    assert sandbox.closed[-1] == (other.run.id, "run_ended", None)


@pytest.mark.invariant("PI-16")
@pytest.mark.invariant("INV-COD-05")
def test_a_takeover_closes_the_lost_attempts_sessions_before_it_runs(
    db, make, sandbox, no_pause
):
    bundle = _bundle(db, make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _set(
        db,
        RunExecutionEpoch,
        lost.epoch_id,
        last_seen_at=int(time.time()) - lease.stall_seconds() - 5,
    )

    frames, run, engine = _play(
        db, bundle, [("call", "terminal", {"command": "true"}), ("answer",)]
    )

    assert sandbox.closed[0] == (bundle.run.id, "attempt_superseded", lost.epoch_id)
    # the new attempt's call ran under the new attempt
    (call,) = sandbox.default.calls
    assert call.claims["attempt_id"] != lost.epoch_id
    assert isinstance(call.admitted, dict)


@pytest.mark.invariant("INV-COD-05")
def test_a_call_is_admitted_after_its_worker_left_the_run_waiting_for_the_answers(
    db, make, sandbox, no_pause, monkeypatch
):
    """Every worker ends a turn with calls by leaving the Run ``action_required`` (GAP-56)."""
    from projectdavid_common.validation import StatusEnum

    from src.api.entities_api.services.runs_service import RunService

    written: list = []
    write = RunService.update_run_status

    def recorded(self, run_id, new_status, **kwargs):
        written.append(new_status)
        return write(self, run_id, new_status, **kwargs)

    monkeypatch.setattr(RunService, "update_run_status", recorded)
    before: list = []

    def answer(tool, arguments):
        # the Run's status writes when the sandbox asked Core to admit the call
        before.append(list(written))
        yield from _ok(tool, arguments)

    double = sandbox(answer=answer)
    bundle = _bundle(db, make)
    frames, run, engine = _play(
        db,
        bundle,
        [
            (
                "calls",
                [
                    ("terminal", {"command": "make"}),
                    ("file_editor", {"command": "view", "path": "/workspace/a.py"}),
                ],
            ),
            ("answer",),
        ],
    )

    # both calls of the turn were admitted, although the worker had left the Run waiting for
    # their answers: before each call, its attempt put the Run back in progress
    assert [isinstance(call.admitted, dict) for call in double.calls] == [True, True]
    assert before[0][-2:] == [
        StatusEnum.pending_action.value,
        StatusEnum.in_progress.value,
    ]
    assert before[1][-1] == StatusEnum.in_progress.value
    actions = [db.get(Action, call.claims["action_id"]) for call in double.calls]
    assert [action.status for action in actions] == ["completed", "completed"]
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told == ["hello\n[exit code: 0]", "     1\tprint('hi')\n"]
    assert _status(run) == "completed"


# --- INV-COD-27: approve mode, each change waits for its owner's yes ------------------------------


def _approve_play(db, bundle, script, decide, monkeypatch, *, seconds=30):
    """Play ``script`` in approve mode, the owner deciding each call that waits.

    ``decide(frame)`` returns ``approve``, ``decline`` or None (no decision: the wait runs out,
    after ``seconds``). Before the decision, what Core holds of the waiting call is noted:
    the Run's status, the Action's status and result, and Core's answer to a token for it.
    """
    from src.api.entities_api.services import coding_approval

    monkeypatch.setattr(
        coding_approval, "approval_seconds", lambda environ=None: seconds
    )
    waiting: list = []

    def on_frame(frame):
        if frame.get("type") != "coding_approval":
            return
        db.expire_all()
        action = db.get(Action, frame["action_id"])
        epoch = db.execute(
            select(RunExecutionEpoch)
            .where(RunExecutionEpoch.run_id == bundle.run.id)
            .order_by(RunExecutionEpoch.epoch_number.desc())
            .limit(1)
        ).scalar_one()
        waiting.append(
            SimpleNamespace(
                frame=frame,
                run_status=_status(db.get(Run, bundle.run.id)),
                action_status=action.status,
                result=dict(action.result or {}),
                admitted=_admit(_claims(bundle.run.id, epoch.id, action.id)),
            )
        )
        decision = decide(frame)
        if decision is not None:
            told = coding_approval.decide(action.id, bundle.owner.id, decision)
            waiting[-1].decided = told

    frames, run, engine = _play(db, bundle, script, on_frame=on_frame)
    return frames, run, waiting


@pytest.mark.invariant("INV-COD-27")
def test_an_approve_mode_call_waits_for_its_owners_yes_and_then_runs_as_in_build_mode(
    db, make, sandbox, no_pause, monkeypatch
):
    from src.api.entities_api.services import coding_approval

    double = sandbox()
    bundle = _bundle(db, make, mode="approve")
    command = f"rm -rf build/{COMMAND_CANARY}"
    frames, run, waiting = _approve_play(
        db,
        bundle,
        [
            (
                "calls",
                [
                    ("file_editor", {"command": "view", "path": "/workspace/a.py"}),
                    ("terminal", {"command": command}),
                ],
            ),
            ("answer",),
        ],
        lambda frame: "approve",
        monkeypatch,
    )

    # the view ran at once; the command waited, alone, for its owner's yes
    (wait,) = waiting
    assert [call.tool for call in double.calls] == ["file_editor", "terminal"]
    view, shell = [db.get(Action, call.claims["action_id"]) for call in double.calls]
    assert wait.frame["action_id"] == shell.id
    coding = _coding_frames(frames)
    kinds = [f["type"] for f in coding]
    assert kinds.count("coding_approval") == 1
    asked = kinds.index("coding_approval")
    assert coding[asked - 1]["type"] == "coding_call"
    assert coding[asked - 1]["action_id"] == shell.id
    assert coding[asked - 1]["mode"] == "approve"
    # the frame tells its owner what the call would do, and how long it waits
    assert {
        key: wait.frame[key]
        for key in ("run_id", "action_id", "tool", "operation", "command", "seconds")
    } == {
        "run_id": run.id,
        "action_id": shell.id,
        "tool": "terminal",
        "operation": "command",
        "command": command,
        "seconds": 30,
    }
    # while it waited, the Run waited for its client, the call was marked as waiting, and
    # Core refused the call
    assert wait.run_status == "action_required"
    assert wait.action_status == "pending"
    assert wait.result == {"operation": "command", "approval": "required"}
    assert wait.admitted == ("denied", 403)
    assert wait.decided == {"action_id": shell.id, "decision": "approved"}

    # once approved, it ran in a build session, like the view
    assert [call.admitted["mode"] for call in double.calls] == ["build", "build"]
    assert view.status == shell.status == "completed"
    assert "approval" not in view.result
    assert shell.result == {
        "operation": "command",
        "outcome": "ok",
        "exit_code": 0,
        "output_chars": len("hello\n[exit code: 0]"),
        "truncated": False,
        "duration_ms": 7,
        "approval": "approved",
    }
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told == ["     1\tprint('hi')\n", "hello\n[exit code: 0]"]
    assert _status(run) == "completed"

    # the ledger keeps the decision, before the call's end, and none of its content
    events = _events(db, run.id)
    decided = [e for e in events if e.event_type == v.CODING_CALL_DECIDED]
    assert [e.details for e in decided] == [
        {"tool_name": "terminal", "outcome": "approved", "operation": "command"}
    ]
    assert decided[0].action_id_snapshot == shell.id
    finished = [e.id for e in events if e.event_type == v.CODING_CALL_FINISHED]
    assert finished[0] < decided[0].id < finished[1]
    assert COMMAND_CANARY not in _stored(db)
    # a decision is taken once
    assert answer(coding_approval.decide, shell.id, bundle.owner.id, "decline") == (
        409,
        coding_approval.TEXT_NOT_WAITING,
    )


@pytest.mark.invariant("INV-COD-27")
@pytest.mark.parametrize("decision", ["decline", None])
def test_a_call_that_is_declined_or_not_decided_in_time_never_runs(
    db, make, sandbox, no_pause, monkeypatch, decision
):
    from projectdavid_common.validation import StatusEnum

    from src.api.entities_api.services import coding_approval
    from src.api.entities_api.services.runs_service import RunService

    written: list = []
    write = RunService.update_run_status

    def recorded(self, run_id, new_status, **kwargs):
        written.append(new_status)
        return write(self, run_id, new_status, **kwargs)

    monkeypatch.setattr(RunService, "update_run_status", recorded)
    double = sandbox()
    bundle = _bundle(db, make, mode="approve")
    path = f"/workspace/{PATH_CANARY}.py"
    frames, run, waiting = _approve_play(
        db,
        bundle,
        [
            (
                "call",
                "file_editor",
                {"command": "create", "path": path, "file_text": CONTENT_CANARY},
            ),
            ("answer",),
        ],
        lambda frame: decision,
        monkeypatch,
        seconds=0 if decision is None else 30,
    )

    outcome = "declined" if decision else "expired"
    (wait,) = waiting
    # the frame showed the change it would make
    assert wait.frame["path"] == path and wait.frame["file_text"] == CONTENT_CANARY
    # nothing reached the sandbox
    assert double.calls == []
    action = db.get(Action, wait.frame["action_id"])
    assert action.status == ("cancelled" if decision else "expired")
    assert action.result == {
        "operation": "create",
        "outcome": outcome,
        "output_chars": 0,
        "truncated": False,
        "duration_ms": 0,
        "approval": outcome,
    }
    # the model is told in fixed words, and the Run goes on
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told == [
        (
            coding_approval.TEXT_DECLINED
            if decision
            else coding_approval.TEXT_NOT_DECIDED
        )
    ]
    result = next(f for f in _coding_frames(frames) if f["type"] == "coding_result")
    assert result["outcome"] == outcome and result["action_id"] == action.id
    assert _status(run) == "completed"
    # the Run waited for its client during the wait only (after the worker left it waiting
    # for the turn's answers), and worked again after it
    first = written.index(StatusEnum.pending_action.value)
    assert written[first : first + 3] == [
        StatusEnum.pending_action.value,
        StatusEnum.pending_action.value,
        StatusEnum.in_progress.value,
    ]
    assert written[-1] == StatusEnum.completed.value
    events = _events(db, run.id)
    assert [
        e.details["outcome"] for e in events if e.event_type == v.CODING_CALL_FINISHED
    ] == [outcome]
    assert [e.details for e in events if e.event_type == v.CODING_CALL_DECIDED] == (
        [{"tool_name": "file_editor", "outcome": "declined", "operation": "create"}]
        if decision
        else []
    )
    stored = _stored(db)
    assert CONTENT_CANARY not in stored and PATH_CANARY not in stored
    # a decision after the end of the wait changes nothing
    assert answer(coding_approval.decide, action.id, bundle.owner.id, "approve") == (
        409,
        coding_approval.TEXT_NOT_WAITING,
    )


#: A call for each text that an owner decides on, without that text.
SHOWN_TEXTS = [
    ("terminal", "command", {}),
    ("file_editor", "path", {"command": "undo_edit"}),
    ("file_editor", "file_text", {"command": "create", "path": "/workspace/a"}),
    ("file_editor", "old_str", {"command": "str_replace", "path": "/workspace/a"}),
    ("file_editor", "new_str", {"command": "insert", "path": "/workspace/a"}),
]


@pytest.mark.invariant("INV-COD-27")
@pytest.mark.parametrize(
    "tool, name, more", SHOWN_TEXTS, ids=[t[1] for t in SHOWN_TEXTS]
)
def test_an_owner_is_shown_all_of_a_call_or_is_not_asked_and_nothing_runs(
    db, make, sandbox, no_pause, monkeypatch, tool, name, more
):
    """A yes runs the whole call, so none may hold a part that its owner was not shown."""
    from src.api.entities_api.services import coding_approval

    # what the operator lets an output take bounds nothing that an owner decides on
    monkeypatch.setenv("CODING_MAX_OUTPUT_CHARS", "200")
    double = sandbox()
    bundle = _bundle(db, make, mode="approve")
    middle = 30_000 // 2 - len(CONTENT_CANARY)
    whole = f"{'a' * middle}{CONTENT_CANARY}".ljust(30_000, "b")
    long, fits = ({**more, name: text} for text in (whole + "c", whole))
    frames, run, waiting = _approve_play(
        db,
        bundle,
        [("call", tool, long), ("call", tool, fits), ("answer",)],
        lambda frame: "approve",
        monkeypatch,
    )

    # the longer one was asked about by nobody and never reached the sandbox
    (wait,), (ran,) = waiting, double.calls
    assert (ran.tool, ran.arguments) == (tool, fits)
    assert wait.frame["action_id"] == ran.claims["action_id"]
    # the one that was asked about was shown whole, where the call is named as well
    assert wait.frame[name] == whole
    first, second = [f for f in _coding_frames(frames) if f["type"] == "coding_call"]
    assert second["action_id"] == wait.frame["action_id"]
    if name in second:
        assert second[name] == whole and len(first[name]) < 5_000
    # why it was not run is told to the model, with the way on, and to whoever follows the Run
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told[0] == coding_approval.TEXT_TOO_LONG != told[1]
    assert "more than 30,000 characters" in told[0] and "smaller calls" in told[0]
    call, output, result = [
        f for f in _coding_frames(frames) if f["action_id"] == first["action_id"]
    ]
    assert (call["type"], output["type"]) == ("coding_call", "coding_output")
    assert output["content"] == told[0][:200]
    assert (result["type"], result["outcome"]) == ("coding_result", "refused")
    action = db.get(Action, first["action_id"])
    assert (action.status, action.result) == (
        "completed",
        {
            "operation": wait.frame["operation"],
            "outcome": "refused",
            "output_chars": 0,
            "truncated": False,
            "duration_ms": 0,
        },
    )
    assert _status(run) == "completed" and CONTENT_CANARY not in _stored(db)


@pytest.mark.invariant("INV-COD-27")
def test_a_yes_is_for_the_shell_in_which_the_last_command_ran(
    db, make, sandbox, no_pause, monkeypatch
):
    """The sandbox is told after which command another one was written, and it finds that shell
    gone: nothing behind it in the same reply is asked about, and what the model writes after it
    was told is for the new shell."""
    from src.api.entities_api.services import coding_approval

    gone = coding_approval.TEXT_OTHER_SESSION

    def answer(tool, arguments):
        if arguments["command"] == "rm -rf ./*":
            yield _result(gone, outcome="refused", rest=gone, session_opened=True)
        else:
            yield _result("[exit code: 0]", exit_code=0)

    double = sandbox(answer=answer)
    bundle = _bundle(db, make, mode="approve")
    steps = [["cd build"], ["rm -rf ./*", "make", "y"], ["cd build && rm *"], ["make"]]
    script = [
        (
            "calls",
            [("terminal", {"command": each, "is_input": each == "y"}) for each in step],
        )
        for step in steps
    ]
    frames, run, waiting = _approve_play(
        db, bundle, [*script, ("answer",)], lambda frame: "approve", monkeypatch
    )
    assert _status(run) == "completed"
    asked = [wait.frame["command"] for wait in waiting]
    assert asked == ["cd build", "rm -rf ./*", "cd build && rm *", "make"]
    assert [call.arguments["command"] for call in double.calls] == asked
    ids = [call.claims["action_id"] for call in double.calls]
    # each names the command before it, but the first one and the one that knows of the new shell
    assert [call.follows for call in double.calls] == [None, ids[0], None, ids[2]]

    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told[1:4] == [f"{coding_tool.TEXT_NEW_SESSION}\n{gone}", gone, gone]
    assert "Make the call again if it still fits" in gone
    results = [f for f in _coding_frames(frames) if f["type"] == "coding_result"]
    assert [f["outcome"] for f in results] == ["ok"] + ["refused"] * 3 + ["ok"] * 2
    assert [f.get("new_session") for f in results] == [None, True] + [None] * 4
    # who follows the Run reads why
    shown = [f for f in _coding_frames(frames) if f["type"] == "coding_output"]
    assert [f["content"] for f in shown] == [gone] * 3
    kept = [
        action.result.get("approval")
        for action in db.query(Action)
        .filter(Action.run_id == run.id, Action.tool_name == "terminal")
        .order_by(Action.turn_index, Action.triggered_at)
    ]
    assert kept == ["approved"] * 2 + [None] * 2 + ["approved"] * 2


@pytest.mark.invariant("INV-COD-27")
def test_nothing_behind_a_command_that_ends_the_shell_is_asked_about(
    db, make, sandbox, no_pause, monkeypatch
):
    """The model wrote the rest of its reply for the shell that this command ended."""
    from src.api.entities_api.services import coding_approval

    gone = coding_approval.TEXT_OTHER_SHELL

    def answer(tool, arguments):
        ended = {"new_shell": True} if arguments["command"] == "exit" else {}
        yield _result("[exit code: 0]", exit_code=0, **ended)

    double = sandbox(answer=answer)
    bundle = _bundle(db, make, mode="approve")
    steps = [["exit", "rm -rf ./*", "make"], ["make"]]
    script = [
        ("calls", [("terminal", {"command": each}) for each in step]) for step in steps
    ]
    frames, run, waiting = _approve_play(
        db, bundle, [*script, ("answer",)], lambda frame: "approve", monkeypatch
    )
    assert _status(run) == "completed"
    assert [wait.frame["command"] for wait in waiting] == ["exit", "make"]
    ids = [call.claims["action_id"] for call in double.calls]
    # the next reply's command names the one that ended the shell: the model has read of it
    assert [call.follows for call in double.calls] == [None, ids[0]]
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told[1:3] == [gone, gone]
    results = [f for f in _coding_frames(frames) if f["type"] == "coding_result"]
    assert [f["outcome"] for f in results] == ["ok", "refused", "refused", "ok"]
    first = (
        db.query(Action)
        .filter(Action.run_id == run.id, Action.tool_name == "terminal")
        .order_by(Action.turn_index, Action.triggered_at)
        .first()
    )
    assert first.result["new_shell"] is True


RAN, NOT_RUN = {"outcome": "ok"}, {"outcome": "refused"}
OPENED = {"new_session": True}
# the call's answer is where the model reads that its shell is a new one
MOVED = {"new_shell": True}


@pytest.mark.invariant("INV-COD-27")
@pytest.mark.parametrize(
    "calls, shell, gone",
    [
        ([], None, False),
        ([(1, "command", RAN)], 0, False),
        ([(1, "input", RAN), (2, "reset", RAN)], 1, False),
        # what ran in no shell leaves the last one as it is
        (
            [(1, "command", RAN)]
            + [
                (2, "command", {"outcome": outcome})
                for outcome in ("refused", "declined", "expired")
            ]
            + [(3, name, RAN) for name in ("view", "create", "check", "plan")],
            0,
            False,
        ),
        # the model has read that the shell is a new one, and has run nothing there
        ([(1, "command", RAN), (2, "view", {**RAN, **OPENED})], None, False),
        ([(1, "command", RAN), (2, "check", {**RAN, **OPENED})], None, False),
        ([(1, "command", RAN), (2, "command", {**NOT_RUN, **OPENED})], None, False),
        # or has, in whatever order calls of the same second are read
        ([(1, "command", RAN), (2, "command", {**RAN, **OPENED})], 1, False),
        ([(1, "view", {**RAN, **OPENED}), (1, "command", RAN)], 1, False),
        ([(1, "command", RAN), (1, "view", {**RAN, **OPENED})], 0, False),
        # a call that failed says nothing of the shell, and a lost worker's shell is gone
        ([(1, "command", RAN), (2, "command", {"outcome": "failed"})], 0, False),
        ([(1, "command", RAN), (2, "command", {"outcome": "unknown"})], 1, False),
        # the command stands behind others in its reply, whose answers the model has not read
        ([(9, "command", RAN)], 0, False),
        ([(1, "command", RAN), (9, "command", RAN)], 1, False),
        ([(1, "command", RAN), (9, "command", {"outcome": "failed"})], 0, False),
        ([(1, "command", RAN), (9, "view", {**RAN, **OPENED})], 0, True),
        ([(1, "command", RAN), (9, "command", {**NOT_RUN, **OPENED})], 0, True),
        ([(9, "command", RAN), (9, "command", {**NOT_RUN, **OPENED})], 0, True),
        # what it knew was a new shell already
        ([(9, "view", {**RAN, **OPENED})], None, False),
        ([(9, "view", {**RAN, **OPENED}), (9, "command", RAN)], 1, False),
        ([(9, "command", RAN), (9, "view", {**RAN, **OPENED})], 0, False),
        ([(9, "command", {**RAN, **OPENED})], 0, False),
        # a call of this reply had the shell replaced: the model has not read of it
        ([(9, "command", {**RAN, **MOVED})], 0, "replaced"),
        ([(1, "command", RAN), (9, "command", {**NOT_RUN, **MOVED})], 0, "replaced"),
        ([(9, "command", {**NOT_RUN, **MOVED}), (9, "command", RAN)], 1, "replaced"),
        # in a reply before this one it has read of it
        ([(1, "command", {**RAN, **MOVED})], 0, False),
        ([(1, "command", RAN), (2, "command", {**NOT_RUN, **MOVED})], 0, False),
        ([(1, "command", {**RAN, **MOVED}), (9, "command", RAN)], 1, False),
    ],
)
def test_which_shell_a_command_was_written_for(db, make, calls, shell, gone):
    from src.api.entities_api.services import coding_approval

    bundle, other = _bundle(db, make), _bundle(db, make)
    actions = []
    for turn, operation, result in calls:
        action = make.action(bundle.run)
        action.tool_name = {"plan": v.CODING_CHECK, "view": "file_editor"}.get(
            operation, "file_editor" if operation == "create" else "terminal"
        )
        action.function_args, action.result = {"operation": operation}, result
        action.turn_index = turn
        # two calls of one turn can have the same second
        action.triggered_at = datetime(2026, 1, 1, 0, turn)
        actions.append(action)
    another = make.action(other.run)
    another.tool_name, another.function_args = "terminal", {"operation": "command"}
    another.result, another.turn_index = RAN, 8
    db.commit()
    known = None if shell is None else actions[shell].id
    why = {
        False: None,
        True: coding_approval.TEXT_OTHER_SESSION,
        "replaced": coding_approval.TEXT_OTHER_SHELL,
    }[gone]
    assert coding_approval.written_for(bundle.run.id, 9) == (known, why)


@pytest.mark.invariant("INV-COD-27")
def test_a_long_call_runs_where_nobody_decides_on_it(
    db, make, sandbox, no_pause, monkeypatch
):
    monkeypatch.setenv("CODING_MAX_OUTPUT_CHARS", "200")
    double = sandbox()
    calls = [(tool, {**more, name: "x" * 30_001}) for tool, name, more in SHOWN_TEXTS]
    script = [*(("call", *call) for call in calls), ("answer",)]
    frames, _, _ = _play(db, _bundle(db, make), script)
    assert [(call.tool, call.arguments) for call in double.calls] == calls
    # and what the stream shows of it has the bound of an output, or of a path
    shown = [f for f in _coding_frames(frames) if f["type"] == "coding_call"]
    command, path = shown[:2]
    assert len(command["command"]) < 250 and len(path["path"]) < 4_200
    assert "characters omitted" in command["command"]
    assert "characters omitted" in path["path"]


@pytest.mark.invariant("INV-COD-27")
def test_a_run_cancelled_while_its_call_waits_stops_waiting_and_runs_nothing(
    db, make, sandbox, no_pause, monkeypatch
):
    from projectdavid_orm.enums import StatusEnum

    from src.api.entities_api.services import coding_approval

    double = sandbox()
    bundle = _bundle(db, make, mode="approve")
    cancelled: list = []

    def cancel(frame):
        _set(db, Run, bundle.run.id, status=StatusEnum.cancelled)
        cancelled.append(time.monotonic())
        return None

    with pytest.raises(asyncio.CancelledError):
        _approve_play(
            db,
            bundle,
            [("call", "terminal", {"command": "make"}), ("answer",)],
            cancel,
            monkeypatch,
            seconds=5,
        )
    # the engine stopped at once, not when the wait ran out, and nothing ran
    assert time.monotonic() - cancelled[0] < 4
    assert double.calls == []
    db.expire_all()
    (action,) = db.execute(
        select(Action).where(Action.run_id == bundle.run.id)
    ).scalars()
    assert action.result == {"operation": "command", "approval": "required"}
    assert _status(db.get(Run, bundle.run.id)) == "cancelled"
    # and its call can no longer be approved
    assert answer(coding_approval.decide, action.id, bundle.owner.id, "approve") == (
        409,
        coding_approval.TEXT_NOT_WAITING,
    )


@pytest.mark.invariant("INV-COD-27")
@pytest.mark.invariant("INV-COD-05")
def test_core_admits_an_approve_mode_call_only_once_its_owner_said_yes(db, make):
    from src.api.entities_api.services.actions_service import ActionService

    bundle = _admission_bundle(db, make, mode="approve")
    run, session, action = bundle.run, bundle.session, bundle.action
    claims = _claims(run.id, session.epoch_id, action.id)
    service = ActionService()

    def approval(state):
        service.update_action_status(
            action.id,
            validator.ActionUpdate(
                status="pending",
                result={"operation": "command", "approval": state},
            ),
            harness_epoch_id=session.epoch_id,
        )

    # a command without a yes, waiting, declined or expired, never reaches its session
    assert _admit(claims) == ("denied", 403)
    for state in ("required", "declined", "expired"):
        approval(state)
        assert _admit(claims) == ("denied", 403), state
    # with its owner's yes, it runs in a build session: the sandbox knows plan and build only
    approval("approved")
    admitted = _admit(claims)
    assert admitted["action_id"] == action.id and admitted["mode"] == "build"

    # a view needs no yes
    view = service.create_action(
        validator.ActionCreate(
            tool_name="file_editor",
            run_id=run.id,
            tool_call_id="call_view",
            function_args={"operation": "view"},
        ),
        harness_epoch_id=session.epoch_id,
    )
    assert _admit(_claims(run.id, session.epoch_id, view.id))["mode"] == "build"

    # and build mode asks for none
    built = _admission_bundle(db, make)
    assert (
        _admit(_claims(built.run.id, built.session.epoch_id, built.action.id))["mode"]
        == "build"
    )


def _waiting_call(db, make, *, mode="approve"):
    """An approve-mode Run whose attempt waits for its owner's decision on a command."""
    from src.api.entities_api.services.actions_service import ActionService

    bundle = _admission_bundle(db, make, mode=mode)
    ActionService().update_action_status(
        bundle.action.id,
        validator.ActionUpdate(
            status="pending", result={"operation": "command", "approval": "required"}
        ),
        harness_epoch_id=bundle.session.epoch_id,
    )
    return bundle


@pytest.mark.invariant("INV-COD-27")
def test_only_the_runs_owner_decides_a_waiting_call_once_and_the_ledger_keeps_it(
    db, make
):
    actions_router = importlib.import_module(
        "src.api.entities_api.routers.actions_router"
    )
    from src.api.entities_api.services import coding_approval

    def decide(action_id, caller, decision="approve"):
        return answer(
            actions_router.decide_coding_call,
            action_id,
            actions_router.CodingDecision(decision=decision),
            auth_key=principal(caller.id),
            asked=(action_id,),
        )

    bundle = _waiting_call(db, make)
    action = bundle.action
    not_found = (404, coding_approval.TEXT_NOT_FOUND)
    # another tenant is told what a missing call tells
    assert decide(action.id, make.user()) == not_found
    assert decide("act_missing", bundle.owner) == not_found
    # the owner decides, once
    assert decide(action.id, bundle.owner) == (
        None,
        {"action_id": action.id, "decision": "approved"},
    )
    db.expire_all()
    assert coding_approval.state(db.get(Action, action.id)) == "approved"
    assert decide(action.id, bundle.owner, "decline") == (
        409,
        coding_approval.TEXT_NOT_WAITING,
    )
    events = [
        e for e in _events(db, bundle.run.id) if e.event_type == v.CODING_CALL_DECIDED
    ]
    assert [(e.action_id_snapshot, e.details) for e in events] == [
        (
            action.id,
            {"tool_name": "terminal", "outcome": "approved", "operation": "command"},
        )
    ]

    # only a call that waits is decided: not one of a build-mode Run, not one that does not
    # wait, not one of a Run that ended
    forged = _waiting_call(db, make, mode="build")
    assert decide(forged.action.id, forged.owner) == (
        409,
        coding_approval.TEXT_NOT_WAITING,
    )
    idle = _admission_bundle(db, make, mode="approve")
    assert decide(idle.action.id, idle.owner) == (409, coding_approval.TEXT_NOT_WAITING)
    ended = _waiting_call(db, make)
    from projectdavid_orm.enums import StatusEnum

    _set(db, Run, ended.run.id, status=StatusEnum.cancelled)
    assert decide(ended.action.id, ended.owner) == (
        409,
        coding_approval.TEXT_NOT_WAITING,
    )
    # nor a call whose Action has ended, nor a function of the Run that is not a coding call,
    # whatever their results say
    over = _waiting_call(db, make)
    _set(db, Action, over.action.id, status="failed")
    assert decide(over.action.id, over.owner) == (409, coding_approval.TEXT_NOT_WAITING)
    from src.api.entities_api.services.actions_service import ActionService

    function = _open_action(over, over.session, "get_weather", "call_w")
    ActionService().update_action_status(
        function.id,
        validator.ActionUpdate(status="pending", result={"approval": "required"}),
        harness_epoch_id=over.session.epoch_id,
    )
    assert decide(function.id, over.owner) == (409, coding_approval.TEXT_NOT_WAITING)
    # an owner under erasure decides nothing
    erased = _waiting_call(db, make)
    make.receipt(erased.owner, "pending")
    assert decide(erased.action.id, erased.owner)[0] == 409
    db.expire_all()
    assert coding_approval.state(db.get(Action, erased.action.id)) == "required"

    # the end of a wait that ran out and a decision cannot both win
    late = _waiting_call(db, make)
    assert coding_approval.close_wait(late.action.id) == "expired"
    assert decide(late.action.id, late.owner) == (409, coding_approval.TEXT_NOT_WAITING)
    early = _waiting_call(db, make)
    assert decide(early.action.id, early.owner, "decline")[0] is None
    assert coding_approval.close_wait(early.action.id) == "declined"
    db.expire_all()
    assert coding_approval.state(db.get(Action, early.action.id)) == "declined"


@pytest.mark.invariant("INV-COD-27")
def test_a_coding_call_is_never_a_clients_to_run_or_to_write(db, make):
    actions_router = importlib.import_module(
        "src.api.entities_api.routers.actions_router"
    )
    from src.api.entities_api.services import actions_service

    bundle = _waiting_call(db, make)
    owner = principal(bundle.owner.id)
    # the call that waits is not handed to a client's tool runner
    assert (
        actions_service.ActionService().get_pending_actions(
            bundle.run.id, user_id=bundle.owner.id
        )
        == []
    )
    assert answer(
        actions_router.get_pending_actions, bundle.run.id, auth_key=owner
    ) == (None, [])
    # and its owner can neither write it nor delete it: approving takes the decision route
    approved = validator.ActionUpdate(
        status="pending", result={"operation": "command", "approval": "approved"}
    )
    refused = (409, actions_service.TEXT_CODING_CALL)
    assert (
        answer(
            actions_router.update_action_status,
            bundle.action.id,
            approved,
            auth_key=owner,
        )
        == refused
    )
    assert (
        answer(actions_router.delete_action, bundle.action.id, auth_key=owner)
        == refused
    )
    db.expire_all()
    assert db.get(Action, bundle.action.id).result == {
        "operation": "command",
        "approval": "required",
    }


@pytest.mark.invariant("INV-COD-27")
@pytest.mark.invariant("INV-COD-09")
def test_approve_mode_offers_builds_tools_and_says_each_change_waits(db, make):
    from src.api.entities_api.services import coding_approval

    bundle = _bundle(db, make, mode="approve")
    coding = coding_tool.run_declaration(bundle.run)
    assert coding["mode"] == "approve"
    system = _context(db, bundle, coding=coding)[0]
    offered = _offered(system)
    assert offered["file_editor"]["parameters"]["properties"]["command"]["enum"] == [
        "view",
        "create",
        "str_replace",
        "insert",
        "undo_edit",
    ]
    assert "approve mode" in system["content"]
    assert "runs only after the user approves it" in system["content"]

    # the wait is bounded: ten minutes unless the operator says otherwise, within its bounds
    seconds = coding_approval.approval_seconds
    assert seconds({}) == 600
    assert seconds({"CODING_APPROVAL_SECONDS": "90"}) == 90
    assert seconds({"CODING_APPROVAL_SECONDS": "1"}) == 10
    assert seconds({"CODING_APPROVAL_SECONDS": "86400"}) == 3600
    assert seconds({"CODING_APPROVAL_SECONDS": "soon"}) == 600


# --- PI-20: the owner's messages to a coding Run that works (steering) ----------------------------

STEER_CANARY = "canary-steer-3c7e"


class _Queue:
    """Redis as the steering queue uses it: lists under keys, with their expiry."""

    def __init__(self):
        self.lists: dict = {}
        self.ttl: dict = {}
        self.down = False

    def check(self):
        if self.down:
            from redis.exceptions import ConnectionError as RedisConnectionError

            raise RedisConnectionError("the queue is down")

    def llen(self, key):
        self.check()
        return len(self.lists.get(key, []))

    def delete(self, *keys):
        self.check()
        for key in keys:
            self.lists.pop(key, None)
            self.ttl.pop(key, None)

    def pipeline(self, transaction=True):
        assert transaction
        return _QueuePipe(self)


class _QueuePipe:
    def __init__(self, store):
        self.store = store
        self.ops: list = []

    def __getattr__(self, name):
        def queued(*args):
            self.ops.append((name, args))
            return self

        return queued

    def execute(self):
        self.store.check()
        lists, results = self.store.lists, []
        for name, (key, *rest) in self.ops:
            if name == "rpush":
                lists.setdefault(key, []).extend(rest)
                results.append(len(lists[key]))
            elif name == "lpush":
                for value in rest:
                    lists.setdefault(key, []).insert(0, value)
                results.append(len(lists[key]))
            elif name == "expire":
                self.store.ttl[key] = rest[0]
                results.append(True)
            elif name == "lrange":
                results.append([value.encode() for value in lists.get(key, [])])
            elif name == "delete":
                results.append(int(lists.pop(key, None) is not None))
                self.store.ttl.pop(key, None)
            else:
                raise AssertionError(name)
        return results


@pytest.fixture
def steering_queue(monkeypatch):
    """The steering queue in memory, in place of Redis."""
    from src.api.entities_api.services import coding_steering

    queue = _Queue()
    monkeypatch.setattr(coding_steering, "redis_client", lambda: queue)
    return queue


def _thread_messages(db, thread_id):
    db.expire_all()
    return (
        db.query(Message)
        .filter(Message.thread_id == thread_id)
        .order_by(Message.sequence_no)
        .all()
    )


def _waiting(queue, owner_id, run_id):
    from src.api.entities_api.services import coding_steering

    key = coding_steering.queue_key(owner_id, run_id)
    return [json.loads(value)["content"] for value in queue.lists.get(key, [])]


@pytest.mark.invariant("PI-20")
def test_the_owners_messages_are_taken_in_after_the_turns_tool_results_and_before_its_next_call(
    db, make, sandbox, no_pause, steering_queue
):
    from src.api.entities_api.services import coding_steering

    sandbox()
    bundle = _bundle(db, make)
    sent: list = []
    seen: dict = {}

    def on_frame(frame):
        # while the turn's first call runs, the owner sends two messages
        if frame.get("type") == "coding_call" and not sent:
            for text in (f"use pytest {STEER_CANARY}", "and keep the old API"):
                sent.append(coding_steering.send(bundle.owner.id, bundle.run.id, text))

    def on_turn(n):
        seen[n] = [(m.role, m.content) for m in _thread_messages(db, bundle.thread.id)]

    frames, run, _ = _play(
        db,
        bundle,
        [
            (
                "calls",
                [
                    ("terminal", {"command": "echo hi"}),
                    ("file_editor", {"command": "view", "path": "/workspace/a.py"}),
                ],
            ),
            ("answer",),
        ],
        on_frame=on_frame,
        on_turn=on_turn,
    )

    assert [(s["run_id"], s["waiting"]) for s in sent] == [(run.id, 1), (run.id, 2)]
    ids = [s["id"] for s in sent]
    assert all(i.startswith("steer_") for i in ids) and len(set(ids)) == 2
    # the first model call saw nothing of them; the next saw them after every tool result of
    # the turn, in the order they were sent
    assert seen[1] == []
    assert seen[2] == [
        ("tool", "hello\n[exit code: 0]"),
        ("tool", "     1\tprint('hi')\n"),
        ("user", f"use pytest {STEER_CANARY}"),
        ("user", "and keep the old API"),
    ]
    taken = [m for m in _thread_messages(db, bundle.thread.id) if m.role == "user"]
    assert [(m.run_id, m.meta_data) for m in taken] == [
        (run.id, {coding_steering.METADATA_KEY: {"id": ids[0]}}),
        (run.id, {coding_steering.METADATA_KEY: {"id": ids[1]}}),
    ]
    # the owner's stream says which messages were taken in, between the turn's results and the
    # next turn's reply
    kinds = [f["type"] for f in frames]
    (steering,) = [f for f in frames if f["type"] == "coding_steering"]
    assert steering == {
        "type": "coding_steering",
        "run_id": run.id,
        "action_id": None,
        "status": "taken",
        "ids": ids,
    }
    at = frames.index(steering)
    assert max(i for i, k in enumerate(kinds) if k == "coding_result") < at
    assert at < kinds.index("content")
    # the ledger records the turn and how many, between the turn's checkpoint and the next
    # turn, never their text; nothing waits any more
    events = _events(db, run.id)
    (record,) = [e for e in events if e.event_type == v.CODING_STEERING_TAKEN]
    assert record.details == {"turn": 1, "steering_messages": 2}
    order = [e.event_type for e in events]
    position = order.index(v.CODING_STEERING_TAKEN)
    assert order[position - 1] == v.CHECKPOINT
    assert v.TURN_STARTED in order[position + 1 :]
    assert STEER_CANARY not in repr([(e.event_type, e.details) for e in events])
    assert steering_queue.lists == {}
    assert _status(run) == "completed"


@pytest.mark.invariant("PI-20")
def test_messages_that_no_boundary_took_in_are_named_when_the_run_ends_and_dropped(
    db, make, sandbox, no_pause, steering_queue
):
    from projectdavid_orm.enums import StatusEnum

    from src.api.entities_api.services import coding_steering

    sandbox()
    bundle = _bundle(db, make)
    sent: list = []

    def on_frame(frame):
        # the owner writes while the model writes its last answer: no boundary follows
        if frame.get("type") == "content" and not sent:
            sent.append(
                coding_steering.send(
                    bundle.owner.id, bundle.run.id, f"one more thing {STEER_CANARY}"
                )
            )

    frames, run, _ = _play(
        db,
        bundle,
        [("call", "terminal", {"command": "echo hi"}), ("answer",)],
        on_frame=on_frame,
    )
    assert _status(run) == "completed"
    assert [f for f in frames if f["type"] == "coding_steering"] == [
        {
            "type": "coding_steering",
            "run_id": run.id,
            "action_id": None,
            "status": "left",
            "ids": [sent[0]["id"]],
        }
    ]
    # it never reached the thread or the ledger, nothing waits, and a Run that ended takes
    # no more
    assert [m.role for m in _thread_messages(db, bundle.thread.id)] == [
        "tool",
        "assistant",
    ]
    assert v.CODING_STEERING_TAKEN not in [e.event_type for e in _events(db, run.id)]
    assert steering_queue.lists == {}
    assert answer(coding_steering.send, bundle.owner.id, run.id, "late") == (
        409,
        coding_steering.TEXT_NOT_WORKING,
    )

    # a Run that is cancelled while a message waits takes it nowhere and drops it
    other = _bundle(db, make)

    def cancel(frame):
        if frame.get("type") == "coding_result":
            coding_steering.send(other.owner.id, other.run.id, "stop there")
            _set(db, Run, other.run.id, status=StatusEnum.cancelled)

    with pytest.raises(asyncio.CancelledError):
        _play(
            db,
            other,
            [("call", "terminal", {"command": "echo hi"}), ("answer",)],
            on_frame=cancel,
        )
    assert [m.role for m in _thread_messages(db, other.thread.id)] == ["tool"]
    assert steering_queue.lists == {}


@pytest.mark.invariant("PI-20")
def test_only_the_owner_of_a_coding_run_that_has_not_ended_sends_it_messages(
    db, make, steering_queue
):
    from projectdavid_orm.enums import StatusEnum
    from pydantic import ValidationError

    from src.api.entities_api.services import coding_steering

    runs_router = importlib.import_module("src.api.entities_api.routers.runs_router")

    def steer(run_id, caller, content="look at the tests first"):
        return answer(
            runs_router.steer_run,
            run_id,
            runs_router.SteeringMessage(content=content),
            auth_key=principal(caller.id),
            asked=(run_id,),
        )

    bundle = _bundle(db, make)
    run = bundle.run
    not_found = (404, coding_steering.TEXT_NOT_FOUND)
    # another tenant is told what a missing Run tells
    assert steer(run.id, make.user()) == not_found
    assert steer("run_missing", bundle.owner) == not_found
    assert steering_queue.lists == {}
    # the owner's message waits under the owner's key, for an hour at most
    told, sent = steer(run.id, bundle.owner)
    assert told is None
    assert sent["run_id"] == run.id and sent["waiting"] == 1
    key = coding_steering.queue_key(bundle.owner.id, run.id)
    assert list(steering_queue.lists) == [key]
    assert key.startswith(f"coding:steering:{bundle.owner.id}:")
    assert steering_queue.ttl[key] == 3600
    # eight wait at most
    for n in range(2, 9):
        assert steer(run.id, bundle.owner)[1]["waiting"] == n
    assert steer(run.id, bundle.owner) == (409, coding_steering.TEXT_FULL)
    assert len(steering_queue.lists[key]) == 8
    # a Run that does not declare the coding tool, or that has ended, takes none
    plain = _bundle(db, make, declared=False)
    assert steer(plain.run.id, plain.owner) == (409, coding_steering.TEXT_NOT_WORKING)
    for status in (StatusEnum.completed, StatusEnum.failed, StatusEnum.cancelled):
        ended = _bundle(db, make)
        _set(db, Run, ended.run.id, status=status)
        assert steer(ended.run.id, ended.owner) == (
            409,
            coding_steering.TEXT_NOT_WORKING,
        )
    # an owner under erasure sends nothing
    erased = _bundle(db, make)
    make.receipt(erased.owner, "pending")
    assert steer(erased.run.id, erased.owner)[0] == 409
    assert list(steering_queue.lists) == [key]
    # a queue that cannot be reached is said to be unavailable
    steering_queue.down = True
    reachable = _bundle(db, make)
    assert steer(reachable.run.id, reachable.owner) == (
        503,
        coding_steering.TEXT_UNAVAILABLE,
    )
    # the body is a message of text alone, not blank and not longer than 8192 characters
    for body in (
        {"content": ""},
        {"content": "  \n "},
        {"content": "x" * 8193},
        {"content": "x", "role": "system"},
    ):
        with pytest.raises(ValidationError):
            runs_router.SteeringMessage(**body)
    assert runs_router.SteeringMessage(content="x" * 8192).content == "x" * 8192


@pytest.mark.invariant("PI-20")
def test_a_superseded_attempt_takes_no_message_in_and_leaves_them_for_the_current_one(
    db, make, steering_queue
):
    from projectdavid_orm.enums import StatusEnum

    from src.api.entities_api.harness.errors import HarnessFenced
    from src.api.entities_api.services import coding_steering

    bundle = _admission_bundle(db, make)
    lost = bundle.session
    _set(
        db,
        RunExecutionEpoch,
        lost.epoch_id,
        last_seen_at=int(time.time()) - lease.stall_seconds() - 5,
    )
    current = asyncio.run(open_session(bundle.run.id, budget=200)).session
    _set(db, Run, bundle.run.id, status=StatusEnum.in_progress)
    first = coding_steering.send(bundle.owner.id, bundle.run.id, "first")
    second = coding_steering.send(bundle.owner.id, bundle.run.id, "second")
    engine = type("ScriptedEngine", (_engine_class(),), {"script": [], "played": []})(
        assistant_id=bundle.assistant.id,
        thread_id=bundle.thread.id,
        assistant_cache_service=_Cache(True),
        assistant_config={"agent_mode": True},
    )
    engine.assistant_id = bundle.assistant.id

    # the lost worker's boundary writes nothing and leaves both, in order, for the current one
    with pytest.raises(HarnessFenced):
        asyncio.run(engine._take_in_steering(lost, bundle.run.id, bundle.thread.id, 3))
    assert [m.role for m in _thread_messages(db, bundle.thread.id)] == []
    assert v.CODING_STEERING_TAKEN not in [
        e.event_type for e in _events(db, bundle.run.id)
    ]
    assert _waiting(steering_queue, bundle.owner.id, bundle.run.id) == [
        "first",
        "second",
    ]
    # the attempt that holds the Run takes them in
    frame = asyncio.run(
        engine._take_in_steering(current, bundle.run.id, bundle.thread.id, 3)
    )
    assert json.loads(frame) == {
        "type": "coding_steering",
        "run_id": bundle.run.id,
        "action_id": None,
        "status": "taken",
        "ids": [first["id"], second["id"]],
    }
    assert [(m.role, m.content) for m in _thread_messages(db, bundle.thread.id)] == [
        ("user", "first"),
        ("user", "second"),
    ]
    (record,) = [
        e for e in _events(db, bundle.run.id) if e.event_type == v.CODING_STEERING_TAKEN
    ]
    assert record.epoch_id == current.epoch_id
    assert record.details == {"turn": 3, "steering_messages": 2}


@pytest.mark.invariant("PI-20")
@pytest.mark.parametrize(
    "failure", ["a_database_that_fails", "a_run_that_is_cancelled"]
)
def test_a_take_in_that_fails_for_any_reason_leaves_the_messages_for_the_next_boundary(
    db, make, steering_queue, failure
):
    from src.api.entities_api.services import coding_steering

    bundle = _admission_bundle(db, make)
    first = coding_steering.send(bundle.owner.id, bundle.run.id, "first")
    second = coding_steering.send(bundle.owner.id, bundle.run.id, "second")
    engine = type("ScriptedEngine", (_engine_class(),), {"script": [], "played": []})(
        assistant_id=bundle.assistant.id,
        thread_id=bundle.thread.id,
        assistant_cache_service=_Cache(True),
        assistant_config={"agent_mode": True},
    )
    engine.assistant_id = bundle.assistant.id

    error = (
        RuntimeError("canary-database-failure")
        if failure == "a_database_that_fails"
        else asyncio.CancelledError()
    )

    async def fails(rows, turn):
        raise error

    broken = SimpleNamespace(owner_id=bundle.owner.id, take_in=fails)
    # The write fails, and the failure goes on: the messages are put back, in their order,
    # and nothing was written.
    with pytest.raises(type(error)):
        asyncio.run(
            engine._take_in_steering(broken, bundle.run.id, bundle.thread.id, 3)
        )
    assert [m.role for m in _thread_messages(db, bundle.thread.id)] == []
    assert _waiting(steering_queue, bundle.owner.id, bundle.run.id) == [
        "first",
        "second",
    ]
    # The next boundary takes them in, once and in their order.
    frame = asyncio.run(
        engine._take_in_steering(bundle.session, bundle.run.id, bundle.thread.id, 4)
    )
    assert json.loads(frame)["status"] == "taken"
    assert json.loads(frame)["ids"] == [first["id"], second["id"]]
    assert [(m.role, m.content) for m in _thread_messages(db, bundle.thread.id)] == [
        ("user", "first"),
        ("user", "second"),
    ]
    assert _waiting(steering_queue, bundle.owner.id, bundle.run.id) == []


@pytest.mark.invariant("PI-20")
@pytest.mark.invariant("INV-COD-12")
def test_a_message_taken_in_is_never_the_task_or_the_runs_request(db, make):
    from src.api.entities_api.services import coding_condensation as condensation
    from src.api.entities_api.services import coding_steering
    from src.api.entities_api.services.message_service import MessageService

    bundle = _bundle(db, make)
    thread, run = bundle.thread, bundle.run
    marker = {coding_steering.METADATA_KEY: {"id": "steer_x"}}

    def stored(role, content, *, run_id=None, meta=None, **extra):
        message = Message(
            id=f"message_{len(_thread_messages(db, thread.id))}_{role}",
            thread_id=thread.id,
            role=role,
            content=content,
            created_at=int(time.time()),
            object="thread.message",
            run_id=run_id,
            meta_data=meta or {},
            **extra,
        )
        db.add(message)
        db.commit()
        return message.id

    task = stored("user", "write the parser")
    stored("assistant", "Done.")
    # a client's message cannot pass for one that a Run took in, whatever its metadata says
    request = stored("user", "now add tests", meta=marker)
    stored(
        "assistant",
        "",
        tool_calls=[
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "terminal", "arguments": '{"command": "ls"}'},
            }
        ],
    )
    stored("tool", "a.py", tool_call_id="call_1")
    steered = stored("user", "use pytest", run_id=run.id, meta=marker)

    rows = MessageService().get_identified_messages_internal(thread.id)
    flags = {message_id: steering for message_id, _, _, steering, *_ in rows}
    assert [flags[message_id] for message_id in (task, request, steered)] == [
        False,
        False,
        True,
    ]
    items = [
        condensation.Item(message_id, role, payload, steering=steering)
        for message_id, role, payload, steering, *_ in rows
    ]
    conversation = condensation.Conversation(items, condensation.State())
    ids = [item.id for item in items]
    # the task and the Run's request stay what they were; the message that the Run took in
    # is an ordinary message of the conversation
    assert ids[conversation.first] == task
    assert ids[conversation.request] == request
    assert [ids[p] for p in conversation.head] == [task, request]


@pytest.mark.invariant("PI-20")
def test_an_owners_erasure_removes_the_messages_that_wait_for_their_runs(
    db, make, monkeypatch
):
    from src.api.entities_api.services import account_erasure, coding_steering

    owner, other = make.user(), make.user()
    keys = {
        coding_steering.queue_key(owner.id, "run_a"): ["a"],
        coding_steering.queue_key(owner.id, "run_b"): ["b"],
        coding_steering.queue_key(other.id, "run_c"): ["c"],
    }

    class _Keys:
        """Redis as account erasure uses it, holding the queues above."""

        def scan_iter(self, match, count):
            import fnmatch

            return iter([key for key in list(keys) if fnmatch.fnmatchcase(key, match)])

        def delete(self, *names):
            for name in names:
                keys.pop(name, None)

        # The fence of a thread's history, which this account has none of.
        def rpush(self, *args):
            pass

        def expire(self, *args):
            pass

        def close(self):
            pass

    monkeypatch.setattr(
        account_erasure,
        "Redis",
        SimpleNamespace(from_url=lambda *args, **kwargs: _Keys()),
    )
    monkeypatch.setattr(account_erasure, "require_sandbox_drain", lambda user_id: None)
    from unittest.mock import Mock

    account_erasure.erase_user(Mock(), owner.id)
    assert list(keys) == [coding_steering.queue_key(other.id, "run_c")]


# --- PI-21: a coding Run that keeps running when its stream closes -------------------------------


def _order(entry_id):
    base, number = str(entry_id).split("-")
    return int(base), int(number)


class _Streams:
    """Redis as the Runs' frame buffers use it: streams under keys, with their expiry.

    A transaction runs every command it queued, and then raises the first error, as Redis does.
    """

    def __init__(self):
        self.entries: dict = {}
        self.ttl: dict = {}
        self.down = False
        # The frames whose write is lost, as a lost connection loses a write.
        self.lose: set = set()
        self._waiters: list = []

    def check(self):
        if self.down:
            from redis.exceptions import ConnectionError as RedisConnectionError

            raise RedisConnectionError("the buffer is down")

    def pipeline(self, transaction=True):
        assert transaction
        return _StreamsPipe(self)

    def apply(self, ops):
        from redis.exceptions import ConnectionError as RedisConnectionError
        from redis.exceptions import ResponseError

        self.check()
        for name, args, kwargs in ops:
            number = _order(kwargs["id"])[1] if name == "xadd" else None
            if number in self.lose and "f" in args[1]:
                self.lose.discard(number)
                raise RedisConnectionError("the write was lost")
        errors = []
        for name, args, kwargs in ops:
            key = args[0]
            if name == "delete":
                self.entries.pop(key, None)
                self.ttl.pop(key, None)
            elif name == "xadd":
                stream = self.entries.setdefault(key, [])
                if stream and _order(kwargs["id"]) <= _order(stream[-1][0]):
                    errors.append(ResponseError("The ID specified in XADD is smaller"))
                    continue
                stream.append((kwargs["id"], dict(args[1])))
            elif name == "xtrim":
                # Exactly, never by whole nodes of the stream.
                assert kwargs["approximate"] is False
                least = _order(kwargs["minid"])
                self.entries[key] = [
                    e for e in self.entries.get(key, []) if _order(e[0]) >= least
                ]
            elif name == "pexpire":
                if key in self.entries:
                    self.ttl[key] = args[1]
            else:
                raise AssertionError(name)
        for waiter in self._waiters:
            if not waiter.done():
                waiter.set_result(None)
        self._waiters.clear()
        if errors:
            raise errors[0]

    def ids(self, key):
        return [entry_id for entry_id, _ in self.entries.get(key, [])]

    async def xrange(self, key, count=None):
        self.check()
        return list(self.entries.get(key, [])[:count])

    async def xread(self, streams, count=None, block=None):
        self.check()
        ((key, cursor),) = streams.items()
        while True:
            found = [
                e for e in self.entries.get(key, []) if _order(e[0]) > _order(cursor)
            ]
            if found:
                return [[key, found[:count]]]
            waiter = asyncio.get_running_loop().create_future()
            self._waiters.append(waiter)
            try:
                await asyncio.wait_for(waiter, block / 1000)
            except asyncio.TimeoutError:
                return []


class _StreamsPipe:
    def __init__(self, store):
        self.store = store
        self.ops: list = []

    def __getattr__(self, name):
        def queued(*args, **kwargs):
            self.ops.append((name, args, kwargs))
            return self

        return queued

    async def execute(self):
        self.store.apply(self.ops)


@pytest.fixture
def frame_store(monkeypatch):
    """The Runs' frame buffers in memory, in place of Redis. A follower waits a tenth of a second
    at a time, and looks at the Run's attempt after two waits without a frame."""
    from src.api.entities_api.services import coding_frames

    store = _Streams()
    monkeypatch.setattr(coding_frames, "redis_client", lambda: store)
    monkeypatch.setattr(coding_frames, "_KEPT", set())
    monkeypatch.setattr(coding_frames, "_HELD", Counter())
    monkeypatch.setattr(coding_frames, "BLOCK_MILLISECONDS", 100)
    monkeypatch.setattr(coding_frames, "IDLE_SECONDS", 0.2)
    return store


class _GatedSandbox(_Sandbox):
    """The sandbox double whose n-th call waits until the test opens its gate."""

    def __init__(self, gate_at, **kwargs):
        super().__init__(**kwargs)
        self.gate_at = gate_at
        self.gate = asyncio.Event()
        self.reached = asyncio.Event()

    async def stream_call(self, token, tool, arguments, follows=None):
        if len(self.calls) + 1 == self.gate_at:
            self.reached.set()
            await self.gate.wait()
        async for message in super().stream_call(token, tool, arguments, follows):
            yield message


SCRIPT_TWO_CALLS = [
    ("call", "terminal", {"command": "ls"}),
    ("call", "terminal", {"command": "pytest -x"}),
    ("answer",),
]


def _route(monkeypatch, db, bundle, script, **request):
    """The completions route over the scripted engine; returns (engine, ask)."""
    from unittest.mock import MagicMock

    from redis import Redis

    from src.api.entities_api.services.api_key_service import ApiKeyService

    inference_router = importlib.import_module(
        "src.api.entities_api.routers.inference_router"
    )
    attrs = {"script": list(script), "played": [], "on_turn": None}
    engine = type("ScriptedEngine", (_engine_class(),), attrs)(
        assistant_id=bundle.assistant.id,
        thread_id=bundle.thread.id,
        assistant_cache_service=_Cache(True),
        assistant_config={"agent_mode": True},
    )
    engine.assistant_id = bundle.assistant.id
    engine.stub_config = _AssistantConfig([DECLARED], agent_mode=True)

    class Selector:
        def __init__(self, arbiter):
            pass

        def select_provider(self, model_id):
            return engine, "model-x"

    async def no_provider_key(**kwargs):
        return None

    monkeypatch.setattr(inference_router, "InferenceArbiter", lambda redis: None)
    monkeypatch.setattr(inference_router, "InferenceProviderSelector", Selector)
    monkeypatch.setattr(inference_router, "_resolve_provider_api_key", no_provider_key)
    key = ApiKeyService(db).create_key(bundle.owner.id)[0]
    fields = {
        "model": "invariant/scripted-model",
        "thread_id": bundle.thread.id,
        "message_id": "message_any",
        "run_id": bundle.run.id,
        "assistant_id": bundle.assistant.id,
        "stream": True,
        "keep_running": True,
    }
    fields.update(request)

    def ask():
        body = inference_router.StatefulCompletionRequest(**fields)
        return inference_router.completions(
            body, redis=MagicMock(spec=Redis), project_api_key=key
        )

    return engine, ask


def _frame_ids(texts):
    return [
        found[1]
        for found in (re.match(r"id: (\d+-\d+)\n", text) for text in texts)
        if found
    ]


def _numbers(ids):
    return [int(entry_id.split("-")[1]) for entry_id in ids]


def _datas(texts):
    """What each text carries after its id: the SSE data line(s) of the frame."""
    return [re.sub(r"^id: \S+\n", "", text) for text in texts]


@pytest.mark.invariant("PI-21", "INV-HRN-06")
def test_a_coding_run_streamed_to_keep_running_goes_on_when_its_stream_closes(
    db, make, sandbox, no_pause, frame_store, monkeypatch
):
    from src.api.entities_api.services import coding_frames
    from src.api.entities_api.services import request_activity as activity

    bundle = _bundle(db, make)
    gated = _GatedSandbox(gate_at=2)
    monkeypatch.setattr(coding_tool, "stream_call", gated.stream_call)
    engine, ask = _route(monkeypatch, db, bundle, SCRIPT_TWO_CALLS)
    key = coding_frames.frames_key(bundle.owner.id, bundle.run.id)
    seen: dict = {}

    async def go():
        # The request runs inside its own activity, as the API's middleware runs it.
        request = activity._RequestActivity(activity.request_activity)
        token = activity._current_request.set(request)
        try:
            response = await ask()
            # As if the buffer's hour had run out: each frame written gives it another.
            frame_store.ttl[key] = -1
            reader, read = response.body_iterator, []
            async for text in reader:
                read.append(text)
                if '"coding_result"' in text:
                    break
            # The client goes away, and with it the request.
            await reader.aclose()
        finally:
            activity.request_activity._close(request)
            activity._current_request.reset(token)
        await gated.reached.wait()
        # The Run goes on in a task of its own, counted as its owner's activity.
        db.expire_all()
        seen["while"] = (
            _status(db.get(Run, bundle.run.id)),
            [task.done() for task in coding_frames._KEPT],
            activity.request_activity.active_count(bundle.owner.id),
            frame_store.ttl[key],
        )
        gated.gate.set()
        await asyncio.wait_for(coding_frames.kept_runs(), 30)
        seen["after"] = activity.request_activity.active_count(bundle.owner.id)
        seen["read"] = read
        # The owner follows the Run's buffer after the last frame they read.
        followed = await coding_frames.follow(
            bundle.owner.id, bundle.run.id, _frame_ids(read)[-1]
        )
        seen["followed"] = [text async for text in followed]
        # From the start, the follower gets every frame of the stream, in order.
        whole = await coding_frames.follow(bundle.owner.id, bundle.run.id, None)
        seen["whole"] = [text async for text in whole]

    asyncio.run(asyncio.wait_for(go(), 60))

    assert seen["while"] == ("in_progress", [False], 1, 3600 * 1000)
    assert seen["after"] == 0
    db.expire_all()
    assert _status(db.get(Run, bundle.run.id)) == "completed"
    assert len(engine.played) == 3
    assert [call.arguments["command"] for call in gated.calls] == ["ls", "pytest -x"]
    assert all(isinstance(call.admitted, dict) for call in gated.calls)
    # Each frame read carries its id: the stream's, numbered from 1.
    read_ids = _frame_ids(seen["read"])
    assert len(read_ids) == len(seen["read"])
    assert _numbers(read_ids) == list(range(1, len(read_ids) + 1))
    # The follower gets the rest, to the stream's end, and nothing it had read.
    followed_ids = _frame_ids(seen["followed"])
    assert len(followed_ids) == len(seen["followed"])
    assert _numbers(followed_ids) == list(
        range(len(read_ids) + 1, len(read_ids) + 1 + len(followed_ids))
    )
    assert _datas(seen["followed"])[-1] == "data: [DONE]\n\n"
    assert any('"coding_result"' in text for text in seen["followed"])
    assert seen["whole"] == seen["read"] + seen["followed"]
    # The buffer holds the stream's start, its frames and its end, and expires soon after.
    numbers = _numbers(frame_store.ids(key))
    assert numbers == list(range(0, len(read_ids) + len(followed_ids) + 2))
    assert frame_store.entries[key][0][1] == {"start": "1"}
    assert frame_store.entries[key][-1][1] == {"end": "1"}
    assert frame_store.ttl[key] == 600 * 1000
    assert key == f"coding:frames:{bundle.owner.id}:{bundle.run.id}"


@pytest.mark.invariant("PI-21", "INV-HRN-06")
def test_only_a_streamed_coding_run_keeps_running_and_any_other_is_cancelled_when_its_stream_closes(
    db, make, sandbox, no_pause, frame_store, monkeypatch
):
    from src.api.entities_api.services import coding_frames

    def refused(bundle, **request):
        _, ask = _route(monkeypatch, db, bundle, SCRIPT_TWO_CALLS, **request)
        return answer(ask, asked=(bundle.run.id,))

    # A Run that does not stream, or that is not a coding Run, does not keep running.
    assert refused(_bundle(db, make), stream=False) == (
        422,
        coding_frames.TEXT_NEEDS_STREAM,
    )
    assert refused(_bundle(db, make, declared=False)) == (
        422,
        coding_frames.TEXT_CODING_ONLY,
    )
    assert refused(_bundle(db, make, agent_mode=False)) == (
        422,
        coding_frames.TEXT_CODING_ONLY,
    )
    # Another tenant's Run answers as a missing one, whatever the request asks.
    bundle = _bundle(db, make)
    stranger = make.user()
    _, ask = _route(monkeypatch, db, bundle, SCRIPT_TWO_CALLS)
    from src.api.entities_api.services.api_key_service import ApiKeyService

    stranger_key = ApiKeyService(db).create_key(stranger.id)[0]
    inference_router = importlib.import_module(
        "src.api.entities_api.routers.inference_router"
    )

    def foreign():
        body = inference_router.StatefulCompletionRequest(
            model="invariant/scripted-model",
            thread_id=bundle.thread.id,
            message_id="message_any",
            run_id=bundle.run.id,
            assistant_id=bundle.assistant.id,
            stream=True,
            keep_running=True,
        )
        return inference_router.completions(
            body, redis=None, project_api_key=stranger_key
        )

    assert answer(foreign, asked=(bundle.run.id,)) == (404, "Run not found")
    # While a worker holds the Run, a second stream that would keep running is refused, and
    # nothing runs and nothing is written.
    held = _bundle(db, make)
    asyncio.run(open_session(held.run.id, budget=200))
    engine, ask = _route(monkeypatch, db, held, SCRIPT_TWO_CALLS)
    assert answer(ask, asked=(held.run.id,)) == (409, coding_frames.TEXT_RUNNING)
    assert engine.played == []
    # A buffer that cannot be opened: refused, and nothing runs.
    frame_store.down = True
    down = _bundle(db, make)
    engine, ask = _route(monkeypatch, db, down, SCRIPT_TWO_CALLS)
    assert answer(ask, asked=(down.run.id,)) == (503, coding_frames.TEXT_UNAVAILABLE)
    assert engine.played == []
    assert frame_store.entries == {}
    frame_store.down = False

    # A coding Run streamed without keep_running is cancelled when its stream closes, and has
    # no buffer (INV-HRN-06).
    plain = _bundle(db, make)
    gated = _GatedSandbox(gate_at=2)
    monkeypatch.setattr(coding_tool, "stream_call", gated.stream_call)
    engine, ask = _route(monkeypatch, db, plain, SCRIPT_TWO_CALLS, keep_running=False)

    async def go():
        response = await ask()
        reader = response.body_iterator
        async for text in reader:
            assert not text.startswith("id:")
            if '"coding_result"' in text:
                break
        await reader.aclose()

    asyncio.run(asyncio.wait_for(go(), 60))
    db.expire_all()
    assert _status(db.get(Run, plain.run.id)) == "cancelled"
    assert len(gated.calls) == 1
    assert frame_store.entries == {}


@pytest.mark.invariant("PI-21")
def test_the_owners_cancel_and_the_processs_stop_end_a_run_that_keeps_running(
    db, make, sandbox, no_pause, frame_store, monkeypatch
):
    from src.api.entities_api.app import create_app
    from src.api.entities_api.services import coding_frames
    from src.api.entities_api.services.runs_service import RunService

    monkeypatch.setattr(coding_frames, "STOP_SECONDS", 5)

    def kept(bundle, stop):
        gated = _GatedSandbox(gate_at=2)
        monkeypatch.setattr(coding_tool, "stream_call", gated.stream_call)
        engine, ask = _route(monkeypatch, db, bundle, SCRIPT_TWO_CALLS)

        async def go():
            response = await ask()
            await response.body_iterator.aclose()
            await gated.reached.wait()
            await stop(gated)
            await asyncio.wait_for(coding_frames.kept_runs(), 15)

        asyncio.run(asyncio.wait_for(go(), 60))
        db.expire_all()
        key = coding_frames.frames_key(bundle.owner.id, bundle.run.id)
        return engine, gated, frame_store.entries[key], frame_store.ttl[key]

    # The owner's cancel: the Run stops at its next step, and its buffer ends.
    cancelled = _bundle(db, make)

    async def owners_cancel(gated):
        await asyncio.to_thread(
            RunService().cancel_run, cancelled.run.id, user_id=cancelled.owner.id
        )
        gated.gate.set()

    engine, gated, entries, ttl = kept(cancelled, owners_cancel)
    assert _status(db.get(Run, cancelled.run.id)) == "cancelled"
    assert len(engine.played) == 2
    assert entries[-1][1] == {"end": "1"} and ttl == 600 * 1000

    # A stop of the process cancels the Runs that keep running in it, as it cancels a Run whose
    # stream is open; the call that ran is ended, and the buffer ends.
    stopped = _bundle(db, make)

    async def process_stop(gated):
        await coding_frames.stop_all()

    engine, gated, entries, ttl = kept(stopped, process_stop)
    assert _status(db.get(Run, stopped.run.id)) == "cancelled"
    assert len(engine.played) == 2
    assert entries[-1][1] == {"end": "1"} and ttl == 600 * 1000
    # The API stops them when its process stops.
    assert coding_frames.stop_all in create_app(init_db=False).router.on_shutdown


@pytest.mark.invariant("INV-RUN-12", "PI-21")
@pytest.mark.parametrize("kind", ["chat", "coding", "coding, kept"])
def test_a_stop_of_core_lets_every_open_reply_end_its_run(
    kind, db, make, sandbox, no_pause, frame_store, monkeypatch
):
    """The server gives the open replies some seconds and then cancels their requests. Once the
    last shutdown handler has returned it cancels all that still goes on, the last steps of a Run
    included."""
    from src.api.entities_api.app import create_app
    from src.api.entities_api.services import request_activity as activity

    coding = kind != "chat"
    bundle = _bundle(db, make, agent_mode=coding, declared=coding)
    script = [("call", "terminal", {"command": "ls"})] * coding + [("hang",)]
    engine, ask = _route(
        monkeypatch, db, bundle, script, keep_running=kind == "coding, kept"
    )
    reached = asyncio.Event()
    engine.on_turn = lambda turn: reached.set() if turn == len(script) else None

    async def app(scope, receive, send):
        await (await ask())(scope, receive, send)

    async def receive():
        await asyncio.Event().wait()  # its client stays

    async def send(message):
        return None

    async def serve():
        scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
        served = activity.RequestActivityMiddleware(app)(scope, receive, send)
        request = asyncio.create_task(served)
        await asyncio.wait_for(reached.wait(), 60)
        request.cancel(msg="Task cancelled, timeout graceful shutdown exceeded")
        for handler in create_app(init_db=False).router.on_shutdown:
            await handler()
        assert request.done()

    asyncio.run(serve())
    db.expire_all()
    assert _status(db.get(Run, bundle.run.id)) == "cancelled"
    actions = db.query(Action).filter(Action.run_id == bundle.run.id).all()
    assert [_status(action) for action in actions] == ["completed"] * coding


@pytest.mark.invariant("INV-RUN-12")
def test_a_stop_of_core_does_not_wait_for_ever(monkeypatch):
    """A request that does not end holds the stop up for its seconds and no longer."""
    from src.api.entities_api.services import coding_frames
    from src.api.entities_api.services import request_activity as activity

    monkeypatch.setattr(coding_frames, "STOP_SECONDS", 0.05)

    async def app(scope, receive, send):
        await asyncio.Event().wait()

    async def serve():
        request = asyncio.create_task(
            activity.RequestActivityMiddleware(app)({"type": "http"}, None, None)
        )
        await asyncio.sleep(0)
        await asyncio.wait_for(coding_frames.stop_all(), 30)
        assert not request.done()
        assert asyncio.all_tasks() == {asyncio.current_task(), request}

    asyncio.run(serve())


@pytest.mark.invariant("INV-RUN-12")
def test_the_api_stops_within_the_time_that_a_container_is_given(code_root):
    """Docker and supervisord both kill what has not ended ten seconds after they asked."""
    from src.api.entities_api.services import coding_frames

    path = code_root / "apps/core/docker/api/supervisord.conf"
    found = configparser.RawConfigParser(inline_comment_prefixes=(";", "#"))
    found.read_string(path.read_text(encoding="utf-8"))
    api = found["program:entities_api"]
    limit = re.search(r"--timeout-graceful-shutdown (\d+)(?!\S)", api["command"])
    assert limit is not None, "without a limit the server waits for every open reply"
    assert int(limit[1]) + coding_frames.STOP_SECONDS <= 8
    assert int(api.get("stopwaitsecs", "10")) == 10


@pytest.mark.invariant("INV-RUN-12")
def test_the_development_example_stops_within_the_same_time():
    """It starts the server itself, so it has to give the limit itself."""
    example = REPO_ROOT / "apps/core/docker-compose.dev.example.yml"
    api = yaml.safe_load(example.read_text(encoding="utf-8"))["services"]["api"]
    command = api["command"]
    assert command[command.index("--timeout-graceful-shutdown") + 1] == "4"


async def _frames(*texts):
    for text in texts:
        yield text


def _data(n, size=0):
    return f'data: {{"type": "content", "content": "frame {n}{"x" * size}"}}\n\n'


def _note(text):
    """The ``coding_stream`` note a follower got in place of frames."""
    assert text.startswith("data: ") and not text.startswith("id:"), text
    return json.loads(text[len("data: ") :])


@pytest.mark.invariant("PI-21")
def test_the_buffer_is_bounded_and_a_follower_is_told_what_it_lost(
    db, make, frame_store, monkeypatch
):
    from src.api.entities_api.services import coding_frames

    owner = make.user().id
    # Run ids of one length, so that a note of a frame's size has one length too.
    run = {name: f"run_{name:x<22}" for name in ("gap", "cap", "slow", "long")}

    async def keep(run_id, texts, read):
        started = await coding_frames.start(owner, run_id, _frames(*texts))
        # The buffer holds the stream's start, for an hour, before any frame.
        assert frame_store.entries[started.key] == [
            (started.frame_id(0), {"start": "1"})
        ]
        assert frame_store.ttl[started.key] == 3600 * 1000
        if not read:
            # A reader that does not read while the Run streams.
            await coding_frames.kept_runs()
        return [text async for text in started.read()]

    def kept(run_id, texts, *, read=True):
        return asyncio.run(asyncio.wait_for(keep(run_id, texts, read), 30))

    async def following(run_id, after):
        followed = await coding_frames.follow(owner, run_id, after)
        return [text async for text in followed]

    def follow(run_id, after=None):
        return asyncio.run(asyncio.wait_for(following(run_id, after), 30))

    # The write of a frame is lost: the Run goes on, and a follower is told of the gap.
    frame_store.lose = {2}
    read = kept(run["gap"], [_data(n) for n in (1, 2, 3)])
    assert _datas(read) == [_data(n) for n in (1, 2, 3)]
    whole = follow(run["gap"])
    assert _datas(whole[:1]) == [_data(1)]
    assert _note(whole[1]) == {
        "type": "coding_stream",
        "run_id": run["gap"],
        "status": "lost",
        "frames": 1,
    }
    assert _datas(whole[2:]) == [_data(3)]
    assert _frame_ids(whole) == _frame_ids(read)[0:1] + _frame_ids(read)[2:]
    assert follow(run["gap"], _frame_ids(read)[0])[1:] == whole[2:]
    assert follow(run["gap"], _frame_ids(read)[-1]) == []

    # The buffer keeps the newest frames within its bytes; a frame too long for it is kept as
    # a note of its size, while the request that started the Run gets it whole.
    monkeypatch.setattr(coding_frames, "MAX_BYTES", 300)
    monkeypatch.setattr(coding_frames, "MAX_FRAME_BYTES", 200)
    texts = [_data(n, 60) for n in range(1, 8)]
    texts[5] = _data(6, 300)
    read = kept(run["cap"], texts)
    assert _datas(read) == texts
    key = coding_frames.frames_key(owner, run["cap"])
    held = [fields.get("f", "") for _, fields in frame_store.entries[key]]
    assert sum(len(text.encode()) for text in held) <= 300
    assert _numbers(frame_store.ids(key)) == [6, 7, 8]
    whole = follow(run["cap"])
    assert _note(whole[0]) == {
        "type": "coding_stream",
        "run_id": run["cap"],
        "status": "lost",
        "frames": 5,
    }
    assert _numbers(_frame_ids(whole[1:])) == [6, 7]
    assert _note(_datas(whole[1:2])[0]) == {
        "type": "coding_stream",
        "run_id": run["cap"],
        "status": "omitted",
        "bytes": len(texts[5].encode()),
    }
    assert _datas(whole[2:]) == [texts[6]]

    # A reader that falls further behind than it may is let go with a note, and follows the
    # buffer instead; the Run went on to its end.
    monkeypatch.setattr(coding_frames, "READER_BYTES", 300)
    read = kept(run["slow"], [_data(n, 60) for n in range(1, 8)], read=False)
    assert [_note(text) for text in read] == [
        {"type": "coding_stream", "run_id": run["slow"], "status": "behind"}
    ]
    key = coding_frames.frames_key(owner, run["slow"])
    assert frame_store.entries[key][-1][1] == {"end": "1"}
    assert _numbers(_frame_ids(follow(run["slow"])[1:])) == [6, 7]
    # A reader that keeps up gets a frame longer than that whole.
    assert _datas(kept(run["long"], [_data(1, 300)])) == [_data(1, 300)]

    # A new stream of the Run replaces its buffer; an id of the stream it replaced tells the
    # follower that frames are gone, how many is not known.
    old = _frame_ids(follow(run["gap"]))
    time.sleep(0.005)
    read = kept(run["gap"], [_data(9)])
    assert follow(run["gap"]) == read and _datas(read) == [_data(9)]
    other = follow(run["gap"], old[-1])
    assert _note(other[0]) == {
        "type": "coding_stream",
        "run_id": run["gap"],
        "status": "lost",
    }
    assert other[1:] == read
    # An after that names no frame is refused; a Run without a buffer has no stream.
    for after in ("5", "x-1", "1-2-3", "-1-2", "1-" + "9" * 21):
        with pytest.raises(HTTPException) as refused:
            follow(run["gap"], after)
        assert (refused.value.status_code, refused.value.detail) == (
            422,
            coding_frames.TEXT_AFTER,
        )
    with pytest.raises(HTTPException) as refused:
        follow("run_missing")
    assert (refused.value.status_code, refused.value.detail) == (
        404,
        coding_frames.TEXT_NO_STREAM,
    )
    frame_store.down = True
    with pytest.raises(HTTPException) as refused:
        follow(run["gap"])
    assert (refused.value.status_code, refused.value.detail) == (
        503,
        coding_frames.TEXT_UNAVAILABLE,
    )


@pytest.mark.invariant("PI-21")
def test_a_frame_looks_only_at_the_frames_that_it_pushes_out_of_the_buffer(
    make, frame_store, monkeypatch
):
    """A long Run's buffer holds many thousands of frames, and the loop that writes each frame
    serves every Run; a frame whose write is lost pushes none out."""
    from src.api.entities_api.services import coding_frames

    looked: list = []

    class Held(coding_frames.deque):
        def __iter__(self):
            for item in super().__iter__():
                looked.append(item)
                yield item

    monkeypatch.setattr(coding_frames, "deque", Held)
    monkeypatch.setattr(coding_frames, "MAX_BYTES", 40_000)
    # Of different sizes: one may push out several frames, or none.
    texts = [_data(number, number * 7 % 31 * 4) for number in range(1, 1201)]
    lost = {300, 900, 1195}
    texts[1194] = _data(1195, 5000)
    frame_store.lose = set(lost)
    owner, run_id = make.user().id, "run_" + "f" * 22

    async def keep():
        started = await coding_frames.start(owner, run_id, _frames(*texts))
        async for _text in started.read():
            pass
        return started.key

    key = asyncio.run(asyncio.wait_for(keep(), 30))
    expected: list = []
    for number, text in enumerate(texts, start=1):
        if number not in lost:
            expected.append((number, text))
            while sum(len(held) for _number, held in expected) > 40_000:
                expected.pop(0)
    assert len(expected) > 250
    assert [
        (_numbers([entry_id])[0], fields["f"])
        for entry_id, fields in frame_store.entries[key]
        if "f" in fields
    ] == expected
    assert len(looked) < 4 * len(texts)


@pytest.mark.invariant("PI-21")
def test_a_follower_is_told_why_a_stream_that_went_quiet_brings_nothing_more(
    db, make, frame_store, monkeypatch
):
    from src.api.entities_api.services import coding_frames

    real_state = coding_frames._lease_state

    def buffer(bundle, *, base=1000):
        key = coding_frames.frames_key(bundle.owner.id, bundle.run.id)
        frame_store.entries[key] = [
            (f"{base}-0", {"start": "1"}),
            (f"{base}-1", {"f": _data(1)}),
        ]
        return key

    def follow(bundle, on_look=None):
        """Follow from the start; ``on_look(n)`` runs at the n-th look at the attempt."""
        looks = []

        def state(run_id):
            looks.append(run_id)
            if on_look is not None:
                on_look(len(looks))
            return real_state(run_id)

        monkeypatch.setattr(coding_frames, "_lease_state", state)

        async def go():
            followed = await coding_frames.follow(bundle.owner.id, bundle.run.id, None)
            return [text async for text in followed]

        return asyncio.run(asyncio.wait_for(go(), 30)), len(looks)

    def told(texts, run_id):
        return _datas(texts[:1]) == [_data(1)] and texts[1:] and _note(texts[-1])

    # The worker that executed the Run was lost: its lease stalled.
    lost = _bundle(db, make)
    buffer(lost)
    opened = asyncio.run(open_session(lost.run.id, budget=200))
    _set(
        db,
        RunExecutionEpoch,
        opened.session.epoch_id,
        last_seen_at=int(time.time()) - lease.stall_seconds() - 5,
    )
    texts, looks = follow(lost)
    assert told(texts, lost.run.id) == {
        "type": "coding_stream",
        "run_id": lost.run.id,
        "status": "worker_lost",
    }
    assert looks == 1

    # The attempt ended without the stream's end: the follower looks twice, a stream's end
    # being written just after its attempt ends, and then is told.
    ended = _bundle(db, make)
    buffer(ended)
    texts, looks = follow(ended)
    assert told(texts, ended.run.id) == {
        "type": "coding_stream",
        "run_id": ended.run.id,
        "status": "ended",
    }
    assert looks == 2
    late = _bundle(db, make)
    key = buffer(late)
    texts, looks = follow(
        late, lambda n: frame_store.entries[key].append(("1000-2", {"end": "1"}))
    )
    assert _datas(texts) == [_data(1)] and looks == 1

    # While its worker holds the Run, a quiet stream is waited for, however long.
    working = _bundle(db, make)
    key = buffer(working)
    asyncio.run(open_session(working.run.id, budget=200))

    def more(n):
        if n == 3:
            frame_store.entries[key] += [
                ("1000-2", {"f": _data(2)}),
                ("1000-3", {"end": "1"}),
            ]

    texts, looks = follow(working, more)
    assert _datas(texts) == [_data(1), _data(2)] and looks == 3

    # The buffer expired, or a newer stream of the Run replaced it.
    for replace in (
        lambda key: frame_store.entries.pop(key),
        lambda key: frame_store.entries.__setitem__(
            key, [("2000-0", {"start": "1"}), ("2000-1", {"f": _data(9)})]
        ),
    ):
        gone = _bundle(db, make)
        key = buffer(gone)
        texts, _ = follow(gone, lambda n: replace(key))
        assert told(texts, gone.run.id) == {
            "type": "coding_stream",
            "run_id": gone.run.id,
            "status": "gone",
        }
    # A newer stream that replaced it while frames were read: told at its first frame.
    newer = _bundle(db, make)
    key = buffer(newer)
    frame_store.entries[key].append(("2000-1", {"f": _data(9)}))
    texts, looks = follow(newer)
    assert told(texts, newer.run.id)["status"] == "gone" and looks == 0


@pytest.mark.invariant("PI-21", "INV-IAM-08")
def test_only_the_runs_owner_follows_its_stream(db, make, frame_store):
    from src.api.entities_api.services import coding_frames

    runs_router = importlib.import_module("src.api.entities_api.routers.runs_router")
    bundle = _bundle(db, make)
    key = coding_frames.frames_key(bundle.owner.id, bundle.run.id)
    frame_store.entries[key] = [
        ("1000-0", {"start": "1"}),
        ("1000-1", {"f": _data(1)}),
        ("1000-2", {"f": _data(2)}),
        ("1000-3", {"end": "1"}),
    ]

    def follow(run_id, caller, after=None, last_event_id=None):
        async def go():
            response = await runs_router.follow_run_stream(
                run_id,
                after=after,
                last_event_id=last_event_id,
                auth_key=principal(caller.id),
            )
            return [text async for text in response.body_iterator]

        return answer(go, asked=(run_id,))

    # Another tenant is told what a missing Run tells, and reads nothing.
    missing = follow("run_missing", bundle.owner)
    assert missing == (404, "Run not found")
    assert follow(bundle.run.id, make.user()) == missing
    # The owner follows after the frame named by the query, or by the header SSE clients send.
    told, texts = follow(bundle.run.id, bundle.owner, after="1000-1")
    assert told is None and texts == [f"id: 1000-2\n{_data(2)}"]
    assert follow(bundle.run.id, bundle.owner, last_event_id="1000-1") == (None, texts)
    assert (
        follow(bundle.run.id, bundle.owner, after="1000-0", last_event_id="1000-1")[1]
        == [f"id: 1000-1\n{_data(1)}"] + texts
    )
    # A Run of the owner's with no buffer has no stream to follow.
    unbuffered = _bundle(db, make)
    assert follow(unbuffered.run.id, unbuffered.owner) == (
        404,
        coding_frames.TEXT_NO_STREAM,
    )


@pytest.mark.invariant("PI-21")
def test_an_owners_erasure_removes_the_buffers_of_their_runs(db, make, monkeypatch):
    from src.api.entities_api.services import account_erasure, coding_frames

    owner, other = make.user(), make.user()
    keys = {
        coding_frames.frames_key(owner.id, "run_a"): ["a"],
        coding_frames.frames_key(owner.id, "run_b"): ["b"],
        coding_frames.frames_key(other.id, "run_c"): ["c"],
    }

    class _Keys:
        """Redis as account erasure uses it, holding the buffers above."""

        def scan_iter(self, match, count):
            import fnmatch

            return iter([key for key in list(keys) if fnmatch.fnmatchcase(key, match)])

        def delete(self, *names):
            for name in names:
                keys.pop(name, None)

        # The fence of a thread's history, which this account has none of.
        def rpush(self, *args):
            pass

        def expire(self, *args):
            pass

        def close(self):
            pass

    monkeypatch.setattr(
        account_erasure,
        "Redis",
        SimpleNamespace(from_url=lambda *args, **kwargs: _Keys()),
    )
    monkeypatch.setattr(account_erasure, "require_sandbox_drain", lambda user_id: None)
    from unittest.mock import Mock

    account_erasure.erase_user(Mock(), owner.id)
    assert list(keys) == [coding_frames.frames_key(other.id, "run_c")]
    # An owner id with Redis's glob characters matches only itself.
    assert (
        coding_frames.owner_pattern("a*b?[c]\\")
        == "coding:frames:a\\*b\\?\\[c\\]\\\\:*"
    )


# --- INV-COD-07: an unknown outcome is never executed again -------------------------------------


@pytest.mark.invariant("INV-COD-07")
def test_a_coding_call_that_a_lost_worker_left_open_is_never_executed_again(
    db, make, sandbox, no_pause
):
    bundle = _bundle(db, make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    left = _open_action(bundle, lost, "terminal", "call_lost", processing=True)
    _set(
        db,
        RunExecutionEpoch,
        lost.epoch_id,
        last_seen_at=int(time.time()) - lease.stall_seconds() - 5,
    )

    frames, run, engine = _play(db, bundle, [("answer",)])

    assert _status(run) == "completed"
    assert sandbox.default.calls == []
    row = db.get(Action, left.id)
    assert row.status == "failed"
    assert row.result == {
        "outcome": "unknown",
        "detail": safe_errors.ACTION_OUTCOME_UNKNOWN,
    }


@pytest.mark.invariant("INV-COD-07")
def test_a_call_the_sandbox_cannot_answer_fails_once_in_fixed_words(
    db, make, sandbox, no_pause
):
    double = sandbox(fail=httpx.ConnectError(f"sandbox at {PATH_CANARY} is down"))
    bundle = _bundle(db, make)
    frames, run, engine = _play(
        db,
        bundle,
        [("call", "terminal", {"command": "make test"}), ("answer",)],
    )

    assert len(double.calls) == 1  # never tried again
    (action,) = db.query(Action).filter(Action.tool_name == "terminal").all()
    assert action.status == "failed"
    assert action.result["outcome"] == "failed"
    (told,) = _tool_messages(db, bundle.thread.id)
    assert told.content == coding_tool.TEXT_UNAVAILABLE
    # nobody knows what the call did, and the look at the change reaches no session either: it is
    # tried once more, and the Run ends with its reply all the same
    assert _status(run) == "completed" and run.last_error is None
    assert _thread_messages(db, bundle.thread.id)[-1].content == "Done."
    looks = db.query(Action).filter(Action.tool_name == v.CODING_CHECK).all()
    assert [look.status for look in looks] == ["failed", "failed"]
    assert PATH_CANARY not in json.dumps(frames)


# --- INV-COD-10 and INV-COD-18: the record keeps facts; the frames go to the stream only ---------


def _edit_answer(tool, arguments):
    if tool == "terminal":
        # the stream gets the output as it comes; the model's view is the result's text
        yield {"type": "output", "data": f"line {FRAME_CANARY}\n" * 40}
        yield _result(
            "the model's view\n[exit code: 1]",
            exit_code=1,
            output_chars=40 * len(f"line {FRAME_CANARY}\n"),
            truncated=True,
            rest=f"tail {FRAME_CANARY}\n",
        )
    else:
        yield _result(
            "     3\tthe edited line\n",
            edit={
                "path": arguments["path"],
                "diff": f"--- a\n+++ b\n-old\n+{EDIT_CANARY}\n" * 30,
            },
        )


@pytest.mark.invariant("INV-COD-10")
@pytest.mark.invariant("INV-COD-18")
def test_the_record_of_a_call_keeps_its_facts_and_the_frames_reach_the_stream_only(
    db, make, sandbox, no_pause, monkeypatch, caplog, capsys
):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("CODING_MAX_OUTPUT_CHARS", "200")
    double = sandbox(answer=_edit_answer)
    bundle = _bundle(db, make)
    path = f"/workspace/{PATH_CANARY}.py"
    frames, run, engine = _play(
        db,
        bundle,
        [
            ("call", "terminal", {"command": f"pytest -k {COMMAND_CANARY}"}),
            (
                "call",
                "file_editor",
                {
                    "command": "str_replace",
                    "path": path,
                    "old_str": "old",
                    "new_str": CONTENT_CANARY,
                },
            ),
            ("answer",),
        ],
    )
    assert _status(run) == "completed" and len(double.calls) == 2
    actions = [db.get(Action, c.claims["action_id"]) for c in double.calls]

    # INV-COD-18: per call, in order: the call, its output, its edit, its result
    coding = _coding_frames(frames)
    kinds = [f["type"] for f in coding]
    first_result = kinds.index("coding_result")
    assert kinds[0] == "coding_call" and set(kinds[1:first_result]) == {"coding_output"}
    assert kinds[first_result + 1 :] == ["coding_call", "coding_edit", "coding_result"]
    for frame in coding:
        assert frame["run_id"] == run.id
        assert frame["action_id"] in {a.id for a in actions}
    call = coding[0]
    assert call["tool"] == "terminal" and call["operation"] == "command"
    assert call["mode"] == "build" and COMMAND_CANARY in call["command"]
    shown = "".join(f["content"] for f in coding if f["type"] == "coding_output")
    assert FRAME_CANARY in shown
    assert len(shown) <= 200  # capped like the model's view
    result = coding[first_result]
    assert result["outcome"] == "ok" and result["exit_code"] == 1
    assert result["truncated"] is True
    edit = next(f for f in coding if f["type"] == "coding_edit")
    assert edit["path"] == path and edit["operation"] == "str_replace"
    assert EDIT_CANARY in edit["diff"] and len(edit["diff"]) <= 200 + 64

    # INV-COD-10: each call is an Action with its operation and facts, nothing else
    assert [a.tool_name for a in actions] == ["terminal", "file_editor"]
    assert [a.function_args for a in actions] == [
        {"operation": "command"},
        {"operation": "str_replace"},
    ]
    assert actions[0].result == {
        "operation": "command",
        "outcome": "ok",
        "exit_code": 1,
        "output_chars": 40 * len(f"line {FRAME_CANARY}\n"),
        "truncated": True,
        "duration_ms": 7,
    }
    finished = [
        e for e in _events(db, run.id) if e.event_type == v.CODING_CALL_FINISHED
    ]
    assert [e.details["tool_name"] for e in finished] == [
        "terminal",
        "file_editor",
        v.CODING_CHECK,  # the platform's own, before the Run may end (INV-COD-41)
    ]
    assert finished[0].details == {
        "tool_name": "terminal",
        "turn": finished[0].details["turn"],
        "operation": "command",
        "outcome": "ok",
        "exit_code": 1,
        "output_chars": 40 * len(f"line {FRAME_CANARY}\n"),
        "duration_ms": 7,
        "truncated": True,
    }

    # the model's view is the thread's tool message (by design); nothing else of a call is kept
    stored = _stored(db)
    for canary in CANARIES:
        assert canary not in stored, canary
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told == ["the model's view\n[exit code: 1]", "     3\tthe edited line\n"]

    # and no log line holds any of it
    printed = capsys.readouterr()
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for canary in CANARIES:
        assert canary not in logged, canary
        assert canary not in printed.out + printed.err, canary


@pytest.mark.invariant("INV-COD-10")
@pytest.mark.invariant("INV-COD-17")
def test_the_session_events_keep_their_facts_and_drop_anything_else(db, make):
    from src.api.entities_api.routers.sandbox_auth_router import (
        CodingEventReport,
        record_coding_session_event,
    )

    admin = make.user(is_admin=True)
    caller = principal(admin.id)
    bundle = _admission_bundle(db, make)

    def report(event_type, details):
        return answer(
            record_coding_session_event,
            CodingEventReport(
                run_id=bundle.run.id,
                attempt_id=bundle.session.epoch_id,
                event_type=event_type,
                details=details,
            ),
            db=db,
            auth_key=caller,
        )

    assert report(
        "coding_session_opened",
        {"mode": "build", "environment": "standard", "path": PATH_CANARY},
    ) == (None, {"recorded": True})
    assert report(
        "coding_session_closed",
        {
            "reason_code": "idle",
            "calls": 3,
            "duration_ms": 900,
            "cpu_seconds": 1.5,
            "error": CONTENT_CANARY,
        },
    ) == (None, {"recorded": True})
    # a session with network keeps its level and the proxy's totals, never a host (phase 2b)
    assert report(
        "coding_session_opened",
        {"mode": "plan", "environment": "standard", "network": "allowlist"},
    ) == (None, {"recorded": True})
    assert report(
        "coding_session_closed",
        {
            "reason_code": "run_ended",
            "network": "allowlist",
            "calls": 2,
            "egress_requests": 7,
            "egress_refused": 2,
            "egress_bytes_in": 5_000_000,
            "egress_bytes_out": 900,
            "hosts": [CONTENT_CANARY],
        },
    ) == (None, {"recorded": True})
    for bad in (
        ("coding_session_opened", {"mode": "root", "environment": "standard"}),
        ("coding_session_opened", {"mode": "build", "environment": "elsewhere"}),
        (
            "coding_session_opened",
            {"mode": "build", "environment": "standard", "network": "open"},
        ),
        ("coding_session_closed", {"reason_code": CONTENT_CANARY}),
        ("coding_session_closed", {"reason_code": "idle", "network": CONTENT_CANARY}),
    ):
        assert report(*bad) == (422, "Invalid coding event.")
    # only an administrator reports
    assert (
        answer(
            record_coding_session_event,
            CodingEventReport(
                run_id=bundle.run.id,
                attempt_id=bundle.session.epoch_id,
                event_type="coding_session_closed",
                details={"reason_code": "idle"},
            ),
            db=db,
            auth_key=principal(bundle.owner.id),
        )[0]
        == 403
    )

    events = [
        e
        for e in _events(db, bundle.run.id)
        if e.event_type in (v.CODING_SESSION_OPENED, v.CODING_SESSION_CLOSED)
    ]
    assert [e.details for e in events] == [
        {"mode": "build", "environment": "standard", "network": "none"},
        {
            "reason_code": "idle",
            "network": "none",
            "calls": 3,
            "duration_ms": 900,
            "cpu_seconds": 1.5,
        },
        {"mode": "plan", "environment": "standard", "network": "allowlist"},
        {
            "reason_code": "run_ended",
            "network": "allowlist",
            "calls": 2,
            "egress_requests": 7,
            "egress_refused": 2,
            "egress_bytes_in": 5_000_000,
            "egress_bytes_out": 900,
        },
    ]
    stored = _stored(db)
    assert PATH_CANARY not in stored and CONTENT_CANARY not in stored


# --- INV-COD-11: a reply cut off by its completion budget executes none of its calls ----------


@pytest.mark.invariant("INV-COD-11")
def test_a_cut_off_reply_executes_none_of_its_calls(db, make, sandbox, no_pause):
    bundle = _bundle(db, make)
    frames, run, engine = _play(
        db,
        bundle,
        [
            (
                "cut",
                "file_editor",
                {"command": "create", "path": "/workspace/big.py", "file_text": "x ="},
            ),
            ("call", "terminal", {"command": "ls"}),
            ("answer",),
        ],
    )

    assert _status(run) == "completed"
    # only the second turn's call reached the sandbox
    assert [c.tool for c in sandbox.default.calls] == ["terminal"]
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told[0] == coding_tool.TEXT_CUT_OFF
    assert [a.tool_name for a in db.query(Action).all()] == [
        "terminal",
        v.CODING_CHECK,  # the platform's own, before the Run may end (INV-COD-41)
    ]
    # the cut-off turn is a turn boundary like any other
    checkpoints = [e for e in _events(db, run.id) if e.event_type == v.CHECKPOINT]
    assert [(c.details["turn"], c.details["outcome"]) for c in checkpoints] == [
        (1, "continue"),
        (2, "continue"),
    ]


@pytest.mark.invariant("INV-COD-11")
def test_a_cut_off_reply_executes_none_of_its_calls_whatever_the_worker(
    db, make, sandbox, no_pause
):
    """GAP-55: the workers that read the stream normaliser themselves pass its last frame on
    instead of keeping the finish reason, which the engine read only where
    ``_provider_deltas`` kept it, so the complete calls of their cut-off replies ran."""
    bundle = _bundle(db, make)
    frames, run, engine = _play(
        db,
        bundle,
        [
            ("cut-passed-on", "terminal", {"command": f"rm -r {PATH_CANARY}"}),
            ("call", "terminal", {"command": "ls"}),
            ("answer",),
        ],
    )

    assert _status(run) == "completed"
    # only the second turn's call reached the sandbox
    assert [c.arguments["command"] for c in sandbox.default.calls] == ["ls"]
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told[0] == coding_tool.TEXT_CUT_OFF
    assert [a.tool_name for a in db.query(Action).all()] == [
        "terminal",
        v.CODING_CHECK,  # the platform's own, before the Run may end (INV-COD-41)
    ]


# --- INV-COD-11 on a stream that requires native tool calls (tasks T055) -------------------------


class _TurnExecution:
    """The execution service of a Run, reduced to what a worker writes to it in one turn."""

    def __init__(self):
        self.statuses: list = []

    async def assert_execution_active(self, run_id):
        return None

    async def update_run_status(self, run_id, status):
        self.statuses.append(status)


def _native(delta, finish=None):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def _native_call(index, call_id, name, arguments):
    function = {"name": name, "arguments": arguments}
    return _native(
        {
            "tool_calls": [
                {
                    "index": index,
                    "id": call_id,
                    "type": "function",
                    "function": function,
                }
            ]
        }
    )


# A reply that its completion budget cut off in its second call: the first call's arguments are
# complete, the second's are not. The transport's own end follows the provider's usage.
CUT_OFF_REPLY = [
    _native({"role": "assistant", "content": ""}),
    _native_call(0, "call_ls", "terminal", '{"command": "ls"}'),
    _native_call(
        1,
        "call_big",
        "file_editor",
        '{"command": "create", "path": "/workspace/big.py", "file_te',
    ),
    _native({}, "length"),
    {
        "choices": [],
        "usage": {"prompt_tokens": 9, "completion_tokens": 16, "total_tokens": 25},
    },
    {"_projectdavid_sse_done": True},
]
# The same reply with no finish reason at all: the provider stopped without saying why.
UNFINISHED_REPLY = [frame for frame in CUT_OFF_REPLY if frame != _native({}, "length")]

# ``managed``: Qwen's worker reading native frames only, as every managed worker does through
# ``_provider_deltas``; ``bonsai``: the default worker in its native mode, which reads the
# stream normaliser itself.
STRICT_STREAMS = ("managed", "bonsai")


def _strict_worker(kind, *, coding, transcript=CUT_OFF_REPLY):
    """The real worker of ``kind`` over ``transcript``, for one turn of ``stream``; ``coding``
    is what the engine sets for a coding Run. Returns (worker, model)."""
    if kind == "managed":
        from src.api.entities_api.orchestration.workers.base_workers.qwen_base import (
            QwenBaseWorker as base,
        )

        model, name = "some/model", "ManagedWorker"
    else:
        from src.api.entities_api.orchestration.workers.base_workers.default_base import (
            DefaultBaseWorker as base,
        )

        # the default worker's native mode is chosen by its class's name and the model
        model, name = "Prism-ML/Ternary-Bonsai-27B", "TogetherDefaultWorker"

    class Turn(base):
        NATIVE_STREAM_ONLY = kind == "managed"
        USE_NATIVE_TOOLS = False

        def __init__(self):
            self.assistant_id = "assistant"
            self.assistant_config = {}
            self._native_exec_svc = _TurnExecution()
            self.saved: list = []
            self._decision_payload = None
            self._batfish_owner_user_id = "owner"
            self._coding = {"mode": "build"} if coding else None

        def _get_client_instance(self, api_key):
            return self

        def _execute_stream_request(self, client, payload):
            raise AssertionError("Unexpected transport")

        async def stream_chat_completion(self, **kwargs):
            for frame in transcript:
                yield frame

        async def _ensure_config_loaded(self):
            pass

        async def _handle_role_based_identity_swap(self, **kwargs):
            pass

        async def _set_up_context_window(self, **kwargs):
            return [{"role": "user", "content": "Write big.py."}]

        def prepare_native_tool_context(self, ctx):
            return ctx, [{"type": "function", "function": {"name": "terminal"}}]

        def start_cancellation_monitor(self, run_id):
            return asyncio.Event()

        def _provider_deltas(self, *args, **kwargs):
            # no wallet here, so the loop is the plain one: the reply is read as a managed one's
            self.MANAGED_BEDROCK = kind == "managed"
            return super()._provider_deltas(*args, **kwargs)

        def _save_assistant_message(
            self, thread_id, assistant_id, run_id, content="", *, is_error, **kw
        ):
            self.saved.append(content)

    return type(name, (Turn,), {})(), model


def _strict_turn(worker, model):
    async def go():
        frames = []
        async for frame in worker.stream(
            "thread", "message", "run", "assistant", model, api_key="k"
        ):
            # the engine reads each frame before the worker goes on
            worker._note_provider_finish(frame)
            frames.append(json.loads(frame))
        return frames

    return asyncio.run(go())


@pytest.mark.invariant("INV-COD-11")
@pytest.mark.parametrize("kind", STRICT_STREAMS)
def test_a_strict_stream_hands_a_coding_runs_cut_off_reply_to_the_engine(
    kind, monkeypatch
):
    from projectdavid_common.validation import StatusEnum

    monkeypatch.delenv("G97_DISABLE_NATIVE_BONSAI", raising=False)
    worker, model = _strict_worker(kind, coding=True)

    frames = _strict_turn(worker, model)

    # the turn ends as a turn with calls does: its calls handed to the engine, the cut one with
    # no arguments, never with the part that its budget left
    assert [(c["id"], c["name"], c["arguments"]) for c in worker._function_calls] == [
        ("call_ls", "terminal", {"command": "ls"}),
        ("call_big", "file_editor", {}),
    ]
    # the Run waits for its calls' answers, as after any turn with calls
    assert worker._native_exec.statuses == [StatusEnum.pending_action.value]
    [saved] = worker.saved
    assert "call_ls" in saved and "call_big" in saved and "file_te" not in saved
    # and the engine learns that the budget cut the reply off, so it answers the calls with
    # the cut-off rule's text and executes none
    if kind == "managed":
        assert worker._provider_finish_reason == "length"
    else:
        [finish] = [f for f in frames if f.get("type") == "provider_finish"]
        assert finish["reason"] == "length"
    assert [f for f in frames if f.get("type") == "error"] == []


@pytest.mark.invariant("INV-COD-11")
@pytest.mark.parametrize(
    ("coding", "transcript"),
    [(False, CUT_OFF_REPLY), (True, UNFINISHED_REPLY)],
    ids=["another Run's cut-off reply", "a coding Run's reply without a finish"],
)
@pytest.mark.parametrize("kind", STRICT_STREAMS)
def test_a_strict_stream_still_refuses_the_cut_off_reply_of_any_other_run(
    kind, coding, transcript, monkeypatch
):
    monkeypatch.delenv("G97_DISABLE_NATIVE_BONSAI", raising=False)
    worker, model = _strict_worker(kind, coding=coding, transcript=transcript)

    # only a reply that the provider says its budget cut off is handed over, and only a
    # coding Run's; what a managed Run's caller is told of the limit is INV-RUN-17's
    limit = kind == "managed" and not coding
    with pytest.raises(
        safe_errors.OutputLimitExceeded if limit else ValueError,
        match="output token limit"
        if limit
        else "without tool_calls finish|The model's answer broke off",
    ):
        _strict_turn(worker, model)

    assert worker.saved == [] and worker._native_exec.statuses == []
    assert not getattr(worker, "_function_calls", None)


# --- INV-COD-04: the workspace belongs to its thread's owner -------------------------------------


class _Workspaces:
    """Core's client of the sandbox's workspace routes, recording what reached it."""

    def __init__(self):
        self.calls: list = []

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append((name, args))
            return None

        return record


@pytest.mark.invariant("INV-COD-04")
def test_the_workspace_routes_answer_another_tenants_thread_like_a_missing_one(
    db, make, monkeypatch
):
    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")

    owner, member = make.user(), make.user()
    thread = make.thread(owner, participants=[member])
    recorded = _Workspaces()
    for name in ("create", "import_archive", "status", "export", "delete"):
        monkeypatch.setattr(
            routes.coding_workspaces, name, getattr(recorded, name), raising=True
        )

    def calls(thread_id, caller):
        auth = principal(caller.id)
        return [
            answer(
                routes.put_workspace,
                thread_id,
                routes.WorkspacePut(),
                db=db,
                auth_key=auth,
                asked=(thread_id,),
            ),
            answer(
                routes.get_workspace,
                thread_id,
                db=db,
                auth_key=auth,
                asked=(thread_id,),
            ),
            answer(
                routes.export_workspace,
                thread_id,
                routes.WorkspaceExport(format="diff"),
                db=db,
                auth_key=auth,
                asked=(thread_id,),
            ),
            answer(
                routes.delete_workspace,
                thread_id,
                db=db,
                auth_key=auth,
                asked=(thread_id,),
            ),
        ]

    missing = calls("thread_missing", member)
    assert missing == [(404, routes.TEXT_THREAD_MISSING)] * 4
    # a participant who does not own the thread, and a stranger, are told the same
    assert calls(thread.id, member) == missing
    assert calls(thread.id, make.user()) == missing
    assert recorded.calls == []

    # the owner reaches the workspace, under their own id
    assert answer(
        routes.get_workspace, thread.id, db=db, auth_key=principal(owner.id)
    ) == (
        404,
        routes.coding_workspaces.TEXT_MISSING,
    )
    assert recorded.calls == [("status", (owner.id, thread.id))]


@pytest.mark.invariant("INV-COD-04")
def test_an_import_reads_only_a_file_of_the_threads_owner(db, make, monkeypatch):
    """The import reads the archive's storage by its id alone, so the route answers every
    file but the owner's own live one like a missing one before anything is read."""
    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")

    owner, other = make.user(), make.user()
    thread = make.thread(owner)
    reads, imported = [], []

    def fetch(db_, file_id, destination, *, limit, owner_id):
        reads.append((file_id, owner_id))
        destination.write_bytes(b"archive")

    def import_archive(owner_id, thread_id, archive):
        imported.append((owner_id, thread_id, archive.read()))
        return {"thread_id": thread_id}

    monkeypatch.setattr(routes.coding_workspaces, "fetch_archive", fetch)
    monkeypatch.setattr(routes.coding_workspaces, "import_archive", import_archive)

    def put(file_id):
        return answer(
            routes.put_workspace,
            thread.id,
            routes.WorkspacePut(source_file_id=file_id),
            db=db,
            auth_key=principal(owner.id),
            asked=(thread.id, file_id),
        )

    missing = put("file_missing")
    assert missing == (404, routes.TEXT_FILE_MISSING)
    # another tenant's file, and the owner's own deleted one, are told like a missing one
    assert put(make.file(other).id) == missing
    assert put(make.file(owner, deleted=True).id) == missing
    assert reads == [] and imported == []

    mine = make.file(owner)
    assert put(mine.id)[0] is None
    assert reads == [(mine.id, owner.id)]
    assert imported == [(owner.id, thread.id, b"archive")]


@pytest.mark.invariant("INV-COD-04")
@pytest.mark.parametrize("now", ["local", "s3"])
def test_an_import_reads_the_archive_where_the_files_service_stored_it(
    db, make, monkeypatch, tmp_path, now
):
    """The real Files service stores an uploaded archive and the import hands its bytes on whole,
    also when the deployment writes new files to another storage by then."""
    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")
    storages = importlib.import_module("projectdavid_services.storage.factory")

    def elsewhere(*args, **kwargs):
        raise AssertionError("the archive is not in this storage")

    # the suite opens no connection to a share or to S3, and a faulty import must not either
    monkeypatch.setattr(storages, "S3StorageBackend", elsewhere)
    monkeypatch.setattr(storages, "SambaStorageBackend", elsewhere)
    owner = make.user()
    thread = make.thread(owner)
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(tmp_path / "store"))
    archive = b"an archive " * 200_000
    uploaded = routes.FileService(db).upload_file(
        file=SimpleNamespace(
            filename="project.tar.gz", content_type=None, file=io.BytesIO(archive)
        ),
        request=SimpleNamespace(purpose="assistants", user_id=owner.id),
    )
    imported = []

    def import_archive(owner_id, thread_id, source):
        imported.append((owner_id, thread_id, source.read()))
        return {"thread_id": thread_id}

    monkeypatch.setattr(routes.coding_workspaces, "import_archive", import_archive)
    monkeypatch.setenv("STORAGE_BACKEND", now)
    monkeypatch.setenv("STORAGE_S3_BUCKET", "a-bucket")
    monkeypatch.setenv("STORAGE_S3_REGION", "eu-west-1")

    status, _ = answer(
        routes.put_workspace,
        thread.id,
        routes.WorkspacePut(source_file_id=uploaded.id),
        db=db,
        auth_key=principal(owner.id),
    )

    assert status is None
    assert imported == [(owner.id, thread.id, archive)]


@pytest.mark.invariant("INV-COD-04")
def test_deleting_a_thread_deletes_its_workspace(db, make, monkeypatch):
    from src.api.entities_api.services import coding_workspaces
    from src.api.entities_api.services.threads_service import ThreadService

    deleted: list = []
    monkeypatch.setattr(
        coding_workspaces,
        "delete_after_thread",
        lambda owner_id, thread_id: deleted.append((owner_id, thread_id)),
    )
    owner = make.user()
    thread = make.thread(owner)
    # someone else's delete is refused and deletes nothing
    assert answer(ThreadService().delete_thread, thread.id, make.user().id)[0] in (
        403,
        404,
    )
    assert deleted == []
    ThreadService().delete_thread(thread.id, owner.id)
    assert deleted == [(owner.id, thread.id)]


# --- the sandbox service: sessions over the real guest helper -----------------------------------

from sandbox.services import account_drain  # noqa: E402
from sandbox.services.coding import helper  # noqa: E402
from sandbox.services.coding import service as coding_service  # noqa: E402
from sandbox.services.coding import session as coding_session  # noqa: E402
from sandbox.services.coding import transfer_guest  # noqa: E402
from sandbox.services.coding import workspaces  # noqa: E402
from sandbox.services.coding.environments import CodingEnvironment  # noqa: E402
from sandbox.services.coding.service import CallAdmission, CodingService  # noqa: E402
from sandbox.services.coding.settings import CodingSettings  # noqa: E402
from sandbox.services.coding.workspaces import WorkspaceError, digest  # noqa: E402
from sandbox.services.isolation import Launched  # noqa: E402

# Started by the stand-in runtime instead of the runtime's guest: it reads the helper and its
# configuration exactly as the guest does, and points the workspace and the scratch space at
# directories of the test, because there is no guest to mount them.
_GUEST = r"""
import json, os, sys
size = b''
while not size.endswith(b'\n'):
    byte = os.read(0, 1)
    if not byte:
        raise SystemExit(70)
    size += byte
size = int(size)
data = b''
while len(data) < size:
    chunk = os.read(0, size - len(data))
    if not chunk:
        raise SystemExit(70)
    data += chunk
message = json.loads(data.decode('utf-8'))
config = message['config']
config['workspace'], config['tmp'] = sys.argv[1], sys.argv[2]
config['env'] = dict(config.get('env') or {}, HOME=os.path.join(sys.argv[2], 'home'), PD_STAND_IN_SANDBOX=sys.argv[3])
namespace = {'__name__': 'pd_coding_helper'}
exec(compile(message['source'], 'pd_coding_helper', 'exec'), namespace)
namespace['main'](config)
"""


def _end_the_sandbox(tag: str) -> None:
    """Every process that was started under the sandbox of ``tag``, wherever it went.

    ``Launched`` says that killing the process ends the whole sandbox: a real runtime destroys
    its container. The stand-in has no container, and the helper's shell runs on a terminal, in
    a session of its own, outside the process group that the close kills. Left to itself, the
    shell ends when its terminal hangs up, and its jobs only if the shell passes the hang-up on,
    which the stand-in does not control (one CI run found a background job alive ten seconds
    after the close). Every process that the sandbox starts carries its tag in its environment,
    so ending the sandbox is ending those, once the first process has been reaped.
    """
    needle = b"PD_STAND_IN_SANDBOX=" + tag.encode()
    for _attempt in range(5):
        found = []
        for name in os.listdir("/proc"):
            if not name.isdigit() or int(name) == os.getpid():
                continue
            try:
                with open(f"/proc/{name}/environ", "rb") as handle:
                    if needle in handle.read().split(b"\0"):
                        found.append(int(name))
            except OSError:  # gone, or not ours
                continue
        if not found:
            return
        for pid in found:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
        time.sleep(0.02)


class _StandInRuntime:
    """Starts the real guest helper as an ordinary process: NO isolation (see the module text).

    It records every launch request, so a proof can read what a real runtime would get. Killing
    its process ends the whole sandbox, as ``Launched`` says (``_end_the_sandbox``).
    """

    name = "stand-in"
    tenant_isolated = True
    host_isolated = True

    def __init__(self, scratch: Path):
        self.scratch = scratch
        self.requests: list = []
        self.processes: list = []

    async def launch_session(self, request):
        self.requests.append(request)
        tmp = tempfile.mkdtemp(dir=self.scratch)
        tag = os.urandom(8).hex()
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-u",
            "-c",
            _GUEST,
            request.workspace,
            tmp,
            tag,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
            limit=16 * 1024 * 1024,
        )
        self.processes.append(process)

        async def cleanup() -> None:
            _end_the_sandbox(tag)

        return Launched(
            process=process,
            runtime=self.name,
            cleanup=cleanup,
            accounting_pid=process.pid,
        )


def _settings(root: Path, **overrides):
    values = dict(
        workspace_root=str(root),
        sessions_per_owner=2,
        no_output_seconds=5,
        call_timeout_seconds=20,
        max_call_timeout_seconds=30,
        max_output_chars=400,
        undo_depth=3,
    )
    values.update(overrides)
    return CodingSettings(**values)


@pytest.fixture
def coding(tmp_path):
    """A coding service over the stand-in runtime; ``coding(**settings)`` builds another."""
    services: list = []
    # where a guest that mounts nothing finds the starting state: an empty one
    start = tmp_path / "start"
    start.mkdir()

    def build(**overrides):
        runtime = _StandInRuntime(tmp_path)
        events: list = []

        async def record(kind, session, details):
            events.append((kind, session.run_id, session.attempt_id, details))

        service = CodingService(
            settings=_settings(tmp_path / f"root{len(services)}", **overrides),
            environments={
                "standard": CodingEnvironment(
                    name="standard",
                    root="/",
                    workspace_path="/workspace",
                    python=sys.executable,
                    shell="/bin/bash",
                    start_path=str(start),
                )
            },
            runtime=runtime,
            events=record,
        )
        service.events_seen = events
        services.append(service)
        return service

    build.loop = asyncio.new_event_loop()
    build.run = build.loop.run_until_complete
    build.default = build()
    yield build
    for service in services:
        build.run(service.close_all())
    build.loop.close()


def _admission(owner="owner_a", thread="thread_a", run="run_a", attempt="att_1", **kw):
    values = dict(
        owner_id=owner,
        thread_id=thread,
        run_id=run,
        attempt_id=attempt,
        action_id="act_1",
        mode="build",
        environment="standard",
    )
    values.update(kw)
    return CallAdmission(**values)


def _tree(service, admission) -> Path:
    """The workspace's tree, which the stand-in's guest sees where a guest sees /workspace."""
    paths = service.store.paths(admission.owner_id, admission.thread_id)
    return Path(os.path.realpath(paths.tree))


def _view(service, admission):
    return {"command": "view", "path": str(_tree(service, admission))}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            return handle.read().rsplit(b")", 1)[1].split()[0] != b"Z"
    except OSError:
        return False


def _ignored_signals(pid: int) -> int | None:
    """The signals that a process ignores (bit ``n - 1`` for signal ``n``); None if it is gone."""
    try:
        with open(f"/proc/{pid}/status", "rb") as handle:
            for line in handle:
                if line.startswith(b"SigIgn:"):
                    return int(line.split()[1], 16)
    except OSError:
        pass
    return None


def _still_there(pids) -> str:
    """What is left of these processes, for the text of an assertion that none should be."""
    left = []
    for pid in pids:
        if not _alive(pid):
            continue
        try:
            with open(f"/proc/{pid}/status", "rb") as handle:
                fields = dict(
                    line.decode("utf-8", "replace").split(":", 1)
                    for line in handle.read().splitlines()
                    if b":" in line
                )
            left.append(
                f"{pid} {fields['Name'].strip()} (state {fields['State'].strip()}, "
                f"parent {fields['PPid'].strip()}, ignoring {fields['SigIgn'].strip()})"
            )
        except (OSError, KeyError):
            left.append(str(pid))
    return "still there: " + ", ".join(left)


@pytest.mark.invariant("INV-COD-05")
@pytest.mark.invariant("PI-16")
def test_a_workspace_has_one_live_session_and_a_newer_attempt_closes_the_older(
    coding,
):
    service = coding.default
    first = _admission()
    view = _view(service, first)
    assert coding.run(service.call(first, "file_editor", view))["outcome"] == "ok"
    (opened,) = service.live_sessions()
    old_pid = opened.launched.process.pid

    # another Run of the owner cannot use the workspace while the session lives
    busy = coding.run(
        service.call(_admission(run="run_b", attempt="att_9"), "file_editor", view)
    )
    assert (busy["outcome"], busy["text"]) == ("refused", coding_session.TEXT_IN_USE)

    # the Run's newer attempt closes the older session first
    newer = _admission(attempt="att_2")
    assert coding.run(service.call(newer, "file_editor", view))["outcome"] == "ok"
    (live,) = service.live_sessions()
    assert live.attempt_id == "att_2" and live is not opened
    assert opened.closed_reason == "attempt_superseded"
    assert not _alive(old_pid)
    assert [e[0] for e in service.events_seen] == [
        "coding_session_opened",
        "coding_session_closed",
        "coding_session_opened",
    ]
    assert service.events_seen[1][3]["reason_code"] == "attempt_superseded"

    # at most two live sessions per owner
    other = _admission(thread="thread_b", run="run_c", attempt="att_3")
    assert (
        coding.run(service.call(other, "file_editor", _view(service, other)))["outcome"]
        == "ok"
    )
    extra = _admission(thread="thread_c", run="run_d", attempt="att_4")
    third = coding.run(service.call(extra, "file_editor", _view(service, extra)))
    assert (third["outcome"], third["text"]) == (
        "refused",
        coding_session.TEXT_TOO_MANY,
    )


@pytest.mark.invariant("PI-16")
def test_closing_a_runs_sessions_kills_their_processes_and_reports_why(coding):
    service = coding.default
    admission = _admission()
    started = coding.run(
        service.call(
            admission, "terminal", {"command": "sleep 300 & echo started", "timeout": 5}
        )
    )
    assert "started" in started["text"]
    (session,) = service.live_sessions()
    pids = coding_session.process_tree(session.launched.accounting_pid)
    assert len(pids) >= 3  # the helper, its shell and the background sleep

    assert coding.run(service.close_run("run_other", "run_ended")) == 0
    assert coding.run(service.close_run(admission.run_id, "cancelled")) == 1
    assert service.live_sessions() == []
    # the sandbox's first process ends, and with it the shell and its job (the stand-in ends the
    # whole sandbox, as a real runtime does); a loaded host may take a moment to tear a killed
    # process down
    deadline = time.monotonic() + 10
    while any(_alive(pid) for pid in pids) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(session.launched.process.pid)
    assert not any(_alive(pid) for pid in pids), _still_there(pids)
    assert service.events_seen[-1][0] == "coding_session_closed"
    assert service.events_seen[-1][3]["reason_code"] == "cancelled"


@pytest.mark.invariant("PI-16")
def test_a_sessions_commands_start_with_default_signals_whatever_the_service_ignored(
    coding,
):
    # A service started under nohup ignores the hang-up, and the interpreter that runs the
    # helper ignores a broken pipe; an ignored signal survives exec, so the shell must start
    # with neither, or a job outlives its terminal's hang-up when the session closes (where the
    # runtime does not end the whole sandbox with its first process) and ``yes | head`` reports
    # a write error instead of ending as it does on any terminal.
    service = coding.default
    admission = _admission()
    command = 'sleep 300 & yes | head -n 1 >/dev/null; echo "pipe=${PIPESTATUS[0]}"'
    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        started = coding.run(
            service.call(admission, "terminal", {"command": command, "timeout": 5})
        )
    finally:
        signal.signal(signal.SIGHUP, previous)
    assert "pipe=141" in started["text"]  # 128 + SIGPIPE
    (session,) = service.live_sessions()
    first = session.launched.accounting_pid
    pids = coding_session.process_tree(first)
    assert len(pids) >= 3  # the helper, its shell and the background sleep

    # An ignored signal survives exec, so what the shell's jobs ignore now is what the helper
    # and the service ignored before. The helper ignores the hang-up here, as a service under
    # nohup does; its shell and the shell's jobs (the sleep) must not, or a job would outlive
    # its terminal's hang-up.
    ignoring = {pid: _ignored_signals(pid) for pid in pids if pid != first}
    ignoring = {pid: mask for pid, mask in ignoring.items() if mask is not None}
    assert len(ignoring) >= 2  # the shell and the background sleep
    for pid, mask in ignoring.items():
        assert not mask & (1 << (signal.SIGHUP - 1)), _still_there([pid])

    assert coding.run(service.close_run(admission.run_id, "cancelled")) == 1
    deadline = time.monotonic() + 10
    while any(_alive(pid) for pid in pids) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not any(_alive(pid) for pid in pids), _still_there(pids)


@pytest.mark.invariant("INV-COD-04")
@pytest.mark.invariant("PI-16")
def test_an_erased_owners_sessions_close_and_their_workspaces_are_drained(
    coding, monkeypatch
):
    service = coding.default
    mine, theirs = _admission(), _admission(owner="owner_b", run="run_b")
    for admission in (mine, theirs):
        view = _view(service, admission)
        assert (
            coding.run(service.call(admission, "file_editor", view))["outcome"] == "ok"
        )

    assert coding.run(service.close_owner("owner_a")) == 1
    assert [s.owner_id for s in service.live_sessions()] == ["owner_b"]
    # the drain finds the owner's workspaces under the same name as their other directories
    monkeypatch.setattr(account_drain, "namespace_idle", lambda *a, **k: True)
    root = Path(service.settings.workspace_root)
    account_drain.drain_account("owner_a", roots=(root,))
    assert not (root / digest("owner_a")).exists()
    assert (root / digest("owner_b")).is_dir()


@pytest.mark.invariant("INV-COD-04")
@pytest.mark.parametrize(
    "settings",
    [
        {"CODING_ENVIRONMENTS": "{}"},
        {"CODING_ENVIRONMENTS": "standard"},
        {"CODING_SESSIONS_TOTAL": "0"},
    ],
    ids=["switched off", "environments not valid", "a limit not valid"],
)
def test_an_erasure_reaches_the_workspaces_whatever_the_coding_settings_say(
    settings, tmp_path, monkeypatch
):
    """Asked at the sandbox's own route, with the service as its start-up builds it: an account is
    reported as drained only once its workspaces are gone."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sandbox.routers import v1
    from sandbox.services.coding import installed

    root = tmp_path / "workspaces"
    for owner in ("owner_a", "owner_b"):
        workspaces.WorkspaceStore(_settings(root)).create_empty(owner, "thread_a")

    async def pending(owner_id):
        """Core confirms that the owner's erasure has begun."""

    monkeypatch.setattr(v1, "verify_pending_erasure", pending)
    monkeypatch.setattr(account_drain, "namespace_idle", lambda *a, **k: True)
    monkeypatch.setenv("ADMIN_API_KEY", "service-key")
    app = FastAPI()
    app.include_router(v1.v1_router, prefix="/ws")

    def erase(owner, **environ):
        for name, value in environ.items():
            monkeypatch.setenv(name, value)
        service = CodingService.from_env(os.environ, _StandInRuntime(tmp_path))
        assert not service.ready
        monkeypatch.setitem(installed.state, "service", service)
        answered = TestClient(app).post(
            "/ws/internal/account-drain",
            json={"owner_id": owner},
            headers={"X-API-Key": "service-key"},
        )
        return answered.status_code, (root / digest(owner)).exists()

    assert erase("owner_a", CODING_WORKSPACE_ROOT=str(root), **settings) == (200, False)
    assert (root / digest("owner_b")).is_dir()
    # a setting that does not say where the workspaces lie never means that there are none
    assert erase("owner_b", CODING_WORKSPACE_ROOT="workspaces") == (409, True)


@pytest.mark.invariant("INV-SBX-07")
def test_the_code_interpreters_sweeps_run_beside_live_coding_sessions_only(
    coding, tmp_path, monkeypatch
):
    """A coding session's sandbox mounts only coding workspaces, never one of the Code
    Interpreter's, so its sweeps run beside live sessions; any other process still stops them
    (spec 016, T053)."""
    from sandbox.services import run_workspaces

    service = coding.default
    admission = _admission()
    view = _view(service, admission)
    assert coding.run(service.call(admission, "file_editor", view))["outcome"] == "ok"
    sessions = service.session_pids()
    assert sessions, "the live session has processes"
    others: set = set()

    def namespace_idle(allowed=frozenset()):
        # the sandbox's namespace as its check sees it, apart from the service itself: the
        # sessions' processes and ``others``; idle when ``allowed`` names all of them
        return sessions | others <= set(allowed)

    monkeypatch.setattr(run_workspaces, "namespace_idle", namespace_idle)
    base, shells = tmp_path / "account_executions", tmp_path / "sessions"
    owner = base / digest("tenant_c")

    def stale():
        paths = (
            owner / ("run-" + digest("old")),
            owner / "execution-old",
            shells / digest("tenant_c") / "execution-old",  # a computer shell's
        )
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)
            long_ago = time.time() - run_workspaces.RETENTION_SECONDS - 3600
            os.utime(path, (long_ago, long_ago))
        return paths

    # beside the live session, the sweeps run
    paths = stale()
    assert run_workspaces.sweep_beside_coding_sessions(base, service) == (1, 1)
    assert run_workspaces.sweep_shell_workspaces(shells, service) == (1, 0)
    assert not any(path.exists() for path in paths)
    # another process stops them, and so do processes of sessions that they are not told of
    paths = stale()
    others.add(max(sessions) + 1_000_003)
    assert run_workspaces.sweep_beside_coding_sessions(base, service) == (0, 0)
    assert run_workspaces.sweep_shell_workspaces(shells, service) == (0, 0)
    others.clear()
    assert run_workspaces.sweep_beside_coding_sessions(base, None) == (0, 0)
    assert run_workspaces.sweep_shell_workspaces(shells, None) == (0, 0)
    assert all(path.exists() for path in paths)


def _outdate(store, owner, thread):
    """The workspace was last used longer ago than it is kept."""
    paths = store.paths(owner, thread)
    meta = json.loads(Path(paths.meta).read_text())
    meta["last_used_at"] = int(time.time()) - store.settings.retention_seconds - 60
    Path(paths.meta).write_text(json.dumps(meta))


@pytest.mark.invariant("INV-COD-04")
def test_a_workspace_is_removed_when_its_retention_ends(coding):
    service = coding.default
    store = service.store
    store.create_empty("owner_a", "thread_old")
    store.create_empty("owner_a", "thread_new")
    _outdate(store, "owner_a", "thread_old")

    coding.run(service.sweep())
    assert store.meta("owner_a", "thread_old") is None
    assert store.meta("owner_a", "thread_new") is not None


@pytest.mark.invariant("INV-COD-04")
@pytest.mark.parametrize(
    "environments, reason",
    [
        ("{}", "no coding environment is usable"),
        ("standard", "the coding settings are not valid"),
    ],
    ids=["switched off", "environments not valid"],
)
def test_a_coding_tool_that_is_off_starts_nothing_and_still_deletes_what_it_kept(
    coding, tmp_path, environments, reason
):
    """``CODING_ENVIRONMENTS={}`` is how an operator keeps the tool off, also after it was on."""
    kept = coding.default.store
    for thread in ("thread_a", "thread_old", "thread_new"):
        kept.create_empty("owner_a", thread)
    _outdate(kept, "owner_a", "thread_old")
    service = CodingService.from_env(
        {"CODING_WORKSPACE_ROOT": kept.root, "CODING_ENVIRONMENTS": environments},
        _StandInRuntime(tmp_path),
    )
    status = service.status()
    assert (status["state"], status["reason"]) == ("unavailable", reason)

    refused = coding.run(service.call(_admission(), "terminal", {"command": "id"}))
    assert (refused["outcome"], refused["text"]) == (
        "failed",
        coding_session.TEXT_UNAVAILABLE,
    )
    for change in (
        service.create("owner_a", "thread_a"),
        service.import_archive("owner_a", "thread_a", io.BytesIO(b"zip"), 3),
        service.export("owner_a", "thread_a", "archive", io.BytesIO()),
    ):
        with pytest.raises(WorkspaceError) as caught:
            coding.run(change)
        assert caught.value.code == "unavailable"

    coding.run(service.sweep())
    assert kept.meta("owner_a", "thread_old") is None  # its retention has ended
    assert kept.meta("owner_a", "thread_new") is not None
    assert coding.run(
        service.delete("owner_a", "thread_a")
    )  # its owner's, or its thread's
    assert kept.meta("owner_a", "thread_a") is None


@pytest.mark.invariant("INV-COD-04")
def test_a_workspace_without_a_record_that_can_be_read_is_kept_as_long_as_any_other(
    coding,
):
    """A workspace that is being made has no record yet, and a damaged record says nothing: the
    directory's own time counts, which every write of the record sets."""
    service = coding.default
    store = service.store
    for thread in ("thread_new", "thread_damaged"):
        store.create_empty("owner_a", thread)
    new, damaged = (store.paths("owner_a", t) for t in ("thread_new", "thread_damaged"))
    os.unlink(new.meta)
    Path(damaged.meta).write_text('{"last_used_at": ')

    coding.run(service.sweep())
    assert Path(new.directory).is_dir() and Path(damaged.directory).is_dir()

    unused_since = time.time() - store.settings.retention_seconds - 60
    os.utime(damaged.directory, (unused_since, unused_since))
    coding.run(service.sweep())
    assert Path(new.directory).is_dir() and not Path(damaged.directory).exists()


@pytest.mark.invariant("INV-COD-04")
@pytest.mark.parametrize("record", ["", "{", "[]"])
def test_a_workspace_whose_record_cannot_be_read_is_refused_and_never_emptied(
    coding, record
):
    service = coding.default
    admission = _admission()
    service.store.ensure("owner_a", "thread_a")
    work = _tree(service, admission) / "work.py"
    work.write_text("hours of work\n")
    paths = service.store.paths("owner_a", "thread_a")
    Path(paths.meta).write_text(record)

    view = _view(service, admission)
    answered = coding.run(service.call(admission, "file_editor", view))
    assert (answered["outcome"], answered["text"]) == (
        "failed",
        coding_session.TEXT_UNAVAILABLE,
    )
    assert service.live_sessions() == []
    assert work.read_text() == "hours of work\n"

    # its owner may still start over
    assert coding.run(service.create("owner_a", "thread_a"))["state"] == "ready"
    answered = coding.run(service.call(admission, "file_editor", view))
    assert answered["outcome"] == "ok" and not work.exists()


#: In place of the transfer program: it takes more memory than it may have and keeps it.
_HOLDS_MEMORY = """
import time


def main(config):
    held = b"x" * (96 << 20)
    while held:
        time.sleep(0.01)
"""


@pytest.mark.invariant("INV-SBX-06", "INV-COD-03")
@pytest.mark.parametrize("transfer", ["import", "export"])
def test_a_transfer_that_passes_the_memory_limit_is_ended_and_leaves_nothing(
    transfer, coding, monkeypatch
):
    service = coding(memory_bytes=64 << 20)
    paths = service.store.paths("owner_a", "thread_a")
    service.store.ensure("owner_a", "thread_a")
    kept = Path(os.path.realpath(paths.tree)) / "kept.txt"
    kept.write_text("work\n")
    monkeypatch.setattr(coding_service, "TRANSFER_SOURCE", _HOLDS_MEMORY)
    sink = io.BytesIO()
    asked = {
        "import": lambda: service.import_archive(
            "owner_a", "thread_a", io.BytesIO(b"zip"), 3
        ),
        "export": lambda: service.export("owner_a", "thread_a", "archive", sink),
    }[transfer]
    with pytest.raises(WorkspaceError) as refused:
        coding.run(asyncio.wait_for(asked(), 60))
    assert refused.value.code == "too_large"
    assert service.runtime.processes[-1].returncode == -signal.SIGKILL
    # the workspace is as it was, nothing of the transfer is left, and it can be used again
    assert kept.read_text() == "work\n" and sink.getvalue() == b""
    assert not [
        found.name
        for found in Path(paths.account).iterdir()
        if found.name.startswith("staging-")
    ]
    assert not service.busy


@pytest.mark.invariant("INV-SBX-06")
def test_a_sessions_memory_is_looked_at_every_half_second(coding):
    """The address space of a coding session has no limit, so nothing else holds its memory."""
    service = coding.default
    admission = _admission()
    answered = coding.run(
        service.call(admission, "file_editor", _view(service, admission))
    )
    assert answered["outcome"] == "ok"
    (session,) = service.sessions.values()
    check = session.watchdog
    assert check.memory_bytes == service.settings.memory_bytes
    assert check.interval <= 0.5
    # the walk through a workspace of many files may come more seldom, and holds up nothing
    assert check.workspace_bytes == service.settings.workspace_bytes
    assert check.workspace_interval <= 5


@pytest.mark.invariant("INV-COD-04", "INV-COD-05")
def test_a_workspace_is_in_use_while_a_session_opens_on_it_or_a_transfer_fills_it(
    coding, monkeypatch
):
    """An explorer's session has a lock of its own, and the sweep has none: what is being opened
    or filled counts, so nothing empties, replaces or removes the workspace under it."""
    service = coding.default
    store = service.store

    def expired_workspace(thread):
        store.ensure("owner_a", thread)
        kept = Path(os.path.realpath(store.paths("owner_a", thread).tree)) / "kept.txt"
        kept.write_text("work\n")
        _outdate(store, "owner_a", thread)
        return kept

    explored = expired_workspace("thread_a")
    explorer = _admission(run="run_x", mode="plan", parent_run_id="run_a")
    launch = service.runtime.launch_session

    async def while_it_starts(request):
        for change in (
            service.create("owner_a", "thread_a"),
            service.delete("owner_a", "thread_a"),
            service.import_archive("owner_a", "thread_a", io.BytesIO(b"zip"), 3),
        ):
            with pytest.raises(WorkspaceError) as refused:
                await change
            assert refused.value.code == "busy"
        await service.sweep()
        return await launch(request)

    monkeypatch.setattr(service.runtime, "launch_session", while_it_starts)
    view = _view(service, explorer)
    opened = coding.run(service.call(explorer, "file_editor", view))
    assert opened["outcome"] == "ok" and explored.read_text() == "work\n"

    exported = expired_workspace("thread_b")

    async def while_it_is_read(environment, workspace, **request):
        await service.sweep()
        request["sink"].write(exported.read_bytes())
        return 0

    monkeypatch.setattr(service, "_transfer", while_it_is_read)
    sink = io.BytesIO()
    coding.run(service.export("owner_a", "thread_b", "archive", sink))
    assert sink.getvalue() == b"work\n"


SANDBOX_DOCKERFILE = "apps/core/docker/sandbox/Dockerfile"
SANDBOX_SUPERVISOR = "apps/core/docker/sandbox/supervisord.conf"


def _compose_document(path: Path, kind: str) -> dict:
    text = path.read_text(encoding="utf-8")
    if kind == "python":
        for node in ast.walk(ast.parse(text)):
            if (
                isinstance(node, ast.Assign)
                and any(getattr(t, "id", "") == "compose_yaml" for t in node.targets)
                and isinstance(node.value, ast.Constant)
            ):
                text = node.value.value
                break
        else:
            pytest.fail(f"no compose_yaml in {path}")
    return yaml.safe_load(text)


def _image_commands(dockerfile: str) -> list[str]:
    """The shell commands of the image's last stage, in order (``&&`` splits a RUN)."""
    lines = [
        line for line in dockerfile.splitlines() if not line.lstrip().startswith("#")
    ]
    instructions = re.sub(r"\\\n", " ", "\n".join(lines)).splitlines()
    stage = []
    for instruction in instructions:
        word = instruction.strip().split(" ", 1)[0].upper()
        if word == "FROM":
            stage = []
        elif word == "RUN":
            stage.extend(
                " ".join(command.split())
                for command in instruction.strip()[3:].split("&&")
            )
    return stage


@pytest.mark.invariant("INV-COD-04")
def test_the_workspaces_outlive_the_sandbox_container_on_a_volume_of_its_own(code_root):
    # A container that the deployment recreates (every upgrade does) would otherwise lose every
    # workspace before its retention ends (spec 016, E39 and T054).
    from sandbox.services.coding.settings import DEFAULTS

    root = DEFAULTS.workspace_root
    found = [
        (relative, kind)
        for relative, kind in COMPOSE_SOURCES.items()
        if (code_root / relative).is_file()
    ]
    if not found:
        pytest.fail("no compose file was found")
    for relative, kind in found:
        document = _compose_document(code_root / relative, kind)
        services = document["services"]
        mounts = [
            str(entry).split(":") for entry in services["sandbox"].get("volumes") or []
        ]
        named = [
            parts[0]
            for parts in mounts
            if len(parts) >= 2
            and parts[1] == root
            and not parts[0].startswith((".", "/", "~", "$"))
        ]
        assert len(named) == 1, f"{relative}: no named volume at {root}"
        volume = named[0]
        assert volume in (document.get("volumes") or {}), f"{relative}: {volume}"
        assert all(
            len(parts) < 3 or parts[2] != "ro" for parts in mounts if parts[0] == volume
        )
        # Only the sandbox mounts it: no other service reads a tenant's workspace.
        others = [
            name
            for name, service in services.items()
            if name != "sandbox"
            and any(
                str(entry).split(":")[0] == volume
                for entry in (service or {}).get("volumes") or []
            )
        ]
        assert not others, f"{relative}: {others} mount {volume}"

    # A new volume takes the owner of the image's directory: the image makes the directory and
    # gives it to the user that runs the service, or the service cannot write to the volume.
    supervisor = (code_root / SANDBOX_SUPERVISOR).read_text(encoding="utf-8")
    user = re.search(r"^user=(\S+)$", supervisor, flags=re.MULTILINE).group(1)
    commands = _image_commands((code_root / SANDBOX_DOCKERFILE).read_text("utf-8"))
    made = [
        index
        for index, command in enumerate(commands)
        if command.startswith("mkdir ") and root in command.split()[1:]
    ]
    assert made, f"the image does not make {root}"
    owned = [
        index
        for index, command in enumerate(commands)
        if index >= made[0]
        and command.startswith(f"chown -R {user}:{user} ")
        and any(
            root == path or root.startswith(path.rstrip("/") + "/")
            for path in command.split()[3:]
        )
    ]
    assert owned, f"the image does not give {root} to {user}"


# --- INV-COD-02: a session runs only in the runtime that isolates it -----------------------------


@pytest.mark.invariant("INV-COD-02")
def test_no_session_starts_without_a_runtime_that_separates_tenants_and_hides_the_host(
    tmp_path,
):
    from sandbox.services.isolation import (
        HARDENED_LIMITS,
        IsolationUnavailable,
        SessionLaunchRequest,
    )
    from sandbox.services.isolation.legacy import FirejailRuntime, NoIsolationRuntime

    # A prepared root that the start-up check accepts: only the runtime can refuse it.
    root = tmp_path / "env"
    for directory in ("proc", "dev", "tmp", "mnt", "workspace", "usr/bin", "bin"):
        (root / directory).mkdir(parents=True)
    (root / "usr/bin/python3").write_text("")
    (root / "bin/bash").write_text("")
    workspaces = tmp_path / "workspaces"
    workspaces.mkdir()
    environ = {
        "CODING_WORKSPACE_ROOT": str(workspaces),
        "CODING_ENVIRONMENTS": json.dumps({"standard": {"root": str(root)}}),
    }
    isolating = CodingService.from_env(environ, _StandInRuntime(tmp_path), euid=0)
    assert isolating.ready and sorted(isolating.environments) == ["standard"]

    for runtime in (
        None,
        NoIsolationRuntime(HARDENED_LIMITS),
        FirejailRuntime(HARDENED_LIMITS),
    ):
        service = CodingService.from_env(environ, runtime, euid=0)
        assert not service.ready and service.environments == {}
        refused = asyncio.run(service.call(_admission(), "terminal", {"command": "id"}))
        assert (refused["outcome"], refused["text"]) == (
            "failed",
            coding_session.TEXT_UNAVAILABLE,
        )
        if runtime is not None:
            # and the runtime itself has no session to fall back to
            with pytest.raises(IsolationUnavailable):
                asyncio.run(
                    runtime.launch_session(
                        SessionLaunchRequest(
                            root="/",
                            workspace=str(tmp_path),
                            workspace_path="/workspace",
                            read_only=False,
                            command=("/bin/true",),
                            env={},
                            limits=HARDENED_LIMITS,
                        )
                    )
                )
    assert not list(workspaces.iterdir())  # no workspace was made either


@pytest.mark.invariant("INV-COD-02", "INV-COD-42")
def test_the_guest_gets_no_credential_and_its_spec_closes_the_network(
    coding, monkeypatch
):
    from sandbox.services.isolation.gvisor import (
        GVisorSettings,
        build_session_spec,
        runsc_command,
    )

    monkeypatch.setenv("ADMIN_API_KEY", "admin-" + CONTENT_CANARY)
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", "secret-" + CONTENT_CANARY)
    service = coding.default
    admission = _admission()
    coding.run(service.call(admission, "file_editor", _view(service, admission)))
    (request,) = service.runtime.requests
    assert dict(request.env) == coding_session.guest_environment(
        service.environments["standard"]
    )
    assert CONTENT_CANARY not in json.dumps(dict(request.env))

    spec = build_session_spec(request=request)
    assert {n["type"] for n in spec["linux"]["namespaces"]} >= {"network", "pid"}
    process = spec["process"]
    assert process["noNewPrivileges"] is True
    assert all(caps == [] for caps in process["capabilities"].values())
    assert spec["root"]["readonly"] is True
    # the last is the state that the Run found, which nothing in the session can change
    start = service.environments["standard"].start_path
    assert sorted(m["destination"] for m in spec["mounts"]) == sorted(
        ["/proc", "/dev", "/dev/shm", "/tmp", "/workspace", start]
    )
    (mount,) = [m for m in spec["mounts"] if m["destination"] == start]
    assert "ro" in mount["options"]
    assert "--network=none" in runsc_command(
        GVisorSettings(), bundle="b", container_id="c", rootless=True
    )


# --- INV-COD-09: plan mode ------------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-09")
def test_plan_mode_mounts_the_workspace_read_only_and_refuses_every_change(coding):
    service = coding.default
    plan = _admission(mode="plan")
    target = _tree(service, plan)  # not made yet
    assert not target.exists()

    view = coding.run(service.call(plan, "file_editor", _view(service, plan)))
    assert view["outcome"] == "ok"
    (request,) = service.runtime.requests
    assert request.read_only is True

    for arguments in (
        {"command": "create", "path": "/workspace/a.py", "file_text": "x = 1\n"},
        {"command": "str_replace", "path": "/workspace/a.py", "old_str": "x"},
        {"command": "insert", "path": "/workspace/a.py", "insert_line": 0},
        {"command": "undo_edit", "path": "/workspace/a.py"},
    ):
        # refused by the service before the guest, and by the guest's editor too
        refused = service._request("file_editor", arguments, plan)
        assert (refused["outcome"], refused["text"]) == ("refused", helper.TEXT_PLAN)
        editor = helper.Editor(
            {
                "workspace": str(target.parent),
                "tmp": "/tmp",
                "mode": "plan",
                "max_output_chars": 400,
            }
        )
        assert editor.run(dict(arguments))["text"] == helper.TEXT_PLAN
    assert list(_tree(service, plan).iterdir()) == []

    build = _admission(thread="thread_b", run="run_b")
    coding.run(service.call(build, "file_editor", _view(service, build)))
    assert service.runtime.requests[-1].read_only is False


# --- INV-COD-03, INV-COD-07, INV-COD-08: the editor ----------------------------------------------


def _editor(tmp_path, mode="build", **config):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    values = {
        "workspace": str(workspace),
        "tmp": str(tmp_path / "tmp"),
        "mode": mode,
        "max_output_chars": 4000,
        "max_edit_bytes": 1 << 20,
    }
    values.update(config)
    return helper.Editor(values), workspace


def _edit(editor, **request):
    return editor.run(request)


@pytest.mark.invariant("INV-COD-03")
def test_the_editor_resolves_every_path_inside_the_guest_and_refuses_one_that_leads_out(
    tmp_path,
):
    editor, workspace = _editor(tmp_path)
    outside = tmp_path / "host-secret.txt"
    outside.write_text(f"{CONTENT_CANARY}\n")
    (workspace / "out").symlink_to(outside)
    (workspace / "up").symlink_to(tmp_path)
    (workspace / "real.txt").write_text("fine\n")

    for path in (
        "real.txt",  # not absolute
        str(outside),
        str(workspace / ".." / "host-secret.txt"),
        str(workspace / "out"),
        str(workspace / "up" / "host-secret.txt"),
        str(workspace) + "\x00/real.txt",
    ):
        for request in (
            {"command": "view", "path": path},
            {"command": "str_replace", "path": path, "old_str": "x", "new_str": "y"},
            {"command": "insert", "path": path, "insert_line": 0, "new_str": "y"},
        ):
            result = editor.run(dict(request))
            assert (result["outcome"], result["text"]) == (
                "refused",
                helper.TEXT_PATH,
            ), (path, request["command"])
    # a file made through a link that leads out is refused too, and nothing was written there
    result = _edit(
        editor,
        command="create",
        path=str(workspace / "up" / "planted.txt"),
        file_text="x",
    )
    assert result["text"] == helper.TEXT_PATH
    assert not (tmp_path / "planted.txt").exists()
    assert outside.read_text() == f"{CONTENT_CANARY}\n"
    # inside the workspace everything works
    assert _edit(editor, command="view", path=str(workspace / "real.txt"))["text"] == (
        "     1\tfine\n"
    )


@pytest.mark.invariant("INV-COD-07")
def test_a_look_at_nothing_says_that_there_is_nothing(tmp_path):
    """An answer without a text reads as a session that is gone, once Core has it."""
    editor, workspace = _editor(tmp_path)
    (workspace / "__init__.py").touch()
    (workspace / "void").mkdir()
    (workspace / "void" / ".hidden").touch()

    def looked(name, **more):
        result = _edit(editor, command="view", path=str(workspace / name), **more)
        return result["outcome"], result["text"]

    assert looked("__init__.py") == ("ok", helper.TEXT_EMPTY_FILE)
    assert looked("__init__.py", view_range=[1, -1]) == ("ok", helper.TEXT_EMPTY_FILE)
    assert looked("void") == ("ok", helper.TEXT_EMPTY_FOLDER)
    (workspace / "void" / "a.py").write_text("\n")
    assert looked("void") == ("ok", f"{workspace}/void/a.py\n")
    assert looked("void/a.py") == ("ok", "     1\t\n")


@pytest.mark.invariant("INV-COD-08")
def test_str_replace_changes_a_text_only_when_it_occurs_exactly_once(tmp_path):
    editor, workspace = _editor(tmp_path)
    target = workspace / "a.py"
    target.write_text("x = 1\ny = 2\nx = 1\n")

    twice = _edit(
        editor, command="str_replace", path=str(target), old_str="x = 1", new_str="z"
    )
    assert (twice["outcome"], twice["text"]) == (
        "refused",
        helper.TEXT_SEVERAL.format(count=2, lines="1, 3"),
    )
    never = _edit(
        editor, command="str_replace", path=str(target), old_str="w = 0", new_str="z"
    )
    assert (never["outcome"], never["text"]) == ("refused", helper.TEXT_NOT_FOUND)
    assert target.read_text() == "x = 1\ny = 2\nx = 1\n"

    once = _edit(
        editor,
        command="str_replace",
        path=str(target),
        old_str="y = 2",
        new_str="y = 3",
    )
    assert once["outcome"] == "ok"
    assert target.read_text() == "x = 1\ny = 3\nx = 1\n"
    assert "-y = 2" in once["edit"]["diff"] and "+y = 3" in once["edit"]["diff"]


@pytest.mark.invariant("INV-COD-08")
def test_create_never_overwrites_and_insert_names_a_line_that_exists(tmp_path):
    editor, workspace = _editor(tmp_path)
    target = workspace / "pkg" / "a.py"
    made = _edit(editor, command="create", path=str(target), file_text="one\ntwo\n")
    assert made["outcome"] == "ok" and target.read_text() == "one\ntwo\n"

    again = _edit(editor, command="create", path=str(target), file_text="other\n")
    assert (again["outcome"], again["text"]) == ("refused", helper.TEXT_EXISTS)
    assert target.read_text() == "one\ntwo\n"

    for line in (-1, 3, 99):
        past = _edit(
            editor, command="insert", path=str(target), insert_line=line, new_str="x"
        )
        assert (past["outcome"], past["text"]) == (
            "refused",
            helper.TEXT_LINE.format(count=2),
        ), line
    assert target.read_text() == "one\ntwo\n"
    inserted = _edit(
        editor, command="insert", path=str(target), insert_line=2, new_str="three"
    )
    assert inserted["outcome"] == "ok" and target.read_text() == "one\ntwo\nthree\n"


@pytest.mark.invariant("INV-COD-08")
def test_every_refusal_of_the_editor_is_one_of_its_fixed_texts(tmp_path):
    editor, workspace = _editor(tmp_path, max_edit_bytes=64)
    (workspace / "bin").write_bytes(b"\x00\x01\x02")
    (workspace / "big.txt").write_text("y" * 100)
    (workspace / "dir").mkdir()
    fixed = {
        helper.TEXT_PATH,
        helper.TEXT_MISSING,
        helper.TEXT_EXISTS,
        helper.TEXT_NOT_FOUND,
        helper.TEXT_BINARY,
        helper.TEXT_TOO_LARGE,
        helper.TEXT_PLAN,
        helper.TEXT_PARAMETER,
        helper.TEXT_NOT_FILE,
        helper.TEXT_FAILED,
    }
    w = str(workspace)
    requests = [
        {"command": "view", "path": f"{w}/{PATH_CANARY}"},
        {"command": "view", "path": f"{w}/bin"},
        {"command": "view", "path": f"{w}/big.txt", "view_range": "1"},
        {"command": "view", "path": f"{w}/big.txt", "view_range": [5, 9]},
        {"command": "str_replace", "path": f"{w}/big.txt", "old_str": "y"},
        {"command": "str_replace", "path": f"{w}/dir", "old_str": "y"},
        {"command": "create", "path": f"{w}/n.txt", "file_text": "z" * 100},
        {"command": "create", "path": f"{w}/n.txt"},
        {"command": "insert", "path": f"{w}/big.txt", "insert_line": "1"},
        {"command": "rm", "path": w},
        {"command": "undo_edit", "path": f"{w}/big.txt"},
    ]
    for request in requests:
        result = editor.run(dict(request))
        assert result["outcome"] == "refused", request
        text = result["text"]
        assert text in fixed or text == helper.TEXT_LINE.format(count=1), text
        assert PATH_CANARY not in text


@pytest.mark.invariant("INV-COD-07")
def test_an_edit_is_the_old_or_the_new_content_whatever_happens(tmp_path, monkeypatch):
    editor, workspace = _editor(tmp_path)
    target = workspace / "a.py"
    before = "".join(f"line {n}\n" for n in range(2000))
    target.write_text(before)

    def broken(descriptor):
        raise OSError(28, "No space left on device")

    # the disk fails while the new content is written
    monkeypatch.setattr(helper.os, "fsync", broken)
    failed = _edit(
        editor,
        command="str_replace",
        path=str(target),
        old_str="line 7\n",
        new_str="seven\n" * 1000,
    )
    assert (failed["outcome"], failed["text"]) == ("refused", helper.TEXT_FAILED)
    made = _edit(
        editor, command="create", path=str(workspace / "b.py"), file_text="new\n"
    )
    assert (made["outcome"], made["text"]) == ("refused", helper.TEXT_FAILED)
    # the file is its old content, and nothing half-written is left beside it
    assert target.read_text() == before
    assert sorted(p.name for p in workspace.iterdir()) == ["a.py"]


def _archive_of(path, kind, members):
    """A zip or a tar of ``members`` (a name, and its bytes; a name that ends in a slash is a
    directory), written in the order given."""
    if kind == "zip":
        with zipfile.ZipFile(path, "w") as bundle:
            for name, data in members:
                bundle.writestr(name, data or b"")
        return
    with tarfile.open(path, "w:gz") as bundle:
        for name, data in members:
            entry = tarfile.TarInfo(name.rstrip("/"))
            if name.endswith("/"):
                entry.type = tarfile.DIRTYPE
                bundle.addfile(entry)
            else:
                entry.size = len(data or b"")
                bundle.addfile(entry, io.BytesIO(data or b""))


def _import(tmp_path, capsys, kind, members):
    base = tmp_path / f"import-{kind}-{len(list(tmp_path.iterdir()))}"
    (base / "tree").mkdir(parents=True)
    _archive_of(base / "archive", kind, members)
    transfer_guest.do_import({"base": str(base), "limit_bytes": 1 << 20})
    (line,) = capsys.readouterr().out.strip().splitlines()
    return json.loads(line), base


@pytest.mark.invariant("INV-COD-03")
@pytest.mark.parametrize("kind", ["zip", "tar"])
def test_an_archive_that_cannot_be_unpacked_is_refused_with_a_code_and_never_crashes_the_guest(
    tmp_path, capsys, kind
):
    """The guest answers every archive with one line: members that clash (a file where another
    member needs a directory, or the other way round), a name the system cannot hold, are
    refused whole, in the code of an archive that cannot be read."""
    for members in (
        [("a", b"x"), ("a/b", b"y")],  # a file, then a member below it
        [("a/b", b"y"), ("a", b"x")],  # a directory, then a file of its name
        [("a", b"x"), ("a/", None)],  # a file, then a directory of its name
        [("n" * 300, b"x")],  # a name that no file system holds
    ):
        answer, _ = _import(tmp_path, capsys, kind, members)
        assert answer == {"outcome": "refused", "code": "not_an_archive"}, members
    # A sound archive is still unpacked, and its baseline kept apart.
    answer, base = _import(tmp_path, capsys, kind, [("src/", None), ("src/a.py", b"1")])
    assert answer == {"outcome": "ok", "files": 1}
    assert (base / "tree" / "src" / "a.py").read_bytes() == b"1"
    assert (base / "baseline" / "src" / "a.py").read_bytes() == b"1"


@pytest.mark.invariant("INV-COD-03")
@pytest.mark.parametrize(
    "number, code",
    [
        (errno.ENOSPC, "too_large"),
        (errno.EDQUOT, "too_large"),
        (errno.EFBIG, "too_large"),
        (errno.EACCES, "not_an_archive"),
        (errno.ENOTDIR, "not_an_archive"),
        (None, "not_an_archive"),
    ],
    ids=["ENOSPC", "EDQUOT", "EFBIG", "EACCES", "ENOTDIR", "no-errno"],
)
def test_a_tree_that_cannot_hold_an_archive_is_too_large_and_any_other_write_failure_is_not_an_archive(
    tmp_path, capsys, monkeypatch, number, code
):
    def fails(archive, tree, limit):
        raise OSError(number, "the system's own words") if number else OSError()

    monkeypatch.setattr(transfer_guest, "import_zip", fails)
    answer, base = _import(tmp_path, capsys, "zip", [("a", b"x")])
    assert answer == {"outcome": "refused", "code": code}
    assert not (base / "baseline").exists()


def _files(base, where, files):
    for path, text in files.items():
        (base / where / path).parent.mkdir(parents=True, exist_ok=True)
        (base / where / path).write_text(text)


def _in_the_diff(base):
    out = io.BytesIO()
    transfer_guest.do_diff(str(base), out)
    return [
        line[len("diff --git a/") :].split(" b/")[0]
        for line in out.getvalue().decode().splitlines()
        if line.startswith("diff --git ")
    ]


@pytest.mark.invariant("INV-COD-03")
def test_a_diff_leaves_out_the_new_files_that_gitignore_leaves_out_and_no_other_change(
    tmp_path,
):
    """A download of the changes is what a pull request would carry: installed packages and
    caches that the workspace's `.gitignore` files name are no part of it. What the workspace
    began with is compared whatever is ignored, and a `.gitignore` in a folder of it is shown,
    whatever it says of itself."""
    rules = "node_modules/\n*.log\n"
    began = {".gitignore": rules, "kept.log": "one\n", "docs/readme.md": "d\n"}
    _files(tmp_path, "baseline", {**began, "gone.log": "old\n"})
    _files(tmp_path, "tree", {**began, "kept.log": "two\n", "src/b.py": "b = 1\n"})
    _files(
        tmp_path,
        "tree",
        {
            "new.log": "x\n",
            ":(glob)odd.log": "x\n",  # a name, not a pattern
            "node_modules/left-pad/index.js": "x\n",
            "node_modules/left-pad/.gitignore": "x\n",
            ".pytest_cache/.gitignore": "*\n",
            ".pytest_cache/v/data": "x\n",
            "docs/.gitignore": "*\n",
            "docs/hidden.txt": "h\n",
        },
    )
    (tmp_path / "tree" / "link.log").symlink_to("/nowhere")
    assert _in_the_diff(tmp_path) == [
        "docs/.gitignore",
        "gone.log",
        "kept.log",
        "src/b.py",
    ]


@pytest.mark.invariant("INV-COD-03")
def test_a_diff_shows_every_new_file_when_git_does_not_say_what_is_ignored(
    tmp_path, monkeypatch
):
    _files(tmp_path, "baseline", {".gitignore": "*.log\n"})
    _files(tmp_path, "tree", {".gitignore": "*.log\n", "a.log": "a\n", "b.py": "b\n"})
    run = subprocess.run

    def fails(command, *args, **kwargs):
        if "check-ignore" in command:
            return subprocess.CompletedProcess(command, 128, stdout=b"./b.py\0")
        return run(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fails)
    assert _in_the_diff(tmp_path) == ["a.log", "b.py"]


@pytest.mark.invariant("INV-COD-07")
@pytest.mark.invariant("INV-COD-03")
def test_an_edit_can_be_undone_once_from_a_history_the_guest_cannot_reach(coding):
    service = coding.default
    admission = _admission()

    def edit(**arguments):
        return coding.run(service.call(admission, "file_editor", arguments))

    service.store.ensure(admission.owner_id, admission.thread_id)
    tree = _tree(service, admission)
    real = tree / f"{PATH_CANARY}.py"
    real.write_text("v1\n")
    guest = str(real)
    assert (
        edit(command="str_replace", path=guest, old_str="v1", new_str="v2")["outcome"]
        == "ok"
    )
    assert real.read_text() == "v2\n"

    undone = edit(command="undo_edit", path=guest)
    assert undone["outcome"] == "ok" and real.read_text() == "v1\n"
    again = edit(command="undo_edit", path=guest)
    assert (again["outcome"], again["text"]) == ("refused", coding_session.TEXT_NO_UNDO)
    assert real.read_text() == "v1\n"

    # the history lives beside the tree, never in it, and names no path
    paths = service.store.paths(admission.owner_id, admission.thread_id)
    assert not Path(paths.undo).is_relative_to(tree)
    meta = Path(paths.meta).read_text()
    assert PATH_CANARY not in meta
    assert all(PATH_CANARY not in p.name for p in Path(paths.undo).iterdir())


def _undo_files(paths):
    """The names of the undo history's files, and the ids that the record holds."""
    record = json.loads(Path(paths.meta).read_text())
    ids = [entry["id"] for stack in record["undo"].values() for entry in stack]
    return sorted(p.name for p in Path(paths.undo).iterdir()), sorted(ids)


@pytest.mark.invariant("INV-COD-04", "INV-COD-07")
def test_a_workspace_reads_its_record_back_however_many_files_a_run_edits(coding):
    """A Run may edit hundreds of files, and the record holds each one's undo history: a record
    that is written and cannot be read again would lose the workspace with the next session.
    """
    store = coding.default.store
    where = ("owner_a", "thread_a")
    store.ensure(*where)
    paths = store.paths(*where)
    work = Path(os.path.realpath(paths.tree)) / "work.py"
    work.write_text("hours of work\n")
    for number in range(700):
        store.push_undo(*where, f"/workspace/m{number}.py", {"absent": True})
    assert os.path.getsize(paths.meta) > 65_536

    store.ensure(*where)  # what the next session does first
    assert work.read_text() == "hours of work\n"
    for number in (0, 699):
        path = f"/workspace/m{number}.py"
        assert store.peek_undo(*where, path) == {"absent": True}

    # the longest record that the bounds allow is read whole, with room to spare
    record = json.loads(Path(paths.meta).read_text())
    entry = {"id": "0" * 16, "absent": False}
    record["undo"] = {
        digest(f"/workspace/{number}"): [entry]
        for number in range(workspaces.UNDO_CHANGES)
    }
    longest = json.dumps(record)
    assert len(longest) * 2 < workspaces.RECORD_BYTES
    Path(paths.meta).write_text(longest)
    assert store.meta(*where) == record


@pytest.mark.invariant("INV-COD-06", "INV-COD-07")
@pytest.mark.parametrize("bound", ["changes", "bytes"])
def test_the_undo_history_is_bounded_and_the_file_edited_longest_ago_forgets_first(
    coding, monkeypatch, bound
):
    store = coding.default.store  # three changes of each file
    where = ("owner_a", "thread_a")
    store.ensure(*where)
    paths = store.paths(*where)
    if bound == "changes":
        monkeypatch.setattr(workspaces, "UNDO_CHANGES", 4)
        text = "v{}"
    else:
        # each text takes one block of 4,096 bytes on the disk
        monkeypatch.setattr(workspaces, "UNDO_BYTES", 4 * 4_096)
        text = "v{}" + "x" * 4_000

    def change(path, number):
        data = base64.b64encode(text.format(number).encode()).decode()
        store.push_undo(*where, path, {"absent": False, "data": data})

    def history(path):
        """The versions that undo gives back, newest first."""
        found = []
        while (entry := store.peek_undo(*where, path)) is not None:
            found.append(base64.b64decode(entry["data"]).decode()[:2])
            store.pop_undo(*where, path)
        return found

    for path, number in (("a", 1), ("a", 2), ("b", 3), ("b", 4)):
        change(path, number)
    change("c", 5)  # one more than the bound: a was edited longest ago
    change("a", 6)  # a again, the newest now: b was edited longest ago
    files, ids = _undo_files(paths)
    assert files == ids and len(ids) == 4
    assert history("b") == ["v4"]
    assert history("c") == ["v5"]
    assert history("a") == ["v6", "v2"]
    assert _undo_files(paths) == ([], [])
    assert json.loads(Path(paths.meta).read_text())["undo"] == {}

    # the newest change stays, however large it is
    monkeypatch.setattr(workspaces, "UNDO_CHANGES", 0)
    monkeypatch.setattr(workspaces, "UNDO_BYTES", 0)
    change("a", 7)
    change("b", 8)
    assert history("a") == [] and history("b") == ["v8"]


# --- INV-COD-06: bounded calls and sessions -----------------------------------------------------


@pytest.mark.invariant("INV-COD-06")
def test_output_keeps_its_head_and_tail_and_marks_what_was_left_out():
    collector = helper.Collector(100)
    streamed = "".join(collector.take(f"{n:04d}\n") for n in range(1000))
    view = collector.view()
    assert streamed == view[:50]  # the head is streamed as it comes
    assert view.startswith("0000\n0001\n")
    assert view.endswith("0998\n0999\n")
    assert "[... 4,900 characters omitted ...]" in view
    assert collector.total == 5000 and collector.omitted == 4900
    text, total, truncated = helper.cap_text("x" * 10, 100)
    assert (text, total, truncated) == ("x" * 10, 10, False)


@pytest.mark.invariant("INV-COD-06")
def test_a_shell_call_returns_at_its_timeout_and_its_output_is_capped(coding):
    service = coding(
        max_call_timeout_seconds=1, no_output_seconds=20, max_output_chars=200
    )
    admission = _admission()
    began = time.monotonic()
    slow = coding.run(
        service.call(admission, "terminal", {"command": "sleep 4", "timeout": 600})
    )
    assert time.monotonic() - began < 3.5
    assert slow["still_running"] is True
    assert "[still running after 1 s, the longest timeout of a call]" in slow["text"]
    stopped = coding.run(
        service.call(admission, "terminal", {"command": "C-c", "is_input": True})
    )
    assert stopped["outcome"] == "ok"

    loud = coding.run(
        service.call(admission, "terminal", {"command": "seq 1 5000", "timeout": 1})
    )
    view = loud["text"]
    assert view.startswith("1\n2\n3\n") and "\n5000\n" in view
    assert "characters omitted" in view
    assert loud["truncated"] is True and loud["output_chars"] > 20000
    # the output is cut to its cap, head and tail, with the omission marked; the fact line
    # follows it
    body, _, facts = view.rpartition("\n[exit code: ")
    assert facts.startswith("0] ")
    head, _, tail = re.split(r"\n(\[\.\.\. [\d,]+ characters omitted.* \.\.\.\])\n", body)
    assert len(head) + len(tail) <= 200


@pytest.mark.invariant("INV-COD-06")
def test_a_session_closes_when_it_is_idle_too_old_or_past_its_cpu_time(
    coding, monkeypatch
):
    service = coding(sessions_per_owner=3)

    def opened(thread):
        admission = _admission(thread=thread, run=f"run_{thread}")
        view = _view(service, admission)
        assert (
            coding.run(service.call(admission, "file_editor", view))["outcome"] == "ok"
        )
        return service.sessions[(admission.owner_id, admission.thread_id)]

    idle = opened("idle")
    coding.run(service.sweep(now=idle.last_call_at + service.settings.idle_seconds + 1))
    assert idle.closed_reason == "idle"

    old = opened("old")
    old.last_call_at = old.opened_at + service.settings.lifetime_seconds
    coding.run(service.sweep(now=old.opened_at + service.settings.lifetime_seconds + 1))
    assert old.closed_reason == "lifetime"

    busy = opened("busy")
    monkeypatch.setattr(
        type(busy), "measure_cpu", lambda self: service.settings.cpu_seconds + 1.0
    )
    coding.run(service.sweep(now=busy.last_call_at + 1))
    assert busy.closed_reason == "limit"
    assert service.live_sessions() == []
    assert [
        e[3]["reason_code"] for e in service.events_seen if e[0].endswith("closed")
    ] == [
        "idle",
        "lifetime",
        "limit",
    ]


@pytest.mark.invariant("INV-COD-27")
def test_a_call_that_follows_another_runs_in_no_other_session(coding):
    from sandbox.services.coding.session import TEXT_OTHER_SESSION
    from src.api.entities_api.services import coding_approval

    assert TEXT_OTHER_SESSION == coding_approval.TEXT_OTHER_SESSION
    service = coding.default
    admission = _admission()
    tree = _tree(service, admission)

    def call(number, command, follows=None):
        return coding.run(
            service.call(
                _admission(action_id=f"act_{number}"),
                "terminal",
                {"command": command},
                follows=follows,
            )
        )

    def closed():
        (session,) = service.live_sessions()
        idle = session.last_call_at + service.settings.idle_seconds + 1
        coding.run(service.sweep(now=idle))
        assert session.closed_reason == "idle"

    assert call(1, "mkdir build && cd build")["outcome"] == "ok"
    assert call(2, "touch kept && pwd", follows="act_1")["text"].startswith(
        f"{tree}/build\n"
    )
    closed()
    refused = call(3, "touch ran", follows="act_2")
    assert (refused["outcome"], refused["exit_code"]) == ("refused", None)
    assert refused["text"] == refused["rest"] == TEXT_OTHER_SESSION
    assert refused["session_opened"] is True
    assert sorted(path.name for path in tree.rglob("*")) == ["build", "kept"]
    # once: the model knows it then, whatever its next call names
    assert call(4, "touch ran", follows="act_2")["outcome"] == "ok"
    assert (tree / "ran").exists()
    closed()
    # it says so too when a view has opened the session and said it already
    view = {"command": "view", "path": str(tree)}
    opened = coding.run(service.call(admission, "file_editor", view))
    refused = call(5, "touch again", follows="act_4")
    assert opened["session_opened"] is refused["session_opened"] is True
    assert refused["text"] == TEXT_OTHER_SESSION and not (tree / "again").exists()
    closed()
    # what follows nothing runs in any
    assert call(6, "touch again")["outcome"] == "ok" and (tree / "again").exists()


@pytest.mark.invariant("INV-COD-27")
def test_a_call_that_follows_another_runs_in_no_replaced_shell(coding):
    """The session is the same, but its shell would not be the one that the owner knew."""
    from sandbox.services.coding.helper import TEXT_KEPT_SHELL

    service = coding.default
    tree = _tree(service, _admission())

    def call(number, command, follows=None, **more):
        return coding.run(
            service.call(
                _admission(action_id=f"act_{number}"),
                "terminal",
                {"command": command, **more},
                follows=follows,
            )
        )

    assert call(1, "mkdir build && touch kept")["outcome"] == "ok"
    assert call(2, "cd build && sleep 30", "act_1", timeout=0.5)["still_running"]
    refused = call(3, "rm -r ./*", "act_2")
    assert (refused["outcome"], refused["new_shell"]) == ("refused", True)
    assert refused["rest"] == TEXT_KEPT_SHELL and (tree / "kept").exists()
    # the model has read how the shell stands now
    ran = call(4, "pwd", "act_2")
    assert ran["outcome"] == "ok" and ran["text"].startswith(f"{tree}\n")
    assert "new_shell" not in ran
    # without a yes to it, a command moves the running one aside and runs, as before
    assert call(5, "sleep 30", timeout=0.5)["still_running"]
    ran = call(6, "pwd")
    assert (ran["outcome"], ran["new_shell"]) == ("ok", True)


@pytest.mark.invariant("INV-COD-06")
def test_every_session_bound_has_a_default_and_refuses_a_value_that_is_not_positive():
    from sandbox.services.coding.settings import (
        CodingConfigError,
        coding_settings_from_env,
    )

    defaults = coding_settings_from_env({})
    assert defaults == CodingSettings()
    for name in (
        "idle_seconds",
        "lifetime_seconds",
        "memory_bytes",
        "processes",
        "tmp_bytes",
        "cpu_seconds",
        "call_timeout_seconds",
        "max_call_timeout_seconds",
        "no_output_seconds",
        "max_output_chars",
        "max_edit_bytes",
        "workspace_bytes",
        "sessions_per_owner",
    ):
        assert getattr(defaults, name) > 0, name
    for setting in ("CODING_SESSION_IDLE_SECONDS", "CODING_MAX_OUTPUT_CHARS"):
        for bad in ("0", "-5", "ten"):
            with pytest.raises(CodingConfigError) as refused:
                coding_settings_from_env({setting: bad})
            assert bad not in str(refused.value)


@pytest.mark.invariant("INV-COD-06")
@pytest.mark.parametrize("timeout", [float("nan"), "60", True])
def test_a_timeout_that_no_clock_can_measure_starts_nothing(coding, timeout):
    admission = _admission()
    refused = coding.run(
        coding.default.call(
            admission, "terminal", {"command": "sleep 60", "timeout": timeout}
        )
    )
    assert (refused["outcome"], refused["text"]) == ("refused", helper.TEXT_PARAMETER)
    assert coding.default.sessions == {}


# --- INV-COD-40: an answer of the terminal belongs to its own command ------------------------------


@pytest.fixture
def terminal(tmp_path):
    """The terminal of a session as the guest's helper runs it, with a real bash.

    What a call answers does not depend on the machine's speed. A command that ends by itself is
    waited for; only a call that gives ``silence`` returns after so many seconds without output.
    ``held`` keeps a command running until ``go`` is called. ``pause`` is the time between two
    calls."""
    gate = tmp_path / "go"
    shell = helper.Shell(
        dict(
            workspace=str(tmp_path),
            tmp=str(tmp_path),
            shell="/bin/bash",
            env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TERM": "dumb"},
            max_output_chars=400,
            output_file_bytes=1 << 20,
            output_files_bytes=1 << 23,
            background_commands=4,
            no_output_seconds=10,
            call_timeout_seconds=20,
            max_call_timeout_seconds=30,
        )
    )

    def call(command="", *, silence=10, **more):
        shell.config["no_output_seconds"] = silence
        streamed = []
        result = shell.run({"command": command, **more}, streamed.append)
        # what a client was streamed, and then the rest, is the output that the model gets
        output = "".join(streamed) + result["rest"]
        assert result["text"].startswith(output.strip("\n"))
        assert result["truncated"] or len(output) == result["output_chars"]
        return result

    def pause(until=lambda: not shell.running):
        """No call comes until ``until`` is true; the helper listens meanwhile."""
        come, send = os.pipe()
        deadline = time.monotonic() + 10

        def next_call():
            while not until() and time.monotonic() < deadline:
                time.sleep(0.02)
            os.write(send, b"x")

        caller = threading.Thread(target=next_call)
        caller.start()
        shell.listen(come)
        caller.join()
        os.close(come)
        os.close(send)
        assert until()

    call.shell = shell
    call.pause = pause
    call.held = f"until [ -e {gate} ]; do sleep 0.02; done"
    call.go = gate.touch
    call.wait = lambda: gate.unlink(missing_ok=True)  # the next command that is held waits again
    call.own = lambda: [call(f"echo {n}; (exit {n})")["exit_code"] for n in (0, 5, 0)]
    yield call
    shell.kill_everything(reset=True)


def _left_running(terminal, command, listening=True):
    """Start a command that holds until its call has returned, and let it end while there is no
    call: the helper was listening, or finds the end with the next call."""
    terminal.wait()
    slow = terminal(command, silence=0.3)
    assert slow["still_running"] is True and slow["exit_code"] is None
    assert slow["text"].startswith(
        "[still running after 0.3 s without new output] [an empty command waits for it"
    )
    terminal.go()
    if listening:
        terminal.pause()
    else:
        ended, _, _ = helper.select.select([terminal.shell.marker], [], [], 10)
        assert ended, "the command did not end"


@pytest.mark.invariant("INV-COD-40")
@pytest.mark.parametrize("listening", [True, False])
def test_a_command_that_ended_unnoticed_is_told_and_the_next_one_runs(
    terminal, listening
):
    held = terminal.held
    _left_running(terminal, f"{held}; echo 2 failed; (exit 3)", listening)
    result = terminal("echo next")
    told = re.match(
        r"\[the command before this one has ended with exit code 3 after ([\d.]+) s; its last "
        r"output:\]\n2 failed\n\[the output of this command:\]\nnext\n\[exit code: 0\] ",
        result["text"],
    )
    assert told and 0.3 <= float(told[1]) < 10
    assert (result["outcome"], result["exit_code"]) == ("ok", 0)

    _left_running(terminal, f"{held}; (exit 4)", listening)  # it said nothing more
    result = terminal("(exit 6)")
    assert re.match(
        r"\[the command before this one has ended with exit code 4 after [\d.]+ s\]\n"
        r"\[the output of this command:\]\n\[exit code: 6\] ",
        result["text"],
    )

    # its last output gets half of what an answer may hold, and the cut is said
    _left_running(terminal, f"{held}; seq 1 2000; echo 7 failed", listening)
    result = terminal("seq 5001 9000")
    earlier, _, own = result["text"].partition("\n[the output of this command:]\n")
    assert "\n1\n2\n" in earlier and "characters omitted" in earlier
    assert earlier.endswith("\n2000\n7 failed")
    assert own.startswith("5001\n") and "\n9000\n[exit code: 0] " in own
    assert result["truncated"] is True
    said = re.sub(r"\[[^]]+\]", "", result["text"])  # without the lines of facts
    assert len(said) < 420
    # and a cut of that output alone is said as well
    _left_running(terminal, f"{held}; seq 1 2000", listening)
    assert terminal("true")["truncated"] is True
    assert terminal("true")["truncated"] is False


@pytest.mark.invariant("INV-COD-40")
def test_a_command_goes_on_and_ends_while_no_call_reads_its_terminal(coding):
    """Through the service: a program that has much to say stops when nobody reads its terminal."""
    service = coding(no_output_seconds=3)
    admission = _admission()

    def call(command):
        return coding.run(service.call(admission, "terminal", {"command": command}))

    held = "until [ -e go ]; do sleep 0.02; done"
    slow = call(f"{held}; seq 1 50000; touch ended; (exit 1)")
    assert slow["still_running"] is True
    tree, deadline = _tree(service, admission), time.monotonic() + 20
    (tree / "go").touch()
    while not (tree / "ended").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (tree / "ended").exists(), "the command did not end by itself"
    time.sleep(1)  # it wrote that file just before its end
    result = call("echo next")
    assert result["text"].startswith(
        "[the command before this one has ended with exit code 1 after "
    )
    assert (
        "\n50000\n[the output of this command:]\nnext\n[exit code: 0] "
        in result["text"]
    )
    assert call("(exit 5)")["exit_code"] == 5


@pytest.mark.invariant("INV-COD-40")
@pytest.mark.parametrize("late", ["", "echo hi", "C-c", "C-d"])
@pytest.mark.parametrize("listening", [True, False])
def test_input_that_comes_after_the_end_is_not_sent_and_later_answers_keep_their_ends(
    terminal, late, listening
):
    terminal("kept=1")
    _left_running(terminal, f"{terminal.held}; echo slow; (exit 3)", listening)
    result = terminal(late, is_input=True)
    assert result["exit_code"] == 3 and result["still_running"] is False
    assert result["text"].startswith("slow\n[exit code: 3] [working directory: /")
    assert (helper.TEXT_INPUT_LATE in result["text"]) is bool(late)
    duration = re.search(r"\[duration: ([\d.]+) s\]$", result["text"])
    assert 0.3 <= float(duration[1]) < 10  # of the command, not of this call
    assert terminal.own() == [0, 5, 0]
    assert terminal("echo $kept")["text"].startswith("1\n")  # and it is the same shell
    nothing = terminal(late, is_input=True)
    assert nothing["text"] == helper.TEXT_NOTHING_RUNNING


@pytest.mark.invariant("INV-COD-40")
@pytest.mark.parametrize("unread", ["touch typed", "C-d"])
def test_what_a_command_leaves_unread_is_never_run_as_a_command(
    terminal, unread, tmp_path
):
    terminal("kept=1")
    slow = terminal(f"{terminal.held}; echo slow", silence=0.3)
    assert slow["still_running"] is True
    typed = terminal(unread, is_input=True, silence=0.3)
    assert typed["still_running"] is True
    terminal.go()
    ended = terminal(timeout=10)
    assert ended["text"].startswith("slow\n[exit code: 0] ")
    assert terminal.own() == [0, 5, 0]
    assert terminal("echo $kept")["text"].startswith("1\n")
    assert not (tmp_path / "typed").exists()


@pytest.mark.invariant("INV-COD-40")
def test_only_input_is_typed_into_a_running_command(terminal):
    terminal("read -r line; echo got=$line", silence=0.3)
    for only_read in ("", "  "):
        assert terminal(only_read, silence=0.3)["still_running"] is True
    assert terminal("one", is_input=True)["text"].startswith("got=one\n[exit code: 0] ")


@pytest.mark.invariant("INV-COD-40")
def test_a_line_that_slips_in_after_the_end_reports_no_end(terminal):
    """Between the look at the running command and the write to its terminal the command can
    end: then the shell itself gets the text, whatever the helper does."""
    _left_running(terminal, f"{terminal.held}; (exit 3)", listening=False)
    os.write(terminal.shell.fd, b"sleep 0.5; echo slipped; false\n")
    result = terminal("echo mine; (exit 7)", timeout=10)
    assert result["exit_code"] == 7
    assert "\nmine\n[exit code: 7] " in result["text"]
    assert terminal.own() == [0, 5, 0]


@pytest.mark.invariant("INV-COD-40")
def test_only_the_end_of_the_command_that_is_waited_for_is_taken(terminal):
    descriptor = helper.MARKER_FD
    result = terminal(f"echo '0 0 L3g=' >&{descriptor}; echo x >&{descriptor}; false")
    assert result["exit_code"] == 1
    assert terminal.own() == [0, 5, 0]


@pytest.mark.invariant("INV-COD-40")
def test_a_command_that_takes_the_low_descriptors_still_ends(terminal):
    for number in range(3, 10):
        assert terminal(f"exec {number}>&1; echo {number}")["exit_code"] == 0
    assert terminal.own() == [0, 5, 0]


@pytest.mark.invariant("INV-COD-40")
def test_a_call_that_gives_a_timeout_is_given_it_however_silent_its_command_is(
    terminal,
):
    whole = terminal("sleep 0.9; echo done; (exit 2)", timeout=10, silence=0.3)
    assert whole["text"].startswith("done\n[exit code: 2] ")

    began = time.monotonic()
    terminal("sleep 30", silence=0.3)  # without one, silence ends the wait
    assert time.monotonic() - began < 10
    time.sleep(0.4)
    began = time.monotonic()
    again = terminal(silence=0.3)  # and an empty command waits anew
    assert again["still_running"] is True
    assert time.monotonic() - began >= 0.3
    began = time.monotonic()
    waited = terminal(timeout=1, silence=0.3)
    assert time.monotonic() - began >= 1
    assert waited["still_running"] is True
    assert waited["text"].startswith(
        "[still running after the call's timeout of 1 s] [an empty command waits for it"
    )
    assert terminal("C-c", is_input=True)["exit_code"] == 130


@pytest.mark.invariant("INV-COD-40")
def test_a_command_that_was_not_run_is_told_so(terminal, tmp_path):
    for number in range(4):
        terminal(f"sleep 30; echo {number}", background=True, timeout=1)
    terminal(f"{terminal.held}; echo slow; (exit 3)", silence=0.3)
    for more in ({}, {"background": True}):
        refused = terminal("touch wrong", **more)
        assert (refused["outcome"], refused["still_running"]) == ("refused", False)
        assert refused["text"].startswith(
            "[this command was not run: 4 commands run in the background, which is the most; "
            "wait for one with its background_id and an empty command, or stop it with reset]\n"
        )
    terminal.go()
    ended = terminal(timeout=10)  # and the running one is as it was
    assert ended["text"].startswith("slow\n[exit code: 3] ")
    assert not (tmp_path / "wrong").exists()


@pytest.mark.invariant("INV-COD-40")
@pytest.mark.parametrize("listening", [True, False])
def test_a_shell_that_ended_unnoticed_is_told_with_its_command(terminal, listening):
    def ends_with(command):
        shell = terminal.shell.pid
        _left_running(terminal, command, listening)
        if not listening:  # its descriptors close before the process ends
            os.waitid(os.P_PID, shell, os.WEXITED | os.WNOWAIT)

    terminal("kept=1")
    ends_with(f"{terminal.held}; echo last words; exit 7")
    result = terminal("echo kept=$kept")
    assert re.match(
        r"\[the command before this one has ended with exit code 7 after [\d.]+ s; its last "
        r"output:\]\nlast words\n\[the shell exited; a new shell was started\]\n"
        r"\[the output of this command:\]\nkept=\n\[exit code: 0\] ",
        result["text"],
    )

    ends_with(f"{terminal.held}; echo last words; exit 7")
    result = terminal()
    assert result["exit_code"] == 7
    assert result["text"].startswith("last words\n[exit code: 7] ")
    assert helper.TEXT_NEW_SHELL in result["text"]

    def killed():  # a shell that ends with no command running
        shell = terminal.shell.pid
        os.kill(shell, signal.SIGKILL)
        if listening:
            terminal.pause(lambda: terminal.shell.pid not in (shell, None))
        else:
            os.waitid(os.P_PID, shell, os.WEXITED | os.WNOWAIT)

    killed()
    result = terminal("echo next")
    assert result["text"].startswith(
        "[the shell exited; a new shell was started]\n[the output of this command:]\nnext\n"
    )
    _left_running(terminal, f"mkdir sub; cd sub; {terminal.held}; (exit 3)", listening)
    killed()  # after an end that no answer has told yet
    result = terminal()
    assert re.search(
        r"^\[exit code: 3\] \[working directory: [^\]]*(?<!/sub)\] "
        r"\[the shell exited; a new shell was started\] \[duration: ",
        result["text"],
    )
    assert terminal.own() == [0, 5, 0]


@pytest.mark.invariant("INV-COD-40")
def test_the_end_of_a_shell_is_heard_although_a_process_it_left_holds_its_terminal(
    terminal,
):
    began = time.monotonic()
    _left_running(terminal, f"sleep 20 & {terminal.held}; exit 7")
    assert time.monotonic() - began < 5
    assert terminal()["exit_code"] == 7


@pytest.mark.invariant("INV-COD-40")
def test_a_terminal_that_was_closed_does_not_keep_the_helper_busy(terminal):
    # its end can no longer be told
    slow = terminal(f"exec {helper.MARKER_FD}>&-", silence=0.3)
    assert slow["still_running"] is True
    looks, take = [], terminal.shell._take
    terminal.shell._take = lambda *args: looks.append(1) or take(*args)
    until = time.monotonic() + 0.5
    terminal.pause(lambda: time.monotonic() > until)
    assert 1 <= len(looks) <= 10
    assert terminal(timeout=1)["still_running"] is True
    assert len(looks) <= 25
    terminal.shell._take = take
    assert terminal("echo new", reset=True)["text"].startswith("new\n[exit code: 0] ")


@pytest.mark.invariant("INV-COD-40")
def test_a_command_starts_with_what_the_one_before_it_left(terminal):
    terminal("set -- a b; (exit 9)")
    assert terminal('echo "$? $# $1"')["text"].startswith("9 2 a\n")
    # nothing of what the terminal types or reports for itself is a command's output
    terminal("set -u; IFS=1; PS1='(env) '; set -x")
    traced = terminal("echo traced")["text"]
    assert "\n++ echo traced\ntraced\n[exit code: 0] " in traced
    assert "__pd" not in traced and "(env)" not in traced
    terminal("set +x; PS1='(env) '")
    assert terminal("echo plain")["text"].startswith("plain\n[exit code: 0] ")
    assert terminal.own() == [0, 5, 0]


@pytest.mark.invariant("INV-COD-40")
def test_what_a_background_process_writes_between_two_calls_is_kept(terminal, tmp_path):
    written = (tmp_path / "written").exists
    terminal(f"({terminal.held}; echo from the background; touch written) &")
    terminal.go()
    terminal.pause(written)
    result = terminal()
    assert result["text"] == f"from the background\n{helper.TEXT_NOTHING_TO_READ}"
    (tmp_path / "written").unlink()
    terminal.wait()
    terminal(f"({terminal.held}; echo from the background; touch written) &")
    terminal.go()
    terminal.pause(written)
    assert terminal("echo mine")["text"].startswith("from the background\nmine\n")


@pytest.mark.invariant("INV-COD-27")
@pytest.mark.invariant("INV-COD-40")
@pytest.mark.invariant("INV-COD-45")
@pytest.mark.invariant("INV-COD-46")
def test_the_model_is_told_when_a_call_returns_and_what_becomes_of_its_command():
    (tool, *_others) = coding_tool.tool_definitions("build")
    description = tool["function"]["description"]
    defaults = CodingSettings()
    assert (
        "A call returns when the command finishes or at its timeout in seconds "
        f"({defaults.call_timeout_seconds} unless you give one, at most "
        f"{defaults.max_call_timeout_seconds}); without one of yours it also returns after "
        f"{defaults.no_output_seconds} seconds without new output, so give one to a command "
        "that may be silent for longer, such as a long test run."
    ) in description
    # a command that goes on, one in the background, a long output, and before a task's first
    # command where that one will run
    for said in (
        "Each task starts in a new shell, in the workspace and with an empty /tmp",
        "an empty command waits for it and reads more output",
        "another command moves it to the background",
        f"at most {['none', 'one', 'two', 'three', 'four'][defaults.background_commands]} run",
        "names the file that has all of it",
    ):
        assert said in description, said


# --- INV-COD-33: the service's own bounds, the sessions it holds and the workspaces an owner has ---


@pytest.mark.invariant("INV-COD-33")
def test_the_two_new_bounds_are_read_by_their_names_and_refuse_what_is_not_positive():
    from sandbox.services.coding.settings import (
        CodingConfigError,
        coding_settings_from_env,
    )

    defaults = coding_settings_from_env({})
    assert (defaults.sessions_total, defaults.workspaces_per_owner) == (8, 10)
    read = coding_settings_from_env(
        {
            "CODING_SESSIONS_TOTAL": "5",
            "CODING_WORKSPACES_PER_OWNER": "7",
            "CODING_SESSIONS_PER_OWNER": "3",
        }
    )
    assert (read.sessions_total, read.workspaces_per_owner) == (5, 7)
    assert read.sessions_per_owner == 3
    for setting in ("CODING_SESSIONS_TOTAL", "CODING_WORKSPACES_PER_OWNER"):
        for bad in ("0", "-5", "ten"):
            with pytest.raises(CodingConfigError) as refused:
                coding_settings_from_env({setting: bad})
            assert setting in str(refused.value) and bad not in str(refused.value)


@pytest.mark.invariant("INV-COD-33")
def test_the_service_holds_at_most_its_total_of_sessions_and_a_refusal_opens_nothing(
    coding,
):
    service = coding(sessions_total=2, sessions_per_owner=5)

    def call(owner, thread="thread_a"):
        admission = _admission(owner=owner, thread=thread, run=f"run_{owner}_{thread}")
        view = _view(service, admission)
        return admission, coding.run(service.call(admission, "file_editor", view))

    first, one = call("owner_a")
    _second, two = call("owner_b")
    assert (one["outcome"], two["outcome"]) == ("ok", "ok")
    # the next one, of another owner or of the same, is refused, in words of its own, before a
    # workspace is made or a sandbox started
    third, refused = call("owner_c")
    assert (refused["outcome"], refused["text"]) == (
        "refused",
        coding_session.TEXT_SANDBOX_FULL,
    )
    assert coding_session.TEXT_SANDBOX_FULL != coding_session.TEXT_TOO_MANY
    assert not Path(service.store.paths("owner_c", "thread_a").directory).exists()
    _fourth, again = call("owner_a", "thread_b")
    assert again["text"] == coding_session.TEXT_SANDBOX_FULL
    assert len(service.live_sessions()) == 2
    assert [e[0] for e in service.events_seen] == ["coding_session_opened"] * 2
    # a session that is live goes on, when the service is full
    view = _view(service, first)
    assert coding.run(service.call(first, "file_editor", view))["outcome"] == "ok"
    # a session that closes makes room for one
    assert coding.run(service.close_run(first.run_id, "run_ended")) == 1
    assert call("owner_c")[1]["outcome"] == "ok"


@pytest.mark.invariant("INV-COD-33")
def test_no_number_of_calls_at_once_passes_the_total_and_a_failed_start_gives_its_place_back(
    coding, monkeypatch
):
    service = coding(sessions_total=2, sessions_per_owner=5)
    owners = [f"owner_{index}" for index in range(5)]
    admissions = [_admission(owner=o, run=f"run_{o}") for o in owners]

    async def together():
        return await asyncio.gather(
            *(service.call(a, "file_editor", _view(service, a)) for a in admissions)
        )

    answers = coding.run(together())
    assert sorted(a["outcome"] for a in answers) == [
        "ok",
        "ok",
        "refused",
        "refused",
        "refused",
    ]
    assert {a["text"] for a in answers if a["outcome"] == "refused"} == {
        coding_session.TEXT_SANDBOX_FULL
    }
    assert len(service.live_sessions()) == 2
    # a start that fails is not a session: nobody is refused for its place afterwards
    fresh = coding(sessions_total=1, sessions_per_owner=5)
    real = fresh._open

    async def failing(admission, environment):
        raise coding_session.SessionFailed("canary-start-failure")

    monkeypatch.setattr(fresh, "_open", failing)
    broken = _admission(owner="owner_x", run="run_x")
    answer_ = coding.run(fresh.call(broken, "file_editor", _view(fresh, broken)))
    assert answer_["text"] == coding_session.TEXT_UNAVAILABLE
    assert "canary-start-failure" not in json.dumps(answer_)
    assert fresh._opening == set()
    monkeypatch.setattr(fresh, "_open", real)
    later = _admission(owner="owner_y", run="run_y")
    assert (
        coding.run(fresh.call(later, "file_editor", _view(fresh, later)))["outcome"]
        == "ok"
    )


@pytest.mark.invariant("INV-COD-05", "INV-COD-33")
def test_no_number_of_calls_at_once_passes_an_owners_runs_or_a_runs_explorers(
    coding, monkeypatch
):
    """The owner's limit counts Runs and a Run holds at most its number of explorers: the
    sessions that are being opened count, so that calls that begin together pass neither.
    """

    async def together(service, calls):
        return await asyncio.gather(
            *(service.call(a, "file_editor", _view(service, a)) for a in calls)
        )

    # four Runs of one owner at once, two allowed
    service = coding(sessions_per_owner=2, sessions_total=8)
    runs = [
        _admission(thread=f"thread_{n}", run=f"run_{n}", attempt=f"att_{n}")
        for n in range(4)
    ]
    answers = coding.run(together(service, runs))
    assert sorted(a["outcome"] for a in answers) == ["ok", "ok", "refused", "refused"]
    assert {a["text"] for a in answers if a["outcome"] == "refused"} == {
        coding_session.TEXT_TOO_MANY
    }
    assert len(service.live_sessions()) == 2 and service._opening == set()
    # a refusal opened no directory
    refused = [r for r, a in zip(runs, answers) if a["outcome"] == "refused"]
    for admission in refused:
        assert not Path(
            service.store.paths("owner_a", admission.thread_id).directory
        ).exists()
    # the Runs that are live go on, and a Run that ends makes room for another
    held = next(r for r, a in zip(runs, answers) if a["outcome"] == "ok")
    assert coding.run(service.close_run(held.run_id, "run_ended")) == 1
    again = refused[0]
    assert (
        coding.run(service.call(again, "file_editor", _view(service, again)))["outcome"]
        == "ok"
    )

    # four explorers of one Run at once, two allowed
    monkeypatch.setattr(coding_service, "EXPLORERS_PER_RUN", 2)
    service = coding(sessions_per_owner=5, sessions_total=8)
    parent = _admission()
    assert (
        coding.run(service.call(parent, "file_editor", _view(service, parent)))[
            "outcome"
        ]
        == "ok"
    )
    explorers = [
        _admission(
            run=f"run_x{n}", attempt=f"att_x{n}", mode="plan", parent_run_id="run_a"
        )
        for n in range(4)
    ]
    answers = coding.run(together(service, explorers))
    assert sorted(a["outcome"] for a in answers) == ["ok", "ok", "refused", "refused"]
    assert {a["text"] for a in answers if a["outcome"] == "refused"} == {
        coding_session.TEXT_TOO_MANY
    }
    assert len(service.live_sessions()) == 3 and service._opening == set()


@pytest.mark.invariant("INV-COD-33")
def test_an_owner_has_at_most_the_workspaces_that_the_deployment_allows(coding):
    service = coding(workspaces_per_owner=2)
    store = service.store

    def made(owner, thread):
        return coding.run(service.create(owner, thread))

    assert made("owner_a", "t1")["state"] == "ready"
    assert made("owner_a", "t2")["state"] == "ready"
    with pytest.raises(WorkspaceError) as refused:
        made("owner_a", "t3")
    assert refused.value.code == "limit"
    assert not Path(store.paths("owner_a", "t3").directory).exists()
    assert store.count("owner_a") == 2
    # a thread that has a workspace replaces it: that is not another one
    assert made("owner_a", "t1")["state"] == "ready"
    # another owner is not counted, and an owner's staging directory or link is not a workspace
    assert made("owner_b", "t1")["state"] == "ready"
    account = Path(store.paths("owner_a", "t1").account)
    (account / "staging-0123").mkdir()
    # a link that the guest left, to a directory that exists (another owner's workspace)
    other_directory = Path(store.paths("owner_b", "t1").directory)
    (account / "thread-linked").symlink_to(other_directory, True)
    (account / "thread-dangling").symlink_to(account / "thread-" / "none", True)
    assert store.count("owner_a") == 2
    # deleting one makes room for one
    assert coding.run(service.delete("owner_a", "t2")) is True
    assert made("owner_a", "t3")["state"] == "ready"
    with pytest.raises(WorkspaceError):
        made("owner_a", "t4")


@pytest.mark.invariant("INV-COD-33")
def test_an_import_or_a_clone_that_would_pass_the_limit_is_refused_before_it_starts_and_again_when_it_lands(
    coding,
):
    service = coding(workspaces_per_owner=2)
    store = service.store
    coding.run(service.create("owner_a", "t1"))
    account = Path(store.paths("owner_a", "t1").account)

    def staging_directories():
        return sorted(
            p.name for p in account.iterdir() if p.name.startswith("staging-")
        )

    # one place left: the first import takes a staging directory; a workspace that lands first
    # takes the place, and the import that lands later is refused with nothing left behind
    staging = store.staging("owner_a", "t_new")
    assert len(staging_directories()) == 1
    coding.run(service.create("owner_a", "t_other"))
    with pytest.raises(WorkspaceError) as late:
        store.install_import("owner_a", "t_new", staging, source_sha256=None, files=0)
    assert late.value.code == "limit"
    assert not Path(store.paths("owner_a", "t_new").directory).exists()
    # no place left: a start is refused before it makes a staging directory
    before = staging_directories()
    with pytest.raises(WorkspaceError) as early:
        store.staging("owner_a", "t_third")
    assert early.value.code == "limit" and staging_directories() == before
    # and an import for a thread that has a workspace is not another one
    again = store.staging("owner_a", "t1")
    installed = store.install_import(
        "owner_a", "t1", again, source_sha256="a" * 64, files=0
    )
    assert installed["thread_id"] == "t1" and store.count("owner_a") == 2


@pytest.mark.invariant("INV-COD-33")
def test_two_creations_at_once_cannot_both_pass_the_owners_limit(coding, monkeypatch):
    service = coding(workspaces_per_owner=2)
    store = service.store
    real = type(store).count

    def slow(self, owner_id):
        found = real(self, owner_id)
        time.sleep(
            0.05
        )  # every creation has counted before the first one has made its directory
        return found

    monkeypatch.setattr(type(store), "count", slow)
    refused: list = []

    def create(thread):
        try:
            store.create_empty("owner_c", thread)
        except WorkspaceError as error:
            refused.append(error.code)

    threads = [threading.Thread(target=create, args=(f"t{n}",)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    monkeypatch.setattr(type(store), "count", real)
    assert store.count("owner_c") == 2
    assert refused == ["limit"] * 4


@pytest.mark.invariant("INV-COD-33")
def test_two_imports_at_once_cannot_both_pass_the_owners_limit(coding, monkeypatch):
    service = coding(workspaces_per_owner=2)
    store = service.store
    real = type(store).count

    def slow(self, owner_id):
        found = real(self, owner_id)
        time.sleep(
            0.05
        )  # every import has counted before the first one has made its directory
        return found

    monkeypatch.setattr(type(store), "count", slow)
    refused: list = []

    def land(thread):
        try:
            staging = store.staging("owner_d", thread)
            store.install_import(
                "owner_d", thread, staging, source_sha256=None, files=0
            )
        except WorkspaceError as error:
            refused.append(error.code)

    threads = [threading.Thread(target=land, args=(f"t{n}",)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    monkeypatch.setattr(type(store), "count", real)
    assert store.count("owner_d") == 2
    assert refused == ["limit"] * 4


@pytest.mark.invariant("INV-COD-33")
def test_a_coding_call_for_a_thread_without_a_workspace_is_refused_at_the_limit_in_words_of_its_own(
    coding,
):
    service = coding(workspaces_per_owner=1, sessions_per_owner=5)
    coding.run(service.create("owner_a", "t1"))
    new = _admission(thread="t2", run="run_t2")
    answered = coding.run(service.call(new, "file_editor", _view(service, new)))
    assert (answered["outcome"], answered["text"]) == (
        "refused",
        coding_session.TEXT_WORKSPACES,
    )
    assert service.live_sessions() == [] and service.events_seen == []
    assert not Path(service.store.paths("owner_a", "t2").directory).exists()
    assert coding_session.TEXT_WORKSPACES not in (
        coding_session.TEXT_TOO_MANY,
        coding_session.TEXT_UNAVAILABLE,
    )
    # the thread that has its workspace works, and so does another owner's
    mine = _admission(thread="t1", run="run_t1")
    assert (
        coding.run(service.call(mine, "file_editor", _view(service, mine)))["outcome"]
        == "ok"
    )
    theirs = _admission(owner="owner_b", thread="t1", run="run_b")
    assert (
        coding.run(service.call(theirs, "file_editor", _view(service, theirs)))[
            "outcome"
        ]
        == "ok"
    )


@pytest.mark.invariant("INV-COD-33")
def test_the_limit_reaches_the_owner_as_a_429_with_a_fixed_text_by_every_route(
    monkeypatch,
):
    from sandbox.routers.coding import _workspace_error
    from src.api.entities_api.services import coding_workspaces

    # the package attribute of the same name is the router object, not the module
    workspaces_router = importlib.import_module(
        "src.api.entities_api.routers.workspaces_router"
    )
    refusal = _workspace_error(WorkspaceError("limit"))
    assert (refusal.status_code, refusal.detail) == (429, "limit")
    # Core turns the sandbox's 429 into its own fixed text, whatever the body says
    shown = coding_workspaces._failure(
        httpx.Response(429, json={"detail": "limit: /srv/canary-path"})
    )
    assert (shown.status_code, shown.text) == (429, coding_workspaces.TEXT_LIMIT)
    assert "canary" not in shown.text
    assert workspaces_router._refused(shown).status_code == 429
    assert workspaces_router._refused(shown).detail == coding_workspaces.TEXT_LIMIT
    # the clone has its own client of the route, and the same answer
    monkeypatch.setenv("SANDBOX_SERVER_URL", "http://sandbox.invalid:8000")
    monkeypatch.setenv("ADMIN_API_KEY", "service-key")
    monkeypatch.setattr(
        coding_workspaces,
        "_client",
        lambda seconds: httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(429, json={"detail": "limit"})
            )
        ),
    )
    with pytest.raises(coding_workspaces.WorkspaceFailure) as cloned:
        coding_workspaces.clone(
            "owner_a",
            "thread_a",
            socket="s",
            host="github.com",
            full_name="o/r",
            repository_id=1,
            branch="b",
            base="main",
            seconds=30,
        )
    assert (cloned.value.status_code, cloned.value.text) == (
        429,
        coding_workspaces.TEXT_LIMIT,
    )


# --- INV-COD-28: explorer sub-runs, read-only helpers on the Run's own workspace ---------------

from src.api.entities_api.services import coding_explore  # noqa: E402

EXPLORING = {"type": "coding", "mode": "build", "explore": True}
TASK_CANARY = "canary-task-3d71"
REPORT_CANARY = "canary-report-c48e"
CORE_KEY = "pd-owner-key-explorers"


def _explore_bundle(db, make, *, mode="build"):
    bundle = _bundle(db, make, mode=mode)
    bundle.run.tools = [{**EXPLORING, "mode": mode}]
    db.commit()
    return bundle


class _Explorers:
    """Core's completions route as the engine's explorers reach it (``stream_run``).

    Each explorer's Run streams what the test scripted for its number. A call that it makes is
    first presented to Core's real admission, as the sandbox service does: an Action of the
    explorer's Run under the explorer's own attempt, with the call's token claims. A Run that
    streams to its end is completed first, as its engine does before the route ends.
    """

    def __init__(self, db, script):
        self.db = db
        self.script = script
        self.started: list = []
        self.admitted: dict = {}
        self.waiting = False

    @property
    def requests(self) -> list:
        """The explorers' requests in the order of their numbers (they start in parallel)."""
        return sorted(self.started, key=lambda request: request.index)

    def _explorer(self, run_id):
        self.db.expire_all()
        run = self.db.get(Run, run_id)
        return run, run.meta_data[coding_explore.METADATA_KEY]

    async def _admit_call(self, run_id):
        from projectdavid_orm.enums import StatusEnum

        from src.api.entities_api.services.actions_service import ActionService

        opened = await open_session(run_id, budget=200)
        _set(self.db, Run, run_id, status=StatusEnum.in_progress)
        action = ActionService().create_action(
            validator.ActionCreate(
                tool_name="terminal",
                run_id=run_id,
                tool_call_id="call_explorer",
                function_args={"operation": "command"},
            ),
            harness_epoch_id=opened.session.epoch_id,
        )
        return _admit(_claims(run_id, opened.session.epoch_id, action.id)), action.id

    @staticmethod
    async def _pass(seconds):
        """Let this time pass; ``asyncio.sleep`` is none in these proofs (``no_pause``)."""
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.Event().wait(), seconds)

    async def stream(self, parent, payload, seconds):
        from projectdavid_orm.enums import StatusEnum

        run, binding = self._explorer(payload["run_id"])
        index = binding["index"]
        self.started.append(
            SimpleNamespace(
                parent=parent, payload=dict(payload), seconds=seconds, index=index
            )
        )
        for step in self.script.get(index, [("say", "Nothing found.")]):
            kind = step[0]
            if kind == "say":
                yield {"type": "content", "content": step[1], "run_id": run.id}
            elif kind == "model_call":
                yield {"type": "status", "status": "started", "run_id": run.id}
            elif kind == "call":
                admitted, action_id = await self._admit_call(run.id)
                self.admitted[index] = admitted
                call_frame = {
                    "type": "coding_call",
                    "run_id": run.id,
                    "action_id": action_id,
                    "tool": "terminal",
                    "operation": "command",
                    "command": step[1],
                }
                yield call_frame
            elif kind == "refused":
                raise coding_explore.Refused("The route refused the explorer's Run.")
            elif kind == "broken":
                raise ValueError("The explorer's stream ended early.")
            elif kind == "hang":
                await asyncio.Event().wait()
            elif kind == "event":
                # one more call of the same Action, a hundred in a second
                await self._pass(0.01)
                yield {**call_frame, "command": step[1]}
            elif kind == "wait":
                self.waiting = True
                await self._pass(step[1])
                self.waiting = False
            elif kind == "run_failed":
                # the stream ended, but the Run itself failed
                _set(self.db, Run, run.id, status=StatusEnum.failed)
                return
        _set(self.db, Run, run.id, status=StatusEnum.completed)


def _explore_play(db, bundle, script, explorers, monkeypatch, *, seconds=None, **play):
    """Play ``script`` with the explorers' route replaced by ``explorers``."""
    monkeypatch.setenv("ASSISTANTS_BASE_URL", "http://core.test/")
    monkeypatch.setattr(coding_explore, "stream_run", explorers.stream)
    if seconds is not None:
        monkeypatch.setattr(
            coding_explore, "explorer_seconds", lambda environ=None: seconds
        )
    return _play_with_key(db, bundle, script, **play)


def _play_with_key(
    db, bundle, script, *, close_after=None, on_task=None, on_turn=None, gone=None
):
    """``_play`` with the owner's key on the request, as the completions route passes it;
    ``close_after(frame)`` closes the stream after the frame for which it is true, and
    ``on_task(task)`` is given the request's task, which a test may cancel once. The client of
    the request goes away when the event ``gone`` is set: the route's own response then cancels
    the task again at every wait, as in a server, and nothing that it started may go on."""
    attrs = {
        "script": list(script),
        "played": [],
        "on_turn": staticmethod(on_turn) if on_turn is not None else None,
    }
    engine = type("ScriptedEngine", (_engine_class(),), attrs)(
        assistant_id=bundle.assistant.id,
        thread_id=bundle.thread.id,
        assistant_cache_service=_Cache(True),
        assistant_config={"agent_mode": True},
    )
    engine.assistant_id = bundle.assistant.id
    engine.stub_config = _AssistantConfig([EXPLORING])
    frames: list = []

    def seen(frame):
        frames.append(json.loads(frame))
        return close_after is not None and close_after(frames[-1])

    async def to_a_client_that_goes_away(stream):
        from src.api.entities_api.routers.inference_router import (
            _ExecutionStreamingResponse,
        )

        async def receive():
            await gone.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message.get("body", b"").startswith(b"{"):
                seen(message["body"])

        await _ExecutionStreamingResponse(stream)({"type": "http"}, receive, send)
        assert asyncio.all_tasks() == {asyncio.current_task()}

    async def go():
        if on_task is not None:
            on_task(asyncio.current_task())
        stream = engine.process_conversation(
            bundle.thread.id,
            None,
            bundle.run.id,
            bundle.assistant.id,
            "bedrock/coder",
            api_key="deployment-provider-key",
            project_david_api_key=CORE_KEY,
        )
        if gone is not None:
            return await to_a_client_that_goes_away(stream)
        try:
            async for frame in stream:
                if seen(frame):
                    break
        finally:
            await stream.aclose()

    try:
        asyncio.run(go())
    except asyncio.CancelledError:
        if on_task is None:
            raise
    db.expire_all()
    return frames, db.get(Run, bundle.run.id), engine


def _explore_frames(frames):
    return [f for f in frames if f.get("type") == "coding_explore"]


@pytest.mark.invariant("INV-COD-28")
def test_explorers_are_declared_by_a_boolean_where_the_deployment_allows_them():
    def refusal(entry, *functions, environ=None):
        return coding_tool.declaration_refusal(
            [entry, *[_function(name) for name in functions]],
            agent_mode="autonomous",
            environ={} if environ is None else environ,
        )

    assert refusal(EXPLORING) is None
    assert coding_tool.declaration([EXPLORING]) == {
        "mode": "build",
        "environment": "standard",
        "network": "none",
        "explore": True,
    }
    for mode in ("plan", "approve"):
        assert refusal({**EXPLORING, "mode": mode}) is None
    left_out = {"type": "coding", "mode": "build", "explore": False}
    assert refusal(left_out) is None
    assert "explore" not in coding_tool.declaration([left_out])
    for value in ("yes", 1, None, [True], {"on": True}):
        assert refusal({**EXPLORING, "explore": value}) == coding_explore.TEXT_FIELD
    # the operator's number switches them off, and a function of the Assistant cannot take
    # the name; a declaration without explorers keeps the Assistant's own function
    assert refusal(EXPLORING, environ={"CODING_EXPLORERS": "0"}) == (
        coding_explore.TEXT_OFF
    )
    assert refusal(left_out, environ={"CODING_EXPLORERS": "0"}) is None
    assert refusal(EXPLORING, "explore") == coding_explore.TEXT_NAME_TAKEN
    assert refusal(left_out, "explore") is None


@pytest.mark.invariant("INV-COD-28")
def test_the_operator_bounds_how_many_explorers_start_and_how_long_each_runs():
    explorers, seconds = coding_explore.explorers, coding_explore.explorer_seconds
    assert explorers({}) == 3
    for raw, number in (("0", 0), ("1", 1), ("8", 8), ("9", 8), ("-2", 0), ("x", 3)):
        assert explorers({"CODING_EXPLORERS": raw}) == number, raw
    assert seconds({}) == 600
    for raw, number in (("5", 60), ("120", 120), ("99999", 3600), ("ten", 600)):
        assert seconds({"CODING_EXPLORER_SECONDS": raw}) == number, raw

    tasks = coding_explore.tasks_of
    assert tasks({"tasks": [" where is add? ", "x" * 4000]}, 2) == [
        "where is add?",
        "x" * 4000,
    ]
    for bad in ([], ["a", "b", "c"], [""], ["  "], [3], ["x" * 4001], "where", None):
        assert tasks({"tasks": bad}, 2) is None, bad
    assert tasks({}, 2) is None


@pytest.mark.invariant("INV-COD-28")
@pytest.mark.invariant("INV-COD-01")
def test_explore_is_offered_only_to_a_run_whose_snapshot_declares_explorers(
    db, make, monkeypatch
):
    monkeypatch.delenv("CODING_EXPLORERS", raising=False)
    exploring = _explore_bundle(db, make)
    plain = _bundle(db, make)
    declared = coding_tool.run_declaration(exploring.run)
    assert declared["explore"] is True

    system = _context(db, exploring, coding=declared)[0]["content"]
    offered = _offered({"content": system})
    assert {"terminal", "file_editor", "explore"} <= set(offered)
    tasks = offered["explore"]["parameters"]["properties"]["tasks"]
    assert (tasks["minItems"], tasks["maxItems"], tasks["items"]["maxLength"]) == (
        1,
        3,
        4000,
    )
    assert coding_explore.instruction_line(3) in system
    # the deployment's number is the offer's, read as each context is built
    monkeypatch.setenv("CODING_EXPLORERS", "5")
    five = _offered(_context(db, exploring, coding=declared)[0])
    assert five["explore"]["parameters"]["properties"]["tasks"]["maxItems"] == 5
    monkeypatch.setenv("CODING_EXPLORERS", "0")
    off = _context(db, exploring, coding=declared)[0]["content"]
    assert "explore" not in _offered({"content": off})
    assert "call explore" not in off
    monkeypatch.delenv("CODING_EXPLORERS")
    # a Run whose snapshot does not declare them is offered none
    other = _context(db, plain, coding=coding_tool.run_declaration(plain.run))[0]
    assert "explore" not in _offered(other)

    # an Assistant's own function of that name stays its own unless the Run is offered ours
    own = {
        "type": "function",
        "function": {"name": "explore", "description": "the Assistant's own"},
    }
    content = "Be brief.\ntools:\n" + json.dumps([own])
    kept = coding_tool.extend_system_message(
        content, coding_tool.run_declaration(plain.run)
    )
    assert (
        _offered({"content": kept})["explore"]["description"] == "the Assistant's own"
    )
    extended = coding_tool.extend_system_message(content, declared)
    listed = json.loads(extended.rsplit("tools:\n", 1)[1].splitlines()[0])
    assert [tool["function"]["name"] for tool in listed].count("explore") == 1
    replaced = _offered({"content": extended})
    assert replaced["explore"]["description"].startswith("Send read-only explorers")


@pytest.mark.invariant("INV-COD-28")
@pytest.mark.invariant("INV-COD-10")
def test_an_explore_call_runs_read_only_explorers_on_the_runs_workspace_and_answers(
    db, make, sandbox, no_pause, monkeypatch
):
    monkeypatch.delenv("CODING_EXPLORERS", raising=False)
    bundle = _explore_bundle(db, make)
    explorers = _Explorers(
        db,
        {
            1: [
                ("say", "Looking."),
                ("call", "rg -n 'def add'"),
                ("say", f"<think>scratch</think>add is in calc.py:1 {REPORT_CANARY}"),
            ],
            2: [
                ("call", "git log --oneline"),
                # a reply that its token limit cut off: its model is asked again (INV-COD-39)
                ("model_call",),
                ("say", "I would look at the tests that"),
                ("model_call",),
                ("say", "No test covers add."),
            ],
        },
    )
    tasks = [f"Where is add defined? {TASK_CANARY}", "Which test covers add?"]
    frames, run, engine = _explore_play(
        db,
        bundle,
        [("call", "explore", {"tasks": tasks}), ("answer",)],
        explorers,
        monkeypatch,
    )
    assert _status(run) == "completed"
    (action,) = db.query(Action).filter(Action.run_id == run.id).all()

    # one explorer per task: a Run of the same owner, on a thread of its own, through Core's
    # own route with the owner's key and the Run's model; a managed model forwards no key
    first, second = explorers.requests
    assert [r.parent.core_key for r in explorers.requests] == [CORE_KEY, CORE_KEY]
    assert {r.parent.base_url for r in explorers.requests} == {"http://core.test"}
    assert {r.parent.run_id for r in explorers.requests} == {run.id}
    assert {r.parent.action_id for r in explorers.requests} == {action.id}
    assert {r.seconds for r in explorers.requests} == {600}
    for request in explorers.requests:
        assert set(request.payload) == {
            "model",
            "thread_id",
            "message_id",
            "run_id",
            "assistant_id",
            "stream",
        }
        assert request.payload["model"] == "bedrock/coder"
        assert request.payload["stream"] is True
    runs = [db.get(Run, r.payload["run_id"]) for r in explorers.requests]
    assert [r.user_id for r in runs] == [bundle.owner.id, bundle.owner.id]
    assert len({r.thread_id for r in runs} | {bundle.thread.id}) == 3
    assert [r.meta_data[coding_explore.METADATA_KEY] for r in runs] == [
        {"parent_run_id": run.id, "action_id": action.id, "index": 1},
        {"parent_run_id": run.id, "action_id": action.id, "index": 2},
    ]
    # each explorer declares the coding tool in plan mode with the Run's environment
    for explorer in runs:
        assert coding_tool.run_declaration(explorer) == {
            "mode": "plan",
            "environment": "standard",
            "network": "none",
        }

    # Core admitted each explorer's call on the Run's own workspace, read-only, apart
    for index, explorer in ((1, runs[0]), (2, runs[1])):
        admitted = explorers.admitted[index]
        assert admitted["thread_id"] == bundle.thread.id
        assert admitted["run_id"] == explorer.id
        assert admitted["mode"] == "plan"
        assert admitted["egress"] == {"network": "none"}
        assert admitted["explorer"] == {"parent_run_id": run.id}
        assert "git" not in admitted

    # the stream: the call, each explorer's start, calls and end, and the call's end
    seen = _explore_frames(frames)
    assert [f["event"] for f in seen][0] == "started" and seen[0]["tasks"] == 2
    assert seen[-1]["event"] == "finished" and seen[-1]["outcome"] == "ok"
    assert seen[-1]["explorers"] == [
        {"explorer": 1, "outcome": "completed"},
        {"explorer": 2, "outcome": "completed"},
    ]
    started = {
        f["explorer"]: f["explorer_run_id"]
        for f in seen
        if f["event"] == "explorer_started"
    }
    assert started == {1: runs[0].id, 2: runs[1].id}
    calls = sorted(
        (f["explorer"], f["tool"], f["operation"], f["command"])
        for f in seen
        if f["event"] == "explorer_call"
    )
    assert calls == [
        (1, "terminal", "command", "rg -n 'def add'"),
        (2, "terminal", "command", "git log --oneline"),
    ]
    reports = f"add is in calc.py:1 {REPORT_CANARY}", "No test covers add."
    ended = {f["explorer"]: f for f in seen if f["event"] == "explorer_finished"}
    assert {i: (f["outcome"], f["report_chars"]) for i, f in ended.items()} == {
        1: ("completed", len(reports[0])),
        2: ("completed", len(reports[1])),
    }
    assert {f["run_id"] for f in seen} == {run.id}
    assert {f["action_id"] for f in seen} == {action.id}

    # the model is told each explorer's last answer, without its reasoning
    told = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told == [
        "Explorer 1 of 2 reports:\n"
        + reports[0]
        + "\n\nExplorer 2 of 2 reports:\n"
        + reports[1]
    ]

    # the call's record keeps facts: the number of tasks, the explorers' Runs and outcomes
    assert action.tool_name == "explore" and action.status == "completed"
    assert action.function_args == {"operation": "explore", "tasks": 2}
    assert action.result["outcome"] == "ok"
    assert action.result["explorers"] == [
        {"run_id": runs[0].id, "outcome": "completed", "report_chars": len(reports[0])},
        {"run_id": runs[1].id, "outcome": "completed", "report_chars": len(reports[1])},
    ]
    (recorded,) = [
        e for e in _events(db, run.id) if e.event_type == v.CODING_EXPLORE_FINISHED
    ]
    assert recorded.action_id_snapshot == action.id
    details = dict(recorded.details)
    assert isinstance(details.pop("duration_ms"), int)
    assert details == {
        "turn": action.turn_index,
        "outcome": "ok",
        "explorers": 2,
        "explorers_completed": 2,
    }
    # no task is kept anywhere, and a report only in the answer that the model is told: the
    # explorers' threads and their Assistant are gone once their Runs ended
    stored = _stored(db)
    assert TASK_CANARY not in stored
    assert stored.count(REPORT_CANARY) == 1 and REPORT_CANARY in told[0]
    assert [_status(r) for r in (db.get(Run, x.id) for x in runs)] == [
        "completed",
        "completed",
    ]
    from projectdavid_orm import Assistant, Thread

    assert db.get(Thread, runs[0].thread_id) is None
    assert db.get(Thread, runs[1].thread_id) is None
    explorer_assistant = db.get(Assistant, runs[0].assistant_id)
    assert explorer_assistant is None or explorer_assistant.deleted_at is not None


@pytest.mark.invariant("INV-COD-28")
def test_each_explorers_end_is_its_outcome_and_a_failed_call_still_answers(
    db, make, sandbox, no_pause, monkeypatch
):
    monkeypatch.setenv("CODING_EXPLORERS", "4")
    bundle = _explore_bundle(db, make)
    explorers = _Explorers(
        db,
        {
            1: [("say", "Found it.")],
            2: [("refused",)],
            3: [("say", "Half"), ("broken",)],
            4: [("hang",)],
        },
    )
    frames, run, engine = _explore_play(
        db,
        bundle,
        [("call", "explore", {"tasks": ["a", "b", "c", "d"]}), ("answer",)],
        explorers,
        monkeypatch,
        seconds=1,
    )
    (action,) = db.query(Action).filter(Action.run_id == run.id).all()
    outcomes = [e["outcome"] for e in action.result["explorers"]]
    assert outcomes == ["completed", "unavailable", "failed", "timed_out"]
    (told,) = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told.split("\n\n") == [
        "Explorer 1 of 4 reports:\nFound it.",
        "Explorer 2 of 4 could not start.",
        "Explorer 3 of 4 ended without a report.",
        "Explorer 4 of 4 did not finish within 1 seconds.",
    ]
    assert action.status == "completed" and action.result["outcome"] == "ok"
    # the explorers that did not finish were stopped: their Runs ended, their threads went
    assert [request.index for request in explorers.requests] == [1, 2, 3, 4]
    for request in explorers.requests[1:]:
        explorer = db.get(Run, request.payload["run_id"])
        assert _status(explorer) == "cancelled"
    from projectdavid_orm import Thread

    for request in explorers.requests:
        assert db.get(Thread, request.payload["thread_id"]) is None

    # when no explorer reports, the call failed: the model is told each one's end (a Run that
    # failed after its stream ended reports nothing)
    again = _explore_bundle(db, make)
    nothing = _Explorers(
        db, {1: [("refused",)], 2: [], 3: [("say", "Partial"), ("run_failed",)]}
    )
    _explore_play(
        db,
        again,
        [("call", "explore", {"tasks": ["a", "b", "c"]}), ("answer",)],
        nothing,
        monkeypatch,
    )
    (failed,) = db.query(Action).filter(Action.run_id == again.run.id).all()
    assert failed.status == "failed" and failed.result["outcome"] == "failed"
    assert [m.content for m in _tool_messages(db, again.thread.id)] == [
        "Explorer 1 of 3 could not start.\n\n"
        "Explorer 2 of 3 completed without a report.\n\n"
        "Explorer 3 of 3 ended without a report."
    ]
    (recorded,) = [
        e
        for e in _events(db, again.run.id)
        if e.event_type == v.CODING_EXPLORE_FINISHED
    ]
    assert recorded.details["outcome"] == "failed"
    assert (recorded.details["explorers"], recorded.details["explorers_completed"]) == (
        3,
        1,
    )


@pytest.mark.invariant("INV-COD-28")
@pytest.mark.parametrize(
    "arguments", [{"tasks": []}, {"tasks": ["a", "b", "c", "d"]}, {"tasks": [7]}, {}]
)
def test_an_explore_call_whose_tasks_are_not_valid_starts_no_explorer(
    db, make, sandbox, no_pause, monkeypatch, arguments
):
    monkeypatch.delenv("CODING_EXPLORERS", raising=False)
    bundle = _explore_bundle(db, make)
    explorers = _Explorers(db, {})
    frames, run, engine = _explore_play(
        db,
        bundle,
        [("call", "explore", arguments), ("answer",)],
        explorers,
        monkeypatch,
    )
    assert explorers.requests == []
    assert [f["event"] for f in _explore_frames(frames)] == ["refused"]
    (action,) = db.query(Action).filter(Action.run_id == run.id).all()
    assert action.function_args == {"operation": "explore", "tasks": 0}
    assert action.status == "completed" and action.result["outcome"] == "refused"
    assert [m.content for m in _tool_messages(db, bundle.thread.id)] == [
        coding_explore.TEXT_TASKS.format(count=3)
    ]
    (recorded,) = [
        e for e in _events(db, run.id) if e.event_type == v.CODING_EXPLORE_FINISHED
    ]
    assert recorded.details["outcome"] == "refused"
    assert (recorded.details["explorers"], recorded.details["explorers_completed"]) == (
        0,
        0,
    )
    assert _status(run) == "completed"


@pytest.mark.invariant("INV-COD-28")
def test_explorers_switched_off_since_the_run_began_answer_a_fixed_text(
    db, make, sandbox, no_pause, monkeypatch
):
    bundle = _explore_bundle(db, make)
    explorers = _Explorers(db, {})
    monkeypatch.setenv("CODING_EXPLORERS", "0")
    frames, run, engine = _explore_play(
        db,
        bundle,
        [("call", "explore", {"tasks": [TASK_CANARY]}), ("answer",)],
        explorers,
        monkeypatch,
    )
    assert explorers.requests == [] and _explore_frames(frames) == []
    assert [m.content for m in _tool_messages(db, bundle.thread.id)] == [
        coding_explore.TEXT_UNAVAILABLE
    ]
    assert TASK_CANARY not in _stored(db)
    assert _status(run) == "completed"


@pytest.mark.invariant("INV-COD-28")
@pytest.mark.invariant("INV-COD-01")
def test_a_run_that_does_not_declare_explorers_runs_none(
    db, make, sandbox, no_pause, monkeypatch
):
    bundle = _bundle(db, make)
    explorers = _Explorers(db, {})
    frames, run, engine = _explore_play(
        db,
        bundle,
        [("call", "explore", {"tasks": [TASK_CANARY]}), ("answer",)],
        explorers,
        monkeypatch,
    )
    # the name is not the coding tool's for this Run: no handler of the platform runs it, and
    # the Assistant, which does not declare such a function, is told so
    assert explorers.requests == [] and _explore_frames(frames) == []
    (told,) = [m.content for m in _tool_messages(db, bundle.thread.id)]
    assert told != coding_explore.TEXT_UNAVAILABLE
    assert "'explore' is not available" in told
    assert not db.query(Action).filter(Action.tool_name == "explore").all()
    assert _status(run) == "completed"


@pytest.mark.invariant("INV-COD-28")
def test_closing_the_runs_stream_stops_its_explorers_and_removes_their_threads(
    db, make, sandbox, no_pause, monkeypatch
):
    from projectdavid_orm import Thread

    monkeypatch.delenv("CODING_EXPLORERS", raising=False)
    bundle = _explore_bundle(db, make)
    explorers = _Explorers(
        db, {1: [("call", "rg -n add"), ("hang",)], 2: [("call", "ls"), ("hang",)]}
    )
    calling: set = set()
    closing: list = []
    cleaning: list = []

    def both_call(frame):
        # closed once both explorers work, each in a call (they start in parallel)
        if frame.get("event") == "explorer_call":
            calling.add(frame["explorer"])
        if calling == {1, 2}:
            closing.append(asyncio.current_task())
            return True
        return False

    # The close must do the explorers' cleanup itself, in the task that closes the stream. An
    # engine that leaves the explorers to the collector's finalizer, or to the loop's shutdown,
    # has them cleaned a moment later in a task of their own, or not at all; the state found
    # after the loop has shut down cannot tell the two apart, because the shutdown then ends
    # the explorers in much the same way.
    delete_assistant = coding_explore.delete_assistant

    async def noting_delete(*args, **kwargs):
        cleaning.append(asyncio.current_task())
        return await delete_assistant(*args, **kwargs)

    monkeypatch.setattr(coding_explore, "delete_assistant", noting_delete)
    frames, run, engine = _explore_play(
        db,
        bundle,
        [("call", "explore", {"tasks": ["a", "b"]}), ("answer",)],
        explorers,
        monkeypatch,
        close_after=both_call,
    )
    assert _status(run) == "cancelled"
    assert len(closing) == 1 and cleaning == closing
    assert len(explorers.requests) == 2
    for request in explorers.requests:
        assert _status(db.get(Run, request.payload["run_id"])) == "cancelled"
        assert db.get(Thread, request.payload["thread_id"]) is None
    assert _explorer_assistants(db, bundle.owner.id) == []


@pytest.mark.invariant("INV-COD-28")
@pytest.mark.parametrize("busy", [False, True])
def test_the_owners_cancel_stops_a_run_while_it_explores(
    db, make, sandbox, no_pause, monkeypatch, busy
):
    """A cancelled Run waited for its explorers, for as long as they may run (ten minutes), and
    they went on to call their model for nobody. ``busy``: an explorer that makes one call after
    another never leaves the engine without an event to pass on. The other explorers are silent
    when the cancel comes, so that only the clock can bring the engine to ask again."""
    from projectdavid_orm import Thread
    from projectdavid_orm.enums import StatusEnum

    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )

    monkeypatch.delenv("CODING_EXPLORERS", raising=False)
    bundle = _explore_bundle(db, make)
    goes_on = [("event", "ls")] * 2_000 if busy else []
    explorers = _Explorers(
        db,
        {
            1: [("call", "rg -n add"), *goes_on, ("hang",)],
            2: [("call", "ls"), ("hang",)],
        },
    )
    at_work: set = set()
    cancelled: list = []
    active = NativeExecutionService.assert_execution_active

    def passed_on(frame):
        if frame.get("event") == "explorer_call":
            at_work.add(frame["explorer"])
        elif frame.get("event") == "explorer_finished":
            at_work.discard(frame["explorer"])
        return False

    async def then_cancelled(self, run_id):
        """The Run is active when the engine asks while both explorers work, and cancelled just
        after it. Where the engine never asks meanwhile, it is not cancelled at all."""
        await active(self, run_id)
        if run_id == bundle.run.id and at_work == {1, 2} and not cancelled:
            _set(db, Run, run_id, status=StatusEnum.cancelled)
            cancelled.append(time.monotonic())

    monkeypatch.setattr(
        NativeExecutionService, "assert_execution_active", then_cancelled
    )
    with pytest.raises(asyncio.CancelledError):
        _explore_play(
            db,
            bundle,
            [("call", "explore", {"tasks": ["a", "b"]}), ("answer",)],
            explorers,
            monkeypatch,
            seconds=12,
            close_after=passed_on,
        )
    assert time.monotonic() - cancelled[0] < 4
    db.expire_all()
    assert _status(db.get(Run, bundle.run.id)) == "cancelled"
    assert len(explorers.requests) == 2
    for request in explorers.requests:
        assert _status(db.get(Run, request.payload["run_id"])) == "cancelled"
        assert db.get(Thread, request.payload["thread_id"]) is None
    assert _explorer_assistants(db, bundle.owner.id) == []


@pytest.mark.invariant("INV-COD-28")
def test_explorers_go_on_when_their_runs_state_cannot_be_read(
    db, make, sandbox, no_pause, monkeypatch
):
    """Whether the Run was cancelled is asked while its explorers work. A database that is away for
    a moment is no cancel, and must not cost them what they have found."""
    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )

    monkeypatch.delenv("CODING_EXPLORERS", raising=False)
    monkeypatch.setattr(coding_explore, "ACTIVE_POLL_SECONDS", 0.05)
    bundle = _explore_bundle(db, make)
    explorers = _Explorers(db, {1: [("wait", 0.4), ("say", "It is in calc.py.")]})
    active = NativeExecutionService.assert_execution_active
    asked: list = []

    async def away(self, run_id):
        if explorers.waiting and run_id == bundle.run.id:
            asked.append(run_id)
            raise RuntimeError("The database is away.")
        return await active(self, run_id)

    monkeypatch.setattr(NativeExecutionService, "assert_execution_active", away)
    frames, run, _engine = _explore_play(
        db,
        bundle,
        [("call", "explore", {"tasks": ["a"]}), ("answer",)],
        explorers,
        monkeypatch,
    )
    assert _status(run) == "completed" and len(asked) >= 2
    assert _explore_frames(frames)[-1]["outcome"] == "ok"


def _explorer_runs(db, parent_run_id):
    """The explorers' Runs of a parent Run, by their numbers."""
    db.expire_all()
    found = [
        run
        for run in db.query(Run).all()
        if isinstance(run.meta_data, dict)
        and isinstance(run.meta_data.get(coding_explore.METADATA_KEY), dict)
        and run.meta_data[coding_explore.METADATA_KEY].get("parent_run_id")
        == parent_run_id
    ]
    return sorted(
        found, key=lambda run: run.meta_data[coding_explore.METADATA_KEY]["index"]
    )


def _explorer_assistants(db, owner_id):
    """An owner's explorers' Assistants that are still in place."""
    from projectdavid_orm import Assistant

    db.expire_all()
    return [
        assistant.id
        for assistant in db.query(Assistant).filter(Assistant.owner_id == owner_id)
        if assistant.name == coding_explore.ASSISTANT_NAME
        and assistant.deleted_at is None
    ]


@pytest.mark.invariant("INV-COD-28", "INV-COD-38")
@pytest.mark.parametrize("own, steps", [(7, 7), (500, 500), (1000, 500), (1, 500)])
def test_an_explorer_has_as_many_steps_as_the_owner_gave_its_run(
    own, steps, db, make, sandbox, no_pause, monkeypatch
):
    monkeypatch.delenv("CODING_EXPLORERS", raising=False)
    bundle = _explore_bundle(db, make)
    bundle.run.max_turns = own
    db.commit()
    explorers = _Explorers(db, {})
    _, run, _ = _explore_play(
        db,
        bundle,
        [("call", "explore", {"tasks": ["a", "b"]}), ("answer",)],
        explorers,
        monkeypatch,
    )
    assert _status(run) == "completed"

    # what the explorers' own engine takes from their Runs, as the Run's engine did from it
    assert coding_tool.step_budget(run.id, 200) == steps
    runs = [r.payload["run_id"] for r in explorers.requests]
    assert [coding_tool.step_budget(one, 200) for one in runs] == [steps, steps]


@pytest.mark.invariant("INV-COD-28")
def test_what_is_being_created_as_the_stream_closes_is_removed_all_the_same(
    db, make, sandbox, no_pause, monkeypatch
):
    from projectdavid_orm import Thread

    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )

    monkeypatch.delenv("CODING_EXPLORERS", raising=False)
    script = [("call", "explore", {"tasks": ["a", "b"]}), ("answer",)]
    # an explorer whose Run is being created as the stream closes: the Run exists before
    # the engine learns its id, and is cancelled and its thread deleted all the same
    closing = asyncio.Event()
    create_run = NativeExecutionService.create_run

    async def slow_run(self, *args, **kwargs):
        created = await create_run(self, *args, **kwargs)
        meta = kwargs.get("meta_data") or {}
        if (meta.get(coding_explore.METADATA_KEY) or {}).get("index") == 2:
            await asyncio.wait_for(closing.wait(), 10)
            await asyncio.sleep(0.2)
        return created

    def close(frame):
        if frame.get("event") == "explorer_call":
            closing.set()
            return True
        return False

    monkeypatch.setattr(NativeExecutionService, "create_run", slow_run)
    bundle = _explore_bundle(db, make)
    explorers = _Explorers(db, {1: [("call", "rg -n add"), ("hang",)]})
    _explore_play(db, bundle, script, explorers, monkeypatch, close_after=close)
    runs = _explorer_runs(db, bundle.run.id)
    assert [run.meta_data[coding_explore.METADATA_KEY]["index"] for run in runs] == [
        1,
        2,
    ]
    assert len(explorers.requests) == 1
    for run in runs:
        assert _status(run) == "cancelled"
        assert db.get(Thread, run.thread_id) is None
    assert _explorer_assistants(db, bundle.owner.id) == []

    # the call's Assistant, being created as the request is cancelled, is deleted once it
    # exists
    monkeypatch.setattr(NativeExecutionService, "create_run", create_run)
    tasks: list = []
    create_assistant = NativeExecutionService.create_assistant

    async def slow_assistant(self, *args, **kwargs):
        created = await create_assistant(self, *args, **kwargs)
        if kwargs.get("name") == coding_explore.ASSISTANT_NAME:
            tasks[0].cancel()
            await asyncio.sleep(0.2)
        return created

    monkeypatch.setattr(NativeExecutionService, "create_assistant", slow_assistant)
    again = _explore_bundle(db, make)
    _explore_play(
        db, again, script, _Explorers(db, {}), monkeypatch, on_task=tasks.append
    )
    assert _explorer_runs(db, again.run.id) == []
    assert _explorer_assistants(db, again.owner.id) == []

    # and the same as its client goes away
    gone = asyncio.Event()

    async def slower_assistant(self, *args, **kwargs):
        created = await create_assistant(self, *args, **kwargs)
        if kwargs.get("name") == coding_explore.ASSISTANT_NAME:
            gone.set()
            await _Explorers._pass(0.2)
        return created

    monkeypatch.setattr(NativeExecutionService, "create_assistant", slower_assistant)
    third = _explore_bundle(db, make)
    _explore_play(db, third, script, _Explorers(db, {}), monkeypatch, gone=gone)
    assert gone.is_set() and _explorer_runs(db, third.run.id) == []
    assert _explorer_assistants(db, third.owner.id) == []


@pytest.mark.invariant("INV-HRN-08", "INV-COD-28", "PI-20")
@pytest.mark.parametrize("working_on", ["a reply", "a command", "two explorers"])
def test_a_client_that_goes_away_cuts_none_of_a_runs_last_steps_short(
    db, make, sandbox, no_pause, steering_queue, monkeypatch, working_on
):
    """The request of a client that went away is cancelled again at every wait, not once. The
    steps at the end of its Run stopped at the first of them: the session renewed the Run's
    lease until the process ended, what still waited for the Run stayed in its queue, and the
    explorers' Assistant stayed in place."""
    from src.api.entities_api.services import coding_steering
    from src.api.entities_api.services.runs_service import RunService

    monkeypatch.delenv("CODING_EXPLORERS", raising=False)
    bundle = _explore_bundle(db, make)
    explorers = _Explorers(db, {n: [("call", "ls"), ("hang",)] for n in (1, 2)})
    gone = asyncio.Event()
    calling: set = set()
    transition = RunService._transition_with_artifact_recovery

    def slow_transition(session, run, status):
        # a database that takes its time: the steps after the cancel wait for it
        if gone.is_set():
            time.sleep(0.2)
        transition(session, run, status)

    monkeypatch.setattr(
        RunService, "_transition_with_artifact_recovery", staticmethod(slow_transition)
    )

    def leave(*_):
        coding_steering.send(bundle.owner.id, bundle.run.id, "One more thing.")
        assert len(steering_queue.lists) == 1
        gone.set()

    def frame(seen):
        if seen.get("event") == "explorer_call":
            calling.add(seen["explorer"])
            if calling == {1, 2}:
                leave()

    class Waiting(_Sandbox):
        async def stream_call(self, token, tool, arguments, follows=None):
            leave()
            await asyncio.Event().wait()
            yield

    script = {
        "a reply": [("hang",)],
        "a command": [("call", "terminal", {"command": "sleep 600"})],
        "two explorers": [("call", "explore", {"tasks": ["a", "b"]})],
    }[working_on]
    monkeypatch.setattr(coding_tool, "stream_call", Waiting().stream_call)
    _explore_play(
        db,
        bundle,
        script,
        explorers,
        monkeypatch,
        gone=gone,
        close_after=frame,
        on_turn=leave if working_on == "a reply" else None,
    )

    assert gone.is_set()
    runs = [db.get(Run, bundle.run.id), *_explorer_runs(db, bundle.run.id)]
    assert len(runs) == (3 if working_on == "two explorers" else 1)
    for run in runs:
        assert _status(run) == "cancelled"
        attempts = select(RunExecutionEpoch.state).where(
            RunExecutionEpoch.run_id == run.id
        )
        assert db.execute(attempts).scalars().all() == ["cancelled"]
    assert steering_queue.lists == {}
    assert _explorer_assistants(db, bundle.owner.id) == []


@pytest.mark.invariant("INV-COD-28")
def test_an_explorer_whose_run_does_not_end_keeps_its_thread_and_assistant(
    db, make, sandbox, no_pause, monkeypatch
):
    from projectdavid_orm import Thread

    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )

    monkeypatch.delenv("CODING_EXPLORERS", raising=False)
    bundle = _explore_bundle(db, make)
    cancel = NativeExecutionService.cancel_execution_tree

    async def unreached(self, run_id):
        # a stop that does not reach an explorer's Run (its worker gone, say)
        if run_id == bundle.run.id:
            await cancel(self, run_id)

    monkeypatch.setattr(NativeExecutionService, "cancel_execution_tree", unreached)
    monkeypatch.setattr(coding_explore, "SETTLE_SECONDS", 0.2)
    explorers = _Explorers(
        db, {1: [("say", "Found it.")], 2: [("call", "ls"), ("hang",)]}
    )
    _explore_play(
        db,
        bundle,
        [("call", "explore", {"tasks": ["a", "b"]}), ("answer",)],
        explorers,
        monkeypatch,
        seconds=1,
    )
    (action,) = db.query(Action).filter(Action.run_id == bundle.run.id).all()
    outcomes = [e["outcome"] for e in action.result["explorers"]]
    assert outcomes == ["completed", "timed_out"]
    # the explorer whose Run ended has its thread deleted; nothing is deleted under a Run that
    # still works: its thread, and the Assistant that it runs with, stay in place
    first, second = explorers.requests
    assert db.get(Thread, first.payload["thread_id"]) is None
    assert _status(db.get(Run, second.payload["run_id"])) == "in_progress"
    assert db.get(Thread, second.payload["thread_id"]) is not None
    assert _explorer_assistants(db, bundle.owner.id) == [second.payload["assistant_id"]]


@pytest.mark.invariant("INV-COD-28")
@pytest.mark.invariant("INV-COD-05")
def test_an_explorers_calls_are_admitted_read_only_on_its_parents_workspace_while_open(
    db, make, monkeypatch
):
    from projectdavid_orm.enums import StatusEnum

    from src.api.entities_api.services.actions_service import ActionService

    parent = _admission_bundle(db, make)
    _set(db, Run, parent.run.id, tools=[EXPLORING])
    call = _open_action(parent, parent.session, "explore", "call_explore")

    def explorer(binding=None, tools=None, owner=None):
        owner = owner or parent.owner
        thread = make.thread(owner)
        assistant = make.assistant(owner)
        row = make.run(owner, thread, assistant, agent_mode="autonomous")
        meta = {
            coding_explore.METADATA_KEY: (
                {"parent_run_id": parent.run.id, "action_id": call.id, "index": 1}
                if binding is None
                else binding
            )
        }
        _set(
            db,
            Run,
            row.id,
            tools=tools or [{"type": "coding", "mode": "plan"}],
            meta_data=meta,
            status=StatusEnum.in_progress,
        )
        opened = asyncio.run(open_session(row.id, budget=200))
        own = ActionService().create_action(
            validator.ActionCreate(
                tool_name="terminal",
                run_id=row.id,
                tool_call_id="call_x",
                function_args={"operation": "command"},
            ),
            harness_epoch_id=opened.session.epoch_id,
        )
        return SimpleNamespace(
            run=row,
            thread=thread,
            claims=_claims(row.id, opened.session.epoch_id, own.id),
        )

    found = explorer()
    assert _admit(found.claims) == {
        "owner_id": parent.owner.id,
        "thread_id": parent.thread.id,
        "run_id": found.run.id,
        "attempt_id": found.claims["attempt_id"],
        "action_id": found.claims["action_id"],
        "mode": "plan",
        "environment": "standard",
        "egress": {"network": "none"},
        "explorer": {"parent_run_id": parent.run.id},
    }

    # an explorer reads: any other declaration of its own is refused
    for tools in (
        [{"type": "coding", "mode": "build"}],
        [{"type": "coding", "mode": "approve"}],
        [{"type": "coding", "mode": "plan", "network": "allowlist"}],
        [{"type": "coding", "mode": "plan", "explore": True}],
    ):
        assert _admit(explorer(tools=tools).claims) == ("denied", 403), tools
    # plan mode never carries git: a snapshot that names it gets none
    named = _admit(
        explorer(tools=[{"type": "coding", "mode": "plan", "git": "push"}]).claims
    )
    assert named["mode"] == "plan" and "git" not in named
    # it is bound to a Run of its own owner that declares explorers, in its environment
    stranger = make.user()
    assert _admit(explorer(owner=stranger).claims) == ("denied", 403)
    for binding in (
        "run",
        {"parent_run_id": "", "action_id": call.id},
        {"parent_run_id": "run_missing", "action_id": call.id},
        {"parent_run_id": parent.run.id * 3, "action_id": call.id},
    ):
        assert _admit(explorer(binding=binding).claims) == ("denied", 403), binding
    other_environment = explorer(
        tools=[{"type": "coding", "mode": "plan", "environment": "other"}]
    )
    assert _admit(other_environment.claims) == ("denied", 403)
    itself = explorer()
    _set(
        db,
        Run,
        itself.run.id,
        meta_data={
            coding_explore.METADATA_KEY: {
                "parent_run_id": itself.run.id,
                "action_id": call.id,
                "index": 1,
            }
        },
    )
    assert _admit(itself.claims) == ("denied", 403)
    _set(db, Run, parent.run.id, tools=[{"type": "coding", "mode": "build"}])
    assert _admit(explorer().claims) == ("denied", 403)
    _set(db, Run, parent.run.id, tools=[EXPLORING])

    # only while the parent works and its call is open: then the explorer's session closes
    other_call = _open_action(parent, parent.session, "terminal", "call_t")
    wrong_call = explorer(
        binding={"parent_run_id": parent.run.id, "action_id": other_call.id}
    )
    assert _admit(wrong_call.claims) == (
        "closed",
        {
            "run_id": wrong_call.run.id,
            "attempt_id": wrong_call.claims["attempt_id"],
            "reason": "cancelled",
        },
    )
    elsewhere = _admission_bundle(db, make)
    _set(db, Run, elsewhere.run.id, tools=[EXPLORING])
    foreign_call = _open_action(elsewhere, elsewhere.session, "explore", "call_e")
    borrowed = explorer(
        binding={"parent_run_id": parent.run.id, "action_id": foreign_call.id}
    )
    assert _admit(borrowed.claims)[0] == "closed"
    _set(db, Run, parent.run.id, status=StatusEnum.pending_action)
    closed = _admit(found.claims)
    assert closed[0] == "closed" and closed[1]["reason"] == "cancelled"
    _set(db, Run, parent.run.id, status=StatusEnum.in_progress)
    assert _admit(found.claims)["mode"] == "plan"
    ActionService().update_action_status(
        call.id,
        validator.ActionUpdate(status="completed", result={"operation": "explore"}),
        harness_epoch_id=parent.session.epoch_id,
    )
    closed = _admit(found.claims)
    assert closed[0] == "closed" and closed[1]["reason"] == "cancelled"


@pytest.mark.invariant("INV-COD-28")
def test_an_explore_call_is_never_a_clients_to_run_nor_an_owners_to_write(db, make):
    from src.api.entities_api.services.actions_service import ActionService

    service = ActionService()
    exploring = _admission_bundle(db, make)
    _set(db, Run, exploring.run.id, tools=[EXPLORING])
    call = _open_action(exploring, exploring.session, "explore", "call_explore")
    owner = exploring.owner.id
    assert service.get_pending_actions(exploring.run.id, user_id=owner) == []
    update = validator.ActionUpdate(status="completed", result={"outcome": "ok"})
    assert answer(service.update_action_status, call.id, update, user_id=owner) == (
        409,
        coding_explore.TEXT_ENGINE_ONLY,
    )
    assert answer(service.delete_action, call.id, user_id=owner) == (
        409,
        coding_explore.TEXT_ENGINE_ONLY,
    )

    # another Run's ``explore`` is its Assistant's own function: its client runs it as before
    plain = _admission_bundle(db, make)
    own = _open_action(plain, plain.session, "explore", "call_own")
    listed = service.get_pending_actions(plain.run.id, user_id=plain.owner.id)
    assert [a["action_id"] for a in listed] == [own.id]
    written = service.update_action_status(
        own.id,
        validator.ActionUpdate(status="completed", result={"answer": 42}),
        user_id=plain.owner.id,
    )
    assert written.status == "completed"
    engine_written = _open_action(plain, plain.session, "explore", "call_own_2")
    service.update_action_status(
        engine_written.id,
        validator.ActionUpdate(
            status="completed",
            result={"outcome": "ok", "explorers": [{"outcome": "completed"}]},
        ),
        harness_epoch_id=plain.session.epoch_id,
    )
    assert not [
        e
        for e in _events(db, plain.run.id)
        if e.event_type == v.CODING_EXPLORE_FINISHED
    ]


@pytest.mark.invariant("INV-COD-28")
def test_the_ledger_keeps_only_checked_facts_of_an_explore_call():
    from src.api.entities_api.harness import hooks

    action = SimpleNamespace(
        turn_index=4,
        result={
            "operation": "explore",
            "outcome": "ok",
            "duration_ms": 1200,
            "explorers": [
                {"run_id": "run_abc", "outcome": "completed", "report_chars": 10},
                {"run_id": f"run {REPORT_CANARY}!", "outcome": TASK_CANARY},
                "not an explorer",
                *[{"run_id": f"run_{n}", "outcome": "failed"} for n in range(10)],
            ],
        },
    )
    facts = hooks.coding_explore_facts(action)
    # counts only, of at most the most explorers that a call starts
    assert facts == {
        "turn": 4,
        "outcome": "ok",
        "explorers": v.CODING_EXPLORERS_MAX,
        "explorers_completed": 1,
        "duration_ms": 1200,
    }
    assert REPORT_CANARY not in json.dumps(facts) and TASK_CANARY not in json.dumps(
        facts
    )
    bad = hooks.coding_explore_facts(
        SimpleNamespace(
            turn_index=None,
            result={"outcome": "maybe", "duration_ms": -1, "explorers": "all"},
        )
    )
    assert bad == {
        "turn": 0,
        "outcome": "failed",
        "explorers": 0,
        "explorers_completed": 0,
    }
    for duration in (True, 1.5, "9"):
        flagged = hooks.coding_explore_facts(
            SimpleNamespace(turn_index=1, result={"duration_ms": duration})
        )
        assert "duration_ms" not in flagged
    assert hooks.coding_explore_facts(SimpleNamespace(turn_index=1, result="x")) == {
        "turn": 1,
        "outcome": "failed",
        "explorers": 0,
        "explorers_completed": 0,
    }
    # the ledger takes each of these facts and nothing else
    from src.api.entities_api.services.execution_ledger_service import (
        ExecutionLedgerService,
    )

    assert set(facts) <= ExecutionLedgerService.SAFE_EVENT_DETAIL_KEYS


@pytest.mark.invariant("INV-COD-28")
def test_an_explorers_report_is_cut_to_its_share_and_says_what_was_left_out():
    Explorer = coding_explore.Explorer
    reports = [
        Explorer(index=1, task="a", outcome="completed", report="x" * 5000),
        Explorer(index=2, task="b", outcome="completed", report="short"),
        Explorer(index=3, task="c", outcome="completed", report=""),
        Explorer(index=4, task="d", outcome="cancelled"),
    ]
    told = coding_explore.answer(reports, 600, 8000)
    parts = told.split("\n\n")
    assert parts[0] == (
        "Explorer 1 of 4 reports:\n"
        + "x" * 2000
        + "\n[the rest of this report, 3,000 characters, was left out]"
    )
    assert parts[1:] == [
        "Explorer 2 of 4 reports:\nshort",
        "Explorer 3 of 4 completed without a report.",
        "Explorer 4 of 4 was cancelled.",
    ]
    # a share is never cut below 1000 characters
    small = coding_explore.answer(reports[:1], 600, 10)
    assert "x" * 1000 + "\n[the rest" in small
    assert coding_explore.clean_report(
        "<think>a\nb</think> Found <think>c</think>it "
    ) == ("Found it")


@pytest.mark.invariant("INV-COD-28")
def test_an_explorers_report_is_cleaned_in_one_pass_whatever_its_model_opened():
    """A model may open its reasoning again and again and never close it, and the loop that
    cleans the report serves every Run."""
    clean = coding_explore.clean_report
    # Reasoning that was not closed is the report's text, and so is a close without an open.
    assert clean("<think>a</think> It is <think>here") == "It is <think>here"
    assert clean("here</think> it is<think>a</think>") == "here</think> it is"
    opened = "<think>" * 12_000
    began = time.thread_time()
    assert clean(opened) == opened
    assert clean(f"<think>a</think>{opened}") == opened
    assert time.thread_time() - began < 1


@pytest.mark.invariant("INV-COD-28")
def test_an_explorer_runs_through_cores_route_with_its_owners_key_and_no_deployment_key(
    monkeypatch,
):
    seen: list = []
    answers: list = []

    def route(request):
        seen.append(request)
        return answers.pop(0)

    real = httpx.AsyncClient

    def client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return real(transport=httpx.MockTransport(route), **kwargs)

    monkeypatch.setattr(coding_explore.httpx, "AsyncClient", client)
    parent = coding_explore.Parent(
        owner_id="user_1",
        run_id="run_parent",
        action_id="act_1",
        model="bedrock/coder",
        core_key=CORE_KEY,
        base_url="http://core.test",
        credential={},
    )
    payload = {"run_id": "run_x", "stream": True}

    def sse(*lines, status=200):
        body = "".join(f"data: {line}\n\n" for line in lines)
        return httpx.Response(status, text=body)

    async def frames():
        return [frame async for frame in coding_explore.stream_run(parent, payload, 60)]

    answers.append(
        sse(json.dumps({"type": "content", "content": "hi"}), "not json", "[DONE]")
    )
    assert asyncio.run(frames()) == [{"type": "content", "content": "hi"}]
    (request,) = seen
    assert request.method == "POST" and request.url.path == "/v1/completions"
    assert request.headers["X-API-Key"] == CORE_KEY
    assert json.loads(request.content) == payload

    for refused in (403, 402, 500):
        answers.append(sse(status=refused))
        with pytest.raises(coding_explore.Refused):
            asyncio.run(frames())
    answers.append(sse(json.dumps({"type": "error", "error": "boom"}), "[DONE]"))
    with pytest.raises(ValueError):
        asyncio.run(frames())
    answers.append(sse(json.dumps({"type": "content", "content": "cut"})))
    with pytest.raises(ValueError):
        asyncio.run(frames())

    # the parent's provider credential: a managed model forwards none, a registered key goes
    # by its id, and only a key that the request itself carried goes as text
    credential = coding_explore.credential
    assert credential("bedrock/coder", api_key="k", provider_key_id="pk_1") == {}
    assert credential("openai/gpt", api_key="k", provider_key_id="pk_1") == {
        "provider_key_id": "pk_1"
    }
    assert credential("openai/gpt", api_key="k", provider_key_id=None) == {
        "api_key": "k"
    }
    assert credential("openai/gpt", api_key=None, provider_key_id=None) == {}


# the sandbox service: an explorer's session beside its parent's


@pytest.mark.invariant("INV-COD-28")
@pytest.mark.invariant("INV-COD-05")
def test_an_explorers_session_reads_its_parents_workspace_beside_the_parents_own(
    coding, monkeypatch
):
    service = coding.default
    parent = _admission()
    wrote = coding.run(
        service.call(
            parent,
            "terminal",
            {"command": "echo found > notes.txt && echo ok", "timeout": 5},
        )
    )
    assert "ok" in wrote["text"]

    def explorer(number, **kw):
        values = dict(
            run=f"run_x{number}",
            attempt=f"att_x{number}",
            mode="plan",
            parent_run_id="run_a",
        )
        values.update(kw)
        return _admission(**values)

    first = explorer(1)
    notes = {"command": "view", "path": str(_tree(service, first) / "notes.txt")}
    seen = coding.run(service.call(first, "file_editor", notes))
    assert seen["outcome"] == "ok" and "found" in seen["text"]
    by_run = {s.run_id: s for s in service.live_sessions()}
    assert set(by_run) == {"run_a", "run_x1"}
    assert by_run["run_x1"].key == ("owner_a", "thread_a", "run_x1")
    assert by_run["run_a"].key == ("owner_a", "thread_a")
    assert by_run["run_x1"].group == "run_a"
    # the runtime was asked for a read-only mount of the same workspace
    explorer_request = service.runtime.requests[-1]
    assert explorer_request.read_only is True
    assert explorer_request.workspace == service.runtime.requests[0].workspace
    # an explorer changes nothing through the editor either
    change = coding.run(
        service.call(
            first,
            "file_editor",
            {
                "command": "create",
                "path": str(_tree(service, first) / "x.py"),
                "file_text": "x",
            },
        )
    )
    assert change["outcome"] == "refused"

    # an admission that would give an explorer more than reading is refused
    for extra in (
        {"mode": "build"},
        {"network": "allowlist", "hosts": ("pypi.org",)},
        {"git": "fetch"},
    ):
        refused = coding.run(service.call(explorer(9, **extra), "file_editor", notes))
        assert (refused["outcome"], refused["text"]) == (
            "failed",
            coding_session.TEXT_UNAVAILABLE,
        ), extra

    # the owner's limit counts Runs: the parent's explorers count under it, also once the
    # owner is at the limit
    other = _admission(thread="thread_b", run="run_c", attempt="att_c")
    assert (
        coding.run(service.call(other, "file_editor", _view(service, other)))["outcome"]
        == "ok"
    )
    second = explorer(2)
    assert coding.run(service.call(second, "file_editor", notes))["outcome"] == "ok"
    extra_run = _admission(thread="thread_c", run="run_d", attempt="att_d")
    too_many = coding.run(
        service.call(extra_run, "file_editor", _view(service, extra_run))
    )
    assert (too_many["outcome"], too_many["text"]) == (
        "refused",
        coding_session.TEXT_TOO_MANY,
    )
    # and a Run holds at most the service's number of explorers
    monkeypatch.setattr(coding_service, "EXPLORERS_PER_RUN", 2)
    third = coding.run(service.call(explorer(3), "file_editor", notes))
    assert (third["outcome"], third["text"]) == (
        "refused",
        coding_session.TEXT_TOO_MANY,
    )

    # the workspace is in use while any session mounts it, the explorers' included
    assert coding.run(service.close_run("run_a", "run_ended")) == 1
    assert service.session_live("owner_a", "thread_a") is True
    assert coding.run(service.close_run("run_x1", "run_ended")) == 1
    assert coding.run(service.close_run("run_x2", "run_ended")) == 1
    assert service.session_live("owner_a", "thread_a") is False
    assert [key for key in service.sessions if "thread_a" in key] == []


@pytest.mark.invariant("INV-COD-28")
def test_the_sandbox_takes_an_explorers_admission_as_reading_with_no_network_and_no_git(
    monkeypatch,
):
    from sandbox.services import core_artifacts

    answered: list = []

    class _Client:
        async def post(self, path, json):
            return httpx.Response(200, json=answered.pop(0))

    @contextlib.asynccontextmanager
    async def connection():
        yield _Client()

    monkeypatch.setattr(core_artifacts, "_connection", connection)
    base = {
        "owner_id": "owner_a",
        "thread_id": "thread_a",
        "run_id": "run_x1",
        "attempt_id": "att_1",
        "action_id": "act_1",
        "mode": "plan",
        "environment": "standard",
        "egress": {"network": "none"},
        "explorer": {"parent_run_id": "run_a"},
    }
    # an answer whose network and git are whole: an ordinary call's admission would take both
    whole = {
        **base,
        "egress": {"network": "allowlist", "hosts": ["pypi.org"], "socket": "a" * 32},
        "git": {
            "level": "fetch",
            "repository": "acme/app",
            "repository_id": 7,
            "branch": "projectdavid/b",
            "socket": "b" * 32,
            "author_name": "Coder",
            "author_email": "coder@example.org",
        },
    }
    ordinary = {key: value for key, value in whole.items() if key != "explorer"}
    answered.append(ordinary)
    taken = asyncio.run(core_artifacts.admit_coding_call("token"))
    assert taken["egress_socket"] == "a" * 32 and taken["git_socket"] == "b" * 32
    answered.append(whole)
    admitted = asyncio.run(core_artifacts.admit_coding_call("token"))
    assert admitted["parent_run_id"] == "run_a"
    assert (admitted["network"], admitted["hosts"], admitted["git"]) == (
        "none",
        (),
        "none",
    )
    assert not [key for key in admitted if key.startswith("git_")]
    assert "egress_socket" not in admitted
    for explorer in (
        {"parent_run_id": ""},
        {"parent_run_id": "r" * 65},
        {"parent_run_id": "run\na"},
        {"parent_run_id": 7},
        "run_a",
    ):
        answered.append({**base, "explorer": explorer})
        with pytest.raises(RuntimeError):
            asyncio.run(core_artifacts.admit_coding_call("token"))
    answered.append({**base, "mode": "build"})
    with pytest.raises(RuntimeError):
        asyncio.run(core_artifacts.admit_coding_call("token"))
    # an ordinary call's admission is unchanged
    plain = dict(base)
    del plain["explorer"]
    answered.append(plain)
    assert "parent_run_id" not in asyncio.run(core_artifacts.admit_coding_call("token"))


@pytest.mark.invariant("PI-21")
def test_an_owner_keeps_a_bounded_number_of_runs_running(frame_store, monkeypatch):
    from fastapi import HTTPException

    from src.api.entities_api.services import coding_frames

    monkeypatch.setenv("CODING_KEPT_RUNS_PER_OWNER", "1")
    monkeypatch.setattr(coding_frames, "_lease_state", lambda run_id: None)
    ran: list = []

    async def go():
        gate = asyncio.Event()

        async def stream(run_id):
            ran.append(run_id)
            await gate.wait()
            yield "data: end\n\n"

        await coding_frames.start("owner-a", "run-1", stream("run-1"))
        with pytest.raises(HTTPException) as refused:
            await coding_frames.start("owner-a", "run-2", stream("run-2"))
        assert (refused.value.status_code, refused.value.detail) == (
            429,
            coding_frames.TEXT_TOO_MANY,
        )
        # another owner's Runs do not count against this one's
        await coding_frames.start("owner-b", "run-3", stream("run-3"))
        gate.set()
        await asyncio.wait_for(coding_frames.kept_runs(), 10)
        assert ran == ["run-1", "run-3"], "nothing of the refused Run ran"
        # a Run that ended gives its place back
        await coding_frames.start("owner-a", "run-4", stream("run-4"))
        await asyncio.wait_for(coding_frames.kept_runs(), 10)
        assert not coding_frames._HELD

    asyncio.run(go())


@pytest.mark.invariant("PI-21")
def test_a_kept_run_that_cannot_start_gives_its_place_back(frame_store, monkeypatch):
    from fastapi import HTTPException

    from src.api.entities_api.harness import lease
    from src.api.entities_api.services import coding_frames

    monkeypatch.setenv("CODING_KEPT_RUNS_PER_OWNER", "1")
    monkeypatch.setattr(
        coding_frames, "_lease_state", lambda run_id: lease.HELD
    )

    async def stream():
        yield "data: never\n\n"

    async def go():
        for _ in range(2):
            with pytest.raises(HTTPException) as refused:
                await coding_frames.start("owner-a", "run-1", stream())
            assert refused.value.status_code == 409
        assert not coding_frames._HELD

    asyncio.run(go())


@pytest.mark.invariant("INV-COD-04")
@pytest.mark.parametrize("made", ["empty", "imported", "cloned"])
def test_a_thread_deleted_while_its_workspace_is_made_keeps_none(
    db, make, monkeypatch, made
):
    from src.api.entities_api.services.threads_service import ThreadService

    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")
    owner = make.user()
    thread = make.thread(owner)
    owner_id, thread_id = owner.id, thread.id
    source = make.file(owner).id if made == "imported" else None
    held: set = set()  # the workspaces that the sandbox holds

    def delete(*key):
        held.discard(key)
        return True

    def make_it(owner_id_, thread_id_, *args, **kwargs):
        # The thread's own deletion looks for its workspace before there is one.
        ThreadService().delete_thread(thread_id_, owner_id_)
        held.add((owner_id_, thread_id_))
        return {"thread_id": thread_id_}

    workspaces, git = routes.coding_workspaces, routes.coding_git
    monkeypatch.setattr(workspaces, "delete_after_thread", delete)
    monkeypatch.setattr(workspaces, "delete", delete)
    monkeypatch.setattr(workspaces, "create", make_it)
    monkeypatch.setattr(workspaces, "import_archive", make_it)
    monkeypatch.setattr(workspaces, "clone", lambda *a, **k: (make_it(*a), "base"))
    monkeypatch.setattr(workspaces, "status", lambda *args: None)
    monkeypatch.setattr(
        workspaces,
        "fetch_archive",
        lambda db_, file_id, destination, *, limit, owner_id: destination.write_bytes(
            b"a"
        ),
    )
    binding = (
        SimpleNamespace(clone_seconds=30, host=SimpleNamespace(host="github.com")),
        1,
        SimpleNamespace(id=1, full_name="owner/repository", default_branch="main"),
        "agent/branch",
        None,
        None,
    )
    monkeypatch.setattr(git, "prepare_binding", lambda *args: binding)
    monkeypatch.setattr(git, "open_clone_socket", lambda *args: ("socket", "key"))
    monkeypatch.setattr(git, "close_clone_socket", lambda *args: None)
    request = {
        "empty": None,
        "imported": routes.WorkspacePut(source_file_id=source),
        "cloned": routes.WorkspacePut(repository="https://github.com/owner/repository"),
    }[made]

    told = answer(
        routes.put_workspace, thread_id, request, db=db, auth_key=principal(owner_id)
    )

    assert told == (404, routes.TEXT_THREAD_MISSING)
    assert held == set(), "no workspace outlives its thread"
