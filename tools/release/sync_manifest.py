#!/usr/bin/env python3
"""Reset the release baseline after a catch-up import.

The legacy repositories keep releasing until cutover. Each of their releases bumps the version
in a pyproject.toml, and the catch-up import (`tools/migration/import_history.py sync`) brings
that bump into this repository. Two files must follow, otherwise release-please would plan a
second release for work that already shipped:

  .release-please-manifest.json   the last released version of every package
  release-please-config.json      `bootstrap-sha`: commits up to it count as released

This script copies every package's version from its pyproject.toml into the manifest and,
with --bootstrap REV, moves bootstrap-sha to that commit. Run it right after `sync`, review the
diff, commit it, then run tools/ci/check_registry.py and tools/migration/verify_import.py.

  python tools/release/sync_manifest.py                       # show what would change
  python tools/release/sync_manifest.py --write --bootstrap HEAD
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))
import registry as reg  # noqa: E402


def versions(registry: dict, root: Path) -> dict[str, str]:
    return {pkg["path"]: reg.read_pyproject(root / pkg["path"])["project"]["version"]
            for pkg in registry["packages"].values()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true", help="write the files (default: only report)")
    parser.add_argument("--bootstrap", metavar="REV", help="move bootstrap-sha to this commit (for example HEAD)")
    args = parser.parse_args()

    registry = reg.load_registry()
    manifest_path = ROOT / ".release-please-manifest.json"
    config_path = ROOT / "release-please-config.json"
    old = json.loads(manifest_path.read_text(encoding="utf-8"))
    new = versions(registry, ROOT)
    changed = False
    for path in sorted(new):
        if old.get(path) != new[path]:
            changed = True
            print(f"manifest  {path}: {old.get(path)} -> {new[path]}")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if args.bootstrap:
        sha = subprocess.run(["git", "rev-parse", "--verify", f"{args.bootstrap}^{{commit}}"], cwd=ROOT,
                             check=True, capture_output=True, text=True).stdout.strip()
        if sha != config.get("bootstrap-sha"):
            changed = True
            print(f"config    bootstrap-sha: {config.get('bootstrap-sha', '')[:10]} -> {sha[:10]}")
            config["bootstrap-sha"] = sha
    if not changed:
        print("manifest and bootstrap-sha are already current")
        return
    if args.write:
        manifest_path.write_text(json.dumps(new, indent=2) + "\n", encoding="utf-8")
        config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        print("written; commit both files")
    else:
        print("(dry run; add --write to apply)")


if __name__ == "__main__":
    main()
