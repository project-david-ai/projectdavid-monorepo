#!/usr/bin/env python3
"""Which of core's Docker images does a change affect?

Port of the legacy core CI (dorny/paths-filter + scripts/ci_component_filter.py) so that the same
changes rebuild the same images after the move to apps/core. Rules live in
tools/ci/core_components.json.

  python tools/ci/core_components.py --base origin/dev --head HEAD [--github-output]
  python tools/ci/core_components.py --all

A change under `shared` rebuilds every image. A change to a pyproject.toml only counts when
something other than `project.version` changed (a release bump is not a rebuild).

`siblings` are the packages of this repository that an image contains. Such an image is affected
when the code of one of them changes, and when one of them is released: a published image contains
the versions of its own release (tools/release/siblings.py), and one that contains none of a
release's packages is not rebuilt for it.

`carries` are files of this repository that an image brings along for a deployment. A release writes
its versions into them, which changes nothing that the deployment takes.
"""
from __future__ import annotations

import argparse
import copy
import fnmatch
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "tools" / "ci" / "core_components.json"
REGISTRY = "tools/ci/packages.json"
MANIFEST = ".release-please-manifest.json"
ZERO_SHA = "0" * 40
#: What a release writes into a carried file: the package's version and those of Core's images.
VERSION = re.compile(rb'(?m)(?<=^__version__ = ").*?(?=")|(?<=image: thanosprime/projectdavid-core-)([a-z-]+:).*$')


def load_rules() -> dict:
    return json.loads(RULES.read_text(encoding="utf-8"))


def _glob(path: str, pattern: str) -> bool:
    return fnmatch.fnmatch(path, pattern.replace("**", "*"))


def matches(path: str, patterns: list[str]) -> bool:
    """'some-with-excludes': at least one positive pattern matches and no negated one does."""
    positives = [p for p in patterns if not p.startswith("!")]
    negatives = [p[1:] for p in patterns if p.startswith("!")]
    return any(_glob(path, p) for p in positives) and not any(_glob(path, n) for n in negatives)


def meaningful_toml_change(before: bytes | None, after: bytes | None) -> bool:
    """False when the only semantic difference is project.version (unreadable TOML counts as a change)."""
    if before is None or after is None:
        return True
    try:
        old = tomllib.loads(before.decode("utf-8-sig"))
        new = tomllib.loads(after.decode("utf-8-sig"))
    except (UnicodeError, tomllib.TOMLDecodeError):
        return True
    old, new = copy.deepcopy(old), copy.deepcopy(new)
    for data in (old, new):
        if isinstance(data.get("project"), dict):
            data["project"].pop("version", None)
    return old != new


def meaningful_change(before: bytes | None, after: bytes | None) -> bool:
    """False when a carried file differs in the versions of a release alone."""
    if before is None or after is None:
        return True
    return VERSION.sub(rb"\1", before) != VERSION.sub(rb"\1", after)


def git_file(revision: str, filename: str) -> bytes | None:
    result = subprocess.run(["git", "show", f"{revision}:{filename}"], cwd=ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, check=False)
    return result.stdout if result.returncode == 0 else None


def git_json(revision: str, filename: str) -> dict:
    raw = git_file(revision, filename)
    return json.loads(raw) if raw else {}


def changed_siblings(rules: dict, files: list[str], base: str, head: str) -> set[str]:
    """The packages of this repository whose code, needs or version differ between two commits."""
    packages = json.loads((ROOT / REGISTRY).read_text(encoding="utf-8"))["packages"]
    named = {key for spec in rules["components"].values() for key in spec.get("siblings", [])}
    before, after = (git_json(base, MANIFEST), git_json(head, MANIFEST)) if base else ({}, {})
    found = set()
    for key in named:
        path = packages[key]["path"]
        project = f"{path}/pyproject.toml"
        if any(file.startswith(f"{path}/src/") for file in files):
            found.add(key)
        elif before.get(path) != after.get(path):
            found.add(key)
        elif project in files:
            if not base or meaningful_toml_change(git_file(base, project), git_file(head, project)):
                found.add(key)
    return found


def affected(rules: dict, files: list[str] | None, base: str = "", head: str = "HEAD") -> dict[str, bool]:
    names = list(rules["components"])
    if files is None:
        return {name: True for name in names}
    root = rules["root"].rstrip("/") + "/"
    local = [f[len(root):] for f in files if f.startswith(root)]
    flags = {name: any(matches(f, rules["components"][name]["paths"]) for f in local) for name in names}
    for name, spec in rules["components"].items():
        if any(matches(f, spec.get("repo_paths", [])) for f in files):
            flags[name] = True
        carried = set(spec.get("carries", [])) & set(files)
        if any(not base or meaningful_change(git_file(base, f), git_file(head, f)) for f in carried):
            flags[name] = True
    moved = changed_siblings(rules, files, base, head)
    for name, spec in rules["components"].items():
        flags[name] = flags[name] or bool(moved & set(spec.get("siblings", [])))
    # A pyproject.toml counts only when more than its version changed.
    for name, filename in rules.get("version_files", {}).items():
        full = root + filename
        if full in files and not flags[name] and base:
            flags[name] = meaningful_toml_change(git_file(base, full), git_file(head, full))
    if any(matches(f, rules["shared"]["paths"]) for f in local):
        flags = {name: True for name in names}
    return flags


def changed_files(base: str, head: str) -> list[str] | None:
    if not base or base == ZERO_SHA:
        return None
    result = subprocess.run(["git", "diff", "--name-only", "--no-renames", base, head], cwd=ROOT,
                            capture_output=True, text=True, check=False)
    return result.stdout.split() if result.returncode == 0 else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--files", nargs="*", help="explicit changed files (for testing)")
    parser.add_argument("--github-output", action="store_true")
    args = parser.parse_args()

    rules = load_rules()
    files = None if args.all else (args.files if args.files is not None else changed_files(args.base, args.head))
    flags = affected(rules, files, args.base, args.head)
    selected = [name for name, on in flags.items() if on]
    matrix = {"include": [{"component": n, "dockerfile": rules["components"][n]["dockerfile"],
                           "repositories": rules["components"][n]["repositories"]} for n in selected]}
    # Image repositories of the components that did not change: a release re-tags those from :latest.
    unchanged = [repo for name, spec in rules["components"].items() if not flags[name] for repo in spec["repositories"]]
    outputs = {"components": json.dumps(selected), "matrix": json.dumps(matrix),
               "any": "true" if selected else "false", "unchanged_repositories": json.dumps(unchanged)}
    outputs.update({name: "true" if on else "false" for name, on in flags.items()})
    print("core images affected:", selected or "none")
    if args.github_output:
        target = os.environ.get("GITHUB_OUTPUT") or sys.exit("GITHUB_OUTPUT is not set")
        with open(target, "a", encoding="utf-8") as handle:
            handle.writelines(f"{k}={v}\n" for k, v in outputs.items())
    else:
        print(json.dumps(outputs, indent=2))


if __name__ == "__main__":
    main()
