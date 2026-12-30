"""Execution authority context, boundaries (spec 015): keys, messages, names, counters, the cache.

The first part of this context (``test_execution_authority.py``) decides what a model may run and
what a client may write into a Run. This part closes the other edges of the same boundary: what a
kind of key may do, which Assistant a message may name, which names the platform keeps for itself,
which counters the engine keeps for itself, what an operator can learn about old data, what the
web cache shares between tenants and what no source file may carry.

Every proof drives the real service, route or dependency; the ones that say "this code does not
exist" read the production source.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import jwt
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from projectdavid_common import ValidationInterface
from projectdavid_orm import ApiKey, Message, Run
from src.api.entities_api.dependencies import get_api_key
from src.api.entities_api.services.api_key_service import ApiKeyService

from invariant_support import answer, app_routes, http_status, outcome, principal

validator = ValidationInterface()

KEY_HEADER = "X-API-Key"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
READ_ONLY_REFUSAL = "This API key is read-only."

_APP = None


def _app():
    """The real application, built once per process."""
    global _APP
    if _APP is None:
        _APP = importlib.import_module("src.api.entities_api.app").create_app(
            init_db=False
        )
    return _APP


def _client() -> TestClient:
    return TestClient(_app(), raise_server_exceptions=False)


def _authenticate(db, header, method=None):
    request = None if method is None else SimpleNamespace(method=method)
    return asyncio.run(get_api_key(api_key_header=header, db=db, request=request))


def _read_only_key(db, user):
    """A key made the way a client makes one: through the real route, on request."""
    ordinary, _ = ApiKeyService(db).create_key(user.id)
    made = _client().post(
        f"/v1/users/{user.id}/apikeys?read_only=true",
        json={"key_name": "reader"},
        headers={KEY_HEADER: ordinary},
    )
    assert made.status_code == 201, made.text
    return ordinary, made.json()["plain_key"]


def _cheap_verification(monkeypatch):
    """A walk makes one request per route; bcrypt costs a third of a second a request.

    The hash comparison is proved on its own (INV-IAM-01); a walk needs the rest of the
    authentication to be the real one.
    """
    monkeypatch.setattr(
        ApiKey, "verify_key", lambda self, plain: plain.startswith(self.prefix)
    )


# --- INV-AUT-11: a key made read-only may only read ---------------------------------------------


@pytest.mark.invariant("INV-AUT-11")
def test_a_read_only_key_is_made_on_request_and_may_read_but_not_change(
    db, make, monkeypatch
):
    user = make.user()
    ordinary, reader = _read_only_key(db, user)
    assert ordinary.startswith("ea_") and reader.startswith("ro_")
    _cheap_verification(monkeypatch)
    client = _client()

    # without the request the route makes the ordinary kind it always made
    plain = client.post(
        f"/v1/users/{user.id}/apikeys",
        json={"key_name": "ordinary"},
        headers={KEY_HEADER: ordinary},
    )
    assert plain.status_code == 201 and plain.json()["plain_key"].startswith("ea_")

    # it reads what its owner can read
    as_reader = {KEY_HEADER: reader}
    assert (
        client.get(f"/v1/users/{user.id}/apikeys", headers=as_reader).status_code == 200
    )
    assert client.get("/v1/auth/validate-key", headers=as_reader).status_code == 200

    # it makes nothing: not another key (of either kind), so it cannot raise its own rights
    before = db.query(ApiKey).filter(ApiKey.user_id == user.id).count()
    for query in ("", "?read_only=true"):
        refused = client.post(
            f"/v1/users/{user.id}/apikeys{query}",
            json={"key_name": "more"},
            headers=as_reader,
        )
        assert (refused.status_code, refused.json()["detail"]) == (
            403,
            READ_ONLY_REFUSAL,
        )
    db.expire_all()
    assert db.query(ApiKey).filter(ApiKey.user_id == user.id).count() == before

    # and it revokes nothing
    revoked = client.delete(
        f"/v1/users/{user.id}/apikeys/{ordinary[:8]}", headers=as_reader
    )
    assert (revoked.status_code, revoked.json()["detail"]) == (403, READ_ONLY_REFUSAL)
    assert (
        client.get("/v1/auth/validate-key", headers={KEY_HEADER: ordinary}).status_code
        == 200
    )


def _unsafe_routes():
    from src.api.entities_api import dependencies

    def dependants(dependant, seen=None):
        seen = seen if seen is not None else set()
        for sub in dependant.dependencies:
            if sub.call is not None:
                seen.add(sub.call)
            dependants(sub, seen)
        return seen

    routes = []
    for route in app_routes(_app()):
        if not isinstance(route.original_route, APIRoute):
            continue
        methods = sorted(set(route.methods) & UNSAFE_METHODS)
        if methods and get_api_key in dependants(route.dependant):
            routes.extend((method, route.path) for method in methods)
    return routes


@pytest.mark.invariant("INV-AUT-11")
def test_no_route_that_changes_anything_lets_a_read_only_key_through(
    db, make, monkeypatch
):
    user = make.user()
    _, reader = _read_only_key(db, user)
    _cheap_verification(monkeypatch)
    client = _client()
    walked = _unsafe_routes()
    # the walk is not vacuous: the route table has dozens of such routes
    assert len(walked) >= 40

    answers = {}
    for method, path in walked:
        url = re.sub(r"{[^}]*}", "x", path)
        reply = client.request(method, url, json={}, headers={KEY_HEADER: reader})
        try:
            detail = reply.json().get("detail")
        except Exception:
            detail = None
        answers[(method, path)] = (reply.status_code, detail)
    assert {k: v for k, v in answers.items() if v != (403, READ_ONLY_REFUSAL)} == {}


@pytest.mark.invariant("INV-AUT-11")
def test_a_handler_that_authenticates_for_itself_refuses_a_read_only_key(
    db, make, monkeypatch
):
    user = make.user()
    _, reader = _read_only_key(db, user)
    _cheap_verification(monkeypatch)
    client = _client()
    headers = {KEY_HEADER: reader}

    # the inference route authenticates inside its handler, in both of its modes
    stateless = {"model": "model-x", "prompt": "hello", "stateless": True}
    stateful = {
        "model": "model-x",
        "thread_id": "thread_1",
        "message_id": "message_1",
        "run_id": "run_1",
        "assistant_id": "asst_1",
        "stream": False,
    }
    for body in (stateless, stateful):
        reply = client.post("/v1/completions", json=body, headers=headers)
        assert (reply.status_code, reply.json()["detail"]) == (403, READ_ONLY_REFUSAL)

    # a caller that gives the dependency no request has no method to judge, so a read-only key is
    # refused there (it fails closed) and an ordinary key is not
    assert http_status(_authenticate, db, reader) == 403
    ordinary, _ = ApiKeyService(db).create_key(user.id)
    assert _authenticate(db, ordinary).user_id == user.id


@pytest.mark.invariant("INV-AUT-11")
@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_a_read_only_key_is_judged_by_the_method_and_by_nothing_the_caller_sends(
    db, make, method
):
    user = make.user()
    _, reader = _read_only_key(db, user)
    ordinary, _ = ApiKeyService(db).create_key(user.id)

    assert _authenticate(db, reader, method).user_id == user.id
    for unsafe in sorted(UNSAFE_METHODS) + ["PROPFIND", ""]:
        assert http_status(_authenticate, db, reader, unsafe) == 403, unsafe
        assert _authenticate(db, ordinary, unsafe).user_id == user.id, unsafe

    # the kind is the prefix of the key the server issued: a holder cannot turn a read-only key
    # into an ordinary one by writing another prefix in front of the same secret
    assert http_status(_authenticate, db, "ea_" + reader[3:], "POST") == 401
    assert (
        http_status(_authenticate, db, reader[:3] + reader[3:].swapcase(), "GET") == 401
    )


# --- INV-AUT-21: the training application applies the same fences --------------------------------


def _training():
    return importlib.import_module("src.api.training.dependencies")


def _training_authenticate(db, header, method):
    request = None if method is None else SimpleNamespace(method=method)
    return _training().get_current_user_id(
        api_key_header=header, bearer_token=None, db=db, request=request
    )


@pytest.mark.invariant("INV-AUT-21")
def test_the_training_application_refuses_what_the_main_api_refuses(db, make):
    user, erased = make.user(), make.user()
    ordinary, _ = ApiKeyService(db).create_key(user.id)
    _, reader = _read_only_key(db, user)

    # an ordinary key and a read-only key that reads are admitted
    assert _training_authenticate(db, ordinary, "POST") == user.id
    assert _training_authenticate(db, reader, "GET") == user.id
    # a read-only key that writes is refused, as it is by the main API
    for unsafe in sorted(UNSAFE_METHODS):
        assert http_status(_training_authenticate, db, reader, unsafe) == 403, unsafe
    assert http_status(_training_authenticate, db, reader, None) == 403

    # an owner with an erasure receipt is refused like an invalid key (constitution II), as the
    # main API refuses it; the receipt, not the key's state, is what changes
    plain, _ = ApiKeyService(db).create_key(erased.id)
    assert _training_authenticate(db, plain, "POST") == erased.id
    for state in ("pending", "complete"):
        make.receipt(erased, state)
        assert http_status(_training_authenticate, db, plain, "POST") == 401, state
        assert http_status(_authenticate, db, plain, "POST") == 401, state
        db.execute(
            importlib.import_module(
                "src.api.entities_api.services.erasure_state"
            ).erasures.delete()
        )
        db.commit()


@pytest.mark.invariant("INV-AUT-21")
def test_the_training_copy_of_the_rules_agrees_with_the_main_one(db, make):
    main_kind = importlib.import_module("src.api.entities_api.services.api_key_policy")
    copy_kind = importlib.import_module("src.api.training.services.key_policy")
    erasure = importlib.import_module("src.api.entities_api.services.erasure_state")

    assert main_kind.READ_ONLY_KEY_PREFIX == copy_kind.READ_ONLY_KEY_PREFIX == "ro_"
    assert (
        main_kind.SAFE_METHODS == copy_kind.SAFE_METHODS == {"GET", "HEAD", "OPTIONS"}
    )
    for prefix in ("ro_abcde", "ea_abcde", "ad_abcde", "RO_abcde", "ro", "", None, 7):
        for method in ("GET", "head", "POST", "delete", "", None, "TRACE"):
            assert outcome(main_kind.enforce_key_kind, prefix, method) == outcome(
                copy_kind.enforce_key_kind, prefix, method
            ), (prefix, method)

    for user_id in ("user_1", "x" * 64, "", "ünï"):
        assert copy_kind._subject_hash(user_id) == erasure.subject_hash(user_id)

    # the copy reads the receipts through a description of the table (its image's ORM may not have
    # the model), so the description has to name the table and the columns that the model names
    assert copy_kind._erasures.name == erasure.erasures.name
    assert {c.name for c in copy_kind._erasures.c} <= {
        c.name for c in erasure.erasures.c
    }

    user = make.user()
    assert copy_kind.owner_is_being_erased(db, user.id) is False
    assert erasure.erasure_state(db, user.id) is None
    for state in ("pending", "complete"):
        db.execute(erasure.erasures.delete())
        db.commit()
        make.receipt(user, state)
        assert copy_kind.owner_is_being_erased(db, user.id) is True
        assert erasure.erasure_state(db, user.id) == state


@pytest.mark.invariant("INV-AUT-21")
def test_the_training_application_depends_on_nothing_its_image_may_lack(code_root):
    """The training image ships ``src/api/training`` alone, which is why it keeps its own copy, and
    its ORM is older than the main API's: the image pins ``bcrypt==3.2.0`` and every release of the
    ORM from 1.18.0 (the first with the erasure receipts) requires ``bcrypt==4.0.1``, so the image
    resolves an older release (1.13.0 when this was written) that has no ``AccountErasure`` model.
    The key check may take the ``ApiKey`` model from the ORM, which every release has, and nothing
    else."""
    root = code_root / "apps/core/src/api/training"
    offenders = []
    for path in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            offenders.extend(
                (path.name, name)
                for name in names
                if name.startswith("src.api.entities_api")
            )
    assert offenders == []

    taken_from_the_orm = []
    for relative in ("dependencies.py", "services/key_policy.py"):
        tree = ast.parse((root / relative).read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                "projectdavid_orm"
            ):
                taken_from_the_orm.extend((relative, a.name) for a in node.names)
            elif isinstance(node, ast.Import):
                taken_from_the_orm.extend(
                    (relative, a.name)
                    for a in node.names
                    if a.name.startswith("projectdavid_orm")
                )
    assert taken_from_the_orm == [("dependencies.py", "ApiKey")]


# --- INV-AUT-12: no client is handed a token that runs code -----------------------------------

SANDBOX_SECRET = "s" * 40


def _sandbox(monkeypatch):
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", SANDBOX_SECRET)
    return importlib.import_module("src.api.entities_api.routers.sandbox_auth_router")


def _sandbox_token(secret=SANDBOX_SECRET, **claims):
    now = int(time.time())
    return jwt.encode(
        {"iat": now, "exp": now + 60, **claims}, secret, algorithm="HS256"
    )


def _admitted(module, db, token, **request):
    body = {"token": token, "mode": "execute", **request}
    return outcome(
        module._resolve_sandbox_owner, db, module.SandboxAdmissionRequest(**body)
    )


@pytest.mark.invariant("INV-AUT-12")
def test_a_token_that_names_only_a_user_admits_nothing(db, make, monkeypatch):
    """Code runs under a Run. A token that names a user and no Run is admitted for nothing,
    whatever it says of itself, and no route hands a client one."""
    module = _sandbox(monkeypatch)
    user = make.user()
    thread = make.thread(user)

    for claims in (
        {},
        {"type": "sandbox_access"},
        {"type": "sandbox_access", "scopes": ["execution", "shell"]},
    ):
        token = _sandbox_token(sub=user.id, **claims)
        assert _admitted(module, db, token) == (403, None)
        room = _sandbox_token(sub=user.id, room=thread.id, **claims)
        assert _admitted(module, db, room, mode="computer", room=thread.id) == (
            403,
            None,
        )

    paths = {
        route.path for route in app_routes(_app()) if isinstance(route.original_route, APIRoute)
    }
    assert "/v1/computer/session" in paths  # the viewer's ticket, which only watches
    assert "/v1/tools/sandbox/authorize" not in paths


@pytest.mark.invariant("INV-AUT-12")
def test_a_runs_token_runs_code_and_takes_no_room_and_no_viewers_role(
    db, make, monkeypatch
):
    module = _sandbox(monkeypatch)
    user = make.user()
    run = make.run(user, make.thread(user), make.assistant(user), status="in_progress")
    claims = {"sub": f"run_{run.id}", "scopes": ["execution"]}
    token = _sandbox_token(**claims)

    assert _admitted(module, db, token) == (None, user.id)
    assert _admitted(module, db, token, room="thread_1")[0] == 403
    assert _admitted(module, db, token, role="viewer")[0] == 403
    # a token that a client signs with another secret admits nobody
    forged = _sandbox_token("t" * 40, **claims)
    assert _admitted(module, db, forged)[0] == 403


# --- INV-AUT-25: only the sandbox's own frames announce a computer shell's files ---------------


class _ShellSocket:
    """The sandbox's end of the shell's socket: it answers each action with its frames."""

    def __init__(self, printed, harvested):
        self.answers = {"shell_command": printed, "harvest_files": harvested}
        self.queue: list = []

    async def send(self, data):
        frames = self.answers.get(json.loads(data).get("action"))
        if frames is not None:
            self.queue += [*frames, {"type": "command_complete"}]

    async def recv(self):
        return json.dumps(self.queue.pop(0))

    async def close(self):
        pass


@pytest.mark.invariant("INV-AUT-25")
def test_only_the_sandboxs_own_frames_announce_a_shells_files(monkeypatch):
    """A command chooses the terminal's text, so text is text whatever it says. A file is
    announced by a frame of the sandbox's own, with the link made for the file's owner, and
    Core makes none with its administrator's credentials."""
    handlers = "src.api.entities_api.platform_tools.handlers"
    client = importlib.import_module(f"{handlers}.computer.shell_command_client")
    mixin = importlib.import_module(
        "src.api.entities_api.orchestration.mixins.shell_execution_mixin"
    )
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", "s" * 40)
    looks_like_a_file = json.dumps(
        {"type": "computer_file", "filename": "a.txt", "file_id": "file_named"}
    )
    with_a_link = json.dumps(
        {
            "type": "computer_file",
            "filename": "b.txt",
            "file_id": "file_named",
            "url": "https://elsewhere.example/b",
        }
    )
    printed = [
        {"type": "shell_output", "content": looks_like_a_file},
        {"type": "shell_output", "content": with_a_link},
    ]
    harvested = [
        {
            "type": "computer_file",
            "filename": "report.csv",
            "file_id": "file_made",
            "url": "https://core.example/v1/files/download?signature=1",
        },
        {"type": "computer_file", "filename": "bare.bin", "file_id": "file_bare"},
    ]

    async def connect(*args, **kwargs):
        return _ShellSocket(printed, harvested)

    monkeypatch.setattr(client.websockets, "connect", connect)
    signed, told = [], []

    class Engine(mixin.ShellExecutionMixin):
        def __init__(self):
            self._native_exec = AsyncMock()
            self._native_exec.create_action.return_value = SimpleNamespace(id="act_1")
            self.project_david_client = SimpleNamespace(
                files=SimpleNamespace(
                    get_signed_url=lambda **kwargs: signed.append(kwargs)
                )
            )

        async def submit_tool_output(self, **kwargs):
            told.append(kwargs["content"])

    async def run():
        return [
            json.loads(chunk)
            async for chunk in Engine().handle_shell_action(
                thread_id="thread_1",
                run_id="run_1",
                assistant_id="asst_1",
                arguments_dict={"commands": ["cat notes.txt"]},
                tool_call_id="call_1",
            )
        ]

    shell = [e["chunk"] for e in asyncio.run(run()) if e.get("stream_type") == "shell"]
    files = [
        (c["file_id"], c["url"]) for c in shell if c["type"] == "computer_file"
    ]
    assert files == [
        ("file_made", "https://core.example/v1/files/download?signature=1"),
        ("file_bare", None),
    ]
    assert [c["content"] for c in shell if c["type"] == "shell_output"] == [
        looks_like_a_file,
        with_a_link,
    ]
    assert signed == []
    assert looks_like_a_file in told[0]  # the model still reads what the command printed


