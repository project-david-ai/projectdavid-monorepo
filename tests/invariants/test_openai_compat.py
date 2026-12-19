"""Proofs of the OpenAI-compatible route (spec 016, phase 1, and its Responses API, T048):
INV-IAM-10, INV-INF-08 to INV-INF-15 and INV-TRN-03.

The real application answers through the real key check, the real managed transport, the real
durable usage ledger (SQLite) and the real resolver. Only the edges are doubles: the provider's
HTTP endpoint (scripted server-sent events), the billing service's admit, settle and reject, the
Redis counter of completions in flight, and the deployment's own model servers.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from projectdavid_orm import Base
from projectdavid_orm.projectdavid_orm.inference_usage import InferenceUsageAttempt
from projectdavid_orm.projectdavid_orm.models import (
    Action,
    BaseModel,
    FineTunedModel,
    InferenceDeployment,
    Message,
    Run,
    Thread,
)

from src.api.entities_api.clients import ollama_client
from src.api.entities_api.clients.managed_billing_bridge import ManagedBillingBridge
from src.api.entities_api.clients.unified_async_client import (
    AsyncUnifiedInferenceClient,
)
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.utilities.safe_errors import InsufficientManagedCredit

SERVICE = "src.api.entities_api.services.openai_compat_service"
ROUTER = "src.api.entities_api.routers.openai_compat_router"
MANAGED = "bedrock/qwen.qwen3-coder-next"
PRIVATE = "bedrock/us.amazon.ergo-1.0"
NO_STOP = "bedrock/openai.gpt-oss-120b-1:0"  # public; `stop` is not forwarded to it
DEPLOYED = "http://inference_worker:8000/vllm_dep_open"
CONFIGURED = "http://configured.invalid:8000"
CANARY = "canary-0c4d5e7f"
OK_PROMPT = [{"role": "user", "content": "Say hello."}]


# --------------------------------------------------------------------------- the doubles
class Provider:
    """The provider's chat completions endpoint, answering scripted server-sent events."""

    def __init__(self):
        self.calls: list = []
        self.status = 200
        self.error_body = None
        self.frames = self.reply("Hello", "!")

    @staticmethod
    def reply(*pieces, finish="stop", usage=True, delta_usage=False):
        frames = [
            {
                "id": "resp-1",
                "object": "chat.completion.chunk",
                "choices": [
                    {"index": 0, "delta": {"role": "assistant", "content": ""}}
                ],
            }
        ]
        for piece in pieces:
            frames.append(
                {
                    "id": "resp-1",
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": {"content": piece}}],
                }
            )
        counts = {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
        last = {
            "id": "resp-1",
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
        }
        if delta_usage:
            last["usage"] = counts  # on a delta frame: not the provider's final usage
        frames.append(last)
        if usage:
            frames.append(
                {
                    "id": "resp-1",
                    "object": "chat.completion.chunk",
                    "choices": [],
                    "usage": counts,
                }
            )
        return frames

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(json.loads(request.content))
        if self.status != 200:
            return httpx.Response(self.status, json=self.error_body)
        text = "".join(f"data: {json.dumps(frame)}\n\n" for frame in self.frames)
        return httpx.Response(
            200,
            text=text + "data: [DONE]\n\n",
            headers={"content-type": "text/event-stream"},
        )


class Billing:
    """The billing service: records admit, settle and reject; refuses holds without credit."""

    def __init__(self):
        self.calls: list = []
        self.credit = True
        self.settles = True

    def count(self, action):
        return sum(1 for done, _ in self.calls if done == action)

    async def post(self, action, body):
        self.calls.append((action, body))
        if action == "admit":
            if not self.credit:
                raise InsufficientManagedCredit()
            return {
                "attempt_id": body["attempt_id"],
                "model": body["requested_model"],
                "price_version": "aggregate-v1-" + "0" * 64,
                "reserved_nanos": "1000000",
            }
        if action == "settle":
            # An acknowledgement that charges more than the hold is not an acknowledgement.
            charged = "1000" if self.settles else "99999999999"
            return {"attempt_id": body["attempt_id"], "charged_nanos": charged}
        return {"attempt_id": body["attempt_id"], "state": "released"}


class Counter:
    """Redis as the in-flight limit uses it: one sorted set per owner."""

    def __init__(self):
        self.sets: dict = {}

    def pipeline(self, transaction=True):
        return _Pipeline(self)

    async def zrem(self, key, member):
        self.sets.get(key, {}).pop(member, None)


class _Pipeline:
    def __init__(self, redis):
        self.redis = redis
        self.ops: list = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def zremrangebyscore(self, key, low, high):
        self.ops.append(("trim", key, high))
        return self

    def zadd(self, key, mapping):
        self.ops.append(("add", key, mapping))
        return self

    def zcard(self, key):
        self.ops.append(("card", key, None))
        return self

    def expire(self, key, seconds):
        self.ops.append(("expire", key, seconds))
        return self

    async def execute(self):
        results = []
        for op, key, value in self.ops:
            members = self.redis.sets.setdefault(key, {})
            if op == "trim":
                for member in [m for m, s in members.items() if s <= value]:
                    members.pop(member)
                results.append(0)
            elif op == "add":
                members.update(value)
                results.append(len(value))
            elif op == "card":
                results.append(len(members))
            else:
                results.append(True)
        return results


class LocalServer:
    """The deployment's own model servers, behind the Run path's local workers."""

    def __init__(self):
        self.calls: list = []
        self.frames = [
            {"choices": [{"delta": {"content": "Local "}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": "reply"}, "finish_reason": "stop"}]},
            {"done": True, "done_reason": "stop", "message": {"content": ""}},
        ]

    def worker(self, kind):
        server = self

        class Worker:
            base_url = CONFIGURED

        async def stream(*args, **kwargs):
            server.calls.append({"kind": kind, "args": args, **kwargs})
            for frame in server.frames:
                yield frame

        if kind == "vllm":
            Worker._stream_vllm_raw = staticmethod(stream)
        else:
            Worker._stream_ollama_raw = staticmethod(stream)
        return Worker()


@pytest.fixture
def world(monkeypatch, tmp_path, db, make):
    """The route switched on with the managed path on, every edge a double."""
    token = tmp_path / "bedrock.token"
    token.write_text("bedrock-test-token")
    secret = tmp_path / "bridge.secret"
    secret.write_text("a" * 64)
    for name, value in {
        "OPENAI_COMPAT_ENABLED": "true",
        "BEDROCK_ENABLED": "true",
        "BEDROCK_BASE_URL": "https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1",
        "BEDROCK_API_KEY_FILE": str(token),
        "MANAGED_BILLING_TRANSPORT_ENABLED": "true",
        "MANAGED_BILLING_ROUTING_ENABLED": "true",
        "MANAGED_BILLING_BRIDGE_URL": "https://billing.example.invalid",
        "MANAGED_BILLING_BRIDGE_SECRET_FILE": str(secret),
    }.items():
        monkeypatch.setenv(name, value)
    for name in (
        "OPENAI_COMPAT_SOURCES",
        "MODEL_LIMITS",
        "MANAGED_QWEN_VL_COMMISSIONING_USER_ID",
        "OPENAI_COMPAT_MAX_IN_FLIGHT",
    ):
        monkeypatch.delenv(name, raising=False)

    service = importlib.import_module(SERVICE)
    router = importlib.import_module(ROUTER)
    provider, billing, counter, local = Provider(), Billing(), Counter(), LocalServer()

    def cached_client(api_key, base_url, enable_logging=False):
        client = AsyncUnifiedInferenceClient(
            api_key=api_key, base_url=base_url, enable_chunk_logging=enable_logging
        )
        client.client = httpx.AsyncClient(
            transport=httpx.MockTransport(provider.handler)
        )
        return client

    async def post(self, action, body):
        return await billing.post(action, body)

    def local_worker(model):
        kind = model.split("/", 1)[0]
        return local.worker(kind), model.split("/", 1)[1]

    monkeypatch.setattr(service, "get_cached_client", cached_client)
    monkeypatch.setattr(service, "_local_worker", local_worker)
    monkeypatch.setattr(ManagedBillingBridge, "_post", post)
    monkeypatch.setattr(router, "get_redis_sync", lambda: counter)

    owner = make.user()
    key = ApiKeyService(db).create_key(owner.id)[0]
    return SimpleNamespace(
        db=db,
        make=make,
        owner=owner,
        key=key,
        provider=provider,
        billing=billing,
        counter=counter,
        local=local,
        service=service,
    )


def _client() -> TestClient:
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    return TestClient(app, raise_server_exceptions=False)


def _auth(key):
    return {"Authorization": f"Bearer {key}"}


def _complete(world, body=None, *, key=None, headers=None, **fields):
    payload = {"model": MANAGED, "messages": OK_PROMPT, **fields}
    if body is not None:
        payload = body
    with _client() as client:
        return client.post(
            "/v1/chat/completions",
            json=payload,
            headers=headers if headers is not None else _auth(key or world.key),
        )


def _attempts(world, owner_id=None):
    world.db.expire_all()
    return (
        world.db.query(InferenceUsageAttempt)
        .filter(InferenceUsageAttempt.owner_user_id == (owner_id or world.owner.id))
        .all()
    )


def _spent(world):
    """(claims, admissions, settlements, rejections, provider calls)."""
    claimed = [a for a in _attempts(world) if a.transport_status != "pending"]
    return (
        len(claimed),
        world.billing.count("admit"),
        world.billing.count("settle"),
        world.billing.count("reject"),
        len(world.provider.calls),
    )


def _events(response):
    lines = [line for line in response.text.split("\n\n") if line.strip()]
    return lines


# --------------------------------------------------------------------------- INV-IAM-10
@pytest.mark.invariant("INV-IAM-10")
def test_a_bearer_is_read_only_on_the_new_routes_and_both_headers_must_agree(world):
    other = ApiKeyService(world.db).create_key(world.owner.id)[0]
    thread = world.make.thread(world.owner)
    with _client() as client:
        assert client.get("/v1/models", headers=_auth(world.key)).status_code == 200
        assert (
            client.get("/v1/models", headers={"X-API-Key": world.key}).status_code
            == 200
        )
        same = {**_auth(world.key), "X-API-Key": world.key}
        assert client.get("/v1/models", headers=same).status_code == 200
        differ = {**_auth(world.key), "X-API-Key": other}
        refused = client.get("/v1/models", headers=differ)
        assert refused.status_code == 401
        assert refused.json()["error"]["code"] == "invalid_api_key"
        # A bearer sent to any other route is ignored, as before: the route sees no key.
        elsewhere = client.get(f"/v1/threads/{thread.id}", headers=_auth(world.key))
        assert elsewhere.status_code == 401
        assert (
            client.get(
                f"/v1/threads/{thread.id}", headers={"X-API-Key": world.key}
            ).status_code
            == 200
        )


@pytest.mark.invariant("INV-IAM-10")
def test_every_refused_key_gets_the_same_answer(world):
    db, make = world.db, world.make
    expired_owner, erased_owner = make.user(), make.user()
    expired, expired_row = ApiKeyService(db).create_key(expired_owner.id)
    expired_row.expires_at = datetime.utcnow() - timedelta(days=1)
    db.commit()
    erased = ApiKeyService(db).create_key(erased_owner.id)[0]
    make.receipt(erased_owner)
    revoked, revoked_row = ApiKeyService(db).create_key(world.owner.id)
    revoked_row.is_active = False
    db.commit()
    asks = [
        _auth("ea_unknown-key-0000000000000"),
        _auth(expired),
        _auth(erased),
        _auth(revoked),
        {"Authorization": f"Basic {world.key}"},
        {**_auth(world.key), "X-API-Key": revoked},
        {},
    ]
    with _client() as client:
        answers = set()
        for headers in asks:
            for method, path, body in (
                ("get", "/v1/models", None),
                (
                    "post",
                    "/v1/chat/completions",
                    {"model": MANAGED, "messages": OK_PROMPT},
                ),
                ("post", "/v1/responses", {"model": MANAGED, "input": "Say hello."}),
            ):
                response = client.request(method, path, json=body, headers=headers)
                assert response.status_code == 401, (headers, path)
                answers.add(json.dumps(response.json(), sort_keys=True))
    assert answers == {
        json.dumps(
            {
                "error": {
                    "message": "Invalid or inactive API Key.",
                    "type": "invalid_request_error",
                    "param": None,
                    "code": "invalid_api_key",
                }
            },
            sort_keys=True,
        )
    }
    assert _spent(world) == (0, 0, 0, 0, 0)


@pytest.mark.invariant("INV-IAM-10")
def test_a_read_only_key_lists_models_and_is_refused_completions(world):
    read_only = ApiKeyService(world.db).create_key(world.owner.id, key_prefix="ro_")[0]
    with _client() as client:
        assert client.get("/v1/models", headers=_auth(read_only)).status_code == 200
        response = client.post(
            "/v1/chat/completions",
            json={"model": MANAGED, "messages": OK_PROMPT},
            headers=_auth(read_only),
        )
        responses = client.post(
            "/v1/responses",
            json={"model": MANAGED, "input": "Say hello."},
            headers=_auth(read_only),
        )
    assert response.status_code == responses.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"
    assert responses.json() == response.json()
    assert _spent(world) == (0, 0, 0, 0, 0)


# --------------------------------------------------------------------------- INV-INF-08
@pytest.mark.invariant("INV-INF-08")
def test_the_default_source_lists_only_public_and_commissioned_managed_models(
    world, monkeypatch
):
    from src.api.entities_api.clients.bedrock_models import PUBLIC_MODELS

    with _client() as client:
        listed = client.get("/v1/models", headers=_auth(world.key)).json()
        assert {model["id"] for model in listed["data"]} == set(PUBLIC_MODELS)
        assert PRIVATE not in {model["id"] for model in listed["data"]}
        entry = client.get(f"/v1/models/{MANAGED}", headers=_auth(world.key)).json()
        assert entry["id"] == MANAGED and entry["max_completion_tokens"] == 16384
        assert entry["created"] == listed["data"][0]["created"]
        # A commissioned private model is listed for its owner only.
        stranger = world.make.user()
        stranger_key = ApiKeyService(world.db).create_key(stranger.id)[0]
        monkeypatch.setenv("MANAGED_QWEN_VL_COMMISSIONING_USER_ID", world.owner.id)
        vision = "bedrock/qwen.qwen3-vl-235b-a22b"
        mine = client.get("/v1/models", headers=_auth(world.key)).json()["data"]
        theirs = client.get("/v1/models", headers=_auth(stranger_key)).json()["data"]
    assert vision in {model["id"] for model in mine}
    assert vision not in {model["id"] for model in theirs}


@pytest.mark.invariant("INV-INF-08")
def test_unknown_private_and_unlisted_models_get_the_same_answer(world):
    answers = set()
    with _client() as client:
        for model in (
            PRIVATE,
            "bedrock/no-such-model",
            "together-ai/meta-llama/Llama-3.3-70B-Instruct",
            "hyperbolic/deepseek-ai/DeepSeek-V3",
            "vllm/org/open-model",
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"model": model, "messages": OK_PROMPT},
                headers=_auth(world.key),
            )
            assert response.status_code == 404, model
            answers.add(json.dumps(response.json(), sort_keys=True))
            lookup = client.get(f"/v1/models/{model}", headers=_auth(world.key))
            assert lookup.status_code == 404
            answers.add(json.dumps(lookup.json(), sort_keys=True))
    assert len(answers) == 1
    assert json.loads(answers.pop())["error"]["code"] == "model_not_found"
    assert _spent(world) == (0, 0, 0, 0, 0)
    assert world.local.calls == []


@pytest.mark.invariant("INV-INF-08")
def test_a_provider_credential_in_a_request_is_refused(world):
    for name in ("api_key", "provider_key_id", "aws_secret_access_key"):
        response = _complete(world, **{name: "sk-from-the-caller"})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "unsupported_parameter"
        assert response.json()["error"]["param"] == name
    assert _spent(world) == (0, 0, 0, 0, 0)


# --------------------------------------------------------------------------- INV-INF-09
@pytest.mark.invariant("INV-INF-09")
def test_a_completion_is_one_accounted_attempt_and_its_body_follows_settlement(world):
    response = _complete(world)
    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "chat.completion" and body["model"] == MANAGED
    assert body["choices"][0]["message"] == {"role": "assistant", "content": "Hello!"}
    assert body["choices"][0]["finish_reason"] == "stop"
    assert body["usage"]["total_tokens"] == 10
    assert response.headers["X-Request-Id"]
    assert _spent(world) == (1, 1, 1, 0, 1)
    (attempt,) = _attempts(world)
    assert attempt.transport_status == "completed" and attempt.run_id is None
    assert attempt.requested_model == MANAGED and attempt.total_tokens == 10
    # The billed account is the key's owner, and the provider got the model's own budget.
    assert world.billing.calls[0][1]["core_user_id"] == world.owner.id
    assert world.provider.calls[0]["max_completion_tokens"] == 16384
    assert world.provider.calls[0]["stream_options"] == {"include_usage": True}


@pytest.mark.invariant("INV-INF-09")
def test_a_stream_ends_with_usage_and_done_only_after_settlement(world):
    response = _complete(world, stream=True, stream_options={"include_usage": True})
    assert response.status_code == 200
    frames = _events(response)
    assert frames[-1] == "data: [DONE]"
    chunks = [json.loads(frame[6:]) for frame in frames[:-1]]
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks[:-1])
    assert text == "Hello!"
    assert chunks[-2]["choices"][0]["finish_reason"] == "stop"
    assert chunks[-1]["choices"] == [] and chunks[-1]["usage"]["total_tokens"] == 10
    assert _spent(world) == (1, 1, 1, 0, 1)


@pytest.mark.invariant("INV-INF-09")
def test_insufficient_credit_is_402_and_the_provider_is_never_called(world):
    world.billing.credit = False
    for stream in (False, True):
        response = _complete(world, stream=stream)
        assert response.status_code == 402
        assert response.json()["error"]["code"] == "insufficient_quota"
    claims, admissions, settlements, rejections, provider = _spent(world)
    assert (claims, admissions, settlements, rejections, provider) == (2, 2, 0, 0, 0)


@pytest.mark.invariant("INV-INF-09", "INV-INF-11")
def test_a_request_the_provider_refuses_releases_its_hold(world):
    world.provider.status = 400
    world.provider.error_body = {
        "error": {
            "message": f"provider words {CANARY}",
            "type": "invalid_request_error",
            "code": "invalid_value",
            "param": "messages",
        }
    }
    response = _complete(world)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "provider_rejected"
    assert CANARY not in response.text
    assert _spent(world) == (1, 1, 0, 1, 1)


def _over_long(message):
    """The endpoint's refusal of an over-long input, as measured (spec 016, O22)."""
    return {
        "error": {
            "message": message,
            "type": "invalid_request_error",
            "param": None,
            "code": "validation_error",
        }
    }


@pytest.mark.invariant("INV-INF-09", "INV-INF-11")
def test_an_input_longer_than_the_window_is_named_and_releases_its_hold(world):
    world.provider.status = 400
    world.provider.error_body = _over_long(
        f"This model's maximum context length is 262144 tokens. {CANARY}"
    )
    for stream in (False, True):
        response = _complete(world, stream=stream)
        assert response.status_code == 400
        error = response.json()["error"]
        assert (error["code"], error["param"], error["type"]) == (
            "context_length_exceeded",
            "messages",
            "invalid_request_error",
        )
        assert CANARY not in response.text
    assert _spent(world) == (2, 2, 0, 2, 2)
    # The same refusal without that phrase is not known to mean it: the hold waits for
    # reconciliation and the caller gets 502.
    world.provider.error_body = _over_long(f"provider words {CANARY}")
    response = _complete(world)
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_error"
    assert CANARY not in response.text
    assert _spent(world) == (3, 3, 0, 2, 3)


@pytest.mark.invariant("INV-INF-09", "INV-INF-11")
def test_a_failed_or_unfinished_reply_is_held_and_never_done(world):
    world.provider.status = 500
    world.provider.error_body = {"error": {"message": f"boom {CANARY}"}}
    response = _complete(world)
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_error"
    assert CANARY not in response.text
    assert _spent(world) == (1, 1, 0, 0, 1)

    # No final usage: no settlement, no body and no [DONE], whether the usage is missing or
    # arrives only on a delta frame.
    world.provider.status = 200
    for frames in (
        Provider.reply("Hi", usage=False),
        Provider.reply("Hi", usage=False, delta_usage=True),
    ):
        world.provider.frames = frames
        assert _complete(world).status_code == 502
        streamed = _complete(world, stream=True)
        assert streamed.status_code == 200
        assert "[DONE]" not in streamed.text
        last = json.loads(_events(streamed)[-1][6:])
        assert last["error"]["code"] == "upstream_error"
    assert world.billing.count("settle") == 0
    assert world.billing.count("reject") == 0


@pytest.mark.invariant("INV-INF-09")
def test_nothing_is_done_until_the_settlement_is_acknowledged(world):
    world.billing.settles = False
    response = _complete(world)
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_error"
    streamed = _complete(world, stream=True, stream_options={"include_usage": True})
    assert streamed.status_code == 200
    assert "[DONE]" not in streamed.text
    frames = [json.loads(frame[6:]) for frame in _events(streamed)]
    assert frames[-1]["error"]["code"] == "upstream_error"
    assert not any("usage" in frame for frame in frames)
    assert not any(
        choice.get("finish_reason")
        for frame in frames
        for choice in frame.get("choices", [])
    )
    # The hold stays for reconciliation: settlement was asked for, nothing was released.
    assert _spent(world) == (2, 2, 2, 0, 2)


def _held_reply(world, *, after):
    """The provider sends `after` frames of its reply, then waits until the test lets it go
    on; with `after` equal to the whole reply (its final usage too), [DONE] waits."""
    frames = Provider.reply("Hello", "!")
    gate = asyncio.Event()

    async def body():
        for index, frame in enumerate(frames):
            if index == after:
                await gate.wait()
            yield f"data: {json.dumps(frame)}\n\n".encode()
        if after == len(frames):
            await gate.wait()
        yield b"data: [DONE]\n\n"

    def handler(request):
        world.provider.calls.append(json.loads(request.content))
        return httpx.Response(
            200, content=body(), headers={"content-type": "text/event-stream"}
        )

    world.provider.handler = handler
    return gate


async def _leave_the_route(world, path="/v1/chat/completions", request=None):
    """A streamed completion through the real application whose client goes away after the
    first words: the request is read whole, and then the client disconnects."""
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    if request is None:
        request = {"model": MANAGED, "messages": OK_PROMPT, "stream": True}
    body = json.dumps(request).encode()
    gone = asyncio.Event()
    sent: list = []
    asked = False

    async def receive():
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": body, "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if b"Hello" in message.get("body", b""):
            gone.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"authorization", f"Bearer {world.key}".encode()),
        ],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
    }
    await app(scope, receive, send)
    bodies = [m for m in sent if m["type"] == "http.response.body"]
    return b"".join(m.get("body", b"") for m in bodies)


