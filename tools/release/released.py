#!/usr/bin/env python3
"""Which packages did release-please release at this commit?

release-please puts one tag per released package on the merge commit of its release PR, named
<component>-v<version> (orm-v1.21.1). The publish jobs call this script after `github-release`
to learn what to publish. Reading tags instead of release-please's own outputs means a re-run of
a failed publish job finds the same answer, and the check does not depend on the tool that made
the tags.

  python tools/release/released.py [--commit HEAD] [--github-output]

Outputs: libraries (a matrix {"include":[{"package","version","tag"}]} of the released libraries that
Core's images contain, which are published before those), has_libraries, platform / has_platform (the
same for every other library, published after them), core_version / core_tag (empty when core was not
released), any.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))
import registry as reg  # noqa: E402
from siblings import RULES, before_images  # noqa: E402

STABLE = r"(\d+\.\d+\.\d+)"


def tags_at(commit: str, cwd: Path = ROOT) -> list[str]:
    out = subprocess.run(["git", "tag", "--points-at", commit], cwd=cwd, check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def released(registry: dict, tags: list[str]) -> dict[str, dict]:
    """package key -> {"version", "tag"} for every package with a stable component tag in `tags`."""
    result: dict[str, dict] = {}
    for key in registry["packages"]:
        pattern = re.compile(rf"^{re.escape(key)}-v{STABLE}$")
        found = sorted((m.group(1), tag) for tag in tags if (m := pattern.match(tag)))
        if found:
            version, tag = max(found, key=lambda item: tuple(int(p) for p in item[0].split(".")))
            result[key] = {"version": version, "tag": tag}
    return result


def outputs(registry: dict, rules: dict, found: dict[str, dict]) -> dict[str, str]:
    contained = before_images(registry, rules)
    every = [{"package": key, **info} for key, info in found.items() if registry["packages"][key]["kind"] == "library"]
    libraries = [entry for entry in every if entry["package"] in contained]
    platform = [entry for entry in every if entry["package"] not in contained]
    core = found.get("core", {})
    return {
        "any": "true" if found else "false",
        "has_libraries": "true" if libraries else "false",
        "libraries": json.dumps({"include": libraries}),
        "has_platform": "true" if platform else "false",
        "platform": json.dumps({"include": platform}),
        "core_version": core.get("version", ""),
        "core_tag": core.get("tag", ""),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--github-output", action="store_true")
    args = parser.parse_args()
    registry = reg.load_registry()
    found = released(registry, tags_at(args.commit))
    values = outputs(registry, json.loads((ROOT / RULES).read_text(encoding="utf-8")), found)
    print(json.dumps({"released": found}, indent=2))
    if args.github_output:
        target = os.environ.get("GITHUB_OUTPUT") or sys.exit("GITHUB_OUTPUT is not set")
        with open(target, "a", encoding="utf-8") as handle:
            handle.writelines(f"{key}={value}\n" for key, value in values.items())


if __name__ == "__main__":
    main()
