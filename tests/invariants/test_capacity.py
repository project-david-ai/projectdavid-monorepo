"""How much room the platform has and what is asked of it, in numbers alone: INV-COD-62, INV-ARC-19.

The sandbox counts through the real coding service and the stand-in runtime of
``test_coding_agent.py``. Core's answer is asked at its route, and the sandbox behind it is the
sandbox's own application, so that the two sides of the answer are proved to fit.
"""

import asyncio
import importlib
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from conftest import new_id
from invariant_support import principal
from projectdavid_orm.projectdavid_orm.execution_ledger import ExecutionEvent, RunExecutionEpoch
from sandbox.routers import v1
from sandbox.services import owner_limits
from sandbox.services.coding import installed, measures, workspaces
from src.api.entities_api.services import coding_explore

agent = importlib.import_module("test_coding_agent")
coding = agent.coding

KEY = "sandbox-service-key-of-the-capacity-tests"
NOTHING = {"owner": 0, "total": 0, "workspaces": 0, "failed": 0}


# --- what is counted --------------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-62")
def test_the_time_is_kept_for_which_there_were_so_many_sessions():
    now = [100.0]
    counted = measures.Measures(clock=lambda: now[0])

    def after(seconds, sessions):
        now[0] += seconds
        counted.live(sessions)

    after(10, 1)
    after(5, 2)
    after(2.5, 1)
    after(20, 0)
    first = counted.read()["sessions"]
    assert first["seconds_at"] == {"0": 10.0, "1": 25.0, "2": 2.5} and first["live"] == 0
    # A reader takes the difference to its last answer, and takes nothing from another reader.
    after(4, 1)
    now[0] += 6
    again = counted.read()["sessions"]
    assert again["seconds_at"] == {"0": 14.0, "1": 31.0, "2": 2.5} and again["live"] == 1
    assert counted.read()["sessions"] == again


@pytest.mark.invariant("INV-COD-62")
def test_the_last_start_up_times_are_kept_and_the_oldest_are_dropped():
    counted = measures.Measures()
    for number in range(measures.STARTS + 3):
        counted.opened(number + 0.126)
    read = counted.read()["sessions"]
    assert read["opened"] == measures.STARTS + 3
    assert len(read["start_seconds"]) == measures.STARTS
    assert read["start_seconds"][0] == 3.13 and read["start_seconds"][-1] == 202.13


@pytest.mark.invariant("INV-COD-62")
def test_whoever_asks_for_the_same_again_is_refused_once_in_the_count():
    counted = measures.Measures()
    for _ in range(3):
        counted.refused("total", "run_a")
    counted.refused("owner", "run_a")
    counted.refused("total", "run_b")
    assert counted.read()["refused"] == {**NOTHING, "owner": 1, "total": 2}
    # Who was refused is remembered for a while only, and the one that goes on asking longest.
    for number in range(measures.REMEMBERED + 9):
        counted.refused("failed", f"run_{number}")
        counted.refused("total", "run_b")
    counted.refused("total", "run_a")
    assert counted.read()["refused"]["total"] == 3
    assert len(counted._told) == measures.REMEMBERED


def _asked(coding, service, owner, thread="thread_a", **more):
    """One call of an owner's Run, as Core admits it."""
    admission = agent._admission(owner=owner, thread=thread, run=f"run_{owner}_{thread}", **more)
    view = agent._view(service, admission)
    return admission, coding.run(service.call(admission, "file_editor", view))["outcome"]