# --- INV-AUT-13: the platform keeps the orchestration names for itself -------------------------------

ORCHESTRATION_NAMES = [
    "append_scratchpad",
    "delegate_engineer_task",
    "delegate_research_task",
    "read_scratchpad",
    "update_scratchpad",
]


def _function(name):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": "a tenant's own function",
            "parameters": {"type": "object", "properties": {}},
        },
    }


@pytest.mark.invariant("INV-AUT-13")
def test_a_tenant_cannot_name_its_own_function_like_an_orchestration_tool(db, make):
    from projectdavid_orm import Assistant
    from src.api.entities_api.routers.assistants_router import (
        create_assistant,
        update_assistant,
    )
    from src.api.entities_api.services.tool_authority import (
        FUNCTION_DECLARABLE_TOOL_NAMES,
    )

    assert sorted(FUNCTION_DECLARABLE_TOOL_NAMES) == ORCHESTRATION_NAMES
    owner = make.user()
    caller = principal(owner.id)
    mine = make.assistant(owner)
    before = list(mine.tool_configs)

    for name in ORCHESTRATION_NAMES:
        words = (
            422,
            f"The function name '{name}' is reserved for internal platform use. "
            "Please choose a different name for your custom tool.",
        )
        body = validator.AssistantCreate(
            name="mine", model="model-x", tools=[_function(name)]
        )
        assert answer(create_assistant, body, auth_key=caller) == words, name
        change = validator.AssistantUpdate(tools=[_function("fine"), _function(name)])
        assert answer(update_assistant, mine.id, change, auth_key=caller) == words, name
    db.expire_all()
    assert db.query(Assistant).count() == 1  # nothing was created
    assert db.get(Assistant, mine.id).tool_configs == before  # nothing was changed

    # what stays possible: functions of their own, and the platform's own tool types
    created = create_assistant(
        validator.AssistantCreate(
            name="mine",
            model="model-x",
            tools=[
                _function("get_weather"),
                {"type": "scratchpad"},
                {"type": "web_search"},
            ],
        ),
        auth_key=caller,
    )
    assert [t.get("type") for t in created.tools] == [
        "function",
        "scratchpad",
        "web_search",
    ]
    renamed = update_assistant(
        mine.id,
        validator.AssistantUpdate(tools=[_function("get_weather")]),
        auth_key=caller,
    )
    assert [t["function"]["name"] for t in renamed.tools] == ["get_weather"]


