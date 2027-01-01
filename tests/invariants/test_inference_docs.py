"""The documents that tell how to run inference say what Core does (INV-INF-32).

Every example of the documents below runs here as it stands, in the order of its page: the Python
ones with the real SDK and the shell ones with ``curl``, against the real application behind a real
HTTP server. What their tables say is compared with the code or made to happen. Only what stands
outside of the repository is a double: the models' hosts, the operator's billing service and Redis;
and the Rust parser of text calls, which this suite does not build.
"""

from __future__ import annotations

import asyncio
import importlib
import itertools
import json
import logging
import os
import re
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import projectdavid
import pytest
import redis.asyncio as aioredis
import uvicorn
import yaml
from cryptography.fernet import Fernet
from passlib.context import CryptContext
from PIL import Image

from src.api.entities_api import dependencies
from src.api.entities_api.clients import bedrock_models, managed_vision, unified_async_client
from src.api.entities_api.constants.tools import PLATFORM_TOOL_MAP
from src.api.entities_api.models.models import Run
from src.api.entities_api.orchestration.engine.inference_arbiter import InferenceArbiter
from src.api.entities_api.orchestration.engine.inference_provider_selector import (
    TOP_LEVEL_ROUTING_MAP,
    InferenceProviderSelector,
)
from src.api.entities_api.orchestration.engine.orchestrator_core import OrchestratorCore
from src.api.entities_api.routers.inference_router import (
    StatelessCompletionRequest,
    _ExecutionStreamingResponse,
)
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.utilities.safe_errors import RUN_FAILED, STREAM_FAILED


REFERENCE = "apps/core/docs/inference.md"
SDK_README = "packages/sdk/README.md"
DATA_MODEL = "specs/007-inference-accounting/data-model.md"
#: The documents whose examples run here, and how many Runs the examples of each make.
DOCUMENTS = {
    REFERENCE: 6,
    "apps/core/docs/deepseek-provider.md": 1,
    SDK_README: 3,
    "packages/platform/README.md": 1,
    "apps/core/README.md": 0,
}
OWN, ERGO = "together-ai/openai/gpt-oss-120b", "projectdavid/ergo-1.0"


# --- Redis ------------------------------------------------------------------------------------------


class _Redis(socketserver.ThreadingTCPServer):
    """The commands that a Run and its history ask of Redis, over its own protocol."""

    daemon_threads = allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Connection)
        self.held: dict = {}
        self.turn = threading.Lock()
        self.asked: set = set()

    def answer(self, name: str, *args):
        held, key = self.held, args[0] if args else None
        self.asked.add(name)
        if name in ("PING", "CLIENT", "SELECT"):
            return b"+OK"
        if name == "GET":
            return held.get(key)
        if name in ("SET", "SETEX"):
            if "NX" in args and key in held:
                return None
            held[key] = args[2] if name == "SETEX" else args[1]
            return b"+OK"
        if name == "DEL":
            return sum(held.pop(each, None) is not None for each in args)
        if name == "EXPIRE":
            return int(key in held)
        if name in ("RPUSH", "RPUSHX"):
            if name == "RPUSHX" and key not in held:
                return 0
            held.setdefault(key, []).extend(args[1:])
            return len(held[key])
        if name == "LLEN":
            return len(held.get(key, []))
        if name in ("LRANGE", "LTRIM"):
            start, end = int(args[1]), int(args[2])
            part = held.get(key, [])[start : None if end == -1 else end + 1]
            if name == "LRANGE":
                return part
            held[key] = part
            return b"+OK"
        if name in ("ZREMRANGEBYSCORE", "ZREM", "ZADD", "ZCARD"):
            members = held.setdefault(key, {})
            if name == "ZADD":
                members[args[2]] = float(args[1])
            if name == "ZREM":
                members.pop(args[1], None)
            return len(members)
        raise AssertionError(f"This Redis command is not expected here: {name}")


