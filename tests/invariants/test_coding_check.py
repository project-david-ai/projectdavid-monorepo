"""The end of a coding Run that may have changed its workspace (specs/016-coding-agent):
INV-COD-41 to INV-COD-43.

The platform runs nothing of the project then. It looks at what was changed, has the change read
once (``test_coding_long_runs.py``, INV-COD-55) and names below the reply the new files that a
download would leave out; the tests are the model's to run. Three programs have a part in it, and
each is proven here as it is:

* the guest's (``check_guest.py``) on small projects of their own: which files differ from the
  state before the work, and which of them a download would leave out. How it is started in a
  session, and where that state is mounted, is proven in gVisor
  (``apps/core/tests/sandbox_isolation/test_coding_check.py``);
* the sandbox service's part over the real helper as an ordinary process: which state a Run found,
  who may ask, and that only typed facts leave it;
* Core's part over the real engine and a scripted model: when a Run ends, what its owner reads, and
  that nothing the model says takes the place of the platform's look.
"""

from __future__ import annotations

import asyncio
import base64
import importlib
import json
import os
import stat
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from projectdavid_orm import Action

from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.services import coding_check, coding_condensation, coding_tool
from src.api.entities_api.utilities import safe_errors

agent = importlib.import_module("test_coding_agent")
coding = (
    agent.coding
)  # the sandbox service over the real helper, as an ordinary process
no_pause = agent.no_pause
sandbox = agent.sandbox
steering_queue = agent.steering_queue

from sandbox.services.coding import check as work_check  # noqa: E402
from sandbox.services.coding import environments  # noqa: E402
from sandbox.services.coding.service import CodingService  # noqa: E402
from sandbox.services.isolation import SessionLaunchRequest  # noqa: E402
from sandbox.services.isolation.gvisor import (  # noqa: E402
    GVisorRuntime,
    GVisorSettings,
    build_session_spec,
)
from sandbox.services.isolation.policy import ResourceLimits  # noqa: E402

# --- the guest's program on projects of their own ------------------------------------------------

CALC = "def add(a, b):\n    return a - b\n\n\ndef sub(a, b):\n    return a - b\n"
FIXED = CALC.replace("a - b", "a + b", 1)
OLD_TESTS = "import calc\n\n\ndef test_sub():\n    assert calc.sub(3, 1) == 2\n"
NEW_TEST = "import calc\n\n\ndef test_add():\n    assert calc.add(3, 1) == 4\n"
#: A file that leaves its mark wherever something of the project runs or is imported.
MARKS = "import pathlib\n\npathlib.Path(__file__).with_name('ran').write_text('x')\n"
PROJECT = {
    "calc.py": CALC,
    "tests/test_calc.py": OLD_TESTS,
    "README.md": "A calculator.\n",
    "pytest.ini": "[pytest]\npythonpath = .\n",
}
GOOD = {"calc.py": FIXED, "tests/test_add.py": NEW_TEST}


def _write(root, files):
    for path, text in files.items():
        target = Path(root, path)
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


class _Project:
    """A workspace beside the state that its thread began with, and the guest that looks at it."""

    def __init__(self, base, start, work):
        self.base, self.tree, self.start = base, base / "tree", base / "start"
        for root in (self.tree, self.start):
            root.mkdir(parents=True)
            _write(root, start)
        _write(self.tree, work)

    def check(self, action="plan", **config):
        from sandbox.services.coding import helper

        request = {
            "action": action,
            "workspace": str(self.tree),
            "start": str(self.start),
            "scratch": str(self.base / "scratch"),
            **config,
        }
        program = json.dumps(work_check.CHECK_SOURCE).encode() + b"\n"
        done = subprocess.run(
            [sys.executable, "-I", "-c", helper.CHECK_BOOTSTRAP],
            input=program + json.dumps(request).encode(),
            capture_output=True,
            timeout=120,
            cwd="/",
            env={"PATH": os.environ["PATH"], "HOME": str(self.base / "home")},
        )
        messages = [json.loads(line) for line in done.stdout.splitlines()]
        assert messages, done.stderr.decode()
        assert not (self.base / "scratch").exists()  # nothing stays
        return messages[-1]["check"]


@pytest.fixture
def project(tmp_path):
    def make(work=None, start=PROJECT, name="project"):
        return _Project(tmp_path / name, start, GOOD if work is None else work)

    return make


@pytest.fixture
def guest():
    space = {"__name__": "check_guest_under_test"}
    exec(compile(work_check.CHECK_SOURCE, "check_guest", "exec"), space)  # nosec B102
    return space


@pytest.mark.invariant("INV-COD-41")
def test_the_look_at_a_change_runs_nothing_of_the_project(project):
    start = {**PROJECT, "conftest.py": MARKS, "setup.py": MARKS}
    work = project(GOOD, start)
    facts = work.check()
    assert facts["touched"] and facts["own"] and not facts["documents"]
    assert facts["changed"] == 2 and facts["ignored"] == []
    assert "+    return a + b" in facts["diff"]
    assert not list(work.tree.rglob("ran"))


@pytest.mark.invariant("INV-COD-41")
def test_what_is_no_change_of_code_sends_no_change(project):
    nothing = project({}).check()
    assert nothing["touched"] is False and "diff" not in nothing
    # what tools leave behind is no work of the Run, whether the project ignores it or not
    left = {
        "__pycache__/calc.cpython-311.pyc": "x",
        ".pytest_cache/v/x": "x",
        "node_modules/a/index.js": "x",
        "build.log": "x",
    }
    ignoring = {**PROJECT, ".gitignore": "*.log\n"}
    assert project(left, ignoring, "left").check()["touched"] is False
    # nor is a compiled file that the thread began with, which the tests write anew
    compiled = {
        **PROJECT,
        "__pycache__/calc.cpython-311.pyc": "old",
        "tests/__pycache__/test_add.cpython-311.pyc": "old",
    }
    anew = {
        "__pycache__/calc.cpython-311.pyc": "new",
        "tests/__pycache__/test_add.cpython-311.pyc": None,
    }
    assert project(anew, compiled, "compiled").check()["touched"] is False
    # a file that git would show is
    seen = project({"build.out": "x"}, ignoring, "seen").check()
    assert seen["touched"] is True and seen["documents"] is False
    # words for people run nothing; a file of a kind that tools read is no document
    words = project({"README.md": "Two.\n", "docs/use.md": "x"}, name="words").check()
    assert words["documents"] is True and "diff" not in words
    for name in ("requirements.txt", "CMakeLists.txt", "tests/data/case.md"):
        facts = project({name: "x"}, name=name.replace("/", "-")).check()
        assert facts["documents"] is False, name