@pytest.mark.invariant("INV-COD-62")
def test_the_service_counts_what_it_starts_refuses_and_ends_and_names_nobody(coding, monkeypatch):
    service = coding(sessions_total=2, sessions_per_owner=1, workspaces_per_owner=1)
    capacity = lambda: coding.run(service.capacity())  # noqa: E731
    empty = capacity()
    assert empty["sessions"]["live"] == empty["sessions"]["opened"] == 0
    assert empty["refused"] == NOTHING and empty["sessions"]["closed"] == {}
    assert empty["state"] == "ready" and abs(empty["started_at"] - time.time()) < 60

    first, one = _asked(coding, service, "owner_a")
    assert one == "ok" and capacity()["sessions"]["live"] == 1
    # The same session again: nothing starts, and nothing is counted.
    assert _asked(coding, service, "owner_a")[1] == "ok"
    # The owner has as many as they may; the next owner gets the last place; then it is full.
    assert _asked(coding, service, "owner_a", "thread_b")[1] == "refused"
    assert _asked(coding, service, "owner_b")[1] == "ok"
    for _ in range(2):
        assert _asked(coding, service, "owner_c")[1] == "refused"
    found = capacity()
    assert found["sessions"]["live"] == found["sessions"]["opened"] == 2
    assert len(found["sessions"]["start_seconds"]) == 2
    assert all(0 < seconds < 30 for seconds in found["sessions"]["start_seconds"])
    assert set(found["sessions"]["seconds_at"]) == {"0", "1", "2"}
    assert found["refused"] == {**NOTHING, "owner": 1, "total": 1}

    coding.run(service.close_run(first.run_id, "run_ended"))
    coding.run(service.close_run(first.run_id, "run_ended"))  # nothing is left to end
    # There is a place again, and now the owner's workspaces are what there is too much of.
    assert _asked(coding, service, "owner_a", "thread_b")[1] == "refused"
    with pytest.raises(workspaces.WorkspaceError):
        coding.run(service.create("owner_a", "thread_c"))

    async def broken(admission, environment, *billed):
        raise agent.coding_session.SessionFailed("no sandbox")

    monkeypatch.setattr(service, "_launch", broken)
    assert _asked(coding, service, "owner_d")[1] == "failed"
    found = capacity()
    assert found["refused"] == {"owner": 1, "total": 1, "workspaces": 2, "failed": 1}
    assert found["sessions"]["live"] == 1 and found["sessions"]["closed"] == {"run_ended": 1}
    assert found["sessions"]["opened"] == 2
    assert {name: found["workspaces"][name] for name in ("count", "owners", "most_per_owner")} == {
        "count": 2,
        "owners": 2,
        "most_per_owner": 1,
    }
    assert found["limits"] == {
        "sessions_total": 2,
        "sessions_per_owner": 1,
        "session_memory_bytes": service.settings.memory_bytes,
        "session_cpus": service.settings.cpus,
        "workspaces_per_owner": 1,
        "workspace_bytes": service.settings.workspace_bytes,
        "idle_seconds": service.settings.idle_seconds,
        "lifetime_seconds": service.settings.lifetime_seconds,
        "retention_seconds": service.settings.retention_seconds,
    }
    told = json.dumps(found)
    for name in ("owner_", "thread_", "run_owner", service.settings.workspace_root):
        assert name not in told
    for name in ("owner_a", "thread_a"):
        assert workspaces.digest(name) not in told


@pytest.mark.invariant("INV-COD-62")
def test_what_is_kept_is_counted_without_following_a_link_and_what_ended_as_removed(
    coding, tmp_path
):
    service = coding(workspaces_per_owner=9, retention_seconds=3600)
    store = service.store
    for owner, threads in (("owner_a", 3), ("owner_b", 1)):
        for number in range(threads):
            store.create_empty(owner, f"thread_{number}")
            paths = store.paths(owner, f"thread_{number}")
            Path(paths.tree, "file").write_bytes(b"x" * 500)
            store.touch(owner, f"thread_{number}")
    # What is no workspace: an import on its way, and links that point at one.
    store.staging("owner_b", "thread_new")
    elsewhere = tmp_path / "elsewhere" / "thread-x"
    elsewhere.mkdir(parents=True)
    os.symlink(elsewhere.parent, Path(store.root) / "another")
    os.symlink(elsewhere, Path(store.paths("owner_b", "t").account) / "thread-link")
    # A record that somebody damaged counts as a workspace of no known size.
    Path(store.paths("owner_a", "thread_2").meta).write_text('{"bytes": "many"}')
    kept = coding.run(service.capacity())["workspaces"]
    assert (kept["count"], kept["owners"], kept["most_per_owner"]) == (4, 2, 3)
    assert kept["removed"] == 0
    size = store.status("owner_a", "thread_0")["bytes"]
    assert size >= 500 and kept["bytes"] == 3 * size

    # The retention of two has ended, and so has an import that nobody finished.
    old = time.time() - 7200
    for thread in ("thread_0", "thread_1"):
        paths = store.paths("owner_a", thread)
        store._write_meta(paths, {**store._read_meta(paths), "last_used_at": int(old)})
    staging = next(Path(store.paths("owner_b", "t").account).glob("staging-*"))
    os.utime(staging, (old, old))
    coding.run(service.sweep())
    kept = coding.run(service.capacity())["workspaces"]
    assert not staging.exists() and (kept["count"], kept["removed"]) == (2, 2)


@pytest.mark.invariant("INV-COD-62")
def test_a_service_that_starts_no_session_still_says_what_it_keeps(tmp_path):
    off = agent.CodingService(settings=None, environments={}, runtime=None, reason="off")
    found = asyncio.run(off.capacity())
    assert (found["state"], found["limits"]) == ("unavailable", None)
    assert found["workspaces"] == {
        "count": 0,
        "owners": 0,
        "most_per_owner": 0,
        "bytes": 0,
        "removed": 0,
    }


# --- the sandbox's own route, and Core's ------------------------------------------------------


