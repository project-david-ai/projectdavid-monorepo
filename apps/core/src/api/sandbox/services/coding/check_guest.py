"""The check of a coding Run's work by the project's own tests (spec 016, contracts/work-check.md).

Like ``helper.py``, which starts it, this program runs INSIDE the session's gVisor sandbox, and
the sandbox service never imports it into its own process. It reads one JSON object on standard
input and answers in JSON lines: ``output`` messages while it works and one ``result``. What it
says is data: the platform decides, by these facts and never by the model's words, whether the
Run may end as completed (INV-COD-41).

- ``state``: which files differ from the state that the thread began with, by digests.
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

import csv
import ctypes
import errno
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
    "node_modules .venv venv env __pycache__ .pytest_cache .mypy_cache .ruff_cache .tox .nox .eggs "
    "build dist target out coverage htmlcov .coverage .gradle .next .nuxt .turbo .cache .idea "
    ".vscode .parcel-cache .nyc_output .hypothesis .ipynb_checkpoints vendor/bundle".split()
)
#: Files that say something and run nothing. Those that tools read are no documents.
DOCUMENTS = re.compile(
    r"\.(?:md|markdown|mdx|rst|txt|adoc|org|pdf|png|jpe?g|gif|svg|ico|webp)$"
    r"|(?:^|/)(?:LICEN[CS]E|COPYING|NOTICE|AUTHORS|CONTRIBUTORS|CHANGELOG|CHANGES|README)[^/]*$",
    re.I,
)
READ_BY_TOOLS = re.compile(
    r"(?:^|/)(?:(?:.*requirements|constraints).*\.txt|CMakeLists\.txt)$", re.I
)
IN_TESTS = re.compile(r"(?:^|/)(?:tests?|__tests__|specs?|testing|e2e)/", re.I)
#: A file that holds tests, by the names that the test runners look for.
TEST_FILE = re.compile(
    r"(?:^|/)(?:test_[^/]*\.py|[^/]*_test\.py|tests\.py"
    r"|[^/]*[._-](?:test|spec)\.[cm]?[jt]sx?|(?:test|spec)\.[cm]?[jt]sx?|[^/]*_test\.(?:go|exs|rb|dart)"
    r"|test_[^/]*\.rb|[^/]*_spec\.rb|[^/]*(?:Tests?|IT|Spec)\.(?:java|kt|groovy|scala|php|cs|fs))$"
    r"|(?:^|/)__tests__/[^/]+\.[cm]?[jt]sx?$|(?:^|/)tests/[^/]+\.rs$"
)
#: Code of languages that have no names for their test files: there a directory of tests says it.
NAMELESS = re.compile(
    r"\.(?:c|cc|cpp|cxx|sh|bash|bats|pl|t|lua|sql|r|jl|hs|ml|swift|cs|fs|clj|erl|zig|nim)$",
    re.I,
)
#: Rust has its tests beside the code that they test.
INSIDE = re.compile(r"#\[(?:\w+::)*test\b")
#: Files that say how the tests run. Of the shared ones only that part counts (``test_part``).
TEST_CONFIG = re.compile(
    r"(?:^|/)(?:\.?pytest\.ini|conftest\.py|tox\.ini|setup\.cfg|pyproject\.toml|package\.json"
    r"|(?:jest|vitest|karma|playwright)\.conf(?:ig)?\.[^/]+|\.mocharc[^/]*|runtests\.py)$"
)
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
        r"^\s*(?P<passed>\d+) pass$",  # bun
        r"^\s*(?P<failed>\d+) fail$",
        r"^test result: \w+\. (?P<passed>\d+) passed; (?P<failed>\d+) failed; (?P<skipped>\d+) ig",
        r"^(?P<passed>ok)\s+\S+\s+(?:[\d.]+s|\(cached\))",  # go: its packages
        r"^(?P<failed>FAIL)\s+\S+\s+[\d.]+s",
        r"^(?P<ran>\d+) (?:examples?|tests?|runs?)(?:, \d+ assertions)?, (?P<failed>\d+) failures?",
        r"^OK \((?P<ran>\d+) tests?, ",  # phpunit
        r"^Tests: (?P<ran>\d+), Assertions: \d+",
        r"^(?:\[\w+\] )?Tests run: (?P<ran>\d+), Failures: (?P<failed>\d+), Errors: (?P<failed2>\d+)"
        r"(?!.*(?:Time elapsed| in ))",  # maven's total
    )
)
#: The line of each test that Python's own runner writes as it goes, for a run that was cut short.
UNIT_LINE = re.compile(
    r"^(\w+) \(([\w.]+)\)(?:\n[^\n]*?)?? \.\.\. (ok|FAIL|ERROR|skipped|expected failure)",
    re.M,
)
#: How test runners name a test that failed.
FAILED_NAMES = re.compile(
    r"^(?:FAIL|ERROR): (?P<unit>\S+) \((?P<of>[\w.]+)\)"
    r"|^\s*FAIL\s+(?P<file>\S+\.[cm]?[jt]sx?)(?: > (?P<in>.+))?$"
    r"|^\s*\u25cf (?!Console$)(?P<jest>\S.*)$|^\s+\d+\) (?P<numbered>\S.*)$"
    r"|^\s*not ok \d+ -? ?(?P<tap>\S[^#\n]*)"
    r"|^\s*\u2716 (?!failing tests:$)(?P<spec>\S.*?)(?: \([\d.]+ms\))?$"
    r"|^\s*--- FAIL: (?P<go>\S+)|^test (?P<rust>\S+) \.\.\. FAILED|^rspec (?P<rspec>\S+)"
    r"|^\(fail\) (?P<bun>.+?)(?: \[[\d.]+ms\])?$",
    re.M,
)
NODE_RUNNER = re.compile(
    r"\b(?:jest|vitest|mocha|ava)\b|\bnode\b.*--test\b|\breact-scripts test\b"
)

DEPTH = 3  # how deep below the root a package of its own is looked for
SUITES = 12
NAMES = 50
STATE = 5000
RELATED = 40
LARGE = 32 << 20
OUTPUT = 8 << 20
#: Seconds of the stages beside the whole suite, and what is kept of them for its failures.
NEAR_SECONDS = 150
KEPT_SECONDS = 120
#: A test that still runs when the time is up counts as one that hangs after so many seconds.
HANGS_SECONDS = 60

NEW_USER, NEW_MOUNTS, NEW_PIDS = 0x10000000, 0x00020000, 0x20000000

#: Loaded into the project's own pytest: what each test did, as it is known, so that a suite that
#: runs out of time still says what ran. It takes itself out of the environment, for a project's
#: tests may start pytest themselves.
PLUGIN = """
import json, os, time
_path = os.environ.pop("PD_CHECK_RESULTS", None)
os.environ.pop("PYTEST_ADDOPTS", None)
def _say(**fact):
    if _path:
        with open(_path, "a") as handle:
            handle.write(json.dumps(fact) + "\\n")
