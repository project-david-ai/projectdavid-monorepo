#!/usr/bin/env python3
"""Point the platform's Compose files at the minor tag of a new core release.

This is the legacy "Update projectdavid-platform with production image tags" step of the core
release pipeline (it used to clone the platform repository with a personal access token and push
to its main branch), turned into a plain file edit that the release workflow turns into a pull
request. Same rules as before:

  * Compose files pin core images to the rolling *minor* tag (thanosprime/projectdavid-core-api:1.70).
    A patch release re-tags :1.70, so operators on that tag get it without any platform change.
  * Nothing is touched while either base Compose file lacks the `ingestion-worker` service pinned
    to a versioned tag (the platform must provision it before its pins may advance).
  * Otherwise, on a new minor or major, every Compose variant and PINNED_IMAGES.md is rewritten.

  python tools/release/pin_core_images.py --version 1.71.0            # edit packages/platform in place
  python tools/release/pin_core_images.py --version 1.71.0 --check    # report only, exit 0
  python tools/release/pin_core_images.py --version 1.71.0 --github-output

Prints what it did; with --github-output it also sets `changed` (true/false) and `minor`.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PLATFORM = ROOT / "packages" / "platform"

BASE_FILES = ["docker-compose.yml", "projectdavid_platform/docker-compose.yml"]
COMPOSE_FILES = [
    "docker-compose.yml", "docker-compose.gpu.yml", "docker-compose.ollama.yml",
    "docker-compose.training.yml", "docker-compose.vllm.yml",
    "projectdavid_platform/docker-compose.yml", "projectdavid_platform/docker-compose.gpu.yml",
    "projectdavid_platform/docker-compose.ollama.yml", "projectdavid_platform/docker-compose.training.yml",
    "projectdavid_platform/docker-compose.vllm.yml",
]
INGESTION_IMAGE = "thanosprime/projectdavid-core-ingestion-worker"


def minor_of(version: str) -> str:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        raise ValueError(f"not a stable version: {version!r}")
    return f"{match.group(1)}.{match.group(2)}"


def has_native_ingestion(text: str) -> bool:
    """The base Compose file declares ingestion-worker and pins its image to a versioned tag."""
    return bool(
        re.search(r"^[ \t]+ingestion-worker:[ \t]*$", text, re.M)
        and re.search(r"image:[ \t]+thanosprime/projectdavid-core-ingestion-worker:[0-9]+\.[0-9]+(\.[0-9]+)?([ \t]|$)", text, re.M)
    )


def rewrite(text: str, minor: str) -> str:
    """The three substitutions of the legacy step, in the same order."""
    pin = rf"thanosprime/projectdavid-core-\1:{minor}"
    text = re.sub(r"thanosprime/projectdavid-core-([^:]*):[0-9]*\.[0-9]*\.[0-9]*", pin, text)
    text = re.sub(r"thanosprime/projectdavid-core-([^:]*):[0-9]*\.[0-9]*\b", pin, text)
    return re.sub(r"thanosprime/projectdavid-core-([^:]*):latest", pin, text)


def rewrite_pinned_doc(text: str, minor: str) -> str:
    text = re.sub(r":[0-9]*\.[0-9]*\.[0-9]*", f":{minor}", text)
    return text.replace(":latest", f":{minor}")


def plan(platform: Path, version: str) -> tuple[dict[Path, str], str]:
    """Return ({file: new text}, explanation). An empty dict means nothing to change."""
    minor = minor_of(version)
    texts = {}
    for name in BASE_FILES:
        path = platform / name
        texts[name] = path.read_text(encoding="utf-8") if path.exists() else ""
        if not has_native_ingestion(texts[name]):
            return {}, f"{name} does not provision the ingestion worker yet; platform pins stay as they are"

    found = re.search(r"projectdavid-core-api:([0-9]+\.[0-9]+)", texts["docker-compose.yml"])
    previous = found.group(1) if found else ""
    pinned = f"    image: {INGESTION_IMAGE}:{minor}"
    if previous == minor and all(pinned in texts[name].splitlines() for name in BASE_FILES):
        return {}, f"patch release inside {minor}.x: operators on :{minor} get it on their next pull, no platform change"

    changes: dict[Path, str] = {}
    for name in COMPOSE_FILES:
        path = platform / name
        if not path.exists():
            continue
        old = path.read_text(encoding="utf-8")
        new = rewrite(old, minor)
        if new != old:
            changes[path] = new
    doc = platform / "PINNED_IMAGES.md"
    if doc.exists():
        old = doc.read_text(encoding="utf-8")
        new = rewrite_pinned_doc(old, minor)
        if new != old:
            changes[doc] = new
    explanation = f"pin core images to :{minor} (was :{previous or 'unpinned'}), {len(changes)} file(s) change"
    return changes, explanation


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", required=True, help="the core release, for example 1.71.0")
    parser.add_argument("--platform", type=Path, default=DEFAULT_PLATFORM, help="directory of the platform package")
    parser.add_argument("--check", action="store_true", help="report what would change and leave the files alone")
    parser.add_argument("--github-output", action="store_true")
    args = parser.parse_args()

    changes, explanation = plan(args.platform, args.version)
    print(explanation)
    for path in sorted(changes):
        print(f"  {'would update' if args.check else 'updated'}: {path.relative_to(args.platform)}")
        if not args.check:
            path.write_text(changes[path], encoding="utf-8")
    if args.github_output:
        target = os.environ.get("GITHUB_OUTPUT") or sys.exit("GITHUB_OUTPUT is not set")
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(f"changed={'true' if changes else 'false'}\nminor={minor_of(args.version)}\n")


if __name__ == "__main__":
    main()
