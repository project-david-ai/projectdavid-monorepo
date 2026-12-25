"""The check of a coding Run's work by the project's own tests (spec 016, contracts/work-check.md).

Like ``helper.py``, which starts it, this program runs INSIDE the session's gVisor sandbox, and
the sandbox service never imports it into its own process. It reads one JSON object on standard
input and answers in JSON lines: ``output`` messages while it works and one ``result``. What it
says is data: the platform decides, by these facts and never by the model's words, whether the
Run may end as completed (INV-COD-41).

- ``state``: which files differ from the state that the thread began with, by digests, and what
  they hold.
- ``plan``: what this Run changed and which commands test the project. It runs nothing of the
  project.
- ``run``: the tests. Each stage has a view of the workspace of its own (an overlay in its own
  namespaces), so that what the tests write is gone with them, and so that the same tests can be
  run on the starting state, which the service mounts read-only. The session's installed packages
  are the same for both states.

The program finds the test command itself, in the owner's setting or in what the project declares,
in the starting state first. The project's text is untrusted: a line of a document counts only when
it is a known test command, and everything runs with the rights that the model's commands have.

Only the standard library, and nothing newer than Python 3.8.
"""

import base64
import contextlib
import csv
import ctypes
import difflib
import errno
import fnmatch
import functools
import hashlib
import json
import os
import re
import select
import shlex
import shutil
import signal
import stat
import subprocess  # nosec B404 - runs the project's tests inside the session's own sandbox
import sys
import time

#: Directories that tools write, never a person: they are no change unless the thread began with them.
MADE = frozenset(
    "node_modules .venv venv __pycache__ .pytest_cache .mypy_cache .ruff_cache .tox .nox .eggs "
    "htmlcov .coverage .gradle .next .nuxt .turbo .cache .idea .vscode .parcel-cache .nyc_output "
    ".hypothesis .ipynb_checkpoints".split()
)
#: People give these names to folders of their code as well. What a tool has built stands beside the
#: file that says what it builds; and an environment of Python's has a file of its own.
BUILT = frozenset("build dist target out coverage".split())
BUILDS = (
    "package.json pyproject.toml setup.py Cargo.toml pom.xml build.gradle build.gradle.kts "
    "CMakeLists.txt".split()
)
#: Files that say something and run nothing: by a name that has no ending or a text's, or by the
#: ending. Those that tools read are no documents, nor is a text in a folder that programs read.
NAMED = re.compile(
    r"(?:^|/)(?:LICEN[CS]E|COPYING|NOTICE|AUTHORS|CONTRIBUTORS|CHANGELOG|CHANGES|README)"
    r"(?:\.(?:md|markdown|rst|txt|adoc|org))?$"
    r"|(?:^|/)(?-i:LICEN[CS]E|COPYING|README)[-_.](?-i:[A-Z0-9])[\w-]*(?:\.\d+)*$",
    re.I,
)
WRITTEN = re.compile(
    r"\.(?:md|markdown|mdx|rst|txt|adoc|org|pdf|png|jpe?g|gif|svg|ico|webp)$", re.I
)
READ_BY_TOOLS = re.compile(
    r"(?:^|/)(?:(?:.*requirements|constraints).*\.txt|CMakeLists\.txt|runtime\.txt)$"
    r"|^(?!docs?/|documentation/)(?:.*/)?(?:templates?|prompts?|fixtures?|data|locales?|i18n"
    r"|resources?|_*snapshots?_*)/.*\.(?:md|markdown|mdx|rst|txt|adoc|org)$",
    re.I,
)
IN_TESTS = re.compile(r"(?:^|/)(?:tests?|__tests__|specs?|testing|e2e)/", re.I)
#: Each folder of such a name in a path. And folders in which tools keep what tests compare with or
#: stand on, wherever the tests are.
TESTS_AT = re.compile(r"(?:^|/)(?:tests?|__tests__|specs?|testing|e2e)(?=/)", re.I)
KEPT_FOR_TESTS = re.compile(r"(?:^|/)(?:testdata|__(?:snapshots|fixtures|mocks)__)/")
#: A file that holds tests, by the names that the test runners look for.
TEST_FILE = re.compile(
    r"(?:^|/)(?:test_[^/]*\.py|[^/]*_test\.py|tests\.py"
    r"|[^/]*[._-](?:test|spec)\.[cm]?[jt]sx?|(?:test|spec)\.[cm]?[jt]sx?|[^/]*_test\.(?:go|exs|rb|dart)"
    r"|test_[^/]*\.rb|[^/]*_spec\.rb|[^/]*(?:Tests?|IT|Spec)\.(?:java|kt|groovy|scala|php|cs|fs))$"
    r"|(?:^|/)__tests__/[^/]+\.[cm]?[jt]sx?$|(?:^|/)tests/[^/]+\.rs$"
)
#: Of all that stands below ``test/`` mocha, ava and Node's own runner take each file for tests, the
#: other runners none. What usually stands beside the tests there holds none.
PLAIN = re.compile(
    r"^(?!(?:.*/)?(?:_*(?:fixtures?|helpers?|support|mocks?|stubs?|data|assets|types)_*/"
    r"|[^/]*\.(?:d|config)\.|(?:setup|helpers?|fixtures?|mocks?|test-utils?)\.))"
    r"(?:.*/)?tests?/.*\.[cm]?[jt]sx?$"
)
PLAIN_RUNNER = re.compile(
    r"\b(?:mocha|ava)\b|\bnode\b.*--test\b|\btest(?:Match|Regex)\b|\binclude\b"
)
#: What a project is specified in: prose below ``specs/`` or ``spec/``. A folder of that name can also
#: hold tests and what they compare with, such as expected output.
SPECIFIED = re.compile(
    r"(?:^|/)specs?/(?:.*/)?[^/]+\.(?:md|markdown|mdx|rst|adoc|org)$", re.I
)
#: Code of languages that have no names for their test files: there a directory of tests says it.
NAMELESS = re.compile(
    r"\.(?:c|cc|cpp|cxx|sh|bash|bats|pl|t|lua|sql|r|jl|hs|ml|swift|cs|fs|clj|erl|zig|nim)$",
    re.I,
)
#: Rust has its tests beside the code that they test.
INSIDE = re.compile(r"#\[(?:\w+::)*test\b")
#: Files that say how the tests of a language run.
SETTINGS = {
    "python": r"\.?pytest\.(?:ini|toml)|conftest\.py|tox\.ini|setup\.cfg|pyproject\.toml|runtests\.py",
    "node": r"package\.json|(?:jest|vitest|karma|playwright)\.(?:conf(?:ig)?|setup)\.\w+"
    r"|setupTests\.\w+|vite\.config\.\w+|\.mocharc(?:\.\w+)?",
    "php": r"phpunit\.xml(?:\.dist)?",
    "ruby": r"\.rspec",
}
#: Those that other tools share have sections, or rules, and only the ones that begin so count.
MAKEFILES = ("Makefile", "makefile", "GNUmakefile")
SHARED = {
    "pyproject.toml": r"\[.*pytest",
    "setup.cfg": r"\[.*pytest",
    "tox.ini": r"\[(?:pytest|testenv)\b",
    **dict.fromkeys(MAKEFILES, r"[^:=]*(?:test|check)[^:=]*:(?!=)"),
}
#: In a ``package.json``: the scripts that run the tests, with those around them, and the fields.
TEST_SCRIPT = re.compile(r"(?:pre|post)?tests?(?![^:._-]).*")
TEST_FIELDS = ("jest", "vitest", "mocha", "ava")
#: A part of a script that starts other scripts of its package, by name.
STARTS_SCRIPTS = re.compile(
    r"\b(?:npm|yarn|pnpm|bun|run-s|run-p|npm-run-all|concurrently)\b"
)
#: What a rule of a Makefile makes itself, beside what it names as its prerequisites.
MAKES = re.compile(r"(?:\$\(MAKE\)|\$\{MAKE\}|\bmake)\s+(?:-\S+\s+)*([\w./-]+)")
RULE = re.compile(r"([^\s:=#][^:=\n]*):(?!=)([^=#;\n]*)")
#: A test command as documents and CI files write it. No shell syntax: such a line is not read.
KNOWN_COMMAND = re.compile(
    r"(?:(?:uv|poetry|pipenv|hatch|pdm) run )?(?:"
    r"(?:python3? -m )?(?:pytest|unittest|nose2)|python3? (?:\S*/)?(?:runtests|manage)\.py"
    r"|(?:npm|yarn|pnpm|bun) (?:run )?test|npx (?:jest|vitest|mocha)|node --test|deno test"
    r"|go test|cargo test|(?:\./)?(?:mvnw?|gradlew?) .*\btest|dotnet test|mix test|ctest"
    r"|(?:bundle exec )?(?:rspec|rake test)|composer test|(?:\./)?vendor/bin/phpunit"
    r"|make (?:test|check))(?: [^;&|<>$`\\(){}]*)?"
)
#: Where a project's documents and CI files stand, in the order in which they are asked.
DOCUMENTED = re.compile(
    r"^(?:AGENTS\.md|CLAUDE\.md|tox\.ini|\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml"
    r"|CONTRIBUTING(?:\.\w+)?|README(?:\.\w+)?)$",
    re.I,
)
#: What declares the tests of the other languages: file, language, command.
DECLARED = (
    ("go.mod", "go", "go test ./..."),
    ("Cargo.toml", "rust", "cargo test"),
    ("pom.xml", "java", "mvn -B test"),
    ("build.gradle", "java", "gradle test"),
    ("build.gradle.kts", "java", "gradle test"),
    (".rspec", "ruby", "bundle exec rspec"),
    ("phpunit.xml", "php", "vendor/bin/phpunit"),
    ("phpunit.xml.dist", "php", "vendor/bin/phpunit"),
    ("mix.exs", "elixir", "mix test"),
)
#: The files that a language is written in: a change in one of them is what its own tests are for.
WRITTEN_IN = {
    "python": r"\.pyi?$",
    "node": r"\.(?:[cm]?[jt]sx?|vue|svelte)$",
    "go": r"\.go$",
    "rust": r"\.rs$",
    "java": r"\.(?:java|kts?|groovy|scala)$",
    "ruby": r"\.rb$",
    "php": r"\.php$",
    "elixir": r"\.exs?$",
}
#: How test runners say what ran. Each number has a name: passed, failed, skipped or ran (all).
COUNTS = tuple(
    re.compile(pattern, re.M)
    for pattern in (
        r"^Ran (?P<ran>\d+) tests? in ",  # unittest and Django
        r"^FAILED \((?:failures=(?P<failed>\d+))?(?:, )?(?:errors=(?P<failed2>\d+))?",
        r"^(?:OK|FAILED) \(.*?skipped=(?P<skipped>\d+)",
        r"^\s*Tests:?\s[^\n]*?(?P<failed>\d+) failed",  # jest and vitest
        r"^\s*Tests:?\s[^\n]*?(?P<passed>\d+) passed",
        r"^\s*Tests:?\s[^\n]*?(?P<skipped>\d+) skipped",
        r"^\s*(?P<passed>\d+) passing\b",  # mocha
        r"^\s*(?P<failed>\d+) failing\b",
        r"^\s*(?P<skipped>\d+) pending\b",
        r"^(?:#|\u2139) pass (?P<passed>\d+)$",  # node --test and TAP
        r"^(?:#|\u2139) fail (?P<failed>\d+)$",
        r"^(?:#|\u2139) (?:skipped|todo) (?P<skipped>\d+)$",
        r"^\s*(?P<passed>\d+) tests? passed$",  # ava
        r"^\s*(?P<failed>\d+) tests? failed$",
        # pytest, where the platform's own plugin is not in it
        r"^(?:=+ )?(?:\d+ \w+, )*(?P<passed>\d+) passed(?:, \d+ \w+)* in \d[\d.]*s\b",
        r"^(?:=+ )?(?:\d+ \w+, )*(?P<failed>\d+) failed(?:, \d+ \w+)* in \d[\d.]*s\b",
        r"^(?:=+ )?(?:\d+ \w+, )*(?P<failed>\d+) errors?(?:, \d+ \w+)* in \d[\d.]*s\b",
        r"^(?:=+ )?(?:\d+ \w+, )*(?P<skipped>\d+) skipped(?:, \d+ \w+)* in \d[\d.]*s\b",
        r"^\s*(?P<passed>\d+) pass$",  # bun
        r"^\s*(?P<failed>\d+) fail$",
        r"^test result: \w+\. (?P<passed>\d+) passed; (?P<failed>\d+) failed; (?P<skipped>\d+) ig",
        r"^(?P<passed>ok)\s+\S+\s+(?:[\d.]+s|\(cached\))",  # go: its packages
        r"^(?P<failed>FAIL)\s+\S+\s+[\d.]+s",
        r"^(?:\d+ \w+, )*(?P<ran>\d+) (?:examples?|tests?|runs?)(?:, \d+ assertions)?"
        r", (?P<failed>\d+) failures?",
        r"^OK \((?P<ran>\d+) tests?, ",  # phpunit
        r"^Tests: (?P<ran>\d+), Assertions: \d+",
        r"^(?:\[\w+\] )?Tests run: (?P<ran>\d+), Failures: (?P<failed>\d+), Errors: (?P<failed2>\d+)"
        r"(?!.*(?:Time elapsed| in ))",  # maven's total
    )
)
#: The line of each test that Python's own runner writes as it goes, for a run that was cut short.
UNIT_LINE = re.compile(
    r"^(\w+) \(([\w.<>]+)\)(?:\n[^\n]*?)?? \.\.\. (ok|FAIL|ERROR|skipped|expected failure)",
    re.M,
)
#: The same line as far as it says which module the test is of: what a test prints may follow it.
UNIT_BEGAN = re.compile(r"^\w+ \(([\w.]+)\)(?:\n[^\n]*?)?? \.\.\. ", re.M)
#: A test that pytest takes and Python's own runner does not: a function of the module, or a class
#: that stands on no other.
PYTEST_ONLY = re.compile(
    r"^(?:async[ \t]+)?def[ \t]+test(?!_suite\b|_main\b)"
    r"|^class[ \t]+(Test\w*)[ \t]*(?:\([ \t]*(?:object)?[ \t]*\))?[ \t]*:[^\n]*\n"
    r"(?:(?:[ \t][^\n]*)?\n)*?[ \t]+(?:async[ \t]+)?def[ \t]+test",
    re.M,
)
#: A file of Python's that holds a test.
HOLDS_A_TEST = re.compile(
    r"^[ \t]*(?:async[ \t]+)?def[ \t]+test(?!_suite\b|_main\b)", re.M
)
#: How test runners name a test that failed.
FAILED_NAMES = re.compile(
    r"^(?:FAIL|ERROR): (?P<unit>\S+) \((?P<of>[\w.<>]+)\)"
    r"|^\s*FAIL\s+(?P<file>\S+\.[cm]?[jt]sx?)(?: > (?P<in>.+))?$"
    r"|^\s*\u25cf (?!Console$)(?P<jest>\S.*)$|^\s+\d+\) (?P<numbered>\S.*)$"
    r"|^\s*not ok \d+ -? ?(?P<tap>\S[^#\n]*)"
    r"|^\s*\u2716 (?!failing tests:$)(?P<spec>\S.*?)(?: \([\d.]+ms\))?$"
    r"|^\s*--- FAIL: (?P<go>\S+)|^test (?P<rust>\S+) \.\.\. FAILED|^rspec (?P<rspec>\S+)"
    r"|^\(fail\) (?P<bun>.+?)(?: \[[\d.]+ms\])?$"
    r"|^(?:FAILED|ERROR) (?P<pytest>\S+\.py(?:::\S.*?)?)(?: - .*)?$",
    re.M,
)
#: Runners of JavaScript's whose settings name their test files, in ways that are not read here.
OWN_NAMES = re.compile(r"\b(?:jest|vitest|mocha|ava|react-scripts)\b")
NODE_RUNNER = re.compile(
    r"\b(?:jest|vitest|mocha|ava)\b|\bnode\b.*--test\b|\breact-scripts test\b"
)
#: Runners that always say how many tests ran, in words that ``COUNTS`` knows. One that ends well
#: and says nothing was stopped on its way: by the code that it tests, or by one in its place.
COUNTING = re.compile(
    r"\b(?:pytest|unittest|nose2|django|manage\.py test|go test|cargo test|rspec|phpunit)\b|"
    + NODE_RUNNER.pattern
)
#: Node's runners say it unless the project names another reporter, in the command or in a file.
REPORTER = re.compile(
    r"(?:--reporters?[ =]|\s-R[ =]?|\breporters?\b[\"']?\s*:)\W*(?!(?:spec|dot|nyan|min|list|progress"
    r"|landing|verbose|default|basic|tree|mochawesome)\b)\w"
    r"|--test-reporter[ =][\"']?(?!(?:spec|tap)\b)\w"  # nor do Node's others
    r"|(?<!\S)[1&]?>>?\s*[\w./$~\"']"  # nor where what it prints goes into a file
)
NODE_SETTINGS = re.compile(r"(?:jest|vitest)\.config\.\w+|\.mocharc(?:\.\w+)?")
#: Patterns of a runner that take in code as well by their name, such as unittest's ``test*.py``:
#: a file that only such a pattern takes counts as one of tests when it says that it is one.
BROAD = frozenset(("*.py", "test*.py"))
DEFINES = re.compile(
    r"^\s*(?:async\s+)?def\s+test|^\s*class\s+\w*Test|\bTestCase\b|^\s*>>> "
    r"|\b(?:test|it|describe|suite)(?:\.\w+)?\s*\(|\bnode:test\b",
    re.M,
)
#: How pytest is called, also through a program that gives it its environment.
PYTEST_SETTINGS = (
    "pytest.toml",
    ".pytest.toml",
    "pytest.ini",
    ".pytest.ini",
    "pyproject.toml",
    "tox.ini",
    "setup.cfg",
)
PYTEST_CALL = re.compile(
    r"(?:(?:env|(?:uv|poetry|pipenv|pdm|hatch) run|coverage run -m|python3? -m|\w+=[^\s;&|<>$`]*) +)*"
    r"pytest(?![\w.-])"
)

