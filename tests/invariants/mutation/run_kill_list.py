#!/usr/bin/env python3
"""Run the required mutation kill list of the domain invariant suite.

Each mutant in ``kill_list.yaml`` (and in ``kill_list_*.yaml``, the rest of the same list) is a
small, deliberate fault in production code that breaks one catalogued invariant
(``invariants.yaml``). The runner copies the production source trees
into a temporary code root, applies one mutant there, and runs the tests the kill list maps to
that mutant with ``INVARIANTS_CODE_ROOT`` pointing at the copy. The checkout is never written.

A mutant is *killed* when its tests fail (pytest exit code 1) and *survives* when they pass
(exit code 0). Any other outcome (a collection error, no tests, a timeout, a fragment that no
longer matches the code) is an *error*. The list is required: the run succeeds only when every
selected mutant is killed.

Before any mutant runs, the mapped tests must pass against an unmutated copy (the pre-flight),
so a kill can only come from the mutation. The pre-flight runs them once, in parts of whole test
modules spread over the jobs' copies, each part with a limit of its own.

The mutants of ``kill_list_mysql.yaml`` are caught only on a MySQL server (``../mysql_server.py``).
``--mysql`` runs them, against the one that ``INVARIANTS_MYSQL_URL`` names, and nothing else; a run
of the others says how many it left out.

Examples
  python mutation/run_kill_list.py                    # every mutant, one job per CPU (max 4)
  python mutation/run_kill_list.py --check            # validate the list, run nothing
  python mutation/run_kill_list.py M-IAM-01 M-RUN-03  # selected mutants
  python mutation/run_kill_list.py --context runs     # the mutants of one bounded context
  python mutation/run_kill_list.py --jobs 2 --json /tmp/kill-report.json
  python mutation/run_kill_list.py --part 2/5         # the second of five parts of the list
  python mutation/run_kill_list.py --mysql            # those that need the MySQL server
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

MUTATION_DIR = Path(__file__).resolve().parent
SUITE_DIR = MUTATION_DIR.parent
REPO_ROOT = SUITE_DIR.parents[1]
KILL_LIST = MUTATION_DIR / "kill_list.yaml"
CATALOGUE = SUITE_DIR / "invariants.yaml"

# The production trees the suite imports (see SOURCE_DIRS in ../conftest.py), copied as-is.
CODE_TREES = (
    "apps/core/src",
    # the data steps of an upgrade (INV-RUN-14), with what they use (INV-ARC-11)
    "apps/core/migrations",
    "packages/orm/src",
    "packages/common/src",
    "packages/services/src",
    "packages/sdk/src",
    "packages/platform/projectdavid_platform",
    # process configuration that the suite reads statically (supervisord, the image's path)
    "apps/core/docker/api",
    # what the training image ships: it holds only src/api/training (INV-ARC-03)
    "apps/core/docker/training",
    # what the inference image installs and starts: no login of its own (INV-ARC-06)
    "apps/core/docker/inference",
    "apps/core/docker/ingestion",
    # its own copy of the collector's configuration (INV-ARC-20)
    "apps/core/docker/otel",
    # what the sandbox image installs and runs: gVisor by default (INV-SBX-09)
    "apps/core/docker/sandbox",
    # how every image gets this repository's packages (INV-ARC-16)
    "apps/core/docker/siblings",
    # SearxNG's settings beside Core's compose files: its only way out (INV-GWY-06)
    "apps/core/docker/searxng",
    # the broker, the preflight, the firewall rules and the IAM policies (spec 019)
    "apps/core/deploy/workload-identity",
    # the configuration beside the platform's compose file, which the suite reads with it
    "packages/platform/docker",
    # the files that earlier releases shipped and an upgrade replaces (INV-ARC-18)
    "packages/platform/tests/fixtures",
)
# Single files that the suite reads: what each library declares, and what CI runs to prove it.
CODE_FILES = (
    ".github/workflows/_core.yml",
    ".github/workflows/ci.yml",
    ".github/workflows/deploy-core.yml",
    ".github/workflows/release.yml",
    ".github/workflows/sandbox-isolation.yml",
    # the examples of the settings, which name each limit of a container (INV-ARC-20)
    "apps/core/.env.example",
    "apps/core/env.example",
    # an image names its migration head from this file and the migrations alone (INV-ARC-11)
    "apps/core/alembic.ini",
    "apps/core/api_reqs_hashed.txt",
    "apps/core/api_unhashed_reqs.txt",
    "apps/core/pyproject.toml",
    "apps/core/training_reqs_hashed.txt",
    "tools/ci/core_components.json",
    "tools/ci/deps.py",
    "tools/ci/floors.py",
    "tools/ci/packages.json",
    "tools/ci/registry.py",
    # what a deployment leaves on its host: how long its logs last (INV-ARC-15)
    "tools/deploy/core-production.py",
    "packages/common/pyproject.toml",
    "packages/orm/pyproject.toml",
    # the other copy of the platform stack: its ingestion worker reads the uploads (INV-KNW-18)
    "packages/platform/docker-compose.yml",
    "packages/platform/pyproject.toml",
    "packages/sdk/pyproject.toml",
    "packages/sdk/requirements.txt",
    "packages/services/pyproject.toml",
)
# The pre-flight also proves that the copy, not the checkout, is what the suite imports.
PREFLIGHT_TESTS = (
    "test_harness.py::test_production_code_is_imported_from_the_code_root",
)
#: What names the MySQL server, and the modules whose tests need it (their marker is ``mysql``).
MYSQL_URL = "INVARIANTS_MYSQL_URL"
MYSQL_MODULES = "test_mysql_"
TIMEOUT_SECONDS = 300
# One part of the pre-flight holds the tests of many mutants (all of them with one job), so it
# gets a longer limit than one mutant's run; it is still a limit, so a hang fails the run.
PREFLIGHT_TIMEOUT_SECONDS = 1800


class KillListError(ValueError):
    """The kill list is malformed or no longer matches the production code."""


@dataclass
class Result:
    id: str
    invariant: str
    outcome: str  # killed | survived | error
    seconds: float = 0.0
    detail: str = ""
    failing: list[str] = field(default_factory=list)

    def describe(self) -> str:
        text = f"{self.id} ({self.invariant}): {self.outcome} in {self.seconds:.1f}s"
        if self.failing:
            text += "; failed: " + ", ".join(self.failing)
        if self.detail and self.outcome != "killed":
            text += "\n" + self.detail
        return text


def kill_list_files() -> list[Path]:
    """``kill_list.yaml``, then ``kill_list_*.yaml`` in name order: one list in several files,
    each under the 500 KB that the repository's pre-commit check allows."""
    return [KILL_LIST, *sorted(MUTATION_DIR.glob("kill_list_*.yaml"))]


