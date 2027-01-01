#!/usr/bin/env python3
"""Build a library's sdist and wheel the way the release job will, and check them.

  python tools/ci/build_check.py orm
  python tools/ci/build_check.py sdk --outdir /tmp/dist-sdk

Checks that the build succeeds, that the wheel's metadata names the registry distribution and
carries the version in pyproject.toml, that `twine check --strict` accepts both files, and that
the wheel ships package code but no test directory. Nothing is uploaded. Needs `uv`.

The same commit gives the same wheel, byte for byte, whoever builds it and when: the tools have the
exact versions of build-tools.txt, the files the time of the commit and one mode. A release relies on
it: a publication that is run again compares what it builds with what PyPI already has.

`--compare-with DIR` builds a second checkout (for example a legacy repository) and compares
every file in the two wheels by SHA-256, which is how the import is shown to produce the same
package as the legacy repository did.
"""
from __future__ import annotations

import argparse
import email.parser
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import registry as reg  # noqa: E402


TOOLS = Path(__file__).resolve().parent / "build-tools.txt"
#: The earliest time that a zip archive can hold, for a build that belongs to no commit.
NO_COMMIT = "315532800"


def run(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print("$", " ".join(cmd), flush=True)
    # One umask: the modes of the files are in the wheel.
    subprocess.run(cmd, cwd=cwd, check=True, env={**os.environ, **env} if env else None, umask=0o022)


def commit_time(source: Path) -> str:
    """The time that every file of the wheel gets: that of the checked-out commit."""
    result = subprocess.run(["git", "log", "-1", "--format=%ct"], cwd=source, capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else NO_COMMIT


def build(source: Path, outdir: Path, tools_venv: Path, when: str = "") -> list[Path]:
    """Build sdist and wheel of `source` into `outdir` with `python -m build`.

    The build runs on a clean copy so that no build/ or *.egg-info directory is left in the
    checkout and no stale one leaks into the result. `when` replaces the time of the commit.
    """
    if not tools_venv.exists():
        run(["uv", "venv", "--quiet", str(tools_venv)])
        run(["uv", "pip", "install", "--quiet", "--python", str(tools_venv / "bin" / "python"), "-c", str(TOOLS), "build", "twine"])
    outdir.mkdir(parents=True, exist_ok=True)
    copy = tools_venv.parent / f"src-{outdir.name}"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns(".git", "build", "dist", "*.egg-info", "__pycache__", ".venv"))
    # pip reads the constraint for the backend that `build` installs into an environment of its own.
    env = {"SOURCE_DATE_EPOCH": when or commit_time(source), "PIP_CONSTRAINT": str(TOOLS)}
    run([str(tools_venv / "bin" / "python"), "-m", "build", "--outdir", str(outdir), str(copy)], env=env)
    return sorted(outdir.iterdir())


def wheel_members(wheel: Path) -> dict[str, str]:
    """member name -> sha256 of its content (RECORD is skipped: it lists the same hashes)."""
    members = {}
    with zipfile.ZipFile(wheel) as archive:
        for info in archive.infolist():
            if info.is_dir() or info.filename.endswith(".dist-info/RECORD"):
                continue
            members[info.filename] = hashlib.sha256(archive.read(info)).hexdigest()
    return members


def wheel_metadata(wheel: Path) -> dict[str, str]:
    with zipfile.ZipFile(wheel) as archive:
        name = next(n for n in archive.namelist() if n.endswith(".dist-info/METADATA"))
        message = email.parser.Parser().parsestr(archive.read(name).decode("utf-8"))
    return {"Name": message["Name"], "Version": message["Version"]}


def check_artifacts(files: list[Path], dist: str, version: str, tools_venv: Path) -> list[str]:
    problems: list[str] = []
    wheels = [f for f in files if f.suffix == ".whl"]
    sdists = [f for f in files if f.name.endswith(".tar.gz")]
    if len(wheels) != 1 or len(sdists) != 1:
        return [f"expected one wheel and one sdist, found {[f.name for f in files]}"]
    meta = wheel_metadata(wheels[0])
    if reg.normalize(meta["Name"]) != reg.normalize(dist):
        problems.append(f"wheel is named {meta['Name']!r}, registry says {dist!r}")
    if meta["Version"] != version:
        problems.append(f"wheel version {meta['Version']!r} differs from pyproject.toml {version!r}")
    members = wheel_members(wheels[0])
    code = [m for m in members if m.endswith(".py") and not m.split("/")[0].endswith(".dist-info")]
    if not code:
        problems.append("the wheel contains no Python files")
    if any(m.split("/")[0] in {"tests", "test"} for m in members):
        problems.append("the wheel ships a top-level tests directory")
    twine = subprocess.run([str(tools_venv / "bin" / "twine"), "check", "--strict", *map(str, files)],
                           capture_output=True, text=True)
    print(twine.stdout.strip() or twine.stderr.strip())
    if twine.returncode != 0:
        problems.append("twine check --strict failed")
    print(f"  wheel: {wheels[0].name} ({len(members)} files, {len(code)} python files)")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("package")
    parser.add_argument("--outdir", help="where to put the distributions (default: a temp dir)")
    parser.add_argument("--expect-version", help="fail unless pyproject.toml carries exactly this version (release jobs)")
    parser.add_argument("--compare-with", metavar="DIR", help="also build DIR and compare the wheels file by file")
    args = parser.parse_args()

    registry = reg.load_registry()
    if args.package not in registry["packages"]:
        sys.exit(f"unknown package {args.package}")
    pkg = registry["packages"][args.package]
    if pkg["kind"] != "library":
        sys.exit(f"{args.package} is an app and is not published as a Python distribution")
    source = reg.ROOT / pkg["path"]
    version = reg.read_pyproject(source)["project"]["version"]
    if args.expect_version and version != args.expect_version:
        sys.exit(f"{args.package}: pyproject.toml says {version} but {args.expect_version} was expected")

    work = Path(tempfile.mkdtemp(prefix=f"build-{args.package}-"))
    tools_venv = work / "tools-venv"
    outdir = Path(args.outdir) if args.outdir else work / "dist"
    try:
        files = build(source, outdir, tools_venv)
        problems = check_artifacts(files, pkg["dist"], version, tools_venv)
        if args.compare_with:
            other = build(Path(args.compare_with), work / "dist-other", tools_venv)
            ours = wheel_members(next(f for f in files if f.suffix == ".whl"))
            theirs = wheel_members(next(f for f in other if f.suffix == ".whl"))
            only_ours, only_theirs = sorted(set(ours) - set(theirs)), sorted(set(theirs) - set(ours))
            differ = sorted(n for n in set(ours) & set(theirs) if ours[n] != theirs[n])
            print(f"\ncompared with {args.compare_with}: {len(ours)} files here, {len(theirs)} there")
            for label, names in (("only here", only_ours), ("only there", only_theirs), ("content differs", differ)):
                if names:
                    problems.append(f"{label}: {names[:10]}{' ...' if len(names) > 10 else ''}")
            if not (only_ours or only_theirs or differ):
                print("  every file in the two wheels is identical")
        if problems:
            print(f"\n{args.package}: build check FAILED")
            for problem in problems:
                print(f"  - {problem}")
            sys.exit(1)
        print(f"\n{args.package}: build check passed ({pkg['dist']} {version})")
    finally:
        if not args.outdir:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