@pytest.mark.invariant("INV-COD-41")
@pytest.mark.parametrize(
    "files, counts",
    [
        ({"src/build/plan.py": "x"}, True),
        ({"packages/target/a.js": "x", "packages/package.json": None}, True),
        ({"build/plan.py": "x"}, True),
        ({"env/settings.py": "x"}, True),
        ({"venv/lib/x.py": "x"}, False),
        ({"env/lib/x.py": "x", "env/pyvenv.cfg": "x"}, False),
        ({"web/dist/a.js": "x"}, False),  # beside web/package.json
        ({"old/dist/b.js": "x"}, True),  # the thread began with files there
        ({"src/pkg.egg-info/PKG-INFO": "x"}, False),
    ],
)
def test_a_folder_of_the_projects_code_may_have_the_name_that_a_tool_gives(
    project, files, counts
):
    """What tools write is no work of the Run: by a name that nobody else gives, or by its place."""
    start = {**PROJECT, "web/package.json": "{}", "old/dist/a.js": "x"}
    start["old/package.json"] = "{}"
    facts = project({p: t for p, t in files.items() if t}, start).check()
    assert facts["touched"] is counts and bool(facts["changed"]) is counts


@pytest.mark.invariant("INV-COD-42")
def test_a_run_answers_for_the_work_of_runs_that_did_not_complete_and_knows_its_own_part(
    project,
):
    """The thread's work goes on from Run to Run; each Run found the workspace in some state."""
    work = project()
    state = work.check("state")["state"]
    assert len(state) == 2 and not any(
        "calc" in name for name in state
    )  # digests, no path

    def plan(before, found):
        facts = work.check(before=before, found=found)
        return tuple(facts[name] for name in ("touched", "own", "changed"))

    assert plan({}, {}) == (True, True, 2)  # the first Run of the thread made it
    # the next one changed nothing: it answers for that work while no Run that completed had it
    assert plan(state, state) == (False, False, 0)
    assert plan({}, state) == (True, False, 2)
    _write(work.tree, {"README.md": "Two.\n"})
    assert plan(state, state) == (True, True, 1)
    assert plan({}, state) == (True, True, 3)
    assert work.check(before=state, found=state)["documents"] is True
    assert work.check(before={}, found=state)["documents"] is False
    # taking back what an earlier Run did is a change too
    _write(work.tree, {"README.md": PROJECT["README.md"], "calc.py": CALC})
    assert plan(state, state)[:2] == (True, True)
    # and once all of it is taken back, there is nothing left to look at
    _write(work.tree, {"tests/test_add.py": None})
    assert plan({}, state)[:2] == (False, True)


@pytest.mark.invariant("INV-COD-42")
@pytest.mark.parametrize("kept", ["what it held", "nothing", "another content"])
def test_the_change_of_a_later_run_is_told_against_what_it_found_where_that_is_kept(
    project, kept
):
    work = project()
    was = work.check("state")
    more = "\n\ndef mul(a, b):\n    return a * b\n"
    _write(work.tree, {"calc.py": FIXED + more})
    held = {
        "what it held": was["held"],
        "nothing": {},
        "another content": {
            path: [mode, base64.b64encode(b"# no longer this\n").decode()]
            for path, (mode, _data) in was["held"].items()
        },
    }[kept]
    facts = work.check(before=was["state"], found=was["state"], held=held)
    diff = facts["diff"]
    assert "+def mul(a, b):" in diff and "no longer this" not in diff
    # where it is not kept, the change is told against the state that the thread began with
    assert ("+    return a + b" in diff) is (kept != "what it held")
    if kept == "what it held":
        # what the earlier Run made and this one changes is no new file, and what this one
        # takes back is a change
        _write(work.tree, {"tests/test_add.py": NEW_TEST + "\n", "calc.py": CALC})
        facts = work.check(before=was["state"], found=was["state"], held=held)
        assert facts["changed"] == 2 and facts["added"] == []
        assert "--- a/tests/test_add.py" in facts["diff"]
        assert "-    return a + b" in facts["diff"]


@pytest.mark.invariant("INV-COD-42")
def test_settings_of_how_tests_run_count_whether_or_not_the_repository_ignores_them(
    project,
):
    start = {**PROJECT, ".gitignore": "tox.ini\npytest.toml\n"}
    work = project({"tox.ini": "[pytest]\n", "pytest.toml": "[pytest]\n"}, start)
    facts = work.check()
    assert facts["touched"] and facts["changed"] == 2
    assert facts["ignored"] == ["pytest.toml", "tox.ini"]
    assert "+++ b/tox.ini" in facts["diff"] and "+++ b/pytest.toml" in facts["diff"]


@pytest.mark.invariant("INV-COD-42")
def test_a_link_that_an_earlier_run_left_is_compared_as_the_link_that_it_was(project):
    work = project()
    (work.tree / "alias").symlink_to("calc.py")
    was = work.check("state")
    (work.tree / "alias").unlink()
    (work.tree / "alias").symlink_to("README.md")
    facts = work.check(before=was["state"], found=was["state"], held=was["held"])
    assert "-link to calc.py" in facts["diff"]
    assert "+link to README.md" in facts["diff"]


