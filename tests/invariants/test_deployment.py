"""How a release reaches the host of production and how it comes back: INV-ARC-21.

The deployments themselves are the scenarios of the tooling's own tests, played here on the code
under test. Beside them stand the checks that a release brings along for its deployment
(``cli/deployment.py``): what a restart would cut off, which stores the new API reaches, and the
question that a customer's program asks.
"""

import importlib
import importlib.util
import json
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml
from conftest import REPO_ROOT, new_id
from projectdavid.events import CodeExecutionGeneratedFileEvent, CodeExecutionOutputEvent
from projectdavid_orm import InferenceUsageAttempt, VectorStore, VectorStoreFile
from src.api.entities_api.cli import deployment

sys.path.insert(0, str(REPO_ROOT / "tools/tests"))
try:
    scenarios = importlib.import_module("test_core_deployment_scenarios")
finally:
    sys.path.remove(str(REPO_ROOT / "tools/tests"))

CASES = [
    (case, name)
    for case in ("DeploymentScenarios", "WorkflowScenarios")
    for name in unittest.defaultTestLoader.getTestCaseNames(getattr(scenarios, case))
]
KEY = "a-key-that-no-answer-holds"
CUSTOMER = "words of a customer"


@pytest.mark.invariant("INV-ARC-21")
@pytest.mark.parametrize("case, name", CASES, ids=[name for _, name in CASES])
def test_a_deployment(case, name, code_root, monkeypatch):
    program = code_root / "tools/deploy/core-production.py"
    spec = importlib.util.spec_from_file_location("core_production", program)
    host = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(host)
    monkeypatch.setattr(scenarios, "host", host)
    monkeypatch.setattr(scenarios, "ROOT", code_root)
    result = unittest.TestResult()
    getattr(scenarios, case)(name).run(result)
    assert not [text for _, text in (*result.failures, *result.errors)], name
    if result.skipped:
        pytest.skip(result.skipped[0][1])


# --- what a release brings along for the host's other services ----------------------------------------


@pytest.mark.invariant("INV-ARC-21")
def test_a_release_brings_its_definitions_for_the_named_services_alone(code_root, tmp_path):
    """From what the API's image carries and nothing else, as it runs there: a program of its own."""
    platform = code_root / "packages/platform"
    rules = json.loads((code_root / "tools/ci/core_components.json").read_text())
    for name in rules["components"]["api"]["carries"]:
        carried = tmp_path / "carried" / Path(code_root / name).relative_to(platform)
        carried.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(code_root / name, carried)
    # The stack of an operator who took no definition for a while, with a file of an earlier release.
    runtime = tmp_path / "runtime"
    (runtime / "docker/nginx").mkdir(parents=True)
    (runtime / "docker/otel").mkdir()
    (runtime / "docker/otel/otel-config.yaml").write_text("receivers: {}\n")
    earlier = platform / "tests/fixtures/nginx-shipped-open.conf"
    shutil.copyfile(earlier, runtime / "docker/nginx/nginx.conf")
    stack = yaml.safe_load((platform / "projectdavid_platform/docker-compose.yml").read_text())
    for service in stack["services"].values():
        for later in ("logging", "mem_limit", "labels"):
            service.pop(later, None)
    settings = [
        s for s in stack["services"]["api"]["environment"] if "INGESTION_QUERY_URL" not in s
    ]
    stack["services"]["api"]["environment"] = [*settings, f"OF_ITS_OPERATOR={KEY}"]
    own = yaml.safe_dump(stack)
    (runtime / "docker-compose.yml").write_text(own)

    done = subprocess.run(
        [
            *(sys.executable, "-m", "projectdavid_platform.runtime_deployment", str(runtime)),
            *("--services", "nginx"),
        ],
        env={"PYTHONPATH": str(tmp_path / "carried"), "PYTHONDONTWRITEBYTECODE": "1"},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0 and KEY not in done.stdout, done.stderr
    said = json.loads(done.stdout)
    assert set(said["taken"]) == {"nginx"} and {"mem_limit", "volumes"} <= set(
        said["taken"]["nginx"]
    )
    # What it does not take is the operator's to take, by name.
    assert {"logging", "mem_limit", "environment INGESTION_QUERY_URL"} <= set(said["left"]["api"])
    added = yaml.safe_load((runtime / ".projectdavid-reconciled.yml").read_text())
    assert set(added) == {"services"} and set(added["services"]) == {"nginx"}
    mounted = added["services"]["nginx"]["volumes"][0].split(":")[0]
    shipped = (platform / "projectdavid_platform/docker/nginx/nginx.conf").read_text()
    assert (runtime / mounted).read_text().endswith(shipped)
    assert (runtime / "docker-compose.yml").read_text() == own


# --- what a restart would cut off ----------------------------------------------------------------


@pytest.mark.invariant("INV-ARC-21")
def test_work_in_flight_is_what_somebody_waits_for_now(db, make):
    now = int(time.time())
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)

    def run(status, seen=None):
        row = make.run(owner, thread, assistant, status=status)
        row.meta_data = {"execution_claim": {"holder": "x", "seen_at": seen}} if seen else {}

    def request(status, seconds, run_id=None):
        db.add(
            InferenceUsageAttempt(
                attempt_id=new_id("attempt"),
                owner_user_id=owner.id,
                provider="openai",
                requested_model="m",
                run_id=run_id,
                transport_status=status,
                authority="unavailable",
                created_at_us=(now - seconds) * 1_000_000,
                finished_at_us=now * 1_000_000 if status == "completed" else None,
            )
        )

    def document(lease):
        db.add(
            VectorStoreFile(
                id=new_id("vsf"),
                vector_store_id=store.id,
                file_name="a file",
                file_path="a path",
                lease_expires_at=lease,
            )
        )

    store = VectorStore(
        id=new_id("vs"),
        name="s",
        user_id=owner.id,
        collection_name=new_id("c"),
        vector_size=8,
        distance_metric="COSINE",
        status="active",
    )
    db.add(store)
    db.commit()
    assert deployment.in_flight(now) == {"runs": 0, "requests": 0, "documents": 0}

    run("in_progress", seen=now - 5)
    run("in_progress", seen=now)
    run("in_progress", seen=now - 86400)  # its worker is gone, and the next one takes it up
    run("queued")  # nobody works on it, and a later worker will
    run("completed", seen=now - 5)
    request("streaming", 5)
    request("streaming", 86400)  # whoever asked went away long ago
    request("completed", 5)
    request("streaming", 5, run_id=make.run(owner, thread, assistant).id)  # counted by its Run
    document(now + 60)
    document(now - 60)
    document(None)
    db.commit()
    assert deployment.in_flight(now) == {"runs": 2, "requests": 1, "documents": 1}