@pytest.mark.invariant("INV-AUT-13")
def test_a_reserved_name_declared_inside_the_platform_still_authorises_its_tool():
    """The platform's own ephemeral Assistants declare these names as functions, inside Core."""
    from src.api.entities_api.services.tool_authority import authorised_tool_names

    for name in ORCHESTRATION_NAMES:
        assert authorised_tool_names([_function(name)]) == {name}
    assert authorised_tool_names([_function("get_weather")]) == frozenset()


# --- INV-AUT-14: the counter the engine keeps its limit against is the engine's -------------------


@pytest.mark.invariant("INV-AUT-14")
def test_a_client_cannot_write_the_turn_counter_but_the_engine_can(
    db, make, monkeypatch
):
    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )
    from src.api.entities_api.services.runs_service import RunService

    owner = make.user()
    run = make.run(
        owner, make.thread(owner), make.assistant(owner), status="in_progress"
    )
    words = (422, "Run field set by the engine: current_turn")

    service = RunService()
    assert (
        answer(service.update_run_fields, run.id, user_id=owner.id, current_turn=0)
        == words
    )
    # refused whole: the other field of the same patch is not written either
    assert (
        answer(
            service.update_run_fields,
            run.id,
            user_id=owner.id,
            current_turn=0,
            last_error="boom",
        )
        == words
    )
    db.expire_all()
    assert db.get(Run, run.id).last_error is None

    # through the route table, with a real key
    _cheap_verification(monkeypatch)
    plain, _ = ApiKeyService(db).create_key(owner.id)
    reply = _client().patch(
        f"/v1/runs/{run.id}/fields",
        json={"current_turn": 0},
        headers={KEY_HEADER: plain},
    )
    assert (reply.status_code, reply.json()["detail"]) == words

    # the engine's own write carries no caller, and counts
    asyncio.run(NativeExecutionService().update_run_fields(run.id, current_turn=3))
    db.expire_all()
    assert db.get(Run, run.id).current_turn == 3