@pytest.mark.invariant("INV-COD-42")
def test_what_the_changed_files_held_is_kept_within_bounds(project):
    big = "x" * (3 << 20)
    work = project(
        {**GOOD, "big.txt": big, "README.md": None}, {**PROJECT, "big.txt": "x"}
    )
    was = work.check("state")
    # digests of all, and no content of the one that has no room
    assert len(was["state"]) == 4
    assert sorted(was["held"]) == ["calc.py", "tests/test_add.py"]
    mode, data = was["held"]["calc.py"]
    assert base64.b64decode(data).decode() == FIXED and stat.S_ISREG(mode)

    held = {"a": [33188, "eA=="], "b": [True, "eA=="], "c": ["x", "eA=="], "d": [1]}
    assert work_check.held_of({"held": held}) == {"a": [33188, "eA=="]}
    for nothing in (None, {}, {"held": None}, {"held": [1]}):
        assert work_check.held_of(nothing) == {}
    half = "e" * (work_check._HELD // 2)
    held = {name: [33188, half] for name in "abc"}
    assert list(work_check.held_of({"held": held})) == ["a"]


#: What a project may hold under names that documents have, and what is a document.
CODE = """
app/authors.py src/changes.py lib/license.go src/NoticeBoard.tsx app/readme_parser.py src/copying.c
app/authors_controller.rb bin/license-check bin/readme_check prompts/system.md templates/mail.txt
src/main/resources/words.txt requirements/base.txt constraints.txt runtime.txt tests/README.md
spec/fixtures/case.md specs/016-agent/check.py
"""
TEXTS = """
README LICENSE LICENSE-MIT LICENSE-APACHE-2.0 LICENSE_BSD3 LICENSE.md COPYING.LESSER CHANGES.rst
changelog AUTHORS.txt README.pt-BR.md data/README.md docs/data/tables.md docs/logo.png data/map.png
notes.txt .github/ISSUE_TEMPLATE/bug.md specs/016-agent/spec.md
"""


@pytest.mark.invariant("INV-COD-41")
@pytest.mark.parametrize("path", [*CODE.split(), *TEXTS.split()])
def test_a_document_is_known_by_all_of_its_name(guest, path):
    """Code that is taken for one would not be read before the Run ends (INV-COD-55)."""
    assert guest["is_document"](path) is (path in TEXTS.split())


@pytest.mark.invariant("INV-COD-41")
@pytest.mark.parametrize(
    "path, held",
    [
        ("spec/expected/report.txt", True),
        ("spec/out.svg", True),
        ("testdata/report.txt", True),
        ("tests/__fixtures__/report.txt", True),
        ("src/__snapshots__/page.md", True),
        ("specs/016-agent/spec.md", False),
        ("spec/README.md", False),
        ("docs/guide.txt", False),
    ],
)
def test_what_tests_compare_with_is_no_document(guest, path, held):
    assert guest["is_document"](path) is not held


@pytest.mark.invariant("INV-COD-42", "INV-COD-41")
def test_a_look_names_the_new_files_that_a_download_leaves_out(project):
    start = {**PROJECT, ".gitignore": "lib/\n"}
    work = {
        "calc.py": "from lib.rates import ONE\n" + FIXED,
        "lib/__init__.py": "",
        "lib/rates.py": "ONE = 1\n",
        "lib/notes.md": "No code.\n",
        "tests/test_add.py": NEW_TEST,
    }
    facts = project(work, start).check()
    assert facts["ignored"] == ["lib/__init__.py", "lib/rates.py"]


@pytest.mark.invariant("INV-COD-42")
def test_what_the_guest_says_is_data_with_bounds():
    """The guest reads a tenant's files; it could itself be a program of the model's."""
    unknown = {"unavailable": True}
    for junk in (None, [], "ok", {}, {"unavailable": "clone: EPERM"}):
        assert work_check.clean(junk) == unknown
    many = [f"t{n}" for n in range(10_000)]
    facts = work_check.clean(
        {
            "touched": "yes",
            "documents": "yes",
            "changed": -4,
            "ignored": ["a" * 100_000, 7, None, *many],
            "added": "a.py",
            "loose": {"rm": 1},
            "diff": "d" * 200_000,
            "suites": [{"command": ["sh"]}],
            "verdict": "passed",
        }
    )
    assert set(facts) == {
        "unavailable",
        "touched",
        "own",
        "documents",
        "changed",
        "ignored",
        "added",
        "loose",
        "diff",
    }
    assert len(json.dumps(facts)) < 120_000
    assert facts["touched"] is True and facts["documents"] is False
    assert facts["own"] is True and facts["changed"] == 0
    assert len(facts["ignored"]) == 48 and len(facts["ignored"][0]) == 300
    assert facts["added"] == facts["loose"] == [] and len(facts["diff"]) == 100_000


# --- the sandbox service: who may ask, which state counts, and what leaves it --------------------


@pytest.fixture
def checked(coding):
    """The coding service over the real helper: a thread's workspace with ``PROJECT`` in it, as an
    import would have left it, and the Runs of that thread."""
    service = coding.default

    def admission(run="run_a", **more):
        return agent._admission(run=run, attempt=f"att_{run}", **more)

    def ask(run, arguments, tool="check", **more):
        who = admission(run, **more)
        shown = []

        async def show(text):
            shown.append(text)

        answer = coding.run(service.call(who, tool, arguments, show))
        return SimpleNamespace(**{**answer, "shown": shown})

    def end(run):
        coding.run(service.close_run(run, "run_ended"))

    ask("run_first", agent._view(service, admission("run_first")), "file_editor")
    end("run_first")
    paths = service.store.paths("owner_a", "thread_a")
    for root in (paths.tree, paths.baseline):
        _write(root, PROJECT)
    # no mount here: the guest finds the starting state where the service keeps it
    service.environments["standard"] = replace(
        service.environments["standard"], start_path=paths.baseline
    )
    return SimpleNamespace(ask=ask, end=end, tree=Path(paths.tree), service=service)


def _shell(command, **more):
    return {"command": command, **more}


def _environment(tmp_path, made=(), workspace="/workspace"):
    """What the start-up check says of a prepared root with these folders and files, and it."""
    root = tmp_path / "root"
    for folder in ("proc", "dev", "tmp", "usr/bin", workspace.lstrip("/")):
        (root / folder).mkdir(parents=True, exist_ok=True)
    for name in ("usr/bin/python3", "usr/bin/bash"):
        (root / name).write_text("")
    for name in made:
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.mkdir(exist_ok=True) if "/" not in name else path.write_text("")
    named = environments.CodingEnvironment("standard", str(root), workspace)
    return (root, *environments.check_environment(named, euid=0))


@pytest.mark.invariant("INV-COD-02", "INV-COD-42")
def test_every_mount_of_a_session_goes_to_a_folder_that_its_environment_has(
    coding, tmp_path, monkeypatch
):
    """The root may itself be mounted read-only, so nothing can be made there for a mount."""
    # the stand-in mounts nothing: it must not look into this machine's own /mnt
    monkeypatch.setattr(environments, "START_PLACES", ("/start-of-this-test",))
    # a root that was exported from an image: it has an empty hosts file
    made = ("start-of-this-test", "etc/hosts")
    root, environment, refused = _environment(tmp_path, made)
    assert refused is None
    service = coding.default
    service.environments["standard"] = replace(environment, python=sys.executable)
    for run, mode in (("run_a", "build"), ("run_p", "plan")):
        coding.run(
            service.call(agent._admission(run=run, mode=mode), "terminal", _shell("ls"))
        )
        coding.run(service.close_run(run, "run_ended"))
    # what the real runtime makes of the service's own requests
    runtime = GVisorRuntime(
        ResourceLimits(), GVisorSettings(state_dir=str(tmp_path / "state"))
    )
    places = []
    for request in service.runtime.requests:
        _id, bundle, _command = runtime._prepare_session(request)
        mounts = json.loads((Path(bundle) / "config.json").read_text())["mounts"]
        places.append([m["destination"] for m in mounts if m["type"] == "bind"])
        (hosts,) = [m for m in mounts if m["destination"] == "/etc/hosts"]
        assert hosts["source"] == environments.OUR_HOSTS and "ro" in hosts["options"]
    # only a session that can change something has the starting state beside the workspace
    assert places == [
        ["/workspace", "/start-of-this-test", "/etc/hosts"],
        ["/workspace", "/etc/hosts"],
    ]
    assert all((root / place.lstrip("/")).is_dir() for place in places[0][:2])
    assert (root / "etc/hosts").is_file()


@pytest.mark.parametrize(
    "made, workspace, place",
    [
        (("mnt", "srv", "media"), "/workspace", "/mnt"),
        (("mnt/data", "srv", "media"), "/workspace", "/srv"),
        (("srv/data", "media"), "/workspace", "/media"),
        (("srv",), "/mnt", "/srv"),
        (("mnt/data", "srv/data"), "/workspace", None),
        ((), "/workspace", None),
    ],
    ids=["all", "one is used", "two are used", "the workspace's", "all used", "none"],
)
@pytest.mark.invariant("INV-COD-42")
def test_an_environment_without_a_place_for_the_starting_state_is_refused_at_the_start(
    tmp_path, made, workspace, place
):
    """Not at the end of a Run, whose work nobody could check."""
    _, environment, refused = _environment(tmp_path, made, workspace)
    if place is None:
        assert environment is None
        assert refused == "the root has no empty /mnt, /srv or /media"
    else:
        assert refused is None and environment.start_path == place


@pytest.mark.parametrize(
    "text, ours",
    [
        ("127.0.0.1 localhost\n", ""),
        ("10.0.0.5 build\n127.0.0.1\tdb localhost # its own\n", ""),
        ("", environments.OUR_HOSTS),
        ("# 127.0.0.1 localhost\n", environments.OUR_HOSTS),
        ("127.0.0.1 localhost.example\n", environments.OUR_HOSTS),
        (None, None),
    ],
    ids=["named", "among others", "empty", "a comment", "another name", "no file"],
)
@pytest.mark.invariant("INV-COD-02")
def test_localhost_is_the_session_itself_whoever_made_the_environment(
    tmp_path, caplog, text, ours
):
    """A session has no resolver: only a hosts file gives the name an address. The root's own is
    left alone where it does, and where there is none to mount ours over, the operator is told.
    """
    root, _, _ = _environment(tmp_path, ("mnt",) if text is None else ("mnt", "etc/x"))
    if text is not None:
        (root / "etc/hosts").write_text(text)
    service = CodingService.from_env(
        {
            "CODING_WORKSPACE_ROOT": str(tmp_path / "workspaces"),
            "CODING_ENVIRONMENTS": json.dumps({"standard": {"root": str(root)}}),
        },
        agent._StandInRuntime(tmp_path),
        euid=0,
    )
    assert service.environments["standard"].hosts == ours
    told = "Coding environment standard has no /etc/hosts" in caplog.text
    assert told is (text is None)


@pytest.mark.invariant("INV-COD-02")
def test_our_hosts_file_names_the_sessions_own_machine_and_is_in_the_image(code_root):
    lines = Path(environments.OUR_HOSTS).read_text("utf-8").splitlines()
    named: dict[str, list[str]] = {}
    for address, *names in map(str.split, lines):
        for name in names:
            named.setdefault(name, []).append(address)
    # one address, so that a server that listens on the name is found at the number too
    assert named["localhost"] == ["127.0.0.1"]
    request = SessionLaunchRequest(
        root="/",
        workspace="/w",
        workspace_path="/workspace",
        read_only=False,
        command=("/bin/true",),
        env={},
        limits=ResourceLimits(),
    )
    assert named[build_session_spec(request=request)["hostname"]] == ["127.0.0.1"]
    # the image's own environment holds it, for every user in a session
    dockerfile = (code_root / agent.SANDBOX_DOCKERFILE).read_text("utf-8")
    standard = "/opt/coding-environments/standard"
    file = Path(environments.OUR_HOSTS).relative_to(code_root / "apps/core")
    steps = [
        f"COPY --from=coding-standard / {standard}/\n",
        f"COPY {file} {standard}/etc/hosts\n",
        f"chmod 0644 {standard}/etc/hosts",
    ]
    places = [dockerfile.find(step) for step in steps]
    assert -1 < places[0] < places[1] < places[2]


@pytest.mark.invariant("INV-COD-41", "INV-COD-42")
def test_the_service_keeps_the_state_that_each_run_found(checked):
    ask = checked.ask
    plan = {"action": "plan"}
    # with a long document: more than the record of the digests may hold
    write = _shell(
        "sed -i '0,/a - b/s//a + b/' calc.py && mkdir -p docs && "
        "yes some text | head -c 1000000 > docs/a.md"
    )
    assert ask("run_a", write, "terminal").exit_code == 0
    found = ask("run_a", plan).check
    assert found["touched"] and not found["documents"] and found["changed"] == 2
    assert "+    return a + b" in found["diff"]

    # another Run of the thread finds that work there: it is not its own
    checked.end("run_a")
    assert ask("run_b", _shell("cat calc.py"), "terminal").exit_code == 0
    assert ask("run_b", plan).check["touched"] is False
    # what the files held is kept beside the digests, for the service alone
    store, key = checked.service.store, ("owner_a", "thread_a")
    held = store.held_files(*key, "run_b")
    assert sorted(held) == ["calc.py", "docs/a.md"] and not store.held_files(*key, "x")
    kept = Path(store.paths(*key).directory).glob("held-*")
    assert [path.stat().st_mode & 0o777 for path in kept] == [0o600]
    # its session ends, and the next one goes on with what the first one kept
    assert ask("run_b", _shell("echo y >> docs/a.md"), "terminal").exit_code == 0
    checked.end("run_b")
    found = ask("run_b", plan).check
    assert found["touched"] and found["documents"] and found["changed"] == 1
    assert store.held_files(*key, "run_b") == held

    # a third one changes nothing: Core names the first Run that did not complete
    checked.end("run_b")

    def since(run):
        found = ask("run_c", {**plan, "from_run": run}).check
        assert found["own"] is False
        return found["touched"], found["documents"], found["changed"]

    assert since(None) == (False, False, 0)
    assert since("run_b") == (True, True, 1)
    assert since("run_a") == (True, False, 2)
    # where it is not known what that Run found, the whole difference counts
    assert since("run_of_before") == (True, False, 2)
    # and the sandbox is given what the files held for the Run that is named
    (session,) = checked.service.live_sessions()
    asked = {"op": "check", "action": "plan"}
    held_for = [
        checked.service._with_limits(session, {**asked, "from_run": run})["held"]
        for run in (None, "run_b", "run_a")
    ]
    assert held_for[0] != held and held_for[1:] == [held, {}]


@pytest.mark.invariant("INV-COD-42")
def test_the_states_that_the_runs_of_a_thread_found_are_kept_while_there_is_room(
    checked, monkeypatch
):
    from sandbox.services.coding import workspaces

    store, key = checked.service.store, ("owner_a", "thread_a")
    record = Path(store.paths(*key).run)
    states = {f"run_{n}": {f"{n}" * 16: "f" * 16} for n in range(5)}

    def kept():
        record.unlink()
        for run, state in states.items():
            store.keep_state(*key, run, state, {run: [33188, "eA=="]})
        held = [store.held_files(*key, run) for run in states]
        assert len(list(record.parent.glob("held-*"))) == sum(map(bool, held))
        return [store.found_state(*key, run) for run in states]

    # the content of the changed files takes more room: it stays for fewer Runs
    monkeypatch.setattr(workspaces, "HELD_RUNS", 3)
    assert kept() == list(states.values())
    held = [list(store.held_files(*key, run)) for run in states]
    assert held == [[], [], ["run_2"], ["run_3"], ["run_4"]]
    # what does not fit goes, the oldest first, and is unknown then: never taken for empty
    one = len(record.read_bytes()) // 5
    for room, fit in ((4 * one, 4), (4 * one - 1, 3)):
        monkeypatch.setattr(workspaces, "RECORD_BYTES", room)
        assert kept() == [None] * (5 - fit) + list(states.values())[5 - fit :]
        assert len(record.read_bytes()) == fit * one


@pytest.mark.invariant("INV-COD-41")
def test_only_a_run_that_may_change_the_workspace_is_looked_at(checked):
    from sandbox.services.coding.service import TEXT_PARAMETER

    plan = {"action": "plan"}
    refused = [checked.ask("run_p", plan, mode="plan")]
    checked.end("run_p")
    refused.append(checked.ask("run_e", plan, parent_run_id="run_a", mode="plan"))
    checked.end("run_e")
    wrong = [
        {},
        {"action": "state"},
        {"action": "all"},
        {"action": "run"},
        {"action": "plan", "from_run": 1},
    ]
    refused += [checked.ask("run_a", arguments) for arguments in wrong]
    assert {(r.outcome, r.text) for r in refused} == {("refused", TEXT_PARAMETER)}
    assert not any(hasattr(answer, "check") for answer in refused)
    assert checked.ask("run_a", plan).outcome == "ok"


@pytest.mark.invariant("INV-COD-41", "INV-COD-46")
def test_the_look_leaves_the_terminal_and_what_runs_in_it_as_they_are(checked):
    """A command that waits there still waits for what the model types next."""
    checked.ask("run_a", _shell("sleep 60", background=True), "terminal")
    told = checked.ask("run_a", _shell("read x; echo got $x", timeout=1), "terminal")
    assert [c["state"] for c in told.background] == ["running"]
    found = checked.ask("run_a", {"action": "plan"})
    assert found.outcome == "ok" and found.check["touched"] is False
    told = checked.ask("run_a", _shell("hello", is_input=True), "terminal")
    assert told.exit_code == 0 and "got hello" in told.text
    assert "background command 2" not in told.text
    assert [c["state"] for c in told.background] == ["running"]


# --- Core: what follows for the Run ------------------------------------------------------------

#: A line of the change that no record of a Run may keep.
CANARY = "canary-of-a-change-3e81"


def _found(**facts):
    """The facts of the platform's look at a Run that changed code, but for what a test changes."""
    plan = dict(unavailable=False, touched=True, own=True, documents=False, changed=2)
    return {**plan, "ignored": [], "added": [], "loose": [], "diff": "", **facts}


CHANGED = _found()


def _checks(*plans):
    """The sandbox's side of the look: its answers in turn, the last one for every look after it.
    An answer is the facts of a plan, a message, or a fault to raise."""
    left = list(plans) or [CHANGED]

    def answer(arguments):
        plan = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(plan, Exception):
            raise plan
        yield agent._checked(**plan) if "touched" in plan else plan

    return answer


EDIT = ("call", "terminal", {"command": "sed -i s/a/b/ x.py"})
DONE = ("answer", "Done, and every test passes.")
VIEW = ("call", "file_editor", {"command": "view", "path": "/workspace/x"})


def _asked(double):
    return [call.arguments["action"] for call in double.checks]


def _told(db, bundle):
    """The answers of tools in the thread, without that of the model's own call."""
    return [m.content for m in agent._tool_messages(db, bundle.thread.id)[1:]]


def _told_last(db, bundle):
    return agent._thread_messages(db, bundle.thread.id)[-1].content


def _stored(db, make, run, operation, result, turn=0):
    """A call of a Run as its Action keeps it."""
    action = make.action(run)
    action.tool_name = v.CODING_CHECK if operation == "plan" else "terminal"
    action.function_args, action.result = {"operation": operation}, result
    action.turn_index, action.triggered_at = turn, datetime(2026, 1, 1)
    db.commit()
    return action


def _completes(frames):
    return [n for n, f in enumerate(frames) if f.get("status") == "complete"]


def _of(steps, db, make, **more):
    bundle = agent._bundle(db, make, **more)
    bundle.run.max_turns = steps
    db.commit()
    return bundle


@pytest.mark.invariant("INV-COD-41")
def test_a_run_that_changed_its_workspace_ends_after_one_look_that_runs_nothing(
    db, make, sandbox, no_pause
):
    double = sandbox(check=_checks(_found(diff=CANARY, added=[CANARY])))
    bundle = agent._bundle(db, make)
    frames, run, engine = agent._play(db, bundle, [EDIT, DONE])

    assert agent._status(run) == "completed" and len(engine.played) == 2
    assert _asked(double) == ["plan"]
    (look,) = double.checks
    assert look.arguments == {"action": "plan", "from_run": None}
    # the client sees the model's own call and its reply, and nothing of a test run
    assert [f["type"] for f in agent._coding_frames(frames)] == [
        "coding_call",
        "coding_output",
        "coding_result",
    ]
    assert _completes(frames) == [len(frames) - 1] and "checked" not in frames[-1]
    assert _told_last(db, bundle) == DONE[1]
    actions = db.query(Action).order_by(Action.triggered_at).all()
    assert [a.tool_name for a in actions] == ["terminal", v.CODING_CHECK]
    assert agent._status(actions[1]) == "completed"
    # what was changed is in no record of the Run (INV-COD-10)
    kept = json.dumps([[a.function_args, a.result] for a in actions])
    kept += json.dumps([e.details for e in agent._events(db, run.id)])
    assert CANARY not in kept


@pytest.mark.invariant("INV-COD-42")
@pytest.mark.parametrize("touched", [True, False])
def test_new_files_that_a_download_would_leave_out_are_named_below_the_reply(
    db, make, sandbox, no_pause, touched
):
    plan = _found(touched=touched, ignored=["lib/rates.py", "lib/`x`.py"])
    sandbox(check=_checks(plan))
    bundle = agent._bundle(db, make)
    frames, run, _ = agent._play(db, bundle, [EDIT, DONE])
    assert agent._status(run) == "completed"
    line = (
        "A download of this work leaves out these files, which `.gitignore` covers: "
        "`lib/rates.py`, `lib/'x'.py`."
    )
    # where all of it was taken back there is nothing to download
    expected = f"{DONE[1]}\n\n{line}" if touched else DONE[1]
    assert _told_last(db, bundle) == expected
    said = "".join(f["content"] for f in frames if f.get("type") == "content")
    assert said.endswith(expected) and said.count(line) == int(touched)


@pytest.mark.invariant("INV-COD-42")
def test_only_so_many_of_the_left_out_files_are_named():
    assert coding_check.left_out_line({}) == ""
    assert coding_check.left_out_line({"ignored": []}) == ""
    line = coding_check.left_out_line({"ignored": [f"f{n}.py" for n in range(8)]})
    assert line.endswith("`f4.py` and 3 more.") and "`f5.py`" not in line


@pytest.mark.invariant("INV-COD-41")
@pytest.mark.parametrize(
    "mode, script", [("build", [VIEW, DONE]), ("plan", [EDIT, DONE]), ("build", [DONE])]
)
def test_a_run_that_changed_nothing_ends_without_a_look(
    db, make, sandbox, no_pause, mode, script
):
    double = sandbox(check=_checks())
    bundle = agent._bundle(db, make, mode=mode)
    _, run, _ = agent._play(db, bundle, script)
    assert agent._status(run) == "completed" and _asked(double) == []
    assert _told_last(db, bundle) == DONE[1]


@pytest.mark.invariant("INV-COD-41")
def test_nothing_is_looked_at_before_the_model_says_that_it_is_done(
    db, make, sandbox, no_pause, steering_queue
):
    double = sandbox(check=_checks())
    bundle = _of(8, db, make)
    asked = []
    _, run, _ = agent._play(
        db,
        bundle,
        [EDIT] * 6 + [DONE],
        on_turn=lambda turn: asked.append(len(double.checks)),
    )
    assert agent._status(run) == "completed"
    assert asked == [0] * 7 and _asked(double) == ["plan"]


@pytest.mark.invariant("INV-COD-41")
def test_a_run_in_approve_mode_is_looked_at_and_nobody_is_asked_about_the_look(
    db, make, sandbox, no_pause, monkeypatch
):
    double = sandbox(check=_checks(_found(ignored=["lib/a.py"])))
    bundle = agent._bundle(db, make, mode="approve")
    _, run, waiting = agent._approve_play(
        db, bundle, [EDIT, DONE], lambda frame: "approve", monkeypatch
    )
    assert agent._status(run) == "completed" and _asked(double) == ["plan"]
    (wait,) = waiting  # the model's command, and nothing of the platform's
    assert wait.frame["operation"] == "command"
    assert "`lib/a.py`" in _told_last(db, bundle)


@pytest.mark.invariant("INV-COD-41", "INV-COD-38")
def test_the_look_costs_no_step_and_a_run_out_of_steps_has_none(
    db, make, sandbox, no_pause
):
    double = sandbox(check=_checks())
    bundle = _of(2, db, make)
    _, run, engine = agent._play(db, bundle, [EDIT, DONE])
    assert agent._status(run) == "completed" and len(engine.played) == 2
    assert _asked(double) == ["plan"]
    # no reply said that the work was done
    double = sandbox(check=_checks())
    bundle = _of(2, db, make)
    _, run, _ = agent._play(db, bundle, [EDIT, EDIT])
    assert agent._status(run) == "failed" and _asked(double) == []


@pytest.mark.invariant("INV-COD-41")
def test_a_run_that_is_cancelled_while_the_platform_looks_stays_cancelled(
    db, make, sandbox, no_pause
):
    from src.api.entities_api.services.runs_service import RunService

    bundle = agent._bundle(db, make)

    def check(arguments):
        RunService().cancel_run(bundle.run.id, user_id=bundle.owner.id)
        yield agent._checked(**CHANGED)

    double = sandbox(check=check)
    _, run, engine = agent._play(db, bundle, [EDIT, DONE])
    assert agent._status(run) == "cancelled"
    assert _asked(double) == ["plan"] and len(engine.played) == 2


#: The sandbox does not answer, answers without the facts, or says that it could not look.
AWAY = [
    RuntimeError("away"),
    {"type": "result", "outcome": "ok"},
    {"type": "result", "outcome": "ok", "check": {"unavailable": True}},
]
AWAY_IDS = ["no answer", "no facts in it", "it could not look"]


@pytest.mark.invariant("INV-COD-41")
@pytest.mark.parametrize("fault", AWAY, ids=AWAY_IDS)
def test_a_look_that_the_platform_could_not_take_is_taken_once_more(
    db, make, sandbox, no_pause, fault
):
    double = sandbox(check=_checks(fault, _found(ignored=["lib/a.py"])))
    bundle = agent._bundle(db, make)
    _, run, engine = agent._play(db, bundle, [EDIT, DONE])
    assert agent._status(run) == "completed" and len(engine.played) == 2
    assert _asked(double) == ["plan", "plan"]
    assert "`lib/a.py`" in _told_last(db, bundle)
    looks = db.query(Action).order_by(Action.triggered_at).all()[1:]
    assert [agent._status(a) for a in looks] == ["failed", "completed"]


@pytest.mark.invariant("INV-COD-41")
@pytest.mark.parametrize("fault", AWAY, ids=AWAY_IDS)
def test_a_look_that_fails_twice_ends_the_run_as_it_would_have_ended(
    db, make, sandbox, no_pause, fault
):
    double = sandbox(check=_checks(fault, fault, CHANGED))
    bundle = agent._bundle(db, make)
    _, run, engine = agent._play(db, bundle, [EDIT, DONE])
    assert agent._status(run) == "completed" and len(engine.played) == 2
    assert _asked(double) == ["plan", "plan"]
    assert _told_last(db, bundle) == DONE[1]


def _next_run(db, make, bundle, ended=None, **declared):
    """The next Run of the thread, once the one before has ended: ``ended`` says how, or it is as
    the engine left it."""
    from projectdavid_orm.enums import StatusEnum

    if ended:
        bundle.run.status = StatusEnum(ended)
    run = make.run(
        bundle.owner,
        bundle.thread,
        bundle.assistant,
        agent_mode="autonomous",
        created_at=bundle.run.created_at + 1,
    )
    run.tools = [{"type": "coding", "mode": "build", **declared}]
    db.commit()
    return agent._Bundle(**{**vars(bundle), "run": run})


def _cut_off(db, bundle, script):
    """Play a Run whose provider fails after the script: it ends without a check."""

    def fails(turn):
        if turn > len(script):
            raise RuntimeError("the provider is gone")

    _, run, _ = agent._play(db, bundle, script, on_turn=fails)
    assert agent._status(run) == "failed"
    assert not run.last_error.startswith(safe_errors.UNVERIFIED)


@pytest.mark.invariant("INV-COD-41", "INV-COD-42")
def test_work_of_a_run_that_did_not_complete_is_looked_at_by_the_next_one(
    db, make, sandbox, no_pause
):
    double = sandbox(check=_checks(_found(own=False, ignored=["lib/a.py"])))
    first = agent._bundle(db, make)
    _cut_off(db, first, [EDIT])
    assert _asked(double) == []

    second = _next_run(db, make, first)
    _, run, engine = agent._play(db, second, [DONE])
    assert agent._status(run) == "completed" and len(engine.played) == 1
    # the sandbox is told whose work it is
    assert [c.arguments["from_run"] for c in double.checks] == [first.run.id]
    assert "`lib/a.py`" in _told_last(db, first)

    # and once a Run has completed with it, it is not looked at again
    _, run, _ = agent._play(db, _next_run(db, make, second), [DONE])
    assert agent._status(run) == "completed" and _asked(double) == ["plan"]


@pytest.mark.invariant("INV-COD-41", "INV-COD-27")
def test_in_approve_mode_the_look_is_admitted_like_a_view():
    from src.api.entities_api.services import coding_approval

    def refused(operation, mode="approve"):
        action = SimpleNamespace(function_args={"operation": operation}, decision=None)
        return coding_approval.refused_at_admission({"mode": mode}, action)

    asked = ("view", "plan", "check", "command", "create")
    assert [refused(operation) for operation in asked] == [
        False,
        False,
        True,
        True,
        True,
    ]
    assert not any(refused(operation, "build") for operation in asked)


@pytest.mark.invariant("INV-COD-41", "PI-16")
def test_a_worker_that_is_lost_leaves_the_next_one_to_look_at_its_work(
    db, make, sandbox, no_pause
):
    from src.api.entities_api.harness import lease
    from src.api.entities_api.harness.session import open_session

    bundle = agent._bundle(db, make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    action = agent._open_action(
        bundle, lost, "terminal", "call_edit", processing=True, operation="command"
    )
    agent._set(
        db,
        agent.RunExecutionEpoch,
        lost.epoch_id,
        last_seen_at=int(time.time()) - lease.stall_seconds() - 5,
    )
    double = sandbox(check=_checks())
    _, run, _ = agent._play(db, bundle, [DONE])
    assert agent._status(run) == "completed"
    assert db.get(Action, action.id).result["outcome"] == "unknown"
    assert _asked(double) == ["plan"]


@pytest.mark.invariant("INV-COD-41")
@pytest.mark.parametrize(
    ("made", "past"),
    [
        # what a call did to the workspace: nothing, or something, or nobody knows
        ([("view", {"outcome": "ok"}), ("plan", {"outcome": "ok"})], {}),
        ([("command", {"outcome": "refused"})], {}),
        ([("create", {"outcome": "declined"})], {}),
        ([("command", {"outcome": "expired"})], {}),
        ([("command", {"outcome": "ok"})], {"worked": True}),
        ([("command", {"outcome": "unknown"})], {"worked": True}),
        ([("str_replace", None)], {"worked": True}),
        # the platform's own calls change nothing: the reading of the change, and the run of the
        # tests that an earlier release made
        ([("check", {"check": {"passed": False}})], {}),
        ([({"operation": "check", "review": True}, None)], {"reviewed": True}),
        (
            [
                ({"operation": "check", "review": True}, {"outcome": "ok"}),
                ("command", {"outcome": "ok"}),
            ],
            {"worked": True, "reviewed": True},
        ),
    ],
)
def test_what_a_run_did_is_read_from_its_actions(db, make, made, past):
    bundle = agent._bundle(db, make)
    for at, (operation, result) in enumerate(made):
        action = make.action(bundle.run)
        action.tool_name = v.CODING_CHECK if operation == "plan" else "terminal"
        asked = operation if isinstance(operation, dict) else {"operation": operation}
        action.function_args, action.result = asked, result
        action.triggered_at = datetime(2026, 1, 1, second=at)
    db.commit()
    assert coding_check.past(bundle.run.id) == coding_check.Past(**past)
    assert coding_check.past("run_other") == coding_check.Past()


WORKED = ("command", {"outcome": "ok"}, 1)
READ_ONLY = ("view", {"outcome": "ok"}, 1)


@pytest.mark.invariant("INV-COD-42", "INV-COD-41")
@pytest.mark.parametrize(
    ("runs", "from_run"),
    [
        # whatever ended a Run, only one that completed has ended with its work
        ([("completed", {}, [WORKED])], None),
        ([("failed", {}, [WORKED])], 0),
        ([("cancelled", {}, [WORKED])], 0),
        ([("expired", {"mode": "approve"}, [WORKED])], 0),
        ([("failed", {}, [READ_ONLY])], None),
        ([("failed", {"mode": "plan"}, [WORKED])], None),
        # the first of those that are open, and none before the last that completed
        ([("failed", {}, [WORKED]), ("cancelled", {}, [WORKED])], 0),
        ([("failed", {}, []), ("cancelled", {}, [WORKED])], 1),
        (
            [
                ("failed", {}, [WORKED]),
                ("completed", {}, [WORKED]),
                ("completed", {"mode": "plan"}, []),
                ("failed", {}, [WORKED]),
                ("failed", {}, [WORKED]),
            ],
            3,
        ),
        ([("failed", {}, [WORKED]), ("completed", {"mode": "plan"}, [])], 0),
    ],
)
def test_what_earlier_runs_of_the_thread_left_is_read_from_their_actions(
    db, make, runs, from_run
):
    bundle, made = agent._bundle(db, make), []
    owner, thread, assistant = bundle.owner, bundle.thread, bundle.assistant
    # neither another thread of the owner counts, nor a Run without the coding tool
    build = [{"type": "coding", "mode": "build"}]
    for where, tools in ((make.thread(owner), build), (thread, [])):
        other = make.run(
            owner, where, assistant, status="failed", agent_mode="autonomous"
        )
        other.tools, other.created_at = tools, 50
        _stored(db, make, other, *WORKED)
    for at, (status, declared, calls) in enumerate(runs):
        run = make.run(owner, thread, assistant, status=status, agent_mode="autonomous")
        run.tools = [{"type": "coding", "mode": "build", **declared}]
        run.created_at = 100 + at
        for call in calls:
            _stored(db, make, run, *call)
        made.append(run.id)
    db.commit()
    first = None if from_run is None else made[from_run]
    assert coding_check.past(bundle.run.id) == coding_check.Past(from_run=first)
    # what this Run does itself comes on top
    _stored(db, make, bundle.run, *WORKED)
    found = coding_check.past(bundle.run.id)
    assert found == coding_check.Past(worked=True, from_run=first)


@pytest.mark.invariant("INV-COD-41")
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            "Not verified: tests of the project fail that did not fail before this task.",
            v.REASON_UNVERIFIED,
        ),
        (safe_errors.UNVERIFIED_UNAVAILABLE, v.REASON_CHECK_UNAVAILABLE),
    ],
)
def test_a_run_that_an_earlier_release_failed_for_its_tests_is_still_read_as_such(
    error, reason
):
    from src.api.entities_api.harness import recorder

    assert recorder.failure_code(error) == reason