class _Connection(socketserver.StreamRequestHandler):
    def handle(self):
        while line := self.rfile.readline():
            size = int(line[1:])
            args = []
            for _ in range(size):
                length = int(self.rfile.readline()[1:])
                args.append(self.rfile.read(length + 2)[:-2].decode())
            self.wfile.write(self._reply(*args))

    def _reply(self, name, *args) -> bytes:
        name, queued = name.upper(), getattr(self, "queued", None)
        if name == "MULTI":
            self.queued = []
            return b"+OK\r\n"
        if name == "EXEC":
            self.queued = None
            with self.server.turn:
                return self._wire([self.server.answer(*each) for each in queued])
        if queued is not None:
            queued.append((name, *args))
            return b"+QUEUED\r\n"
        try:
            with self.server.turn:
                return self._wire(self.server.answer(name, *args))
        except AssertionError as unexpected:
            return f"-ERR {unexpected}\r\n".encode()

    def _wire(self, value) -> bytes:
        if value is None:
            return b"$-1\r\n"
        if isinstance(value, bytes):
            return value + b"\r\n"
        if isinstance(value, int):
            return b":%d\r\n" % value
        if isinstance(value, list):
            return b"*%d\r\n" % len(value) + b"".join(map(self._wire, value))
        said = str(value).encode()
        return b"$%d\r\n" % len(said) + said + b"\r\n"


# --- what stands outside of the repository -----------------------------------------------------------

#: Hosts that stand-ins answer for. Every other address but this machine's own is refused.
BILLING = "billing.example.invalid"
HOSTS = {
    "api.together.example": "TOGETHER",
    "api.hyperbolic.example": "HYPERBOLIC",
    "api.deepseek.example": "DEEPSEEK",
}


class Beyond(httpx.AsyncBaseTransport):
    """The network: what is addressed to this machine goes to the real Core, the rest to doubles."""

    def __init__(self):
        self.real = _TRANSPORT()
        self.asked: list = []
        self.billed: list = []
        #: What the billing service answers a request to admit a call, when it is not a hold.
        self.credit = True
        self.budget = None
        #: How a model's host refuses a request, when it does, and how its replies end.
        self.status, self.refusal = 200, {}
        self.end = "stop"
        #: What a model thinks before it speaks, what it says, and how long it then stops (seconds).
        self.thought, self.words, self.pause = "", ("It is ", "mild."), 0

    async def handle_async_request(self, request):
        if request.url.host == "127.0.0.1":
            return await self.real.handle_async_request(request)
        body = json.loads(await request.aread())
        path = request.url.path
        if request.url.host == BILLING:
            return self._bill(path.rsplit("/", 1)[1], body)
        self.asked.append(SimpleNamespace(host=request.url.host, headers=request.headers, **body))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "no", **self.refusal}})
        if path == "/api/chat":  # Ollama's own
            return httpx.Response(200, json={"message": {"content": "It is mild."}, "done": True})
        if path == "/v1/completions":  # vLLM's
            frames = [{"choices": [{"index": 0, "text": "It is mild.", "finish_reason": "stop"}]}]
        else:
            frames = self._reply(body)

        async def lines():
            for number, frame in enumerate(frames):
                await asyncio.sleep(self.pause if number == 3 else 0)
                yield f"data: {json.dumps(frame)}\n\n".encode()
            yield b"data: [DONE]\n\n"

        return httpx.Response(200, content=lines(), headers={"content-type": "text/event-stream"})

    def _bill(self, action, body):
        self.billed.append((action, body))
        attempt = {"attempt_id": body["attempt_id"]}
        if action == "settle":
            return httpx.Response(200, json={**attempt, "charged_nanos": "900"})
        if action == "reject":
            return httpx.Response(200, json={**attempt, "state": "released"})
        if not self.credit:
            return httpx.Response(402, json={"detail": "insufficient credit"})
        family = bedrock_models.MODELS[body["upstream_model"]].family
        version = {"ergo": "ergo-v1-", "kimi": "kimi-v1-"}.get(family, "aggregate-v1-")
        hold = {"price_version": version + "0" * 64, "reserved_nanos": "1000"}
        if self.budget:
            hold["authorized_max_completion_tokens"] = self.budget
        return httpx.Response(200, json={**attempt, "model": body["requested_model"], **hold})

    def _reply(self, body):
        """A model that calls the reader's own function once, and then answers in words."""
        offered = {tool["function"]["name"] for tool in body.get("tools") or ()}
        if "get_weather" in offered and body["messages"][-1]["role"] != "tool":
            arguments = '{"city": "Paris"}' if self.end == "stop" else '{"city": "Par'
            said = {"function": {"name": "get_weather", "arguments": arguments}}
            deltas = [{"tool_calls": [{"index": 0, "id": "call_1", "type": "function", **said}]}]
            end = "tool_calls"
        else:
            deltas, end = [{"content": piece} for piece in self.words], "stop"
        if self.thought:
            deltas.insert(0, {"reasoning_content": self.thought})
        frame = {"id": "r1", "object": "chat.completion.chunk", "model": body["model"]}
        for delta in deltas:
            yield {**frame, "choices": [{"index": 0, "delta": delta}]}
        end = end if self.end == "stop" else self.end
        yield {**frame, "choices": [{"index": 0, "delta": {}, "finish_reason": end}]}
        usage = {
            "prompt_tokens": 20,
            "completion_tokens": 5,
            "total_tokens": 25,
            "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
            "completion_tokens_details": {"reasoning_tokens": 0},
        }
        yield {**frame, "choices": [], "usage": usage}


