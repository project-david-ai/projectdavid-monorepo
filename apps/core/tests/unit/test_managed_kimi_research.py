"""Offline stateful /v1/completions, including recursive SDK calls and SQL ledgers."""

import asyncio
import base64
import hashlib
import importlib
import itertools
import json
import socket
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from PIL import Image
from projectdavid.clients.synchronous_inference_wrapper import (
    SynchronousInferenceStream,
)
from projectdavid_orm import (
    Action,
    Assistant,
    File,
    GeneratedArtifact,
    InferenceUsageAttempt,
    Message,
    ProviderKey,
    Run,
    Scratchpad,
    Thread,
    User,
)
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionActor,
    ExecutionEvent,
    RunDelegation,
    RunExecutionEpoch,
)
from sqlalchemy import Integer, event, select
from sqlalchemy.engine.create import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.entities_api.cache import message_cache
from src.api.entities_api.cache.assistant_cache import AssistantCache
from src.api.entities_api.clients import unified_async_client
from src.api.entities_api.clients.bedrock_models import MODELS
from src.api.entities_api.clients.bedrock_runtime_config import BedrockRuntimeConfig
from src.api.entities_api.clients.inference_accounting_context import (
    current_accounting_scope,
)
from src.api.entities_api.clients.managed_billing_bridge import ManagedBillingBridge
from src.api.entities_api.db import database
from src.api.entities_api.harness import session as harness_session
from src.api.entities_api.models.models import AccountErasure
from src.api.entities_api.orchestration.engine import (
    inference_arbiter,
    orchestrator_core,
)
from src.api.entities_api.orchestration.mixins import (
    client_factory_mixin,
    consumer_tool_handlers_mixin,
    context_mixin,
    streaming_mixin,
)
from src.api.entities_api.services import (
    actions_service,
    assistants_service,
    coding_tool,
    message_service,
)
from src.api.entities_api.services import native_execution_service as native
from src.api.entities_api.services import (
    runs_service,
    scratchpad_service,
    threads_service,
)
from src.api.entities_api.services.scratchpad_resource_service import (
    ScratchpadResourceService,
)

router = importlib.import_module("src.api.entities_api.routers.inference_router")
ERGO = "bedrock/global.amazon.ergo-1.0"
KIMI = "bedrock/global.moonshotai.kimi-k3.1"
MANAGED_QWEN = "bedrock/qwen.qwen3-next-80b-a3b"
QWEN = "together-ai/Qwen/Qwen3-32B"
OWNER = "user_research"
CORE = "http://core.invalid"
URLS = ("https://sources.invalid/a", "https://sources.invalid/b")
PLAN = "Check A and B independently"
FINDINGS = [f"Finding {i} [source]({url})" for i, url in enumerate(URLS)]
REPORT = "Consolidated report\n" + "\n".join(FINDINGS)


class MemoryRedis:
    def __init__(self):
        self.data = {}
        self.expiry = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.data[key] = value
        self.expiry[key] = ex

    def rpush(self, key, *values):
        self.data.setdefault(key, []).extend(values)
        return len(self.data[key])

    def rpushx(self, key, *values):
        return self.rpush(key, *values) if key in self.data else 0

    def ltrim(self, key, start, end):
        self.data[key] = self.data[key][start:]

    def expire(self, key, seconds):
        self.expiry[key] = seconds

    def lrange(self, key, start, end):
        assert (start, end) == (0, -1)
        return self.data.get(key, [])

    def delete(self, key):
        self.data.pop(key, None)


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    # SQLite requires INTEGER for an auto-incrementing key. Supply MySQL's
    # sequence_no at insertion so provider history has real persistence order.
    monkeypatch.setattr(ExecutionEvent.__table__.c.id, "type", Integer())
    sequence = itertools.count(1)

    def number_message(mapper, connection, target):
        target.sequence_no = next(sequence)

    event.listen(Message, "before_insert", number_message)
    try:
        for model in (
            User,
            AccountErasure,
            Assistant,
            Thread,
            Scratchpad,
            Run,
            Action,
            Message,
            File,
            ProviderKey,
            GeneratedArtifact,
            RunExecutionEpoch,
            ExecutionActor,
            ExecutionEvent,
            RunDelegation,
            InferenceUsageAttempt,
            Assistant.mcp_tools.property.mapper.class_,
        ):
            model.__table__.create(engine)
        for relation in (Thread.participants, Assistant.users):
            relation.property.secondary.create(engine)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        for module in (
            database,
            router,
            actions_service,
            assistants_service,
            message_service,
            native,
            runs_service,
            threads_service,
        ):
            monkeypatch.setattr(module, "SessionLocal", factory)
        with factory.begin() as db:
            db.add_all([User(id=OWNER), User(id="other")])
            db.add(
                ProviderKey(
                    id="registered",
                    provider="together-ai",
                    owner_id=OWNER,
                    credential_id="c",
                    fingerprint="a" * 64,
                )
            )
        yield factory
    finally:
        event.remove(Message, "before_insert", number_message)
        engine.dispose()


