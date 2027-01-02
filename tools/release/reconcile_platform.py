#!/usr/bin/env python3
"""Add deterministic Core pin changes to a local release preparation plan.

Read JSON on stdin and emit JSON on stdout. No repository writes, tags or
network calls. The existing pin_core_images engine owns the image pin policy.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from datetime import date
from pathlib import Path

from pin_core_images import COMPOSE_FILES, minor_of, plan

MANIFEST = ".release-please-manifest.json"
PLATFORM = "packages/platform"
PYPROJECT = f"{PLATFORM}/pyproject.toml"
INIT = f"{PLATFORM}/projectdavid_platform/__init__.py"
CHANGELOG = f"{PLATFORM}/CHANGELOG.md"
STABLE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def version(value: str) -> tuple[int, int, int]:
    if not isinstance(value, str) or not STABLE.fullmatch(value):
        raise ValueError(f"invalid stable version: {value!r}")
    major, minor, patch = map(int, value.split("."))
    return major, minor, patch


def read(root: Path, name: str, changes: dict[str, str]) -> str:
    target = root / name
    for part in (target, *target.parents):
        if part == root:
            break
        if part.is_symlink():
            raise ValueError(f"symlink not allowed: {name}")
    if name in changes:
        return changes[name]
    return target.read_bytes().decode("utf-8")


def update_project(text: str, old: str, new: str) -> str:
    if tomllib.loads(text)["project"]["version"] != old:
        raise ValueError("project version differs from manifest")
    section = re.search(r"(?ms)^\[project\][ \t]*\r?\n.*?(?=^\[|\Z)", text)
    if not section:
        raise ValueError("[project] section missing")
    updated, count = re.subn(
        r"(?m)^([ \t]*version[ \t]*=[ \t]*)(['\"])([^'\"\r\n]+)\2(?=[ \t]*(?:#.*)?\r?$)",
        lambda m: f"{m[1]}{m[2]}{new}{m[2]}", section[0],
    )
    if count != 1:
        raise ValueError("expected one literal project version")
    result = text[:section.start()] + updated + text[section.end():]
    if tomllib.loads(result)["project"]["version"] != new:
        raise ValueError("version update did not round-trip")
    return result


def update_runtime(text: str, new: str) -> str:
    updated, count = re.subn(
        r"(?m)^(__version__[ \t]*=[ \t]*)(['\"])([^'\"\r\n]+)\2(?=[ \t]*(?:#.*)?\r?$)",
        lambda m: f"{m[1]}{m[2]}{new}{m[2]}", text,
    )
    if count != 1:
        raise ValueError("expected one literal Platform __version__ assignment")
    return updated


def heading_of(text: str, new: str) -> re.Match | None:
    """The heading of one release in a changelog."""
    return re.search(rf"(?m)^#{{2,3}}[ \t]+(?:\[{re.escape(new)}\]|{re.escape(new)}(?=[ \t(\r\n]|$))[^\r\n]*", text)


def note_release(
    text: str, component: str, old: str, new: str, section: str, notes: list[str], day: str, existing: bool
) -> str:
    """A changelog that says these things of a release: in the entry that the plan has for it, or in
    a new one. A note that the entry has already stays the only one."""
    newline = "\r\n" if "\r\n" in text else "\n"
    title = component.capitalize()
    heading = heading_of(text, new)
    if existing:
        # The notes go into the existing release, never into a second heading of it.
        if not heading:
            raise ValueError(f"planned {title} changelog has no matching release heading")
        start = heading.end()
        following = re.search(r"(?m)^#{1,3}[ \t]+\[?\d+\.\d+\.\d+", text[start:])
        entry = text[start : start + following.start()] if following else text[start:]
        missing = [note for note in notes if note not in entry]
        if not missing:
            return text
        return text[:start] + newline * 2 + f"### {section}" + newline * 2 + newline.join(missing) + text[start:]
    if heading:
        raise ValueError(f"{title} changelog already contains the generated version")
    first = re.search(r"(?m)^#{2,3}[ \t]+\[?\d+\.\d+\.\d+", text)
    if first:
        start = first.start()
    else:
        top = re.match(r"^#[ \t]+[^\r\n]*(?:\r?\n)*", text)
        start = top.end() if top else 0
    link = f"https://github.com/project-david-ai/projectdavid-monorepo/compare/{component}-v{old}...{component}-v{new}"
    entry = newline.join([f"## [{new}]({link}) ({day})", "", f"### {section}", "", *notes, "", ""])
    return text[:start] + entry + text[start:]


def update_changelog(text: str, old: str, new: str, core: str, day: str, existing: bool) -> str:
    note = f"* **platform:** pin Core images to :{minor_of(core)} (Core {core})"
    section = "Core image reconciliation" if existing else "Bug Fixes"
    return note_release(text, "platform", old, new, section, [note], day, existing)


def reconcile(root: Path, payload: dict, day: str) -> dict:
    date.fromisoformat(day)
    releases = [dict(r) for r in payload["releases"]]
    changes = dict(payload["changes"])
    core = [r for r in releases if r["package"] == "core"]
    if not core:
        return {"releases": releases, "changes": changes}
    if len(core) != 1 or core[0]["path"] != "apps/core":
        raise ValueError("invalid Core release candidate")
    core_version = core[0]["version"]
    version(core_version)
    platform_dir = root / PLATFORM
    # The pinning engine reads the tracked checkout. Never silently discard
    # other planned updates to the same paths or follow links outside it.
    for name in [*COMPOSE_FILES, "PINNED_IMAGES.md"]:
        rel = f"{PLATFORM}/{name}"
        target = root / rel
        for part in (target, *target.parents):
            if part == root:
                break
            if part.is_symlink():
                raise ValueError(f"symlink not allowed: {rel}")
        if rel in changes:
            raise ValueError(f"overlapping pin update: {rel}")
    pins, _ = plan(platform_dir, core_version)
    if not pins:
        return {"releases": releases, "changes": changes}

    baseline = json.loads(read(root, MANIFEST, {}))
    manifest = json.loads(read(root, MANIFEST, changes))
    if manifest["apps/core"] != core_version:
        raise ValueError("Core release version differs from planned manifest")
    old = baseline[PLATFORM]
    major, minor, patch = version(old)
    existing = [r for r in releases if r["package"] == "platform"]
    if len(existing) > 1:
        raise ValueError("multiple Platform release candidates")
    if existing:
        release = existing[0]
        new = release["version"]
        if release["path"] != PLATFORM or release["previous"] != old or version(new) <= version(old) or manifest[PLATFORM] != new:
            raise ValueError("invalid existing Platform release")
        if tomllib.loads(read(root, PYPROJECT, changes))["project"]["version"] != new:
            raise ValueError("existing Platform project version differs from planned manifest")
    else:
        if manifest[PLATFORM] != old:
            raise ValueError("unplanned Platform manifest change")
        new = f"{major}.{minor}.{patch + 1}"
        changes[PYPROJECT] = update_project(read(root, PYPROJECT, changes), old, new)
        manifest[PLATFORM] = new
        changes[MANIFEST] = json.dumps(manifest, indent=2) + "\n"
        releases.append({"path": PLATFORM, "package": "platform", "previous": old, "version": new})

    # The historical Platform runtime constant can lag its distribution version.
    # Correct it only as part of an actual release, matching release-please's policy.
    changes[INIT] = update_runtime(read(root, INIT, changes), new)
    changes[CHANGELOG] = update_changelog(read(root, CHANGELOG, changes), old, new, core_version, day, bool(existing))
    for target, content in pins.items():
        changes[target.relative_to(root).as_posix()] = content
    releases.sort(key=lambda r: r["path"])
    return {"releases": releases, "changes": changes}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--date", required=True)
    args = parser.parse_args()
    try:
        result = reconcile(args.root.resolve(), json.load(sys.stdin), args.date)
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(f"Platform reconciliation failed: {exc}")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