DEPTH = 3  # how deep below the root a package of its own is looked for
SUITES = 12  # commands that one check runs; more where more hold a changed file
NAMES = 50
STATE = 5000
KEPT = 2 << 20  # of the changed files' content, for the check of a later Run
RELATED = 40
LARGE = 32 << 20
OUTPUT = 8 << 20
#: How much of a change is sent for its one reading before the tests run, how much of one file,
#: and how large a file is still compared.
DIFF, DIFF_FILE, DIFF_SOURCE = 80_000, 20_000, 200_000
#: Files that a tool writes and a project keeps: the reading comes to them last.
GENERATED = re.compile(
    r"(?:^|/)(?:package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock"
    r"|Pipfile\.lock|uv\.lock|Cargo\.lock|go\.sum|Gemfile\.lock|composer\.lock)$"
    r"|\.min\.(?:js|css)$"
)
#: New files that look like what was made to try something out. A copy that a merge or an editor
#: left, wherever it is.
BACKUP = re.compile(r"(?:\.(?:orig|rej|bak|swp)|~)$", re.I)
#: What a run of something wrote, but where tests or programs keep what they read.
WRITTEN_OUT = re.compile(r"\.(?:log|tmp|out)$", re.I)
FIXTURES = re.compile(
    r"(?:^|/)(?:fixtures?|testdata|data|golden|expected|samples?)/", re.I
)
#: By a name that says it was to try something out.
TRIED = re.compile(
    r"(?:^|/)(?:tmp|scratch|repro|reproduce|reproduction|playground)(?:[_.-][^/]*)?$"
    r"|[_.-](?:tmp|scratch|repro|reproduction)(?:\.\w+)?$"
    r"|^(?:temp|debug)(?:[_.-][^/]*)?$",  # at the root: in a package these may be its own
    re.I,
)
#: Files that a project may well gain at its root.
ROOTED = re.compile(
    r"(?:Makefile|Dockerfile|Procfile|Jenkinsfile|Gemfile|Rakefile|go\.(?:mod|sum))(?:\.\w+)?"
    r"|build\.rs|manage\.py|noxfile\.py|__(?:init|main)__\.py|(?:main|index)\.\w+"
    r"|[\w.-]+\.config\.[cm]?[jt]s|(?:gulp|grunt)file\.[cm]?js"
)
#: Notes and drawings that a run of its own often leaves at a root.
NOTES = re.compile(
    r"^[^/]*(?:summary|notes?|report|analysis|findings|implementation|todo|output)[^/]*"
    r"\.(?:md|txt)$|^[^/]*\.dot$",
    re.I,
)
#: Seconds of the stages beside the whole suite, and what is kept of them for its failures.
NEAR_SECONDS = 150
#: What one run of a whole suite gets once the task's own tests or those near its change have run
#: (``report["near"]``): a long suite is not waited for to its end. A command whose tests cannot be
#: chosen by file runs only as a whole, and keeps all the time of the whole suites.
AFTER_NEAR_SECONDS = 120
KEPT_SECONDS = 120
#: How often a failure is looked at by itself on either side, since a test can fail by chance: again
#: only where a look took no longer than this.
LOOKS, LOOK_SECONDS = 2, 30
#: A test that still runs when the time is up counts as one that hangs after so many seconds.
HANGS_SECONDS = 60
#: What is kept of the service's patience for the end of the check, after its last stage.
END_SECONDS = 60
#: A command that names more files than fit into one argument of a program runs without them.
LONGEST = 100000
#: How often a runner may break off before the rest of a stage's files are left to the whole suite.
BREAKS = 20
#: The part of the session's free memory that the tests may take. The service ends a session that goes
#: past its limit, and what was installed in it is gone.
MEMORY = 0.75

NEW_USER, NEW_MOUNTS, NEW_PIDS = 0x10000000, 0x00020000, 0x20000000

#: Loaded into the project's own pytest: what each test did, as it is known, so that a suite that
#: runs out of time still says what ran; and, where only some tests are asked for, no others. It
#: takes itself out of the environment, for a project's tests may start pytest themselves.
PLUGIN = """
import json, os, re, time
import pytest
_path = os.environ.pop("PD_CHECK_RESULTS", None)
_only = os.environ.get("PD_CHECK_ONLY")
os.environ.pop("PYTEST_ADDOPTS", None)
os.environ.pop("PYTEST_PLUGINS", None)
def _say(**fact):
    if _path:
        with open(_path, "a") as handle:
            handle.write(json.dumps(fact) + "\\n")
@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    global _path
    # all tests run: what the command says to stop at a failure is not taken
    config.option.maxfail = 0
    config.option.stepwise = False
    if hasattr(config, "workerinput"):
        _path = None
def pytest_runtest_logstart(nodeid, location):
    _say(id=nodeid, began=time.time())
def pytest_runtest_logreport(report):
    if report.when == "call" or report.outcome != "passed":
        _say(id=report.nodeid, did=report.outcome)
def pytest_runtest_logfinish(nodeid, location):
    _say(id=nodeid, ended=True)
def pytest_collectreport(report):
    how = dict(did="failed", unloaded=True) if report.failed else dict(loaded=True)
    _say(id=report.nodeid or "collection", **how)
def pytest_collection_modifyitems(config, items):
    if _only:
        with open(_only) as handle:
            names = set(json.load(handle))
        asked, others = [], []
        for item in items:
            # by its own name, or that of what holds it: a class, a file or a folder
            name = re.sub("0x[0-9a-fA-F]+", "0x", item.nodeid)
            held = [name[: end.start()] for end in re.finditer("::|/", name)]
            held += [at + "/__init__.py" for at in held] + [name]
            (asked if names.intersection(held) else others).append(item)
        config.hook.pytest_deselected(items=others)
        items[:] = asked
def pytest_keyboard_interrupt(excinfo):
    _say(stopped=True)
@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session, exitstatus):
    _say(finished=int(exitstatus))
"""


#: pytest said that it could not import the plugin: the command sets a search path of its own.
UNPLUGGED = re.compile(r"Error importing plugin \"pd_check_results\"")
#: Where a command sets that path itself.
OWN_PATH = re.compile(r"(?<![\w.$])PYTHONPATH=")
#: pytest stopped at a failure, before it had run every test.
STOPPED = re.compile(r"^!+ stopping after \d+ failures? !+", re.M)


def unplug(env):
    """Leave the plugin out of a command that cannot import it."""
    env.pop("PYTEST_PLUGINS")
    # as with the plugin: for what a settings file says about stopping at a failure, and so that one
    # module that cannot be loaded keeps no other from being run
    env["PYTEST_ADDOPTS"] = "--continue-on-collection-errors --maxfail=0"


#: What stops other runners at a failure: the command that has it, and how it says so.
STOPS = (
    (r"\bunittest\b|\b(?:manage|runtests)\.py\b", r"\s(?:-f|--failfast)(?!\S)"),
    (r"\bgo test\b", r"\s-failfast(?!\S)"),
)


def all_run(command):
    """A test command that runs every test: a failure that was there before, such as ``-f`` of
    unittest stops at, must not keep a new one behind it from being seen."""
    for runner, stop in STOPS:
        if re.search(runner, command):
            command = re.sub(stop, "", command)
    if "--no-fail-fast" in command:
        return command
    return re.sub(r"\bcargo test\b", "cargo test --no-fail-fast", command, count=1)


#: One broken module must not keep the others from being run, nor the first failure the rest.
PYTEST_OPTIONS = (
    "-p pd_check_results --continue-on-collection-errors --maxfail=0 --disable-warnings"
)
#: Where thousands of tests fail, their tracebacks take longer than the tests. The failures that
#: count are looked at once more by themselves, and the model reads what these runs print.
TRACEBACKS = {True: " --tb=no", False: " --tb=short"}


class Unavailable(Exception):
    """The platform cannot run the check here; nothing is said of the work. ``refused`` tells the
    operator what was refused and how, in words of this program and names of the kernel's.
    """

    def __init__(self, refused):
        super().__init__(refused)
        self.refused = refused