def load(paths: list[Path] | None = None) -> list[dict]:
    mutants: list[dict] = []
    for path in kill_list_files() if paths is None else paths:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        part = data.get("mutants") if isinstance(data, dict) else None
        if not isinstance(part, list) or not part:
            raise KillListError(f"{path} has no `mutants` list")
        mutants.extend(part)
    seen: set[str] = set()
    for mutant in mutants:
        missing = {"id", "invariant", "file", "edits", "tests", "rationale"} - set(
            mutant
        )
        if missing:
            raise KillListError(f"{mutant.get('id', mutant)} lacks {sorted(missing)}")
        if mutant["id"] in seen:
            raise KillListError(f"duplicate mutant id {mutant['id']}")
        seen.add(mutant["id"])
        if not mutant["edits"] or not mutant["tests"]:
            raise KillListError(f"{mutant['id']} needs at least one edit and one test")
        for edit in mutant["edits"]:
            if (
                not edit.get("find")
                or "replace" not in edit
                or edit["find"] == edit["replace"]
            ):
                raise KillListError(f"{mutant['id']} has an edit without a real change")
    return mutants


def needs_mysql(mutant: dict) -> bool:
    """Whether a mutant is caught on the MySQL server. Its tests need the server or none does."""
    need = {node.startswith(MYSQL_MODULES) for node in mutant["tests"]}
    if len(need) > 1:
        raise KillListError(
            f"{mutant['id']}: some of its tests need MySQL and some do not"
        )
    return need.pop()