def provider_sse(reply, label):
    def frame(delta, finish=None):
        return {
            "id": label,
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }

    frames = [
        frame({"reasoning_content": label, "thinking": label, "reasoning": label})
    ]
    if isinstance(reply, tuple):
        tool, arguments = reply
        frames.extend(
            [
                frame(
                    {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": f"call_{label}",
                                "type": "function",
                                "function": {"name": tool, "arguments": ""},
                            }
                        ]
                    }
                ),
                frame(
                    {
                        "tool_calls": [
                            {
                                "index": 0,
                                "function": {"arguments": json.dumps(arguments)},
                            }
                        ]
                    }
                ),
                frame({}, "tool_calls"),
            ]
        )
    else:
        frames.extend([frame({"content": reply}), frame({}, "stop")])
    frames.append(
        {
            "id": label,
            "object": "chat.completion.chunk",
            "choices": [],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 30,
                "total_tokens": 130,
                "prompt_tokens_details": {
                    "cached_tokens": 20,
                    "cache_write_tokens": 10,
                },
                "completion_tokens_details": {"reasoning_tokens": 12},
            },
        }
    )
    return "".join(f"data: {json.dumps(f)}\n\n" for f in frames) + "data: [DONE]\n\n"


class Scenario:
    def __init__(self, sessions):
        self.sessions = sessions
        self.turns = defaultdict(list)
        self.requests = []
        self.billing = []
        self.fault = None
        self.model = KIMI

    def rows(self, cls):
        with self.sessions() as db:
            return db.scalars(select(cls)).all()

    def reply(self, run_id, turn):
        if run_id == self.root.id:
            if self.fault == "bad_citation" and turn == 6:
                return FINDINGS[0]
            report = FINDINGS[0] if self.fault == "empty" else REPORT
            return [
                ("update_scratchpad", {"content": PLAN}),
                ("delegate_research_task", {"task": "Investigate A"}),
                ("delegate_research_task", {"task": "Investigate B"}),
                ("read_scratchpad", {}),
                "Draft with evidence",
                report,
            ][turn]
        worker = list(self.turns).index(run_id) - 1
        if worker == 1 and self.fault == "empty":
            return "read_web_page", {"url": f"https://empty.invalid/{turn}"}
        if worker == 1 and self.fault == "bad_citation":
            # A sibling retrieved this URL. It must still fail worker B's validation.
            return [
                ("read_web_page", {"url": URLS[1]}),
                "Draft",
                FINDINGS[0],
                FINDINGS[0],
            ][turn]
        return [
            ("read_scratchpad", {}),
            ("read_web_page", {"url": URLS[worker]}),
            ("append_scratchpad", {"note": FINDINGS[worker]}),
            "Draft findings",
            FINDINGS[worker],
        ][turn]

    def _expected_completion_tokens(self, run_id, attempt_id=None):
        rows = self.rows(InferenceUsageAttempt)
        if attempt_id is not None:
            (row,) = [r for r in rows if r.attempt_id == attempt_id]
        else:
            row = [r for r in rows if r.run_id == run_id][-1]
        (assistant,) = [
            a for a in self.rows(Assistant) if a.id == row.effective_assistant_id
        ]
        if assistant.max_tokens is not None:
            return assistant.max_tokens
        return MODELS[self.model.split("/", 1)[1]].completion_cap

    def provider(self, request):
        scope = current_accounting_scope()
        rid = scope.identity.run_id
        payload = json.loads(request.content)
        assert scope.identity.requested_model == self.model
        assert scope.identity.owner_user_id == OWNER
        if self.model in (ERGO, KIMI, MANAGED_QWEN):
            assert request.headers["authorization"] == "Bearer synthetic-deployment"
            assert payload["model"] == self.model.split("/", 1)[1]
            assert payload["max_completion_tokens"] == self._expected_completion_tokens(
                rid, self.billing[-1][2]
            )
            if self.model == KIMI:
                assert payload["reasoning_effort"] == "low"
            assert payload["stream_options"] == {"include_usage": True}
            assert self.billing[-1][:2] == ("admit", rid)
        else:
            assert request.headers["authorization"] == "Bearer synthetic-byok"
            assert "max_tokens" not in payload
        turn = len(self.turns[rid])
        reply = self.reply(rid, turn)
        if isinstance(reply, tuple):
            assert reply[0] in {t["function"]["name"] for t in payload["tools"]}
        self.turns[rid].append(payload)
        return httpx.Response(
            200, text=provider_sse(reply, f"reason_{len(self.turns)}_{turn}")
        )

    async def wallet(self, action, body):
        attempt = body["attempt_id"]
        (row,) = [
            r for r in self.rows(InferenceUsageAttempt) if r.attempt_id == attempt
        ]
        assert body["core_user_id"] == OWNER == row.owner_user_id
        self.billing.append((action, row.run_id, attempt))
        if action == "admit":
            assert row.transport_status == "streaming"
            assert body["provider_key_id"] is None
            assert body["max_completion_tokens"] == self._expected_completion_tokens(
                row.run_id, attempt
            )
            if self.fault == "admission":
                raise RuntimeError("Admission denied")
            return dict(
                attempt_id=attempt,
                model=self.model,
                reserved_nanos="200",
                price_version={ERGO: "ergo-v1-", KIMI: "kimi-v1-"}.get(
                    self.model, "aggregate-v1-"
                )
                + "a" * 64,
            )
        assert action == "settle" and set(body) == {"core_user_id", "attempt_id"}
        assert row.transport_status == "completed" and row.usage_is_final is True
        assert row.total_tokens == 130 and row.reasoning_output_tokens == 12
        if self.fault == "settlement":
            raise RuntimeError("Settlement not acknowledged")
        return dict(attempt_id=attempt, charged_nanos="100")

    async def start(self, *, assistant=None, **changes):
        svc = native.NativeExecutionService()
        self.original = await svc.create_assistant(
            user_id=OWNER,
            name="Requested",
            model=self.model,
            **({"deep_research": True} if assistant is None else assistant),
        )
        self.thread = await svc.create_thread(OWNER)
        message = await svc.create_message(
            self.thread.id, self.original.id, "Compare A and B"
        )
        self.root = await svc.create_run(
            self.original.id, self.thread.id, OWNER, model=self.model
        )
        payload = dict(
            model=self.model,
            assistant_id=self.original.id,
            thread_id=self.thread.id,
            message_id=message.id,
            run_id=self.root.id,
            stream=True,
        )
        if self.model == QWEN:
            payload["provider_key_id"] = "registered"
        payload.update(changes)
        if self.fault == "cancel":
            response = await router.completions(
                router.StatefulCompletionRequest(**payload),
                self.redis,
                "synthetic-core",
            )
            async for line in response.body_iterator:
                if "Worker active" in line:
                    await response.body_iterator.aclose()
                    return
            pytest.fail("Never reached durable child linkage")
        async with httpx.AsyncClient(
            base_url=CORE, headers={"X-API-Key": "synthetic-core"}
        ) as client:
            response = await client.post("/v1/completions", json=payload)
        self.frames = [
            json.loads(line[5:])
            for line in response.text.splitlines()
            if line.startswith("data:") and line[5:].strip() != "[DONE]"
        ]
        return response