_CLIENT, _TRANSPORT = httpx.AsyncClient, httpx.AsyncHTTPTransport


@pytest.fixture
def core(engine, db, make, monkeypatch, tmp_path):
    """A deployment with managed inference on, and one customer with a key."""
    secrets = {"BEDROCK_API_KEY_FILE": "key", "MANAGED_BILLING_BRIDGE_SECRET_FILE": "a" * 64}
    for name, secret in secrets.items():
        (tmp_path / name).write_text(secret)
        monkeypatch.setenv(name, str(tmp_path / name))
    store = _Redis()
    threading.Thread(target=store.serve_forever, args=(0.05,), daemon=True).start()
    address = f"redis://127.0.0.1:{store.server_address[1]}/0"
    settings = {
        "REDIS_URL": address,
        "OPENAI_COMPAT_ENABLED": "true",
        "ANTHROPIC_COMPAT_ENABLED": "true",
        "INFERENCE_USAGE_PERSISTENCE": "1",
        "BEDROCK_ENABLED": "true",
        "BEDROCK_BASE_URL": "https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1",
        "MANAGED_BILLING_TRANSPORT_ENABLED": "true",
        "MANAGED_BILLING_ROUTING_ENABLED": "true",
        "MANAGED_BILLING_BRIDGE_URL": f"https://{BILLING}",
        "PROJECT_DAVID_CREDENTIAL_KEY": Fernet.generate_key().decode(),
        "PROJECT_DAVID_PROVIDER_KEY_HMAC_KEY": "ab" * 32,
        **{f"{name}_BASE_URL": f"https://{host}/v1" for host, name in HOSTS.items()},
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    # Every request checks a key: a hash of few rounds keeps that from taking the test's time.
    quick = CryptContext(schemes=["bcrypt"], bcrypt__rounds=4)
    monkeypatch.setattr("projectdavid_orm.projectdavid_orm.models.pwd_context", quick)
    monkeypatch.setattr(
        dependencies, "redis_pool", aioredis.ConnectionPool.from_url(address, decode_responses=True)
    )
    beyond = Beyond()
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **given: _CLIENT(*args, **{**given, "transport": beyond}),
    )
    monkeypatch.setattr(unified_async_client, "_ACTIVE_CLIENTS", {})
    parser = importlib.import_module("test_tool_history").FC_PARSER
    monkeypatch.setitem(sys.modules, "fc_parser", parser)
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    owner = make.user()
    monkeypatch.setenv("ENTITIES_BASE_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("ENTITIES_API_KEY", ApiKeyService(db).create_key(owner.id)[0])
    try:
        yield SimpleNamespace(beyond=beyond, store=store, owner=owner, db=db)
    finally:
        server.should_exit = True
        thread.join(10)
        store.shutdown()


# --- the documents ----------------------------------------------------------------------------------

REPO = Path(__file__).resolve().parents[2]


def read(document):
    return (REPO / document).read_text(encoding="utf-8")


def examples(document):
    """The examples of a document in its order: the language of each, and its text."""
    return re.findall(r"^```(\w+)\n(.*?)^```$", read(document), re.M | re.S)


def prose(document):
    """A document's text on one line, so that a sentence is found wherever its lines end."""
    return " ".join(read(document).split())


def table(document, head):
    """The rows of the table whose first line begins with ``head``, each a list of its cells."""
    lines = iter(read(document).replace("`", "").splitlines())
    next(line for line in lines if line.startswith(f"| {head} |"))
    next(lines)
    rows = itertools.takewhile(lambda line: line.startswith("|"), lines)
    return [[cell.strip() for cell in row[1:-1].split("|")] for row in rows]


def play(document, folder, capsys):
    """Run a document's examples as its reader does, each on top of the ones before, and give back
    what every one of them printed."""
    names, said = {}, []
    for number, (language, text) in enumerate(examples(document), 1):
        if "client.mcp" in text:
            continue  # a person's sign-in at an MCP server has its proofs in test_mcp_sign_in.py
        if language == "python":
            capsys.readouterr()
            exec(compile(text, f"{document}, example {number}", "exec"), names)
            said.append(capsys.readouterr().out)
        elif language == "bash" and "curl" in text:
            # An answer that is an error counts as a failure of the example.
            text = 'curl() { command curl --fail-with-body "$@"; }\n' + text
            key = {"PROVIDER_KEY_ID": names["key"].id} if "key" in names else {}
            ran = subprocess.run(
                ["bash", "-euo", "pipefail", "-c", text],
                env={**os.environ, **key, "NO_PROXY": "127.0.0.1"},
                cwd=folder,
                capture_output=True,
                text=True,
                timeout=60,
            )
            assert ran.returncode == 0, (number, ran.stdout, ran.stderr)
            said.append(ran.stdout)
    return said


@pytest.fixture
def reader(core, make, db, monkeypatch, tmp_path):
    """Somebody who follows the documents: the settings that they ask for and a picture."""
    monkeypatch.chdir(tmp_path)
    Image.new("RGB", (8, 8)).save("chart.png")
    monkeypatch.setattr("dotenv.load_dotenv", lambda: False)
    admin = ApiKeyService(db).create_key(make.user(is_admin=True).id)[0]
    settings = {
        "ADMIN_API_KEY": admin,
        "PROJECT_DAVID_PLATFORM_ADMIN_KEY": admin,
        "USER_API_KEY": os.environ["ENTITIES_API_KEY"],
        "PROJECT_DAVID_PLATFORM_USER_KEY": os.environ["ENTITIES_API_KEY"],
        "PROJECT_DAVID_PLATFORM_BASE_URL": os.environ["ENTITIES_BASE_URL"],
        "TOGETHER_API_KEY": "tk-1",
        "DEEPSEEK_API_KEY": "dk-1",
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    library = logging.getLogger("projectdavid")
    level = library.level
    yield SimpleNamespace(folder=tmp_path, db=db)
    library.setLevel(level)  # an example changes it


@pytest.mark.invariant("INV-INF-32")
@pytest.mark.parametrize("document", DOCUMENTS)
def test_the_examples_run_as_they_stand(reader, document, capsys):
    """Nothing in them raises, and every Run that they make is answered."""
    play(document, reader.folder, capsys)
    runs = [run.status.value for run in reader.db.query(Run)]
    assert runs == ["completed"] * DOCUMENTS[document]


# --- what the reference says ------------------------------------------------------------------------


class Caller:
    """A customer's program that reads Core's answers without the SDK."""

    def __init__(self, core):
        self.beyond, self.db, self.sdk = core.beyond, core.db, projectdavid.Entity()
        self.key = self.register("together-ai")

    def register(self, provider):
        return self.sdk.provider_keys.create(provider=provider, api_key="registered").id

    def run(self, model, **assistant):
        """The request that executes a new Run on ``model``."""
        guide = self.sdk.assistants.create_assistant(name="Guide", model=model, **assistant)
        thread = self.sdk.threads.create_thread()
        both = {"thread_id": thread.id, "assistant_id": guide.id}
        asked = self.sdk.messages.create_message(role="user", content="How is Paris?", **both)
        run = self.sdk.runs.create_run(**both)
        own = {"provider_key_id": self.key} if model == OWN else {}
        return {"model": model, "message_id": asked.id, "run_id": run.id, **both, **own}

    def send(self, request, key=None):
        """The status of Core's answer, and its frames or the one object."""
        answer = httpx.post(
            f"{os.environ['ENTITIES_BASE_URL']}/v1/completions",
            json=request,
            headers={"X-API-Key": os.environ["ENTITIES_API_KEY"] if key is None else key},
            timeout=30,
            trust_env=False,
        )
        if not answer.headers["content-type"].startswith("text/event-stream"):
            return answer.status_code, answer.json()
        lines = answer.text.splitlines()
        assert lines[-2] == "data: [DONE]"
        return 200, [json.loads(line[6:]) for line in lines if line.startswith("data: {")]

    def compatible(self, model):
        """What the route answers that speaks OpenAI's Chat Completions."""
        answer = httpx.post(
            f"{os.environ['ENTITIES_BASE_URL']}/v1/chat/completions",
            json={"model": model, "messages": [{"role": "user", "content": "How is Paris?"}]},
            headers={"Authorization": f"Bearer {os.environ['ENTITIES_API_KEY']}"},
            timeout=30,
            trust_env=False,
        )
        assert answer.status_code == 200, answer.text
        return answer.json()

    def ended(self, request):
        self.db.expire_all()
        return self.db.get(Run, request["run_id"])


@pytest.fixture
def caller(core):
    return Caller(core)


#: A function of the caller's own, which the stand-in model calls.
WEATHER = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "The weather in a city now.",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}},
    },
}