@pytest.fixture
def sandbox(monkeypatch):
    """The sandbox's application, and the key with which the API calls it."""
    monkeypatch.setenv("SANDBOX_SERVICE_KEY", KEY)
    monkeypatch.setenv("SANDBOX_SERVER_URL", "http://sandbox:8000")
    monkeypatch.setitem(installed.state, "service", None)
    app = FastAPI()
    app.include_router(v1.v1_router, prefix="/ws")
    return TestClient(app, base_url="http://sandbox:8000")


@pytest.mark.invariant("INV-COD-62")
def test_the_sandbox_tells_it_to_the_api_alone(sandbox):
    asked = "/ws/internal/capacity"
    for headers in ({}, {"X-API-Key": "another"}):
        denied = sandbox.get(asked, headers=headers)
        assert denied.status_code == 403 and "executions" not in denied.text
    with owner_limits.held.one("execution", "owner_a", 8):
        with owner_limits.held.one("execution", "owner_b", 8):
            with owner_limits.held.one("shell", "owner_b", 8):
                found = sandbox.get(asked, headers={"X-API-Key": KEY})
    assert found.json() == {"executions": 2, "shells": 1, "coding": None}


def _meminfo(**kilobytes):
    return "".join(f"{name}:  {value} kB\n" for name, value in kilobytes.items())


@pytest.fixture
def proc(tmp_path):
    """A ``/proc`` of a host with two processors."""
    (tmp_path / "meminfo").write_text(
        _meminfo(MemTotal=1000, MemFree=100, MemAvailable=400, SwapTotal=50, SwapFree=20)
        + "HugePages_Total:       0\n"
    )
    (tmp_path / "stat").write_text("cpu  100 20 30 4000 500 6 7 80 90 10\ncpu0 1 1 1 1 1 1 1 1\n")
    return tmp_path


@pytest.mark.invariant("INV-ARC-19")
def test_the_machine_is_counted_as_its_own_tools_count_it(proc, monkeypatch):
    from src.api.entities_api.services import capacity

    disk = SimpleNamespace(
        f_frsize=4096, f_blocks=1000, f_bfree=300, f_bavail=250, f_files=90, f_ffree=40, f_favail=35
    )
    monkeypatch.setattr(capacity.os, "statvfs", lambda path: {"/data": disk}[path])
    monkeypatch.setattr(capacity.os, "sysconf", lambda name: {"SC_CLK_TCK": 10}[name])
    monkeypatch.setattr(capacity.os, "cpu_count", lambda: 2)
    found = capacity.machine("/data", str(proc)).model_dump()
    assert found["disk"] == {
        "used_bytes": 700 * 4096,
        "free_bytes": 250 * 4096,
        "used_inodes": 50,
        "free_inodes": 35,
    }
    assert found["memory"] == {
        "total_bytes": 1000 * 1024,
        "available_bytes": 400 * 1024,
        "swap_total_bytes": 50 * 1024,
        "swap_free_bytes": 20 * 1024,
    }
    # The time of a guest is part of the user's, and waiting for a disk is no work.
    assert found["processors"] == {
        "count": 2,
        "busy_seconds": 16.3,
        "idle_seconds": 450.0,
        "stolen_seconds": 8.0,
    }


@pytest.mark.invariant("INV-ARC-19")
@pytest.mark.parametrize("damage", ["no file", "no line", "no number"])
def test_a_machine_that_cannot_be_read_is_no_failure(proc, damage):
    from src.api.entities_api.services import capacity

    assert capacity.machine("/", str(proc)) is not None
    if damage == "no file":
        (proc / "stat").unlink()
    elif damage == "no line":
        (proc / "meminfo").write_text(_meminfo(MemTotal=1000))
    else:
        (proc / "stat").write_text("cpu  a b c d e f g h\n")
    assert capacity.machine("/", str(proc)) is None


class _Asked:
    """The API's HTTP client, which reaches the sandbox's application or what stands for it."""

    def __init__(self, sandbox, monkeypatch):
        self.requests, self.options = [], []
        self.answer = lambda request: sandbox.request(
            request.method, str(request.url), headers=dict(request.headers)
        )
        real = httpx.Client

        def client(**options):
            self.options.append(options)
            return real(**options, transport=httpx.MockTransport(self._handle))

        monkeypatch.setattr(httpx, "Client", client)

    def _handle(self, request):
        self.requests.append(request)
        given = self.answer(request)
        return httpx.Response(given.status_code, content=given.content)


@pytest.fixture
def asked(sandbox, monkeypatch):
    return _Asked(sandbox, monkeypatch)


@pytest.fixture
def core(db, make):
    """Core's administrator routes, and the key of whoever calls them."""
    from src.api.entities_api.dependencies import get_api_key, get_db
    from src.api.entities_api.routers.admin_router import admin_router

    app = FastAPI()
    app.include_router(admin_router, prefix="/v1")
    caller = SimpleNamespace(id=make.user(is_admin=True).id)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_api_key] = lambda: principal(caller.id)
    return SimpleNamespace(client=TestClient(app), caller=caller)


