#!/usr/bin/env python3
"""Run one package's lint or tests exactly as CI does, on a laptop or in a workflow.

  python tools/ci/run_package.py orm lint
  python tools/ci/run_package.py sdk test --python 3.11
  python tools/ci/run_package.py common all --venv /tmp/venvs/common

It creates a virtual environment with uv, installs the third-party requirements of the package
and of every sibling it needs, installs those siblings *from this checkout* (editable, no
dependency resolution, see tools/ci/deps.py), then runs the commands listed for the package in
tools/ci/packages.json inside the package directory.

Needs `uv` (pip install uv) and a Python 3.11+ to run this script itself.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import registry as reg  # noqa: E402


def run(cmd: list[str] | str, cwd: Path | None = None, env: dict | None = None, shell: bool = False) -> None:
    printable = cmd if isinstance(cmd, str) else " ".join(cmd)
    print(f"\n$ {printable}", flush=True)
    started = time.time()
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", cmd] if shell else cmd,
        cwd=cwd, env=env, check=False,
    )
    print(f"  ({time.time() - started:.1f}s, exit {result.returncode})", flush=True)
    if result.returncode != 0:
        sys.exit(result.returncode)


def setup_env(registry: dict, key: str, python: str, venv: Path) -> dict:
    uv = shutil.which("uv")
    if not uv:
        sys.exit("uv is required: pip install uv")
    if venv.exists():
        shutil.rmtree(venv)
    run([uv, "venv", "--quiet", "--python", python, str(venv)])
    py = venv / "bin" / "python"
    requirements = subprocess.run(
        [sys.executable, str(reg.ROOT / "tools/ci/deps.py"), "requirements", key, "--extra", "dev"],
        check=True, capture_output=True, text=True,
    ).stdout
    req_file = venv / "requirements.ci.txt"
    req_file.write_text(requirements, encoding="utf-8")
    run([uv, "pip", "install", "--quiet", "--python", str(py), "-r", str(req_file)])
    editable: list[str] = []
    for member in reg.topological(registry, [key]):
        editable += ["-e", str(reg.ROOT / registry["packages"][member]["path"])]
    run([uv, "pip", "install", "--quiet", "--python", str(py), "--no-deps", *editable])
    env = dict(os.environ)
    env["PATH"] = f"{venv / 'bin'}{os.pathsep}{env['PATH']}"
    env["VIRTUAL_ENV"] = str(venv)
    env.pop("PYTHONHOME", None)
    return env


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("package")
    parser.add_argument("stage", choices=["lint", "test", "all"])
    parser.add_argument("--python", help="Python version for the environment (default: lint_python or the newest listed)")
    parser.add_argument("--venv", help="directory for the virtual environment (default: a temp dir)")
    args = parser.parse_args()

    registry = reg.load_registry()
    if args.package not in registry["packages"]:
        sys.exit(f"unknown package {args.package}; known: {', '.join(registry['packages'])}")
    pkg = registry["packages"][args.package]
    if pkg["kind"] != "library":
        sys.exit(f"{args.package} is an app; use its own workflow (.github/workflows/_core.yml)")
    stages = ["lint", "test"] if args.stage == "all" else [args.stage]
    python = args.python or (pkg["lint_python"] if stages == ["lint"] else pkg["python"][-1])
    venv = Path(args.venv) if args.venv else Path(os.environ.get("RUNNER_TEMP", "/tmp")) / f"venv-{args.package}-{python}"

    env = setup_env(registry, args.package, python, venv)
    package_dir = reg.ROOT / pkg["path"]
    for stage in stages:
        for command in pkg[stage]:
            run(command, cwd=package_dir, env=env, shell=True)
    print(f"\n{args.package}: {' and '.join(stages)} passed on Python {python}")


if __name__ == "__main__":
    main()