@pytest.mark.invariant("INV-INF-32")
def test_the_tables_of_models_are_the_registry():
    """The page's, for a caller, and the data model's, for whoever works on the accounting."""
    page, record = [], []
    for upstream, model in bedrock_models.MODELS.items():
        efforts, sent = model.supported_reasoning_efforts, model.reasoning_effort
        window, longest = f"{model.context_window:,}", f"{model.completion_cap:,}"
        images, stop, reuse = (
            "yes" if each else "no" for each in (model.vision, model.stop, model.prompt_reuse)
        )
        effort = f"yours, else {sent}" if efforts else f"{sent}, fixed" if sent else "none"
        sampling = "0 to 1" if model.sampling else "set by the model"
        if model.public:
            row = [model.public_id, window, longest, images, effort, stop, sampling]
            page.append(row)
        effort = f"caller's, six levels, default {sent}" if efforts else f"sent {sent}"
        assert len(efforts) in (0, 6)
        region = model.runtime_region or "configured"
        row = [model.public_id or "none (private)", upstream, longest, window, images]
        record.append([*row, effort if sent else "none", reuse, stop, region])
    assert sorted(table(REFERENCE, "Model")) == sorted(page)
    assert sorted(table(DATA_MODEL, "Public id")) == sorted(record)


#: A model of each kind that the table of keys names.
SAMPLES = {
    "projectdavid/…": ERGO,
    "hyperbolic/…": "hyperbolic/openai/gpt-oss-120b",
    "together-ai/…": OWN,
    "deepseek-ai/…": "deepseek-ai/deepseek-flash",
    "ollama/…": "ollama/qwen3:4b",
    "vllm/…": "vllm/Qwen/Qwen3-4B",
}
#: What the table says of a kind of key, as the status of a Run with it.
KEYS = {
    "refused": 422,
    "required": 200,
    "use this": 200,
    "taken from older programs; not both": 200,
    "not used": 200,
}