@pytest.fixture
def case(monkeypatch, sessions):
    scenario = Scenario(sessions)
    redis = MemoryRedis()
    monkeypatch.setattr(inference_arbiter, "SyncRedis", MemoryRedis)
    monkeypatch.setattr(message_cache, "SyncRedis", MemoryRedis)
    monkeypatch.setattr(
        message_cache,
        "get_sync_message_cache",
        lambda: message_cache.MessageCache(redis),
    )
    monkeypatch.setattr(native, "get_redis_sync", lambda: redis)
    monkeypatch.setattr(native, "UniversalWebReader", Mock())
    monkeypatch.setattr(assistants_service, "Entity", Mock())
    monkeypatch.setattr(
        assistants_service, "get_sync_invalidator", lambda: AssistantCache(redis)
    )
    monkeypatch.setattr(
        scratchpad_service,
        "ScratchpadResourceService",
        lambda: ScratchpadResourceService(session_factory=sessions),
    )
    monkeypatch.setattr(
        consumer_tool_handlers_mixin.McpRegistrationService,
        "build_runtime_executors",
        lambda *a, **kw: [],
    )
    monkeypatch.setattr(
        streaming_mixin.StreamingMixin,
        "start_cancellation_monitor",
        lambda self, rid: asyncio.Event(),
    )
    monkeypatch.setattr(
        native.NativeExecutionService, "get_web_favicon", AsyncMock(return_value=None)
    )

    async def read_url(self, url, **kwargs):
        if url not in URLS:
            return "❌ Source unavailable"
        return "Source text " + FINDINGS[URLS.index(url)]

    monkeypatch.setattr(native.NativeExecutionService, "read_url", read_url)
    monkeypatch.setenv("ASSISTANTS_BASE_URL", CORE)
    monkeypatch.setenv("TOGETHER_BASE_URL", "https://together.invalid/v1")
    monkeypatch.setenv("MANAGED_BILLING_ROUTING_ENABLED", "true")
    monkeypatch.setenv("INFERENCE_USAGE_PERSISTENCE", "1")
    monkeypatch.setattr(unified_async_client, "_ACTIVE_CLIENTS", {})
    monkeypatch.setattr(
        BedrockRuntimeConfig,
        "load",
        lambda: BedrockRuntimeConfig(
            "https://bedrock-runtime.eu-west-2.amazonaws.com/openai/v1",
            "synthetic-deployment",
        ),
    )
    monkeypatch.setattr(
        ManagedBillingBridge,
        "load",
        lambda: ManagedBillingBridge("http://wallet.invalid", "test"),
    )
    monkeypatch.setattr(ManagedBillingBridge, "_post", scenario.wallet)

    def sdk(api_key, base_url):
        assert api_key == "synthetic-core" and base_url == CORE
        return SimpleNamespace(
            base_url=CORE, synchronous_inference_stream=SynchronousInferenceStream(None)
        )

    async def authenticate(api_key_header, db):
        assert api_key_header == "synthetic-core"
        return SimpleNamespace(
            user_id="other" if scenario.fault == "tenant" else OWNER, is_protected=False
        )

    async def resolve_key(provider_key_id, user_id, provider):
        assert (provider_key_id, user_id, provider) == (
            "registered",
            OWNER,
            "together-ai",
        )
        return "synthetic-byok"

    monkeypatch.setattr(client_factory_mixin, "Entity", sdk)
    monkeypatch.setattr(router, "get_api_key", authenticate)
    monkeypatch.setattr(
        native.NativeExecutionService,
        "resolve_provider_key_for_inference",
        staticmethod(resolve_key),
    )
    app = FastAPI()
    app.include_router(router.router, prefix="/v1")
    app.dependency_overrides[router.get_redis] = lambda: redis
    real_client = httpx.AsyncClient

    async def record(request):
        assert request.url.path == "/v1/completions"
        scenario.requests.append(json.loads(await request.aread()))

    def offline_client(**kwargs):
        if kwargs.get("base_url") == CORE:
            kwargs.update(
                transport=httpx.ASGITransport(app=app),
                event_hooks={"request": [record]},
            )
        else:
            kwargs["transport"] = httpx.MockTransport(scenario.provider)
        return real_client(**kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", offline_client)
    # Elide the orchestrator's inter-turn pacing, keeping deadlines and I/O intact.
    real_sleep = asyncio.sleep

    async def sleep(seconds, *args, **kwargs):
        return await real_sleep(0 if seconds == 0.5 else seconds, *args, **kwargs)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    # Windows asyncio implements its wakeup socket pair over loopback.
    connect = socket.socket.connect

    def offline_connect(sock, address):
        if (
            sys.platform == "win32"
            and isinstance(address, tuple)
            and address[0] in ("127.0.0.1", "::1")
        ):
            return connect(sock, address)
        pytest.fail("Network disabled")

    monkeypatch.setattr(socket.socket, "connect", offline_connect)
    scenario.redis = redis
    return scenario


@pytest.mark.parametrize(
    "switch, explicit",
    [(None, False), ("true", True), ("false", False)],
    ids=["unset", "true", "false"],
)
def test_playground_kimi_tool_rounds(case, monkeypatch, caplog, switch, explicit):
    """Ordinary stateful chat, including the real router, worker, ledger and POST."""
    start = datetime(2026, 12, 31, 23, 59, 58, tzinfo=timezone.utc)
    now = start

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    def reply(run_id, turn):
        nonlocal now
        now += timedelta(seconds=5)
        return ("read_web_page", {"url": URLS[turn % 2]}) if turn < 3 else "Done"

    monkeypatch.setattr(context_mixin, "datetime", Clock)
    monkeypatch.setattr(
        orchestrator_core, "time", SimpleNamespace(time=lambda: now.timestamp())
    )
    monkeypatch.setattr(case, "reply", reply)
    if switch is None:
        monkeypatch.delenv("BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE", raising=False)
    else:
        monkeypatch.setenv("BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE", switch)
    instructions = "Preserve this literal.\n\nToday's date and time: caller text"
    assistant = dict(web_access=True, max_turns=6, instructions=instructions)
    response = asyncio.run(case.start(assistant=assistant))
    assert response.status_code == 200
    bodies = case.turns[case.root.id]
    assert len(bodies) == 4
    assert now.date() > start.date()
    assert "caller text" not in caplog.text
    assert "synthetic-deployment" not in caplog.text
    assert case.rows(Run)[0].started_at == int(start.timestamp())
    stamp = (
        "Run started at: 2026-12-31 23:59:58 UTC"
        if explicit
        else "Today's date and time: 2026-12-31, between 23:00 and 24:00 UTC"
    )
    first = bodies[0]["messages"]
    assert [msg["role"] for msg in first] == ["system", "user"]
    content = first[0]["content"]
    if explicit:
        stable, runtime = content
        assert stable["prompt_cache_breakpoint"] == {"mode": "explicit"}
        assert instructions in stable["text"] and stamp not in stable["text"]
        assert runtime == {"type": "text", "text": stamp}
    else:
        assert instructions in content and content.endswith(stamp)
    for index, body in enumerate(bodies):
        assert body["tools"] == bodies[0]["tools"]
        assert body.get("prompt_cache_options") == (
            {"mode": "explicit", "ttl": "30m"} if explicit else None
        )
        if index:
            previous = bodies[index - 1]["messages"]
            assert body["messages"][: len(previous)] == previous
            call, result = body["messages"][len(previous) :]
            assert (call["role"], result["role"]) == ("assistant", "tool")
            assert (
                call["tool_calls"][0]["id"]
                == result["tool_call_id"]
                == f"call_reason_1_{index - 1}"
            )
    attempts = case.rows(InferenceUsageAttempt)
    assert len(attempts) == 4
    assert all(row.usage_is_final for row in attempts)
    assert [event[0] for event in case.billing] == ["admit", "settle"] * 4
    assert {attempt for _, _, attempt in case.billing} == {
        row.attempt_id for row in attempts
    }


def test_kimi_new_runs_and_hydrated_parallel_history(case, monkeypatch):
    buf = BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format="PNG")
    uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    calls = [
        {
            "type": "function",
            "id": f"call_{i}",
            "function": {
                "name": "read_web_page",
                "arguments": json.dumps({"url": url}),
            },
        }
        for i, url in enumerate(URLS)
    ]
    exchange = [
        {"role": "assistant", "content": "", "tool_calls": calls},
        {"role": "tool", "tool_call_id": "call_0", "content": "first"},
        {"role": "tool", "tool_call_id": "call_1", "content": "second"},
    ]
    text = {"type": "text", "text": "Check both"}
    hydrated = AsyncMock(
        return_value=[
            {"role": "user", "content": [text, {"type": "image", "image": uri}]},
            *exchange,
        ]
    )
    monkeypatch.setattr(
        native.NativeExecutionService, "get_formatted_messages", hydrated
    )
    monkeypatch.setattr(case, "reply", lambda rid, turn: "Done")
    monkeypatch.setenv("BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE", "true")
    now = datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(
        orchestrator_core, "time", SimpleNamespace(time=lambda: now.timestamp())
    )
    for instructions, tools in (
        ("Check sources", []),
        (
            "Review links",
            [
                {
                    "type": "function",
                    "function": {
                        "name": "review",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ],
        ),
    ):
        response = asyncio.run(
            case.start(
                assistant=dict(web_access=True, instructions=instructions, tools=tools)
            )
        )
        assert response.status_code == 200
        hydrated.assert_awaited_with(
            case.thread.id, strict_images=True, expected_owner_id=OWNER
        )
        (body,) = case.turns[case.root.id]
        system, user, *history = body["messages"]
        stable, started = system["content"]
        assert instructions in stable["text"]
        assert started["text"] == f"Run started at: {now:%Y-%m-%d %H:%M:%S} UTC"
        assert user == {
            "role": "user",
            "content": [text, {"type": "image_url", "image_url": {"url": uri}}],
        }
        assert history == exchange
        assert ("review" in {t["function"]["name"] for t in body["tools"]}) == bool(
            tools
        )
        now += timedelta(seconds=5)
    assert len(case.turns) == 2
    assert len({r.assistant_id for r in case.rows(Run)}) == 2


def test_kimi_missing_start_labels_creation_time(case, monkeypatch):
    retrieve = native.NativeExecutionService.retrieve_run

    async def without_start(self, run_id):
        run = await retrieve(self, run_id)
        return run.model_copy(update={"started_at": None})

    monkeypatch.setattr(native.NativeExecutionService, "retrieve_run", without_start)
    monkeypatch.setattr(case, "reply", lambda rid, turn: "Done")
    monkeypatch.setenv("BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE", "true")
    response = asyncio.run(case.start(assistant={}))
    assert response.status_code == 200
    (body,) = case.turns[case.root.id]
    created = datetime.fromtimestamp(case.rows(Run)[0].created_at, timezone.utc)
    assert body["messages"][0]["content"][-1]["text"] == (
        f"Run created at: {created:%Y-%m-%d %H:%M:%S} UTC"
    )


def test_kimi_coding_context(case, monkeypatch):
    monkeypatch.setattr(harness_session, "SessionLocal", case.sessions)
    monkeypatch.setattr(case, "reply", lambda rid, turn: "Done")
    monkeypatch.setenv("BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE", "true")
    response = asyncio.run(
        case.start(
            assistant={
                "agent_mode": True,
                "tools": [{"type": "coding", "mode": "plan"}],
            }
        )
    )
    assert response.status_code == 200
    (body,) = case.turns[case.root.id]
    system, user = body["messages"]
    stable, started = system["content"]
    assert started["text"].startswith("Run started at:")
    assert "Today's date and time:" not in stable["text"]
    assert user["role"] == "user"
    assert coding_tool.CODING_TOOL_NAMES <= {
        t["function"]["name"] for t in body["tools"]
    }


def test_ergo_appends_successful_native_tool_results(case, monkeypatch):
    """Hold the clock fixed to isolate what tool dispatch and replay add to the POST."""
    case.model = ERGO
    start = datetime(2026, 12, 31, 23, 59, 58, tzinfo=timezone.utc)

    def reply(run_id, turn):
        return ("read_web_page", {"url": URLS[turn]}) if turn < 2 else "Done"

    monkeypatch.setattr(
        orchestrator_core, "time", SimpleNamespace(time=start.timestamp)
    )
    monkeypatch.setattr(case, "reply", reply)
    monkeypatch.setenv("BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE", "true")
    assistant = dict(
        web_access=True, tools=[{"type": "web_search"}], max_tokens=2048, max_turns=6
    )
    response = asyncio.run(case.start(assistant=assistant))
    assert response.status_code == 200
    bodies = case.turns[case.root.id]
    assert len(bodies) == 3
    system, user = bodies[0]["messages"]
    assert (system["role"], user["role"]) == ("system", "user")
    assert "Today's date and time: 2026-12-31" in system["content"]
    for body in bodies:
        assert body["reasoning_effort"] == "medium"
        assert "prompt_cache_options" not in body
        assert "prompt_cache_breakpoint" not in json.dumps(body)

    for turn, (before, after) in enumerate(zip(bodies, bodies[1:])):
        # Preserve key order too, including the JSON arguments of earlier calls.
        assert json.dumps(after["tools"]) == json.dumps(before["tools"])
        *prefix, call, result = after["messages"]
        assert json.dumps(prefix) == json.dumps(before["messages"])
        assert (call["role"], result["role"]) == ("assistant", "tool")
        (tool,) = call["tool_calls"]
        assert tool["id"] == result["tool_call_id"] == f"call_reason_1_{turn}"
        assert tool["function"]["name"] == "read_web_page"
        assert json.loads(tool["function"]["arguments"]) == {"url": URLS[turn]}
        assert FINDINGS[turn] in result["content"]

    attempts = case.rows(InferenceUsageAttempt)
    assert len(attempts) == 3
    assert all(
        row.owner_user_id == OWNER
        and row.usage_is_final
        and (row.cached_input_tokens, row.cache_write_input_tokens) == (20, 10)
        for row in attempts
    )
    assert [action for action, _, _ in case.billing] == ["admit", "settle"] * 3
    assert {aid for action, _, aid in case.billing if action == "settle"} == {
        row.attempt_id for row in attempts
    }


def test_ergo_tells_its_model_the_time_at_which_the_run_began(case, monkeypatch):
    """One clock per Run (INV-RUN-08). A worker with a clock of its own would change the system
    message between two turns of a Run when the hour turns, and the host's prompt cache would
    then serve nothing that follows it."""
    case.model = ERGO
    begun = datetime(2020, 1, 1, 10, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(
        orchestrator_core, "time", SimpleNamespace(time=begun.timestamp)
    )
    monkeypatch.setattr(case, "reply", lambda run_id, turn: "Done")
    response = asyncio.run(case.start(assistant=dict(max_tokens=2048)))
    assert response.status_code == 200
    (body,) = case.turns[case.root.id]
    told = "Today's date and time: 2020-01-01, between 10:00 and 11:00 UTC"
    assert told in body["messages"][0]["content"]


@pytest.mark.parametrize("model", [ERGO, KIMI], ids=["ergo", "kimi"])
@pytest.mark.parametrize(
    "sent, told, not_told",
    [
        ("", "ASSISTANT-RULE", "RUN-RULE"),
        (" \n", "ASSISTANT-RULE", "RUN-RULE"),
        (None, "ASSISTANT-RULE", "RUN-RULE"),
        ("RUN-RULE", "RUN-RULE", "ASSISTANT-RULE"),
    ],
    ids=["empty", "blank", "omitted", "given"],
)
def test_a_runs_instructions_replace_its_assistants_only_when_given(
    case, monkeypatch, model, sent, told, not_told
):
    """A client with no instructions for a Run may send "", as the released SDKs do."""
    original = runs_service.RunService.create_run

    def create(self, run_data, **kwargs):
        run_data.instructions = sent
        return original(self, run_data, **kwargs)

    monkeypatch.setattr(runs_service.RunService, "create_run", create)
    monkeypatch.setattr(case, "reply", lambda run_id, turn: "Done")
    case.model = model
    assistant = dict(instructions="ASSISTANT-RULE", max_tokens=2048)
    assert asyncio.run(case.start(assistant=assistant)).status_code == 200
    system = str(case.turns[case.root.id][0]["messages"][0]["content"])
    assert told in system and not_told not in system


@pytest.mark.parametrize("model", [MANAGED_QWEN, QWEN])
def test_other_routes_keep_wall_clock(case, monkeypatch, model):
    case.model = model
    monkeypatch.setattr(case, "reply", lambda rid, turn: "Done")
    monkeypatch.setenv("BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE", "true")
    response = asyncio.run(
        case.start(
            assistant={
                "web_access": True,
                "max_tokens": None,
            }
        )
    )
    assert response.status_code == 200
    (body,) = case.turns[case.root.id]
    assert "prompt_cache_options" not in body
    content = body["messages"][0]["content"]
    assert "Today's date and time:" in content and "Run started at:" not in content


@pytest.mark.parametrize("model", [KIMI, QWEN], ids=["kimi", "qwen"])
def test_two_worker_research(case, model):
    case.model = model
    response = asyncio.run(case.start())
    assert response.status_code == 200
    assert response.text.rstrip().endswith("data: [DONE]")
    assert [
        frame["content"] for frame in case.frames if frame.get("type") == "content"
    ] == [REPORT]
    assert len(case.requests) == 3
    root, first, second = case.turns
    assert root == case.root.id
    assert [r["run_id"] for r in case.requests] == [root, first, second]
    assert len({r["thread_id"] for r in case.requests}) == 3
    for request in case.requests:
        assert request["model"] == model
        assert "api_key" not in request
        if model == KIMI:
            assert "provider_key_id" not in request
        else:
            assert request["provider_key_id"] == "registered"
    assert [len(v) for v in case.turns.values()] == [6, 5, 5]
    assert case.frames[-1] == {"type": "status", "run_id": root, "status": "complete"}
    delegated = [
        f["chunk"] for f in case.frames if f.get("stream_type") == "delegation"
    ]
    assert all(c["run_id"] == root for c in delegated)
    reasoning = [c for c in delegated if c["type"] == "reasoning"]
    assert [c["origin_run_id"] for c in reasoning] == [first] * 5 + [second] * 5
    assert [c["content"] for c in reasoning] == [
        f"reason_{worker}_{turn}" for worker in (2, 3) for turn in range(5)
    ]
    assert [c["content"] for c in delegated if c["type"] == "content"] == FINDINGS
    assert (
        len(
            [
                f
                for f in case.frames
                if f.get("type") == "reasoning" and f["run_id"] == root
            ]
        )
        == 6
    )
    runs = {r.id: r for r in case.rows(Run)}
    epochs = {e.run_id: e for e in case.rows(RunExecutionEpoch)}
    actors = {a.epoch_id: a for a in case.rows(ExecutionActor)}
    assert set(runs) == set(epochs) == set(case.turns)
    assert len(actors) == 3
    assert [a.id for a in case.rows(Assistant)] == [case.original.id]
    for rid, r in runs.items():
        assert r.user_id == OWNER and r.status == "completed" and r.completed_at
        assert r.model == model and r.current_turn == len(case.turns[rid])
        assert epochs[rid].root_run_id == root and epochs[rid].owner_user_id == OWNER
        actor = actors[epochs[rid].id]
        assert actor.state == "retired"
        if rid == root:
            assert r.assistant_id == case.original.id != actor.assistant_id_snapshot
            assert actor.execution_role == "research_supervisor"
        else:
            assert r.assistant_id == actor.assistant_id_snapshot
            assert actor.execution_role == "research_worker"
            assert r.meta_data["scratch_pad_thread"] == case.thread.id
            assert r.meta_data["root_run_id"] == r.meta_data["parent_run_id"] == root
        assert "synthetic-" not in json.dumps(r.meta_data)
        history = [
            m for m in case.rows(Message) if m.run_id == rid and m.role == "assistant"
        ]
        assert all(
            m.assistant_id == r.assistant_id and m.thread_id == r.thread_id
            for m in history
        )
        final = REPORT if rid == root else FINDINGS[[first, second].index(rid)]
        assert [m.content for m in history if not m.content.startswith("[")] == [final]
        assert not case.turns[rid][-1].get("tools")
        if model == KIMI:
            synthesis = case.turns[rid][-1]
            assert "prompt_cache_options" not in synthesis
            assert "Research is closed" in synthesis["messages"][0]["content"]
            assert "Run started at:" not in synthesis["messages"][0]["content"]
    actions = {a.id: a for a in case.rows(Action)}
    assert len(actions) == 10 and all(a.status == "completed" for a in actions.values())
    edges = {e.child_epoch_id: e for e in case.rows(RunDelegation)}
    assert len(edges) == 2
    for i, child in enumerate((first, second)):
        edge = edges[epochs[child].id]
        assert edge.parent_epoch_id == epochs[root].id
        assert edge.initiating_actor_id == actors[epochs[root].id].id
        assert edge.parent_action_id == runs[child].meta_data["parent_action_id"]
        assert actions[edge.parent_action_id].run_id == root
        assert PLAN in json.dumps(case.turns[child][1]["messages"])
        assert FINDINGS[i] in json.dumps(case.turns[root][-1]["messages"])
        assert URLS[i] in json.dumps(case.turns[child][2]["messages"])
    (pad,) = case.rows(Scratchpad)
    assert pad.owner_id == OWNER and pad.thread_id == case.thread.id
    service = native.NativeExecutionService().scratchpad_svc
    assert asyncio.run(service.get_content(pad.id, user_id=OWNER)).content == PLAN
    entries = asyncio.run(service.list_entries(pad.id, user_id=OWNER))
    assert [e.content for e in entries.data] == FINDINGS
    with pytest.raises(HTTPException) as exc:
        asyncio.run(service.get_formatted_view(pad.id, user_id="other"))
    assert exc.value.status_code == 404
    retrievals = [
        e for e in case.rows(ExecutionEvent) if e.event_type == "research_retrieval"
    ]
    assert len(retrievals) == 2
    assert {
        (e.epoch_id, e.details["checkpoint_id"], e.evidence_sha256) for e in retrievals
    } == {
        (epochs[root].id, rid, hashlib.sha256(url.encode()).hexdigest())
        for rid, url in zip((first, second), URLS)
    }
    usage = case.rows(InferenceUsageAttempt)
    assert len(usage) == len({r.attempt_id for r in usage}) == 16
    assert len({r.logical_request_id for r in usage}) == 3
    for row in usage:
        run = runs[row.run_id]
        epoch = epochs[run.id]
        actor = actors[epoch.id]
        assert row.owner_user_id == OWNER and row.root_run_id == root
        assert row.thread_id == run.thread_id and row.requested_model == model
        assert row.execution_actor_id == actor.id and row.execution_epoch_id == epoch.id
        assert row.requested_assistant_id == run.assistant_id
        assert row.effective_assistant_id == actor.assistant_id_snapshot
        assert row.transport_status == "completed" and row.total_tokens == 130
        if model == KIMI:
            assert row.provider_key_id is None and row.provider == "bedrock"
            assert row.usage_is_final and row.cached_input_tokens == 20
            assert (
                row.cache_write_input_tokens == 10 and row.reasoning_output_tokens == 12
            )
            assert [
                event
                for event, rid, attempt in case.billing
                if rid == run.id and attempt == row.attempt_id
            ] == ["admit", "settle"]
        else:
            assert row.provider_key_id == "registered" and not case.billing
    assert all(
        e.state == e.terminal_status == "completed" and e.ended_at
        for e in epochs.values()
    )
    assert all(a.model_snapshot == model for a in actors.values())
    for child in (first, second):
        names = {t["function"]["name"] for t in case.turns[child][0]["tools"]}
        assert "update_scratchpad" not in names


@pytest.mark.parametrize("fault", ["empty", "bad_citation"])
def test_failed_worker_does_not_taint_sibling(case, fault):
    case.fault = fault
    asyncio.run(case.start())
    root, first, second = case.turns
    statuses = {r.id: r.status for r in case.rows(Run)}
    assert statuses == {root: "completed", first: "completed", second: "failed"}
    expected = FINDINGS[0] if fault == "empty" else REPORT
    assert [c["content"] for c in case.frames if c.get("type") == "content"] == [
        expected
    ]
    assert not any(
        m.run_id == second and m.content in FINDINGS for m in case.rows(Message)
    )
    if fault == "empty":
        assert len(case.turns[second]) == 3
        assert all(p.get("tools") for p in case.turns[second])
        assert len(case.turns[root]) == 6
    else:
        assert len(case.turns[second]) == 4
        # The worker's invalid synthesis is rejected, but its successfully
        # retrieved evidence remains available to the supervisor.
        assert len(case.turns[root]) == 6
    assert all(a.state == "retired" for a in case.rows(ExecutionActor))
    assert all(e.state == statuses[e.run_id] for e in case.rows(RunExecutionEpoch))


def test_a_settlement_that_fails_does_not_stop_a_run(case):
    """The reply is whole and its usage is on record: the Run goes on with it (016, D134)."""
    case.fault = "settlement"
    asyncio.run(case.start())
    runs = case.rows(Run)
    assert runs and all(r.status == "completed" for r in runs)
    assert any(m.role == "assistant" for m in case.rows(Message))
    billed = [event for event, *_ in case.billing]
    assert billed.count("settle") == billed.count("admit") > 0
    assert set(billed) == {"admit", "settle"}


@pytest.mark.parametrize("fault", ["admission", "claim"])
def test_accounting_failure_cannot_complete(case, monkeypatch, fault):
    from src.api.entities_api.services.inference_usage_service import (
        InferenceUsageService,
    )

    case.fault = fault
    if fault == "claim":
        monkeypatch.setattr(
            InferenceUsageService, "claim_attempt", lambda *a, **k: False
        )
    asyncio.run(case.start())
    (run,) = case.rows(Run)
    assert run.status == "failed"
    assert not any(m.role == "assistant" for m in case.rows(Message))
    assert not any(f.get("status") == "complete" for f in case.frames)
    assert any(f.get("type") == "error" for f in case.frames)
    assert not case.turns
    if fault == "claim":
        assert not case.billing and not case.rows(InferenceUsageAttempt)
    else:
        assert [b[0] for b in case.billing] == ["admit"]


@pytest.mark.parametrize("model", [KIMI, ERGO])
@pytest.mark.parametrize(
    "fault,changes,status",
    [
        ("tenant", {}, 404),
        (None, {"thread_id": "wrong"}, 403),
        (None, {"assistant_id": "wrong"}, 403),
        (None, {"api_key": "byok"}, 422),
        (None, {"provider_key_id": "registered"}, 422),
    ],
)
def test_reject_before_admission(case, model, fault, changes, status):
    case.model = model
    case.fault = fault
    response = asyncio.run(case.start(**changes))
    assert response.status_code == status
    assert not case.billing and not case.turns and not case.rows(ExecutionActor)
    assert not case.rows(InferenceUsageAttempt)


def test_close_during_delegation_cancels_both_runs(case):
    case.fault = "cancel"
    asyncio.run(case.start())
    runs = case.rows(Run)
    assert len(runs) == 2 and all(r.status == "cancelled" for r in runs)
    assert len(case.turns[case.root.id]) == 2 and len(case.turns) == 1
    assert all(a.state == "retired" for a in case.rows(ExecutionActor))
    assert all(e.state == "cancelled" for e in case.rows(RunExecutionEpoch))
    assert [a.id for a in case.rows(Assistant)] == [case.original.id]