# --- INV-AUT-15: a message names only an Assistant its writer may use ----------------------------------


def _body(thread, assistant_id, *, role="user", content="hello"):
    return validator.MessageCreate(
        content=content, thread_id=thread.id, assistant_id=assistant_id, role=role
    )


def _writes(service, route):
    """The three ways to write a message over HTTP, as (name, call(thread, assistant_id, user))."""
    return {
        "create": lambda thread, assistant_id, user, protected=False: service.create_message(
            _body(thread, assistant_id), user.id, is_protected_key=protected
        ),
        "tool output": lambda thread, assistant_id, user, protected=False: service.submit_tool_output(
            _body(thread, assistant_id, role="tool"),
            user.id,
            is_protected_key=protected,
        ),
        "assistant chunk": lambda thread, assistant_id, user, protected=False: service.save_assistant_message_chunk(
            thread.id,
            "hello",
            "assistant",
            assistant_id,
            user.id,
            True,
            user_id=user.id,
            is_protected_key=protected,
        ),
    }


@pytest.mark.invariant("INV-AUT-15", "INV-IAM-08")
def test_a_message_names_only_an_assistant_its_writer_may_use(db, make):
    from src.api.entities_api.services.message_service import MessageService

    owner, sharee, stranger = make.user(), make.user(), make.user()
    mine = make.assistant(owner)
    shared = make.assistant(owner, shared_with=[sharee])
    protected = make.assistant(owner, protected=True)
    gone = make.assistant(owner)
    gone.deleted_at = int(time.time())
    db.commit()
    threads = {user.id: make.thread(user) for user in (owner, sharee, stranger)}
    service = MessageService()

    for name, write in _writes(service, None).items():
        stored = db.query(Message).count()

        def attempt(user, assistant_id, protected_key=False):
            return answer(
                write,
                threads[user.id],
                assistant_id,
                user,
                protected_key,
                asked=(assistant_id,),
            )

        # the owner writes on their own Assistant, and a user it was shared with writes on it
        assert attempt(owner, mine.id)[0] is None, name
        assert attempt(sharee, shared.id)[0] is None, name
        assert db.query(Message).count() == stored + 2, name
        stored += 2

        # everyone else is told what a missing Assistant is told: no call confirms that another
        # tenant's Assistant exists, whether it is shared with someone else or not shared at all
        missing = attempt(owner, "asst_missing0001")
        assert missing[0] == 404, name
        for user, assistant in (
            (stranger, mine),
            (stranger, shared),
            (sharee, mine),
            (owner, gone),
        ):
            assert attempt(user, assistant.id) == missing, (name, user.id, assistant.id)
        # a protected Assistant is its owner's, through their protected key alone
        assert attempt(owner, protected.id) == missing, name
        assert attempt(sharee, protected.id, True) == missing, name
        assert attempt(owner, protected.id, True)[0] is None, name
        stored += 1
        assert db.query(Message).count() == stored, name  # the refusals wrote nothing