@pytest.mark.invariant("INV-INF-32")
@pytest.mark.parametrize("names", SAMPLES)
def test_a_model_takes_the_keys_that_the_table_says(caller, names):
    """A registered key and one in the request, each by itself, then both, then none; and the
    model's host gets the caller's key, or the operator's, or none. The table has every provider
    that Core knows."""
    rows = {name: row for row in table(REFERENCE, "Models") for name in row[0].split(", ")}
    known = {f"{prefix}…" for prefix in TOP_LEVEL_ROUTING_MAP} - {"bedrock/…"}
    assert set(rows) == set(SAMPLES) == known | {"projectdavid/…"}
    row = rows[names]
    provider = names.split("/")[0]
    registered = provider in ("hyperbolic", "together-ai", "deepseek-ai")
    request = {"model": SAMPLES[names]}
    both = {
        "provider_key_id": caller.register(provider if registered else "together-ai"),
        "api_key": "direct",
    }

    def status(given):
        run = {**caller.run(ERGO), **request, **given}
        answer = caller.send(run)
        assert answer[0] != 200 or caller.ended(run).status.value == "completed"
        return answer[0]

    for name, said in zip(both, row[1:]):
        assert status({name: both[name]}) == KEYS[said]
        if KEYS[said] == 200:
            sent = caller.beyond.asked[-1].headers.get("authorization")
            key = {"provider_key_id": "registered", "api_key": "direct"}[name]
            assert sent == (None if said == "not used" else f"Bearer {key}")
    assert status(both) == 422
    if "required" in row:
        assert status({}) == 422
    if not registered:
        assert status({}) == 200
        sent = caller.beyond.asked[-1].headers.get("authorization")
        assert sent == ("Bearer key" if provider == "projectdavid" else None)


