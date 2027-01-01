#!/usr/bin/env python3
"""Install a library at the declared floors of the shared packages and import all of it.

  python tools/ci/floors.py sdk

pip resolves against a package's metadata, so the floor that it declares for a shared package
(``projectdavid_common>=X``) has to hold every name that it imports from it; otherwise an
upgrade of the one package alone passes pip and fails at import. Each shared package of the
closure is installed at the highest floor that any member declares: from PyPI, or from this
checkout where the floor names a release that is still to be made, which every release candidate
does. Then every module of the package is imported.

The packages that the registry marks with ``lowest`` prove their other floors as well: whatever
they ask for of other people's packages is installed at the lowest version that they allow.

Needs `uv` (pip install uv) and a Python 3.11+ to run this script itself.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deps  # noqa: E402
import registry as reg  # noqa: E402

_FLOOR = re.compile(r"(?:>=|==|~=)\s*([0-9]+(?:\.[0-9]+)*)")

#: Imports every module of an installed distribution, ``__main__`` modules aside.
IMPORT_ALL = """
import importlib, importlib.metadata, pkgutil, sys
files = importlib.metadata.distribution(sys.argv[1]).files or []
tops = sorted({f.parts[0].removesuffix(".py") for f in files
               if f.suffix == ".py" and ".." not in f.parts})
assert tops, "no module of " + sys.argv[1]
for top in tops:
    module = importlib.import_module(top)
    for info in pkgutil.walk_packages(getattr(module, "__path__", []), top + "."):
        if info.name.rsplit(".", 1)[-1] != "__main__":
            importlib.import_module(info.name)
"""


class FloorError(ValueError):
    """A shared dependency without a floor."""


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def _project(registry: dict, key: str) -> dict:
    return reg.read_pyproject(reg.ROOT / registry["packages"][key]["path"])["project"]


def floors(registry: dict, key: str) -> dict[str, str]:
    """Each shared package that ``key`` needs, at the highest floor declared in the closure."""
    internal = reg.internal_dists(registry)
    found: dict[str, str] = {}
    for member in reg.topological(registry, [key]):
        for requirement in _project(registry, member).get("dependencies", []):
            shared = internal.get(reg.requirement_name(requirement) or "")
            if shared is None:
                continue
            match = _FLOOR.search(requirement)
            if not match:
                raise FloorError(f"{member} declares no floor: {requirement!r}")
            floor = match.group(1)
            if shared not in found or _version(floor) > _version(found[shared]):
                found[shared] = floor
    return found


def on_pypi(dist: str, version: str) -> bool:
    """Whether a release exists, asked only for the version that this checkout has itself."""
    try:
        with urllib.request.urlopen(f"https://pypi.org/pypi/{dist}/{version}/json", timeout=60):
            return True
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return False
        raise


def sources(registry: dict, key: str, published=on_pypi) -> dict[str, str]:
    """What to install for each shared package: its floor's release, or this checkout's."""
    result = {}
    for shared, floor in floors(registry, key).items():
        package = registry["packages"][shared]
        here = _project(registry, shared)["version"]
        ahead = _version(floor) > _version(here)
        if ahead or (floor == here and not published(package["dist"], floor)):
            result[shared] = str(reg.ROOT / package["path"])
        else:
            result[shared] = f"{package['dist']}=={floor}"
    return result


def lowest(registry: dict, key: str) -> list[str]:
    """What a package asks for of other people's packages, where it proves those floors too."""
    if not registry["packages"][key].get("lowest"):
        return []
    internal = reg.internal_dists(registry)
    asked = _project(registry, key).get("dependencies", [])
    return [r for r in asked if reg.requirement_name(r) not in internal]


def run(command: list[str]) -> None:
    print("$", " ".join(command), flush=True)
    subprocess.run(command, check=True)


def check(registry: dict, key: str, python: str) -> None:
    uv = shutil.which("uv")
    if not uv:
        sys.exit("uv is required: pip install uv")
    plan = sources(registry, key)
    with tempfile.TemporaryDirectory(prefix=f"floors-{key}-") as work:
        venv = Path(work) / "venv"
        run([uv, "venv", "--quiet", "--python", python, str(venv)])
        install = [
            uv,
            "pip",
            "install",
            "--quiet",
            "--python",
            str(venv / "bin/python"),
        ]
        if own := lowest(registry, key):
            run([*install, "--resolution", "lowest-direct", *own])
        requirements = Path(work) / "requirements.txt"
        # The package's own extras as well: a module behind one has to import with it.
        extras = sorted(_project(registry, key).get("optional-dependencies", {}))
        requirements.write_text(
            "\n".join(deps.external_requirements(registry, key, extras)),
            encoding="utf-8",
        )
        run([*install, "-r", str(requirements)])

        def source(value: str, name: str) -> str:
            """A release as it is; a checkout's package as a copy, so no build stays in it."""
            if "==" in value:
                return value
            copy = Path(work) / name
            ignore = shutil.ignore_patterns(
                "build", "dist", "*.egg-info", "__pycache__"
            )
            shutil.copytree(value, copy, ignore=ignore)
            return str(copy)

        for shared, value in plan.items():
            run([*install, "--no-deps", source(value, shared)])
        package = registry["packages"][key]
        run([*install, "--no-deps", source(str(reg.ROOT / package["path"]), key)])
        run([str(venv / "bin/python"), "-I", "-c", IMPORT_ALL, package["dist"]])


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("package")
    parser.add_argument(
        "--python", help="Python version (default: the package's lint_python)"
    )
    args = parser.parse_args()

    registry = reg.load_registry()
    package = registry["packages"].get(args.package)
    if not package or package["kind"] != "library":
        sys.exit(f"{args.package} is not a library of tools/ci/packages.json")
    check(registry, args.package, args.python or package["lint_python"])
    print(f"{args.package}: every module imports at its declared floors")


if __name__ == "__main__":
    main()