def edits_by_file(mutant: dict) -> dict[str, list[dict]]:
    """A mutant's edits grouped by file; an edit may name its own ``file`` (layered guards)."""
    grouped: dict[str, list[dict]] = {}
    for edit in mutant["edits"]:
        grouped.setdefault(edit.get("file", mutant["file"]), []).append(edit)
    return grouped


def mutate(source: str, edits: list[dict], mutant_id: str, path: str) -> str:
    """Apply edits to one file; each fragment must occur exactly its declared number of times."""
    for edit in edits:
        expected = int(edit.get("count", 1))
        found = source.count(edit["find"])
        if found != expected:
            raise KillListError(
                f"{mutant_id}: {edit['find']!r} occurs {found} times in {path}, "
                f"expected {expected}"
            )
        source = source.replace(edit["find"], edit["replace"])
    return source


def check(mutants: list[dict], root: Path = REPO_ROOT) -> None:
    """Validate every mutant against the code under ``root`` without running anything."""
    for mutant in mutants:
        for path, edits in edits_by_file(mutant).items():
            target = root / path
            if not target.is_file():
                raise KillListError(f"{mutant['id']}: {path} does not exist")
            if path not in CODE_FILES and not any(
                path.startswith(tree + "/") for tree in CODE_TREES
            ):
                raise KillListError(
                    f"{mutant['id']}: {path} is outside the copied trees"
                )
            mutated = mutate(
                target.read_text(encoding="utf-8"), edits, mutant["id"], path
            )
            # A mutant must be valid Python (bytes, so a UTF-8 BOM is handled like the interpreter).
            if path.endswith(".py"):
                compile(mutated.encode("utf-8"), str(target), "exec")
        for node in mutant["tests"]:
            module = node.split("::", 1)[0]
            if not (SUITE_DIR / module).is_file() or "::" not in node:
                raise KillListError(f"{mutant['id']}: test {node} does not exist")
        needs_mysql(mutant)


def _copy_code(destination: Path) -> None:
    for name in CODE_FILES:
        (destination / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / name, destination / name)
    for tree in CODE_TREES:
        shutil.copytree(
            REPO_ROOT / tree,
            destination / tree,
            # A plain copy (fresh mtimes) without caches, so no stale bytecode can shadow
            # a mutated source file, and without what the build of an image left.
            copy_function=shutil.copy,
            ignore=shutil.ignore_patterns(
                "__pycache__", "*.pyc", "*.so", ".pytest_cache", "locked"
            ),
        )


def _pytest(
    root: Path, nodes: list[str], timeout: int = TIMEOUT_SECONDS
) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["INVARIANTS_CODE_ROOT"] = str(root)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-x",
            "-q",
            "--tb=line",
            "--no-header",
            *nodes,
        ],
        cwd=SUITE_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def preflight_parts(nodes: list[str], parts: int) -> list[list[str]]:
    """The mapped tests in at most ``parts`` parts of whole modules, each module in one part
    (the largest first, into the part with the fewest tests), each part with the pre-flight
    tests."""
    by_module: dict[str, list[str]] = {}
    for node in nodes:
        by_module.setdefault(node.split("::", 1)[0], []).append(node)
    groups: list[list[str]] = [[] for _ in range(max(1, min(parts, len(by_module))))]
    for module in sorted(by_module, key=lambda name: (-len(by_module[name]), name)):
        min(groups, key=len).extend(by_module[module])
    return [sorted(set(group) | set(PREFLIGHT_TESTS)) for group in groups]