@pytest.mark.invariant("INV-INF-09", "INV-INF-14")
def test_a_caller_who_leaves_never_cuts_a_managed_call_short(world):
    """The client leaves while the provider still answers, before its final usage or after it:
    the call runs to its end and settles, and keeps the owner's slot until then."""
    from src.api.entities_api.clients.unified_async_client import (
        unfinished_managed_calls,
    )

    slot = f"openai_compat:in_flight:{world.owner.id}"
    full = len(Provider.reply("Hello", "!"))

    async def leave(after):
        gate = _held_reply(world, after=after)
        settled = world.billing.count("settle")
        streamed = await _leave_the_route(world)
        assert b"Hello" in streamed and b"[DONE]" not in streamed
        # The client is gone and the provider has not finished: nothing is settled or
        # released yet, and the call still holds its slot.
        await asyncio.sleep(0.05)
        assert world.billing.count("settle") == settled
        assert len(world.counter.sets[slot]) == 1
        gate.set()
        await unfinished_managed_calls()
        for _ in range(500):
            if not world.counter.sets[slot]:
                break
            await asyncio.sleep(0.01)
        assert world.counter.sets[slot] == {}
        assert world.billing.count("settle") == settled + 1

    # Before the provider's final usage, then after it while [DONE] and the settlement wait.
    asyncio.run(leave(after=2))
    asyncio.run(leave(after=full))
    assert _spent(world) == (2, 2, 2, 0, 2)
    for attempt in _attempts(world):
        assert attempt.transport_status == "completed"
        assert attempt.usage_is_final is True
        assert (attempt.input_tokens, attempt.output_tokens) == (7, 3)