def pytest_configure(config):
    global _path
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
    if report.failed:
        _say(id=report.nodeid or "collection", did="failed")
def pytest_sessionfinish(session, exitstatus):
    _say(finished=int(exitstatus))
"""


#: One broken module must not keep the others from being run, nor the first failure the rest.
PYTEST_OPTIONS = "-p pd_check_results --continue-on-collection-errors --maxfail=0 --tb=short --disable-warnings"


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


def read(root, path, limit=1 << 20):
    try:
        with open(os.path.join(root, path), "rb") as handle:
            return handle.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


def made_by_tools(path, known=()):
    """Below a directory that tools write, unless the thread began with that directory."""
    parts = path.split("/")
    for index, part in enumerate(parts[:-1]):
        if part in MADE or part.endswith(".egg-info"):
            if "/".join(parts[: index + 1]) not in known:
                return True
    return parts[-1] in (".coverage", ".DS_Store") or parts[-1].endswith(
        (".pyc", ".pyo")
    )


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
                    elif known is None or not made_by_tools(path + "/x", known):
                        stack.append(path + "/")
        except OSError:
            continue
    return found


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


class Work:
    """The state of the workspace beside the one that the thread began with."""

    def __init__(self, config):
        self.root, self.start = config["workspace"], config["start"]
        self.old = set(walk(self.start))
        known = set()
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
        for path in walk(self.root, known) if files is None else files:
            if path not in self.old and not made_by_tools(path, known):
                now = content(os.path.join(self.root, path))
                if now is not None:
                    self.changed[path] = now
        self.files = (self.old | set(self.changed)) - {
            p for p, d in self.changed.items() if not d
        }
        #: What the Run changed: the difference to the state in which it found the workspace.
        before = config.get("before") or {}
        self.mine = sorted(
            p for p, d in self.changed.items() if before.get(key(p)) != d
        )
        keys = {key(path) for path in self.changed}
        self.touched = bool(self.mine) or any(name not in keys for name in before)

    def state(self):
        """What is kept of the state in which a Run found the workspace: digests, no path. With
        more changes than that the whole difference counts as the Run's."""
        if len(self.changed) > STATE:
            return {}
        return {key(path): held for path, held in self.changed.items()}

    def tests(self):
        """The files of the Run's change that hold tests."""

        def inside(root, path):
            return len(INSIDE.findall(read(root, path))) if path.endswith(".rs") else 0

        return [
            path
            for path in self.mine
            if path in self.files
            and (
                holds_tests(path) or inside(self.root, path) > inside(self.start, path)
            )
        ]

    def config_changed(self):
        return [
            path
            for path in self.mine
            if path in self.old
            and TEST_CONFIG.search(path)
            and test_part(path, read(self.start, path))
            != test_part(path, read(self.root, path))
        ]


