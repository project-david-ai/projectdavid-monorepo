"""The API reference says what the application does (INV-ARC-17).

Its examples are played. The calls that make something first make the account of the examples: one
of everything, under the ids that the examples use. Then the cURL sample of every call runs as it
stands against the real application behind a real HTTP server, and its answer is compared with the
one that the reference shows. Each Python sample runs with the real SDK, and has to send the same
call. What the play leaves out is a closed list with the reason for each.

The page itself runs under Node, in a model of a browser's document, and draws every part.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib
import io
import json
import os
import re
import shutil
import subprocess
from contextlib import redirect_stdout
from datetime import datetime
from html.parser import HTMLParser
from types import SimpleNamespace
from urllib.parse import urljoin

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from projectdavid_common import UtilsInterface
from projectdavid_orm import Base
from projectdavid_orm.projectdavid_orm import models as orm
from pydantic import TypeAdapter, ValidationError
from qdrant_client import QdrantClient
from redis import Redis

from src.api.entities_api.app import create_app
from src.api.entities_api.cache.web_cache import WebSessionCache
from src.api.entities_api.orchestration.mixins.web_search_mixin import (
    SearxNGClient,
    SearxNGResult,
)
from src.api.entities_api.reference import describe, words
from src.api.entities_api.services import agent_memory, coding_steering
from src.api.entities_api.services.sandbox_billing_service import SANDBOX_BILLING_SESSIONS
from src.api.entities_api.services.tool_invocation_service import TOOL_INVOCATION_ATTEMPTS
from src.api.entities_api.services.vector_runtime.vector_store_manager import VectorStoreManager

inference_docs = importlib.import_module("test_inference_docs")
core = inference_docs.core

ROUTERS = "src.api.entities_api.routers"
OPERATIONS = {
    operation.name: (group, resource, operation)
    for group in words.groups()
    for resource in group.resources
    for operation in resource.operations
}
#: Every example: the operation, and the name of the example where there are several.
EXAMPLES = [
    (name, example.title)
    for name, (_, _, operation) in OPERATIONS.items()
    for example in operation.examples or (words.NO_EXAMPLE,)
]


def _application(offered=True):
    """The real application, for a deployment that offers the compatible APIs or doesn't."""
    with pytest.MonkeyPatch.context() as patch:
        for name in ("OPENAI_COMPAT_ENABLED", "ANTHROPIC_COMPAT_ENABLED"):
            patch.setenv(name, str(offered).lower())
        return create_app(init_db=False)


@pytest.fixture(scope="module")
def reference():
    """The description with the words of the reference, for a deployment that offers everything."""
    app = _application()
    return SimpleNamespace(app=app, plain=FastAPI.openapi(app), whole=app.openapi())


def call_of(reference, name):
    method, path = name.split(" ")
    return reference.whole["paths"][path][method.lower()]


def sample(reference, name, title, language):
    """The code of an example as the reference shows it, or None."""
    wanted = describe.slug(title) if title else None
    for given in call_of(reference, name)["x-codeSamples"]:
        if given["lang"] == language and given.get("x-example") == wanted:
            return given["source"]
    return None


def status(call):
    return next(each for each in call["responses"] if each.startswith("2"))


def shown(reference, name, title):
    """The answer that the reference shows for an example."""
    call = call_of(reference, name)
    for content in call["responses"][status(call)].get("content", {}).values():
        if title and describe.slug(title) in content.get("examples", {}):
            return content["examples"][describe.slug(title)]["value"]
        if "example" in content:
            return content["example"]
    return None


# --- the account of the examples ------------------------------------------------------------------

USER, ADMIN = "user_abc123", "user_admin"
#: Somebody else, with whom an assistant is shared.
COLLEAGUE = "user_def456"
KEYS = {USER: "ea_Ab3dE" + "1" * 35, ADMIN: "ea_Adm1n" + "2" * 35}
NEW_YEAR = datetime(2027, 1, 1, 8)
SECONDS = 1798790400
ARTICLE = "https://example.com/article"
#: The real curl, which says the status behind the answer.
CURL = 'curl() { command curl -sS -w "\\n%{http_code}" "$@"; }\n'
#: The calls that make what the others work with, in their order.
MAKING = (
    "POST /v1/assistants",
    "POST /v1/threads",
    "POST /v1/messages",
    "POST /v1/runs",
    "POST /v1/actions",
    "POST /v1/scratchpads",
    "PUT /v1/scratchpads/{scratchpad_id}/content",
    "POST /v1/scratchpads/{scratchpad_id}/entries",
    "POST /v1/uploads",
    "POST /v1/vector-stores",
    "POST /v1/vector-stores/{vector_store_id}/files",
    "POST /v1/provider-keys",
    "POST /v1/mcp/servers",
)


def table(name):
    return Base.metadata.tables[name]


