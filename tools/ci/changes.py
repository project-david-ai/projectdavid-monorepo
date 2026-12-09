#!/usr/bin/env python3
"""Decide which packages a change touches, and so which CI jobs must run.

A package is *impacted* when one of its own files changed, or when a package it depends on
(directly or not) is impacted: a change in packages/orm also impacts common, services, sdk and
core. Changes to the CI tooling itself (`global_triggers` in tools/ci/packages.json) impact
everything. The dependency edges come from the registry, which tools/ci/check_registry.py keeps
equal to what each pyproject.toml really declares.

Examples
  python tools/ci/changes.py --base origin/dev
  python tools/ci/changes.py --base "$BEFORE" --head "$GITHUB_SHA" --github-output
  python tools/ci/changes.py --all --github-output          # run everything
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import registry as reg  # noqa: E402

ZERO_SHA = "0" * 40


def git_lines(*args: str) -> list[str]:
    out = subprocess.run(["git", *args], cwd=reg.ROOT, check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def changed_files(base: str, head: str) -> list[str] | None:
    """Files that differ between base and head, or None when the base is unknown."""
    if not base or base == ZERO_SHA:
        return None
    try:
        return git_lines("diff", "--name-only", "--no-renames", f"{base}", f"{head}")
    except subprocess.CalledProcessError:
        return None


def matches(path: str, pattern: str) -> bool:
    # fnmatch's `*` crosses `/`, which is what `tools/ci/**` and `dir/**` need.
    return fnmatch.fnmatch(path, pattern.replace("**", "*"))


def impacted(registry: dict, files: list[str] | None) -> dict:
    packages = registry["packages"]
    if files is None:
        return {"all": True, "reason": "no usable base to compare with", "direct": sorted(packages), "impacted": sorted(packages)}
    triggers = registry.get("global_triggers", [])
    forced = sorted({f for f in files for t in triggers if matches(f, t)})
    direct = {
        key for key, pkg in packages.items()
        if any(f == pkg["path"] or f.startswith(pkg["path"].rstrip("/") + "/") for f in files)
    }
    if forced:
        return {"all": True, "reason": f"CI tooling changed ({forced[0]})", "direct": sorted(direct), "impacted": sorted(packages)}
    return {"all": False, "reason": "", "direct": sorted(direct), "impacted": sorted(reg.dependents(registry, direct))}


def build_outputs(registry: dict, result: dict) -> dict[str, str]:
    packages = registry["packages"]
    ordered = [k for k in reg.topological(registry, sorted(packages)) if k in result["impacted"]]
    libraries = [k for k in ordered if packages[k]["kind"] == "library"]
    outputs = {
        "any": "true" if ordered else "false",
        "all": "true" if result["all"] else "false",
        "packages": json.dumps(ordered),
        "libraries": json.dumps(libraries),
        "has_libraries": "true" if libraries else "false",
        "changed": json.dumps(result["direct"]),
        # Matrices for the workflow: one lint job per library, one test job per library and Python.
        "lint_matrix": json.dumps({"include": [
            {"package": k, "python": packages[k]["lint_python"]} for k in libraries]}),
        "test_matrix": json.dumps({"include": [
            {"package": k, "python": py} for k in libraries for py in packages[k]["python"]]}),
    }
    for key in packages:
        outputs[f"pkg_{key}"] = "true" if key in ordered else "false"
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--all", action="store_true", help="treat every package as impacted")
    parser.add_argument("--files", nargs="*", help="use this file list instead of git (for testing)")
    parser.add_argument("--github-output", action="store_true", help="append outputs to $GITHUB_OUTPUT")
    args = parser.parse_args()

    registry = reg.load_registry()
    if args.all:
        files = None
    elif args.files is not None:
        files = args.files
    else:
        files = changed_files(args.base, args.head)
    result = impacted(registry, files)
    if args.all:
        result["reason"] = "forced with --all"
    outputs = build_outputs(registry, result)

    print(f"impacted packages: {json.loads(outputs['packages'])}")
    print(f"changed directly : {result['direct']}")
    if result["reason"]:
        print(f"run everything   : {result['reason']}")
    if args.github_output:
        target = os.environ.get("GITHUB_OUTPUT")
        if not target:
            sys.exit("GITHUB_OUTPUT is not set")
        with open(target, "a", encoding="utf-8") as handle:
            for key, value in outputs.items():
                handle.write(f"{key}={value}\n")
    else:
        print(json.dumps(outputs, indent=2))


if __name__ == "__main__":
    main()