# --- which stores the new API reaches --------------------------------------------------------------


def answer(capsys, *arguments):
    """What the program says and how it ends: one line of JSON, and nothing else."""
    try:
        status = deployment.main(arguments)
    finally:  # as its own process it would end here
        deployment.logging.disable(deployment.logging.NOTSET)
        deployment.signal.alarm(0)
    said = capsys.readouterr()
    assert said.err == "" and said.out.count("\n") == 1
    assert KEY not in said.out and CUSTOMER not in said.out
    return status, json.loads(said.out)


@pytest.mark.invariant("INV-ARC-21")
@pytest.mark.parametrize("lost", [None, "database", "redis", "qdrant"])
def test_a_store_that_the_new_api_does_not_reach_is_named(monkeypatch, engine, capsys, lost):
    import qdrant_client
    import redis
    from src.api.entities_api.db import database

    def reached(store, *_, **settings):
        if store == lost:
            raise ConnectionError(f"{settings} {KEY}")

    class Store:
        def __init__(self, name):
            self.name = name

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def connect(self):
            reached(self.name)
            return engine.connect()

        def ping(self):
            reached(self.name)

        get_collections = ping

    monkeypatch.setenv("REDIS_URL", f"redis://:{KEY}@redis:6379")
    monkeypatch.setenv("QDRANT_URL", "http://qdrant:6333")
    monkeypatch.setattr(database, "engine", Store("database"))
    monkeypatch.setattr(redis.Redis, "from_url", lambda *_, **__: Store("redis"))
    monkeypatch.setattr(qdrant_client, "QdrantClient", lambda **_: Store("qdrant"))
    status, said = answer(capsys, "connections")
    assert said == {store: store != lost for store in ("database", "redis", "qdrant")}
    assert status == (lost is not None)


# --- the question of a customer's program ------------------------------------------------------------


