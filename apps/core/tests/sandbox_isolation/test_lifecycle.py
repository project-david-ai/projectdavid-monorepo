"""Workspace lifecycle: disposal, persistence and concurrent isolation."""

from __future__ import annotations

import asyncio
import os

import pytest

from .conftest import RUNTIMES, UNSAFE, Outcome, probe

HOSTILE_TREE = """
import os, json
os.makedirs("a/b/c", exist_ok=True)
open("a/b/c/file.txt", "w").write("x")
os.symlink("__VICTIM__", "link-to-victim")
os.symlink("/", "link-to-root")
os.chmod("a/b/c/file.txt", 0)
os.chmod("a/b/c", 0)
os.chmod("a/b", 0)
os.chmod("a", 0o500)
print(json.dumps({"ok": True}))
"""


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_workspace_is_removed_whatever_the_code_left(harness, available, runtime):
    available(runtime)
    victim = harness.plant_victim()
    outcome = harness.run(runtime, probe(HOSTILE_TREE, victim=str(victim)))
    assert outcome.result() == {"ok": True}
    assert not os.path.exists(outcome.workspace)
    assert (victim / "secret.txt").read_text() == "TENANT-B-SECRET"


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_links_in_the_workspace_are_never_uploaded(harness, available, runtime):
    available(runtime)
    victim = harness.plant_victim()
    harness.run(
        runtime,
        probe(
            """
            import os
            os.symlink("__VICTIM__/secret.txt", "innocent.csv")
            open("real.csv", "w").write("a\\n1\\n")
            """,
            victim=str(victim),
        ),
    )
    assert [name for _owner, name in harness.uploads] == ["real.csv"]


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_a_run_keeps_its_files_between_executions(harness, available, runtime):
    available(runtime)
    harness.run(
        runtime,
        probe("""open("state.txt", "w").write("remember")"""),
        run_id="run_1",
    )
    second = harness.run(
        runtime,
        probe(
            """
            import json
            print(json.dumps({"state": open("state.txt").read()}))
            """
        ),
        run_id="run_1",
    )
    assert second.result() == {"state": "remember"}
    other = harness.run(
        runtime,
        probe(
            """
            import json, os
            print(json.dumps({"seen": os.path.exists("state.txt")}))
            """
        ),
        run_id="run_2",
    )
    assert other.result() == {"seen": False}


def _run_together(harness, runtime, programs) -> list[Outcome]:
    harness.monkeypatch.setenv("SANDBOX_RUNTIME", runtime)
    for key, value in ({} if runtime == "gvisor" else UNSAFE).items():
        harness.monkeypatch.setenv(key, value)
    outcomes: list[Outcome] = []

    async def one(owner: str, code: str) -> Outcome:
        handler = harness.module.StreamingCodeExecutionHandler(
            owner, framed_stdout=True
        )
        outcome = Outcome(handler=handler, workspace=handler.generated_files_dir)

        class Socket:
            async def send_json(self_inner, frame):
                outcome.frames.append(frame)

            async def close(self_inner):
                return None

        await handler.execute_code_streaming(Socket(), code, owner)
        return outcome

    async def main():
        return await asyncio.gather(*(one(owner, code) for owner, code in programs))

    outcomes = asyncio.run(main())
    return outcomes


OVERLAP = """
import json, os, time
open("/tmp/marker-__ME__", "w").write("x")
time.sleep(1.5)
others = sorted(name for name in os.listdir("/tmp") if name.startswith("marker-"))
print(json.dumps({"others": [n for n in others if n != "marker-__ME__"]}))
"""


def test_concurrent_executions_do_not_share_tmp(harness, available):
    available("gvisor")
    a, b = _run_together(
        harness,
        "gvisor",
        [
            ("tenant-a", probe(OVERLAP, me="a")),
            ("tenant-b", probe(OVERLAP, me="b")),
        ],
    )
    assert a.result() == {"others": []}
    assert b.result() == {"others": []}


@pytest.mark.xfail(
    strict=True,
    reason="firejail is an unsafe, development-only runtime: it shares /tmp between tenants",
)
def test_firejail_shares_tmp_between_tenants(harness, available):
    available("firejail")
    a, b = _run_together(
        harness,
        "firejail",
        [
            ("tenant-a", probe(OVERLAP, me="a")),
            ("tenant-b", probe(OVERLAP, me="b")),
        ],
    )
    assert a.result() == {"others": []}


def test_gvisor_leaves_no_state_behind(harness, available, gvisor_state):
    available("gvisor")
    harness.run("gvisor", probe("print('hello')"))
    harness.run("gvisor", probe("print('again')"))
    assert os.listdir(gvisor_state / "bundles") == []
    left = [
        name
        for name in os.listdir(gvisor_state / "runsc")
        if name not in {"null-netns"} and not name.endswith(".lock")
    ]
    assert left == []
