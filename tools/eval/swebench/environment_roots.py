"""Environment roots for arm B of the SWE-bench comparison (spec 016 phase 4).

Arm B runs each task in a coding session whose environment is the task's own SWE-bench image:
the image's filesystem, exported to a directory on the host of Core's sandbox service and listed
in ``CODING_ENVIRONMENTS`` with ``workspace_path`` ``/testbed`` (contracts/workspace-session.md,
section 5). The sandbox service reads that list when it starts, so roots are prepared before it
starts, in batches when the disk is short (an exported image takes about as much as the image).

    python tools/eval/swebench/environment_roots.py prepare --list development \\
        --roots /srv/coding-roots --env-out environments.json [--offset 0 --count 10]
    python tools/eval/swebench/environment_roots.py remove --list development \\
        --roots /srv/coding-roots [--offset 0 --count 10]

``environments.json`` is the value of ``CODING_ENVIRONMENTS`` for the sandbox service; it keeps
the ``standard`` environment. Run as root with Docker: the roots are owned by root and are not
writable by the sandbox service, and a socket file left in an image is removed (the service
refuses a root that holds one).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess  # nosec B404 - docker and tar run with fixed argument lists, never a shell
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import instance_lists  # noqa: E402

#: The sandbox service's rule for an environment's name (environments.py, NAME).
NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
#: The official instance images on Docker Hub; ``{key}`` is the id, lower case, with ``__``
#: written as ``_1776_`` (the harness's own naming).
IMAGE_TEMPLATE = "swebench/sweb.eval.x86_64.{key}:latest"
WORKSPACE_PATH = "/testbed"
STANDARD = {
    "root": "/opt/coding-environments/standard",
    "workspace_path": "/workspace",
}


def environment_name(instance_id: str) -> str:
    """``swe-<repository>-<number>``: short, lower case and unique among the tasks."""
    match = instance_lists.INSTANCE_ID.match(instance_id)
    if match is None:
        raise ValueError(f"not a SWE-bench task id: {instance_id!r}")
    name = f"swe-{match.group(2)}-{match.group(3)}".lower().replace(".", "-")
    if not NAME.match(name):
        raise ValueError(f"no valid environment name for {instance_id!r}")
    return name


def image_name(instance_id: str, template: str = IMAGE_TEMPLATE) -> str:
    return template.format(key=instance_id.lower().replace("__", "_1776_"))


def environments(names: list[str], roots: Path) -> dict:
    """The value of ``CODING_ENVIRONMENTS``: ``standard`` and one root a task."""
    document = {"standard": dict(STANDARD)}
    for name in names:
        document[name] = {"root": str(roots / name), "workspace_path": WORKSPACE_PATH}
    return document


def _remove_sockets(root: Path) -> list[str]:
    removed = []
    for directory, _, files in os.walk(root):
        for name in files:
            path = Path(directory) / name
            if stat.S_ISSOCK(path.lstat().st_mode):
                path.unlink()
                removed.append(str(path.relative_to(root)))
    return removed


def export_root(image: str, destination: Path) -> list[str]:
    """The image's filesystem in ``destination`` (new); the sockets that were removed."""
    if destination.exists():
        raise FileExistsError(destination)
    created = subprocess.run(  # nosec B603 B607
        ["docker", "create", image, "/bin/true"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    destination.mkdir(parents=True)
    try:
        exporter = subprocess.Popen(  # nosec B603 B607
            ["docker", "export", created], stdout=subprocess.PIPE
        )
        try:
            subprocess.run(  # nosec B603 B607
                ["tar", "-x", "-C", str(destination)],
                stdin=exporter.stdout,
                check=True,
            )
        finally:
            if exporter.stdout is not None:
                exporter.stdout.close()
            if exporter.wait() != 0:
                raise subprocess.CalledProcessError(exporter.returncode, "docker export")
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    finally:
        subprocess.run(  # nosec B603 B607
            ["docker", "rm", "-f", created], check=False, capture_output=True
        )
    removed = _remove_sockets(destination)
    os.chmod(destination, 0o755)
    return removed


def _selection(list_name: str, offset: int, count: Optional[int]) -> list[str]:
    ids = instance_lists.read_ids(instance_lists.INSTANCES / f"{list_name}.txt")
    return ids[offset : None if count is None else offset + count]


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("prepare", "remove", "names"))
    parser.add_argument("--list", required=True, choices=("development", "held_out"))
    parser.add_argument("--roots", type=Path)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--count", type=int)
    parser.add_argument("--image-template", default=IMAGE_TEMPLATE)
    parser.add_argument("--env-out", type=Path)
    args = parser.parse_args(argv)
    ids = _selection(args.list, args.offset, args.count)
    if args.command == "names":
        for instance_id in ids:
            print(instance_id, environment_name(instance_id))
        return 0
    if args.roots is None or not args.roots.is_absolute():
        parser.error("--roots is an absolute directory on the sandbox service's host")
    names = [environment_name(instance_id) for instance_id in ids]
    if args.command == "remove":
        for name in names:
            shutil.rmtree(args.roots / name, ignore_errors=True)
        print(f"removed {len(names)} roots")
        return 0
    for instance_id, name in zip(ids, names):
        destination = args.roots / name
        if destination.exists():
            print(f"{name}: present")
            continue
        removed = export_root(image_name(instance_id, args.image_template), destination)
        print(f"{name}: exported" + (f", {len(removed)} sockets removed" if removed else ""))
    document = environments(names, args.roots)
    text = json.dumps(document, separators=(",", ":"))
    if args.env_out:
        args.env_out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