# --------------------------------------------------------------------------- INV-INF-14
def _says_hello(frame):
    return any(
        choice.get("delta", {}).get("content") == "Hello"
        for choice in frame.get("choices", [])
    )


@pytest.mark.invariant("INV-INF-14")
@pytest.mark.parametrize("leaves", ["cancelled", "closed", "turn_ended"])
def test_a_managed_call_whose_reader_leaves_runs_to_its_end_and_settles(world, leaves):
    """A Run stopped while the model answers (its reader is cancelled), a page left (the
    stream is closed) or a turn that ends without reading on (its scope closes the stream):
    the call runs to its end, even after the Run is cancelled, its attempt is finalised with the
    provider's final usage and its hold settles; nothing more reaches the reader."""
    from projectdavid_orm.enums import StatusEnum
    from src.api.entities_api.clients.bedrock_models import MODELS
    from src.api.entities_api.clients.bedrock_runtime_config import (
        BedrockRuntimeConfig,
    )
    from src.api.entities_api.clients.inference_accounting_context import (
        InferenceIdentity,
        inference_accounting_scope,
        inference_accounting_turn,
    )
    from src.api.entities_api.clients.unified_async_client import (
        unfinished_managed_calls,
    )

    thread = world.make.thread(world.owner)
    assistant = world.make.assistant(world.owner, model=MANAGED)
    run = world.make.run(world.owner, thread, assistant, status="in_progress")
    identity = InferenceIdentity(
        owner_user_id=world.owner.id,
        requested_model=MANAGED,
        run_id=run.id,
        thread_id=thread.id,
        requested_assistant_id=assistant.id,
    )
    name = MANAGED.removeprefix("bedrock/")
    config = (
        BedrockRuntimeConfig.load_for_model(name)
        if MODELS[name].runtime_region is not None
        else BedrockRuntimeConfig.load()
    )
    payload = {"messages": OK_PROMPT, "model": name, "max_completion_tokens": 1024}

    async def scenario():
        gate = _held_reply(world, after=2)
        client = world.service.get_cached_client(config.api_key, config.base_url)
        read: list = []
        kept: list = []
        heard = asyncio.Event()

        async def reader():
            # As the Run path reads a model: the Run's scope, then one turn of it.
            async with inference_accounting_scope(identity):
                async with inference_accounting_turn():
                    stream = client.stream_chat_completion(**payload)
                    async for frame in stream:
                        read.append(frame)
                        if _says_hello(frame):
                            heard.set()
                            if leaves != "cancelled":
                                break
                    if leaves == "closed":
                        await stream.aclose()
                    else:
                        kept.append(stream)  # left unread when the turn ends

        task = asyncio.create_task(reader())
        await heard.wait()
        if leaves == "cancelled":
            # The reader now waits for the provider's next words.
            await asyncio.sleep(0.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await task
        # The reader is gone while the provider still answers: the attempt is still open
        # and nothing is settled yet. The Run is cancelled, as a stopped Run is.
        assert [a.transport_status for a in _attempts(world)] == ["streaming"]
        assert world.billing.count("settle") == 0
        run.status = StatusEnum("cancelled")
        world.db.commit()
        gate.set()
        await unfinished_managed_calls()
        # A stream its reader left gives nothing more, even when it is read again.
        for stream in kept:
            assert [frame async for frame in stream] == []
        return read

    read = asyncio.run(scenario())
    assert sum(1 for frame in read if _says_hello(frame)) == 1
    assert not any(frame.get("usage") for frame in read)
    assert _spent(world) == (1, 1, 1, 0, 1)
    (attempt,) = _attempts(world)
    assert attempt.transport_status == "completed"
    assert attempt.usage_is_final is True
    assert (attempt.input_tokens, attempt.output_tokens) == (7, 3)
    assert attempt.run_id == run.id


# --------------------------------------------------------------------------- PI-18
ACTIVE = (409, "Account deletion is pending active request reconciliation.")
UNFINISHED = (409, "Account deletion is pending inference accounting reconciliation.")


def _erased(world, owner_id):
    from projectdavid_orm import User
    from src.api.entities_api.services.erasure_state import erasure_state

    world.db.expire_all()
    return (
        erasure_state(world.db, owner_id),
        world.db.get(User, owner_id) is None,
        len(_attempts(world, owner_id)),
    )


@pytest.mark.invariant("PI-18")
def test_erasure_waits_for_a_managed_call_whose_caller_left_and_keeps_its_evidence(
    world, erase, monkeypatch
):
    """The client leaves the route while the provider still answers, and an administrator
    erases the account. Its request is over, but the call still counts in this process, and
    its unfinished attempt holds the erasure in any other. The call records its end while the
    erasure is pending and settles; only then does a retry delete the account."""
    from src.api.entities_api.clients.unified_async_client import (
        unfinished_managed_calls,
    )
    from src.api.entities_api.services.request_activity import (
        RequestActivityRegistry,
    )

    owner_id = world.owner.id

    async def scenario():
        gate = _held_reply(world, after=2)
        streamed = await _leave_the_route(world)
        assert b"Hello" in streamed and b"[DONE]" not in streamed
        assert erase(owner_id) == ACTIVE
        with monkeypatch.context() as elsewhere:
            # As another process sees it: no activity of this account at all.
            elsewhere.setattr(
                erase.module, "request_activity", RequestActivityRegistry()
            )
            assert erase(owner_id) == UNFINISHED
        assert [a.transport_status for a in _attempts(world)] == ["streaming"]
        assert world.billing.count("settle") == 0
        gate.set()
        await unfinished_managed_calls()

    asyncio.run(scenario())
    # The call recorded its end during the pending erasure, with its usage, and settled.
    (attempt,) = _attempts(world)
    assert attempt.transport_status == "completed" and attempt.usage_is_final is True
    assert (attempt.input_tokens, attempt.output_tokens) == (7, 3)
    assert _spent(world) == (1, 1, 1, 0, 1)
    assert _erased(world, owner_id) == ("pending", False, 1)
    erase.storage._erase_physical_files.assert_not_called()
    assert erase(owner_id) == (204, None)
    assert _erased(world, owner_id) == ("complete", True, 0)


@pytest.mark.invariant("PI-18")
def test_erasure_waits_until_a_finished_managed_call_has_settled(world, erase):
    """A managed call has recorded its end, and its settlement is still being acknowledged:
    the attempt is terminal, yet the account stays active until the call's task is over, so
    its record is not deleted while the settlement reads it."""
    from src.api.entities_api.clients.unified_async_client import (
        unfinished_managed_calls,
    )

    owner_id = world.owner.id
    acknowledge = world.billing.post

    async def scenario():
        gate = asyncio.Event()

        async def slow(action, body):
            if action == "settle":
                await gate.wait()
            return await acknowledge(action, body)

        world.billing.post = slow
        await _leave_the_route(world)
        for _ in range(500):
            if [a.transport_status for a in _attempts(world)] == ["completed"]:
                break
            await asyncio.sleep(0.01)
        assert [a.transport_status for a in _attempts(world)] == ["completed"]
        assert world.billing.count("settle") == 0  # asked, not yet acknowledged
        assert erase(owner_id) == ACTIVE
        gate.set()
        await unfinished_managed_calls()

    asyncio.run(scenario())
    assert _spent(world) == (1, 1, 1, 0, 1)
    assert erase(owner_id) == (204, None)
    assert _erased(world, owner_id) == ("complete", True, 0)


# --------------------------------------------------------------------------- INV-INF-10
@pytest.mark.invariant("INV-INF-10")
def test_the_route_runs_nothing_and_stores_or_logs_no_text(world, caplog):
    world.provider.frames = [
        {
            "id": "resp-1",
            "object": "chat.completion.chunk",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "role": "assistant",
                        "reasoning_content": f"thinking {CANARY}",
                        "content": f"reply {CANARY}",
                    },
                }
            ],
        },
        {
            "id": "resp-1",
            "object": "chat.completion.chunk",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "terminal",
                                    "arguments": json.dumps({"command": CANARY}),
                                },
                            }
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ],
        },
        Provider.reply()[-1],
    ]
    messages = [
        {"role": "system", "content": f"system {CANARY}"},
        {"role": "user", "content": [{"type": "text", "text": f"task {CANARY}"}]},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_0",
                    "type": "function",
                    "function": {"name": "terminal", "arguments": f'"{CANARY}"'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_0", "content": f"output {CANARY}"},
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": "terminal",
                "description": f"runs {CANARY}",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]
    caplog.set_level(logging.DEBUG)
    for stream in (False, True):
        response = _complete(world, messages=messages, tools=tools, stream=stream)
        assert response.status_code == 200
        assert CANARY in response.text  # the caller gets the reply and the call
    body = _complete(world, messages=messages, tools=tools).json()
    (call,) = body["choices"][0]["message"]["tool_calls"]
    assert (
        call["function"]["name"] == "terminal"
    )  # returned to the caller, not executed
    assert body["choices"][0]["finish_reason"] == "tool_calls"
    assert CANARY not in caplog.text
    assert "OPENAI_COMPAT request_id=" in caplog.text
    world.db.expire_all()
    for model in (Thread, Message, Run, Action):
        assert world.db.query(model).count() == 0, model.__name__
    for table in Base.metadata.sorted_tables:
        for row in world.db.execute(table.select()).all():
            assert CANARY not in repr(tuple(row)), table.name


# --------------------------------------------------------------------------- INV-INF-11
REFUSED = [
    ("logprobs", True, "unsupported_parameter"),
    ("top_logprobs", 2, "unsupported_parameter"),
    ("logit_bias", {"50256": -100}, "unsupported_parameter"),
    ("prediction", {"type": "content", "content": "x"}, "unsupported_parameter"),
    ("modalities", ["text", "audio"], "unsupported_parameter"),
    ("audio", {"voice": "alloy"}, "unsupported_parameter"),
    ("web_search_options", {"search_context_size": "low"}, "unsupported_parameter"),
    ("functions", [{"name": "f"}], "unsupported_parameter"),
    ("function_call", "auto", "unsupported_parameter"),
    ("n", 2, "unsupported_parameter"),
    ("response_format", {"type": "json_object"}, "unsupported_parameter"),
    ("frobnicate", 1, "unknown_parameter"),
    ("base_url", "http://169.254.169.254/", "unknown_parameter"),
]


@pytest.mark.invariant("INV-INF-11")
@pytest.mark.parametrize("name,value,code", REFUSED)
def test_a_parameter_the_route_cannot_honour_is_refused_by_name(
    world, name, value, code
):
    response = _complete(world, **{name: value})
    assert response.status_code == 400
    error = response.json()["error"]
    assert (error["code"], error["param"], error["type"]) == (
        code,
        name,
        "invalid_request_error",
    )
    assert _spent(world) == (0, 0, 0, 0, 0)


@pytest.mark.invariant("INV-INF-11")
def test_stop_reaches_only_a_model_that_honours_it(world):
    refusals = [(NO_STOP, value, "unsupported_parameter") for value in (["\n"], "\n")]
    refusals += [
        (MANAGED, value, "invalid_value")
        for value in (5, [""], ["a", 1], ["a", "b", "c", "d", "e"], {"a": "b"})
    ]
    for model, value, code in refusals:
        response = _complete(world, model=model, stop=value)
        assert response.status_code == 400, (model, value)
        error = response.json()["error"]
        assert (error["code"], error["param"]) == (code, "stop")
    assert _spent(world) == (0, 0, 0, 0, 0)
    for value, sent in (
        (["7", "\n\n"], ["7", "\n\n"]),
        ("7", ["7"]),
        (None, None),
        ([], None),
    ):
        response = _complete(world, stop=value)
        assert response.status_code == 200
        assert "X-ProjectDavid-Ignored-Params" not in response.headers
        assert world.provider.calls[-1].get("stop") == sent
    # An unset value is accepted for every model, as before.
    assert _complete(world, model=NO_STOP, stop=[]).status_code == 200
    assert "stop" not in world.provider.calls[-1]


@pytest.mark.invariant("INV-INF-11")
def test_malformed_messages_and_tool_results_are_refused_before_anything_is_spent(
    world,
):
    cases = [
        ([{"role": "function", "content": "x", "name": "f"}], "messages[0].role"),
        ([{"role": "user", "content": "x", "frobnicate": 1}], "messages[0].frobnicate"),
        (
            [{"role": "tool", "tool_call_id": "call_9", "content": "x"}],
            "messages[0].tool_call_id",
        ),
        (
            [
                {"role": "user", "content": "x"},
                {"role": "assistant", "content": "no call"},
                {"role": "tool", "tool_call_id": "call_9", "content": "x"},
            ],
            "messages[2].tool_call_id",
        ),
        (
            [
                {
                    "role": "user",
                    "content": [{"type": "image_url", "image_url": {"url": "x"}}],
                }
            ],
            "messages[0].content",
        ),
        (
            [{"role": "user", "content": [{"type": "input_audio"}]}],
            "messages[0].content[0]",
        ),
    ]
    for messages, param in cases:
        response = _complete(world, messages=messages)
        assert response.status_code == 400, param
        assert response.json()["error"]["param"] == param
    assert _spent(world) == (0, 0, 0, 0, 0)


@pytest.mark.invariant("INV-INF-11")
def test_every_parameter_accepted_and_not_applied_is_named_in_a_header(world):
    response = _complete(
        world,
        messages=[{"role": "user", "content": "Say hello.", "name": "dev"}],
        temperature=0.2,
        top_p=0.5,
        seed=7,
        user="someone",
        metadata={"k": "v"},
        parallel_tool_calls=True,
        logprobs=False,
        stop=None,
    )
    assert response.status_code == 200
    assert response.headers["X-ProjectDavid-Ignored-Params"] == (
        "metadata,name,parallel_tool_calls,seed,temperature,top_p,user"
    )
    sent = world.provider.calls[0]
    assert "temperature" not in sent and "seed" not in sent and "user" not in sent


@pytest.mark.invariant("INV-INF-11")
def test_the_prompt_cache_and_safety_hints_that_clients_send_are_accepted(world):
    # GAP-52 (closed): OpenHands sends its conversation id as `prompt_cache_key` with every
    # request to an `openai/` model, so the route refused every request of the client that
    # spec 016 names (research O23). The hints that replace `user` in OpenAI's API are
    # accepted, not applied and named, as `user` is.
    response = _complete(
        world,
        prompt_cache_key="conv-1",
        prompt_cache_retention="24h",
        safety_identifier="user-hash",
        max_completion_tokens=16384,
        stream=True,
        stream_options={"include_usage": True},
    )
    assert response.status_code == 200
    assert response.headers["X-ProjectDavid-Ignored-Params"] == (
        "prompt_cache_key,prompt_cache_retention,safety_identifier"
    )
    sent = world.provider.calls[0]
    assert not {
        "prompt_cache_key",
        "prompt_cache_retention",
        "safety_identifier",
    } & set(sent)


# --------------------------------------------------------------------------- INV-INF-12
@pytest.mark.invariant("INV-INF-12")
def test_every_limit_is_checked_before_the_attempt_is_claimed(world, monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_MAX_BODY_BYTES", "2048")
    big = _complete(world, messages=[{"role": "user", "content": "x" * 4096}])
    assert big.status_code == 413
    assert big.json()["error"]["code"] == "request_too_large"
    monkeypatch.setenv("OPENAI_COMPAT_MAX_MESSAGES", "2")
    many = _complete(world, messages=OK_PROMPT * 3)
    assert (many.status_code, many.json()["error"]["param"]) == (400, "messages")
    monkeypatch.setenv("OPENAI_COMPAT_MAX_TOOLS", "1")
    tool = {"type": "function", "function": {"name": "f", "parameters": {}}}
    other = {"type": "function", "function": {"name": "g", "parameters": {}}}
    tools = _complete(world, tools=[tool, other])
    assert (tools.status_code, tools.json()["error"]["param"]) == (400, "tools")
    over = _complete(world, max_completion_tokens=16385)
    assert (over.status_code, over.json()["error"]["param"]) == (
        400,
        "max_completion_tokens",
    )
    disagree = _complete(world, max_completion_tokens=100, max_tokens=200)
    assert disagree.status_code == 400
    assert _spent(world) == (0, 0, 0, 0, 0)


@pytest.mark.invariant("INV-INF-12")
def test_the_owners_completions_in_flight_are_limited_and_given_back(
    world, monkeypatch
):
    monkeypatch.setenv("OPENAI_COMPAT_MAX_IN_FLIGHT", "1")
    key = f"openai_compat:in_flight:{world.owner.id}"
    world.counter.sets[key] = {"held-by-another-request": time.time()}
    response = _complete(world)
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limit_exceeded"
    assert response.headers["Retry-After"]
    assert _spent(world) == (0, 0, 0, 0, 0)
    # A slot left by a process that died expires; a completion takes one and gives it back.
    world.counter.sets[key] = {"left-behind": time.time() - 7200}
    assert _complete(world).status_code == 200
    assert world.counter.sets[key] == {}
    assert _spent(world) == (1, 1, 1, 0, 1)


# --------------------------------------------------------------------------- INV-INF-13
def _deploy(db, *, endpoint, url, status="active", fine_tuned=None, max_model_len=None):
    from projectdavid_common.schemas.enums import StatusEnum

    base_id = f"bm_{abs(hash(endpoint)) % 10**8}"
    if db.get(BaseModel, base_id) is None:
        db.add(BaseModel(id=base_id, name="open model", endpoint=endpoint))
    deployment = InferenceDeployment(
        id=f"dep_{abs(hash((endpoint, url, fine_tuned))) % 10**8}",
        base_model_id=base_id,
        fine_tuned_model_id=fine_tuned,
        status=StatusEnum(status),
        internal_hostname=url,
        node_id="node_test",
        last_seen=int(time.time()),
        max_model_len=max_model_len,
    )
    db.add(deployment)
    db.commit()
    return deployment


@pytest.mark.invariant("INV-INF-13")
def test_the_default_source_serves_no_local_model(world):
    _deploy(world.db, endpoint="org/open-model", url=DEPLOYED, max_model_len=32768)
    with _client() as client:
        listed = client.get("/v1/models", headers=_auth(world.key)).json()["data"]
    assert not any(model["id"].startswith("vllm/") for model in listed)
    response = _complete(world, model="vllm/org/open-model")
    assert response.status_code == 404
    assert world.local.calls == []


@pytest.mark.invariant("INV-INF-13")
def test_local_sources_serve_active_deployments_and_named_models_without_billing(
    world, monkeypatch
):
    monkeypatch.setenv("OPENAI_COMPAT_SOURCES", "managed,local")
    monkeypatch.setenv(
        "MODEL_LIMITS",
        json.dumps(
            {
                "ollama/llama3.1:8b": {"max_completion_tokens": 1024},
                "vllm/org/served-by-the-configured-server": {"context_window": 8192},
            }
        ),
    )
    _deploy(world.db, endpoint="org/open-model", url=DEPLOYED, max_model_len=32768)
    _deploy(
        world.db, endpoint="org/stopped-model", url=DEPLOYED + "x", status="pending"
    )
    with _client() as client:
        listed = {
            model["id"]: model
            for model in client.get("/v1/models", headers=_auth(world.key)).json()[
                "data"
            ]
        }
    assert listed["vllm/org/open-model"]["context_window"] == 32768
    assert listed["vllm/org/open-model"]["max_completion_tokens"] == 4096
    assert "supports_tools" not in listed["vllm/org/open-model"]
    assert listed["ollama/llama3.1:8b"]["max_completion_tokens"] == 1024
    assert listed["vllm/org/served-by-the-configured-server"]["context_window"] == 8192
    assert "vllm/org/stopped-model" not in listed

    deployed = _complete(world, model="vllm/org/open-model")
    assert deployed.status_code == 200
    assert deployed.json()["choices"][0]["message"]["content"] == "Local reply"
    assert "usage" not in deployed.json()
    configured = _complete(world, model="vllm/org/served-by-the-configured-server")
    assert configured.status_code == 200
    ollama = _complete(world, model="ollama/llama3.1:8b", stream=True)
    assert _events(ollama)[-1] == "data: [DONE]"
    targets = [(call["kind"], call.get("base_url")) for call in world.local.calls]
    assert targets == [("vllm", DEPLOYED), ("vllm", CONFIGURED), ("ollama", None)]
    assert [call.get("max_tokens") for call in world.local.calls] == [4096, 4096, 1024]
    # A local call never reaches the managed billing service and claims no managed attempt.
    assert world.billing.calls == [] and world.provider.calls == []
    assert _attempts(world) == []
    stopped = _complete(world, model="vllm/org/stopped-model")
    assert stopped.status_code == 404


@pytest.mark.invariant("INV-INF-13")
def test_a_providers_model_is_never_a_source_whatever_the_operator_names(
    world, monkeypatch
):
    monkeypatch.setenv("OPENAI_COMPAT_SOURCES", "managed,local")
    monkeypatch.setenv(
        "MODEL_LIMITS",
        json.dumps({"together-ai/meta-llama/Llama-3.3-70B-Instruct": {}}),
    )
    with _client() as client:
        listed = client.get("/v1/models", headers=_auth(world.key)).json()["data"]
    assert not any(model["id"].startswith("together-ai/") for model in listed)
    response = _complete(world, model="together-ai/meta-llama/Llama-3.3-70B-Instruct")
    assert response.status_code == 404
    assert world.local.calls == []


@pytest.mark.invariant("INV-INF-11", "INV-INF-13")
def test_a_local_servers_error_text_never_reaches_the_caller(world, monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_SOURCES", "local")
    _deploy(world.db, endpoint="org/open-model", url=DEPLOYED)
    world.local.frames = [
        {
            "choices": [
                {
                    "delta": {"content": f"[vLLM error 503] {CANARY}"},
                    "finish_reason": "error",
                }
            ]
        }
    ]
    response = _complete(world, model="vllm/org/open-model")
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_error"
    assert CANARY not in response.text


@pytest.mark.invariant("INV-INF-13")
def test_a_local_models_tool_call_is_returned_to_the_caller(world, monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_SOURCES", "local")
    monkeypatch.setenv("MODEL_LIMITS", json.dumps({"ollama/qwen3:8b": {}}))
    world.local.frames = [
        {
            "message": {
                "content": "",
                "tool_calls": [
                    {"function": {"name": "terminal", "arguments": {"command": "ls"}}}
                ],
            },
            "done": True,
            "done_reason": "stop",
        }
    ]
    tools = [{"type": "function", "function": {"name": "terminal", "parameters": {}}}]
    body = _complete(world, model="ollama/qwen3:8b", tools=tools).json()
    (call,) = body["choices"][0]["message"]["tool_calls"]
    assert call["function"] == {"name": "terminal", "arguments": '{"command": "ls"}'}
    assert body["choices"][0]["finish_reason"] == "tool_calls"
    assert world.local.calls[0]["tools"] == tools


@pytest.mark.invariant("INV-INF-11")
def test_a_call_an_ollama_model_cannot_read_is_refused_naming_messages(
    world, monkeypatch
):
    # Ollama's chat API takes a call's arguments only as a JSON object (GAP-51). A history
    # whose call carries anything else is refused before Ollama is called, naming `messages`,
    # as Ollama's own OpenAI-compatible endpoint refuses it; nothing is sent with arguments
    # dropped or made up, and no upstream error hides the reason.
    monkeypatch.setenv("OPENAI_COMPAT_SOURCES", "local")
    monkeypatch.setenv("MODEL_LIMITS", json.dumps({"ollama/qwen3:8b": {}}))
    sent = []

    def client(**kwargs):
        return httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: sent.append(request)),
            **kwargs,
        )

    monkeypatch.setattr(ollama_client, "httpx", SimpleNamespace(AsyncClient=client))
    monkeypatch.setattr(
        world.service,
        "_local_worker",
        lambda model: (ollama_client.OllamaNativeStream(), model.split("/", 1)[1]),
    )
    call = {
        "id": "c1",
        "type": "function",
        "function": {"name": "terminal", "arguments": "not json"},
    }
    messages = [
        {"role": "user", "content": "List the files."},
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "c1", "content": "Invalid arguments."},
    ]
    tools = [{"type": "function", "function": {"name": "terminal", "parameters": {}}}]

    response = _complete(world, model="ollama/qwen3:8b", messages=messages, tools=tools)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_value"
    assert response.json()["error"]["param"] == "messages"
    assert sent == []


# --------------------------------------------------------------------------- INV-TRN-03
def _fine_tuned(world):
    adapter = FineTunedModel(
        id="ftm_adapterOwnedByA",
        user_id=world.owner.id,
        name="adapter",
        base_model="org/base-model",
    )
    world.db.add(adapter)
    world.db.commit()
    _deploy(
        world.db,
        endpoint="org/base-model",
        url="http://inference_worker:8000/vllm_dep_adapter",
        fine_tuned=adapter.id,
    )
    return "vllm/" + adapter.id, "http://inference_worker:8000/vllm_dep_adapter"


def _run_path_target(model, run_owner):
    """Where the Run path's vLLM worker sends a Run of `run_owner` for `model`."""
    from src.api.entities_api.orchestration.workers.vllm.vllm_default import (
        VllmDefaultWorker,
    )

    seen: list = []

    class Native:
        async def retrieve_run(self, run_id):
            return SimpleNamespace(user_id=run_owner, meta_data={})

        async def update_run_status(self, *args, **kwargs):
            return None

        async def update_run_fields(self, *args, **kwargs):
            return None

    class Worker(VllmDefaultWorker):
        def __init__(self):  # no services and no Redis: only the endpoint decision runs
            self.assistant_config = {}
            self._configured_max_context_window = 1000
            self.max_context_window = 1000
            self.base_url = CONFIGURED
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

        async def _stream_vllm_raw(self, **kwargs):
            seen.append(kwargs.get("base_url"))
            return
            yield

    async def go():
        async for _ in Worker().stream("thread_1", "msg_1", "run_1", "asst_1", model):
            pass

    asyncio.run(go())
    return seen


def _stateless_target(model, owner):
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.services.stateless_inference_service import (
        StatelessInferenceService,
    )

    seen: list = []

    class Worker:
        base_url = CONFIGURED

        async def _stream_vllm_raw(self, **kwargs):
            seen.append(kwargs.get("base_url"))
            yield {"choices": [{"delta": {"content": "ok"}}]}

    selector = SimpleNamespace(
        select_provider_worker=lambda tag: (Worker(), tag.split("/", 1)[1])
    )
    service = StatelessInferenceService(selector=selector, session_factory=SessionLocal)
    try:
        asyncio.run(
            service.create_completion(
                model=model,
                messages=[{"role": "user", "content": "hi"}],
                provider_api_key=None,
                max_tokens=16,
                temperature=0.1,
                top_p=1.0,
                owner_user_id=owner,
            )
        )
    except ValueError:
        pass
    return seen


@pytest.mark.invariant("INV-TRN-03")
def test_a_fine_tuned_model_is_resolved_only_for_its_owner_on_every_path(
    world, monkeypatch
):
    monkeypatch.setenv("OPENAI_COMPAT_SOURCES", "local")
    model, url = _fine_tuned(world)
    stranger = world.make.user()
    stranger_key = ApiKeyService(world.db).create_key(stranger.id)[0]

    # The route: listed and served for its owner; for anyone else, like an unknown model.
    with _client() as client:
        mine = client.get("/v1/models", headers=_auth(world.key)).json()["data"]
        theirs = client.get("/v1/models", headers=_auth(stranger_key)).json()["data"]
    assert model in {entry["id"] for entry in mine}
    assert model not in {entry["id"] for entry in theirs}
    refused = _complete(world, model=model, key=stranger_key)
    unknown = _complete(world, model="vllm/ftm_noSuchAdapter", key=stranger_key)
    assert refused.status_code == unknown.status_code == 404
    assert refused.json() == unknown.json()
    assert _complete(world, model=model).status_code == 200
    assert [call["base_url"] for call in world.local.calls] == [url]

    # The Run path and the stateless mode share the resolver's rule.
    assert _run_path_target(model, world.owner.id) == [url]
    assert _run_path_target(model, stranger.id) == []
    assert _stateless_target(model, world.owner.id) == [url]
    assert _stateless_target(model, stranger.id) == []
    # The deployment serves the fine-tuned model: its base model's name does not reach it
    # for anyone else either.
    assert _run_path_target("vllm/org/base-model", stranger.id) == [CONFIGURED]


# --------------------------------------------------------------------------- INV-INF-15
# OpenAI's Responses API on the route (spec 016, T048): the same completion in another dialect.
def _respond(world, body=None, *, key=None, headers=None, **fields):
    payload = {"model": MANAGED, "input": "Say hello.", **fields}
    if body is not None:
        payload = body
    with _client() as client:
        return client.post(
            "/v1/responses",
            json=payload,
            headers=headers if headers is not None else _auth(key or world.key),
        )


def _response_events(response):
    """The stream's events; each `event:` line names its event's own type."""
    events = []
    for block in response.text.split("\n\n"):
        lines = [line for line in block.split("\n") if line and line[0] != ":"]
        if not lines:
            continue
        named, data = lines
        assert named.startswith("event: ") and data.startswith("data: "), block
        event = json.loads(data[6:])
        assert event["type"] == named[7:]
        events.append(event)
    return events


def _calls_reply(*calls, text=None):
    """A provider's reply that calls functions: (name, arguments) in order."""
    frames = [
        {
            "id": "resp-1",
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}],
        }
    ]
    if text:
        frames.append(
            {
                "id": "resp-1",
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {"content": text}}],
            }
        )
    for index, (name, arguments) in enumerate(calls):
        frames.append(
            {
                "id": "resp-1",
                "object": "chat.completion.chunk",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": index,
                                    "id": f"call_{index + 1}",
                                    "type": "function",
                                    "function": {"name": name, "arguments": arguments},
                                }
                            ]
                        },
                    }
                ],
            }
        )
    last = Provider.reply()
    last[-2]["choices"][0]["finish_reason"] = "tool_calls"
    return frames + last[-2:]