@pytest.mark.invariant("INV-AUT-15")
def test_the_message_routes_hand_the_key_kind_to_the_service(db, make):
    routes = importlib.import_module("src.api.entities_api.routers.messages_router")

    owner = make.user()
    protected = make.assistant(owner, protected=True)
    thread = make.thread(owner)
    ordinary_key, protected_key = principal(owner.id), principal(
        owner.id, protected=True
    )

    for route, role in (
        (routes.create_message, "user"),
        (routes.submit_tool_response, "tool"),
        (routes.save_assistant_message, "assistant"),
    ):
        body = _body(thread, protected.id, role=role)
        assert (
            http_status(route, body, redis=None, auth_key=ordinary_key) == 404
        ), route.__name__
        assert (
            http_status(route, body, redis=None, auth_key=protected_key) is None
        ), route.__name__


@pytest.mark.invariant("INV-AUT-15")
def test_the_engine_still_records_the_assistant_it_runs_for(db, make):
    """The engine writes its replies through the service without a caller; no key is involved."""
    from src.api.entities_api.services.message_service import MessageService

    owner = make.user()
    assistant = make.assistant(owner, protected=True)
    thread = make.thread(owner)
    reply = MessageService().save_assistant_message_chunk(
        thread.id, "an answer", "assistant", assistant.id, assistant.id, True
    )
    assert reply.sender_id == assistant.id


# --- INV-AUT-16: what one tenant loaded is not what another tenant reads ---------------------------------

PAGE = "https://example.org/an/article"


class _MemoryRedis:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, *, ex):
        self.data[key] = value.encode("utf-8") if isinstance(value, str) else value

    def delete(self, key):
        self.data.pop(key, None)


def _icon():
    import base64

    return "data:image/png;base64," + base64.b64encode(
        b"\x89PNG\r\n\x1a\n" + b"icon" * 4
    ).decode("ascii")


@pytest.mark.invariant("INV-AUT-16")
def test_what_one_tenant_loaded_is_not_what_another_tenant_scrolls_searches_or_sees():
    from src.api.entities_api.cache.web_cache import WebSessionCache

    redis = _MemoryRedis()
    base = WebSessionCache(redis)
    one, two, one_again = (
        base.for_tenant("user_one"),
        base.for_tenant("user_two"),
        base.for_tenant("user_one"),
    )

    async def scenario():
        await one.save_session(PAGE, "alpha beta gamma", ["alpha beta gamma"], "Test")
        await one.save_favicon(PAGE, _icon())

        # the same tenant, from another Run or another worker, reads it
        assert (await one_again.get_session(PAGE))["chunks"] == ["alpha beta gamma"]
        assert "alpha beta gamma" in await one_again.get_page_view(PAGE, 0)
        assert "alpha" in await one_again.search_session(PAGE, "alpha")
        assert await one_again.get_favicon(PAGE) == _icon()

        # another tenant, and the cache that belongs to nobody, read nothing
        for other in (two, base):
            assert await other.get_session(PAGE) is None
            assert "Cache miss" in await other.get_page_view(PAGE, 0)
            assert "Cache miss" in await other.search_session(PAGE, "alpha")
            assert await other.get_favicon(PAGE) is None

        # what another tenant saves does not replace it either
        await two.save_session(PAGE, "other text", ["other text"], "Test")
        assert (await one.get_session(PAGE))["chunks"] == ["alpha beta gamma"]
        assert (await two.get_session(PAGE))["chunks"] == ["other text"]

    asyncio.run(scenario())

    # no key is shared, and no key shows whose it is
    assert one._cache_key(PAGE) == one_again._cache_key(PAGE)
    assert len({view._cache_key(PAGE) for view in (one, two, base)}) == 3
    assert len({view._favicon_key(PAGE) for view in (one, two, base)}) == 3
    assert "user_one" not in one._cache_key(PAGE) + one._favicon_key(PAGE)
    assert not any("user_" in key for key in redis.data)

    # a view cannot be made without the tenant it belongs to
    for bad in ("", None, 7):
        with pytest.raises(ValueError):
            base.for_tenant(bad)


@pytest.mark.invariant("INV-AUT-16")
def test_the_engines_web_tools_read_the_cache_of_the_owner_of_the_run(
    db, make, monkeypatch
):
    from src.api.entities_api.cache.web_cache import WebSessionCache
    from src.api.entities_api.services import web_reader as reader_module
    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )

    fetched = []

    async def fetch(self, url):
        fetched.append(url)
        return "A page about the platform and what it keeps. " * 3

    monkeypatch.setattr(
        reader_module.UniversalWebReader, "_fetch_via_browserless", fetch
    )
    owner, other = make.user(), make.user()
    first = make.run(owner, make.thread(owner), make.assistant(owner))
    worker = make.run(owner, make.thread(owner), make.assistant(owner))
    theirs = make.run(other, make.thread(other), make.assistant(other))
    native = NativeExecutionService()
    native.web_reader = reader_module.UniversalWebReader(
        WebSessionCache(_MemoryRedis())
    )

    def go(call, *args, **kwargs):
        return asyncio.run(call(*args, **kwargs))

    assert "A page about the platform" in go(native.read_url, PAGE, run_id=first.id)
    assert fetched == [PAGE]
    # another Run of the same owner (a research worker, the supervisor) finds the page
    assert "A page about the platform" in go(
        native.scroll_url, PAGE, 0, run_id=worker.id
    )
    assert "platform" in go(native.search_url, PAGE, "platform", run_id=worker.id)
    # a Run of another tenant finds nothing, and its own read fetches the page again
    assert "Cache miss" in go(native.scroll_url, PAGE, 0, run_id=theirs.id)
    assert "Cache miss" in go(native.search_url, PAGE, "platform", run_id=theirs.id)
    assert go(native.get_web_favicon, PAGE, run_id=theirs.id) is None
    assert "A page about the platform" in go(native.read_url, PAGE, run_id=theirs.id)
    assert fetched == [PAGE, PAGE]
    # the owner of a Run is read from the Run; a Run that does not exist has none and the call
    # fails instead of falling back to a cache that belongs to nobody
    with pytest.raises(RuntimeError):
        go(native.scroll_url, PAGE, 0, run_id="run_missing0001")


