"""What a coding Run changed, for the end of the Run (spec 016, contracts/work-check.md).

Like ``helper.py``, which starts it, this program runs INSIDE the session's gVisor sandbox, and
the sandbox service never imports it into its own process. It reads one JSON object on standard
input and answers in JSON lines with one ``result``. What it says is data: the platform decides by
these facts and never by the model's words (INV-COD-41). It runs nothing of the project.

- ``state``: which files differ from the state that the thread began with, by digests, and what
  they hold.
- ``plan``: what this Run changed, which new files a download of the work would leave out, and,
  for the one reading of the change (INV-COD-55), the change itself.

Only the standard library, and nothing newer than Python 3.8.
"""

import base64
import difflib
import functools
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess  # nosec B404 - runs the guest's own git with fixed arguments
import sys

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

#: Files that say how the tests of a language run.
SETTINGS = {
    "python": r"\.?pytest\.(?:ini|toml)|conftest\.py|tox\.ini|setup\.cfg|pyproject\.toml|runtests\.py",
    "node": r"package\.json|(?:jest|vitest|karma|playwright)\.(?:conf(?:ig)?|setup)\.\w+"
    r"|setupTests\.\w+|vite\.config\.\w+|\.mocharc(?:\.\w+)?",
    "php": r"phpunit\.xml(?:\.dist)?",
    "ruby": r"\.rspec",
}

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

NAMES = 50

STATE = 5000

KEPT = 2 << 20  # of the changed files' content, for the reading of a later Run

LARGE = 32 << 20

#: How much of a change is sent for its one reading, how much of one file, and how large a file is
#: still compared.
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


def say(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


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


def read(root, path, limit=1 << 20):
    try:
        with open(os.path.join(root, path), "rb") as handle:
            return handle.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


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
        #: New files of code, and of how tests run, that a ``.gitignore`` leaves out: they stay in the
        #: session, and neither a download nor a push of the work holds them.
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
        #: The work that is open: the difference to the state that the first open Run of the thread
        #: found, or else that this Run found. ``own``: this Run changed something.
        before, found = config.get("before") or {}, config.get("found") or {}
        now = {key(path): held for path, held in self.changed.items()}
        self.touched, self.own = now != before, now != found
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
    """The changes of ``paths`` as a diff for the one reading: the product's code first,
    then tests, then documents, within the bounds; what does not fit is said.
    """
    parts, left, room = [], [], DIFF
    order = sorted(
        paths,
        key=lambda p: (
            bool(GENERATED.search(p)),
            holds_tests(p),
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
    """For the one reading of the change: the new files, those among them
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
    """A file that is written in a language whose tests the platform knows by name."""
    return any(re.search(end, path) for end in WRITTEN_IN.values())


def is_document(path):
    written = WRITTEN.search(path) and not READ_BY_TOOLS.search(path)
    # what tests compare with or stand on is no document, wherever it is kept
    held = KEPT_FOR_TESTS.search(path) or IN_TESTS.search(path)
    return bool(NAMED.search(path) or written) and not (
        held and not SPECIFIED.search(path)
    )


# -- the actions ----------------------------------------------------------------------------------


def facts(work):
    """What the Run changed, as far as the platform needs it to end the Run."""
    mine = work.mine
    return {
        "touched": work.touched,
        "own": work.own,
        "documents": bool(mine) and all(is_document(path) for path in mine),
        "changed": len(mine),
        # what a download of the work would leave out
        "ignored": work.ignored[:NAMES],
    }


def run_check(config):
    work = Work(config)
    if config["action"] == "state":
        state = work.state()
        return {"state": state, "held": work.contents() if state else {}}
    told = facts(work)
    if told["touched"] and told["own"] and not told["documents"]:
        told.update(reading(config, work))
    return told


def main():
    config = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    scratch = config["scratch"]
    shutil.rmtree(scratch, ignore_errors=True)
    os.makedirs(scratch, mode=0o700)
    try:
        say({"type": "result", "outcome": "ok", "check": run_check(config)})
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ in ("__main__", "pd_coding_check"):
    main()