# What Codex CLI 0.179 sends to a provider of its own (research O36), less its long texts.
CODEX_TOOLS = [
    {
        "type": "function",
        "name": "exec_command",
        "description": "Runs a command in a PTY.",
        "strict": False,
        "parameters": {
            "type": "object",
            "properties": {"cmd": {"type": "string"}},
            "required": ["cmd"],
            "additionalProperties": False,
        },
    },
    {
        "type": "namespace",
        "name": "multi_agent_v1",
        "description": "Tools for spawning and managing sub-agents.",
        "tools": [
            {
                "type": "function",
                "name": "spawn_agent",
                "description": "Spawn a sub-agent.",
                "strict": False,
                "parameters": {"type": "object", "properties": {}},
            }
        ],
    },
    {"type": "web_search", "external_web_access": False},
]
CODEX_FIELDS = {
    "stream": True,
    "tools": CODEX_TOOLS,
    "tool_choice": "auto",
    "parallel_tool_calls": True,
    "reasoning": {"summary": "auto"},
    "store": False,
    "include": ["reasoning.encrypted_content"],
    "prompt_cache_key": "conversation-of-codex",
    "client_metadata": {"originator": "codex_exec"},
}
CODEX_IGNORED = (
    "client_metadata,include,parallel_tool_calls,prompt_cache_key,reasoning.summary,"
    "tools.web_search"
)


