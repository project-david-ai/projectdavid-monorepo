#!/usr/bin/env python3
"""Carry a release of one of this repository's packages to everything that contains it.

release-please plans each package by its own commits. This step completes the plan, so that nobody
edits a version of ours by hand:

* a package that an image contains and whose code moved since its last release is released as well,
  whatever the commits called the change: an image can only contain what was published;
* each library that is released asks for its siblings at the versions of this very plan, with which
  it was tested;
* Core is released with the packages that its images contain, its lists of them
  (apps/core/docker/siblings) get the plan's versions, and so does its own metadata;
* Core is released too when a file that its images bring along for a deployment changed (`carries`
  in tools/ci/core_components.json), for a deployment takes it from nowhere else.

A library is not released because another one was: its older release allows the newer sibling.

Read JSON on stdin and emit JSON on stdout, like reconcile_platform.py, which runs after it. The
plan depends on the checkout and its release tags alone, and a completed plan stays as it is.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))
import registry as reg  # noqa: E402
import siblings  # noqa: E402
from core_components import meaningful_change, meaningful_toml_change  # noqa: E402
from reconcile_platform import MANIFEST, note_release, read, update_project, version  # noqa: E402

CONFIG = "release-please-config.json"
#: One requirement of a pyproject.toml, in quotes, with a lowest version.
FLOOR = re.compile(
    r"""(?P<quote>["'])(?P<name>[A-Za-z0-9._-]+)(?P<extras>\[[^\]"']*\])?"""
    r"""(?P<sign>\s*>=\s*)(?P<floor>[0-9][0-9.]*)(?P<rest>(?:(?!(?P=quote)).)*)(?P=quote)"""
)


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout


def moved(root: Path, key: str, path: str, released: str) -> bool:
    """Whether what a package's wheel is built from differs from its release of that version."""
    tag = f"{key}-v{released}"
    if not git(root, "tag", "--list", tag).strip():
        raise ValueError(f"{key} {released} has no tag {tag} to compare with")
    project = f"{path}/pyproject.toml"
    changed = git(root, "diff", "--name-only", tag, "--", f"{path}/src", project).split()
    if set(changed) - {project}:
        return True
    if not changed:
        return False
    before = git(root, "show", f"{tag}:{project}").encode("utf-8")
    return meaningful_toml_change(before, (root / project).read_bytes())


def carried_moved(plan: Plan) -> bool:
    """Whether a file that an image of Core brings along differs from Core's last release."""
    names = {name for spec in plan.rules["components"].values() for name in spec.get("carries", [])}
    tag = f"core-v{plan.before[plan.path('core')]}"
    released = set(git(plan.root, "ls-tree", "-r", "--name-only", tag, "--", *names).splitlines()) if names else set()
    return any(
        name not in released
        or meaningful_change(git(plan.root, "show", f"{tag}:{name}").encode("utf-8"), plan.read(name).encode("utf-8"))
        for name in names
    )


def raise_floors(text: str, wanted: dict[str, str]) -> tuple[str, list[str]]:
    """A pyproject.toml that asks for each of our packages at its version of the plan."""
    asked = []

    def replace(match: re.Match) -> str:
        name = reg.normalize(match["name"])
        if name not in wanted:
            return match[0]
        asked.append(name)
        parts = (match[g] or "" for g in ("quote", "name", "extras", "sign"))
        return "".join(parts) + wanted[name] + match["rest"] + match["quote"]

    updated = FLOOR.sub(replace, text)
    project = tomllib.loads(updated)["project"]
    declared = [reg.requirement_name(r) for r in project.get("dependencies", [])]
    if missing := sorted({name for name in declared if name in wanted} - set(asked)):
        raise ValueError(f"{project['name']} names no lowest version of {', '.join(missing)}")
    if updated == text:
        return text, []
    notes = [f"require {name} {wanted[name]}" for name in sorted(set(asked))]
    return updated, notes


class Plan:
    """A release plan that is being completed."""

    def __init__(self, root: Path, payload: dict, day: str):
        self.root, self.day = root, day
        self.releases = [dict(release) for release in payload["releases"]]
        self.changes = dict(payload["changes"])
        self.registry = json.loads(self.read("tools/ci/packages.json"))
        self.rules = json.loads(self.read("tools/ci/core_components.json"))
        self.config = json.loads(self.read(CONFIG))["packages"]
        self.before = json.loads(read(root, MANIFEST, {}))
        self.manifest = json.loads(self.read(MANIFEST))
        self.planned = {release["package"] for release in self.releases}
        for release in self.releases:
            path = self.path(release["package"])
            if release["path"] != path or self.manifest[path] != release["version"]:
                raise ValueError(f"the plan of {release['package']} does not agree with its manifest")

    def read(self, name: str) -> str:
        return read(self.root, name, self.changes)

    def path(self, key: str) -> str:
        return self.registry["packages"][key]["path"]

    def dist(self, key: str) -> str:
        return reg.normalize(self.registry["packages"][key]["dist"])

    def version(self, key: str) -> str:
        return self.manifest[self.path(key)]

    def projects(self, key: str) -> list[str]:
        """The pyproject.toml of a package and those that carry its version beside it."""
        path = self.path(key)
        extras = self.config[path].get("extra-files", [])
        return [f"{path}/pyproject.toml", *(f"{path}/{extra['path']}" for extra in extras)]

    def release(self, key: str) -> None:
        """Add a patch release to the plan."""
        path = self.path(key)
        old = self.before[path]
        major, minor, patch = version(old)
        new = f"{major}.{minor}.{patch + 1}"
        for name in self.projects(key):
            self.changes[name] = update_project(self.read(name), old, new)
        self.manifest[path] = new
        self.changes[MANIFEST] = json.dumps(self.manifest, indent=2) + "\n"
        self.releases.append({"path": path, "package": key, "previous": old, "version": new})
        self.planned.add(key)

    def note(self, key: str, section: str, notes: list[str], new_entry: bool) -> None:
        if not notes:
            return
        name = f"{self.path(key)}/CHANGELOG.md"
        old, new = self.before[self.path(key)], self.version(key)
        self.changes[name] = note_release(
            self.read(name), key, old, new, section, [f"* **{key}:** {n}" for n in notes], self.day, not new_entry
        )


def propagate(root: Path, payload: dict, day: str) -> dict:
    date.fromisoformat(day)
    plan = Plan(root, payload, day)
    images = siblings.image_siblings(plan.rules, plan.registry)
    shipped = reg.topological(plan.registry, sorted({key for keys in images.values() for key in keys}))

    for key in shipped:
        old = plan.before[plan.path(key)]
        if key not in plan.planned and moved(root, key, plan.path(key), old):
            plan.release(key)
            plan.note(key, "Bug Fixes", [f"release the changes of its code since {old}"], new_entry=True)

    fresh = [key for key in shipped if key in plan.planned]
    brought = carried_moved(plan)
    core_is_new = bool(fresh or brought) and "core" not in plan.planned
    if core_is_new:
        plan.release("core")

    wanted = {plan.dist(key): plan.version(key) for key in shipped}
    for key in [*shipped, "core"]:
        if key not in plan.planned:
            continue
        notes: list[str] = []
        for name in plan.projects(key):
            others = {dist: v for dist, v in wanted.items() if dist != plan.dist(key)}
            text, asked = raise_floors(plan.read(name), others)
            if asked:
                plan.changes[name] = text
                notes += [note for note in asked if note not in notes]
        if key == "core":
            notes = [f"ship {plan.dist(k)} {plan.version(k)}" for k in fresh]
            notes += ["bring the platform's present definitions to a deployment"] if brought else []
        plan.note(key, "Dependencies", notes, new_entry=key == "core" and core_is_new)

    # The lists of every image, whoever is released: they say what the next build by hand installs.
    found = {key: plan.version(key) for key in shipped}
    for name, text in siblings.pin_files(plan.registry, plan.rules, found).items():
        if not (root / name).exists() or plan.read(name) != text:
            plan.changes[name] = text
    plan.releases.sort(key=lambda release: release["path"])
    return {"releases": plan.releases, "changes": plan.changes}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--date", required=True)
    args = parser.parse_args()
    try:
        result = propagate(args.root.resolve(), json.load(sys.stdin), args.date)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"internal version propagation failed: {exc}")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