def say(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def emit(text):
    say({"type": "output", "data": text + "\n"})


# -- what changed ----------------------------------------------------------------------------


def digest(data):
    return hashlib.sha256(data).hexdigest()[:16]


def key(path):
    return digest(os.fsencode(path))


def content(path):
    """What a file holds, as a digest; None when nothing is there."""
    try:
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            return digest(b"link " + os.fsencode(os.readlink(path)))
        if not stat.S_ISREG(info.st_mode):
            return "special"
        if info.st_size > LARGE:
            return digest(
                "{} {}".format(info.st_size, info.st_mtime_ns).encode("ascii")
            )
        with open(path, "rb") as handle:
            return digest(handle.read())
    except OSError:
        return None


def named(kept):
    """The digest of a file whose content was kept, as ``content`` gives it for the file."""
    if not kept:
        return ""
    data = base64.b64decode(kept[1])
    return digest(b"link " + data if stat.S_ISLNK(kept[0]) else data)


def text_of(kept, limit=1 << 20):
    data = base64.b64decode(kept[1]) if kept else b""
    return data[:limit].decode("utf-8", "replace")


def restore(target, kept):
    mode, data = kept[0], base64.b64decode(kept[1])
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if stat.S_ISLNK(mode):
        os.symlink(os.fsdecode(data), target)
        return
    with open(target, "wb") as handle:
        handle.write(data)
    os.chmod(target, stat.S_IMODE(mode))


def read(root, path, limit=1 << 20):
    try:
        with open(os.path.join(root, path), "rb") as handle:
            return handle.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


def pytest_only(text):
    """Whether a file holds a test that pytest takes and Python's own runner does not: a function
    of the module, or a class that stands on no other and that no other class is made of. A module
    that says itself what that runner gets (``load_tests``) is taken at its word."""
    if re.search(r"^def load_tests\b", text, re.M):
        return False
    for found in PYTEST_ONLY.finditer(text):
        name = found.group(1)  # of a class; none for a function
        if not name or not re.search(
            r"^class\s+\w+\s*\([^)]*\b{}\b".format(name), text, re.M
        ):
            return True
    return False


@functools.lru_cache(maxsize=None)
def for_tools(root, folder):
    """Whether tools write that directory: by its name, or by the file beside it or in it."""
    at, name = os.path.split(os.path.join(root, folder))
    if name == "env":
        return os.path.exists(os.path.join(at, name, "pyvenv.cfg"))
    if name in BUILT:
        return any(os.path.exists(os.path.join(at, file)) for file in BUILDS)
    return name in MADE or name.endswith(".egg-info")


def made_by_tools(root, path, known=()):
    """Below a directory that tools write, unless the thread began with that directory."""
    folders, name = path.split("/")[:-1], os.path.basename(path)
    for end in range(1, len(folders) + 1):
        folder = "/".join(folders[:end])
        if folder not in known and for_tools(root, folder):
            return True
    return name in (".coverage", ".DS_Store") or name.endswith((".pyc", ".pyo"))


def walk(root, known=None):
    """Every file and link below ``root``, by its path in it; a repository's own files are left
    out, and with ``known`` also what tools have made."""
    found, stack = [], [""]
    while stack:
        here = stack.pop()
        try:
            with os.scandir(os.path.join(root, here)) as entries:
                for entry in entries:
                    path = here + entry.name
                    if entry.name == ".git":
                        continue
                    if not entry.is_dir(follow_symlinks=False):
                        found.append(path)
                    elif known is None or not made_by_tools(root, path + "/x", known):
                        stack.append(path + "/")
        except OSError:
            continue
    return found


#: What the installers of Node's packages write when they have installed.
INSTALLED = (".package-lock.json", ".yarn-integrity", ".modules.yaml")


def installed(root):
    """What says which packages are installed in the workspace, without reading what tools write:
    what Node's installers note down, and the packages that a Python environment lists.
    """
    found, stack = [], [""]
    while stack:
        here = stack.pop()
        try:
            with os.scandir(os.path.join(root, here)) as entries:
                folders = [e.name for e in entries if e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for name in folders:
            path = here + name
            real = os.path.join(root, path)
            if name == "node_modules":
                for note in INSTALLED:
                    if os.path.isfile(os.path.join(real, note)):
                        info = os.lstat(os.path.join(real, note))
                        found.append([path, note, info.st_size, info.st_mtime_ns])
            elif name == "site-packages":
                listed = [n for n in os.listdir(real) if n.endswith(".dist-info")]
                found.append([path, sorted(listed)])
            elif not for_tools(root, path) or os.path.isfile(real + "/pyvenv.cfg"):
                if name != ".git":
                    stack.append(path + "/")
    return sorted(found)


def not_ignored(config):
    """The files of the workspace that its ``.gitignore`` files do not leave out, or None."""
    empty = os.path.join(config["scratch"], "empty.git")
    git = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": "/",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    trees = ["--git-dir=" + empty, "--work-tree=" + config["workspace"]]
    make = ["git", "init", "-q", "--bare", empty]
    ask = ["git"] + trees + ["ls-files", "--others", "--exclude-standard", "-z"]
    try:
        # fixed arguments, the guest's own git
        subprocess.run(make, env=git, check=True, timeout=30)  # nosec B603
        done = subprocess.run(  # nosec B603
            ask,
            env=git,
            cwd=config["workspace"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    files = []
    for name in done.stdout.split(b"\0"):
        path = os.fsdecode(name)
        if path.endswith("/"):  # a repository inside the workspace
            files += [
                path + inner
                for inner in walk(os.path.join(config["workspace"], path), ())
            ]
        elif path:
            files.append(path)
    return files


def left_out(config, paths):
    """Of ``paths``, relative to the workspace, those that its ``.gitignore`` files leave out of a
    repository, as far as ``not_ignored`` has been asked before. A path need not be there.
    """
    if not paths:
        return set()
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": "/",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    empty = os.path.join(config["scratch"], "empty.git")
    trees = ["--git-dir=" + empty, "--work-tree=" + config["workspace"]]
    try:
        # fixed arguments, the guest's own git; the paths go in as data
        done = subprocess.run(  # nosec B603
            ["git"] + trees + ["check-ignore", "-z", "--stdin"],
            env=env,
            cwd=config["workspace"],
            # "./" keeps a name that starts with ":" a name; git would read it as a pattern.
            input=b"".join(b"./" + os.fsencode(path) + b"\0" for path in paths),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    return {os.fsdecode(name[2:]) for name in done.stdout.split(b"\0") if name}


class Work:
    """The state of the workspace beside the one that the thread began with."""

    def __init__(self, config):
        self.root, self.start = config["workspace"], config["start"]
        self.suites = ()  # the commands that run the project's tests
        self.more = 0  # of those, how many this check does not run
        # What Python compiled is nobody's work, also where the project came with it: a run of the
        # tests writes it anew, and a model that cleans up takes it away.
        self.old = {
            path
            for path in walk(self.start)
            if "__pycache__" not in path.split("/")[:-1]
        }
        self.known = known = set()
        for path in self.old:
            while "/" in path:
                path = path.rsplit("/", 1)[0]
                known.add(path)
        #: Each file that differs, with the digest of what it holds; empty when it is gone.
        self.changed = {}
        since = float(config.get("since") or 0) - 1
        for path in self.old:
            real = os.path.join(self.root, path)
            try:
                if os.lstat(real).st_ctime < since:
                    continue  # not touched since the import, whatever its other times say
            except OSError:
                self.changed[path] = ""
                continue
            now = content(real)
            if now != content(os.path.join(self.start, path)):
                self.changed[path] = now or ""
        files = not_ignored(config)
        #: New files of code, and of how tests run, that a ``.gitignore`` leaves out: the tests see
        #: them, and neither a download nor a push of the work holds them.
        self.ignored = []
        if files is None:
            files = walk(self.root, known)
        else:  # a runner reads its settings whether or not the repository ignores them
            there = walk(self.root, known)
            self.ignored = [
                path
                for path in sorted(set(there) - set(files) - self.old)
                if (is_code(path) or is_setting(path))
                and not made_by_tools(self.root, path, known)
            ]
            files += filter(is_setting, there)
        for path in files:
            if path not in self.old and not made_by_tools(self.root, path, known):
                now = content(os.path.join(self.root, path))
                if now is not None:
                    self.changed[path] = now
        self.files = (self.old | set(self.changed)) - {
            p for p, d in self.changed.items() if not d
        }
        #: What is to be proved: the difference to the state that an earlier check has passed, or
        #: that this Run found when nothing before it is open. ``own``: this Run changed something.
        before, found = config.get("before") or {}, config.get("found") or {}
        now = {key(path): held for path, held in self.changed.items()}
        self.touched, self.own = now != before, now != found
        self.proved = [before, now]
        #: What this work changed of what earlier Runs had changed, and what it held before: the
        #: service keeps that, as far as it has room. None is for a file that was gone.
        kept = config.get("held") or {}
        names = {key(path): path for path in {*self.old, *self.changed, *kept}}
        altered = [name for name, held in before.items() if now.get(name) != held]
        self.held = {
            names[name]: kept.get(names[name]) if before[name] else None
            for name in altered
            if name in names and before[name] == named(kept.get(names[name]))
        }
        #: Whether the state before this work can be made again. ``back`` are the files to put back
        #: for it, or else for the state that the thread began with, and ``had`` those that it had.
        self.apart = len(self.held) == len(altered)
        if not self.apart:
            self.held = {}
        self.mine = sorted(
            {p for p, d in self.changed.items() if before.get(key(p)) != d}.union(
                self.held
            )
        )
        self.back = self.mine if self.apart else sorted(self.changed)
        self.had = (self.files - set(self.back)).union(
            p for p in self.back if (self.held[p] if p in self.held else p in self.old)
        )

    def state(self):
        """What is kept of the state in which a Run found the workspace: digests, no path. With
        more changes than that the whole difference counts as the Run's."""
        if len(self.changed) > STATE:
            return {}
        return {key(path): held for path, held in self.changed.items()}

    def contents(self):
        """What the changed files hold, small ones first and as many as there is room for: the
        type and rights of each, and its bytes or where the link points."""
        files, room = [], KEPT
        for path in self.changed:
            try:
                files.append((os.lstat(os.path.join(self.root, path)), path))
            except OSError:
                continue  # it is gone
        held = {}
        for info, path in sorted(files, key=lambda file: file[0].st_size):
            room -= info.st_size + len(path)
            if room < 0 or len(held) >= STATE:
                break
            real = os.path.join(self.root, path)
            if stat.S_ISLNK(info.st_mode):
                data = os.fsencode(os.readlink(real))
            elif stat.S_ISREG(info.st_mode):
                with open(real, "rb") as handle:
                    data = handle.read(info.st_size)
            else:
                continue
            held[path] = [info.st_mode, base64.b64encode(data).decode("ascii")]
        return held

    def was(self, path, limit=1 << 20):
        """The text of a file before this work."""
        if path in self.held:
            return text_of(self.held[path], limit)
        return read(self.start if path in self.back else self.root, path, limit)

    def mark(self):
        """A name for what is to be proved: it stays the same until something changes that the tests
        can read, be it in a file that is no part of the work because the repository ignores it.
        """
        ignored = []
        for path in sorted(set(walk(self.root, self.known)) - self.files):
            if not made_by_tools(self.root, path, self.known):
                try:
                    info = os.lstat(os.path.join(self.root, path))
                except OSError:
                    continue
                ignored.append([path, info.st_size, info.st_mtime_ns, info.st_mode])
        # a file that may no longer be run, or may be now, is another one for what runs it
        modes = []
        for path in sorted(self.files):
            with contextlib.suppress(OSError):
                mode = os.lstat(os.path.join(self.root, path)).st_mode
                if stat.S_IMODE(mode) != 0o644:
                    modes.append([path, mode])
        said = [self.proved, ignored, modes, installed(self.root)]
        return digest(json.dumps(said, sort_keys=True).encode())

    def took_away(self, suite, now=None):
        """Whether this work took all the tests of a command, with or without their folder.
        ``now`` is the command that the work has in its place, which may name tests otherwise.
        """
        if not any(suite.holds(path) for path in self.files):
            return True
        # which files such a runner takes is not read here: it says itself what is left
        if OWN_NAMES.search(suite.command + "\n" + suite.script):
            return False
        if not suite.tests(self.had) or suite.tests(self.files):
            return False
        return not (now and now.tests(self.files))

    def says_tests(self, path):
        """Whether a file says that it holds tests, as it is or as it was before this work."""
        texts = read(self.root, path, LARGE), self.was(path, LARGE)
        return any(map(DEFINES.search, texts))

    def holds_tests(self, path):
        """Whether it is a file of tests: by its name or its place, or for one of the commands."""
        return holds_tests(path) or any(suite.takes(path) for suite in self.suites)

    @functools.cached_property
    def test_folders(self):
        """The folders that have a name for tests and hold some. One without is the product's own."""
        found = set()
        for path in self.old | self.files:
            folders = named_for_tests(path)
            if not found.issuperset(folders) and self.holds_tests(path):
                found.update(folders)
        return found

    def is_test(self, path):
        """Whether it is one of the project's tests or stands beside them: what they read, compare
        with or share."""
        beside = KEPT_FOR_TESTS.search(path) or path.endswith("conftest.py")
        beside = beside or self.test_folders.intersection(named_for_tests(path))
        return bool(beside) or self.holds_tests(path)

    def tests(self):
        """The files of the Run's change that hold tests."""

        def inside(text):
            return len(INSIDE.findall(text))

        return [
            path
            for path in self.mine
            if path in self.files
            and (
                self.holds_tests(path)
                or path.endswith(".rs")
                and inside(read(self.root, path)) > inside(self.was(path))
            )
        ]

    def settings(self, suite):
        """The files in which this work changed how the tests of a command run, new ones as well."""
        return [
            path
            for path in self.mine
            if suite.set_by(path)
            and not suite.tests([path])
            and test_part(path, self.was(path))
            != test_part(path, read(self.root, path))
        ]

    def tests_of(self, suite):
        """What this work changed, added or removed of the tests of a command and beside them."""
        return [
            path
            for path in self.mine
            if suite.reads(path) and self.is_test(path) and not is_document(path)
        ]


def is_leftover(path, had):
    """Whether a new file looks like one that was made to try something out: by its ending or
    name, or because it is code or notes at the root of a project that keeps all its code in
    folders. ``had``: the files that the project had before the work.
    """
    if BACKUP.search(path):
        return True
    kept = (
        KEPT_FOR_TESTS.search(path)
        or IN_TESTS.search(path)
        or READ_BY_TOOLS.search(path)
    )
    if WRITTEN_OUT.search(path):
        return not (kept or FIXTURES.search(path))
    if TRIED.search(path):
        return not holds_tests(path)
    if "/" in path or path.startswith(".") or ROOTED.fullmatch(path):
        return False
    if NAMED.search(path) or is_setting(path) or path in BUILDS:
        return False
    if not (is_code(path) or NOTES.search(path)) or holds_tests(path):
        return False
    code = [p for p in had if is_code(p) and not is_setting(p) and p not in BUILDS]
    if any("/" not in p for p in code):  # a project that has code at its root
        return False
    return any(not holds_tests(p) for p in code)


def file_text(root, path, kept=None):
    """A file of the work as text; a link as where it points; None for one that is too large to
    compare. ``kept``: what it held, where the work has changed what an earlier one had left.
    """
    if kept is not None:
        if stat.S_ISLNK(kept[0]):
            return "link to {}\n".format(text_of(kept))
        data = base64.b64decode(kept[1])
        return None if len(data) > DIFF_SOURCE else data.decode("utf-8", "replace")
    real = os.path.join(root, path)
    if os.path.islink(real):
        return "link to {}\n".format(os.readlink(real))
    try:
        if os.lstat(real).st_size > DIFF_SOURCE:
            return None
    except OSError:
        return ""
    return read(root, path, DIFF_SOURCE)


def file_change(work, path):
    """How one file of the work differs from what it was before it."""
    new, gone = path not in work.had, path not in work.files
    before = "" if new else file_text(work.start, path, work.held.get(path))
    after = "" if gone else file_text(work.root, path)
    if before is None or after is None:
        return "{}: too large to compare\n".format(path)
    if "\0" in before or "\0" in after:
        return "{}: a binary file\n".format(path)
    lines = difflib.unified_diff(
        before.splitlines(True),
        after.splitlines(True),
        "/dev/null" if new else "a/" + path,
        "/dev/null" if gone else "b/" + path,
    )
    whole = "".join(line if line.endswith("\n") else line + "\n" for line in lines)
    return whole or "{}: changed\n".format(path)


def change(work, paths):
    """The changes of ``paths`` as a diff for the work's one reading: the product's code first,
    then tests, then documents, within the bounds; what does not fit is said.
    """
    parts, left, room = [], [], DIFF
    order = sorted(
        paths,
        key=lambda p: (
            bool(GENERATED.search(p)),
            work.holds_tests(p),
            is_document(p),
            p,
        ),
    )
    for path in order:
        if room < 200:
            left.append(path)
            continue
        part = file_change(work, path)
        most = min(DIFF_FILE, room)
        if len(part) > most:
            said = "\n[... the rest of the change of {} is left out ...]\n".format(path)
            part = part[:most] + said
        room -= len(part)
        parts.append(part)
    if left:
        said = "[... the changes of {} more files are left out: {} ...]\n"
        parts.append(said.format(len(left), ", ".join(left[:20])))
    return "".join(parts)


def reading(config, work):
    """For the one reading of the change before the tests run: the new files, those among them
    that look like leftovers, and the change itself. What tools write is not read. Of what the
    repository ignores, only the settings of how tests run are read; code among the rest is named,
    so that it is not taken for undone, and nothing of what it holds is sent.
    """
    mine = [p for p in work.mine if not made_by_tools(work.root, p, work.known)]
    ignored = left_out(config, [p for p in mine if not is_setting(p)])
    mine = [p for p in mine if p not in ignored]
    added = [p for p in mine if p in work.files and p not in work.had]
    unshown = "".join(
        "{}: changed, not shown: the repository ignores it\n".format(p)
        for p in sorted(ignored)[:NAMES]
        if is_code(p)
    )
    return {
        "added": added[:NAMES],
        "loose": [p for p in added if is_leftover(p, work.had)][:NAMES],
        "diff": change(work, mine) + unshown,
    }


def named_for_tests(path):
    """The folders on the way to a file that have a name for tests."""
    return [path[: found.end()] for found in TESTS_AT.finditer(path)]


def is_setting(path):
    """A file by whose name a runner finds its settings."""
    name = os.path.basename(path)
    return any(re.fullmatch(names, name) for names in SETTINGS.values())


def holds_tests(path):
    """A file of tests: by its name, or by where it stands."""
    return bool(
        TEST_FILE.search(path)
        or PLAIN.search(path)
        or IN_TESTS.search(path)
        and NAMELESS.search(path)
    )


def is_code(path):
    """A file that is written in a language whose tests the platform knows."""
    return any(re.search(end, path) for end in WRITTEN_IN.values())


def is_document(path):
    written = WRITTEN.search(path) and not READ_BY_TOOLS.search(path)
    # what tests compare with or stand on is no document, wherever it is kept
    held = KEPT_FOR_TESTS.search(path) or IN_TESTS.search(path)
    return bool(NAMED.search(path) or written) and not (
        held and not SPECIFIED.search(path)
    )


def scripts_of(package):
    scripts = package.get("scripts")
    return scripts if isinstance(scripts, dict) else {}


def test_scripts(scripts):
    """The scripts that say how the tests run: those that are for them, and those that they start."""
    wanted = [name for name in scripts if TEST_SCRIPT.fullmatch(name)]
    for name in wanted:  # it grows while it is walked
        for part in re.split(r"&&|\|\||[;|&]", str(scripts[name])):
            if not STARTS_SCRIPTS.search(part):
                continue
            for word in re.findall(r"[\w:.-]+", part):
                word = word[4:] if word.startswith("npm:") else word
                for started in (word, "pre" + word, "post" + word):
                    if started in scripts and started not in wanted:
                        wanted.append(started)
    return wanted


def with_test_part(package, other):
    """A ``package.json`` with the part of another that says how the tests run."""
    own, theirs = scripts_of(package), scripts_of(other)
    held = test_scripts(theirs)
    scripts = {
        name: own[name]
        for name in own
        if not TEST_SCRIPT.fullmatch(name) and name not in held
    }
    scripts.update({name: theirs[name] for name in theirs if name in held})
    merged = {name: value for name, value in package.items() if name not in TEST_FIELDS}
    merged.update({name: other[name] for name in TEST_FIELDS if name in other})
    return dict(merged, scripts=scripts)


def blocks(name, text):
    """The sections of a file that tools share, or the rules of a Makefile: each with whether it
    says how the tests run."""
    begin = r"^(?=[^\s#])" if name in MAKEFILES else r"^(?=\[)"
    cuts = [0, *(found.start() for found in re.finditer(begin, text, re.M)), len(text)]
    found = [text[start:end] for start, end in zip(cuts, cuts[1:]) if start < end]
    tests = [re.match(SHARED[name], block) is not None for block in found]
    if name in MAKEFILES:
        tests = needed(found, tests)
    return list(zip(tests, found))


def needed(rules, tests):
    """The rules of the tests, and those that they need: their prerequisites and what they make."""
    heads = [RULE.match(rule) for rule in rules]
    while True:
        wanted = set()
        for head, rule, test in zip(heads, rules, tests):
            if test and head:
                wanted.update(head.group(2).split(), MAKES.findall(rule))
        more = [
            test or bool(head) and not wanted.isdisjoint(head.group(1).split())
            for head, test in zip(heads, tests)
        ]
        if more == tests:
            return tests
        tests = more


def test_part(path, text):
    """What a file says of how the tests run."""
    name = os.path.basename(path)
    if name == "package.json":
        return json.dumps(with_test_part({}, parsed(text)), sort_keys=True)
    if name.startswith("vite.config."):
        return "".join(re.findall(r"\btest\s*:\s*\{[\s\S]*", text))
    if name in SHARED:
        said = "".join(block for tests, block in blocks(name, text) if tests)
        lines = map(str.strip, said.splitlines())
        return "\n".join(line for line in lines if line and line[0] != "#")
    return text


def merged(path, text, other):
    """A file that tools share with the part of ``other`` in it that says how the tests run; None
    for one that says nothing else."""
    name = os.path.basename(path)
    if name == "package.json":
        return json.dumps(with_test_part(parsed(text), parsed(other)), indent=2)
    if name not in SHARED:
        return None
    parts = [block for tests, block in blocks(name, text) if not tests]
    parts += [block for tests, block in blocks(name, other) if tests]
    return "".join(part.rstrip("\n") + "\n" for part in parts)


def parsed(text):
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


# -- which commands test the project ------------------------------------------------------------


class Suite:
    """One command that runs tests, in one directory of the project."""

    def __init__(self, language, at, kind, command, source):
        self.language, self.kind = language, kind
        self.at = at  # ends with a slash, or is empty
        self.command, self.source = command, source
        self.script = ""  # what the project has behind that command, where it says so
        self.scripts = ""  # and all that it has there for tests
        self.declared = "start"  # or "run" (this Run wrote it), "owner"
        self.changed = False  # this Run gave the project another command
        self.names = ()  # under which its runner finds tests beside the usual ones
        self.own = None  # what the tests that this Run wrote showed on its work
        self.removed = False  # this work took all its tests away
        self.says = None  # whether a file says that it holds tests, by its path
        #: Python's own runner stands in for a pytest that is not installed; then the test files
        #: that were there before this work, by pytest's names, and the modules that it ran.
        self.stand_in = False
        self.earlier = []
        self.modules = set()

    @property
    def counts(self):
        """Whether its runner says how many tests ran, whenever it comes to its end."""
        said = "{} {}".format(self.command, self.script)
        return COUNTING.search(said) is not None and REPORTER.search(said) is None

    def holds(self, path):
        return path.startswith(self.at)

    def concerned(self, paths):
        """Whether one of these files is of the kind that this command's tests are for."""
        written = WRITTEN_IN.get(self.language, "")
        return any(
            self.holds(path) and re.search(written, path) and not is_document(path)
            for path in paths
        )

    def reads(self, path):
        """Whether its tests may read a file: not the code of another language."""
        written = [name for name, end in WRITTEN_IN.items() if re.search(end, path)]
        return self.holds(path) and (not written or self.language in ("any", *written))

    def set_by(self, path):
        """Whether a file may say how its tests run: by its name, or because the command runs it and
        its name says that it is for that."""
        name, at = os.path.basename(path), len(self.at)
        said = "{} {} {}".format(self.command, self.script, self.scripts)
        if not self.holds(path):
            return False
        if name in MAKEFILES:
            return re.search(r"\bmake\b", said) is not None
        for language, names in SETTINGS.items():
            if re.fullmatch(names, name):
                return self.language in ("any", language)
        named = re.search(r"test|spec|check", name, re.I)
        return bool(named) and path[at:] in map(
            os.path.normpath, re.findall(r"[\w./@-]+", said)
        )

    def shown(self):
        return (
            "cd {} && {}".format(self.at.rstrip("/"), self.command)
            if self.at
            else self.command
        )

    def takes(self, path):
        """Whether its runner takes a file of that name for tests."""
        said = "{} {}".format(self.command, self.script)
        plain = PLAIN.search(path) and PLAIN_RUNNER.search(said)
        name = os.path.basename(path)
        if not self.holds(path) or TEST_FILE.search(path) or plain:
            return self.holds(path)
        for pattern in self.names:
            # one with a folder in it is held against the whole path, as pytest does
            found = "/" + path if "/" in pattern else name
            if fnmatch.fnmatch(found, "*/" + pattern if "/" in pattern else pattern):
                broad = pattern.rsplit("/", 1)[-1] in BROAD
                return not broad or self.says is None or self.says(path)
        return False

    def tests(self, paths):
        """The files of ``paths`` that hold tests of this command, if it can run single files."""
        if self.kind == "other":
            return []
        python = self.kind != "node"
        return [
            path
            for path in sorted(paths)
            if path.endswith(".py") == python
            and (python or re.search(r"\.[cm]?[jt]sx?$", path))
            and self.takes(path)
        ]

    def runs(self, path):
        """Whether a file of tests is of the kind that this command runs."""
        if self.kind != "other":
            return bool(self.tests([path]))
        return self.holds(path) and bool(
            re.search(WRITTEN_IN.get(self.language, ""), path)
        )

    def only(self, names):
        """The command for some files, or for some tests as this command names them."""
        names = [
            name[len(self.at) :] if name.startswith(self.at) else name for name in names
        ]
        if self.kind == "unittest":
            # where it stands in for pytest, only the names that it writes say what it ran
            command = "python -m unittest" + (" -v" if self.stand_in else "")
        elif self.kind == "pytest":
            command = self.pytest("-m pytest")
        elif self.kind == "labels":
            command, names = self.command, [self.label(name) for name in names]
        else:
            command = self.command + (" --" if self.command.startswith("npm ") else "")
        command += " " + " ".join(shlex.quote(name) for name in names)
        return command if len(command) < LONGEST else self.command

    def pytest(self, asked):
        """Python with ``asked``, in the environment that the command gives its pytest."""
        call = PYTEST_CALL.match(self.command).group(0)
        return re.sub(r"(?:coverage run -m |python3? -m )?pytest$", "", call) + (
            "python " + asked
        )

    def without_pytest(self, had, files):
        """The tests of a project where pytest is not installed may still be Python's own kind."""
        self.earlier = [path for path in self.tests(had) if path in files]
        self.stand_in = True
        apart = self.at + "tests/__init__.py" not in files
        apart = apart and any(path.startswith(self.at + "tests/") for path in files)
        self.kind, self.names = "unittest", ["test*.py"]
        self.command = "python -m unittest discover -v" + (" -s tests" if apart else "")

    def ran_tests_of(self, path):
        """Whether Python's own runner ran a test of that file: it names a module from the folder in
        which it looked, or from the command's own."""
        name = path[len(self.at) : -len(".py")].replace("/", ".")
        names = [name, name[len("tests.") :] if name.startswith("tests.") else name]
        return any(
            module == name or module.startswith(name + ".")
            for module in self.modules
            for name in names
        )

    def program(self):
        return re.search(r"\S+\.py", self.command).group(0)

    def beside(self):
        """The directory of the runner, from which Django's runners name their tests."""
        base = os.path.normpath(self.at + os.path.dirname(self.program()))
        return "" if base == "." else base + "/"

    def label(self, name):
        """How Django's runners name the tests of a file or a folder."""
        base = os.path.dirname(self.program())
        name = name[len(base) + 1 :] if base and name.startswith(base + "/") else name
        return (name[:-3] if name.endswith(".py") else name).replace("/", ".")

    def units(self, paths):
        """What the runner is asked for when all its tests run in parts: files. One of Django's
        takes the folders beside it: as a whole it leaves out those that it cannot run here.
        """
        files = self.tests(paths)
        if self.kind == "labels":
            base = self.beside()
            size = base.count("/") + 1
            folders = {"/".join(path.split("/")[:size]) for path in files}
            if len(folders) > 1 and all(path.startswith(base) for path in files):
                return sorted(folders)
        return files

    def view(self):
        return {
            "command": self.command,
            "directory": self.at.rstrip("/"),
            "source": self.source,
            "declared": self.declared,
            "counts": self.counts,
        }


def python_suite(text, at, files):
    for name, mark in (
        ("pytest.toml", ""),
        (".pytest.toml", ""),
        ("pytest.ini", ""),
        (".pytest.ini", ""),
        ("pyproject.toml", "[tool.pytest"),
        ("tox.ini", "[pytest]"),
        ("setup.cfg", "[tool:pytest]"),
        ("conftest.py", ""),
    ):
        if name == "conftest.py" and IN_TESTS.search(at):
            continue  # it says that pytest runs, and not from where (``find_suites``)
        if at + name in files and mark in text(at + name):
            return Suite("python", at, "pytest", "python -m pytest", at + name)
    for name in ("runtests.py", "tests/runtests.py"):
        if at + name in files:
            suite = Suite("python", at, "labels", "python " + name + " -v 2", at + name)
            suite.script = text(at + name)
            return suite
    if at + "manage.py" in files:
        return Suite(
            "python", at, "labels", "python manage.py test -v 2", at + "manage.py"
        )
    return None


def node_suite(text, at, files):
    if at + "package.json" not in files:
        return None
    package = parsed(text(at + "package.json"))
    script = scripts_of(package).get("test")
    source = at + "package.json"
    named = [name for name in ("jest", "mocha") if name in package]
    settings = [json.dumps({name: package[name]}) for name in named]
    settings += [
        text(path)
        for path in files
        if path.startswith(at) and NODE_SETTINGS.fullmatch(path[len(at) :])
    ]
    if isinstance(script, str) and script.strip() and "no test specified" not in script:
        manager = "npm"
        for lock, name in (
            ("pnpm-lock.yaml", "pnpm"),
            ("yarn.lock", "yarn"),
            ("bun.lock", "bun run"),
        ):
            if (at + lock in files or lock in files) and shutil.which(name.split()[0]):
                manager = name
        kind = "node" if NODE_RUNNER.search(script.split("&&")[-1]) else "other"
        suite = Suite("node", at, kind, manager + " test", source)
        suite.script = "\n".join([script, *settings])
        return suite
    used = {}
    for field in ("dependencies", "devDependencies"):
        used.update(package[field] if isinstance(package.get(field), dict) else {})
    for name, command in (
        ("vitest", "vitest run"),
        ("jest", "jest"),
        ("mocha", "mocha"),
    ):
        if name in used:
            suite = Suite("node", at, "node", "npx --no-install " + command, source)
            suite.script = "\n".join(settings)
            return suite
    return None


def documented_suite(text, files):
    """The first known test command in what the project tells its people and its CI."""
    order = ("agents", "claude", "tox", ".github", ".gitlab", "contrib", "readme")
    names = [path for path in files if DOCUMENTED.match(path)]
    names.sort(
        key=lambda path: (
            next(i for i, o in enumerate(order) if path.lower().startswith(o)),
            path,
        )
    )
    for name in names:
        said = re.sub(r"\{envpython\}", "python", text(name))
        said = re.sub(r"\s*\{posargs[^}]*\}", "", said)
        for line in said.splitlines():
            line = re.sub(
                r"^\s*(?:[-*$>]\s+)*(?:run:\s*|commands\s*=\s*)?", "", line
            ).strip()
            for part in [line] + re.findall(r"`([^`]+)`", line):
                if KNOWN_COMMAND.fullmatch(part.strip()):
                    command = part.strip()
                    kind = "pytest" if PYTEST_CALL.match(command) else "other"
                    return Suite("any", "", kind, command, name)
    for name in ("Makefile", "makefile", "GNUmakefile"):
        target = (
            re.search(r"^(test|check)\s*:(?!=)", text(name), re.M)
            if name in files
            else None
        )
        if target:
            suite = Suite("any", "", "other", "make " + target.group(1), name)
            rules = [rule for _, rule in blocks(name, text(name))]
            suite.script = "".join(filter(re.compile(target.group(0)).match, rules))
            return suite
    return None


def find_suites(root, files, text=None):
    """What the project declares, the outer directory before those in it. ``text`` reads a file of
    the state that is asked about, where that is not what ``root`` holds now."""
    text = text or functools.partial(read, root)
    folders = {os.path.dirname(path) for path in files if path.count("/") <= DEPTH}
    found = []
    for folder in sorted(
        folders, key=lambda name: (name.count("/") + bool(name), name)
    ):
        at = folder + "/" if folder else ""
        if made_by_tools(root, at + "x"):
            continue
        here = [python_suite(text, at, files), node_suite(text, at, files)]
        here += [
            Suite(language, at, "other", command, at + name)
            for name, language, command in DECLARED
            if at + name in files
        ]
        for suite in here:
            if suite and not any(
                s.language == suite.language and s.holds(suite.at) for s in found
            ):
                found.append(suite)
    for path in sorted(files):
        within = path.endswith("conftest.py") and IN_TESTS.search(path)
        python = [suite for suite in found if suite.language == "python"]
        if not within or path.count("/") > DEPTH or made_by_tools(root, path):
            continue
        if not any(suite.holds(path) for suite in python):
            # from beside the folder of tests, unless a part of what stands there has its own
            at = path[: within.start()] + "/" if within.start() else ""
            if any(suite.at.startswith(at) for suite in python):
                at = os.path.dirname(path) + "/"
            found.append(Suite("python", at, "pytest", "python -m pytest", path))
    tests = [
        path
        for path in files
        if (TEST_FILE.search(path) or PLAIN.search(path))
        and not made_by_tools(root, path)
    ]
    if not found:
        documented = documented_suite(text, files)
        found += [documented] if documented else []
    if not any(suite.language in ("python", "any") for suite in found):
        if any(path.endswith(".py") for path in tests):
            found.append(Suite("python", "", "pytest", "python -m pytest", ""))
    if not found and any(re.search(r"\.[cm]?js$", path) for path in tests):
        found.append(Suite("node", "", "node", "node --test", ""))
    return found


def names_of(text, suite):
    """The names under which the runner of a suite finds tests beside the usual ones."""
    if re.search(r"\bunittest\b", suite.command):
        return ["test*.py"]
    if re.search(r"\bnode\b.*--test\b", suite.command + " " + suite.script):
        return ["test-*.js", "test-*.cjs", "test-*.mjs"]
    for name in PYTEST_SETTINGS if suite.language != "node" else ():
        said = re.search(
            r"^\s*python_files\s*=(.*(?:\n[ \t]+\S.*)*)",
            text(suite.at + name),
            re.M,
        )
        if said:
            return re.findall(r"[\w*?./-]+\.py", said.group(1))
    return []


def scripts_behind(text, suite):
    """What the project has for its tests behind a command of a package manager's or of make's."""
    said = "{} {}".format(suite.command, suite.script)
    names = ["package.json"] if re.search(r"\b(?:npm|yarn|pnpm|bun)\b", said) else []
    names += MAKEFILES if re.search(r"\bmake\b", said) else []
    return "\n".join(test_part(name, text(suite.at + name)) for name in names)


def suites_of(config, work):
    """The commands that this check runs: the owner's own, or those of the state before this work
    before those that it wrote. The first are those of the code that it changed."""
    own = config.get("command")
    if own:
        kind = "pytest" if PYTEST_CALL.match(own) else "other"
        suite = Suite("any", "", kind, own, "")
        suite.declared, suite.names = "owner", names_of(work.was, suite)
        suite.says = work.says_tests
        suite.scripts = scripts_behind(work.was, suite)
        return [suite]
    now = find_suites(work.root, work.files)
    # the project as it was before this work, what earlier Runs of the thread made of it included
    suites = find_suites(work.root, work.had, work.was)
    by_place = {(suite.language, suite.at): suite for suite in now}
    for suite in suites:
        new = by_place.get((suite.language, suite.at))
        suite.changed = new is not None and new.command != suite.command
    for suite in now:
        if not any(
            s.language in (suite.language, "any") and suite.at.startswith(s.at)
            for s in suites
        ):
            suite.declared = "run"
            suites.append(suite)
    for suite in suites:
        present = functools.partial(read, work.root)
        text = present if suite.declared == "run" else work.was
        suite.names = names_of(text, suite)
        suite.says = work.says_tests
        suite.scripts = scripts_behind(text, suite)
        new = by_place.get((suite.language, suite.at))
        if suite.declared != "run" and new:
            new.names, new.says = names_of(present, new), work.says_tests
        suite.removed = suite.declared != "run" and work.took_away(suite, new)
    # Those of the code that was changed come first. All that hold a changed file run; the
    # others fill up to SUITES, and how many are left is told.
    changed = [path for path in work.mine if not is_document(path)]
    holding = [suite for suite in suites if any(map(suite.holds, changed))]
    suites.sort(
        key=lambda suite: (not suite.concerned(work.mine), suite not in holding)
    )
    most = min(NAMES, max(SUITES, len(holding)))
    work.more = len(suites[most:])
    return suites[:most]


def related(work, suite, files):
    """Tests that are near the changed files: of their name, or with an import that names them."""
    stems = set()
    for path in files:
        folder, name = os.path.split(path)
        stem = name.split(".")[0]
        stems.add(
            os.path.basename(folder) if stem in ("__init__", "index", "mod") else stem
        )
    stems = {stem for stem in stems if len(stem) > 2}
    if not stems:
        return []
    word = "(?:" + "|".join(sorted(map(re.escape, stems))) + ")"
    named = re.compile(
        r"(?:^|/)(?:test_{0}|{0}(?:_test|[._-](?:test|spec)))\.\w+$".format(word)
    )
    imports = re.compile(
        r"^.*(?:import|from|require)\b.*(?<!\w){}(?!\w)".format(word), re.M
    )
    near, size = [], 0
    for path in suite.tests(work.files):
        shared = max(len(os.path.commonprefix([path, other])) for other in files)
        if named.search(path):
            near.append((0, -shared, path))
        elif size < 64 << 20:
            text = read(work.root, path, 1 << 18)
            size += len(text)
            if imports.search(text):
                near.append((1, -shared, path))
    return [path for _rank, _shared, path in sorted(near)[:RELATED]]


# -- one stage: a command in a view of its own ------------------------------------------------------


def kernel(name, *arguments):
    library = ctypes.CDLL(None, use_errno=True)
    if getattr(library, name)(*arguments):
        number = ctypes.get_errno()
        raise Unavailable("{} {}".format(name, errno.errorcode.get(number, number)))


def leave_session():
    """Namespaces of its own for a stage: its mounts, and its processes, which end together. The
    session's user is root without a capability, whom the kernel does not let name itself in a
    namespace of its own (CAP_SETFCAP): there the tests run as a user without a name, with the
    rights of the model's own commands on every file."""
    maps = (
        ("setgroups", "deny"),
        ("uid_map", "{0} {0} 1".format(os.getuid())),
        ("gid_map", "{0} {0} 1".format(os.getgid())),
    )
    kernel("unshare", NEW_USER | NEW_MOUNTS | NEW_PIDS)
    for name, text in maps:
        try:
            with open("/proc/self/" + name, "w") as handle:
                handle.write(text)
        except PermissionError:
            if name != "uid_map":
                raise


def private_view(config):
    """Give this process and its children a view of the workspace of their own, in which every
    change is lost with them, and take from them the rights that this needed: the tests get those
    of the model's own commands. Returns where the workspace is, and a directory for their
    temporary files."""
    workspace, room = config["workspace"], os.path.join(config["scratch"], "room")
    # nothing goes back to the session
    kernel("mount", None, b"/", None, 0x4000 | 0x40000, None)
    kernel("mount", b"proc", b"/proc", b"proc", 0, None)
    kernel("mount", b"tmpfs", os.fsencode(room), b"tmpfs", 0, b"mode=700")
    for name in ("upper", "work", "tmp"):
        os.mkdir(os.path.join(room, name))
    layers = "lowerdir={0},upperdir={1}/upper,workdir={1}/work".format(workspace, room)
    target = os.fsencode(workspace)
    kernel("mount", b"overlay", target, b"overlay", 0, os.fsencode(layers))
    for number in range(64):  # out of the bounding set, where it exists
        ctypes.CDLL(None).prctl(24, number, 0, 0, 0)
    header = (ctypes.c_uint32 * 2)(0x20080522, 0)
    kernel("capset", header, (ctypes.c_uint32 * 6)())
    return workspace, os.path.join(room, "tmp")


def put_back(config, root, paths, configuration):
    """Give files the content of the state before the work; a file that it did not have goes. Of one
    in ``configuration`` that other tools share, only the part goes back that says how the tests
    run; where ``paths`` name it too, that part is what stays."""
    held, whole, part = config.get("was") or {}, set(paths), set(configuration)
    for path in sorted(whole | part):
        source, target = os.path.join(config["start"], path), os.path.join(root, path)
        text = None
        if path in part:
            was = text_of(held[path]) if path in held else read(config["start"], path)
            if path in whole:
                text = merged(path, was, read(root, path))
                if text is None:
                    continue  # all of it says how the tests run
            elif os.path.lexists(target):
                text = merged(path, read(root, path), was)
        if os.path.isdir(target) and not os.path.islink(target):
            if held[path] if path in held else os.path.lexists(source):
                shutil.rmtree(target)  # it took the place of that file
        elif os.path.lexists(target):
            os.unlink(target)
        if text is not None:
            with open(target, "w") as handle:
                handle.write(text)
        elif path in held:
            if held[path]:
                restore(target, held[path])
        elif os.path.lexists(source):
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=False)


def stage_main(config, back, configuration, command, at, env, status):
    """In the stage's own processes: the view, the files of the starting state, the command."""
    leave_session()
    first = os.fork()  # the first process of the new namespace: with it everything ends
    if first:
        os.waitpid(first, 0)
        return
    root, temporary = private_view(config)
    put_back(config, root, back, configuration)
    folder = os.path.join(root, at)
    os.makedirs(folder, exist_ok=True)  # it may have gone with the tests in it
    # the project's own test command, in its sandbox
    child = subprocess.Popen(  # nosec B603
        [config["shell"], "-c", command],
        cwd=folder,
        env=dict(env, PWD=folder, TMPDIR=temporary),
        stdin=subprocess.DEVNULL,
    )
    os.write(status, b"ready\n")
    while True:
        pid, code = os.waitpid(-1, 0)
        if pid == child.pid:
            number = (
                os.WEXITSTATUS(code) if os.WIFEXITED(code) else 128 + os.WTERMSIG(code)
            )
            os.write(status, "{}\n".format(number).encode("ascii"))
            return


class Ran:
    """What one stage showed. What it did not show is no evidence, neither for a test nor against
    it: a runner can give up before it runs any, or die on its way."""

    def __init__(self, code, seconds, output):
        self.code = code  # None: the time was up
        self.seconds, self.output = seconds, output
        self.failed, self.passed, self.skipped, self.counted = [], 0, 0, False
        self.failures = 0
        #: It was stopped, because the session had no more memory for it; so it has no code.
        self.full = False
        self.parts = 1
        self.ended = False  # the runner came to its own end, and named what failed
        self.stopped = False  # it stopped at a failure, with tests behind it not run
        self.exact = (
            False  # it says of each test how it did, not only of those that fail
        )
        self.good = set()  # what was seen to pass, by name, and what holds it
        self.seen = set()  # what was seen to end or to be loaded, by name
        self.unloaded = (
            set()
        )  # files that could not be loaded, so that none of their tests ran
        self.silent = set()  # files for which the runner alone broke off
        self.files = None  # those that it was asked for, if not for all
        self.modules = []  # where Python's own runner stands in: those that it ran

    @property
    def tests(self):
        return self.passed + self.failures

    @property
    def complete(self):
        return self.code is not None

    @property
    def broke(self):
        """Its runner broke off: before the time was up, and before it came to its end."""
        return self.complete and not self.ended

    def join(self, other):
        """What two stages showed together, each of some files."""
        code = (self.code or other.code) if self.complete and other.complete else None
        both = Ran(code, self.seconds + other.seconds, self.output + other.output)
        both.failed = sorted({*self.failed, *other.failed})
        for name in ("passed", "skipped", "failures", "parts"):
            setattr(both, name, getattr(self, name) + getattr(other, name))
        for name in ("good", "seen", "silent", "unloaded"):
            setattr(both, name, getattr(self, name) | getattr(other, name))
        both.counted = self.counted or other.counted
        both.ended = self.ended and other.ended
        both.stopped = self.stopped or other.stopped
        both.exact = self.exact and other.exact
        both.files = self.files | other.files
        return both

    def view(self):
        return {
            "passed": self.passed,
            "failed": self.failures,
            "skipped": self.skipped,
            "seconds": int(round(self.seconds)),
            "complete": self.ended,
            "code": self.code,
            "counted": self.counted,
            "full": self.full,
            "parts": self.parts,
        }


ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]|[\x00-\x08\x0b-\x1f\x7f]")


def held():
    """The memory that all programs of the session hold, in bytes: its sandbox counts it, and with
    it the host's files that they have mapped, which are none of the session's."""
    facts = dict(re.findall(r"^(\w+): +(\d+) kB$", read("/proc", "meminfo"), re.M))
    total, free, mapped = (
        int(facts.get(name, 0)) for name in ("MemTotal", "MemFree", "Mapped")
    )
    return 1024 * (total - free - mapped)


class Runner:
    def __init__(self, config):
        self.config = config
        limit, now = config.get("memory_bytes") or 0, held()
        #: With more than this in the session a stage is stopped, before the service ends it.
        self.memory = now + MEMORY * (limit - now) if now < limit else None
        self.env = dict(config["env"])
        for name in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "NODE_OPTIONS", "FORCE_COLOR"):
            self.env.pop(name, None)
        self.env.update(
            {"CI": "true", "NO_COLOR": "1", "COLUMNS": "100", "TERM": "dumb"}
        )
        self.env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
        if config.get("cpus"):
            # a runner starts a worker for each processor that it sees, and each has its memory
            processors = sorted(os.sched_getaffinity(0))[: config["cpus"]]
            os.sched_setaffinity(0, processors)
            for name in ("DJANGO_TEST_PROCESSES", "PYTEST_XDIST_AUTO_NUM_WORKERS"):
                self.env.setdefault(name, str(len(processors)))
        self.python = shutil.which("python", path=self.env.get("PATH")) is not None
        self.count = 0
        # commands, by their folder, that cannot import the plugin
        self.unplugged = set()
        plugins = os.path.join(config["scratch"], "plugin")
        os.makedirs(plugins, exist_ok=True)
        with open(os.path.join(plugins, "pd_check_results.py"), "w") as handle:
            handle.write(PLUGIN)
        self.plugins = plugins
        now = time.monotonic()
        self.other_until = now + config["other_seconds"]
        self.suite_left = config["suite_seconds"]
        #: The service gives the check up later than this, and then nothing would be known.
        self.until = now + config["seconds"] - END_SECONDS

    def has_pytest(self, suite):
        command = suite.pytest("-c 'import pytest'")
        return self.stage(suite, command, self.left(30), (), (), self.env).code == 0

    def left(self, most=None):
        """Seconds that a stage beside the whole suite may take."""
        left = min(self.other_until, self.until) - time.monotonic()
        return max(5.0, left if most is None else min(left, most))

    def suite_room(self):
        """Seconds that the whole suites have left."""
        return min(self.suite_left, self.until - time.monotonic())

    def announce(self, say_so, suite, command):
        shown = suite.shown() if command == suite.command else command[:300]
        emit("{}: {}".format(say_so, shown))

    def run(
        self,
        suite,
        command,
        seconds,
        back=(),
        configuration=(),
        say_so=None,
        whole=False,
        tests=(),
    ):
        """One stage; the files ``back`` have the content of the starting state in it, and of
        ``configuration`` the part that says how the tests run, or all but that part of a file that
        both name (``put_back``). The time of a ``whole`` suite is
        counted apart from that of the others. Of the command's files pytest runs only ``tests``,
        if any are named."""
        if say_so:
            self.announce(say_so, suite, command)
        env, results = dict(self.env), None
        env["PYTHONPATH"] = os.pathsep.join(
            filter(None, [self.plugins, env.get("PYTHONPATH")])
        )
        if suite.kind != "pytest":
            # a pytest that the command starts itself runs all of its tests too
            env["PYTEST_PLUGINS"] = "pd_check_results"
        else:
            self.count += 1
            results = os.path.join(
                self.config["scratch"], "results.{}".format(self.count)
            )
            env["PD_CHECK_RESULTS"] = results
            # nobody reads what the starting state prints
            env["PYTEST_ADDOPTS"] = PYTEST_OPTIONS + TRACEBACKS[whole or bool(back)]
            if tests:
                env["PD_CHECK_ONLY"] = results + ".only"
                with open(env["PD_CHECK_ONLY"], "w") as handle:
                    json.dump([same(name[len(suite.at) :]) for name in tests], handle)
        if "PYTEST_PLUGINS" in env and (suite.at, command) in self.unplugged:
            unplug(env)
        # a search path that the command itself sets holds the plugin too
        held = shlex.quote(self.plugins) + os.pathsep
        asked = OWN_PATH.sub(lambda found: found.group() + held, command)
        ran = self.stage(suite, asked, seconds, back, configuration, env)
        if "PYTEST_PLUGINS" in env and UNPLUGGED.search(ran.output):
            self.unplugged.add((suite.at, command))
            unplug(env)
            ran = self.stage(suite, asked, seconds, back, configuration, env)
        self.read_results(suite, ran, results)
        # what ran of the starting state, or of an earlier version of a test, says nothing of
        # what ran of the work
        if not back and not suite.tests(configuration):
            suite.modules.update(ran.modules)
        if (suite.at, command) in self.unplugged and STOPPED.search(ran.output):
            ran.ended, ran.stopped = False, True
        if whole:
            self.suite_left -= ran.seconds
            self.other_until += ran.seconds
        if say_so:
            emit(summary(ran))
        return ran

    def each(
        self,
        suite,
        files,
        seconds,
        back=(),
        configuration=(),
        say_so=None,
        tests=(),
        alone=(),
        whole=False,
        most=None,
    ):
        """The tests of ``files``, as ``run``. A runner can break off as a whole because of one of
        them, before it ran any: for a database that is not there, for a ``conftest.py`` that does
        not load. Or all of them need more memory than the session has. Then they run in parts, and
        a file for which it breaks off alone counts as a test that fails. ``alone`` are those of
        which that is known already; more than ``most`` do not run together."""
        if say_so:
            self.announce(say_so, suite, suite.only(files))
        began, shown, last, breaks, works = time.monotonic(), None, None, 0, False
        rest = [path for path in files if path not in alone]
        parts = [[path] for path in files if path in alone] + ([rest] if rest else [])
        while parts and (last is None or time.monotonic() - began < seconds):
            part, room = parts.pop(0), max(5.0, began + seconds - time.monotonic())
            if most and len(part) > most:
                parts.insert(0, part[most:])
                part = part[:most]
            last = self.run(
                suite,
                suite.only(part),
                room,
                back,
                configuration,
                "A part" if whole else None,
                whole,
                tests,
            )
            last.files = set(part)
            if last.broke or last.full:
                breaks += 1
                if breaks > BREAKS:
                    parts.append(part)
                    break
                if len(part) > 1:
                    # until one is known to run, a single file is the quickest question
                    cut = len(part) // 2 if works or last.full else 1
                    most = cut if last.full else most
                    parts[:0] = [part[:cut], part[cut:]]
                    continue
                # if it was this one's memory, the others may run together again
                most = None if last.full else most
                last.code, last.full = last.code or 1, False
                last.ended, last.silent = True, set(part)
                last.failed = sorted({*last.failed, *part})
            shown = shown.join(last) if shown else last
            works = len(shown.files) > len(shown.silent)
            if len(shown.silent.difference(alone)) > 1 and not works:
                break  # it runs none of them
        shown = shown or last
        shown.seconds = time.monotonic() - began
        if parts:
            shown.ended = False
            shown.full = last.full and shown.seconds < seconds
            if shown.full or shown.seconds >= seconds:
                shown.code = None
        if say_so:
            emit(summary(shown))
            if shown.silent:
                emit("The runner broke off for " + ", ".join(sorted(shown.silent)))
        return shown

    def stage(self, suite, command, seconds, back, configuration, env):
        command = all_run(command)
        if not self.python:  # an environment may know it by its other name only
            command = re.sub(r"^python ", "python3 ", command)
        reader, writer = os.pipe()
        status, status_in = os.pipe()
        began = time.monotonic()
        pid = os.fork()
        if pid == 0:
            try:
                os.setsid()
                os.close(reader)
                os.close(status)
                for number in (1, 2):
                    os.dup2(writer, number)
                stage_main(
                    self.config, back, configuration, command, suite.at, env, status_in
                )
            except BaseException as error:
                # said to the program, never to the tests' output
                refused = getattr(error, "refused", type(error).__name__)
                os.write(status_in, refused.encode("utf-8", "replace"))
            finally:
                os._exit(1)
        os.close(writer)
        os.close(status_in)
        output, told, beat, full = bytearray(), b"", began + 30, False
        look = began + 1  # what an earlier stage held is given back by then
        while True:
            now = time.monotonic()
            if now - began >= seconds:
                break
            if self.memory and now >= look:
                full, look = held() > self.memory, now + 0.25
                if full:
                    output += b"\n[stopped: the session has no more memory for it]\n"
                    break
            ready, _, _ = select.select(
                [reader], [], [], min(0.25, seconds - (now - began))
            )
            if now > beat:
                emit("... {} s".format(int(now - began)))
                beat = now + 30
            if ready:
                data = os.read(reader, 1 << 16)
                if not data:
                    break
                output += data
                if len(output) > OUTPUT:
                    output = (
                        output[: OUTPUT // 8] + b"\n[...]\n" + output[-OUTPUT // 2 :]
                    )
        spent = time.monotonic() - began
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        while True:
            data = os.read(status, 4096)
            if not data:
                break
            told += data
        os.close(reader)
        os.close(status)
        lines = told.decode("utf-8", "replace").splitlines()
        if not lines or lines[0] != "ready":
            raise Unavailable(lines[0] if lines else "no view")
        code = int(lines[1]) if len(lines) > 1 and lines[1].isdigit() else None
        text = ESCAPES.sub(
            "", bytes(output).decode("utf-8", "replace").replace("\r\n", "\n")
        )
        ran = Ran(code, spent, text)
        ran.full = full and code is None  # else only what it left behind was stopped
        return ran

    def read_results(self, suite, ran, results):
        """What ran and what failed: from the plugin for pytest, else from the runner's words."""
        if results is not None:
            did, began, said = {}, {}, set()
            for line in read("/", results, 64 << 20).splitlines():
                fact = parsed(line)
                said.update(fact)
                name = str(fact.get("id"))
                if "unloaded" in fact:
                    ran.unloaded.add(suite.at + name)
                if "loaded" in fact:
                    ran.seen.add(same(suite.at + name))
                elif "began" in fact:
                    began[name] = fact["began"]
                elif "ended" in fact:
                    began.pop(name, None)
                elif "did" in fact and did.get(name) != "failed":
                    did[name] = fact["did"]
            if ran.code is None and not ran.full:
                # what still ran when the time was up, for a minute or more
                for name, at in began.items():
                    if time.time() - at > HANGS_SECONDS:
                        did[name] = "failed"
            if os.path.exists(results):
                os.unlink(results)
            ran.exact = True
            ran.failed = sorted(
                suite.at + name for name, how in did.items() if how == "failed"
            )
            for name, how in did.items():
                name = same(suite.at + name)
                ran.seen.add(name)
                if how == "passed":
                    ran.good.update([name, *above(suite, name)])
            ran.failures = len(ran.failed)
            ran.passed = sum(1 for how in did.values() if how == "passed")
            ran.skipped = sum(1 for how in did.values() if how == "skipped")
            ran.counted = bool(did)
            # 1: tests failed, and then it named one; 5: there was none to run. Only the plugin says
            # that it came to its end: code can end the process, with any exit code, or take its place.
            whole = "finished" in said and "stopped" not in said
            ran.ended = whole and (ran.code in (0, 5) or ran.code == 1 and bool(did))
            return
        numbers = {}
        for pattern in COUNTS:
            for match in pattern.finditer(ran.output):
                ran.counted = True
                for name, value in match.groupdict().items():
                    if value:
                        name = name.rstrip("2")
                        numbers[name] = numbers.get(name, 0) + (
                            int(value) if value.isdigit() else 1
                        )
        ran.ended = ran.complete and ran.counted or ran.code == 0 and not suite.counts
        # a module that Python's own runner could not load is named in unittest's own
        if suite.stand_in:
            began = UNIT_BEGAN.findall(ran.output)
            ran.modules = [m for m in began if not m.startswith("unittest.")]
        if not ran.counted and suite.kind in ("labels", "unittest"):
            # without its last words it still said how each test did, as it went
            for unit, of, how in UNIT_LINE.findall(ran.output):
                ran.counted, test = True, unit_name(unit, of)
                name = {"ok": "passed", "FAIL": "failed", "ERROR": "failed"}.get(
                    how, "skipped"
                )
                numbers[name] = numbers.get(name, 0) + 1
                ran.failed += [test] if name == "failed" else []
                ran.good.update([same(test)] if name == "passed" else [])
                ran.seen.add(same(test))
        ran.failures, ran.skipped = numbers.get("failed", 0), numbers.get("skipped", 0)
        whole = numbers.get("ran", 0) - ran.failures - ran.skipped
        ran.passed = numbers.get("passed", max(whole, 0))
        names = []
        for match in FAILED_NAMES.finditer(ran.output):
            found = {k: v for k, v in match.groupdict().items() if v}
            if "unit" in found:
                names.append(unit_name(found["unit"], found["of"]))
                if found["of"].startswith("unittest.loader"):
                    ran.unloaded.add(found["unit"])
            elif "file" in found:
                names.append(
                    found["file"] + (" > " + found["in"] if "in" in found else "")
                )
            else:
                names += [name.strip() for name in found.values()]
        ran.failed = sorted(set(ran.failed + names)) if ran.failures or ran.code else []


def unit_name(test, of):
    """The name by which Python's own runner finds a test; older versions print it in two parts."""
    if of.startswith("unittest.loader"):  # a module that cannot be loaded
        return test
    return of if of.endswith("." + test) else of + "." + test


def summary(ran):
    parts = [
        "{} {}".format(n, w)
        for n, w in ((ran.passed, "passed"), (ran.failures, "failed"))
        if n
    ]
    parts += ["{} skipped".format(ran.skipped)] if ran.skipped else []
    said = (
        ", ".join(parts)
        if ran.counted
        else "the output does not say how many tests ran"
    )
    if not ran.complete:
        up = "the session had no more memory for it" if ran.full else "the time was up"
        return "{} when {} after {} s".format(said, up, int(ran.seconds))
    return "{}, exit code {}, {} s".format(said, ran.code, int(round(ran.seconds)))


def same(name):
    """A test's name without what differs from one run to the next."""
    return re.sub(r"0x[0-9a-fA-F]+", "0x", name)


def above(suite, name):
    """The names of what holds a test: when its module does not load, or its class is not set up,
    the runner names that and not the test."""
    if suite.kind in ("unittest", "labels"):
        parts = name.split(".")
        held = [".".join(parts[:end]) for end in range(1, len(parts))]
        return held + [
            of + ".setUp" + what for of in held for what in ("Class", "Module")
        ]
    if suite.kind != "pytest":
        return []
    parts, folder = name.split("::"), os.path.dirname(name.split("::")[0])
    held = ["::".join(parts[:end]) for end in range(1, len(parts))]
    while folder:
        held += [folder, folder + "/__init__.py"]
        folder = os.path.dirname(folder)
    return held


def whole_too(ran, before):
    """Whether a command that failed without the name of a test is an "old" failure, by what
    ``before`` showed of the starting state, or an "unseen" one; else it is new."""
    if before is None:
        return "unseen"
    if before.tests and not ran.tests or before.ended and ran.broke:
        return "new"  # there it ran tests, or came to its end
    if before.code or before.failures or before.broke:
        return "old"
    return "new" if before.complete else "unseen"


# -- the stages ---------------------------------------------------------------------------------


class Check:
    def __init__(self, config, work, told):
        self.config, self.work = config, work
        self.runner = Runner(config)
        self.explained = config.get("explained") or {}
        self.tested = bool(told["tests"])  # the work has a test of its own
        #: Those that stand for their tests in a suite that runs in parts.
        self.folders = set()
        self.excerpts = []

    def excerpt(self, title, text, size=6000):
        text = text.strip()
        if text:
            text = text if len(text) <= size else "[...]\n" + text[-size:]
            self.excerpts.append("{}:\n{}".format(title, text))

    def files_of(self, suite, names):
        """The test files of these tests, as far as the names say it."""
        files, base = set(), suite.at
        if suite.kind == "labels":
            base = suite.beside()
        for name in names:
            paths = [name]  # a file that failed as a whole
            if suite.kind == "labels":
                parts = name.split(".")
                paths += [
                    base + "/".join(parts[:end]) + ".py"
                    for end in range(len(parts), 0, -1)
                ]
            else:
                name = re.split(r"::| > ", name)[0]
                paths += [name, os.path.normpath(base + name)]
            known = (self.work.files, self.work.had, self.folders)
            files.update([p for p in paths if any(p in some for some in known)][:1])
        return sorted(files)

    def shown(self, suite, ran, names):
        """How these tests did in that stage: "failed", "held" when what holds them failed, so that
        they could not run, "passed", "other" when they are not there or were skipped, and None
        when nobody saw it."""
        failing, found = {same(name) for name in ran.failed}, {}
        for name in names:
            plain, files = same(name), self.files_of(suite, [name])
            if plain in failing:
                how = "failed"
            elif plain in ran.good:
                how = "passed"
            elif failing.intersection(above(suite, plain)):
                how = "held"
            elif ran.silent.intersection(files):
                how = "held"
            elif plain in ran.seen:
                how = "other"
            elif not ran.ended or ran.silent and not files:
                how = None
            elif files and ran.files is not None and not ran.files.intersection(files):
                how = None
            else:
                how = "other" if ran.exact else "passed"
            found[name] = how
        return found

    def wrote(self, suite, name):
        """Whether this Run wrote that test: its file is new, or names it now and did not before."""
        files = self.files_of(suite, [name])
        if files and not {*self.work.had, *self.folders}.intersection(files):
            return True
        if suite.kind in ("unittest", "labels"):
            title = name.split(".")[-1]
        else:
            title = re.split(r"::| > | \u203a ", re.sub(r"\[.*", "", name))[-1]
        word = re.compile(r"(?<!\w)" + re.escape(title) + r"(?!\w)")
        files = files or list(filter(self.work.holds_tests, self.work.mine))
        now = any(word.search(read(self.work.root, path, LARGE)) for path in files)
        return now and not any(
            word.search(self.work.was(path, LARGE)) for path in files
        )

    def there_too(self, suite, names, before):
        """Which of these tests fail on the starting state as well, by what ``before`` showed of
        it, and which nobody saw there. One that this Run wrote answers for itself."""
        old, unseen = [], []
        for name, how in self.shown(suite, before, names).items():
            if how == "failed":
                old.append(name)
            elif how in ("held", None) and not self.wrote(suite, name):
                (old if how else unseen).append(name)
        return old, unseen

    def sort_failures(self, suite, ran, report, configuration=(), whole=False):
        """Say in the report which failures are new: neither those that the starting state has as
        well, nor those that a second run sees pass. Those that nobody saw on the starting state
        are ``unseen``: they are told, and held against nobody. One without a name is None: the
        ``whole`` command failed or broke off, or its output does not say which test it was.
        """
        runner, known = self.runner, set()
        # with the other runners two tests can share a name
        if suite.kind not in ("node", "other"):
            known = {same(name) for name in report["old"] if name}
        names = [name for name in ran.failed if same(name) not in known]
        nameless = whole and (ran.broke or not ran.failed)
        judged = set(names)
        report["unseen"] = [name for name in report["unseen"] if name not in judged]
        files = self.files_of(suite, names)
        single = suite.kind != "other" and bool(files)
        old, unseen, back = [], [], self.work.back
        before, say_so = None, "The same tests on the starting state"
        # those of all tests may also take what these have left of their time
        time_for = max(runner.left(KEPT_SECONDS), runner.suite_room() if whole else 0)
        # a new file for which the runner breaks off: does it so without the change too?
        apart = ran.silent.difference(self.work.had, self.folders)
        there = {*self.work.had, *self.folders, *apart}
        there = [path for path in files if path in there]
        choice = [name for name in names if name]
        if single and there:
            back = [path for path in back if path not in apart]
            before = runner.each(
                suite,
                there,
                time_for,
                back,
                say_so=say_so,
                tests=choice,
                alone=ran.silent,
            )
            over = max(0.0, before.seconds - KEPT_SECONDS) if whole else 0.0
            runner.suite_left -= over
            runner.other_until += over
            old, unseen = self.there_too(suite, names, before)
            names = [name for name in names if name not in apart.intersection(old)]
            old = [name for name in old if name not in apart]
            twice = before.ended and ran.failures > before.failures > 0 and not known
            shared = {same(name) for name in before.failed}
            if twice and not ran.exact and shared.issuperset(map(same, names)):
                # one more than there, all of one name: two tests share it
                old, names, report["shared"] = [], [None], True
        counted = 0  # how many failed there, where only the numbers tell that one more fails here
        if nameless or names and not single:
            # only the whole command can say it: in the time of the whole suites, if need be
            room = max(runner.left(KEPT_SECONDS), runner.suite_room())
            room, before = min(room, 2 * ran.seconds + 30), None
            if ran.seconds < room:
                before = runner.run(
                    suite,
                    suite.command,
                    room,
                    back,
                    say_so=say_so,
                    whole=room > KEPT_SECONDS,
                    tests=() if nameless else names,
                )
            if not single:
                old, unseen = (
                    self.there_too(suite, names, before) if before else ([], names)
                )
                if before and before.ended and before.failures and not ran.exact:
                    if ran.failures - before.failures > len(set(names) - set(old)):
                        # two tests share a name, and one more of them fails than failed there
                        names, counted = [*names, None], before.failures
                        report["shared"] = True
            if nameless:
                names = [*names, None]
                verdict = whole_too(ran, before)
                old += [None] if verdict == "old" else []
                unseen += [None] if verdict == "unseen" else []
        # how the work has the tests run: without its tests and what stands beside them
        run = [path for path in report["config"] if not self.work.is_test(path)]
        if before and before.stopped and run and any(unseen):
            # behind the stop: the starting code and its tests, run as the work has them run. A test
            # that is seen to pass there is no old failure; nothing else is taken from that look.
            room = max(runner.left(KEPT_SECONDS), runner.suite_room() if whole else 0)
            say_so = "The starting code, with the tests run as the work has them run"
            if single:
                behind = runner.each(
                    suite, there, room, back, run, say_so, choice, ran.silent
                )
            else:
                behind = runner.run(suite, suite.command, room, back, run, say_so)
            over = max(0.0, behind.seconds - KEPT_SECONDS) if whole else 0.0
            runner.suite_left -= over
            runner.other_until += over
            shown = self.shown(suite, behind, list(filter(None, unseen)))
            seen = {name for name, how in shown.items() if how == "passed"}
            # a module that could not be loaded is named, not its tests: none of them was seen
            seen = {name for name in seen if name.split("::")[0] not in behind.failed}
            unseen = [name for name in unseen if name not in seen]
        report["old"] += [name for name in old if name not in report["old"]]
        report["unseen"] += unseen
        failed = [name for name in names if name not in {*old, *unseen}]
        room = runner.left(KEPT_SECONDS)
        if failed and (single or ran.seconds < room):
            named = [name for name in failed if name]
            say_so, did = "The new failures again", {}
            if single:
                files = self.files_of(suite, named) or files
                did, again = self.looks(
                    suite, ran, named, files, say_so, (), configuration, "passed"
                )
            else:
                again = runner.run(
                    suite, suite.command, room, (), configuration, say_so
                )
                did = {
                    name: {how} for name, how in self.shown(suite, again, named).items()
                }
            passed = {name for name in named if "passed" in did[name]}
            if again.code == 0 and again.ended and not (nameless and single):
                passed.add(None)
            if counted and again.ended and again.failures <= counted:
                passed.add(None)
            report["flaky"] += [name for name in failed if name in passed]
            failed = [name for name in failed if name not in passed]
            if failed and single and there:
                excused = self.without_the_change(
                    suite, ran, failed, back, (there, choice), configuration
                )
                for how, names in excused.items():
                    report[how] += names
                    failed = [name for name in failed if name not in names]
            ran = again
        if failed:
            report["new"] += failed
            self.excerpt("The output of the new failures", ran.output)

    def looks(
        self, suite, ran, names, files, say_so, back=(), configuration=(), until=None
    ):
        """These failures of ``ran`` by themselves, more than once or ``until`` each of them did
        that: what it did, as often as it was seen, and the last look."""
        did = {name: set() for name in names}
        for _look in range(LOOKS):
            last = self.by_themselves(
                suite, ran, names, files, say_so, back, configuration
            )
            for name, how in self.shown(suite, last, names).items():
                did[name].add(how)
            if last.seconds > LOOK_SECONDS:
                break
            if until and all(until in how for how in did.values()):
                break
        return did, last

    def by_themselves(self, suite, ran, names, files, say_so, back, configuration):
        """These failures of ``ran`` once more, by their names if that will do, or with their
        ``files``."""
        runner, few = self.runner, 0 < len(names) <= 200
        few = few and suite.kind in ("unittest", "labels")
        if few and not ran.silent.intersection(names):
            command, room = suite.only(names), runner.left(KEPT_SECONDS)
            again = runner.run(suite, command, room, back, configuration, say_so)
            strange = {same(name) for name in again.failed} - set(map(same, names))
            if not (again.broke or again.full or strange):
                return again
            # it does not find a test by the name that it gave it
        return runner.each(
            suite,
            files,
            runner.left(KEPT_SECONDS),
            back,
            configuration,
            say_so,
            names,
            ran.silent,
        )

    def without_the_change(self, suite, ran, failed, back, choice, configuration):
        """Which of these failures are none of the change's. They passed on the starting state, but
        once, and among the others of that ``choice``; and a test can fail by chance, or need one
        that runs before it. The change is to blame when one and the same choice of tests fails with
        it and passes without it.
        """
        names = [name for name in failed if name and not self.wrote(suite, name)]
        there = self.files_of(suite, names)
        excused = {"flaky": [], "old": [], "unseen": []}
        if not there:
            return excused
        say_so = "The same choice on the starting state"
        did, _last = self.looks(suite, ran, names, there, say_so, back)
        fails = [name for name in names if did[name] & {"failed", "held"}]
        excused["flaky"] = [name for name in fails if "passed" in did[name]]
        alone = [name for name in fails if name not in excused["flaky"]]
        if alone:
            # by themselves they always fail there, so only the choice in which they passed can say it
            files, tests = choice
            now = self.runner.each(
                suite,
                files,
                self.runner.left(KEPT_SECONDS),
                (),
                configuration,
                "The choice that passed there, with the change",
                tests,
                ran.silent,
            )
            shown = self.shown(suite, now, alone)
            excused["old"] = [name for name in alone if shown[name] == "passed"]
            excused["unseen"] = [name for name in alone if shown[name] is None]
        return excused

    def beside(self, suite):
        """What is cheap: the tests of this Run, first and by themselves, those near the change,
        the new ones on the starting state, and the earlier version of those that it changed. It
        comes first for every command.
        """
        work, runner = self.work, self.runner
        if (
            suite.kind == "pytest"
            and suite.declared != "owner"
            and not runner.has_pytest(suite)
        ):
            suite.without_pytest(work.had, work.files)
        report = dict(suite.view(), new=[], old=[], flaky=[], unseen=[])
        report["concerned"] = suite.concerned(work.mine)
        report["removed"] = suite.removed
        mine = [path for path in work.mine if suite.holds(path)]
        added = suite.tests(path for path in mine if path in work.files)
        # what this Run changed of the tests, and cannot be asked for by file in its earlier version
        settings = work.settings(suite) if suite.declared != "run" else []
        shared = [
            path
            for path in work.tests_of(suite)
            if path in work.had and not suite.tests([path])
        ]
        report["config"] = list(dict.fromkeys(settings + shared))
        others = [
            path for path in mine if not work.is_test(path) and not is_document(path)
        ]
        others = [path for path in related(work, suite, others) if path not in added]
        near, room = None, NEAR_SECONDS
        if added:
            near = suite.own = runner.each(
                suite, added, runner.left(room), say_so="The tests of this task"
            )
            room -= near.seconds
        if others:
            ran = runner.each(
                suite, others, runner.left(room), say_so="Tests near the change"
            )
            near = near.join(ran) if near else ran
        if near:
            report["near"] = near.view()
            if near.failed:
                self.sort_failures(suite, near, report)
            if added and not report["new"]:
                report["added"] = self.on_the_start(suite, added, suite.own)
            elif others and not report["new"] and not self.tested:
                report["added"] = self.shown_by(suite, others, near)
        replaced = suite.tests(path for path in mine if path in work.had)
        if replaced and not report["new"]:
            report["replaced"] = self.old_versions(suite, replaced, report)
        return report

    def waits(self, reports):
        """Whether the model has something to do first, so that the whole suites need not run."""
        shown = [
            report["added"]["fail_before"] for report in reports if report.get("added")
        ]
        untested = not self.tested or (
            shown and not any(fails is not False for fails in shown)
        )
        changed = any(
            report.get("replaced", {}).get("failed") or report.get("removed")
            for report in reports
        )
        return (
            any(report["new"] for report in reports)
            or (untested and not self.explained.get("no_new_test"))
            or (changed and not self.explained.get("changed_tests"))
        )

    def shown_by(self, suite, others, now):
        """The project's own tests that show the change of a Run that wrote none, as when the task
        was to make them pass: they fail on the state before it, each time, and pass ``now``. On the
        state that the thread began with, every test of an earlier Run fails and shows nothing.
        """
        back, room = self.work.back, self.runner.left(KEPT_SECONDS)
        explained = self.explained.get("no_new_test")
        if explained or not self.work.apart or now.seconds > room:
            return None
        if suite.stand_in:  # only a test that ran on the work can have passed there
            others = [path for path in others if suite.ran_tests_of(path)]
            if not others:
                return None
        say_so = "The same tests on the starting state, where one may fail"
        before = self.runner.each(suite, others, room, back, say_so=say_so)
        shown = self.shown(suite, now, before.failed)
        names = [name for name, how in shown.items() if how == "passed"]
        files = self.files_of(suite, names)
        if files:
            did, _last = self.looks(suite, before, names, files, say_so, back)
            names = [name for name in names if did[name] == {"failed"}]
            files = self.files_of(suite, names)
        self.tested = self.tested or bool(files)
        return {"files": files, "fail_before": True} if files else None

    def on_the_start(self, suite, added, now):
        """The new and changed tests on the starting code: one that shows the change was seen to
        fail there and to pass ``now``."""
        if suite.stand_in:  # only a test that ran on the work can have passed there
            ran_there = [path for path in added if suite.ran_tests_of(path)]
            if not ran_there:
                return {"files": added, "fail_before": False}
            added = ran_there
        back = [path for path in self.work.back if not self.work.is_test(path)]
        settings = [path for path in self.work.settings(suite) if path in back]
        if len(settings) == len(back):
            settings = []  # they are the change
        room = self.runner.left(KEPT_SECONDS)
        if not back or now.seconds > room:
            return {"files": added, "fail_before": None}
        say_so = "The new tests on the starting state, where one must fail"
        files = [path for path in added if path not in now.silent]
        if suite.kind == "other":
            ran = self.runner.run(suite, suite.command, room, back, settings, say_so)
        elif files:
            ran = self.runner.each(suite, files, room, back, settings, say_so)
        else:
            ran = now  # none of them runs on the work
        shows = "passed" in self.shown(suite, now, ran.failed).values()
        named = ran.exact or ran.failed or not (ran.code or ran.failures)
        if not named:  # what fails there: is all well now, or less wrong?
            shows = now.code == 0 or ran.failures > now.failures
        if not shows and now.failed:
            self.excerpt("The output of the tests of this task", now.output, 3000)
        # the time is an excuse for what was not seen, and so is a command that says nothing at all
        known = shows or ran.complete and now.complete and (named or ran.counted)
        return {"files": added, "fail_before": shows if known else None}

    def still_fails(self, suite, name, ran):
        """Whether a test that fails in its earlier version fails in its present one too, by what
        ``ran`` showed of that one, or nobody saw how it did there. Else the change of the test is
        what made it pass, or took it away."""
        files = self.files_of(suite, [name])
        if files and not {*self.work.files, *self.folders}.intersection(files):
            return False  # its file is gone
        how = self.shown(suite, ran, [name])[name] if ran else None
        return how in (None, "failed", "held")

    def old_versions(self, suite, files, report):
        """The tests that this Run changed or removed, as they were, on the new code, with all else
        that it changed of what they run with. One that fails there needs a reason, also where it
        failed before the task, if it does not fail as the work leaves it."""
        work, runner = self.work, self.runner
        configuration = [*files, *report["config"]]
        ran = runner.each(
            suite,
            files,
            runner.left(KEPT_SECONDS),
            (),
            configuration,
            say_so="The earlier version of the changed tests",
        )
        failed = ran.failed
        if failed:
            before = runner.each(
                suite,
                files,
                runner.left(KEPT_SECONDS),
                work.back,
                tests=failed,
                alone=ran.silent,
            )
            old, unseen = self.there_too(suite, failed, before)
            made = [n for n in old if not self.still_fails(suite, n, suite.own)]
            if made:  # once more, for a test can fail by chance
                again = runner.each(
                    suite,
                    files,
                    runner.left(KEPT_SECONDS),
                    (),
                    configuration,
                    tests=made,
                    alone=ran.silent,
                )
                shown = self.shown(suite, again, made)
                made = [name for name in made if shown[name] != "passed"]
            report["unseen"] += unseen
            failed = [
                name for name in failed if name in made or name not in old + unseen
            ]
        if failed:
            self.excerpt("The earlier tests on the new code", ran.output, 3000)
        return {"files": files, "failed": failed, "complete": ran.ended}

    def whole(self, suite, report):
        """Every test that the project has, as the work leaves them. Where it changed more of them than
        what can be asked for by file, all of them run first as they were before it, unless the reply
        says why they had to change."""
        earlier = None
        if report["config"] and not self.explained.get("changed_tests"):
            files = {*report["config"], *self.work.tests_of(suite)}
            say_so = "All tests as they were before this task"
            held = sorted(files)
            earlier = self.all(suite, report, held, say_so)
            report["before"] = earlier.view()
            if report["new"] or self.runner.suite_room() < 5:
                return
        ran = self.all(suite, report, (), "All tests")
        report["whole"] = ran.view()
        report["unloaded"] = sorted(ran.unloaded)[:NAMES]
        if earlier:
            self.made_to_pass(suite, report, earlier, ran, held)
        showed = ran.complete and (ran.tests or not ran.code)
        if suite.kind == "other" and showed and not report["new"]:
            # its tests cannot be asked for by file
            tests = [path for path in self.work.tests() if suite.runs(path)]
            if tests:
                report["added"] = self.on_the_start(suite, tests, ran)

    def made_to_pass(self, suite, report, earlier, ran, configuration):
        """What fails with the tests and their setup as they were before the work, and does not as
        the work leaves them: that change made it pass, or keeps it from running."""
        made = [
            name
            for name in earlier.failed
            if name not in report["flaky"] and not self.still_fails(suite, name, ran)
        ]
        fewer = earlier.ended and ran.ended and earlier.failures > max(ran.failures, 0)
        # or it says nothing but how it ended
        fewer = fewer or bool(earlier.code) and ran.code == 0
        if not earlier.failed and fewer and None not in report["flaky"]:
            made = report["config"]  # which test it was, the runner does not say
        if (
            made
        ):  # once more, for a test can fail by chance: what is seen to pass then goes
            runner = self.runner
            room = max(runner.left(KEPT_SECONDS), runner.suite_room())
            files = self.files_of(suite, made) if earlier.failed else []
            if files and suite.kind != "other":
                again = runner.each(
                    suite, files, room, (), configuration, tests=made, whole=False
                )
            else:
                again = runner.run(suite, suite.command, room, (), configuration)
            over = max(0.0, again.seconds - KEPT_SECONDS)  # of the whole suites' time
            runner.suite_left -= over
            runner.other_until += over
            if earlier.failed:
                shown = self.shown(suite, again, made)
                made = [name for name in made if shown[name] != "passed"]
            elif again.ended and again.code == 0:
                made = []
        if made:
            replaced = report.get("replaced") or {
                "files": report["config"],
                "failed": [],
                "complete": True,
            }
            failed = sorted({*replaced["failed"], *made})[:NAMES]
            report["replaced"] = dict(replaced, failed=failed)

    def left_out_of(self, suite, report):
        """Which test files Python's own runner, standing in for pytest, did not run every test
        of: the project's from before this work and the Run's own."""
        work = self.work
        # before the whole suite's end, the time may be all that kept a file from running
        ended = (report.get("whole") or {}).get("complete") is True

        def holds(path):
            return HOLDS_A_TEST.search(read(work.root, path, LARGE))

        there = [path for path in suite.earlier if holds(path)]
        own = [path for path in work.mine if suite.holds(path) and path in work.files]
        missed = [
            path
            for path in dict.fromkeys(there + list(filter(holds, suite.tests(own))))
            if pytest_only(read(work.root, path, LARGE))
            or (ended and not suite.ran_tests_of(path))
        ]
        return {
            "unrun": missed[:NAMES],
            "unrun_count": len(missed),
            "unrun_all": bool(there)
            and all(p in missed and not suite.ran_tests_of(p) for p in there),
        }

    def all(self, suite, report, configuration, say_so):
        """The whole suite once, with what is new of its failures in the report. Once the
        task's own tests or those near its change have run, it has ``AFTER_NEAR_SECONDS`` at
        most."""
        runner, files = self.runner, self.work.had if configuration else self.work.files
        near = report.get("near") or {}
        ran_near = near.get("counted") and near.get("passed", 0) + near.get("failed", 0)
        until = time.monotonic() + AFTER_NEAR_SECONDS if ran_near else None

        def time_left():
            left = runner.suite_room()
            if until is not None:
                left = min(left, until - time.monotonic())
            return max(5.0, left)

        ran = runner.run(
            suite, suite.command, time_left(), (), configuration, say_so, whole=True
        )
        units = suite.units(files) if ran.full else []
        if units:
            self.folders.update(unit for unit in units if unit not in files)
            emit(
                "The session has not enough memory for all at once, so they run in parts."
            )
            most = max(1, len(units) // 2)
            while most > 1 and suite.only(units[:most]) == suite.command:
                most //= 2  # more names than one command can hold
            ran = runner.each(
                suite, units, time_left(), (), configuration, whole=True, most=most
            )
            emit(say_so + ": " + summary(ran))
        # of the work as it is: where its earlier tests stop, the check says that it saw only part
        if ran.stopped and not configuration:
            report["stopped"] = True
        if ran.broke or ran.full or not ran.tests and ran.code:
            self.excerpt("The end of the output", ran.output, 3000)
        if ran.tests or not ran.code:  # else it does not start, or it breaks off
            # its failures are looked at twice: on the starting state, and once more
            looks = time.monotonic() + 2 * KEPT_SECONDS
            runner.other_until = max(runner.other_until, looks)
        if ran.failed or ran.failures or ran.code or ran.broke:
            self.sort_failures(suite, ran, report, configuration, whole=True)
        return ran


def patched_packages(env):
    """Installed Python packages whose files are newer than their installation: both states run
    with them, so a change there is behind neither (what this program can say of it cheaply).
    """
    roots = [os.path.join(env.get("HOME", "/"), ".local/lib")]
    roots += [os.path.join(env["VIRTUAL_ENV"], "lib")] if env.get("VIRTUAL_ENV") else []
    patched, looked = [], 0
    for lib in roots:
        for python in sorted(os.listdir(lib)) if os.path.isdir(lib) else []:
            site = os.path.join(lib, python, "site-packages")
            for name in sorted(os.listdir(site)) if os.path.isdir(site) else []:
                record = os.path.join(site, name, "RECORD")
                if not name.endswith(".dist-info") or not os.path.isfile(record):
                    continue
                installed = os.lstat(record).st_ctime + 2
                for row in csv.reader(read("/", record, 8 << 20).splitlines()):
                    if looked > 30000:
                        return patched
                    if row and row[0].endswith(".py"):
                        looked += 1
                        try:
                            newer = (
                                os.lstat(os.path.join(site, row[0])).st_ctime
                                > installed
                            )
                        except OSError:
                            continue
                        if newer:
                            patched.append(name.split("-")[0])
                            break
    return patched


# -- the actions ----------------------------------------------------------------------------------


def facts(work, suites):
    mine, tests = work.mine, work.tests()
    run = [path for path in tests if any(suite.runs(path) for suite in suites)]
    gone = [path for path in mine if work.holds_tests(path) and path not in work.files]
    return {
        "touched": work.touched,
        "own": work.own,
        "mark": work.mark(),
        "apart": work.apart,
        "documents": bool(mine) and all(is_document(path) for path in mine),
        "changed": len(mine),
        "tests": run[:NAMES],
        # those that no command of the project runs show nothing
        "stray": [path for path in tests if path not in run][:NAMES],
        "gone": gone[:NAMES],
        "ignored": work.ignored[:NAMES],
        "commands": [suite.shown() for suite in suites],
        "more": work.more,
    }


def run_check(config):
    work = Work(config)
    if config["action"] == "state":
        state = work.state()
        return {"state": state, "held": work.contents() if state else {}}
    suites = work.suites = suites_of(config, work)
    told = facts(work, suites)
    if config["action"] == "plan" and told["touched"] and told["own"]:
        if not told["documents"]:
            told.update(reading(config, work))
    if (
        config["action"] == "plan"
        or not told["touched"]
        or told["documents"]
        or not suites
    ):
        return told
    check, reports = Check(dict(config, was=work.held), work, told), []
    for suite in suites:
        reports.append(check.beside(suite))
        if reports[-1]["new"]:
            break
    if config.get("whole", True) and not check.waits(reports):
        for suite, report in zip(suites, reports):
            if suite.removed:
                continue
            if check.runner.suite_room() < 5:
                report["left_out"] = True
                continue
            check.whole(suite, report)
            if report["new"]:
                break
    for report in reports:
        for name in ("new", "old", "flaky", "unseen"):
            named = [test for test in report[name] if test]
            # a failure that its runner did not name counts where there is no other
            report[name + "_count"] = len(named or report[name])
            report[name] = named[:NAMES]
        report["config"] = report["config"][:NAMES]
    for suite, report in zip(suites, reports):
        if suite.stand_in:
            report.update(check.left_out_of(suite, report))
    told["suites"] = reports
    told["packages"] = patched_packages(check.runner.env)[:NAMES]
    told["moved"] = Work(config).changed != work.changed
    told["output"] = "\n\n".join(check.excerpts)[-20000:]
    return told


def main():
    config = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    scratch = config["scratch"]
    shutil.rmtree(scratch, ignore_errors=True)
    os.makedirs(os.path.join(scratch, "room"), mode=0o700)
    try:
        say({"type": "result", "outcome": "ok", "check": run_check(config)})
    except Unavailable as error:
        say(
            {
                "type": "result",
                "outcome": "failed",
                "check": {"unavailable": error.refused},
            }
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ in ("__main__", "pd_coding_check"):
    main()