@pytest.mark.invariant("INV-INF-09", "INV-INF-15")
def test_a_response_is_one_accounted_attempt_whose_end_follows_settlement(world):
    response = _respond(world, instructions="Be brief.")
    assert response.status_code == 200
    body = response.json()
    assert (body["object"], body["status"], body["model"]) == (
        "response",
        "completed",
        MANAGED,
    )
    assert body["id"].startswith("resp_") and body["store"] is False
    (message,) = body["output"]
    assert (message["type"], message["role"], message["status"]) == (
        "message",
        "assistant",
        "completed",
    )
    assert [part["text"] for part in message["content"]] == ["Hello!"]
    assert body["usage"] == {
        "input_tokens": 7,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens": 3,
        "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": 10,
    }
    assert response.headers["X-Request-Id"]
    assert _spent(world) == (1, 1, 1, 0, 1)
    sent = world.provider.calls[0]
    assert sent["messages"] == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "Say hello."},
    ]
    assert sent["max_completion_tokens"] == 16384
    (attempt,) = _attempts(world)
    assert attempt.transport_status == "completed" and attempt.run_id is None
    assert world.billing.calls[0][1]["core_user_id"] == world.owner.id

    events = _response_events(_respond(world, stream=True))
    kinds = [event["type"] for event in events]
    assert kinds[:2] == ["response.created", "response.in_progress"]
    assert kinds[-1] == "response.completed"
    assert [event["sequence_number"] for event in events] == list(range(len(events)))
    text = "".join(
        event["delta"]
        for event in events
        if event["type"] == "response.output_text.delta"
    )
    assert text == "Hello!"
    assert events[-1]["response"]["usage"]["total_tokens"] == 10
    assert events[-1]["response"]["output"][0]["content"][0]["text"] == "Hello!"
    assert _spent(world) == (2, 2, 2, 0, 2)

    # Without an acknowledged settlement there is neither a body nor a terminal event.
    world.billing.settles = False
    unsettled = _respond(world)
    assert unsettled.status_code == 502
    assert unsettled.json()["error"]["code"] == "upstream_error"
    held = _response_events(_respond(world, stream=True))
    assert held[-1]["type"] == "response.failed"
    assert held[-1]["response"]["status"] == "failed"
    assert held[-1]["response"]["error"] == {
        "code": "upstream_error",
        "message": "The model provider failed to complete the request.",
    }
    assert not {"response.completed", "response.incomplete"} & {
        event["type"] for event in held
    }
    assert _spent(world) == (4, 4, 4, 0, 4)