def is_test(path):
    return bool(TEST_FILE.search(path) or IN_TESTS.search(path)) or path.endswith(
        "conftest.py"
    )


def holds_tests(path):
    """A file of tests: by its name, or in a language without such names by where it stands."""
    return bool(
        TEST_FILE.search(path) or IN_TESTS.search(path) and NAMELESS.search(path)
    )


def is_document(path):
    return (
        bool(DOCUMENTS.search(path))
        and not READ_BY_TOOLS.search(path)
        and not IN_TESTS.search(path)
    )


TEST_SCRIPTS = ("pretest", "test", "posttest")
TEST_FIELDS = ("jest", "vitest", "mocha", "ava")


def scripts_of(package):
    scripts = package.get("scripts")
    return scripts if isinstance(scripts, dict) else {}


def with_test_part(package, other):
    """A ``package.json`` with the part of another that says how the tests run."""
    own, theirs = scripts_of(package), scripts_of(other)
    scripts = {name: own[name] for name in own if name not in TEST_SCRIPTS}
    scripts.update({name: theirs[name] for name in TEST_SCRIPTS if name in theirs})
    merged = {name: value for name, value in package.items() if name not in TEST_FIELDS}
    merged.update({name: other[name] for name in TEST_FIELDS if name in other})
    return dict(merged, scripts=scripts)