@pytest.mark.invariant("INV-INF-32")
def test_a_request_that_is_refused_gets_the_status_of_the_table(caller, db, monkeypatch):
    run, other = caller.run(OWN), caller.run(OWN)
    managed, unread = caller.run(ERGO), caller.run(OWN)
    owner = db.query(Run).first().user_id
    reading = ApiKeyService(db).create_key(owner, key_prefix="ro_")[0]
    refused = {
        "401": [caller.send(run, key=""), caller.send(run, key="ea_unknown")],
        "403": [
            caller.send(run, key=reading),
            caller.send({**run, "thread_id": other["thread_id"]}),
            caller.send({**run, "assistant_id": other["assistant_id"]}),
        ],
        "404": [
            caller.send({**run, "run_id": "run_none"}),
            caller.send({**run, "provider_key_id": "pkey_none"}),
        ],
        "422": [
            caller.send({**run, "model": "gpt-oss-120b"}),
            caller.send({**run, "reasoning_effort": "huge"}),
            caller.send({**run, "api_key": "direct"}),
        ],
    }
    assert caller.send(run)[0] == 200
    refused["409"] = [caller.send(run)]
    monkeypatch.setenv("MANAGED_BILLING_ROUTING_ENABLED", "false")
    monkeypatch.delenv("PROJECT_DAVID_CREDENTIAL_KEY")
    refused["503"] = [caller.send(managed), caller.send(unread)]
    for status, answers in refused.items():
        assert {str(answer[0]) for answer in answers} == {status}, answers
    assert [row[0] for row in table(REFERENCE, "Status")] == sorted(refused)
    page = read(REFERENCE)
    for words in (refused["503"][0], refused["404"][1]):
        assert f"`{words[1]['detail']}`" in page


#: How each row of the table of failures comes about: the model, and what stands outside says.
TOO_LONG = "This model's maximum context length is 262144 tokens."
BEDROCK = {"type": "invalid_request_error", "code": "validation_error", "param": None}
FAILURES = {
    "Insufficient available credit for this request.": [(ERGO, {"credit": False})],
    "This conversation exceeds the model's context window.": [
        (OWN, {"status": 400, "refusal": {"code": "context_length_exceeded"}}),
        (ERGO, {"status": 400, "refusal": {**BEDROCK, "message": TOO_LONG}}),
    ],
    "The model reached its output token limit before completing the answer.": [
        (ERGO, {"end": "length"}),
        ("projectdavid/kimi-k3.1", {"end": "length"}),
    ],
    "The model finished its turn without an answer or a tool call.": [
        (OWN, {"end": "length"}),
        (OWN, {"words": ()}),
    ],
    "Provider configuration error.": [(OWN, {"status": status}) for status in (401, 403, 404)],
    "The account of your provider key has no balance left.": [(OWN, {"status": 402})],
    "Stream error: the run was stopped by an internal error.": [
        *((OWN, {"status": status}) for status in (429, 500)),
        *((ERGO, {"status": status}) for status in (429, 503)),
    ],
}


@pytest.mark.invariant("INV-INF-32", "INV-RUN-17")
@pytest.mark.parametrize("words", FAILURES)
def test_a_failed_run_says_what_the_table_says(caller, words):
    """The same words and code in a stream and without one, and the Run keeps what failed it."""
    rows = table(REFERENCE, "code")
    assert [row[1] for row in rows] == list(FAILURES)
    [[code, *_]] = [row for row in rows if row[1] == words]
    codes = set()
    for model, outside in FAILURES[words]:
        vars(caller.beyond).update({"status": 200, "refusal": {}, "end": "stop", **outside})
        # A function call is what is cut off; the other failures need none.
        tools = [WEATHER] if "end" in outside else []
        streamed, whole = (caller.run(model, tools=tools) for _ in range(2))
        _, frames = caller.send(streamed)
        status, answer = caller.send({**whole, "stream": False})
        error = frames[-1]
        assert error["type"] == "error" and words in error["content"]
        assert status == (402 if code == "insufficient_credit" else 500)
        assert answer == {"detail": error["content"], **_only(error, "code")}
        codes.add(error.get("code", "none"))
        for run in (streamed, whole):
            ended = caller.ended(run)
            assert ended.status.value == "failed"
            assert (RUN_FAILED if error["content"] == STREAM_FAILED else words) in ended.last_error
    assert codes == set(code.split(", or "))


