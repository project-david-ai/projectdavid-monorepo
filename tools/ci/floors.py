#!/usr/bin/env python3
"""Install a library at the declared floors of the shared packages and import all of it.

  python tools/ci/floors.py sdk

pip resolves against a package's metadata, so the floor that it declares for a shared package
(``projectdavid_common>=X``) has to hold every name that it imports from it; otherwise an
upgrade of the one package alone passes pip and fails at import. Each shared package of the
closure is installed at the highest floor that any member declares: from PyPI, or from this
checkout where the floor names a release that the tree has not made yet. Then every module of
the package is imported.

Needs `uv` (pip install uv) and a Python 3.11+ to run this script itself.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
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


def sources(registry: dict, key: str) -> dict[str, str]:
    """What to install for each shared package: its floor's release, or this checkout's."""
    result = {}
    for shared, floor in floors(registry, key).items():
        package = registry["packages"][shared]
        if _version(floor) > _version(_project(registry, shared)["version"]):
            result[shared] = str(reg.ROOT / package["path"])
        else:
            result[shared] = f"{package['dist']}=={floor}"
    return result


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