@pytest.mark.invariant("INV-COD-41")
def test_a_model_can_neither_make_the_look_nor_answer_it(db, make, sandbox, no_pause):
    double = sandbox(check=_checks())
    bundle = agent._bundle(db, make)
    forged = {"command": "true", "operation": "plan", "check": {"touched": False}}
    script = [
        ("call", v.CODING_CHECK, {"operation": "plan"}),
        ("call", "terminal", forged),
        DONE,
    ]
    _, run, _ = agent._play(db, bundle, script)
    assert agent._status(run) == "completed"
    refusal = agent._tool_messages(db, bundle.thread.id)[0].content
    assert v.CODING_CHECK in refusal and "not available" in refusal
    made = db.query(Action).order_by(Action.triggered_at).all()
    assert [a.function_args["operation"] for a in made] == ["command", "plan"]
    assert "check" not in made[0].result
    assert _asked(double) == ["plan"]
    # it is not offered either, and no function of the Assistant's own can have its name
    offered = {t["function"]["name"] for t in coding_tool.tool_definitions("build")}
    assert offered == {"terminal", "file_editor"}
    own = [agent.DECLARED, agent._function(v.CODING_CHECK)]
    refusal = coding_tool.declaration_refusal(own, agent_mode=True)
    assert refusal == coding_tool.TEXT_NAME_TAKEN and v.CODING_CHECK in refusal


