"""The harness itself: production code comes from the configured code root.

The mutation runner points ``INVARIANTS_CODE_ROOT`` at a mutated copy of the code. Its pre-flight
runs this module against that copy first, so a kill can never come from testing the checkout.
"""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

import mysql_server
from catalogue import REPO_ROOT, SUITE_DIR, load_module
from error_text_scan import error_text_sites, sites_in
from invariant_support import answer


@pytest.mark.parametrize(
    "module",
    [
        "src.api.entities_api",
        "entities_api",
        "projectdavid_orm",
        "projectdavid_common",
        "projectdavid_services",
        "projectdavid",
        "projectdavid_platform",
    ],
)
def test_production_code_is_imported_from_the_code_root(module, code_root):
    origin = Path(importlib.import_module(module).__file__).resolve()
    assert origin.is_relative_to(
        code_root
    ), f"{module} came from {origin}, not {code_root}"


def test_ci_gives_the_mysql_tests_the_server_that_the_platform_ships():
    """Without a server those tests are skipped, so a job that starts none would prove nothing;
    and what holds on another image than the platform's need not hold for the platform.
    """
    workflow = REPO_ROOT / ".github/workflows/_invariants.yml"
    job = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["suite"]
    compose = REPO_ROOT / "packages/platform/docker-compose.yml"
    shipped = yaml.safe_load(compose.read_text(encoding="utf-8"))["services"]
    image = shipped["db"]["image"]
    assert "@sha256:" in image
    assert job["services"]["mysql"]["image"] == (
        f"${{{{ matrix.tests == 'mysql' && '{image}' || '' }}}}"
    )
    for tests in _jobs_of(job):
        assert tests.count("mysql") == 1

    # its address, under the name that the suite and the kill list's runner read, for every step
    runner = load_module("run_kill_list", SUITE_DIR / "mutation/run_kill_list.py")
    assert job["env"][mysql_server.URL] and runner.MYSQL_URL == mysql_server.URL
    # and the runner knows the tests that need it by their modules' names
    marked = {
        module.name
        for module in SUITE_DIR.glob("test_*.py")
        if "\npytestmark = pytest.mark.mysql\n" in module.read_text(encoding="utf-8")
    }
    assert marked == {
        path.name for path in SUITE_DIR.glob(f"{runner.MYSQL_MODULES}*.py")
    }
    assert marked


def _jobs_of(job) -> tuple[list[str], list[str]]:
    """What each job of the workflow runs: for the nightly kill list, then for a change."""
    nightly, change = re.findall(r"'(\[[^']*\])'", job["strategy"]["matrix"]["tests"])
    return json.loads(nightly), json.loads(change)


def test_ci_runs_every_part_of_the_kill_list_and_of_the_suite():
    """Both are spread over jobs. A part that no job runs is a part of the faults that nobody looks
    for any more, or of the tests, and every job that does run is still green."""
    workflow = REPO_ROOT / ".github/workflows/_invariants.yml"
    job = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["suite"]
    nightly, change = _jobs_of(job)
    runner = load_module("run_kill_list", SUITE_DIR / "mutation/run_kill_list.py")
    ids = [m["id"] for m in runner.load() if not runner.needs_mysql(m)]
    for jobs in (nightly, change):
        parts = [runner.part_of(ids, tests) for tests in jobs if tests != "mysql"]
        assert sorted(one for part in parts for one in part) == sorted(ids)
    # the parts are what the jobs give to the runner, and to the suite
    steps = {step.get("name"): step.get("run") for step in job["steps"]}
    assert (
        "${{ matrix.tests != 'mysql' && format('--part {0}', matrix.tests) || '' }}"
        in steps["Fast suite (everything except the kill list)"]
    )
    assert (
        "${{ matrix.tests == 'mysql' && '--mysql' || format('--part {0}', matrix.tests) }}"
        in steps["Required mutation kill list"]
    )


@pytest.mark.parametrize("which", ["0/3", "4/3", "3", "/3", "1/0", "1/3 ", "-1/3"])
def test_a_part_of_the_kill_list_that_does_not_exist_is_refused(which):
    """It would run nothing, or everything, under the name of a part."""
    runner = load_module("run_kill_list", SUITE_DIR / "mutation/run_kill_list.py")
    with pytest.raises(runner.KillListError):
        runner.part_of(["M-1", "M-2", "M-3"], which)
    with pytest.raises(runner.KillListError):
        runner.part_of(["M-1"], "2/2")


