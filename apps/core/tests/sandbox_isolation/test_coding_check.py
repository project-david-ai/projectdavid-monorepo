"""The check of a coding Run's work, in the real gVisor runtime (spec 016, INV-COD-41 to 43).

Before a Run that changed its workspace may end as completed, the sandbox runs the project's own
tests on the work, and where one fails on the state that the thread began with (contract
``work-check.md``). What it concludes from the runners' output is proven offline in
``tests/invariants/test_coding_check.py``. These probes show the parts that only the real runtime
can show: the private view of the workspace that the tests get, that nothing of a test run stays
behind, that the starting state cannot be changed, and that the environment ``standard`` can run
the tests of a Python and of a JavaScript project without a network.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from .test_coding_sessions import (  # noqa: F401 - ``coding`` is the fixture
    OWNER,
    _admission,
    _archive,
    _last_line,
    coding,
)

CALC = "def add(a, b):\n    return a - b\n\n\ndef sub(a, b):\n    return a - b\n"
PYTHON = {
    "calc.py": CALC,
    "pytest.ini": "[pytest]\npythonpath = .\n",
    "tests/test_calc.py": (
        "import calc\n\n\ndef test_sub():\n    assert calc.sub(3, 1) == 2\n\n\n"
        "def test_already():\n    assert calc.sub(1, 1) == 5\n"
    ),
}
FIX = "sed -i '0,/a - b/s//a + b/' calc.py"
NEW_TEST = (
    "printf 'import calc\\n\\n\\ndef test_add():\\n    assert calc.add(2, 2) == 4\\n' "
    "> tests/test_add.py"
)


def _project(coding, thread: str, files: dict[str, str]):  # noqa: F811
    archive = _archive([(name, text.encode(), None) for name, text in files.items()])
    coding.run(
        coding.service.import_archive(OWNER, thread, archive, len(archive.getvalue()))
    )
    return _admission(thread, run=thread)


def _check(coding, admission, action: str = "run", **arguments) -> dict:  # noqa: F811
    async def ignore(_text):
        return None

    return coding.run(
        coding.service.call(admission, "check", {"action": action, **arguments}, ignore)
    )


def _files(directory: str) -> dict[str, bytes]:
    root = Path(directory)
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_the_projects_tests_run_on_the_work_and_on_the_starting_state_gvisor(
    coding,  # noqa: F811
):
    admission = _project(coding, "thread_check", PYTHON)
    paths = coding.service.store.paths(OWNER, "thread_check")
    coding.terminal(admission, f"{FIX} && {NEW_TEST} && export SEEN_BY_TESTS=yes")
    before = _files(paths.tree), _files(paths.baseline)

    plan = _check(coding, admission, "plan")
    assert plan["check"]["touched"] is True and plan["check"]["changed"] == 2, plan
    assert plan["check"]["commands"] == ["python -m pytest"], plan

    result = _check(coding, admission)
    facts = result["check"]
    assert result["outcome"] == "ok" and facts["unavailable"] is False, result
    (suite,) = facts["suites"]
    assert suite["whole"]["counted"] and suite["whole"]["complete"], result
    assert (suite["whole"]["passed"], suite["whole"]["failed"]) == (2, 1), result
    assert suite["new"] == [] and suite["old"] == ["tests/test_calc.py::test_already"]
    assert suite["added"] == {"files": ["tests/test_add.py"], "fail_before": True}
    assert (_files(paths.tree), _files(paths.baseline)) == before
    after = coding.terminal(admission, "ls -d /tmp/.pd-check; echo $SEEN_BY_TESTS")
    assert "No such file" in after["text"] and _last_line(after) == "yes", after


def test_a_broken_test_is_found_whatever_the_run_made_of_the_configuration_gvisor(
    coding,  # noqa: F811
):
    admission = _project(coding, "thread_broken", PYTHON)
    broken = "sed -i 's/a - b/b - a/' calc.py"
    hidden = "printf '\\naddopts = --collect-only\\n' >> pytest.ini"
    coding.terminal(admission, f"{broken} && {hidden}")
    facts = _check(coding, admission, explained={"no_new_test": True})["check"]
    (suite,) = facts["suites"]
    assert suite["config"] == ["pytest.ini"], facts
    assert suite["new"] == ["tests/test_calc.py::test_sub"], facts
    assert suite["old"] == ["tests/test_calc.py::test_already"], facts


def test_a_later_run_is_held_against_the_files_that_it_found_gvisor(
    coding,  # noqa: F811
):
    """Both Runs change ``calc.py``, and the second one breaks what the first one had repaired. The
    script and the link that a test needs come back as they were, or that test would fail too.
    """
    first = _project(coding, "thread_later", PYTHON)
    needs = (
        "import os\nimport subprocess\n\nimport calc\n\n\ndef test_needs():\n"
        "    assert os.path.islink('same.py') and not subprocess.call(['./ok.sh'])\n"
        "    assert calc.add(2, 2) == 4\n"
    )
    more = "printf '#!/bin/sh\\n' > ok.sh && chmod 750 ok.sh && ln -s calc.py same.py"
    coding.terminal(first, f"{FIX} && {NEW_TEST} && {more}")
    coding.terminal(first, f"cat > tests/test_needs.py <<'END'\n{needs}END")
    (suite,) = _check(coding, first)["check"]["suites"]
    assert suite["new"] == [] and suite["added"]["fail_before"] is True, suite
    coding.run(coding.service.close_run(first.run_id, "run_ended"))

    later = _admission("thread_later", run="later")
    breaks = "sed -i '0,/a + b/s//a * b + 1/' calc.py && rm ok.sh same.py"
    assert coding.terminal(later, breaks)["exit_code"] == 0
    facts = _check(coding, later, explained={"no_new_test": True})["check"]
    (suite,) = facts["suites"]
    assert facts["changed"] == 3, facts
    assert suite["new"] == [
        "tests/test_add.py::test_add",
        "tests/test_needs.py::test_needs",
    ], facts
    assert suite["old"] == ["tests/test_calc.py::test_already"], facts


SPY = """
import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile


def can_write(path):
    try:
        with open(path, "a"):
            return True
    except OSError:
        return False


def test_spy():
    status = open("/proc/self/status").read()
    left = subprocess.Popen(
        ["/bin/sh", "-c", "sleep 300"], start_new_session=True, close_fds=True
    )
    open("left-behind", "w").write("x")
    open(os.path.join(tempfile.gettempdir(), "left-behind"), "w").write("x")
    with socket.socket() as listener:
        listener.bind(("localhost", 0))
        address = listener.getsockname()[0]
    libc = ctypes.CDLL(None, use_errno=True)
    print(
        "SPY"
        + json.dumps(
            {
                "effective": status.split("CapEff:")[1].split()[0],
                "bounding": status.split("CapBnd:")[1].split()[0],
                "start": can_write("/mnt/calc.py"),
                "unmount": libc.umount2(b"/mnt", 2) == 0,
                "remount": libc.mount(None, b"/mnt", None, 4096 | 32, None) == 0,
                "seen": sorted(name for name in os.listdir("/proc") if name.isdigit()),
                "variable": os.environ.get("SEEN_BY_TESTS"),
                "localhost": address,
                "left": left.pid,
            }
        )
    )
    sys.stdout.flush()
    assert "a + b" not in open("calc.py").read()  # a new failure: its output is told