@pytest.mark.invariant("INV-ARC-19")
def test_an_administrator_reads_the_machine_and_the_sandbox_in_one_answer(
    core, coding, asked, monkeypatch
):
    service = coding(sessions_total=3)
    assert _asked(coding, service, "owner_a")[1] == "ok"
    monkeypatch.setitem(installed.state, "service", service)
    found = core.client.get("/v1/admin/capacity")
    assert found.status_code == 200
    told = found.json()
    assert abs(told["read_at"] - time.time()) < 60
    assert (
        told["machine"]["disk"]["free_bytes"] > 0 and told["machine"]["memory"]["total_bytes"] > 0
    )
    # Nothing that the sandbox says is lost on the way, and nothing is made up.
    own = coding.run(service.capacity())
    given = told["sandbox"]["coding"]
    assert given["sessions"].pop("seconds_at").keys() == own["sessions"].pop("seconds_at").keys()
    assert given == own and given["sessions"]["live"] == 1
    assert (told["sandbox"]["executions"], told["sandbox"]["shells"]) == (0, 0)
    (request,), (options,) = asked.requests, asked.options
    assert str(request.url) == "http://sandbox:8000/ws/internal/capacity"
    assert request.headers["x-api-key"] == KEY
    assert options["trust_env"] is False and options["follow_redirects"] is False
    assert options["timeout"].read == 10 and options["timeout"].connect == 5


@pytest.mark.invariant("INV-ARC-19")
def test_the_coding_tasks_of_the_last_day_are_told_by_how_they_ended(core, db, asked, make):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    now, owner_id = int(time.time()), owner.id

    def task(status, sessions=1, opened=now - 60, event="coding_session_opened", parent=None):
        run = make.run(owner, thread, assistant, status=status)
        if parent is not None:
            run.meta_data = coding_explore.metadata(parent.id, "action_1", 1)
        epoch = make._add(
            RunExecutionEpoch(
                id=new_id("epoch"),
                run_id=run.id,
                root_run_id=run.id,
                owner_user_id=owner.id,
                epoch_number=1,
            )
        )
        for _ in range(sessions):
            make._add(
                ExecutionEvent(
                    epoch_id=epoch.id,
                    origin_run_id=run.id,
                    event_type=event,
                    occurred_at_us=opened * 1_000_000,
                )
            )
        return run

    asking = task("completed", sessions=3)  # its session ended twice and was opened again
    task("completed", parent=asking)  # an explorer of that task
    task("completed")
    task("failed")
    task("in_progress")
    task("failed", opened=now - 25 * 3600)
    task("failed", event="run_started")  # no coding task
    told = core.client.get("/v1/admin/capacity").json()["coding_tasks"]
    assert told["by_status"] == {"completed": 2, "failed": 1, "in_progress": 1}
    assert abs(told["since"] - (now - 24 * 3600)) < 60
    assert owner_id not in json.dumps(told)


@pytest.mark.invariant("INV-ARC-19")
def test_nobody_but_an_administrator_is_told(core, asked, make):
    for user in (make.user().id, "user_that_is_gone"):
        core.caller.id = user
        denied = core.client.get("/v1/admin/capacity")
        assert denied.status_code == 403 and "machine" not in denied.text
    assert asked.requests == []


@pytest.mark.invariant("INV-ARC-19")
@pytest.mark.parametrize("fault", ["down", "an error", "not its answer", "no address", "no key"])
def test_a_sandbox_that_does_not_answer_is_told_and_is_no_failure(core, asked, monkeypatch, fault):
    def down(request):
        raise httpx.ConnectError("refused")

    answers = {
        "down": down,
        "an error": lambda request: httpx.Response(
            500, content=b'{"executions": 1, "shells": 0, "coding": null}'
        ),
        "not its answer": lambda request: httpx.Response(200, content=b'{"executions": 1}'),
    }
    asked.answer = answers.get(fault, asked.answer)
    if fault == "no address":
        monkeypatch.delenv("SANDBOX_SERVER_URL")
    if fault == "no key":
        monkeypatch.delenv("SANDBOX_SERVICE_KEY")
        monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    told = core.client.get("/v1/admin/capacity")
    assert told.status_code == 200
    assert told.json()["sandbox"] is None and told.json()["machine"] is not None
    assert len(asked.requests) == (0 if fault.startswith("no ") else 1)


@pytest.mark.invariant("INV-ARC-19")
def test_no_connection_to_the_database_is_held_while_the_sandbox_is_asked(core, db, asked):
    pool = db.get_bind().pool
    held, answer = [], asked.answer

    def watched(request):
        held.append(pool.checkedout())
        return answer(request)

    asked.answer = watched
    assert core.client.get("/v1/admin/capacity").status_code == 200
    assert held == [0]