def _preflight(roots: list[Path], nodes: list[str]) -> None:
    """Run the mapped tests on the unmutated copies, one part per copy, at the same time."""
    parts = preflight_parts(nodes, len(roots))

    def run_part(index: int) -> subprocess.CompletedProcess:
        return _pytest(roots[index], parts[index], timeout=PREFLIGHT_TIMEOUT_SECONDS)

    with ThreadPoolExecutor(max_workers=len(parts)) as pool:
        futures = [pool.submit(run_part, index) for index in range(len(parts))]
    for future in futures:
        try:
            completed = future.result()
        except subprocess.TimeoutExpired as exc:
            raise KillListError(
                f"pre-flight timed out after {PREFLIGHT_TIMEOUT_SECONDS}s"
            ) from exc
        if completed.returncode != 0:
            tail = "\n".join(
                (completed.stdout + completed.stderr).strip().splitlines()[-25:]
            )
            raise KillListError(
                "pre-flight failed: the mapped tests must pass on unmutated code\n"
                + tail
            )


def _failing(output: str) -> list[str]:
    return sorted(
        {
            line.split(" ", 2)[1]
            for line in output.splitlines()
            if line.startswith("FAILED ") and len(line.split(" ")) > 1
        }
    )


def _run_one(mutant: dict, root: Path) -> Result:
    originals = {
        path: (root / path).read_text(encoding="utf-8")
        for path in edits_by_file(mutant)
    }
    started = time.monotonic()
    try:
        for path, edits in edits_by_file(mutant).items():
            mutated = mutate(originals[path], edits, mutant["id"], path)
            (root / path).write_text(mutated, encoding="utf-8")
        completed = _pytest(root, list(mutant["tests"]))
    except subprocess.TimeoutExpired:
        return Result(
            mutant["id"],
            mutant["invariant"],
            "error",
            time.monotonic() - started,
            f"timed out after {TIMEOUT_SECONDS}s",
        )
    except KillListError as exc:
        return Result(mutant["id"], mutant["invariant"], "error", 0.0, str(exc))
    finally:
        for path, text in originals.items():
            (root / path).write_text(text, encoding="utf-8")
    seconds = time.monotonic() - started
    output = (completed.stdout + completed.stderr).strip()
    tail = "\n".join(output.splitlines()[-15:])
    if completed.returncode == 1:
        return Result(
            mutant["id"], mutant["invariant"], "killed", seconds, tail, _failing(output)
        )
    if completed.returncode == 0:
        return Result(
            mutant["id"],
            mutant["invariant"],
            "survived",
            seconds,
            "every mapped test passed against the mutant\n" + tail,
        )
    return Result(
        mutant["id"],
        mutant["invariant"],
        "error",
        seconds,
        f"pytest exited with {completed.returncode}\n{tail}",
    )


def _digest(paths: set[str]) -> dict[str, str]:
    return {
        p: hashlib.sha256((REPO_ROOT / p).read_bytes()).hexdigest()
        for p in sorted(paths)
    }


def context_mutants(context: str, mutants: list[dict]) -> list[str]:
    """The ids of the mutants that break an invariant owned by ``context``."""
    catalogue = yaml.safe_load(CATALOGUE.read_text(encoding="utf-8"))
    if context not in catalogue["contexts"]:
        raise KillListError(
            f"unknown context {context!r}; one of {sorted(catalogue['contexts'])}"
        )
    owned = {inv["id"] for inv in catalogue["invariants"] if inv["context"] == context}
    return [m["id"] for m in mutants if m["invariant"] in owned]


def part_of(ids: list[str], which: str) -> list[str]:
    """The K-th of N parts of a list, ``which`` being ``K/N``. A part is every N-th mutant, because
    neighbours take about as long as each other; the N parts together are the whole list."""
    numbers = re.fullmatch(r"([1-9][0-9]*)/([1-9][0-9]*)", which)
    if not numbers or int(numbers[1]) > int(numbers[2]):
        raise KillListError(f"--part {which!r} is not K/N with K from 1 to N")
    part = ids[int(numbers[1]) - 1 :: int(numbers[2])]
    if not part:
        # An empty selection means every mutant to `run`.
        raise KillListError(f"--part {which} has no mutant: the list has {len(ids)}")
    return part