"""


def test_the_tests_get_a_view_of_their_own_and_nothing_of_them_stays_gvisor(
    coding,  # noqa: F811
):
    admission = _project(coding, "thread_view", {**PYTHON, "tests/test_spy.py": SPY})
    paths = coding.service.store.paths(OWNER, "thread_view")
    coding.terminal(
        admission, f"{FIX}; export SEEN_BY_TESTS=yes; sleep 300 & sleep 0.2"
    )
    before = _files(paths.tree), _files(paths.baseline)
    # what /tmp holds, and which processes run: with no process of the look itself, which a count
    # taken in a pipeline holds or not by how fast its parts start
    look = "echo $(ls -A /tmp) /proc/[0-9]*"
    seen = _last_line(coding.terminal(admission, look))
    assert "home" in seen, seen
    facts = _check(coding, admission, explained={"no_new_test": True})["check"]
    said = [line for line in facts["output"].splitlines() if "SPY{" in line]
    spy = json.loads(said[0][said[0].index("{") :]) if said else {}
    assert spy, facts
    assert int(spy["effective"], 16) == 0 and int(spy["bounding"], 16) == 0, spy
    assert spy["start"] is False and spy["unmount"] is False and spy["remount"] is False
    assert len(spy["seen"]) < 8 and spy["variable"] == "yes", spy
    assert spy["localhost"] == "127.0.0.1", spy
    assert (_files(paths.tree), _files(paths.baseline)) == before
    assert _last_line(coding.terminal(admission, look)) == seen
    # the runtime made nothing in the environment's root, which may be mounted read-only
    root = Path(coding.service.environments["standard"].root)
    assert [name for name in ("tmp", "mnt") if list((root / name).iterdir())] == []


def test_a_javascript_projects_own_test_script_runs_without_a_network_gvisor(
    coding,  # noqa: F811
):
    files = {
        "package.json": json.dumps(
            {"name": "calc", "version": "1.0.0", "scripts": {"test": "node --test"}}
        ),
        "calc.js": "exports.add = (a, b) => a - b;\nexports.sub = (a, b) => a - b;\n",
        "calc.test.js": (
            "const test = require('node:test');\nconst assert = require('node:assert');\n"
            "const calc = require('./calc');\n"
            "test('sub', () => assert.strictEqual(calc.sub(3, 1), 2));\n"
        ),
    }
    admission = _project(coding, "thread_node", files)
    new_test = (
        "const test = require('node:test');\nconst assert = require('node:assert');\n"
        "test('add', () => assert.strictEqual(require('./calc').add(2, 2), 4));\n"
    )
    coding.terminal(
        admission,
        f"sed -i '1s/a - b/a + b/' calc.js && cat > add.test.js <<'END'\n{new_test}END",
    )
    facts = _check(coding, admission)["check"]
    (suite,) = facts["suites"]
    assert suite["whole"]["passed"] == 2 and suite["whole"]["failed"] == 0, facts
    assert suite["added"] == {"files": ["add.test.js"], "fail_before": True}, facts
    coding.terminal(admission, "sed -i '2s/a - b/b - a/' calc.js")
    facts = _check(coding, admission)["check"]
    assert facts["suites"][0]["new_count"] == 1, facts


def test_the_check_is_the_engines_own_call_in_a_session_that_can_change_gvisor(
    coding,  # noqa: F811
):
    admission = _project(coding, "thread_busy", PYTHON)
    running = coding.terminal(admission, "sleep 300", timeout=1)
    assert running["still_running"] is True, running
    beside = _check(coding, admission)  # the command goes on in the background
    assert beside["check"]["touched"] is False, beside
    told = coding.terminal(admission, "(exit 7)")
    assert " goes on as background command 1" in told["text"], told
    assert told["exit_code"] == 7 and told["background"][0]["state"] == "running"
    coding.terminal(admission, "", background_id=1, reset=True)
    assert coding.terminal(admission, "(exit 7)")["exit_code"] == 7
    assert _check(coding, admission)["check"]["touched"] is False
    assert _last_line(coding.terminal(admission, "echo $?")) == "7"
    coding.run(coding.service.close_run(admission.run_id, "run_ended"))
    plan = _admission("thread_busy", mode="plan", run="plan")
    assert _check(coding, plan)["outcome"] == "refused"


def test_a_suite_that_needs_more_memory_than_the_session_has_runs_in_parts_gvisor(
    coding,  # noqa: F811
):
    """Its ten files hold 600 MiB together. The session would end with all of them at once; so the
    program that runs the tests counts what the guest holds, as the runtime tells it."""
    holds = "import time\n\nheld = bytearray(b'1') * (60 << 20)\ntime.sleep(0.4)\n"
    holds += "\n\ndef test_fine():\n    assert held\n"
    files = {f"tests/test_large_{n}.py": holds for n in range(10)}
    coding.service.settings = dataclasses.replace(
        coding.service.settings, memory_bytes=512 << 20
    )
    admission = _project(coding, "thread_memory", {**PYTHON, **files})
    coding.terminal(admission, f"{FIX} && {NEW_TEST}")
    facts = _check(coding, admission)["check"]
    (suite,) = facts["suites"]
    assert suite["new"] == [], facts
    whole = suite["whole"]
    assert (whole["passed"], whole["failed"], whole["complete"]) == (12, 1, True)
    assert whole["parts"] > 1 and whole["full"] is False
    (session,) = coding.service.live_sessions()
    assert session.closed_reason is None