def _only(frame, name):
    return {name: frame[name]} if name in frame else {}


@pytest.mark.invariant("INV-INF-32", "INV-RUN-17")
def test_a_failure_before_the_run_begins_looks_the_same(caller, monkeypatch):
    """Where the assistant cannot be read nothing has begun: the stream tells of it in the form of the
    table, and the same request is answered when it is sent again."""
    request = caller.run(OWN)
    with monkeypatch.context() as broken:
        broken.setattr(OrchestratorCore, "_ensure_config_loaded", _out_of_order)
        _, [error] = caller.send(request)  # it ends with [DONE], as every stream does
    assert (error["type"], error["run_id"]) == ("error", request["run_id"])
    [[code, *_]] = [row for row in table(REFERENCE, "code") if row[1] in error["content"]]
    assert (code, error.get("code")) == ("none", None)
    assert "A Run that is still `queued` has not begun" in read(REFERENCE)
    assert caller.ended(request).status.value == "queued"
    _, frames = caller.send(request)
    assert frames[-1]["status"] == "complete"


async def _out_of_order(self):
    raise RuntimeError("the cache is out of order")


@pytest.mark.invariant("INV-INF-32", "INV-RUN-17")
@pytest.mark.parametrize("model", [OWN, *sorted(bedrock_models.PUBLIC_MODEL_IDS)])
def test_a_reply_that_reaches_its_limit_ends_with_the_words_it_has(caller, model):
    """Whoever serves the model (GAP-274). The compatible routes say so, as their APIs do."""
    caller.beyond.end = "length"
    run = caller.run(model)
    _, frames = caller.send(run)
    assert [frame["content"] for frame in frames if frame["type"] == "content"] == ["It is ", "mild."]
    assert (frames[-1]["type"], frames[-1].get("status")) == ("status", "complete")
    assert caller.ended(run).status.value == "completed"
    if model != OWN:
        assert caller.compatible(model)["choices"][0]["finish_reason"] == "length"


@pytest.mark.invariant("INV-INF-32")
def test_the_stream_and_the_sdk_say_what_the_table_says(caller):
    """Runs that answer, call a function, fail and are cancelled bring every type of the table and no
    other, and the SDK makes of each type what the table names."""
    rows = {row[0]: row[1:] for row in table(REFERENCE, "type")}
    beyond, stream = caller.beyond, caller.sdk.synchronous_inference_stream
    seen, statuses = {}, set()

    def read(way, **assistant):
        request = caller.run(OWN, **assistant)
        model = request.pop("model")
        stream.setup(**request)
        return getattr(stream, way)(model=model)

    beyond.thought = "Hm. "
    for outside, assistant in (({}, {}), ({}, {"tools": [WEATHER]}), ({"status": 500}, {})):
        vars(beyond).update(outside)
        types = {}
        for chunk in read("stream_chunks", **assistant):
            statuses |= {chunk["status"]} if chunk["type"] == "status" else set()
            if rows[chunk["type"]][0] == "stream_chunks only":
                seen[chunk["type"]] = "stream_chunks only"
            else:
                types[chunk["type"]] = None
        events = dict.fromkeys(type(event).__name__ for event in read("stream_events", **assistant))
        seen.update(zip(types, events, strict=True))
    assert seen == {kind: said.split(" with ")[0] for kind, (said, _) in rows.items()}

    beyond.status, beyond.pause = 200, 20  # the model stops before the end of its reply
    for chunk in read("stream_chunks"):
        if chunk["type"] == "reasoning":
            caller.sdk.runs.cancel_run(chunk["run_id"])
    assert chunk["type"] == "status"
    statuses.add(chunk["status"])
    assert statuses == {"started", "processing", "complete", "cancelled"}
    assert statuses == set(re.findall(r"`(\w+)`", _row(REFERENCE, "| `status` |").split("|")[3]))


def _row(document, start):
    return next(line for line in read(document).splitlines() if line.startswith(start))


