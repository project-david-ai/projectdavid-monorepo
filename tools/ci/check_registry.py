#!/usr/bin/env python3
"""Prove that the package registry, the pyproject.toml files and the release config agree.

tools/ci/packages.json is what the CI uses to decide what to build, test and release, so a stale
entry silently skips a job. This check fails when:

  * a registry package has no pyproject.toml, or its `dist` is not the project name in it;
  * a package depends on a sibling that the registry does not list as `internal`
    (the other direction, an edge nobody declares, is only a note: it costs CI time, never coverage);
  * release-please-config.json, .release-please-manifest.json and the registry disagree about
    paths, components or versions;
  * a package's version in the manifest differs from its pyproject.toml;
  * a package's metadata names another license than its LICENSE file.

Run it locally with `python tools/ci/check_registry.py`; the `repo-checks` job runs it on every
pull request. Standard library only (Python 3.11+).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import registry as reg  # noqa: E402

CONFIG = "release-please-config.json"
MANIFEST = ".release-please-manifest.json"


def declared_internal(registry: dict, key: str, root: Path) -> tuple[set[str], list[str]]:
    """Sibling packages (keys) that <key> declares in pyproject.toml and its requirement files."""
    pkg = registry["packages"][key]
    by_dist = reg.internal_dists(registry)
    package_dir = root / pkg["path"]
    problems: list[str] = []
    requirements: list[str] = []

    pyproject = package_dir / "pyproject.toml"
    if pyproject.exists():
        project = reg.read_pyproject(package_dir).get("project", {})
        requirements += project.get("dependencies", [])
        for extra in project.get("optional-dependencies", {}).values():
            requirements += extra
    for filename in pkg.get("dependency_files", []) + pkg.get("requirements_files", []):
        path = package_dir / filename
        if not path.exists():
            problems.append(f"{key}: dependency file {pkg['path']}/{filename} does not exist")
            continue
        requirements += path.read_text(encoding="utf-8").splitlines()

    found: set[str] = set()
    for requirement in requirements:
        name = reg.requirement_name(requirement)
        if name in by_dist and by_dist[name] != key:
            found.add(by_dist[name])
    return found, problems


def license_problems(key: str, package_dir: Path) -> list[str]:
    """What the metadata of a package says about its license, against its LICENSE file."""
    path = package_dir / "LICENSE"
    if not path.exists():
        return [f"{key}: has no LICENSE file"]
    title = path.read_text(encoding="utf-8").strip().splitlines()[0].lstrip("# ").strip()
    project = reg.read_pyproject(package_dir).get("project", {})
    declared = project.get("license")
    problems = []
    if declared not in ({"file": "LICENSE"}, {"text": title}):
        problems.append(f"{key}: pyproject.toml declares {declared!r} but LICENSE is {title!r}")
    for classifier in project.get("classifiers", []):
        if classifier.startswith("License :: OSI Approved") and "PolyForm" in title:
            problems.append(f"{key}: classifier {classifier!r} contradicts {title!r}")
    return problems


def check(root: Path = reg.ROOT) -> list[str]:
    registry = reg.load_registry(root / "tools" / "ci" / "packages.json")
    packages = registry["packages"]
    problems: list[str] = []

    # 1. every package exists and is what the registry says it is
    for key, pkg in packages.items():
        package_dir = root / pkg["path"]
        if not (package_dir / "pyproject.toml").exists():
            problems.append(f"{key}: {pkg['path']}/pyproject.toml is missing")
            continue
        name = reg.read_pyproject(package_dir).get("project", {}).get("name", "")
        if reg.normalize(name) != reg.normalize(pkg["dist"]):
            problems.append(f"{key}: registry dist {pkg['dist']!r} but pyproject.toml names {name!r}")
        for dep in pkg["internal"]:
            if dep not in packages:
                problems.append(f"{key}: internal dependency {dep!r} is not a registry package")
        problems += license_problems(key, package_dir)
    try:
        reg.topological(registry, sorted(packages))
    except ValueError as error:
        problems.append(str(error))

    # 2. the dependency edges match what the files declare
    for key, pkg in packages.items():
        if not (root / pkg["path"] / "pyproject.toml").exists():
            continue
        found, more = declared_internal(registry, key, root)
        problems += more
        listed = set(pkg["internal"])
        for missing in sorted(found - listed):
            problems.append(f"{key}: depends on {missing} but the registry does not list it under `internal`")

    # 3. release-please config, manifest and registry agree
    config_path, manifest_path = root / CONFIG, root / MANIFEST
    if not config_path.exists() or not manifest_path.exists():
        problems.append(f"{CONFIG} or {MANIFEST} is missing")
        return problems
    config = json.loads(config_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    paths = {pkg["path"]: key for key, pkg in packages.items()}
    if set(config["packages"]) != set(paths):
        problems.append(f"{CONFIG} packages {sorted(config['packages'])} differ from the registry {sorted(paths)}")
    if set(manifest) != set(paths):
        problems.append(f"{MANIFEST} paths {sorted(manifest)} differ from the registry {sorted(paths)}")
    if not re.fullmatch(r"[0-9a-f]{40}", config.get("bootstrap-sha", "")):
        problems.append(f"{CONFIG}: bootstrap-sha must be a full 40-character commit id")
    for path, key in paths.items():
        entry = config["packages"].get(path, {})
        if entry.get("component") != key:
            problems.append(f"{CONFIG}: {path} component is {entry.get('component')!r}, expected {key!r}")
        if reg.normalize(entry.get("package-name", "")) != reg.normalize(packages[key]["dist"]):
            problems.append(f"{CONFIG}: {path} package-name {entry.get('package-name')!r} differs from the registry dist")
        project = reg.read_pyproject(root / path).get("project", {}) if (root / path / "pyproject.toml").exists() else {}
        if project.get("version") != manifest.get(path):
            problems.append(f"{MANIFEST}: {path} is {manifest.get(path)!r} but pyproject.toml says {project.get('version')!r}")
        for extra in entry.get("extra-files", []):
            target = root / path / extra["path"]
            if not target.exists():
                problems.append(f"{CONFIG}: extra file {path}/{extra['path']} does not exist")
            elif extra.get("type") == "toml" and extra.get("jsonpath") == "$.project.version":
                import tomllib

                version = tomllib.loads(target.read_text(encoding="utf-8")).get("project", {}).get("version")
                if version != manifest.get(path):
                    problems.append(f"{path}/{extra['path']} carries version {version!r}, the manifest says {manifest.get(path)!r}")
    return problems


def extra_edges(root: Path = reg.ROOT) -> list[str]:
    """Registry edges that no dependency file declares. Harmless (they only add CI work), so they are
    reported but do not fail: a branch can legitimately lag, for example `main` before an unreleased
    change on `dev` that adds a dependency has been promoted."""
    registry = reg.load_registry(root / "tools" / "ci" / "packages.json")
    notes = []
    for key, pkg in registry["packages"].items():
        if not (root / pkg["path"] / "pyproject.toml").exists():
            continue
        found, _ = declared_internal(registry, key, root)
        for stale in sorted(set(pkg["internal"]) - found):
            notes.append(f"{key}: the registry lists {stale} under `internal` but no dependency file on this branch declares it")
    return notes


def main() -> None:
    problems = check()
    if problems:
        print("registry check failed:")
        for problem in problems:
            print(f"  - {problem}")
        sys.exit(1)
    registry = reg.load_registry()
    print(f"registry check passed: {len(registry['packages'])} packages, release config and manifest agree")
    for note in extra_edges():
        print(f"  note: {note}")
        print(f"::notice::{note}")


if __name__ == "__main__":
    main()
