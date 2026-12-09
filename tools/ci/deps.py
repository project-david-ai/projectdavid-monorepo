#!/usr/bin/env python3
"""Work out what a CI job must install so that sibling packages come from *this* checkout.

Why: inside a monorepo a pull request can change a library and the package that uses it.
Installing the sibling from PyPI would test the old release instead. But pip cannot install
a sibling from source while the consumer asks for a version floor the tree has not reached
yet (the tree still carries the last released version), so internal requirements are taken
out of the resolver's hands:

  requirements <pkg>   the third-party requirements of <pkg> and of every internal package it
                       needs, plus <pkg>'s own extras. Internal distributions are left out.
                       With --exclude-self only the siblings' requirements are listed.
  internal <pkg>       the internal packages to install editable with --no-deps, dependencies
                       first, ending with <pkg> itself.
  strip FILE...        copy requirement files with internal distributions removed (handles
                       hashed files, where an entry spans several lines).

Typical use:
  python tools/ci/deps.py requirements common --extra dev > /tmp/req.txt
  uv pip install -r /tmp/req.txt
  uv pip install --no-deps $(python tools/ci/deps.py internal common --editable)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import registry as reg  # noqa: E402


def external_requirements(registry: dict, key: str, extras: list[str], include_self: bool = True) -> list[str]:
    internal = reg.internal_dists(registry)
    result: list[str] = []
    seen: set[str] = set()

    def add(requirement: str) -> None:
        name = reg.requirement_name(requirement)
        if name is None or name in internal:
            return
        if requirement not in seen:
            seen.add(requirement)
            result.append(requirement)

    for member in reg.topological(registry, [key]):
        if member == key and not include_self:
            continue
        pkg = registry["packages"][member]
        package_dir = reg.ROOT / pkg["path"]
        if not (package_dir / "pyproject.toml").exists():
            continue
        project = reg.read_pyproject(package_dir).get("project", {})
        for requirement in project.get("dependencies", []):
            add(requirement)
        if member == key:
            optional = project.get("optional-dependencies", {})
            for extra in extras:
                for requirement in optional.get(extra, []):
                    add(requirement)
            for requirement in pkg.get("extra_requirements", []):
                add(requirement)
            for filename in pkg.get("requirements_files", []):
                path = package_dir / filename
                if path.exists():
                    for line in path.read_text(encoding="utf-8").splitlines():
                        add(line)
    return result


def strip_internal(registry: dict, text: str) -> str:
    """Remove internal distributions from a pip requirements file, hashed entries included."""
    internal = reg.internal_dists(registry)
    out: list[str] = []
    skipping = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        is_continuation = line[:1] in (" ", "\t") and bool(stripped) and not stripped.startswith("#")
        if skipping:
            # Still inside a multi-line entry that is being dropped.
            skipping = line.rstrip().endswith("\\")
            continue
        if is_continuation:
            out.append(line)
            continue
        name = reg.requirement_name(line)
        if name is not None and name in internal:
            skipping = line.rstrip().endswith("\\")
            continue
        out.append(line)
    return "".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("requirements")
    p.add_argument("package")
    p.add_argument("--extra", action="append", default=[])
    p.add_argument("--exclude-self", action="store_true",
                   help="only what the sibling packages need (for core, whose own requirement files are installed separately)")

    p = sub.add_parser("internal")
    p.add_argument("package")
    p.add_argument("--editable", action="store_true", help="print as `-e path` arguments")
    p.add_argument("--exclude-self", action="store_true", help="leave out the package itself, list only what it needs")

    p = sub.add_parser("strip")
    p.add_argument("files", nargs="+")
    p.add_argument("--in-place", action="store_true")

    args = parser.parse_args()
    registry = reg.load_registry()

    if args.command == "requirements":
        if args.package not in registry["packages"]:
            sys.exit(f"unknown package {args.package}")
        print("\n".join(external_requirements(registry, args.package, args.extra, include_self=not args.exclude_self)))
    elif args.command == "internal":
        if args.package not in registry["packages"]:
            sys.exit(f"unknown package {args.package}")
        keys = [k for k in reg.topological(registry, [args.package]) if not (args.exclude_self and k == args.package)]
        paths = [registry["packages"][k]["path"] for k in keys]
        print(" ".join(f"-e {p}" for p in paths) if args.editable else "\n".join(paths))
    else:
        for name in args.files:
            cleaned = strip_internal(registry, Path(name).read_text(encoding="utf-8"))
            if args.in_place:
                Path(name).write_text(cleaned, encoding="utf-8")
            else:
                sys.stdout.write(cleaned)


if __name__ == "__main__":
    main()