@pytest.mark.invariant("INV-INF-32")
def test_the_numbers_are_the_ones_in_the_code():
    vision, said = managed_vision, prose(REFERENCE)
    single = StatelessCompletionRequest.model_json_schema()["properties"]
    longest, [messages, _] = single["max_tokens"], single["messages"]["anyOf"]
    pause = _ExecutionStreamingResponse.heartbeat_interval
    kimi = bedrock_models.managed_model("projectdavid/kimi-k3.1").supported_reasoning_efforts
    for sentence in (
        f"up to {messages['maxItems']} `messages`, and `max_tokens` up to {longest['maximum']:,} "
        f"({longest['default']} if you say nothing)",
        f"at most {vision.MAX_IMAGES} in a request, {vision.MAX_IMAGE_BYTES >> 20} MiB each, "
        f"{vision.MAX_TOTAL_BYTES >> 20} MiB together, {vision.MAX_PIXELS // 10**6} million pixels "
        f"and {vision.MAX_DIMENSION:,} pixels a side",
        f"adds {vision.ESTIMATED_TOKENS_PER_IMAGE:,} for each image and "
        f"{vision.INPUT_TOKEN_TEMPLATE_OVERHEAD:,} on top",
        f"`: keepalive`, comes every {pause:g} seconds",
        ", ".join(f"`{effort}`" for effort in kimi[:-1]) + f" or `{kimi[-1]}`",
    ):
        assert sentence in said


@pytest.mark.invariant("INV-INF-32")
def test_the_settings_are_the_ones_that_the_code_reads():
    code = Path(bedrock_models.__file__).parents[1]
    source = "".join(file.read_text(encoding="utf-8") for file in code.rglob("*.py"))
    named = {name for row in table(REFERENCE, "Setting") for name in row[0].split(", ")}
    assert set(re.findall(r'"((?:BEDROCK|MANAGED_BILLING)_\w+)"', source)) <= named
    assert {name for name in named if f'"{name}"' not in source} == set()
    [example] = [yaml.safe_load(text) for language, text in examples(REFERENCE) if language == "yaml"]
    api = example["services"].pop("api")
    assert example["services"] == {} and api["secrets"] == list(example["secrets"])
    assert api["environment"]["BEDROCK_API_KEY_FILE"] == f"/run/secrets/{api['secrets'][0]}"


#: The documents that a release carries or that stand at the top of the repository.
SHIPPED = sorted(
    str(path.relative_to(REPO))
    for folder in ("", "apps/core", "apps/core/docs", "packages/*", "tools/**")
    for path in (REPO / folder if "*" not in folder else REPO).glob(
        "*.md" if "*" not in folder else f"{folder}/*.md"
    )
)


@pytest.mark.invariant("INV-INF-32")
def test_no_document_names_a_model_a_tool_or_an_event_that_does_not_exist():
    assert set(DOCUMENTS) <= set(SHIPPED)
    selector = InferenceProviderSelector(InferenceArbiter(redis=aioredis.Redis()))
    for document in SHIPPED:
        text = read(document)
        for name in re.findall(r'\bmodel\\?"?\s*[=:]\s*\\?"([^"\\{]+)', text, re.I):
            managed = bedrock_models.resolve_managed_model_id(name)
            assert managed or not name.startswith("projectdavid/"), (document, name)
            selector.select_provider(managed or name)  # it raises for a name that nobody serves
        for name in re.findall(r'^\s*\{"type": "(\w+)"\},?$', text, re.M):
            assert name in PLATFORM_TOOL_MAP, (document, name)
        if document in DOCUMENTS:
            for name in re.findall(r"\b([A-Z]\w+Event)\b", text):
                assert hasattr(projectdavid, name) or hasattr(projectdavid.events, name), name
    assert "\n".join(PLATFORM_TOOL_MAP) in read(SDK_README)


@pytest.mark.invariant("INV-INF-32")
@pytest.mark.parametrize("document", DOCUMENTS)
def test_the_links_lead_somewhere(document):
    """Also the ones from a package's page, which name a file of this repository on GitHub."""
    own = "https://github.com/project-david-ai/projectdavid-monorepo/blob/main/"
    words = re.sub(r"^```.*?^```$", "", read(document), flags=re.M | re.S)
    for link in re.findall(r"\]\(([^)\s]+)\)", words):
        if re.match(r"https?:|mailto:", link) and not link.startswith(own):
            continue
        file, _, heading = link.partition("#")
        home = REPO if link.startswith(own) else (REPO / document).parent
        target = home / file.removeprefix(own) if file else REPO / document
        assert target.exists(), link
        if heading:
            heads = re.findall(r"^#+ (.+)$", target.read_text(encoding="utf-8"), re.M)
            anchors = {re.sub(r"[^\w\- ]", "", head.lower()).replace(" ", "-") for head in heads}
            assert heading in anchors, link