def test_part(path, text):
    """What a file says of how the tests run."""
    name = path.rsplit("/", 1)[-1]
    if name == "package.json":
        return json.dumps(with_test_part({}, parsed(text)), sort_keys=True)
    if name in ("pyproject.toml", "setup.cfg"):
        part, inside = [], False
        for line in text.splitlines():
            if line.startswith("["):
                inside = "pytest" in line
            if inside and line.strip() and not line.lstrip().startswith("#"):
                part.append(line.strip())
        return "\n".join(part)
    return text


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
        self.declared = "start"  # or "run" (this Run wrote it), "owner"
        self.changed = False  # this Run gave the project another command

    def holds(self, path):
        return path.startswith(self.at)

    def concerned(self, paths):
        """Whether one of these files is of the kind that this command's tests are for."""
        written = WRITTEN_IN.get(self.language, "")
        return any(
            self.holds(path) and re.search(written, path) and not is_document(path)
            for path in paths
        )

    def shown(self):
        return (
            "cd {} && {}".format(self.at.rstrip("/"), self.command)
            if self.at
            else self.command
        )

    def tests(self, paths):
        """The files of ``paths`` that hold tests of this command, if it can run single files."""
        if self.kind == "other":
            return []
        python = self.kind != "node"
        return [
            path
            for path in sorted(paths)
            if self.holds(path)
            and TEST_FILE.search(path)
            and path.endswith(".py") == python
            and (python or re.search(r"\.[cm]?[jt]sx?$", path))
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
        if self.kind in ("pytest", "unittest"):
            command = "python -m " + self.kind
        elif self.kind == "labels":
            command, names = self.command, [self.label(name) for name in names]
        else:
            command = self.command + (" --" if self.command.startswith("npm ") else "")
        return command + " " + " ".join(shlex.quote(name) for name in names)

    def without_pytest(self, files):
        """The tests of a project where pytest is not installed may still be Python's own kind."""
        apart = self.at + "tests/__init__.py" not in files
        apart = apart and any(path.startswith(self.at + "tests/") for path in files)
        self.kind = "unittest"
        self.command = "python -m unittest discover -v" + (" -s tests" if apart else "")

    def script(self):
        return re.search(r"\S+\.py", self.command).group(0)

    def label(self, name):
        """How Django's runners name the tests of a file: from the directory of the runner."""
        if not name.endswith(".py"):
            return name
        base = os.path.dirname(self.script())
        name = name[len(base) + 1 :] if base and name.startswith(base + "/") else name
        return name[:-3].replace("/", ".")

    def view(self):
        return {
            "command": self.command,
            "directory": self.at.rstrip("/"),
            "source": self.source,
            "declared": self.declared,
        }


def python_suite(root, at, files):
    for name, mark in (
        ("pytest.ini", ""),
        (".pytest.ini", ""),
        ("pyproject.toml", "[tool.pytest"),
        ("tox.ini", "[pytest]"),
        ("setup.cfg", "[tool:pytest]"),
        ("conftest.py", ""),
    ):
        if at + name in files and mark in read(root, at + name):
            return Suite("python", at, "pytest", "python -m pytest", at + name)
    for name in ("runtests.py", "tests/runtests.py"):
        if at + name in files:
            return Suite("python", at, "labels", "python " + name + " -v 2", at + name)
    if at + "manage.py" in files:
        return Suite(
            "python", at, "labels", "python manage.py test -v 2", at + "manage.py"
        )
    return None


def node_suite(root, at, files):
    if at + "package.json" not in files:
        return None
    package = parsed(read(root, at + "package.json"))
    script = scripts_of(package).get("test")
    source = at + "package.json"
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
        return Suite("node", at, kind, manager + " test", source)
    used = {}
    for field in ("dependencies", "devDependencies"):
        used.update(package[field] if isinstance(package.get(field), dict) else {})
    for name, command in (
        ("vitest", "vitest run"),
        ("jest", "jest"),
        ("mocha", "mocha"),
    ):
        if name in used:
            return Suite("node", at, "node", "npx --no-install " + command, source)
    return None


def documented_suite(root, files):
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
        text = re.sub(r"\{envpython\}", "python", read(root, name))
        text = re.sub(r"\s*\{posargs[^}]*\}", "", text)
        for line in text.splitlines():
            line = re.sub(
                r"^\s*(?:[-*$>]\s+)*(?:run:\s*|commands\s*=\s*)?", "", line
            ).strip()
            for part in [line] + re.findall(r"`([^`]+)`", line):
                if KNOWN_COMMAND.fullmatch(part.strip()):
                    command = part.strip()
                    pytest = re.search(r"\bpytest\b", command) is not None
                    return Suite(
                        "any", "", "pytest" if pytest else "other", command, name
                    )
    for name in ("Makefile", "makefile", "GNUmakefile"):
        target = (
            re.search(r"^(test|check)\s*:(?!=)", read(root, name), re.M)
            if name in files
            else None
        )
        if target:
            return Suite("any", "", "other", "make " + target.group(1), name)
    return None


def find_suites(root, files):
    """What the project declares, the outer directory before those in it."""
    folders = {os.path.dirname(path) for path in files if path.count("/") <= DEPTH}
    found = []
    for folder in sorted(
        folders, key=lambda name: (name.count("/") + bool(name), name)
    ):
        at = folder + "/" if folder else ""
        if made_by_tools(at + "x"):
            continue
        here = [python_suite(root, at, files), node_suite(root, at, files)]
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
    tests = [
        path for path in files if TEST_FILE.search(path) and not made_by_tools(path)
    ]
    if not found:
        documented = documented_suite(root, files)
        found += [documented] if documented else []
    if not any(suite.language in ("python", "any") for suite in found):
        if any(path.endswith(".py") for path in tests):
            found.append(Suite("python", "", "pytest", "python -m pytest", ""))
    if not found and any(re.search(r"\.[cm]?js$", path) for path in tests):
        found.append(Suite("node", "", "node", "node --test", ""))
    return found[:SUITES]


def suites_of(config, work):
    """The commands that this check runs: the owner's own, or the starting state's before those that
    this Run wrote. The first are those of the code that it changed."""
    own = config.get("command")
    if own:
        suite = Suite(
            "any",
            "",
            "pytest" if re.match(r"(?:python3? -m )?pytest\b", own) else "other",
            own,
            "",
        )
        suite.declared = "owner"
        return [suite]
    now = find_suites(work.root, work.files)
    suites = find_suites(work.start, work.old)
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
    suites.sort(key=lambda suite: not suite.concerned(work.mine))
    return suites[:SUITES]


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
    """Give files the content of the starting state; a file that it did not have goes. Of a
    ``package.json`` in ``configuration`` only the part goes back that says how the tests run.
    """
    for path in list(paths) + list(configuration):
        source, target = os.path.join(config["start"], path), os.path.join(root, path)
        merged = None
        if path in configuration and path.endswith("package.json"):
            merged = with_test_part(
                parsed(read(root, path)), parsed(read(config["start"], path))
            )
        if os.path.lexists(target) and not os.path.isdir(target):
            os.unlink(target)
        if merged is not None:
            with open(target, "w") as handle:
                json.dump(merged, handle, indent=2)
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
    """What one stage showed."""

    def __init__(self, code, seconds, output):
        self.code = code  # None: the time was up
        self.seconds, self.output = seconds, output
        self.failed, self.passed, self.skipped, self.counted = [], 0, 0, False
        self.failures = 0

    @property
    def tests(self):
        return self.passed + self.failures

    @property
    def complete(self):
        return self.code is not None

    def view(self):
        return {
            "passed": self.passed,
            "failed": self.failures,
            "skipped": self.skipped,
            "seconds": int(round(self.seconds)),
            "complete": self.complete,
            "code": self.code,
            "counted": self.counted,
        }


ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]|[\x00-\x08\x0b-\x1f\x7f]")


