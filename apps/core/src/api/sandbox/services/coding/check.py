"""The host's side of the look at what a Run changed (spec 016, contracts/work-check.md).

The work itself is done by ``check_guest.py`` in the session's own sandbox. Here is what the
service sends it and what it lets through of the answer: the guest is a tenant's, so its facts
are bounded and typed like everything that it says (INV-COD-03). What they mean for the Run is
decided by Core.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from . import check_guest

CHECK_SOURCE = Path(check_guest.__file__).read_text(encoding="utf-8")
ACTIONS = ("plan",)
#: How long the host waits for the guest, which only reads the workspace and the starting state.
CHECK_SECONDS = 120

_NAME = 300
_NAMES = 50
_STATE = 5000
#: The change that is read once, with what the guest says it left out.
_DIFF = 100_000
#: The kept content of the changed files, in base64 and with their paths.
_HELD = 3 * 1024 * 1024


def request_of(arguments: Mapping[str, Any]) -> dict[str, Any] | None:
    """The request of Core, typed; None for one that is not valid. ``from_run`` names an earlier
    Run of the thread when what was changed since its start is asked for, and not by this Run
    alone.
    """
    action, from_run = arguments.get("action"), arguments.get("from_run")
    if action not in ACTIONS or not (from_run is None or isinstance(from_run, str)):
        return None
    return {"op": "check", "action": action, "from_run": from_run}


def with_limits(
    request: dict[str, Any],
    *,
    start: str,
    since: float,
    before: Mapping[str, str],
    found: Mapping[str, str],
    held: Mapping[str, Any],
) -> dict[str, Any]:
    """The request as the guest gets it: with what only the service knows. The open work is what
    differs from ``before``, and this Run's own part of it what differs from ``found``; ``held`` is
    what the changed files of ``before`` held.
    """
    return dict(
        request,
        start=start,
        since=since,
        before=dict(before),
        found=dict(found),
        held=dict(held),
        seconds=CHECK_SECONDS,
    )


def state_of(facts: Any) -> dict[str, str]:
    """A state as the guest said it: digests only, and a bounded number of them."""
    state = facts.get("state") if isinstance(facts, dict) else None
    if not isinstance(state, dict) or len(state) > _STATE:
        return {}
    return {
        name: held
        for name, held in state.items()
        if isinstance(held, str) and len(name) <= 16 and len(held) <= 16
    }


def held_of(facts: Any) -> dict[str, list[Any]]:
    """What the changed files of a state held, as the guest said it: for each path the file's type
    and rights and its bytes in base64, within a bound. It goes back to a guest of the same thread
    and to nobody else."""
    held = facts.get("held") if isinstance(facts, dict) else None
    kept: dict[str, list[Any]] = {}
    room = _HELD
    for path, file in (held if isinstance(held, dict) else {}).items():
        if not (isinstance(file, list) and [type(part) for part in file] == [int, str]):
            continue
        room -= len(path) + len(file[1])
        if room < 0:
            break
        kept[path] = file
    return kept


def _text(value: Any, limit: int = _NAME) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _names(value: Any) -> list[str]:
    values = value if isinstance(value, list) else []
    return [_text(name) for name in values[:_NAMES] if isinstance(name, str)]


def _count(value: Any) -> int:
    whole = isinstance(value, int) and not isinstance(value, bool)
    return min(max(value, 0), 10**9) if whole else 0


def clean(facts: Any) -> dict[str, Any]:
    """The facts of the guest, bounded and typed. Without them nothing was looked at."""
    if not isinstance(facts, dict) or "touched" not in facts:
        return {"unavailable": True}
    return {
        "unavailable": False,
        "touched": facts["touched"] is not False,
        "own": facts.get("own") is not False,
        "documents": facts.get("documents") is True,
        "changed": _count(facts.get("changed")),
        "ignored": _names(facts.get("ignored")),
        "added": _names(facts.get("added")),
        "loose": _names(facts.get("loose")),
        "diff": _text(facts.get("diff"), _DIFF),
    }