@pytest.mark.invariant("INV-INF-09", "INV-INF-15")
def test_a_response_cut_off_or_left_unfinished_is_never_completed(world):
    world.provider.frames = Provider.reply("Hel", finish="length")
    body = _respond(world).json()
    assert body["status"] == "incomplete"
    assert body["incomplete_details"] == {"reason": "max_output_tokens"}
    assert body["output"][-1]["status"] == "incomplete"
    events = _response_events(_respond(world, stream=True))
    assert events[-1]["type"] == "response.incomplete"
    assert events[-1]["response"]["incomplete_details"] == {
        "reason": "max_output_tokens"
    }
    assert _spent(world) == (2, 2, 2, 0, 2)  # a cut-off reply is a reply: it settles

    # No final usage: no settlement, no body and no terminal event, only `response.failed`.
    for frames in (
        Provider.reply("Hi", usage=False),
        Provider.reply("Hi", usage=False, delta_usage=True),
    ):
        world.provider.frames = frames
        assert _respond(world).status_code == 502
        streamed = _response_events(_respond(world, stream=True))
        assert streamed[-1]["type"] == "response.failed"
        assert streamed[-1]["response"]["usage"] is None
        assert not {"response.completed", "response.incomplete"} & {
            event["type"] for event in streamed
        }
    assert world.billing.count("settle") == 2 and world.billing.count("reject") == 0


