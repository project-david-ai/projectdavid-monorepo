"""The look at what a coding Run changed, in the real gVisor runtime (spec 016, INV-COD-41, 42).

At the end of a coding Run that may have changed its workspace, the sandbox looks at what differs
(contract ``work-check.md``). It runs nothing of the project. What it concludes is proven offline
in ``tests/invariants/test_coding_check.py``. These probes show the parts that only the real
runtime can show: that the look leaves the session as it was, that the starting state cannot be
changed, and that the environment ``standard`` can run the tests of a Python and of a JavaScript
project without a network, as the model is told to do (INV-COD-43).
"""

from __future__ import annotations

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


def _look(coding, admission) -> dict:  # noqa: F811
    async def ignore(_text):
        return None

    return coding.run(
        coding.service.call(admission, "check", {"action": "plan"}, ignore)
    )


def _files(directory: str) -> dict[str, bytes]:
    root = Path(directory)
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_the_look_at_the_change_leaves_the_session_as_it_was_gvisor(
    coding,  # noqa: F811
):
    files = {**PYTHON, ".gitignore": "local_*.py\n"}
    admission = _project(coding, "thread_look", files)
    paths = coding.service.store.paths(OWNER, "thread_look")
    made = "echo X=1 > repro_add.py && echo Y=2 > local_settings.py"
    coding.terminal(admission, f"{FIX} && {NEW_TEST} && {made} && export SEEN=yes")
    before = _files(paths.tree), _files(paths.baseline)
    # what /tmp holds, and which processes run: with no process of the look itself, which a count
    # taken in a pipeline holds or not by how fast its parts start
    look = "echo $(ls -A /tmp) /proc/[0-9]*"
    seen = _last_line(coding.terminal(admission, look))
    assert "home" in seen, seen

    told = _look(coding, admission)

    facts = told["check"]
    assert told["outcome"] == "ok" and facts["unavailable"] is False, told
    assert facts["touched"] is True and facts["own"] is True, facts
    assert facts["documents"] is False and facts["changed"] == 3, facts
    assert facts["added"] == ["repro_add.py", "tests/test_add.py"], facts
    assert facts["loose"] == ["repro_add.py"], facts
    assert facts["ignored"] == ["local_settings.py"], facts
    assert "+    return a + b" in facts["diff"], facts
    assert (_files(paths.tree), _files(paths.baseline)) == before
    assert _last_line(coding.terminal(admission, look)) == seen
    assert _last_line(coding.terminal(admission, "echo $SEEN")) == "yes"
    # nothing in the session can change the state that the thread began with
    start = coding.service.environments["standard"].start_path
    refused = coding.terminal(admission, f"touch {start}/calc.py")
    assert refused["exit_code"] != 0 and "Read-only" in refused["text"], refused


def test_a_later_run_is_told_what_is_new_since_the_files_that_it_found_gvisor(
    coding,  # noqa: F811
):
    first = _project(coding, "thread_later", PYTHON)
    coding.terminal(first, f"{FIX} && {NEW_TEST} && ln -s calc.py same.py")
    assert _look(coding, first)["check"]["changed"] == 3
    coding.run(coding.service.close_run(first.run_id, "run_ended"))

    later = _admission("thread_later", run="later")
    breaks = "sed -i '0,/a + b/s//a * b + 1/' calc.py && rm same.py"
    assert coding.terminal(later, breaks)["exit_code"] == 0
    facts = _look(coding, later)["check"]
    assert facts["changed"] == 2 and facts["added"] == [], facts
    assert "-    return a + b" in facts["diff"], facts
    assert "+    return a * b + 1" in facts["diff"], facts
    assert "test_add" not in facts["diff"], facts


def test_the_environment_runs_a_projects_tests_without_a_network_gvisor(
    coding,  # noqa: F811
):
    """The model runs the tests near its change itself (INV-COD-43), in the environment
    ``standard``, which has no network."""
    files = {
        **PYTHON,
        "package.json": json.dumps(
            {"name": "calc", "version": "1.0.0", "scripts": {"test": "node --test"}}
        ),
        "calc.js": "exports.sub = (a, b) => a - b;\n",
        "calc.test.js": (
            "const test = require('node:test');\nconst assert = require('node:assert');\n"
            "const calc = require('./calc');\n"
            "test('sub', () => assert.strictEqual(calc.sub(3, 1), 2));\n"
        ),
    }
    admission = _project(coding, "thread_tools", files)
    python = coding.terminal(admission, "python -m pytest -q tests/test_calc.py")
    assert python["exit_code"] == 1, python
    assert "1 failed, 1 passed" in python["text"], python
    node = coding.terminal(admission, "npm test")
    assert node["exit_code"] == 0 and "pass 1" in node["text"], node


def test_the_look_leaves_a_running_command_in_the_terminal_gvisor(
    coding,  # noqa: F811
):
    admission = _project(coding, "thread_busy", PYTHON)
    running = coding.terminal(admission, "sleep 300", timeout=1)
    assert running["still_running"] is True, running
    assert _look(coding, admission)["check"]["touched"] is False
    still = coding.terminal(admission, "", timeout=1)
    assert still["still_running"] is True, still
    assert "goes on as background command" not in still["text"], still
    coding.terminal(admission, "", reset=True)
    assert coding.terminal(admission, "(exit 7)")["exit_code"] == 7
    assert _look(coding, admission)["check"]["touched"] is False
    assert _last_line(coding.terminal(admission, "echo $?")) == "7"
    coding.run(coding.service.close_run(admission.run_id, "run_ended"))
    plan = _admission("thread_busy", mode="plan", run="plan")
    assert _look(coding, plan)["outcome"] == "refused"
