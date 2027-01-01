#!/usr/bin/env python3
"""The last release of Core whose images all carry its version.

release.yml gives the images their version at the end, once they have started. A release that stops
before that leaves a git tag and no such images. The next one compares with the release before it: it
builds every image that changed since then, and tags the others from that release.

  python tools/release/tagged_images.py --before COMMIT      prints core-vX.Y.Z

Standard library only. It reads Docker Hub's public answers without an account.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from approved_release import MANIFEST, ROOT, RULES, VERSION, git, read_at, version_tuple  # noqa: E402

HUB = "https://hub.docker.com/v2/repositories"
PREFIX = "core-v"
#: Releases that stop one after another are looked into by a person long before this many.
LOOK_BACK = 10
#: Seconds before the next try where Docker Hub gives no answer.
WAITS = (5, 20, 60)


def releases(root: Path, before: str) -> list[str]:
    """Core's versions that were released at a commit or before it, the newest first."""
    tags = git(root, "tag", "--list", f"{PREFIX}*", "--merged", before).split()
    versions = [tag.removeprefix(PREFIX) for tag in tags]
    versions = sorted(filter(VERSION.fullmatch, versions), key=version_tuple, reverse=True)
    newest = json.loads(read_at(root, before, MANIFEST))["apps/core"]
    if versions[:1] != [newest]:
        raise ValueError(f"{PREFIX}{newest} is not the newest tag of Core here: fetch the tags")
    return versions


def on_docker_hub(repository: str, version: str, waits=WAITS) -> bool:
    """Whether an image has the tag of a version. Only "not found" is a no."""
    for wait in (*waits, None):
        try:
            with urllib.request.urlopen(f"{HUB}/{repository}/tags/{version}", timeout=30):
                return True
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return False
            if wait is None:
                raise
        except OSError:
            if wait is None:
                raise
        time.sleep(wait)
    raise AssertionError("unreachable")


def last(versions: list[str], repositories: list[str], tagged=on_docker_hub) -> str:
    for version in versions[:LOOK_BACK]:
        missing = [name for name in repositories if not tagged(name, version)]
        if not missing:
            return version
        print(f"Core {version} stopped before its images got its version: {', '.join(missing)}",
              file=sys.stderr)
    raise ValueError("no release of Core has all of its images")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--before", required=True)
    args = parser.parse_args()
    components = json.loads(read_at(ROOT, args.before, RULES))["components"].values()
    repositories = sorted({name for image in components for name in image["repositories"]})
    try:
        print(PREFIX + last(releases(ROOT, args.before), repositories))
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"the last release of Core's images was not found: {exc}")


if __name__ == "__main__":
    main()