@pytest.mark.invariant("INV-INF-15")
def test_the_callers_items_reach_the_model_in_order_and_its_calls_come_back_whole(
    world,
):
    items = [
        {
            "type": "message",
            "role": "developer",
            "content": [{"type": "input_text", "text": "Rules."}],
        },
        {
            "type": "message",
            "id": "msg_1",
            "role": "user",
            "content": [{"type": "input_text", "text": "Fix it."}],
        },
        {
            "type": "reasoning",
            "id": "rs_1",
            "summary": [],
            "content": [{"type": "reasoning_text", "text": "Earlier thoughts."}],
            "encrypted_content": None,
        },
        {
            "type": "message",
            "id": "msg_2",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": "Looking.", "annotations": []}],
        },
        {
            "type": "function_call",
            "id": "fc_1",
            "status": "completed",
            "call_id": "call_a",
            "name": "exec_command",
            "arguments": '{"cmd": "ls"}',
        },
        {
            "type": "function_call",
            "call_id": "call_b",
            "name": "spawn_agent",
            "namespace": "multi_agent_v1",
            "arguments": "{}",
        },
        {"type": "function_call_output", "call_id": "call_a", "output": "a.py"},
        {
            "type": "function_call_output",
            "id": "fco_1",
            "call_id": "call_b",
            "output": [
                {"type": "input_text", "text": "agent "},
                {"type": "input_text", "text": "started"},
            ],
        },
    ]
    world.provider.frames = _calls_reply(
        ("exec_command", '{"cmd": "pytest"}'),
        ("multi_agent_v1__spawn_agent", '{"task": "docs"}'),
        text="Running.",
    )
    response = _respond(world, input=items, **{**CODEX_FIELDS, "stream": False})
    assert response.status_code == 200
    assert response.headers["X-ProjectDavid-Ignored-Params"] == (
        "client_metadata,include,input.reasoning,parallel_tool_calls,"
        "prompt_cache_key,reasoning.summary,tools.web_search"
    )
    sent = world.provider.calls[0]
    assert sent["messages"] == [
        {"role": "system", "content": "Rules."},
        {"role": "user", "content": "Fix it."},
        {
            "role": "assistant",
            "content": "Looking.",
            "tool_calls": [
                {
                    "id": "call_a",
                    "type": "function",
                    "function": {"name": "exec_command", "arguments": '{"cmd": "ls"}'},
                },
                {
                    "id": "call_b",
                    "type": "function",
                    "function": {
                        "name": "multi_agent_v1__spawn_agent",
                        "arguments": "{}",
                    },
                },
            ],
        },
        {"role": "tool", "tool_call_id": "call_a", "content": "a.py"},
        {"role": "tool", "tool_call_id": "call_b", "content": "agent started"},
    ]
    assert sent["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "exec_command",
                "description": "Runs a command in a PTY.",
                "parameters": CODEX_TOOLS[0]["parameters"],
            },
        },
        {
            "type": "function",
            "function": {
                "name": "multi_agent_v1__spawn_agent",
                "description": "Tools for spawning and managing sub-agents.\n\n"
                "Spawn a sub-agent.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    ]
    assert sent["tool_choice"] == "auto"
    body = response.json()
    message, first, second = body["output"]
    assert [part["text"] for part in message["content"]] == ["Running."]
    assert {key: first[key] for key in ("type", "name", "call_id", "arguments")} == {
        "type": "function_call",
        "name": "exec_command",
        "call_id": "call_1",
        "arguments": '{"cmd": "pytest"}',
    }
    assert "namespace" not in first
    assert (second["name"], second["namespace"], second["call_id"]) == (
        "spawn_agent",
        "multi_agent_v1",
        "call_2",
    )
    assert body["status"] == "completed"

    # The reply's own items, sent back with their outputs, reach the model as the same calls.
    world.provider.frames = Provider.reply("Done.")
    again = _respond(
        world,
        input=items
        + body["output"]
        + [
            {"type": "function_call_output", "call_id": "call_1", "output": "ok"},
            {"type": "function_call_output", "call_id": "call_2", "output": "ok"},
        ],
        tools=CODEX_TOOLS,
    )
    assert again.status_code == 200
    turn = world.provider.calls[1]["messages"][5:]
    assert turn[0]["content"] == "Running."
    assert [
        (call["id"], call["function"]["name"]) for call in turn[0]["tool_calls"]
    ] == [("call_1", "exec_command"), ("call_2", "multi_agent_v1__spawn_agent")]
    assert [(m["role"], m.get("tool_call_id")) for m in turn[1:]] == [
        ("tool", "call_1"),
        ("tool", "call_2"),
    ]

    # Streamed, each call comes whole once the model's turn ends, before the terminal event.
    world.provider.frames = _calls_reply(("multi_agent_v1__spawn_agent", "{}"))
    events = _response_events(
        _respond(world, input="Go.", tools=CODEX_TOOLS, stream=True)
    )
    done = [
        event["item"]
        for event in events
        if event["type"] == "response.output_item.done"
    ]
    assert [(item["name"], item.get("namespace")) for item in done] == [
        ("spawn_agent", "multi_agent_v1")
    ]
    assert events[-1]["type"] == "response.completed"


@pytest.mark.invariant("INV-INF-10", "INV-INF-15")
def test_stored_state_is_refused_by_name_and_nothing_is_stored(world):
    for fields, param in (
        ({"previous_response_id": "resp_123"}, "previous_response_id"),
        ({"conversation": "conv_123"}, "conversation"),
        ({"prompt": {"id": "pmpt_123"}}, "prompt"),
        ({"background": True}, "background"),
        ({"input": [{"type": "item_reference", "id": "msg_1"}]}, "input[0].type"),
    ):
        response = _respond(world, **fields)
        assert response.status_code == 400, param
        error = response.json()["error"]
        assert (error["code"], error["param"]) == ("unsupported_parameter", param)
    assert _spent(world) == (0, 0, 0, 0, 0)
    # `store` is accepted and never applied: nothing is kept, and nothing can be fetched back.
    response = _respond(world, store=True, previous_response_id=None, background=False)
    assert response.status_code == 200
    assert response.headers["X-ProjectDavid-Ignored-Params"] == "store"
    assert response.json()["store"] is False
    with _client() as client:
        fetched = client.get(
            f"/v1/responses/{response.json()['id']}", headers=_auth(world.key)
        )
    assert fetched.status_code in (404, 405)
    world.db.expire_all()
    for model in (Thread, Message, Run, Action):
        assert world.db.query(model).count() == 0, model.__name__


RESPONSES_REFUSED = [
    ({"frobnicate": 1}, "unknown_parameter", "frobnicate"),
    ({"api_key": "sk-from-the-caller"}, "unsupported_parameter", "api_key"),
    ({"top_logprobs": 2}, "unsupported_parameter", "top_logprobs"),
    ({"truncation": "auto"}, "unsupported_parameter", "truncation"),
    (
        {"text": {"format": {"type": "json_object"}}},
        "unsupported_parameter",
        "text.format",
    ),
    ({"reasoning": {"effort": "minimal"}}, "invalid_value", "reasoning.effort"),
    ({"reasoning": {"effort": "high"}}, "unsupported_parameter", "reasoning.effort"),
    (
        {"tools": [{"type": "file_search", "vector_store_ids": ["vs_1"]}]},
        "unsupported_parameter",
        "tools[0].type",
    ),
    (
        {"tools": [{"type": "custom", "name": "apply_patch"}]},
        "unsupported_parameter",
        "tools[0].type",
    ),
    (
        {
            "tools": [
                {"type": "namespace", "name": "n", "description": "d", "tools": [{}]}
            ]
        },
        "unsupported_parameter",
        "tools[0].tools[0].type",
    ),
    (
        {"tool_choice": {"type": "allowed_tools", "mode": "auto", "tools": []}},
        "unsupported_parameter",
        "tool_choice",
    ),
    (
        {"input": [{"role": "user", "content": [{"type": "input_file"}]}]},
        "unsupported_parameter",
        "input[0].content[0].type",
    ),
    (
        {"input": [{"role": "user", "content": [{"type": "input_image"}]}]},
        "invalid_value",
        "input[0].content[0].image_url",
    ),
    (
        {
            "input": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_image",
                            "image_url": "data:image/png;base64,AAAA",
                        }
                    ],
                }
            ]
        },
        "unsupported_parameter",
        "input[0].content",
    ),
    (
        {"input": [{"type": "custom_tool_call", "call_id": "c", "input": "x"}]},
        "unsupported_parameter",
        "input[0].type",
    ),
    (
        {"input": [{"type": "function_call_output", "call_id": "c", "output": "x"}]},
        "invalid_value",
        "input[0].call_id",
    ),
    (
        {
            "input": [
                {"type": "function_call", "call_id": "c", "name": "f", "arguments": ""},
                {
                    "type": "function_call_output",
                    "call_id": "c",
                    "output": [{"type": "input_image", "image_url": "data:,"}],
                },
            ]
        },
        "unsupported_parameter",
        "input[1].output[0].type",
    ),
    (
        {"input": [{"role": "user", "content": "x", "x": 1}]},
        "unknown_parameter",
        "input[0].x",
    ),
    (
        # An output answers a call of the closest preceding turn of the model only.
        {
            "input": [
                {"type": "function_call", "call_id": "c", "name": "f", "arguments": ""},
                {"type": "function_call_output", "call_id": "c", "output": "x"},
                {"role": "assistant", "content": "Done."},
                {"type": "function_call_output", "call_id": "c", "output": "x"},
            ]
        },
        "invalid_value",
        "input[3].call_id",
    ),
]