class Runner:
    def __init__(self, config):
        self.config = config
        self.env = dict(config["env"])
        for name in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "NODE_OPTIONS", "FORCE_COLOR"):
            self.env.pop(name, None)
        self.env.update(
            {"CI": "true", "NO_COLOR": "1", "COLUMNS": "100", "TERM": "dumb"}
        )
        self.env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
        self.python = shutil.which("python", path=self.env.get("PATH")) is not None
        self.count = 0
        plugins = os.path.join(config["scratch"], "plugin")
        os.makedirs(plugins, exist_ok=True)
        with open(os.path.join(plugins, "pd_check_results.py"), "w") as handle:
            handle.write(PLUGIN)
        self.plugins = plugins
        self.other_until = time.monotonic() + config["other_seconds"]
        self.suite_left = config["suite_seconds"]

    def has_pytest(self, suite):
        return (
            self.stage(
                suite, "python -c 'import pytest'", self.left(30), (), (), self.env
            ).code
            == 0
        )

    def left(self, most=None):
        """Seconds that a stage beside the whole suite may take."""
        left = self.other_until - time.monotonic()
        return max(5.0, left if most is None else min(left, most))

    def run(
        self,
        suite,
        command,
        seconds,
        back=(),
        configuration=(),
        say_so=None,
        whole=False,
    ):
        """One stage; the files ``back`` have the content of the starting state in it, and of
        ``configuration`` the part that says how the tests run. The time of a ``whole`` suite is
        counted apart from that of the others."""
        if say_so:
            emit(
                "{}: {}".format(
                    say_so, suite.shown() if command == suite.command else command[:300]
                )
            )
        env, results = dict(self.env), None
        if suite.kind == "pytest":
            self.count += 1
            results = os.path.join(
                self.config["scratch"], "results.{}".format(self.count)
            )
            env["PD_CHECK_RESULTS"] = results
            env["PYTHONPATH"] = os.pathsep.join(
                filter(None, [self.plugins, env.get("PYTHONPATH")])
            )
            env["PYTEST_ADDOPTS"] = PYTEST_OPTIONS
        ran = self.stage(suite, command, seconds, back, configuration, env)
        self.read_results(suite, ran, results)
        if whole:
            self.suite_left -= ran.seconds
            self.other_until += ran.seconds
        if say_so:
            emit(summary(ran))
        return ran

    def stage(self, suite, command, seconds, back, configuration, env):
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
        output, told, beat = bytearray(), b"", began + 30
        while True:
            now = time.monotonic()
            if now - began >= seconds:
                break
            ready, _, _ = select.select(
                [reader], [], [], min(1.0, seconds - (now - began))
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
        return Ran(code, spent, text)

    def read_results(self, suite, ran, results):
        """What ran and what failed: from the plugin for pytest, else from the runner's words."""
        if results is not None:
            did, began = {}, {}
            for line in read("/", results, 64 << 20).splitlines():
                fact = parsed(line)
                name = str(fact.get("id"))
                if "began" in fact:
                    began[name] = fact["began"]
                elif "ended" in fact:
                    began.pop(name, None)
                elif "did" in fact and did.get(name) != "failed":
                    did[name] = fact["did"]
            if ran.code is None:
                # what still ran when the time was up, for a minute or more
                for name, at in began.items():
                    if time.time() - at > HANGS_SECONDS:
                        did[name] = "failed"
            if os.path.exists(results):
                os.unlink(results)
            ran.failed = sorted(
                suite.at + name for name, how in did.items() if how == "failed"
            )
            ran.failures = len(ran.failed)
            ran.passed = sum(1 for how in did.values() if how == "passed")
            ran.skipped = sum(1 for how in did.values() if how == "skipped")
            ran.counted = bool(did)
            if did or ran.code in (0, 5):
                return
        numbers = {}
        if ran.code is None and suite.kind in ("labels", "unittest"):
            for unit, of, how in UNIT_LINE.findall(ran.output):
                ran.counted = True
                name = {"ok": "passed", "FAIL": "failed", "ERROR": "failed"}.get(
                    how, "skipped"
                )
                numbers[name] = numbers.get(name, 0) + 1
                ran.failed += [unit_name(unit, of)] if name == "failed" else []
        for pattern in COUNTS:
            for match in pattern.finditer(ran.output):
                ran.counted = True
                for name, value in match.groupdict().items():
                    if value:
                        name = name.rstrip("2")
                        numbers[name] = numbers.get(name, 0) + (
                            int(value) if value.isdigit() else 1
                        )
        ran.failures, ran.skipped = numbers.get("failed", 0), numbers.get("skipped", 0)
        whole = numbers.get("ran", 0) - ran.failures - ran.skipped
        ran.passed = numbers.get("passed", max(whole, 0))
        names = []
        for match in FAILED_NAMES.finditer(ran.output):
            found = {k: v for k, v in match.groupdict().items() if v}
            if "unit" in found:
                names.append(unit_name(found["unit"], found["of"]))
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
        return "{} when the time was up after {} s".format(said, int(ran.seconds))
    return "{}, exit code {}, {} s".format(said, ran.code, int(round(ran.seconds)))


def same(name):
    """A test's name without what differs from one run to the next."""
    return re.sub(r"0x[0-9a-fA-F]+", "0x", name)


# -- the stages ---------------------------------------------------------------------------------


class Check:
    def __init__(self, config, work, told):
        self.config, self.work = config, work
        self.runner = Runner(config)
        self.explained = config.get("explained") or {}
        self.tested = bool(told["tests"])  # the work has a test of its own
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
            base = os.path.normpath(
                os.path.join(suite.at, os.path.dirname(suite.script()))
            )
            base = "" if base == "." else base + "/"
        for name in names:
            if suite.kind == "labels":
                parts = name.split(".")
                paths = [
                    base + "/".join(parts[:end]) + ".py"
                    for end in range(len(parts), 0, -1)
                ]
            else:
                name = re.split(r"::| > ", name)[0]
                paths = [name, os.path.normpath(base + name)]
            files.update([path for path in paths if path in self.work.files][:1])
        return sorted(files)

    def sort_failures(self, suite, ran, report, configuration=(), room=0):
        """Say in the report which failures are new: neither those that the starting state has as
        well, nor those that a second run does not show. One without a name is None: the command
        failed as a whole, or its output does not say which test it was."""
        runner, known = self.runner, set()
        # with the other runners two tests can share a name
        if suite.kind not in ("node", "other"):
            known = {same(name) for name in report["old"] if name}
        failed = [name for name in ran.failed if same(name) not in known]
        if not ran.failed and (ran.code or ran.failures):
            failed = [None]
        if not failed:
            return
        files = [] if failed == [None] else self.files_of(suite, failed)
        single = suite.kind != "other" and bool(files)
        old_files = [path for path in files if path in self.work.old]
        room = max(runner.left(KEPT_SECONDS), room)
        if old_files or (not single and ran.seconds < room):
            before = runner.run(
                suite,
                suite.only(old_files) if single else suite.command,
                room,
                sorted(self.work.changed),
                say_so="The same tests on the starting state",
                whole=room > KEPT_SECONDS,
            )
            if failed == [None]:
                old = failed if before.code != 0 or before.failures else []
            else:
                there = {same(name) for name in before.failed}
                old = [name for name in failed if same(name) in there]
                more = ran.failures > before.failures > 0 and not known
                if more and len(old) == len(failed):
                    # one more than there, all of one name: two tests share it
                    old, failed = [], [None]
            report["old"] += [name for name in old if name not in report["old"]]
            failed = [name for name in failed if name not in old]
        if failed and (single or ran.seconds < runner.left(KEPT_SECONDS)):
            names = files if suite.kind == "node" or len(failed) > 200 else failed
            again = runner.run(
                suite,
                suite.only(names) if single else suite.command,
                runner.left(KEPT_SECONDS),
                (),
                configuration,
                "The new failures again",
            )
            if again.complete:
                still = {same(name) for name in again.failed}
                passes = [
                    n
                    for n in failed
                    if (again.code == 0 if n is None else same(n) not in still)
                ]
                report["flaky"] += passes
                failed = [name for name in failed if name not in passes]
            ran = again
        if failed:
            report["new"] += failed
            self.excerpt("The output of the new failures", ran.output)

    def beside(self, suite):
        """What is cheap: the tests near the change, the new ones on the starting state, and the
        earlier version of those that this Run changed. It comes first for every command.
        """
        work, runner = self.work, self.runner
        if (
            suite.kind == "pytest"
            and suite.declared != "owner"
            and not runner.has_pytest(suite)
        ):
            suite.without_pytest(work.files)
        report = dict(suite.view(), new=[], old=[], flaky=[])
        report["concerned"] = suite.concerned(work.mine)
        report["config"] = [path for path in work.config_changed() if suite.holds(path)]
        mine = [path for path in work.mine if suite.holds(path)]
        added = suite.tests(path for path in mine if path in work.files)
        others = [path for path in mine if not is_test(path) and not is_document(path)]
        near = added + [
            path for path in related(work, suite, others) if path not in added
        ]
        if near:
            ran = runner.run(
                suite,
                suite.only(near),
                runner.left(NEAR_SECONDS),
                say_so="Tests near the change",
            )
            report["near"] = ran.view()
            if ran.failed:
                self.sort_failures(suite, ran, report)
            if added and not report["new"]:
                report["added"] = self.on_the_start(suite, added, ran)
        replaced = suite.tests(path for path in mine if path in work.old)
        if replaced and not report["new"]:
            report["replaced"] = self.old_versions(suite, replaced)
        return report

    def waits(self, reports):
        """Whether the model has something to do first, so that the whole suites need not run."""
        shown = [
            report["added"]["fail_before"] for report in reports if report.get("added")
        ]
        untested = not self.tested or (
            shown and not any(fails is not False for fails in shown)
        )
        changed = any(report.get("replaced", {}).get("failed") for report in reports)
        return (
            any(report["new"] for report in reports)
            or (untested and not self.explained.get("no_new_test"))
            or (changed and not self.explained.get("changed_tests"))
        )

    def on_the_start(self, suite, added, now):
        """The new and changed tests on the starting code: one that shows the change fails there
        and passes ``now``."""
        back = sorted(path for path in self.work.changed if not is_test(path))
        room = self.runner.left(KEPT_SECONDS)
        if not back or now.seconds > room:
            return {"files": added, "fail_before": None}
        ran = self.runner.run(
            suite,
            suite.command if suite.kind == "other" else suite.only(added),
            room,
            back,
            say_so="The new tests on the starting state, where one must fail",
        )
        shows = {same(name) for name in ran.failed} - {
            same(name) for name in now.failed
        }
        # without a name of a test that failed its module cannot be loaded there
        broken = not ran.failed and bool(ran.code) and ran.code != 5
        return {"files": added, "fail_before": bool(shows) or broken}

    def old_versions(self, suite, files):
        """The tests that this Run changed or removed, as they were, on the new code, with the
        settings that it removed."""
        work = self.work
        settings = [path for path in work.config_changed() if path not in work.files]
        command, room = suite.only(files), self.runner.left(KEPT_SECONDS)
        ran = self.runner.run(
            suite,
            command,
            room,
            files + settings,
            say_so="The earlier version of the changed tests",
        )
        failed = ran.failed
        if failed:
            before = self.runner.run(suite, command, room, sorted(work.changed))
            there = {same(name) for name in before.failed}
            failed = [name for name in failed if same(name) not in there]
        if failed:
            self.excerpt("The earlier tests on the new code", ran.output, 3000)
        gone = [path for path in files if path not in work.files]
        return {"files": files, "gone": gone, "failed": failed, "ran": ran.view()}

    def whole(self, suite, report):
        """Every test that the project has, as the starting state runs them; with the settings of
        this Run only when its reply says why it changed them."""
        runner = self.runner
        configuration = () if self.explained.get("changed_tests") else report["config"]
        room = max(5.0, runner.suite_left)
        ran = runner.run(
            suite, suite.command, room, (), configuration, "All tests", whole=True
        )
        report["whole"] = ran.view()
        if not ran.tests and ran.code:
            # it does not start, or it breaks off: also at the start?
            self.excerpt("The end of the output", ran.output, 3000)
            room = min(max(runner.suite_left, 5.0), 2 * ran.seconds + 30)
            self.sort_failures(suite, ran, report, configuration, room)
            return
        if configuration and report.get("near") and ran.failed:
            # With the earlier configuration only the tests that nobody changed are judged: those
            # that this Run wrote for the new one have passed near the change.
            changed = set(suite.tests(self.work.mine))
            ran.failed = [
                n
                for n in ran.failed
                if not changed.intersection(self.files_of(suite, [n]))
            ]
            if not ran.failed:
                return
        runner.other_until = max(runner.other_until, time.monotonic() + KEPT_SECONDS)
        if ran.failed or ran.failures or ran.code:
            self.sort_failures(suite, ran, report, configuration)
        elif suite.kind == "other" and ran.complete:
            # its tests cannot be asked for by file
            tests = [path for path in self.work.tests() if suite.runs(path)]
            if tests:
                report["added"] = self.on_the_start(suite, tests, ran)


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
    gone = [path for path in mine if holds_tests(path) and path not in work.files]
    return {
        "touched": work.touched,
        "documents": bool(mine) and all(is_document(path) for path in mine),
        "changed": len(mine),
        "tests": run[:NAMES],
        # those that no command of the project runs show nothing
        "stray": [path for path in tests if path not in run][:NAMES],
        "gone": gone[:NAMES],
        "commands": [suite.shown() for suite in suites],
    }


def run_check(config):
    work = Work(config)
    if config["action"] == "state":
        return {"state": work.state()}
    suites = suites_of(config, work)
    told = facts(work, suites)
    if (
        config["action"] == "plan"
        or not told["touched"]
        or told["documents"]
        or not suites
    ):
        return told
    check, reports = Check(config, work, told), []
    for suite in suites:
        reports.append(check.beside(suite))
        if reports[-1]["new"]:
            break
    if config.get("whole", True) and not check.waits(reports):
        for suite, report in zip(suites, reports):
            if check.runner.suite_left < 5:
                report["left_out"] = True
                continue
            check.whole(suite, report)
            if report["new"]:
                break
    for report in reports:
        for name in ("new", "old", "flaky"):
            # a failure that its runner did not name counts too
            report[name + "_count"] = len(report[name])
            report[name] = [test for test in report[name] if test][:NAMES]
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