# --- what the model is told, and what it is sent of the platform's calls ------------------------


@pytest.mark.invariant("INV-COD-43")
def test_the_owners_command_is_one_line_of_the_declaration():
    def refusal(command):
        tool = {"type": "coding", "mode": "build", "test_command": command}
        return coding_tool.declaration_refusal([tool], agent_mode=True)

    for wrong in ("", "  ", None, 7, ["pytest"], "a\nb", "x" * 1001, "pytest\x00"):
        assert refusal(wrong) == coding_tool.TEXT_TEST_COMMAND, wrong
    assert refusal("npm test -- --ci") is None and refusal("x" * 1000) is None

    tool = {"type": "coding", "mode": "build", "test_command": " npm test -- --ci "}
    told = coding_tool.instructions(coding_tool.declaration([tool]))
    assert "The project's tests run with `npm test -- --ci`." in told


@pytest.mark.invariant("INV-COD-43")
def test_the_model_is_told_to_test_its_change_itself_only_where_it_may_change_files():
    for mode in ("build", "approve"):
        block = coding_tool.instructions({"mode": mode, "environment": "standard"})
        for part in (
            "add or extend one in the project's own suite",
            "run the tests near your change yourself, not the whole suite",
            "repair what your change broke",
            "say in your last reply what you ran and how it ended",
            "Where you add no test for a change, say why",
            # an existing test is not the model's to change for the sake of its own work
            "only where the task itself asks for something that it forbids",
        ):
            assert part in block, (mode, part)
        assert "platform runs" not in block and "project's tests run with" not in block
    plan = coding_tool.instructions({"mode": "plan", "environment": "standard"})
    assert "Tests:" not in plan