@pytest.mark.invariant("INV-INF-08", "INV-INF-11", "INV-INF-15")
@pytest.mark.parametrize("fields,code,param", RESPONSES_REFUSED)
def test_a_responses_parameter_the_route_cannot_honour_is_refused_by_name(
    world, fields, code, param
):
    response = _respond(world, **fields)
    assert response.status_code == 400
    error = response.json()["error"]
    assert (error["code"], error["param"], error["type"]) == (
        code,
        param,
        "invalid_request_error",
    )
    assert _spent(world) == (0, 0, 0, 0, 0)


@pytest.mark.invariant("INV-INF-11", "INV-INF-15")
def test_everything_a_response_accepts_without_applying_is_named(world):
    response = _respond(world, input="Say hello.", **CODEX_FIELDS)
    assert response.status_code == 200
    assert response.headers["X-ProjectDavid-Ignored-Params"] == CODEX_IGNORED
    assert _response_events(response)[-1]["type"] == "response.completed"
    sent = world.provider.calls[0]
    assert not {
        "prompt_cache_key",
        "client_metadata",
        "include",
        "store",
        "parallel_tool_calls",
        "reasoning",
    } & set(sent)
    assert "web_search" not in json.dumps(sent["tools"])
    # The sampling controls and the hints are named as on Chat Completions; `strict: true`,
    # `text.verbosity` and the obfuscation of a stream are named too.
    response = _respond(
        world,
        temperature=0.2,
        top_p=0.5,
        metadata={"k": "v"},
        user="someone",
        safety_identifier="hash",
        max_tool_calls=3,
        text={"format": {"type": "text"}, "verbosity": "low"},
        stream_options={"include_obfuscation": True},
        tools=[{"type": "function", "name": "f", "strict": True, "parameters": {}}],
    )
    assert response.status_code == 200
    assert response.headers["X-ProjectDavid-Ignored-Params"] == (
        "max_tool_calls,metadata,safety_identifier,stream_options.include_obfuscation,"
        "strict,temperature,text.verbosity,top_p,user"
    )
    # Unset values change nothing and are not named.
    quiet = _respond(
        world, store=False, include=[], truncation="disabled", background=False
    )
    assert "X-ProjectDavid-Ignored-Params" not in quiet.headers


@pytest.mark.invariant("INV-INF-09", "INV-INF-11", "INV-INF-12", "INV-INF-15")
def test_a_responses_request_is_checked_and_refused_like_a_completion(
    world, monkeypatch
):
    world.billing.credit = False
    refused = _respond(world)
    assert (refused.status_code, refused.json()["error"]["code"]) == (
        402,
        "insufficient_quota",
    )
    assert _spent(world) == (1, 1, 0, 0, 0)
    world.billing.credit = True
    world.provider.status = 400
    world.provider.error_body = _over_long(
        f"This model's maximum context length is 262144 tokens. {CANARY}"
    )
    long = _respond(world)
    error = long.json()["error"]
    assert (long.status_code, error["code"], error["param"]) == (
        400,
        "context_length_exceeded",
        "input",
    )
    assert CANARY not in long.text
    assert _spent(world) == (2, 2, 0, 1, 1)
    world.provider.status = 200
    monkeypatch.setenv("OPENAI_COMPAT_MAX_BODY_BYTES", "2048")
    assert _respond(world, input="x" * 4096).status_code == 413
    monkeypatch.setenv("OPENAI_COMPAT_MAX_MESSAGES", "2")
    many = _respond(world, input=[{"role": "user", "content": "x"}] * 3)
    assert (many.status_code, many.json()["error"]["param"]) == (400, "input")
    monkeypatch.setenv("OPENAI_COMPAT_MAX_TOOLS", "1")
    # A namespace's functions count one by one.
    tools = _respond(world, tools=CODEX_TOOLS[:2])
    assert (tools.status_code, tools.json()["error"]["param"]) == (400, "tools")
    over = _respond(world, max_output_tokens=16385)
    assert (over.status_code, over.json()["error"]["param"]) == (
        400,
        "max_output_tokens",
    )
    monkeypatch.setenv("OPENAI_COMPAT_MAX_IN_FLIGHT", "1")
    key = f"openai_compat:in_flight:{world.owner.id}"
    world.counter.sets[key] = {"held-by-another-request": time.time()}
    busy = _respond(world)
    assert (busy.status_code, busy.json()["error"]["code"]) == (
        429,
        "rate_limit_exceeded",
    )
    assert _spent(world) == (2, 2, 0, 1, 1)


@pytest.mark.invariant("INV-INF-10", "INV-INF-15")
def test_the_responses_route_runs_nothing_and_stores_or_logs_no_text(world, caplog):
    world.provider.frames = [
        {
            "id": "resp-1",
            "object": "chat.completion.chunk",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "role": "assistant",
                        "reasoning_content": f"thinking {CANARY}",
                        "content": f"reply {CANARY}",
                    },
                }
            ],
        }
    ] + _calls_reply(("exec_command", json.dumps({"cmd": CANARY})))[1:]
    items = [
        {"role": "user", "content": f"task {CANARY}"},
        {
            "type": "function_call",
            "call_id": "call_0",
            "name": "exec_command",
            "arguments": f'"{CANARY}"',
        },
        {"type": "function_call_output", "call_id": "call_0", "output": CANARY},
    ]
    caplog.set_level(logging.DEBUG)
    for stream in (False, True):
        response = _respond(
            world,
            input=items,
            instructions=f"system {CANARY}",
            tools=CODEX_TOOLS,
            stream=stream,
        )
        assert response.status_code == 200
        assert CANARY in response.text  # the caller gets the reply and the call
    body = _respond(world, input=items, tools=CODEX_TOOLS).json()
    kinds = [item["type"] for item in body["output"]]
    assert kinds == ["reasoning", "message", "function_call"]  # returned, not run
    assert body["output"][0]["content"] == [
        {"type": "reasoning_text", "text": f"thinking {CANARY}"}
    ]
    assert CANARY not in caplog.text
    assert "route=responses" in caplog.text
    world.db.expire_all()
    for model in (Thread, Message, Run, Action):
        assert world.db.query(model).count() == 0, model.__name__
    for table in Base.metadata.sorted_tables:
        for row in world.db.execute(table.select()).all():
            assert CANARY not in repr(tuple(row)), table.name


@pytest.mark.invariant("INV-INF-13", "INV-INF-15")
def test_a_local_models_response_is_served_without_billing(world, monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_SOURCES", "local")
    monkeypatch.setenv("MODEL_LIMITS", json.dumps({"ollama/qwen3:8b": {}}))
    world.local.frames = [
        {
            "message": {
                "content": "",
                "tool_calls": [
                    {
                        "function": {
                            "name": "multi_agent_v1__spawn_agent",
                            "arguments": {"task": "docs"},
                        }
                    }
                ],
            },
            "done": True,
            "done_reason": "stop",
        }
    ]
    body = _respond(world, model="ollama/qwen3:8b", tools=CODEX_TOOLS).json()
    (call,) = body["output"]
    assert (call["name"], call["namespace"], call["arguments"]) == (
        "spawn_agent",
        "multi_agent_v1",
        '{"task": "docs"}',
    )
    assert body["status"] == "completed" and body["usage"] is None
    assert world.local.calls[0]["args"][0] == [
        {"role": "user", "content": "Say hello."}
    ]
    assert world.billing.calls == [] and world.provider.calls == []
    assert _attempts(world) == []


@pytest.mark.invariant("INV-INF-09", "INV-INF-14", "INV-INF-15")
def test_a_caller_who_leaves_a_response_never_cuts_the_managed_call_short(world):
    from src.api.entities_api.clients.unified_async_client import (
        unfinished_managed_calls,
    )

    slot = f"openai_compat:in_flight:{world.owner.id}"

    async def leave():
        gate = _held_reply(world, after=2)
        streamed = await _leave_the_route(
            world,
            "/v1/responses",
            {"model": MANAGED, "input": "Say hello.", "stream": True},
        )
        assert b"Hello" in streamed and b"response.completed" not in streamed
        await asyncio.sleep(0.05)
        assert world.billing.count("settle") == 0
        assert len(world.counter.sets[slot]) == 1
        gate.set()
        await unfinished_managed_calls()
        for _ in range(500):
            if not world.counter.sets[slot]:
                break
            await asyncio.sleep(0.01)
        assert world.counter.sets[slot] == {}

    asyncio.run(leave())
    assert _spent(world) == (1, 1, 1, 0, 1)
