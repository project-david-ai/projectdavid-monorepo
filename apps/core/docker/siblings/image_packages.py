#!/usr/bin/env python3
"""The Python packages of a Core image: one environment, filled in one order, and checked.

  image_packages.py install IMAGE [--lock FILE] [--open FILE] [--base]
  image_packages.py check IMAGE [--base] [--database]

Every image installs in this order:

1. FILE of --lock: other people's packages, at exact versions with their hashes;
2. this repository's own packages, as the list of IMAGE beside this file names them. They come
   alone, so that nothing they ask for moves a version of the lock. `locked/` holds the lists that
   CI and a release write (tools/release/siblings.py): with hashes, and in CI with the wheels of
   the change that is checked. Without it, the committed list names versions to take from PyPI;
3. FILE of --open: packages that carry no hash (a CUDA build has none), and what those of step 2
   ask for. Every version of the first two steps is a constraint here.

Two lists that are installed into directories of their own and then copied together can leave two
versions of one package behind, of which either may be imported. One environment cannot, and
`check` proves it: each listed package at its version, none of this repository beyond them, no name
twice, no file of a package changed by another. The file stays in the image, so that a release asks
the published image the same.

--base    The image starts from one that brings packages of its own: only ours are checked.
--database  Also: the migrated database has every table and column that the installed ORM names.

Standard library only; --database uses the SQLAlchemy that comes with the ORM.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCKED = HERE / "locked"
#: The first word of every package that this repository publishes.
OURS = re.compile(r"projectdavid(-|$)")


def normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def list_of(image: str) -> Path:
    """The list with hashes where one was written, the committed one otherwise."""
    locked = LOCKED / f"{image}.txt"
    return locked if locked.exists() else HERE / f"{image}.txt"


def pinned(text: str) -> list[str]:
    """The `name==version` lines of a requirements file, without hashes and comments."""
    found = []
    for line in text.splitlines():
        if not line.strip() or line[0].isspace() or line.startswith(("#", "-")):
            continue
        line = line.split(" --hash=")[0].rstrip().removesuffix("\\").rstrip()
        if "==" in line:
            found.append(line)
    return found


def listed(image: str) -> dict[str, str]:
    """This repository's packages in the image, with the version that each has to have."""
    pins = (
        pin.split("==") for pin in pinned(list_of(image).read_text(encoding="utf-8"))
    )
    return {normalized(name): version.strip() for name, version in pins}


def pip(*args: object) -> None:
    command = [sys.executable, "-m", "pip", *map(str, args)]
    print("$", " ".join(command), flush=True)
    subprocess.run(command, check=True)  # nosec B603


def install(image: str, lock: Path | None, open_list: Path | None, base: bool) -> None:
    constraints = []
    if lock:
        pip("install", "--require-hashes", "-r", lock)
        constraints += pinned(lock.read_text(encoding="utf-8"))

    ours = list_of(image)
    wheels = ["--no-index", "--find-links", LOCKED] if any(LOCKED.glob("*.whl")) else []
    pip("install", "--no-deps", "--only-binary=:all:", *wheels, "-r", ours)
    constraints += pinned(ours.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory() as work:
        file = Path(work) / "constraints.txt"
        file.write_text("\n".join(constraints) + "\n", encoding="utf-8")
        rest = ["-r", open_list] if open_list else []
        pip("install", "-c", file, *rest, *listed(image))
    if not base:
        pip("check")
    check(image, base)


def changed_files(package: metadata.Distribution, all_there: bool) -> list[str]:
    """The files of an installed package that are not what its record says. Python's own image
    leaves out the tests of setuptools, and pip compiles anew what a package brings compiled.
    """
    found = []
    for file in package.files or []:
        if file.hash is None or file.hash.mode != "sha256" or file.suffix == ".pyc":
            continue
        try:
            digest = hashlib.sha256(Path(file.locate()).read_bytes()).digest()
        except OSError:
            if all_there:
                found.append(f"{file} is missing")
            continue
        if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != file.hash.value:
            found.append(f"{file} was changed")
    return found


def problems(wanted: dict[str, str], installed: list, base: bool) -> list[str]:
    """What is wrong with the packages of an environment."""
    found = []
    places: dict[tuple[str, str], list[str]] = {}
    for package in installed:
        name = normalized(package.metadata["Name"] or "")
        places.setdefault((name, str(package.locate_file(""))), []).append(
            package.version
        )
        ours = bool(OURS.match(name))
        if ours and name not in wanted:
            found.append(f"{name} {package.version} is installed but not listed")
        if ours or not base:
            found += [
                f"{name}: {change}" for change in changed_files(package, ours)[:3]
            ]
    for name, version in wanted.items():
        versions = [
            v
            for (other, _), found_here in places.items()
            if other == name
            for v in found_here
        ]
        if versions != [version]:
            found.append(
                f"{name} has to be {version}, installed: {', '.join(versions) or 'none'}"
            )
    for (name, place), versions in places.items():
        if len(versions) > 1 and (not base or OURS.match(name)):
            found.append(f"{name} is installed twice in {place}: {', '.join(versions)}")
    return found


def check(image: str, base: bool) -> None:
    wanted = listed(image)
    installed = list(metadata.distributions())
    if found := problems(wanted, installed, base):
        sys.exit(
            f"the packages of the {image} image are wrong:\n  " + "\n  ".join(found)
        )
    names = ", ".join(f"{name} {version}" for name, version in sorted(wanted.items()))
    print(f"{image}: {names}; {len(installed)} packages, each once")


def check_database(url: str) -> None:
    """The ORM of the image against the database that its migrations made."""
    from projectdavid_orm.projectdavid_orm import models
    from sqlalchemy import create_engine, inspect
    from sqlalchemy.orm import configure_mappers

    configure_mappers()
    tables = models.Base.metadata.tables
    inspector = inspect(create_engine(url))
    there = {
        name: {c["name"] for c in inspector.get_columns(name)}
        for name in inspector.get_table_names()
    }
    found = [f"table {name}" for name in tables if name not in there]
    for name, table in tables.items():
        found += [
            f"column {name}.{c.name}"
            for c in table.columns
            if name in there and c.name not in there[name]
        ]
    if not tables or found:
        sys.exit(
            "the migrated database lacks what the ORM names: "
            + (", ".join(found) or "no table")
        )
    print(
        f"the migrated database has the {len(tables)} tables of the ORM, with every column"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("install", "check"):
        command = sub.add_parser(name)
        command.add_argument("image")
        command.add_argument("--base", action="store_true")
    sub.choices["install"].add_argument("--lock", type=Path)
    sub.choices["install"].add_argument("--open", type=Path, dest="open_list")
    sub.choices["check"].add_argument("--database", action="store_true")
    args = parser.parse_args()
    if args.command == "install":
        install(args.image, args.lock, args.open_list, args.base)
        return
    check(args.image, args.base)
    if args.database:
        check_database(os.environ["DATABASE_URL"])


if __name__ == "__main__":
    main()