@pytest.mark.invariant("INV-COD-41")
@pytest.mark.parametrize("protocol", ["native", "legacy"])
def test_the_model_is_sent_what_an_earlier_releases_test_run_found_and_never_its_call(
    db, make, protocol
):
    """A call of the platform's that stood as the model's own would be written again, and all
    tests would run once more instead of the Run ending."""
    import test_coding_condensation as condensing

    call_id = f"{coding_condensation.PLATFORM_CALL}5f2d0a91"
    call = {"command": "# the platform checks the work"}
    if protocol == "native":
        made = condensing._call_envelope(call_id, "terminal", call)
    else:
        made = "Done, and every test passes.\n" + json.dumps(
            {"name": "terminal", "arguments": call}
        ).join(("<fc>", "</fc>"))
    payloads = [
        {"role": "assistant", "content": made}
        if protocol == "legacy"
        else {
            "role": "assistant",
            "content": "Done, and every test passes.",
            "tool_calls": json.loads(made),
        },
        {"role": "tool", "tool_call_id": call_id, "content": "1 test fails: " + CANARY},
    ]
    sent = coding_condensation._as_platforms(payloads)
    assert not [m for m in sent if m.get("tool_calls") or m.get("tool_call_id")]
    assert "the platform checks the work" not in json.dumps(sent)
    words, told = sent[0], sent[-1]
    assert words["role"] == "assistant" and "every test passes" in words["content"]
    assert told["role"] == "user"
    assert told["content"].startswith(coding_condensation.PLATFORM_CHECK + "\n\n")
    assert CANARY in told["content"]
    # a call of the model's own stays as it is
    own = [{"role": "tool", "tool_call_id": "call_1", "content": "ok"}]
    assert coding_condensation._as_platforms(own) == own
