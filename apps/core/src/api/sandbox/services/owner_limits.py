"""What one account may hold of the sandbox at a time (spec 013 FR-019, INV-SBX-16).

Each execution and each computer shell is a sandbox with its own memory, processes and disk,
and a Run's workspace stays for 24 hours. These bounds keep one account from holding them all;
coding sessions and workspaces have bounds of their own (spec 016). Every bound has a default
and an operator may set another. A value that is not a positive whole number is not a bound:
the default applies.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections import Counter
from contextlib import contextmanager
from typing import Iterator

from sandbox.services.isolation.workspace import tree_usage

DEFAULT_EXECUTIONS_PER_OWNER = 8
DEFAULT_SHELLS_PER_OWNER = 4
DEFAULT_RUN_WORKSPACE_BYTES_PER_OWNER = 10 * 1024**3

TOO_MANY_EXECUTIONS = (
    "This account is already running as many programs as it may ({most}). "
    "Wait for one to finish, then send the program again."
)
TOO_MANY_SHELLS = (
    "This account already has as many computer shells open as it may ({most}). "
    "Close one before you open another."
)
WORKSPACES_FULL = (
    "The saved run workspaces of this account hold as much disk as they may ({megabytes} MB). "
    "A workspace is removed 24 hours after its last use."
)


def _positive(name: str, raw: str | None, default: int) -> int:
    value = (raw or "").strip()
    if not value:
        return default
    if not value.isdecimal() or int(value) <= 0:
        logging.getLogger(__name__).warning(
            "%s must be a positive integer; the default applies.", name
        )
        return default
    return int(value)


def executions_per_owner() -> int:
    return _positive(
        "SANDBOX_EXECUTIONS_PER_OWNER",
        os.environ.get("SANDBOX_EXECUTIONS_PER_OWNER"),
        DEFAULT_EXECUTIONS_PER_OWNER,
    )


def shells_per_owner() -> int:
    return _positive(
        "SANDBOX_SHELLS_PER_OWNER",
        os.environ.get("SANDBOX_SHELLS_PER_OWNER"),
        DEFAULT_SHELLS_PER_OWNER,
    )


def run_workspace_bytes_per_owner() -> int:
    return _positive(
        "SANDBOX_RUN_WORKSPACE_BYTES_PER_OWNER",
        os.environ.get("SANDBOX_RUN_WORKSPACE_BYTES_PER_OWNER"),
        DEFAULT_RUN_WORKSPACE_BYTES_PER_OWNER,
    )


def workspaces_full(base_dir: str, owner_id: str) -> str | None:
    """The words for an account whose execution workspaces below ``base_dir`` are at their bound,
    or None. The walk stops at the bound, so a large tree costs no more than the bound.
    """
    most = run_workspace_bytes_per_owner()
    account = os.path.join(base_dir, hashlib.sha256(owner_id.encode()).hexdigest())
    if tree_usage(account, limit_bytes=most) < most:
        return None
    return WORKSPACES_FULL.format(megabytes=most // (1024 * 1024))


class Held:
    """How much of each kind each account holds in this process. The service is one process
    with one event loop, so a check and its count happen with nothing between them."""

    def __init__(self) -> None:
        self.counts: Counter = Counter()

    def all(self, kind: str) -> int:
        """How much of ``kind`` all accounts hold together."""
        return sum(held for (one, _), held in self.counts.items() if one == kind)

    @contextmanager
    def one(self, kind: str, owner_id: str, most: int) -> Iterator[bool]:
        """Hold one more of ``kind`` for the account while the block runs; False at the bound."""
        key = (kind, owner_id)
        if self.counts[key] >= most:
            yield False
            return
        self.counts[key] += 1
        try:
            yield True
        finally:
            self.counts[key] -= 1
            if not self.counts[key]:
                del self.counts[key]


held = Held()
