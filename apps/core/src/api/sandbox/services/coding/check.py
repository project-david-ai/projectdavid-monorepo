"""The host's side of the check of a Run's work (spec 016, contracts/work-check.md).

The work itself is done by ``check_guest.py`` in the session's own sandbox. Here is what the
service sends it and what it lets through of the answer: the guest is a tenant's, so its facts
are bounded and typed like everything that it says (INV-COD-03). What they mean for the Run is
decided by Core.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

from . import check_guest

CHECK_SOURCE = Path(check_guest.__file__).read_text(encoding="utf-8")
ACTIONS = ("plan", "run")
#: The stages beside the whole suite, in all: the tests near the change, and what is run on the
#: starting state.
BESIDE_SECONDS = 300
#: What the guest may take beyond its own times: walking the tree, and the last stage of each.
OVERHEAD_SECONDS = 300
STATE_SECONDS = 120

_NAME = 300
_NAMES = 50
_COMMAND = 1000
_OUTPUT = 20_000
_STATE = 5000
#: The change that is read once before the tests run, with what the guest says it left out.
_DIFF = 100_000
#: The kept content of the changed files, in base64 and with their paths.
_HELD = 3 * 1024 * 1024


def request_of(arguments: Mapping[str, Any]) -> dict[str, Any] | None:
    """The request of Core, typed; None for one that is not valid. ``from_run`` names an earlier
    Run of the thread when the work since its start is to be proved, and not this Run's alone.
    """
    action, command = arguments.get("action"), arguments.get("command")
    from_run = arguments.get("from_run")
    if action not in ACTIONS or not all(
        text is None or isinstance(text, str) for text in (command, from_run)
    ):
        return None
    explained = arguments.get("explained")
    return {
        "op": "check",
        "action": action,
        "command": command[:_COMMAND] if command else None,
        "explained": {
            name: isinstance(explained, Mapping) and explained.get(name) is True
            for name in ("no_new_test", "changed_tests")
        },
        "whole": arguments.get("whole") is not False,
        "from_run": from_run,
    }


def with_limits(
    request: dict[str, Any],
    *,
    start: str,
    seconds: int,
    since: float,
    before: Mapping[str, str],
    found: Mapping[str, str],
    held: Mapping[str, Any],
    memory_bytes: int | None = None,
    cpus: int | None = None,
) -> dict[str, Any]:
    """The request as the guest gets it: with what only the service knows. The work to prove is
    what differs from ``before``, and this Run's own part of it what differs from ``found``;
    ``held`` is what the changed files of ``before`` held. The memory and the processors are those
    of the whole session, where it runs in a sandbox that counts its own.
    """
    return dict(
        request,
        start=start,
        since=since,
        before=dict(before),
        found=dict(found),
        held=dict(held),
        suite_seconds=seconds,
        other_seconds=BESIDE_SECONDS,
        seconds=time_limit(request["action"], seconds),
        memory_bytes=memory_bytes,
        cpus=cpus,
    )


def time_limit(action: str, seconds: int) -> float:
    """How long the whole check may take before the host gives up on the guest."""
    if action != "run":
        return STATE_SECONDS
    return seconds + BESIDE_SECONDS + OVERHEAD_SECONDS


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


def _ran(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    code = value.get("code")
    counts = ("passed", "failed", "skipped", "seconds", "parts")
    return {
        **{name: _count(value.get(name)) for name in counts},
        **{name: value.get(name) is True for name in ("complete", "counted", "full")},
        "code": code if isinstance(code, int) and not isinstance(code, bool) else None,
    }


def _suite(value: dict[str, Any]) -> dict[str, Any]:
    added, replaced = value.get("added"), value.get("replaced")
    declared = value.get("declared")
    suite: dict[str, Any] = {
        "command": _text(value.get("command"), _COMMAND),
        "directory": _text(value.get("directory")),
        "source": _text(value.get("source")),
        "declared": declared if declared in ("start", "owner") else "run",
        "counts": value.get("counts") is True,
        "left_out": value.get("left_out") is True,
        "concerned": value.get("concerned") is True,
        "removed": value.get("removed") is True,
        "stopped": value.get("stopped") is True,
        "unloaded": _names(value.get("unloaded")),
        "unrun_all": value.get("unrun_all") is True,
        "shared": value.get("shared") is True,
        "config": _names(value.get("config")),
        "near": _ran(value.get("near")),
        "before": _ran(value.get("before")),
        "whole": _ran(value.get("whole")),
        "added": None,
        "replaced": None,
    }
    for name in ("new", "old", "flaky", "unseen", "unrun"):
        suite[name] = _names(value.get(name))
        suite[name + "_count"] = max(
            _count(value.get(name + "_count")), len(suite[name])
        )
    if isinstance(added, dict):
        fails = added.get("fail_before")
        suite["added"] = {
            "files": _names(added.get("files")),
            "fail_before": fails if isinstance(fails, bool) else None,
        }
    if isinstance(replaced, dict):
        suite["replaced"] = {
            "files": _names(replaced.get("files")),
            "failed": _names(replaced.get("failed")),
            "complete": replaced.get("complete") is True,
        }
    return suite


def reason_of(facts: Any) -> str:
    """Why the guest could not run the check, for the operator's log: which call of the kernel
    was refused and how, in letters that cannot be anything else."""
    reason = facts.get("unavailable") if isinstance(facts, dict) else None
    return re.sub(r"[^A-Za-z0-9 ]", "", _text(reason, 80)) or "no answer"


def clean(facts: Any) -> dict[str, Any]:
    """The facts of the guest, bounded and typed. Without them there was no check."""
    if not isinstance(facts, dict) or "touched" not in facts:
        return {"unavailable": True}
    suites = facts.get("suites")
    return {
        "unavailable": False,
        "touched": facts["touched"] is not False,
        "own": facts.get("own") is not False,
        "mark": _text(facts.get("mark"), 16),
        "apart": facts.get("apart") is not False,
        "documents": facts.get("documents") is True,
        "changed": _count(facts.get("changed")),
        "tests": _names(facts.get("tests")),
        "stray": _names(facts.get("stray")),
        "gone": _names(facts.get("gone")),
        "ignored": _names(facts.get("ignored")),
        "commands": [
            _text(command, _COMMAND)
            for command in (facts.get("commands") or [])[:_NAMES]
            if isinstance(command, str)
        ],
        "suites": [
            _suite(suite)
            for suite in (suites if isinstance(suites, list) else [])[:_NAMES]
            if isinstance(suite, dict)
        ],
        "more": _count(facts.get("more")),
        "packages": _names(facts.get("packages")),
        "moved": facts.get("moved") is True,
        "output": _text(facts.get("output"), _OUTPUT),
        "added": _names(facts.get("added")),
        "loose": _names(facts.get("loose")),
        "diff": _text(facts.get("diff"), _DIFF),
    }
