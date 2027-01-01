#!/usr/bin/env python3
"""Read-only release plan for a single approved main transition.

The manifest is prepared before promotion. Only version increases in the
approved commit may become new release tags. Existing tags are accepted on
retry only when they already resolve to that same commit.

A package that Core's images contain is released only together with Core: the
images would otherwise keep its older version, and nobody would learn it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ".release-please-manifest.json"
CONFIG = "release-please-config.json"
REGISTRY = "tools/ci/packages.json"
RULES = "tools/ci/core_components.json"
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()


def version_tuple(value: str) -> tuple[int, ...]:
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError(f"not a stable semantic version: {value!r}")
    return tuple(map(int, value.split(".")))


def manifest_delta(before: dict, after: dict) -> dict[str, str]:
    if before.keys() != after.keys():
        raise ValueError("manifest package paths changed; separate registry migration required")
    result = {}
    for path, new in sorted(after.items()):
        previous = version_tuple(before[path])
        current = version_tuple(new)
        if current < previous:
            raise ValueError(f"{path}: version regression {before[path]} -> {new}")
        if current > previous:
            result[path] = new
    return result


def read_at(root: Path, commit: str, path: str) -> str:
    return git(root, "show", f"{commit}:{path}")


def plan(root: Path, before: str, head: str) -> dict:
    base = git(root, "rev-parse", "--verify", f"{before}^{{commit}}")
    commit = git(root, "rev-parse", "--verify", f"{head}^{{commit}}")
    if git(root, "rev-parse", "--verify", f"{commit}^1") != base:
        raise ValueError("approved transition must start at the first parent of its head")
    old = json.loads(read_at(root, base, MANIFEST))
    new = json.loads(read_at(root, commit, MANIFEST))
    config = json.loads(read_at(root, commit, CONFIG))["packages"]
    registry = json.loads(read_at(root, commit, REGISTRY))["packages"]
    images = json.loads(read_at(root, commit, RULES))["components"].values()
    contained = {key for image in images for key in image.get("siblings", [])}
    paths = {entry["path"]: key for key, entry in registry.items()}
    if len(paths) != len(registry) or set(paths) != set(new) or set(config) != set(new):
        raise ValueError("registry, manifest and release config disagree")
    changes = manifest_delta(old, new)
    releases = []
    for path, key in sorted(paths.items()):
        if not re.fullmatch(r"[a-z][a-z0-9-]*", key) or config[path]["component"] != key:
            raise ValueError(f"invalid release component for {path}")
        kind = registry[key]["kind"]
        if kind not in {"app", "library"}:
            raise ValueError(f"unknown package kind for {key}: {kind}")
        project = tomllib.loads(read_at(root, commit, f"{path}/pyproject.toml"))["project"]
        if project["version"] != new[path]:
            raise ValueError(f"{path}: project version does not match manifest")
        for extra in config[path].get("extra-files", []):
            if extra.get("type") != "toml" or extra.get("jsonpath") != "$.project.version":
                raise ValueError(f"unsupported extra version file for {path}")
            extra_version = tomllib.loads(read_at(root, commit, f"{path}/{extra['path']}"))["project"]["version"]
            if extra_version != new[path]:
                raise ValueError(f"{path}/{extra['path']}: version does not match manifest")
        if path not in changes:
            continue
        tag = f"{key}-v{changes[path]}"
        ref = f"refs/tags/{tag}"
        existing = git(root, "tag", "--list", tag)
        if existing and git(root, "rev-parse", "--verify", f"{ref}^{{commit}}") != commit:
            raise ValueError(f"release tag {tag} already belongs to another commit")
        releases.append({"package": key, "kind": kind, "version": changes[path], "tag": tag,
                         "contained": key in contained})
    alone = [r["package"] for r in releases if r["contained"]]
    if alone and not any(r["package"] == "core" for r in releases):
        raise ValueError(f"Core's images contain {', '.join(alone)}: release Core as well")
    return {"base": base, "commit": commit, "releases": releases}


def outputs(result: dict) -> dict[str, str]:
    """`libraries` are published before Core's images, which contain them, and `platform`, which
    starts those images, after them."""
    releases = result["releases"]
    libraries, platform = (
        [{k: r[k] for k in ("package", "version", "tag")}
         for r in releases if r["kind"] == "library" and r["contained"] is contained]
        for contained in (True, False)
    )
    core = next((r for r in releases if r["package"] == "core"), {})
    return {
        "any": str(bool(releases)).lower(),
        "has_libraries": str(bool(libraries)).lower(),
        "libraries": json.dumps({"include": libraries}),
        "has_platform": str(bool(platform)).lower(),
        "platform": json.dumps({"include": platform}),
        "core_version": core.get("version", ""),
        "core_tag": core.get("tag", ""),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--github-output", action="store_true")
    args = parser.parse_args()
    try:
        result = plan(ROOT, args.before, args.head)
    except (ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"approved release planning failed: {exc}")
    print(json.dumps(result, indent=2))
    if args.github_output:
        target = os.environ.get("GITHUB_OUTPUT") or sys.exit("GITHUB_OUTPUT is not set")
        with open(target, "a", encoding="utf-8") as handle:
            handle.writelines(f"{key}={value}\n" for key, value in outputs(result).items())


if __name__ == "__main__":
    main()
