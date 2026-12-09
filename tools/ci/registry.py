"""Shared helpers for the CI tooling: the package registry and dependency graph.

Everything here uses only the standard library (Python 3.11+ for tomllib).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = ROOT / "tools" / "ci" / "packages.json"


def load_registry(path: Path | None = None) -> dict:
    with open(path or REGISTRY_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def normalize(name: str) -> str:
    """PEP 503 normalisation: projectdavid_common, Projectdavid.Common -> projectdavid-common."""
    return re.sub(r"[-_.]+", "-", name).lower()


_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def requirement_name(requirement: str) -> str | None:
    """Distribution name of a requirement string, or None for comments, options and blanks."""
    text = requirement.strip()
    if not text or text.startswith(("#", "-")):
        return None
    match = _NAME_RE.match(text)
    return normalize(match.group(1)) if match else None


def internal_dists(registry: dict) -> dict[str, str]:
    """normalised distribution name -> package key, for everything built from this repo."""
    return {normalize(pkg["dist"]): key for key, pkg in registry["packages"].items()}


def topological(registry: dict, keys: list[str]) -> list[str]:
    """`keys` plus all their internal dependencies, dependencies first, stable order."""
    packages = registry["packages"]
    ordered: list[str] = []
    visiting: set[str] = set()

    def visit(key: str) -> None:
        if key in ordered:
            return
        if key in visiting:
            raise ValueError(f"dependency cycle through {key}")
        visiting.add(key)
        for dep in sorted(packages[key]["internal"]):
            visit(dep)
        visiting.discard(key)
        ordered.append(key)

    for key in keys:
        visit(key)
    return ordered


def dependents(registry: dict, keys: set[str]) -> set[str]:
    """`keys` plus every package that (transitively) depends on one of them."""
    packages = registry["packages"]
    result = set(keys)
    changed = True
    while changed:
        changed = False
        for key, pkg in packages.items():
            if key not in result and result.intersection(pkg["internal"]):
                result.add(key)
                changed = True
    return result


def read_pyproject(package_dir: Path) -> dict:
    import tomllib

    with open(package_dir / "pyproject.toml", "rb") as handle:
        return tomllib.load(handle)
