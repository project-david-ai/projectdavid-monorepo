"""Which files of a workspace an execution or a computer shell returns, and what it says about
the rest (spec 013 FR-015; constitution XII).

A harvest returns the regular files at the top of the workspace, a bounded number of them and a
bounded number of uploads at a time. Every other file is named to the client with its reason, so
that nothing disappears with the workspace without a word.
"""

from __future__ import annotations

import os
from typing import Collection

#: The most files that one execution or one harvest returns.
MAX_FILES = 100
#: The most uploads that one harvest runs at the same time.
UPLOADS_AT_ONCE = 4
#: The most files that are named as not returned; the rest are counted.
MAX_NAMED = 20
#: The most entries of the folders below the workspace that are looked through.
MAX_LOOKED = 10_000

SUBFOLDER = "in a subfolder"
NOT_A_FILE = "not a regular file"
TOO_MANY = "more than {} files"
TOO_LARGE = "larger than {} MB"
FAILED = "the upload failed"


def outputs(
    workspace: str,
    *,
    skip: Collection[str] = (),
    noise: Collection[str] = (),
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """``(name, path)`` of the regular files at the top of ``workspace``, in name order, and
    ``(name, reason)`` of what else is in it. ``skip`` holds paths and ``noise`` names that are
    not output at all (the program itself, what the runtime writes). Links are not followed.
    """
    found: list[tuple[str, str]] = []
    left: list[tuple[str, str]] = []
    looked = 0
    try:
        names = sorted(os.listdir(workspace))
    except OSError:
        return found, left
    for name in names:
        path = os.path.join(workspace, name)
        if path in skip or name in noise:
            continue
        if os.path.islink(path):
            left.append((name, NOT_A_FILE))
        elif os.path.isfile(path):
            found.append((name, path))
        elif os.path.isdir(path):
            inner, looked = _below(path, looked)
            left.extend((os.path.relpath(f, workspace), SUBFOLDER) for f in inner)
        else:
            left.append((name, NOT_A_FILE))
    return found, left


def _below(folder: str, looked: int) -> tuple[list[str], int]:
    """The files below ``folder``, without recursion (code can nest folders deeper than the
    interpreter's limit) and without following links, until ``MAX_LOOKED`` entries were seen.
    """
    found: list[str] = []
    folders = [folder]
    while folders and looked < MAX_LOOKED:
        try:
            with os.scandir(folders.pop()) as entries:
                for entry in entries:
                    looked += 1
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(entry.path)
                    else:
                        found.append(entry.path)
                    if looked >= MAX_LOOKED:
                        break
        except OSError:
            continue
    return sorted(found), looked


def not_returned(left: list[tuple[str, str]]) -> str:
    """The words for what was not returned, or nothing when everything was."""
    if not left:
        return ""
    named = "; ".join(
        f"{_printable(name)} ({reason})" for name, reason in left[:MAX_NAMED]
    )
    more = len(left) - MAX_NAMED
    if more > 0:
        named += f"; and {more} more"
    return f"Files not returned: {named}."


def _printable(name: str) -> str:
    """A file name that code chose, without control characters and not too long."""
    text = "".join(char if char.isprintable() else "?" for char in name)
    return text if len(text) <= 120 else text[:117] + "..."