class Account:
    """The customer of the examples, with one of everything under the ids that they use."""

    def __init__(self, core, reference, vectors, monkeypatch):
        self.db, self.store, self.beyond = core.db, core.store, core.beyond
        self.reference, self.vectors = reference, vectors
        self.taken = {USER, ADMIN}
        monkeypatch.setattr(UtilsInterface.IdentifierService, "generate_id", self._id)
        for kept in (TOOL_INVOCATION_ATTEMPTS, SANDBOX_BILLING_SESSIONS):
            kept.create(self.db.get_bind(), checkfirst=True)
        self._people()
        for name in MAKING:
            self._make(name)
        self._used()
        self.kept = self._rows()
        self.held = dict(self.store.held)

    def _id(self, prefix, length=22):
        """The id that the examples use, as long as nothing has it."""
        name = f"{prefix}_abc123"
        if name in self.taken:
            name = f"{prefix}_{len(self.taken):06d}"
        self.taken.add(name)
        return name

    def _people(self):
        person = dict(email_verified=True, created_at=NEW_YEAR, updated_at=NEW_YEAR)
        ada = dict(full_name="Ada Lovelace", given_name="Ada", family_name="Lovelace")
        self.db.add_all(
            [
                orm.User(
                    id=USER, email="ada@example.com", oauth_provider="google", **ada, **person
                ),
                orm.User(id=ADMIN, is_admin=True, **person),
                orm.User(id=COLLEAGUE, **person),
            ]
        )
        self.db.commit()
        for owner, plain in KEYS.items():
            self.db.add(
                orm.ApiKey(
                    user_id=owner,
                    key_name="Production",
                    prefix=plain[:8],
                    hashed_key=orm.pwd_context.hash(plain),
                    is_protected=owner == ADMIN,
                    created_at=NEW_YEAR,
                )
            )
        self.db.commit()

    def call(self, name, title=""):
        """Run an example's cURL sample as it stands. Its status, and what it printed."""
        group, _, operation = OPERATIONS[name]
        beyond = group.name in ("Administration", "Platform services")
        admin = beyond and "/scratchpad/" not in name or "administrator's key" in operation.words
        return self.run(sample(self.reference, name, title, "Shell"), ADMIN if admin else USER)

    def run(self, source, caller=USER):
        """Run a command of the shell for somebody. The status, and what was printed."""
        ran = subprocess.run(
            ["bash", "-euo", "pipefail", "-c", CURL + source],
            env={**os.environ, "ENTITIES_API_KEY": KEYS[caller], "NO_PROXY": "127.0.0.1"},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert ran.returncode == 0, (source, ran.stderr)
        said, _, code = ran.stdout.rpartition("\n")
        return code, said

    def _make(self, name):
        code, said = self.call(name, words_of(name).examples[0].title)
        assert code.startswith("2"), (name, code, said)
        made = json.loads(said)
        for key in ("id", "collection_name"):
            if key in made and not made[key].endswith("_abc123"):
                self._rename(made[key], made[key].split("_")[0] + "_abc123")
        if "collection_name" in made:
            self.vectors.create_store("pdvs_abc123", vector_size=made["vector_size"])

    def _rename(self, made, wanted):
        """Give something the id that the examples use, where its id is not the generator's."""
        self.db.rollback()
        self.db.execute(sa.text("PRAGMA defer_foreign_keys=ON"))
        for held in self._tables():
            for column in held.columns:
                if isinstance(column.type, sa.String):
                    self.db.execute(held.update().where(column == made).values({column: wanted}))
        self.db.commit()

    def now(self, name, **values):
        """Give every row of a table these values."""
        self.db.execute(table(name).update().values(values))

    def _used(self):
        """What some use adds: a Run that has answered, what it cost, and what was noted."""
        self.now(
            "assistants",
            description="Answers questions with sources.",
            max_tokens=4096,
            meta_data={"project": "demo"},
        )
        self.now(
            "runs",
            status="completed",
            started_at=SECONDS + 1,
            completed_at=SECONDS + 12,
            current_turn=1,
            meta_data={"project": "demo"},
        )
        self.now(
            "actions",
            status="completed",
            is_processed=True,
            processed_at=NEW_YEAR,
            tool_call_id="call_abc123",
            result={"city": "Paris", "celsius": 18},
        )
        self.now("scratchpads", meta_data={"project": "demo"})
        self.now(
            "vector_store_files",
            status="completed",
            processed_at=SECONDS + 30,
            indexed_chunk_count=42,
            attempt_count=1,
        )
        self.now("vector_stores", updated_at=SECONDS)
        add = self.db.execute
        add(
            table("assistant_mcp_tools").insert().values(
                id="mcptool_abc123",
                assistant_id="asst_abc123",
                registration_id="mcpreg_abc123",
                remote_name="search_issues",
                canonical_id="mcp:mcpreg_abc123:search_issues",
                provider_name="Issue_tracker__search_issues",
                created_at=NEW_YEAR,
            )
        )
        run = dict(run_id="run_abc123", owner_user_id=USER)
        lasted = dict(started_at_us=SECONDS * 10**6, finished_at_us=(SECONDS + 1) * 10**6)
        billed = dict(
            price_version="2027-01", terminal_status="completed", billing_outcome="billable"
        )
        attempt = "6b1f0a2c9d8e4f7ab3c5d6e7f8091a2b"
        add(
            table("run_execution_epochs").insert().values(
                id=attempt,
                root_run_id="run_abc123",
                epoch_number=1,
                state="ended",
                created_at=SECONDS,
                started_at=SECONDS,
                last_seen_at=SECONDS + 12,
                ended_at=SECONDS + 12,
                terminal_status="completed",
                **run,
            )
        )
        add(
            table("inference_usage_attempts").insert().values(
                attempt_id="4f1b2c6e0a7d4f1b9c3e5d2a8b6f7c01",
                provider="together",
                requested_model="together-ai/openai/gpt-oss-120b",
                upstream_model="openai/gpt-oss-120b",
                provider_key_id="pkey_abc123",
                provider_response_id="chatcmpl-abc123",
                root_run_id="run_abc123",
                execution_epoch_id=attempt,
                thread_id="thread_abc123",
                requested_assistant_id="asst_abc123",
                effective_assistant_id="asst_abc123",
                created_at_us=(SECONDS + 1) * 10**6,
                started_at_us=(SECONDS + 1) * 10**6,
                finished_at_us=(SECONDS + 12) * 10**6,
                transport_status="completed",
                authority="provider_reported",
                usage_is_final=True,
                input_tokens=2048,
                output_tokens=256,
                total_tokens=2304,
                cached_input_tokens=1024,
                reasoning_output_tokens=64,
                cache_write_input_tokens=0,
                **run,
            )
        )
        add(
            agent_memory.user_memories_table(sa.MetaData()).insert().values(
                id="mem_abc123",
                user_id=USER,
                partition_key=agent_memory.partition_key("ann"),
                end_user="ann",
                content="Prefers answers in French.",
                assistant_id="asst_abc123",
                thread_id="thread_abc123",
                run_id="run_abc123",
                created_at_us=SECONDS * 10**6,
            )
        )
        add(
            TOOL_INVOCATION_ATTEMPTS.insert().values(
                attempt_id="5b3c1d0e9f8a4b7c8d6e5f4a3b2c1d0e",
                tool_name="file_search",
                thread_id="thread_abc123",
                assistant_id="asst_abc123",
                action_id="act_abc123",
                tool_call_id="call_abc123",
                stores_requested=1,
                stores_succeeded=1,
                result_count=5,
                **lasted,
                **billed,
                **run,
            )
        )
        add(
            SANDBOX_BILLING_SESSIONS.insert().values(
                session_id="5b3c1d0e9f8a4b7c8d6e5f4a3b2c1d0e",
                attempt_id=attempt,
                max_seconds=14400,
                billed_ms=93000,
                **{**lasted, "finished_at_us": (SECONDS + 93) * 10**6},
                **billed,
                **run,
            )
        )
        self.db.commit()

    def _tables(self):
        found = sa.inspect(self.db.get_bind()).get_table_names()
        known = [each for each in Base.metadata.sorted_tables if each.name in found]
        others = {*found} - {each.name for each in known}
        return known + [
            sa.Table(name, sa.MetaData(), autoload_with=self.db.get_bind()) for name in others
        ]

    def _rows(self):
        self.db.rollback()
        return [
            (held, [dict(row._mapping) for row in self.db.execute(held.select())])
            for held in self._tables()
        ]

    def again(self):
        """Everything as it was made."""
        self.db.rollback()
        self.db.expire_all()
        for held, _ in reversed(self.kept):
            self.db.execute(held.delete())
        for held, rows in self.kept:
            if rows:
                self.db.execute(held.insert(), rows)
        self.db.commit()
        self.store.held.clear()
        self.store.held.update(json.loads(json.dumps(self.held)))
        self.beyond.words = ("The Louvre, the Musée d'Orsay ", "and the Musée Rodin.")


def words_of(name):
    return OPERATIONS[name][2]


# --- the state of the account that some calls need ------------------------------------------------


def _with(name, **values):
    return lambda account: account.now(name, **values)


def _without(name):
    return lambda account: account.db.execute(table(name).delete())


def _all(*changes):
    def change(account):
        for each in changes:
            each(account)

    return change


def _begins(account):
    """A Run that has not begun, and what the model will say."""
    account.now("runs", status="queued", started_at=None, completed_at=None, current_turn=0)
    for name in ("inference_usage_attempts", "run_execution_epochs", "assistant_mcp_tools"):
        _without(name)(account)
    account.beyond.words = ("Start at the Louvre, ", "then walk along the Seine.")


def _page(account):
    """A page that the web reader has read for the administrator, in two parts."""
    cache = WebSessionCache(Redis.from_url(os.environ["REDIS_URL"], decode_responses=True))
    parts = [
        "Opening hours\n\nThe museum opens at 9 and closes at 18.",
        "On Tuesday the museum is closed.",
    ]
    text = "".join(parts)
    saved = cache.for_tenant(ADMIN).save_session(ARTICLE, text, parts, "Remote Browserless")
    asyncio.run(saved)


def _stored(account):
    """A secret for the host of the examples."""
    assert account.call("PUT /v1/coding/network-credentials/{host}")[0] == "201"


#: A Run that waits for the result of a function, and one of a coding agent that is at work.
WAITING = _all(
    _with("runs", status="pending_action", completed_at=None),
    _with("actions", status="pending", is_processed=False, processed_at=None, result=None),
)
CODING = _with(
    "runs",
    status="in_progress",
    completed_at=None,
    agent_mode=True,
    tools=[{"type": "coding", "mode": "approve"}],
)
ASKS = _with(
    "actions",
    tool_name="terminal",
    function_args={"operation": "run", "command": "ls"},
    status="pending",
    result={"approval": "required"},
)


def _own_vectors(account):
    """A store that its owner fills: one text with its vector, and the record of its file."""
    account.now("vector_stores", embedding_model=None, vector_size=3)
    account.now("vector_store_files", source_file_id=None, file_path="docs/handbook.pdf")
    account.db.commit()
    account.vectors.delete_store("pdvs_abc123")
    account.vectors.create_store("pdvs_abc123", vector_size=3)
    code, said = account.call("POST /v1/vector-stores/{vector_store_id}/vectors")
    assert code == "200", said


def _portal(account):
    """An account that a portal made: a protected key, and the Playground's assistant."""
    account.now("api_keys", is_protected=True)
    made = agent_of(USER)
    row = dict(account.db.execute(table("assistants").select()).first()._mapping)
    account.db.execute(
        table("assistants").insert().values(**{**row, "id": made, "is_protected": True})
    )


def agent_of(owner):
    service = importlib.import_module("src.api.entities_api.services.assistants_service")
    return service.playground_assistant_id(owner)


STATE = {
    "GET /v1/runs/{run_id}": _without("inference_usage_attempts"),
    "GET /v1/runs/{run_id}/events": WAITING,
    "POST /v1/runs/{run_id}/cancel": _with("runs", status="in_progress", completed_at=None),
    "POST /v1/runs/{run_id}/steering": CODING,
    "GET /v1/actions/pending/{run_id}": WAITING,
    "GET /v1/runs/{run_id}/actions/status": WAITING,
    "PUT /v1/actions/{action_id}": WAITING,
    "POST /v1/completions (A Run, streamed)": _begins,
    "POST /v1/completions (A Run, whole)": _begins,
    "PUT /v1/coding/network-credentials/{host}": _stored,
    "GET /v1/coding/network-credentials": _stored,
    "GET /v1/coding/network-credentials/{host}": _stored,
    "DELETE /v1/coding/network-credentials/{host}": _stored,
    "POST /v1/tools/web/read": _page,
    "POST /v1/tools/web/scroll": _page,
    "POST /v1/tools/web/search": _page,
    "POST /v1/actions/{action_id}/decision": _all(CODING, ASKS),
    "POST /v1/scratchpads": _without("scratchpads"),
    "POST /v1/provider-keys": _without("provider_keys"),
    "POST /v1/vector-stores": _without("vector_stores"),
    "POST /v1/vector-stores/{vector_store_id}/files": _without("vector_store_files"),
    "POST /v1/vector-stores/{vector_store_id}/files (A record of your own)": _own_vectors,
    "POST /v1/vector-stores/{vector_store_id}/search (By a vector)": _own_vectors,
    "POST /v1/vector-stores/{vector_store_id}/vectors": _own_vectors,
    "PATCH /v1/vector-stores/{vector_store_id}/files/{file_id}": _own_vectors,
    "DELETE /v1/vector-stores/{vector_store_id}/files": _own_vectors,
    "GET /v1/admin/users/{target_user_id}/keys/protection": _portal,
    "DELETE /v1/admin/users/{target_user_id}/keys/{key_prefix}/protection": _portal,
    "GET /v1/admin/users/{target_user_id}/protected-resources": _portal,
}
#: The calls that the play leaves out, by what they need beyond Core. Each is proved with a double
#: of it in the module that stands beside it.
ELSEWHERE = {
    "a sandbox (test_coding_agent.py, test_coding_git.py)": [
        "PUT /v1/threads/{thread_id}/workspace",
        "GET /v1/threads/{thread_id}/workspace",
        "POST /v1/threads/{thread_id}/workspace/export",
        "POST /v1/threads/{thread_id}/workspace/pull-request",
        "DELETE /v1/threads/{thread_id}/workspace",
        "GET /v1/runs/{run_id}/stream",
        "GET /v1/coding/capabilities",
        "GET /v1/admin/capacity",
        "DELETE /v1/users/{user_id}",
    ],
    "GitHub (test_coding_git.py, test_coding_repositories.py)": [
        "POST /v1/git/links/github",
        "POST /v1/git/links/github/complete",
        "GET /v1/git/links/github",
        "GET /v1/git/repositories",
        "GET /v1/git/repositories/{owner}/{name}/branches",
    ],
    "an MCP server (test_tooling.py, test_mcp_sign_in.py)": [
        "GET /v1/mcp/servers/{server_id}/tools",
        "POST /v1/assistants/{assistant_id}/mcp-tools",
        "GET /v1/mcp/sign-in",
        "POST /v1/mcp/servers/{server_id}/sign-in",
        "POST /v1/mcp/sign-in/complete",
        "GET /v1/mcp/servers/{server_id}/sign-in",
        "DELETE /v1/mcp/servers/{server_id}/sign-in",
    ],
    "AWS (test_aws_account.py)": [
        "GET /v1/mcp/servers/{server_id}/aws-role",
        "PUT /v1/mcp/servers/{server_id}/aws-role",
        "DELETE /v1/mcp/servers/{server_id}/aws-role",
    ],
    "MySQL (test_mysql_vector_lifecycle.py)": [
        "DELETE /v1/files/{file_id}",
        "DELETE /v1/vector-stores/{vector_store_id}/files/{file_id}",
    ],
    "the encoder of texts (test_knowledge.py)": [
        "POST /v1/vector-stores/{vector_store_id}/search (By words)",
    ],
}


# --- the comparison -------------------------------------------------------------------------------

_IDS = (
    "asst_playground asst thread message run act mcpreg mcptool scratchpad file vect vsf pdvs pkey "
    "mem user ea steer chatcmpl resp msg"
)
_ID = re.compile(rf"^({'|'.join(_IDS.split())})[_-][\w…-]+$")
#: What is another at every call, by the name of its field.
VARIES = {"signed_url", "token", "score", "elapsed_s"}


def alike(value, key="", within=""):
    """A value as the comparison sees it: an id by its kind, a time by its form."""
    if isinstance(value, dict):
        return {name: alike(held, name, key) for name, held in value.items()}
    if isinstance(value, list):
        return [alike(held, key, within) for held in value]
    if value is None:
        return None
    if key in VARIES or within == "usage" and isinstance(value, int):
        return type(value).__name__
    if key.endswith("_at") or key == "created":
        zone = value.endswith(("Z", "+00:00")) if isinstance(value, str) else None
        return f"a time: {type(value).__name__}, {zone}"
    if isinstance(value, str):
        if re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", value):
            return "uuid"
        return _ID.sub(r"\1_*", value)
    return value


def differences(said, given, at=""):
    if isinstance(said, dict) and isinstance(given, dict):
        for name in {**said, **given}:
            if name not in given:
                yield f"{at}.{name} is only in the reference"
            elif name not in said:
                yield f"{at}.{name} is not in the reference: {json.dumps(given[name])[:90]}"
            else:
                yield from differences(said[name], given[name], f"{at}.{name}")
    elif isinstance(said, list) and isinstance(given, list):
        if len(said) != len(given):
            yield f"{at}: {len(said)} in the reference, {len(given)} in the answer"
        for place, (one, other) in enumerate(zip(said, given)):
            yield from differences(one, other, f"{at}[{place}]")
    elif isinstance(said, str) and said.endswith("…") and str(given).startswith(said[:-1]):
        return  # the reference shows how it begins
    elif said != given:
        yield f"{at}: {json.dumps(said)[:110]} in the reference, is {json.dumps(given)[:110]}"


@pytest.fixture
def account(core, reference, monkeypatch, tmp_path):
    settings = {
        "SIGNED_URL_SECRET": "s" * 32,
        "DOWNLOAD_BASE_URL": os.environ["ENTITIES_BASE_URL"] + "/v1/files/download",
        "INGESTION_EMBEDDING_MODEL": words.fields()["StoreCreate"]["embedding_model"][1],
        "SANDBOX_AUTH_SECRET": "t" * 32,
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_OWNERS": "*",
        "CODING_EGRESS_CREDENTIALS": "5",
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "handbook.pdf").write_bytes(b"%PDF-1.7\n".ljust(48213))
    vectors = VectorStoreManager.__new__(VectorStoreManager)
    vectors.client = QdrantClient(":memory:")
    monkeypatch.setattr(
        importlib.import_module(f"{ROUTERS}.vectors_router"), "get_vector_runtime", lambda: vectors
    )
    monkeypatch.setattr(
        importlib.import_module(f"{ROUTERS}.sandbox_auth_router"),
        "SANDBOX_URL",
        "wss://api.example.com/ws/computer",
    )

    async def found(self, query, count=10, **more):
        hit = {"title": "Museums in Paris", "url": ARTICLE, "content": "Three to begin with."}
        return [SearxNGResult({**hit, "engine": "bing"})]

    monkeypatch.setattr(SearxNGClient, "search", found)
    monkeypatch.setattr(coding_steering, "_client", None)
    return Account(core, reference, vectors, monkeypatch)


@pytest.mark.invariant("INV-ARC-17")
def test_every_example_is_answered_as_the_reference_shows(account, reference):
    """Its cURL sample as it stands, for an account that has one of everything."""
    left_out, wrong = {name for names in ELSEWHERE.values() for name in names}, []
    for name, title in EXAMPLES:
        label = f"{name} ({title})" if title else name
        if left_out & {name, label}:
            continue
        account.again()
        change = STATE.get(label) or STATE.get(name)
        if change:
            change(account)
            account.db.commit()
        code, said = account.call(name, title)
        if code != status(call_of(reference, name)):
            wrong.append(f"{label}: {code} {said[:200]}")
            continue
        expected = shown(reference, name, title)
        if isinstance(expected, str):
            given = said.strip("\n")
        else:
            given = json.loads(said) if said else None
        if name == "GET /v1/models":  # the reference shows one of them
            one = expected["data"][0]["id"]
            given["data"] = [each for each in given["data"] if each["id"] == one]
        found = list(differences(alike(expected), alike(given)))
        wrong += [f"{label}{each}" for each in found]
    assert not wrong, "\n".join(wrong)


@pytest.mark.invariant("INV-ARC-17")
def test_another_account_is_answered_like_one_that_does_not_exist(account):
    """In the three ways that the introduction names."""
    ways = "with 404, or as an empty list. Another account itself and its keys answer 403."
    assert ways in " ".join(words.introduction().split())
    seen, off = {}, {name for names in ELSEWHERE.values() for name in names}
    for name, (group, _, _) in OPERATIONS.items():
        method, path = name.split(" ")
        if method != "GET" or "{" not in path or name in off:
            continue
        if "/admin/" in path or group.name == "Platform services":  # an administrator's
            continue
        others = [COLLEAGUE, "user_of_nobody"] if "{user_id}" in path else ["nothing"]
        for other in others:
            address = re.sub(r"{\w+}", other, path)
            asked = f'curl "$ENTITIES_BASE_URL{address}" -H "X-API-Key: $ENTITIES_API_KEY"'
            code, said = account.run(asked)
            empty = code == "200" and json.loads(said)["data"] == []
            seen.setdefault(path, set()).add("an empty list" if empty else code)
    for path in ("/v1/assistants/{assistant_id}/runs", "/v1/threads/{thread_id}/runs"):
        assert seen.pop(path) == {"an empty list"}
    for path in ("", "/apikeys", "/apikeys/{key_prefix}"):
        assert seen.pop("/v1/users/{user_id}" + path) == {"403"}
    assert len(seen) > 20 and {*map(frozenset, seen.values())} == {frozenset({"404"})}, seen


#: What the SDK sends in a way of its own: a field of the example, and what stands in its place.
ITS_OWN_WAY = {
    "POST /v1/completions (One reply, without a thread)": "provider_key_id",  # the key itself
    "POST /v1/vector-stores": "shared_id",  # one that it makes
}


def _templates(reference):
    """Every call as a pattern of its address, those without a parameter first."""
    for name in sorted(OPERATIONS, key=lambda each: each.count("{")):
        method, path = name.split(" ")
        yield name, method, re.compile(re.sub(r"\\{\w+\\}", "[^/]+", re.escape(path)))


@pytest.mark.invariant("INV-ARC-17")
def test_the_samples_of_the_sdk_make_the_same_calls(reference, monkeypatch, tmp_path):
    """Each runs with the real SDK, which is given the answers that the reference shows."""
    monkeypatch.setenv("ENTITIES_BASE_URL", "http://core.example.invalid")
    monkeypatch.setenv("ENTITIES_API_KEY", KEYS[USER])
    monkeypatch.chdir(tmp_path)
    (tmp_path / "handbook.pdf").write_bytes(b"%PDF-1.7")
    templates, asked, now = list(_templates(reference)), [], {}

    def answer(request):
        path = request.url.path
        name = next(n for n, m, p in templates if m == request.method and p.fullmatch(path))
        asked.append((name, request))
        first = (words_of(name).examples or (words.NO_EXAMPLE,))[0].title
        said = shown(reference, name, now["title"] if name == now["name"] else first)
        if isinstance(said, dict) and "base64" in said:
            said = {**said, "base64": said["base64"].strip("…")}
        code = int(status(call_of(reference, name)))
        if isinstance(said, str):
            kind = {"content-type": "text/event-stream"}
            return httpx.Response(code, text=said + "\n\n", headers=kind)
        return httpx.Response(code, json=said) if said is not None else httpx.Response(code)

    def handle(self, request):
        request.read()
        return answer(request)

    async def handle_async(self, request):
        await request.aread()
        return answer(request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    wrong = []
    for name, title in EXAMPLES:
        source = sample(reference, name, title, "Python")
        if source is None or re.search(r"^from (openai|anthropic) ", source, re.M):
            continue
        now.update(name=name, title=title)
        asked.clear()
        label = f"{name} ({title})" if title else name
        try:
            with redirect_stdout(io.StringIO()):
                exec(compile(source, label, "exec"), {})
        except Exception as failed:
            wrong.append(f"{label}: {type(failed).__name__}: {str(failed)[:300]}")
            continue
        sent = [request for called, request in asked if called == name]
        if not sent:
            wrong.append(f"{label}: calls {[called for called, _ in asked]}")
            continue
        shell = re.search(r'\$ENTITIES_BASE_URL([^"?]+)', sample(reference, name, title, "Shell"))
        if sent[0].url.path != shell[1]:
            wrong.append(f"{label}: {shell[1]} in the cURL sample, {sent[0].url.path} called")
        there = words_of(name).examples or (words.NO_EXAMPLE,)
        body = next(example.body for example in there if example.title == title)
        given = json.loads(sent[0].content) if body is not None else {}
        for field, value in (body or {}).items():
            sends = given.get(field)
            if sends != value and ITS_OWN_WAY.get(label) != field:
                wrong.append(f"{label}.{field}: {value!r} in the example, {sends!r} sent")
    assert not wrong, "\n".join(wrong)


@pytest.mark.invariant("INV-ARC-17")
def test_the_opening_pages_run_as_they_stand(account, capsys):
    """One example after the other, as somebody who reads them does."""
    found = re.findall(r"^```(\w+)\n(.*?)^```$", words.introduction(), re.M | re.S)
    whole, functions = (text for language, text in found if language == "python")
    names, said = {}, "".join(account.beyond.words)
    exec(compile(whole, "introduction.md", "exec"), names)
    assert capsys.readouterr().out == said

    # The next one reads a Run whose assistant has a function of the reader's.
    offered = (example.body for example in words_of("POST /v1/assistants").examples)
    given = next(body for body in offered if body["tools"][0]["type"] == "function")
    client, stream = names["client"], names["stream"]
    assistant = client.assistants.create_assistant(**{**given, "model": names["assistant"].model})
    thread = client.threads.create_thread()
    message = client.messages.create_message(
        thread_id=thread.id, assistant_id=assistant.id, content="How is Paris?"
    )
    run = client.runs.create_run(assistant_id=assistant.id, thread_id=thread.id)
    stream.setup(
        thread_id=thread.id, assistant_id=assistant.id, message_id=message.id, run_id=run.id
    )
    exec(compile(functions, "introduction.md", "exec"), names)
    assert capsys.readouterr().out == said
    assert "mild, 18 °C" in str(account.beyond.asked[-1].messages[-1])

    asked = [text for language, text in found if language == "bash" and "curl" in text]
    assert asked and [account.run(text)[0] for text in asked] == ["200"] * len(asked)


# --- the words ------------------------------------------------------------------------------------


@pytest.mark.invariant("INV-ARC-17")
@pytest.mark.parametrize("offered", [True, False])
def test_every_operation_has_its_entry(offered):
    """Whether the deployment offers the compatible APIs or not."""
    whole = _application(offered).openapi()
    there = {f"{m.upper()} {path}" for path, item in whole["paths"].items() for m in item}
    optional = {name for name, (group, *_) in OPERATIONS.items() if group.name == "Compatible APIs"}
    assert there == {*OPERATIONS} - (set() if offered else optional)
    tags = {tag for each in whole["x-tagGroups"] for tag in each["tags"]}
    assert tags == {tag["name"] for tag in whole["tags"]}
    assert ("OpenAI-compatible" in tags) is offered


def _fields_of(document):
    """Every field and parameter of a description, by where it stands: its words."""
    for name, model in document["components"]["schemas"].items():
        for field, schema in model.get("properties", {}).items():
            yield name, field, schema.get("description")
    for path, item in document["paths"].items():
        for method, call in item.items():
            where = f"{method.upper()} {path}"
            for given in call.get("parameters", []):
                yield where, given["name"], given.get("description")
            for content in call.get("requestBody", {}).get("content", {}).values():
                for field, schema in content.get("schema", {}).get("properties", {}).items():
                    yield where, field, schema.get("description")


@pytest.mark.invariant("INV-ARC-17")
def test_every_field_has_its_words_and_no_words_fit_nothing(reference):
    there, told = set(), words.fields()
    for where, field, said in _fields_of(reference.whole):
        assert said, f"{where}: {field} has no words"
        there |= {(where, field), (words.EVERYWHERE, field)}
    assert {(where, field) for where in told for field in told[where]} <= there


@pytest.mark.invariant("INV-ARC-17")
def test_every_example_fits_the_models_of_its_route(reference):
    """Also of a call that the play leaves out: what it sends, and what it is said to answer."""
    wrong = []
    for route in iter_route_contexts(reference.app.routes):
        for method in getattr(route, "methods", None) or ():
            call = reference.whole["paths"].get(route.path, {}).get(method.lower())
            if call is None:
                continue
            body = getattr(route, "body_field", None)
            answer = call["responses"][status(call)]
            for model, held in (
                (body and body.field_info.annotation, call.get("requestBody", {})),
                (getattr(route, "response_model", None), answer),
            ):
                given = held.get("content", {}).get("application/json", {})
                shown_here = [given["example"]] if "example" in given else []
                shown_here += [each["value"] for each in given.get("examples", {}).values()]
                for example in shown_here if model else []:
                    try:
                        TypeAdapter(model).validate_json(json.dumps(example))
                    except ValidationError as no:
                        wrong.append(f"{method} {route.path}: {no}")
    assert not wrong, "\n".join(wrong)


@pytest.mark.invariant("INV-ARC-17")
@pytest.mark.parametrize("offered", [True, False])
def test_every_link_leads_to_a_part_of_the_page(offered):
    """Where the deployment doesn't offer a part, only the words of a link to it stay."""
    whole = _application(offered).openapi()
    titles = re.findall(r"^## (.+)$", whole["info"]["description"], re.M)
    titles += [tag["x-displayName"] for tag in whole["tags"]]
    titles += [call["summary"] for item in whole["paths"].values() for call in item.values()]
    parts = [describe.slug(title) for title in titles]
    assert len(parts) == len({*parts})
    links = re.findall(r"\]\((/mydocs)?#([^)]*)\)", json.dumps(whole, ensure_ascii=False))
    assert links and {*links} <= {("/mydocs", part) for part in parts}
    if offered:
        documents = [words.introduction(), *words.fields().values(), *words.groups()]
        written = re.findall(r"\]\(#([^)]*)\)", str(documents))
        assert written and {*written} <= {*parts}


@pytest.mark.invariant("INV-ARC-17")
def test_what_the_reference_does_not_know_stays_as_it_was(reference):
    """A new operation comes last, as its code describes it, until it has an entry."""
    plain = json.loads(json.dumps(reference.plain))
    new = {"tags": ["New"], "summary": "New", "responses": {"200": {"description": "OK"}}}
    plain["paths"] = {"/v1/new": {"get": new}, **plain["paths"]}
    before = json.dumps(plain)
    whole = describe.described(plain)
    same = json.dumps(plain) == before  # two long texts, which pytest would compare for minutes
    assert same
    assert [*whole["paths"]][-1] == "/v1/new" and whole["paths"]["/v1/new"]["get"] == new


@pytest.mark.invariant("INV-ARC-17")
def test_a_default_that_is_shown_is_the_one_that_counts(reference):
    """What an example leaves out has the value, in the answer that was played, which the
    description names for it."""
    models, seen = reference.whole["components"]["schemas"], 0
    for name in OPERATIONS:
        call = call_of(reference, name)
        asked = call.get("requestBody", {}).get("content", {}).get("application/json", {})
        model = models.get(asked.get("schema", {}).get("$ref", "").rpartition("/")[2], {})
        for example in words_of(name).examples:
            said = shown(reference, name, example.title)
            for field, schema in model.get("properties", {}).items():
                if isinstance(said, dict) and field in said and field not in (example.body or {}):
                    if schema.get("default") is not None:
                        seen += 1
                        assert said[field] == schema["default"], (name, example.title, field)
    assert seen > 20


# --- the page -------------------------------------------------------------------------------------


class _Tree(HTMLParser):
    """A document as nested lists, [tag, attributes, what it holds], for the model below."""

    def __init__(self, text):
        super().__init__()
        self.open = [["root", {}, []]]
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        made = [tag, {name: value or "" for name, value in attrs}, []]
        self.open[-1][2].append(made)
        if tag not in ("meta", "link", "img", "input", "br"):
            self.open.append(made)

    def handle_endtag(self, tag):
        assert self.open.pop()[0] == tag

    def handle_data(self, data):
        self.open[-1][2].append(data)


# What the page's program needs of a browser, and no more: a property or a method that isn't here
# stops it. ``made`` names every kind of element that the program has made, and ``told`` is what
# the test reads.
_BROWSER = r"""
const vm = require("vm");
const { tree, script, api, address } = JSON.parse(require("fs").readFileSync(0, "utf8"));
const made = new Set(), followed = [];
let focused = null;
class Text {
  constructor(text) { this.textContent = String(text); }
}
class Element {
  constructor(tag) {
    Object.assign(this, { tag, names: {}, childNodes: [], heard: {}, dataset: {} });
  }
  setAttribute(name, value) {
    this.names[name] = String(value);
    if (name.startsWith("data-")) this.dataset[name.slice(5)] = value;
  }
  getAttribute(name) { return name in this.names ? this.names[name] : null; }
  hasAttribute(name) { return name in this.names; }
  removeAttribute(name) { delete this.names[name]; }
  get id() { return this.names.id || ""; }
  take(held) {
    return held.map((each) => {
      const node = each instanceof Object ? each : new Text(each);
      node.remove?.();
      return Object.assign(node, { parent: this });
    });
  }
  append(...held) { this.childNodes.push(...this.take(held)); }
  prepend(...held) { this.childNodes.unshift(...this.take(held)); }
  replaceChildren(...held) { this.childNodes = []; this.append(...held); }
  replaceWith(other) {
    const all = this.parent.childNodes;
    all.splice(all.indexOf(this), 1, ...this.parent.take([other]));
  }
  remove() {
    const all = this.parent?.childNodes;
    if (all?.includes(this)) all.splice(all.indexOf(this), 1);
  }
  get nextSibling() {
    const all = this.parent.childNodes;
    return all[all.indexOf(this) + 1] || null;
  }
  get textContent() { return this.childNodes.map((each) => each.textContent).join(""); }
  set textContent(text) { this.replaceChildren(text); }
  get classList() {
    const { names } = this;
    return {
      contains: (name) => (names.class || "").split(" ").includes(name),
      toggle: (name, on) => { names.class = on ? name : ""; },
    };
  }
  addEventListener(name, hear) { (this.heard[name] ||= []).push(hear); }
  fire(name, more) {
    const event = { target: this, preventDefault() {}, ...more };
    return Promise.all((this.heard[name] || []).map((hear) => hear(event)));
  }
  click() {
    if (this.tag === "a") followed.push(this.getAttribute("href"));
    return this.fire("click");
  }
  fits(look) {
    const [, tag, rest] = look.match(/^([a-z0-9]*)(.*)$/);
    const marks = rest.match(/[#.][\w-]+|\[[\w-]+(=\w+)?\]/g) || [];
    return (!tag || this.tag === tag) && marks.every((mark) => {
      if (mark[0] === "#") return this.names.id === mark.slice(1);
      if (mark[0] === ".") return this.classList.contains(mark.slice(1));
      const [name, value] = mark.slice(1, -1).split("=");
      return name in this.names && (value === undefined || this.names[name] === value);
    });
  }
  *all() {
    for (const each of this.childNodes.filter((held) => held instanceof Element)) {
      yield each;
      yield* each.all();
    }
  }
  querySelectorAll(look) {
    const within = (from, each) =>
      [...new Set(from.flatMap((node) => [...node.all()].filter((held) => held.fits(each))))];
    return look.split(" ").reduce(within, [this]);
  }
  querySelector(look) { return this.querySelectorAll(look)[0] || null; }
  focus() { focused = this; }
  scrollIntoView() {}
  showModal() { this.open = true; }
  close() { this.open = false; }
}
const grown = ([tag, names, held]) => {
  const node = new Element(tag);
  for (const [name, value] of Object.entries(names)) node.setAttribute(name, value);
  node.append(...held.map((each) => (Array.isArray(each) ? grown(each) : each)));
  return node;
};
const document = grown(tree), heard = {}, copied = [];
Object.assign(document, {
  body: document.querySelector("body"),
  createElement: (tag) => { made.add(tag); return new Element(tag); },
  createElementNS: (space, tag) => new Element(tag),
});
const location = { href: address, hash: "" };
const clipboard = { writeText: async (text) => { copied.push(text); } };
vm.runInNewContext(script, {
  document, location, URL, navigator: { platform: "Linux", clipboard },
  setTimeout: () => {}, scrollTo: () => {},
  addEventListener: (name, hear) => { heard[name] = hear; },
  fetch: async (asked) => ({ ok: asked === "openapi.json", text: async () => JSON.stringify(api) }),
});
const content = document.querySelector("#content");
const go = (hash) => { location.hash = hash; heard.hashchange(); };
const told = (what) => process.stdout.write(JSON.stringify(what));
"""

# Every part of the page, one after another.
_WALK = r"""
(async () => {
  await new Promise(setImmediate);
  const shown = [];
  const words = (look) => content.querySelectorAll(look).map((each) => each.textContent);
  for (const entry of document.querySelectorAll("#contents a")) {
    go(entry.getAttribute("href"));
    const closed = () => content.querySelectorAll("details").filter((each) => !each.open);
    for (let each; (each = closed()[0]); ) { each.open = true; await each.fire("toggle"); }
    await content.querySelector("button").click();
    shown.push({
      entry: entry.textContent,
      tab: document.title,
      title: words("h1")[0],
      text: content.textContent,
      code: words("pre"),
      fields: words(".name code"),
      links: content.querySelectorAll("a").map((each) => each.getAttribute("href")),
      markdown: copied.pop(),
    });
  }
  told({ shown, made: [...made] });
})();
"""

# The search and the lists of a part, as somebody uses them who has no mouse.
_KEYS = r"""
(async () => {
  await new Promise(setImmediate);
  const search = document.querySelector("#search"), field = search.querySelector("input");
  const state = () => {
    const options = search.querySelectorAll("a");
    return {
      open: search.open === true,
      field: { ...field.names },
      list: { ...search.querySelector("ul").names },
      options: options.map((each) => ({ ...each.names, words: each.textContent, in: each.parent.names.role })),
      said: search.querySelectorAll("[role=status]").map((each) => each.textContent),
    };
  };
  const searched = { before: state() };
  await heard.keydown({ key: "k", ctrlKey: true, target: { tagName: "BODY" }, preventDefault() {} });
  searched.opened = state();
  field.value = "delete assistant";
  await field.fire("input");
  searched.found = state();
  for (const [name, key] of [["down", "ArrowDown"], ["up", "ArrowUp"], ["last", "ArrowUp"]]) {
    await search.fire("keydown", { key });
    searched[name] = state();
  }
  await search.fire("keydown", { key: "ArrowDown" });
  await search.fire("keydown", { key: "Enter" });
  searched.entered = state();
  field.value = "zzqq";
  await field.fire("input");
  searched.nothing = state();
  const chosen = [];
  go("#create-an-assistant");
  for (const [label, value] of [["Language", "Python"], ["Example", "with-your-documents"], ["Language", "Shell"]]) {
    const list = content.querySelector(`select[aria-label=${label}]`);
    list.value = value;
    await list.fire("change");
    chosen.push({
      focused: [focused.tag, focused.getAttribute("aria-label")],
      there: content.querySelectorAll("select").includes(focused),
      values: content.querySelectorAll("option").filter((each) => each.hasAttribute("selected")).map((each) => each.names.value),
      code: content.querySelector("pre").textContent,
    });
  }
  told({ searched, followed, chosen });
})();
"""


def _node():
    """The Node that Playwright brings along, or the machine's own."""
    from playwright._impl._driver import compute_driver_executable

    node = compute_driver_executable()[0]
    return node if shutil.which(node) else shutil.which("node")


def _seen(reference, api, act=_WALK):
    """What the page shows of a description, part by part, and the kinds of elements it makes; or
    what another ``act`` tells of it."""
    html = TestClient(reference.app).get("/mydocs").text
    script = re.search(r"<script>(.*?)</script>", html, re.S)[1]
    tree = _Tree(re.sub(r"<(script|style)>.*?</\1>", "", html, flags=re.S)).open[0]
    ran = subprocess.run(
        [_node(), "-e", _BROWSER + act],
        input=json.dumps(
            {"tree": tree, "script": script, "api": api, "address": "https://core.example/mydocs"}
        ),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ran.returncode == 0, ran.stderr[-2000:]
    return json.loads(ran.stdout)


def _named(reference, schema):
    """The fields of an object, in all of its forms."""
    models = reference.whole["components"]["schemas"]
    while "$ref" in schema:
        schema = models[schema["$ref"].rpartition("/")[2]]
    found = {*schema.get("properties", {})}
    for form in (*schema.get("anyOf", []), schema.get("items", {})):
        found |= _named(reference, form) if form else set()
    return found


@pytest.mark.invariant("INV-ARC-17")
def test_the_page_shows_all_of_the_description(reference):
    """Every part in its order, its fields, and its code for the address that it is served at."""
    seen = _seen(reference, reference.whole)
    by_title = {part["title"]: part for part in seen["shown"]}
    order = [each.heading for each in words.sections(words.introduction()) if each.level == 2]
    for group in words.groups():
        for resource in group.resources:
            order += [resource.label, *(operation.title for operation in resource.operations)]
    assert [part["title"] for part in seen["shown"]] == order and len(by_title) == len(order)
    slugs = {"#" + describe.slug(title) for title in order}
    for part in seen["shown"]:
        assert part["tab"] == f"{part['title']} | Project David API"
        assert {link for link in part["links"] if link.startswith("#")} <= slugs
        assert not re.search(r"undefined|\[object|NaN|api\.example\.com|\(/mydocs", part["text"])
        assert part["markdown"].startswith(f"# {part['title']}\n")

    for name, (_, resource, operation) in OPERATIONS.items():
        part, call = by_title[operation.title], call_of(reference, name)
        assert operation.label in part["entry"]
        assert f"{operation.method}{operation.path}" in part["text"]
        said = call["description"]
        assert said.replace("(/mydocs#", "(https://core.example/mydocs#") in part["markdown"]
        lead = re.sub(r"\[([^\]]+)\]\([^)]*\)|[`*]", r"\1", said.split("\n\n")[0])
        assert " ".join(lead.split()) in part["text"], name
        fields = {given["name"] for given in call.get("parameters", [])}
        for held in (call.get("requestBody", {}), call["responses"][status(call)]):
            for content in held.get("content", {}).values():
                fields |= _named(reference, content.get("schema", {}))
        assert fields <= {*part["fields"]}, (name, fields - {*part["fields"]})
        first = (operation.examples or (words.NO_EXAMPLE,))[0].title
        source = sample(reference, name, first, "Shell")
        source = source.replace("$ENTITIES_BASE_URL", "https://core.example")
        assert part["code"][-2:][0] == source or part["code"][-1] == source, name
        assert f"```bash\n{source}\n```" in part["markdown"]
        tries = [urljoin("https://core.example/mydocs", link) for link in part["links"]]
        tag = resource.tag.replace(" ", "%20")
        there = f"https://core.example/mydocs/try#/{tag}/{call['operationId']}"
        assert there in tries
        answer = shown(reference, name, first)
        if answer is not None:
            given = part["code"][-1].replace("https://core.example", describe.ADDRESS)
            given = given.replace("wss://core.example", "wss://api.example.com")
            assert given == answer if isinstance(answer, str) else json.loads(given) == answer


@pytest.mark.invariant("INV-ARC-17")
def test_the_search_says_which_entry_is_chosen(reference):
    """The focus stays in the field. What the arrows choose is told to a screen reader by the
    roles of a field with a list (https://www.w3.org/WAI/ARIA/apg/patterns/combobox/)."""
    told = _seen(reference, reference.whole, _KEYS)
    searched = told["searched"]
    assert [name for name, each in searched.items() if each["open"]] == [
        *("opened", "found", "down", "up", "last")
    ]
    chosen = {}
    for name, each in searched.items():
        field, options = each["field"], each["options"]
        assert (field["role"], field["aria-autocomplete"]) == ("combobox", "list")
        assert each["list"]["role"] == "listbox" and each["list"]["aria-label"]
        assert field["aria-controls"] == each["list"]["id"]
        assert field["aria-expanded"] == ("true" if options else "false")
        assert {(option["role"], option["tabindex"], option["in"]) for option in options} <= {
            ("option", "-1", "none")
        }
        assert len({option["id"] for option in options}) == len(options)
        marked = [option for option in options if option["aria-selected"] == "true"]
        assert [option["id"] for option in marked] == [
            field[name] for name in ("aria-activedescendant",) if name in field
        ]
        assert len(marked) == bool(options)
        assert each["said"] == ["Nothing has these words." if name == "nothing" else ""]
        chosen[name] = marked and options.index(marked[0])
    found = searched["found"]["options"]
    assert found[0]["words"].startswith("Delete an assistant") and len(found) > 2
    last = len(found) - 1
    assert chosen == {
        **{"before": [], "opened": 0, "found": 0, "down": 1, "up": 0, "last": last},
        **{"entered": 0, "nothing": []},
    }
    assert told["followed"] == ["#delete-an-assistant"]


@pytest.mark.invariant("INV-ARC-17")
def test_a_list_of_the_examples_keeps_the_focus(reference):
    """The code is drawn anew for the example and the language that somebody chose, and the next key
    still goes to the list that they are in."""
    steps = _seen(reference, reference.whole, _KEYS)["chosen"]
    assert [step["focused"] for step in steps] == [
        *(["select", label] for label in ("Language", "Example", "Language"))
    ]
    assert all(step["there"] for step in steps)
    assert [step["values"][-2:] for step in steps] == [
        *([steps[0]["values"][0], "Python"], ["with-your-documents", "Python"]),
        ["with-your-documents", "Shell"],
    ]
    assert ["curl" in step["code"] for step in steps] == [False, False, True]
    assert "vector_store_ids" not in steps[0]["code"] and "vector_store_ids" in steps[1]["code"]


@pytest.mark.invariant("INV-ARC-17")
def test_words_of_the_description_never_become_markup(reference):
    """Whatever stands in it: text stays text, and a link leads to this page or to the web."""
    bad = '<img src=x onerror=alert(1)><script>alert(1)</script> [go](javascript:alert(1)) `<b>`'
    call = {"summary": bad, "description": bad, "responses": {"200": {"description": "OK"}}}
    call["parameters"] = [{"name": "<i>", "in": "query", "description": bad, "schema": {}}]
    seen = _seen(reference, {"info": {"description": bad}, "paths": {"/v1/<b>": {"get": call}}})
    assert [part["title"] for part in seen["shown"]] == ["Other", bad]
    assert seen["shown"][1]["text"].count("<script>alert(1)</script>") == 3
    assert not {"img", "script", "i"} & {*seen["made"]}
    links = [link for part in seen["shown"] for link in part["links"]]
    assert links and all(link.startswith("#") for link in links)


@pytest.mark.invariant("INV-ARC-17")
def test_the_page_brings_all_that_it_needs(reference):
    """It loads nothing but the description beside it, and nothing else may run in it."""
    client = TestClient(reference.app)
    answer = client.get("/mydocs")
    html, policy = answer.text, answer.headers["content-security-policy"]
    assert answer.status_code == 200 and answer.headers["content-type"].startswith("text/html")

    def only(tag):
        held = re.search(rf"<{tag}>(.*?)</{tag}>", html, re.S)[1]
        return f"'sha256-{base64.b64encode(hashlib.sha256(held.encode()).digest()).decode()}'"

    assert dict(each.split(" ", 1) for each in policy.split("; ")) == {
        "default-src": "'none'",
        "script-src": only("script"),
        "style-src": only("style"),
        "img-src": "data:",
        "font-src": "data:",
        "connect-src": "'self'",
        "base-uri": "'none'",
        "form-action": "'none'",
        "frame-ancestors": "'none'",
    }
    # No mark is left unfilled, no text becomes markup, and nothing is kept in the browser.
    assert not re.search(r"\{\{\w+\}\}|innerHTML|outerHTML|insertAdjacent|document\.write", html)
    assert not re.search(r"(local|session)Storage|\.cookie|indexedDB", html)
    markup = re.sub(r"<(script|style)>.*?</\1>", "", html, flags=re.S)
    assert not re.search(r"\s(on\w+|style)=", markup)
    # Without a script it says where the description is, and not that something is being loaded.
    [main] = re.findall(r"<main[^>]*>(.*?)</main>", markup, re.S)
    assert re.fullmatch(r"<noscript>.*href=\"openapi\.json\".*</noscript>", main)
    loaded = re.findall(r'\ssrc="([^"]*)"|<link[^>]*\shref="([^"]*)"', markup)
    loaded += [(each, "") for each in re.findall(r'url\("?([^)"]*)', html)]
    assert len(loaded) >= 3 and all("".join(each).startswith("data:") for each in loaded)


@pytest.mark.invariant("INV-ARC-17")
def test_every_address_of_the_documentation_leads_to_it(reference):
    client = TestClient(reference.app, follow_redirects=False)
    former = client.get("/altredoc")
    assert former.status_code == 307
    # Also where a proxy serves Core under a prefix.
    leads = urljoin("https://example.com/core/altredoc", former.headers["location"])
    assert leads == "https://example.com/core/mydocs"
    assert client.get("/openapi.json").json() == json.loads(json.dumps(reference.whole))
    # Where its calls can be tried, by Swagger's own program, which would list the page's marks.
    tried = client.get("/mydocs/try").text
    assert "SwaggerUIBundle(" in tried and '"showExtensions": false' in tried
    assert {client.head(path).status_code for path in ("/mydocs", "/mydocs/try")} == {200}