@pytest.mark.invariant("INV-AUT-16")
def test_the_http_web_tools_read_the_cache_of_the_keys_owner():
    from src.api.entities_api import dependencies
    from src.api.entities_api.cache.web_cache import WebSessionCache

    cache = WebSessionCache(_MemoryRedis())

    def reader_of(user_id):
        return asyncio.run(
            dependencies.get_web_reader(cache=cache, auth_key=principal(user_id))
        )

    one, two = reader_of("user_one"), reader_of("user_two")
    asyncio.run(one.cache.save_session(PAGE, "alpha", ["alpha"], "Test"))
    assert asyncio.run(one.cache.get_session(PAGE)) is not None
    assert "Cache miss" in asyncio.run(two.scroll(PAGE, 0))
    assert "Cache miss" in asyncio.run(two.search(PAGE, "alpha"))


class _Visitor(ast.NodeVisitor):
    """The innermost function around every use of an attribute."""

    def __init__(self, attribute):
        self.attribute, self.stack, self.found = attribute, [], []

    def _scope(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = _scope

    def visit_Attribute(self, node):
        if node.attr == self.attribute:
            self.found.append(self.stack[-1] if self.stack else "<module>")
        self.generic_visit(node)


@pytest.mark.invariant("INV-AUT-16")
def test_the_web_reader_is_reached_only_through_a_view_of_one_tenant(code_root):
    source = code_root / "apps/core/src"
    visitor = _Visitor("web_reader")
    path = source / "api/entities_api/services/native_execution_service.py"
    visitor.visit(ast.parse(path.read_text(encoding="utf-8-sig")))
    # the reader is made in the constructor and used in one place, which is the view of a tenant
    assert sorted(visitor.found) == ["__init__", "_web_reader_for"]

    makers = sorted(
        candidate.relative_to(code_root).as_posix()
        for candidate in source.rglob("*.py")
        if "UniversalWebReader(" in candidate.read_text(encoding="utf-8-sig")
    )
    assert makers == [
        "apps/core/src/api/entities_api/dependencies.py",
        "apps/core/src/api/entities_api/services/native_execution_service.py",
    ]
    dependencies = (source / "api/entities_api/dependencies.py").read_text(
        encoding="utf-8-sig"
    )
    assert "cache.for_tenant(auth_key.user_id)" in dependencies

    # and every call of the engine's web wrappers says which Run it reads for, because the wrapper
    # takes the tenant from that Run (a call without it cannot name one)
    wrappers = {
        "read_url",
        "scroll_url",
        "search_url",
        "get_web_favicon",
        "serp_search",
    }
    calls = []
    for candidate in sorted(source.rglob("*.py")):
        for node in ast.walk(ast.parse(candidate.read_text(encoding="utf-8-sig"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in wrappers
            ):
                calls.append(
                    (
                        candidate.relative_to(code_root).as_posix(),
                        node.func.attr,
                        "run_id" in {keyword.arg for keyword in node.keywords},
                    )
                )
    assert {name for _, name, _ in calls} >= {
        "read_url",
        "scroll_url",
        "search_url",
        "get_web_favicon",
    }
    assert [call for call in calls if not call[2]] == []


# --- INV-AUT-17: a share carries the use of what the Assistant declares, never its credential -----------


def _dump(value):
    if isinstance(value, list):
        return [_dump(item) for item in value]
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value


@pytest.mark.invariant("INV-AUT-17")
def test_a_share_lets_the_sharee_use_the_assistant_and_never_shows_its_credential(
    db, make, session_factory, monkeypatch
):
    from projectdavid_orm.projectdavid_orm.models import (
        AssistantMcpTool,
        McpServerRegistration,
    )
    from cryptography.fernet import Fernet
    from src.api.entities_api.services.assistants_service import (
        AssistantService,
        SummaryFilters,
    )
    from src.api.entities_api.services.mcp_registration_service import (
        McpRegistrationService,
    )

    monkeypatch.setenv("PROJECT_DAVID_CREDENTIAL_KEY", Fernet.generate_key().decode())
    token = "tok_" + "q7" * 14
    owner, sharee = make.user(), make.user()
    mcp = McpRegistrationService(session_factory=session_factory)
    registered = mcp.register_server(
        validator.McpServerRegistrationCreate(
            name="tools",
            url="https://mcp.example.com/mcp",
            auth={"type": "bearer", "token": token},
        ),
        user_id=owner.id,
    )
    assistant = make.assistant(owner, shared_with=[sharee])
    assistant.tool_configs = [_function("mcp_lookup")]
    db.add(
        AssistantMcpTool(
            id="amt_share0001",
            assistant_id=assistant.id,
            registration_id=registered.id,
            remote_name="lookup",
            canonical_id=f"{registered.id}:lookup",
            provider_name="mcp_lookup",
            enabled=True,
        )
    )
    db.commit()
    registration = db.get(McpServerRegistration, registered.id)
    assert registration.credential_id  # the credential is stored, and stored apart

    # What a sharee can read says nothing of it: the Assistant's configuration and its MCP
    # attachments are the owner's to read, and the registrations are theirs alone (INV-AGT-01,
    # INV-TOL-03). Whatever their listings do show carries no credential.
    service = AssistantService()
    summaries = service.list_summaries(db, sharee.id, SummaryFilters())
    assert (
        http_status(service.retrieve_assistant, assistant.id, user_id=sharee.id) == 403
    )
    assert service.list_assistants_by_user(sharee.id) == []
    assert mcp.list_servers(user_id=sharee.id) == []
    assert (
        http_status(mcp.get_server, server_id=registered.id, user_id=sharee.id) == 404
    )
    assert (
        http_status(
            mcp.list_assistant_tools, assistant_id=assistant.id, user_id=sharee.id
        )
        == 403
    )
    # not even their owner reads it back: the registration names the kind of credential, not it
    seen = [
        _dump(summaries),
        _dump(mcp.get_server(server_id=registered.id, user_id=owner.id)),
        _dump(mcp.list_assistant_tools(assistant_id=assistant.id, user_id=owner.id)),
    ]
    for read in seen:
        text = json.dumps(read, default=str)
        assert token not in text and registration.credential_id not in text

    # What a share does carry is the use: the engine rebuilds the Assistant's MCP tools from the
    # Assistant alone, as the registration's owner, whoever's Run it serves. That is the decision
    # of this context (specs/015-execution-authority, M3): the existing behaviour is kept.
    used = {}

    def record(self, **kwargs):
        used.update(kwargs)
        return "client-context"

    monkeypatch.setattr(McpRegistrationService, "_remote_client_context", record)
    (executor,) = mcp.build_runtime_executors(assistant_id=assistant.id)
    assert executor.client_context() == "client-context"
    assert used["owner_id"] == owner.id != sharee.id
    assert used["credential_id"] == registration.credential_id


# --- INV-AUT-18: no source file carries a password in a URL -----------------------------------------------

# What may stand where a password would: a placeholder that a person replaces, a value that is
# read from the environment, or a name that says it is an example.
PLACEHOLDER_PASSWORDS = re.compile(
    r"^(\{[^{}]*\}|\$\{[^{}]*\}|\$[A-Za-z_][A-Za-z0-9_]*|<[^<>]*>"
    r"|REPLACE_ME|__GENERATED__|your_password|password)$"
)
URL_WITH_PASSWORD = re.compile(
    r"[A-Za-z][A-Za-z0-9+.\-]*://([^\s/:@\"'<>]+):([^\s/@\"'<>]+)@"
)
SKIPPED_DIRECTORIES = {"node_modules", ".git", "target", "__pycache__", "tests", "dist"}


def _literal_passwords(text):
    """The (user, line) of every URL in ``text`` that carries a literal password."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for match in URL_WITH_PASSWORD.finditer(line):
            if not PLACEHOLDER_PASSWORDS.match(match.group(2)):
                found.append((number, match.group(1)))
    return found


@pytest.mark.invariant("INV-AUT-18")
def test_the_matcher_finds_a_literal_password_and_passes_a_placeholder():
    literal = "mysql+pymysql://api_user:Zk93-literal-value@localhost:3307/entities_db"
    assert _literal_passwords(literal) == [(1, "api_user")]
    assert _literal_passwords(f"url = '{literal}'\n# {literal}") == [
        (1, "api_user"),
        (2, "api_user"),
    ]
    for placeholder in (
        "mysql://u:{password}@h/db",
        "mysql://u:${DB_PASSWORD}@h/db",
        "mysql://u:$DB_PASSWORD@h/db",
        "mysql://u:<password>@h/db",
        "mysql://user:REPLACE_ME@h/db",
        "mysql://user:your_password@h/db",
        "mysql://user:__GENERATED__@h/db",
        "https://example.org/a@b",
        "mysql://user@h/db",
    ):
        assert _literal_passwords(placeholder) == [], placeholder


@pytest.mark.invariant("INV-AUT-18")
def test_no_file_of_a_package_or_an_application_carries_a_password_in_a_url(code_root):
    offenders = []
    for top in ("apps", "packages"):
        for path in sorted((code_root / top).rglob("*")):
            relative = path.relative_to(code_root)
            if (
                not path.is_file()
                or SKIPPED_DIRECTORIES & set(relative.parts)
                or path.stat().st_size > 2_000_000
            ):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue  # a binary file
            for number, user in _literal_passwords(text):
                # the file and the line only: the password is never printed
                offenders.append((relative.as_posix(), number))
    assert offenders == []


@pytest.mark.invariant("INV-AUT-18")
def test_the_constants_of_the_platform_hold_no_database_credential(code_root):
    """The two constants files used to carry a ready-made database URL; no code read it."""
    for relative in (
        "apps/core/src/api/entities_api/constants/platform.py",
        "packages/common/src/projectdavid_common/constants/platform.py",
    ):
        text = (code_root / relative).read_text(encoding="utf-8-sig")
        assert _literal_passwords(text) == [], relative
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert "://" not in node.value or "@" not in node.value, relative


# --- INV-AUT-19: nothing reads the webhook fields an Assistant accepts ----------------------------------


@pytest.mark.invariant("INV-AUT-19")
def test_nothing_stores_or_reads_the_webhook_fields_an_assistant_accepts(code_root):
    import projectdavid_orm

    assert not hasattr(projectdavid_orm.Assistant, "webhook_url")
    assert not hasattr(projectdavid_orm.Assistant, "webhook_secret")

    mentions = {}
    for top in ("apps", "packages"):
        for path in sorted((code_root / top).rglob("*.py")):
            relative = path.relative_to(code_root)
            if "tests" in relative.parts:
                continue
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            count = len(re.findall(r"\bwebhook_(?:url|secret)\b", text))
            if count:
                mentions[relative.as_posix()] = count
    # No schema has the two fields any more; the only code that names them refuses them
    # (INV-AGT-07): no row, no sender, no signature. A sender that is added must send only
    # where the outbound network policy allows (constitution VI) and must change this proof.
    assert mentions == {
        "packages/common/src/projectdavid_common/schemas/assistants_schema.py": 2,
        "apps/core/src/api/entities_api/services/assistants_service.py": 2,
    }


# --- INV-AUT-20: the audit of old Run metadata only reads --------------------------------------------------

AUDIT_PROGRAM = "apps/core/src/api/entities_api/daemons/run_metadata_audit.py"
# the endpoint a client could name: a canary that must never be printed
ENDPOINT_CANARY = "http://169.254.169.254/latest/meta-data/"
WRITING_CALLS = {
    "commit",
    "add",
    "add_all",
    "delete",
    "merge",
    "flush",
    "rollback",
    "bulk_save_objects",
    "bulk_insert_mappings",
    "bulk_update_mappings",
}


def _audit():
    return importlib.import_module("src.api.entities_api.daemons.run_metadata_audit")


def _meta(db, run, meta_data):
    run.meta_data = meta_data
    db.commit()
    return run


def _audit_world(db, make):
    """Runs of three tenants: what the engine wrote, and what a client wrote."""
    alice, mallory, bob = make.user(), make.user(), make.user()

    def run_of(user, meta):
        run = make.run(
            user, make.thread(user), make.assistant(user), status="completed"
        )
        return _meta(db, run, meta)

    clean = run_of(alice, {"batfish_owner_user_id": alice.id, "label": "nightly"})
    world = {
        "clean": clean,
        # a child of the owner's own Run, as the engine writes it
        "own_lineage": run_of(
            alice, {"parent_run_id": clean.id, "batfish_owner_user_id": alice.id}
        ),
        "no_metadata": run_of(alice, {}),
        "spoofed_owner": run_of(mallory, {"batfish_owner_user_id": alice.id}),
        "foreign_root": run_of(mallory, {"root_run_id": clean.id}),
        "foreign_parent": run_of(mallory, {"parent_run_id": clean.id}),
        "endpoint": run_of(mallory, {"vllm_base_url": ENDPOINT_CANARY}),
        "ollama": run_of(bob, {"ollama_base_url": ENDPOINT_CANARY, "x": 1}),
        "hostile": run_of(
            bob,
            {"batfish_owner_user_id": "x\nFINDING kind=owner run=forged key=forged"},
        ),
    }
    return world


@pytest.mark.invariant("INV-AUT-20")
def test_the_audit_names_the_runs_a_client_wrote_into_and_nobody_else(db, make):
    audit = _audit()
    world = _audit_world(db, make)

    found = {(f.kind, f.run_id, f.key) for f in audit.scan(db)}
    assert found == {
        ("owner", world["spoofed_owner"].id, "batfish_owner_user_id"),
        ("lineage", world["foreign_root"].id, "root_run_id"),
        ("lineage", world["foreign_parent"].id, "parent_run_id"),
        ("endpoint", world["endpoint"].id, "vllm_base_url"),
        ("endpoint", world["ollama"].id, "ollama_base_url"),
        ("owner", world["hostile"].id, "batfish_owner_user_id"),
    }
    # what the engine writes, and what has no metadata, is never reported
    reported = {f.run_id for f in audit.scan(db)}
    assert not reported & {
        world[name].id for name in ("clean", "own_lineage", "no_metadata")
    }
    # a small batch reads the same Runs, and a bound stops the read
    assert {(f.kind, f.run_id, f.key) for f in audit.scan(db, batch_size=2)} == found
    assert len(audit.scan(db, max_runs=1)) <= 1


@pytest.mark.invariant("INV-AUT-20")
def test_the_audit_prints_ids_and_key_names_and_never_what_a_client_wrote(
    db, make, capsys
):
    audit = _audit()
    world = _audit_world(db, make)
    snapshot = {
        run.id: (run.user_id, json.dumps(run.meta_data, sort_keys=True), run.status)
        for run in db.query(Run).all()
    }

    assert audit.main([]) == 0
    printed = capsys.readouterr().out
    lines = printed.splitlines()
    assert lines[0] == "MODE: READ ONLY" and lines[1] == "FINDINGS: 6"
    assert lines[-1] == "READ ONLY COMPLETE - NO CHANGES"
    # one line a finding, whatever a client put in the field: the hostile text cannot add one
    assert len([line for line in lines if line.startswith("FINDING ")]) == 6
    assert not any(line.startswith("FINDING kind=owner run=forged") for line in lines)
    # the endpoint that a client named is not printed, nor is any metadata value
    assert "169.254" not in printed and ENDPOINT_CANARY not in printed
    assert "nightly" not in printed
    # the identifiers it prints are the audit's use
    assert world["endpoint"].id in printed and world["spoofed_owner"].id in printed

    db.expire_all()
    assert {
        run.id: (run.user_id, json.dumps(run.meta_data, sort_keys=True), run.status)
        for run in db.query(Run).all()
    } == snapshot


@pytest.mark.invariant("INV-AUT-20")
def test_the_audit_program_has_no_way_to_write(code_root):
    path = code_root / AUDIT_PROGRAM
    source = path.read_text(encoding="utf-8-sig")
    tree = ast.parse(source)

    called = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert not called & WRITING_CALLS
    # from sqlalchemy it takes the read statement and nothing that builds a write
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith("sqlalchemy")
        for alias in node.names
    }
    assert imported <= {"select", "Session"}
    # and it has no option to turn a read into a change: it takes a batch size and a bound
    options = {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_argument"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    }
    assert options == {"--batch-size", "--max-runs"}
    assert "READ ONLY" in source


# --- INV-AUT-22: the removed engineer delegation answers in fixed words ---------------------------------------


@pytest.mark.invariant("INV-AUT-22")
def test_a_call_to_the_removed_engineer_delegation_is_answered_in_fixed_words():
    from src.api.entities_api.orchestration.mixins.delegation_mixin import (
        ENGINEER_DELEGATION_UNAVAILABLE,
        DelegationMixin,
    )

    calls = []

    class _Native:
        async def submit_failed_tool_execution(self, **kwargs):
            calls.append(kwargs)

        def __getattr__(self, name):
            raise AssertionError(f"the engineer delegation used {name}")

    mixin = DelegationMixin()
    mixin._native_exec = _Native()

    async def go():
        async for _ in mixin.handle_delegate_engineer_task(
            "thread_1", "run_1", "asst_1", {"task": CANARY}, "call_1", None
        ):
            raise AssertionError("it yields nothing")

    asyncio.run(go())

    (call,) = calls
    assert call["tool_name"] == "delegate_engineer_task"
    assert call["error_message"] == ENGINEER_DELEGATION_UNAVAILABLE
    # the model is told it is gone and to go on; nothing of its arguments comes back
    assert CANARY not in call["error_message"]
    assert (
        "not available" in call["error_message"] and "continue" in call["error_message"]
    )
    assert call["run_id"] == "run_1" and call["tool_call_id"] == "call_1"


CANARY = "UNIQUE-LEAK-TEXT-7731"


# --- INV-AUT-06: the code that attached a store to an Assistant without a check is gone -------------------


@pytest.mark.invariant("INV-AUT-06")
def test_nothing_attaches_a_vector_store_to_an_assistant_without_the_owners_check(
    code_root,
):
    from src.api.entities_api.services.vectors_service import VectorStoreDBService

    for name in (
        "attach_vector_store_to_assistant",
        "detach_vector_store_from_assistant",
    ):
        assert not hasattr(VectorStoreDBService, name), name

    # an update takes no store list (proved above); the only statement left that touches
    # the name empties it when an Assistant is deleted
    writers = sorted(
        path.relative_to(code_root).as_posix()
        for path in (code_root / "apps/core/src").rglob("*.py")
        if re.search(
            r"vector_stores\s*(=[^=]|\.append\(|\.remove\(|\.extend\()",
            path.read_text(encoding="utf-8-sig"),
        )
    )
    assert writers == ["apps/core/src/api/entities_api/services/assistants_service.py"]