def run(
    selected: list[str] | None = None, jobs: int | None = None, echo=None
) -> dict[str, Result]:
    """Run the selected mutants (by default all that need no MySQL server) and return their
    results by id."""
    mutants = load()
    if selected:
        unknown = set(selected) - {m["id"] for m in mutants}
        if unknown:
            raise KillListError(f"unknown mutants: {sorted(unknown)}")
        mutants = [m for m in mutants if m["id"] in set(selected)]
    else:
        mutants = [m for m in mutants if not needs_mysql(m)]
    if not os.environ.get(MYSQL_URL) and any(map(needs_mysql, mutants)):
        raise KillListError(
            f"{MYSQL_URL} names no server, and these mutants need one: "
            + ", ".join(m["id"] for m in mutants if needs_mysql(m))
        )
    check(mutants)
    jobs = max(1, min(jobs or min(os.cpu_count() or 1, 4), len(mutants)))
    before = _digest({path for m in mutants for path in edits_by_file(m)})

    with tempfile.TemporaryDirectory(prefix="invariant-mutants-") as scratch:
        roots: queue.Queue[Path] = queue.Queue()
        copies = []
        for index in range(jobs):
            root = Path(scratch) / f"root{index}"
            _copy_code(root)
            roots.put(root)
            copies.append(root)

        _preflight(copies, sorted({node for m in mutants for node in m["tests"]}))

        def work(mutant: dict) -> Result:
            root = roots.get()
            try:
                result = _run_one(mutant, root)
            finally:
                roots.put(root)
            if echo:
                echo(result)
            return result

        with ThreadPoolExecutor(max_workers=jobs) as pool:
            results = list(pool.map(work, mutants))

    if _digest(set(before)) != before:
        raise KillListError("a production file in the checkout changed during the run")
    return {result.id: result for result in results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("mutants", nargs="*", help="mutant ids (default: all)")
    parser.add_argument(
        "--context",
        action="append",
        default=[],
        help="add the mutants of this bounded context (invariants.yaml); repeatable",
    )
    parser.add_argument(
        "--mysql",
        action="store_true",
        help=f"run the mutants that need the MySQL server of {MYSQL_URL}, not the others",
    )
    parser.add_argument(
        "--part",
        metavar="K/N",
        help="run only the K-th of N parts of the selected mutants (CI: one job for each)",
    )
    parser.add_argument(
        "--check", action="store_true", help="validate the list and exit"
    )
    parser.add_argument(
        "--jobs", type=int, help="parallel code roots (default: CPUs, max 4)"
    )
    parser.add_argument("--json", type=Path, help="write the results to this file")
    args = parser.parse_args(argv)

    try:
        if args.check:
            mutants = load()
            check(mutants)
            print(f"kill list OK: {len(mutants)} mutants match the code")
            return 0
        mutants = load()
        half = [m for m in mutants if needs_mysql(m) == args.mysql]
        selected = list(args.mutants)
        for context in args.context:
            ids = context_mutants(context, half)
            if not ids:
                print(f"context {context} has no required mutants")
            selected += [i for i in ids if i not in selected]
        if args.context and not selected:
            return 0
        if not selected:
            selected = [m["id"] for m in half]
            if not args.mysql and len(half) < len(mutants):
                left = len(mutants) - len(half)
                print(f"left out: {left} mutants that need a MySQL server (--mysql)")
        if args.part:
            selected = part_of(selected, args.part)
        started = time.monotonic()
        results = run(
            selected,
            args.jobs,
            echo=lambda r: print(r.describe(), flush=True),
        )
    except KillListError as exc:
        print(f"kill list error: {exc}", file=sys.stderr)
        return 2

    counts = {
        k: sum(r.outcome == k for r in results.values())
        for k in ("killed", "survived", "error")
    }
    print(
        f"\n{counts['killed']} killed, {counts['survived']} survived, {counts['error']} errors "
        f"of {len(results)} mutants in {time.monotonic() - started:.0f}s"
    )
    if args.json:
        args.json.write_text(
            json.dumps([asdict(r) for r in results.values()], indent=2) + "\n"
        )
    return 0 if counts["killed"] == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
