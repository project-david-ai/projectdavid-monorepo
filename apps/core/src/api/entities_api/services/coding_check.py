"""The end of a coding Run that may have changed its workspace (spec 016, contracts/work-check.md).

The platform runs nothing of the project then. It asks the sandbox what was changed, has the change
read once (``coding_review``, INV-COD-55), and tells the owner below the reply which new files a
download of the work would leave out. Whether the work holds is for the tests that the Run's own
model is asked to run (``coding_tool.tests_rule``), and for the owner to judge.

Here is what Core reads from the Run's stored Actions for that, so that a new worker goes on as the
last one did, and the next Run of the thread where one ended without completing (INV-COD-41).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, List, Mapping, Optional

from projectdavid_common.validation import StatusEnum

from src.api.entities_api.harness.recorder import status_text
from src.api.entities_api.services import coding_tool

#: The operations of the platform's calls, as their Actions keep them: what the Run changed, and
#: the one reading of the change.
PLAN = coding_tool.PLAN_CHECK
RUN = coding_tool.CHECK
#: The outcomes of a call that was not carried out. A call whose outcome nobody knows counts as one
#: that may have changed the workspace.
NEVER_RAN = ("refused", "declined", "expired")
#: How many left-out files are named; the others are counted.
SHOWN = 5


@dataclass(frozen=True)
class Past:
    """What the stored Actions say of the Run, and of the Runs before it."""

    #: A call that can change the workspace was made: without one there is nothing to look at.
    worked: bool = False
    #: The first Run since the last one that completed that made such a call: its work is looked
    #: at with this one's.
    from_run: Optional[str] = None
    #: The change of this Run was read once: it is not read again.
    reviewed: bool = False


def past(run_id: str) -> Past:
    """What was done so far, from the stored Actions."""
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.models.models import Run

    with SessionLocal() as db:
        run, found = db.get(Run, run_id), Past()
        for earlier in _open_before(db, run) if run is not None else ():
            if _after_calls(db, earlier.id, Past()).worked:
                found = replace(found, from_run=earlier.id)
                break
        return _after_calls(db, run_id, found)


def _open_before(db: Any, run: Any) -> List[Any]:
    """The Runs of the thread, the oldest first, that could change its workspace and that came after
    the last one that ended as completed: that one's work was looked at when it ended. The others
    have all ended, for a thread has one Run at a time."""
    from src.api.entities_api.models.models import Run

    before = (
        db.query(Run.id)
        .filter(
            Run.user_id == run.user_id,
            Run.thread_id == run.thread_id,
            Run.id != run.id,
        )
        .order_by(Run.created_at.desc())
    )
    left: List[Any] = []
    for (earlier_id,) in before.all():
        earlier = db.get(Run, earlier_id)
        declared = coding_tool.run_declaration(earlier) or {}
        if declared.get("mode") not in coding_tool.WRITE_MODES:
            continue
        if status_text(earlier.status) == StatusEnum.completed.value:
            break
        left.append(earlier)
    return left[::-1]


def _after_calls(db: Any, run_id: str, found: Past) -> Past:
    """What the Run's own calls add to what was before it."""
    from src.api.entities_api.models.models import Action

    rows = (
        db.query(Action.function_args, Action.result)
        .filter(
            Action.run_id == run_id,
            Action.tool_name.in_(coding_tool.CODING_TOOL_NAMES),
        )
        .order_by(Action.turn_index, Action.triggered_at)
        .all()
    )
    for arguments, result in rows:
        operation = arguments.get("operation") if isinstance(arguments, dict) else None
        facts = result if isinstance(result, dict) else {}
        if operation == RUN:
            # the platform's own call: the reading of the change, or in a thread of an earlier
            # release its run of the tests, neither of which changes the work
            if arguments.get("review") is True:
                found = replace(found, reviewed=True)
        elif operation != "view" and facts.get("outcome") not in NEVER_RAN:
            found = replace(found, worked=True)
    return found


def left_out_line(plan: Mapping[str, Any]) -> str:
    """What the owner reads below the reply: the new files of code, or of how tests run, that a
    ``.gitignore`` leaves out of a download of the work; "" where there are none."""
    names = [str(name).replace("`", "'") for name in plan.get("ignored") or ()]
    if not names:
        return ""
    said = ", ".join(f"`{name}`" for name in names[:SHOWN])
    if len(names) > SHOWN:
        said += f" and {len(names) - SHOWN:,} more"
    return (
        "A download of this work leaves out these files, which `.gitignore` covers: "
        f"{said}."
    )