class Platform:
    """The platform behind its public address, as the SDK and a browser meet it."""

    def __init__(self, **faults):
        self.faults, self.runs_made, self.left = faults, 0, set()
        self.written = None

        def make(kind):
            def made(*_, **said):
                row = SimpleNamespace(id=f"{kind}_{len(self.left)}")
                self.left.add(row.id)
                if "content" in said:
                    self.written = said["content"].partition('write_text("')[2].partition('"')[0]
                return row

            return made

        def gone(name, **_):
            self.left.discard(name)
            if self.faults.get("cleaning"):
                raise RuntimeError(CUSTOMER)

        self.assistants = SimpleNamespace(create_assistant=make("asst"), delete_assistant=gone)
        self.threads = SimpleNamespace(create_thread=make("thread"), delete_thread=gone)
        self.messages = SimpleNamespace(
            create_message=lambda **said: make("msg")(**said) and SimpleNamespace(id="msg")
        )
        self.files = SimpleNamespace(delete_file=gone)
        self.runs = SimpleNamespace(create_run=self.create_run, retrieve_run=self.retrieve_run)
        self.synchronous_inference_stream = SimpleNamespace(
            setup=lambda **_: None, stream_events=self.stream
        )

    def create_run(self, **_):
        self.runs_made += 1
        return SimpleNamespace(id="run")

    def retrieve_run(self, _):
        return SimpleNamespace(status=self.faults.get("status", "completed"))

    def stream(self, model):
        if self.runs_made <= self.faults.get("busy", 0):
            request = httpx.Request("POST", f"https://api.example/{CUSTOMER}")
            response = httpx.Response(429, request=request, text=f"{CUSTOMER} {KEY}")
            raise httpx.HTTPStatusError(CUSTOMER, request=request, response=response)
        import hashlib

        read = self.faults.get("read", self.written)
        yield SimpleNamespace(content="a word of the model")
        yield CodeExecutionOutputEvent("run", "written\n")
        yield CodeExecutionOutputEvent("run", hashlib.sha256(read.encode()).hexdigest() + "\n")
        if self.faults.get("file", True):
            self.left.add("file_1")
            yield CodeExecutionGeneratedFileEvent(
                "run", deployment.NOTE, "file_1", "text/plain", "https://files.example/signed"
            )

    def get(self, address, **_):
        if address == "https://files.example/signed":
            return httpx.Response(200, text=self.faults.get("download", self.written))
        if address.endswith("/v1/health"):
            return httpx.Response(200, json={"database": self.faults.get("healthy", True)})
        assert address == "https://api.example/v1/assistants"
        return httpx.Response(self.faults.get("without_a_key", 401), json={})


@pytest.fixture
def ask(monkeypatch, capsys):
    """Ask a platform with these faults: how the program ends, what it says, and the platform."""

    def asked(attempts=1, **faults):
        import projectdavid

        platform = Platform(**faults)
        given = {}
        monkeypatch.setattr(
            projectdavid, "Entity", lambda **settings: given.update(settings) or platform
        )
        monkeypatch.setattr(httpx, "get", platform.get)
        monkeypatch.setattr(deployment, "PAUSE_SECONDS", 0)
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(readline=lambda: f"{KEY}\n"))
        status, said = answer(
            capsys,
            *("acceptance", "--address", "https://api.example/", "--model", "a-model"),
            *("--attempts", str(attempts)),
        )
        if given:
            assert given == {"base_url": "https://api.example", "api_key": KEY}
        return status, said, platform

    return asked


@pytest.mark.invariant("INV-ARC-21")
def test_a_release_is_asked_for_what_a_customer_does(ask):
    status, said, platform = ask()
    assert (status, said["attempts"]) == (0, 1)
    assert platform.runs_made == 1 and len(platform.written) == 32
    # Nothing of the question stays in the account that asked.
    assert platform.left - {"msg_2"} == set()


@pytest.mark.invariant("INV-ARC-21")
@pytest.mark.parametrize(
    "fault, reason",
    [
        ({"healthy": False}, "the public address is not healthy"),
        ({"without_a_key": 200}, "a request without a key was not refused"),
        ({"status": "failed"}, "the Run did not complete"),
        ({"read": "another file"}, "the second call did not read the file of the first"),
        ({"file": False}, "the file of the code interpreter did not come back"),
        ({"download": "<Error/>"}, "the download of the file is not what was written"),
        ({"busy": 1}, "HTTPStatusError 429"),
    ],
)
def test_a_release_that_does_not_do_it_is_not_accepted(ask, fault, reason):
    status, said, platform = ask(**fault, cleaning=True)
    assert (status, said) == (1, {"failed": reason})
    assert platform.left - {"msg_2"} == set()


@pytest.mark.invariant("INV-ARC-21")
def test_a_model_that_is_busy_is_asked_again_a_few_times(ask):
    status, said, platform = ask(attempts=3, busy=2)
    assert (status, said["attempts"], platform.runs_made) == (0, 3, 3)
    status, said, platform = ask(attempts=2, busy=2)
    assert (status, said, platform.runs_made) == (1, {"failed": "HTTPStatusError 429"}, 2)


@pytest.mark.invariant("INV-ARC-21")
def test_a_question_without_an_answer_ends(ask, monkeypatch):
    monkeypatch.setattr(deployment, "ACCEPTANCE_SECONDS", 1)
    monkeypatch.setattr(Platform, "stream", lambda *_, **__: (time.sleep(2) for _ in range(3)))
    started = time.monotonic()
    status, said, _ = ask(attempts=2)
    assert (status, said) == (1, {"failed": "TookTooLong"})
    assert time.monotonic() - started < 5