def test_the_parts_of_the_suite_are_its_tests_each_of_them_once():
    """With the option that the jobs of a change use, on one small module. A part that does not
    exist ends the run, and does not pass for one without tests."""
    command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "test_structure.py"]
    asked = [[], ["--part", "1/2"], ["--part", "2/2"], ["--part", "3/2"]]
    runs = [
        subprocess.Popen(
            command + more, cwd=SUITE_DIR, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        for more in asked
    ]
    said = [run.communicate(timeout=300) for run in runs]
    assert [run.returncode for run in runs] == [0, 0, 0, pytest.ExitCode.USAGE_ERROR]
    assert "--part '3/2' is not K/N with K from 1 to N" in said[3][1]
    whole, first, second = (
        re.findall(r"^\S+::\S+$", out, re.M) for out, _ in said[:3]
    )
    assert len(whole) > 2 and (first, second) == (whole[::2], whole[1::2])


def test_answer_blanks_the_longest_asked_id_first_and_ignores_empty_ones():
    """``answer()`` is what makes a foreign id and a missing id comparable (INV-IAM-08).

    A text may repeat the ids the caller asked about. They are blanked, so that two refusals
    compare equal exactly when nothing but those ids differs; a fragment of an id that contains
    another id, or a text rewritten around an empty id, would make the comparison lie.
    """
    from fastapi import HTTPException

    def refuse(detail):
        raise HTTPException(status_code=404, detail=detail)

    async def refuse_later(detail):
        raise HTTPException(status_code=404, detail=detail)

    blank = (404, "Run <asked> not found")
    text = "Run run_1234 not found"
    # an id that contains another id leaves no fragment of itself, whatever the order
    assert answer(refuse, text, asked=("run_1", "run_1234")) == blank
    assert answer(refuse, text, asked=("run_1234", "run_1")) == blank
    # every occurrence of every asked id goes
    assert answer(refuse, "run_9, run_9 and thr_9", asked=("run_9", "thr_9")) == (
        404,
        "<asked>, <asked> and <asked>",
    )
    # an empty id cannot rewrite the text
    assert answer(refuse, "Run not found", asked=("",)) == (404, "Run not found")
    # a coroutine is run to completion and refuses in the same words
    assert answer(refuse_later, text, asked=("run_1234",)) == blank
    # a call that returns is not a refusal, and an error that is not a refusal is not swallowed
    assert answer(lambda: 7) == (None, 7)
    with pytest.raises(KeyError):
        answer(lambda: {}["missing"])


# What the scan of INV-ARC-03 must find, and must leave alone. The handler is the unit: each
# snippet is one ``except Exception as exc`` block and ``SENT`` ones put the text of ``exc`` where
# a client, a stream, a tool result or a stored field can read it.
SENT = {
    "an f-string in an HTTP detail": 'raise HTTPException(500, detail=f"Failed: {exc}")',
    "str() in a returned result": 'return {"error": str(exc)}',
    "repr() in a stored field": "run.last_error = repr(exc)",
    "an f-string in a streamed frame": 'yield json.dumps({"content": f"Stream error: {exc}"})',
    "a % format": 'message = "failed %s" % exc',
    "a .format call": 'message = "failed {}".format(exc)',
    "the args of the exception": "errors.append(exc.args[0])",
    "the detail of the exception": 'await socket.send_json({"detail": exc.detail})',
    "the response of a provider error": "body = exc.response.text",
    "a text attribute read with getattr": 'detail = getattr(exc, "detail", "x")',
    "a traceback text": "report = traceback.format_exc()",
    "a plain HTTP detail that is the exception": "raise HTTPException(500, detail=exc)",
    "a function of ours that is not one of the helpers": 'return f"Error: {describe(exc)}"',
    "a SafeError built from the text": 'raise SafeError(f"bad: {exc}")',
    "a subclass of SafeError built from the text": "raise Planned(str(exc))",
    "text inside an if block": 'if retry:\n        pass\n    else:\n        return {"e": str(exc)}',
    "text inside a for block": 'for item in items:\n        out.append(f"{item}: {exc}")',
    "text inside a with block": "with lock:\n        state.error = str(exc)",
    "text inside a nested try": "try:\n        pass\n    finally:\n        state.error = str(exc)",
}
KEPT = {
    "a log call with the exception": 'logger.error("failed: %s", exc, exc_info=True)',
    "a log call with an f-string": 'LOG.error(f"failed {exc}")',
    "print and echo": "print(exc)\n    click.echo(str(exc))",
    "a fixed HTTP detail": 'raise HTTPException(500, detail="Internal server error") from exc',
    "the class of the exception": 'return f"{type(exc).__name__}"',
    "a specific handler's text": None,  # built below: it is another kind of handler
    "a wrapping re-raise of a private class": 'raise RuntimeError(f"wrapped {exc}") from exc',
    "reading the text to decide": 'if "timeout" in str(exc):\n        retry = True',
    "numeric attributes": 'raise HTTPException(exc.status_code, detail=f"exit {exc.returncode}")',
    "the status of the response": 'raise SafeError(f"returned {exc.response.status_code}") from exc',
    "the exception handed whole to a helper": 'raise internal_error("op", exc)',
    "a helper that chooses the words": 'words = public_text(exc, "fixed")',
    "the words of a helper inside an f-string": "return f\"Error: {public_text(exc, 'x')}\"",
    "a nested function": "def later():\n        return str(exc)",
    "a handler without a name": None,  # built below
}


def _handler(body, caught="Exception", name="exc"):
    clause = f"except {caught} as {name}:" if name else f"except {caught}:"
    return (
        "class Planned(SafeError):\n    pass\n\n\n"
        f"def f():\n  try:\n    pass\n  {clause}\n    {body}\n"
    )


@pytest.mark.parametrize("name", sorted(SENT))
def test_the_scan_finds_every_way_a_catch_all_sends_the_text_of_its_exception(name):
    found = sites_in(_handler(SENT[name]))
    assert found, f"not found: {name}"


@pytest.mark.parametrize("name", sorted(KEPT))
def test_the_scan_leaves_alone_what_does_not_send_the_text_of_its_exception(name):
    if name == "a specific handler's text":
        source = _handler("return str(exc)", caught="ValueError")
    elif name == "a handler without a name":
        source = _handler("return 'x'", name=None)
    else:
        source = _handler(KEPT[name])
    assert sites_in(source) == [], name


# RuntimeError and OSError carry whatever was wrapped in them, so a handler for one of them is as
# blind as ``except Exception``; the classes below say what the code that raised them chose to say.
WRAPPING = [
    "RuntimeError",
    "OSError",
    "IOError",
    "httpx.RequestError",
    "(ValueError, RuntimeError)",
    "BaseException",
]
PLANNED = [
    "ValueError",
    "KeyError",
    "SyntaxError",
    "json.JSONDecodeError",
    "ValidationError",
    "UsageValidationError",
    "SafeError",
    "Planned",
    "HTTPException",
    "(ValueError, KeyError)",
]


@pytest.mark.parametrize("caught", WRAPPING)
def test_the_scan_also_reads_the_handlers_of_classes_that_wrap_foreign_failures(caught):
    assert sites_in(_handler('return f"failed: {exc}"', caught=caught)), caught


@pytest.mark.parametrize("caught", PLANNED)
def test_the_scan_leaves_alone_the_handlers_of_classes_whose_text_was_written_for_the_caller(
    caught,
):
    assert sites_in(_handler('return f"failed: {exc}"', caught=caught)) == [], caught


def test_the_scan_reads_a_tree_and_skips_the_command_line_tools(tmp_path):
    def write(relative, text):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")

    leak = """
        def go():
            try:
                pass
            except Exception as exc:
                return str(exc)
    """
    write("apps/core/src/api/entities_api/routers/a.py", leak)
    write("apps/core/src/api/entities_api/cli/tool.py", leak)
    write("packages/services/src/projectdavid_services/b.py", leak)
    write("packages/sdk/src/projectdavid/c.py", leak)  # not a server: out of scope
    # a class derived from SafeError in one file is a public exception in every file
    write(
        "apps/core/src/api/entities_api/errors.py",
        """
        class Abort(SafeError):
            pass
        """,
    )
    write(
        "apps/core/src/api/entities_api/services/d.py",
        """
        def go():
            try:
                pass
            except Exception as exc:
                raise Abort(str(exc))
        """,
    )
    assert error_text_sites(tmp_path) == [
        "apps/core/src/api/entities_api/routers/a.py:6",
        "apps/core/src/api/entities_api/services/d.py:6",
        "packages/services/src/projectdavid_services/b.py:6",
    ]
