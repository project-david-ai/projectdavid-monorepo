"""Per-task records, predictions and outcomes of the SWE-bench comparison (spec 016 phase 4).

Each arm's driver writes two files for a list:

- ``predictions.jsonl``: what the official harness grades, one line a task with ``instance_id``,
  ``model_name_or_path`` and ``model_patch`` (evaluation-protocol.md section 4);
- ``records.jsonl``: how each task's run ended and what it used, one ``TaskRecord`` a line.

After grading, ``outcome`` gives each task one of the outcomes of section 5. The rule, in order:
a task whose run went over the wall time is ``timeout`` (both arms: a run longer than the limit is
not graded as solved); a resolved patch is ``resolved``; a run that ended early keeps its reason
(``turn_budget``, ``context_exhausted``, ``error``); then ``empty_patch``, ``patch_failed`` (the
harness could not apply the patch or run the tests), and ``unresolved``. A grading failure of the
harness's own environment is ``error``.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Iterable, Optional

#: How a run ended, as a driver records it.
RUN_ENDS = ("finished", "timeout", "turn_budget", "context_exhausted", "error")
#: The outcomes of evaluation-protocol.md section 5, in the order the report shows them.
OUTCOMES = (
    "resolved",
    "unresolved",
    "empty_patch",
    "patch_failed",
    "timeout",
    "turn_budget",
    "context_exhausted",
    "error",
)
#: The wall time of a task (evaluation-protocol.md section 3).
WALL_SECONDS = 3600
#: The model calls of a task (evaluation-protocol.md section 3).
TURN_BUDGET = 100
CONDENSATION_KINDS = ("masked", "summarised", "truncated")


class RecordError(ValueError):
    """A record, prediction or harness report that is not valid."""


def _count(value, name: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RecordError(f"{name} must be a whole number of at least 0")
    return value


@dataclass
class TaskRecord:
    """One task of one arm: how its run ended and what it used. A count that the arm could not
    observe is ``None`` (unknown), never 0."""

    instance_id: str
    arm: str
    run_end: str
    wall_seconds: float
    model_calls: Optional[int] = None
    input_tokens: Optional[int] = None
    cached_input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    condensations: dict = field(default_factory=dict)
    detail: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.instance_id, str) or not self.instance_id:
            raise RecordError("instance_id is required")
        if self.arm not in ("A", "B"):
            raise RecordError("arm must be A or B")
        if self.run_end not in RUN_ENDS:
            raise RecordError(f"run_end must be one of {', '.join(RUN_ENDS)}")
        if (
            isinstance(self.wall_seconds, bool)
            or not isinstance(self.wall_seconds, (int, float))
            or self.wall_seconds < 0
        ):
            raise RecordError("wall_seconds must be a number of at least 0")
        for name in ("model_calls", "input_tokens", "cached_input_tokens", "output_tokens"):
            _count(getattr(self, name), name)
        if (
            self.cached_input_tokens is not None
            and self.input_tokens is not None
            and self.cached_input_tokens > self.input_tokens
        ):
            raise RecordError("cached_input_tokens are part of input_tokens")
        if not isinstance(self.condensations, dict) or set(self.condensations) - set(
            CONDENSATION_KINDS
        ):
            raise RecordError(
                f"condensations may only count {', '.join(CONDENSATION_KINDS)}"
            )
        for kind, value in self.condensations.items():
            _count(value, f"condensations.{kind}")
        if not isinstance(self.detail, str) or len(self.detail) > 200:
            raise RecordError("detail is a short text")


def write_records(path: Path, records: Iterable[TaskRecord]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(asdict(record), sort_keys=True) + "\n")


def read_records(path: Path) -> dict[str, TaskRecord]:
    known = {f.name for f in fields(TaskRecord)}
    records: dict[str, TaskRecord] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        data = json.loads(line)
        if not isinstance(data, dict) or set(data) - known:
            raise RecordError(f"{path.name}:{number} is not a task record")
        record = TaskRecord(**data)
        if record.instance_id in records:
            raise RecordError(f"{path.name}:{number} repeats {record.instance_id}")
        records[record.instance_id] = record
    return records


def normalise_patch(patch: Optional[str]) -> str:
    """The harness reads an empty string as no patch; a patch ends with a newline."""
    if not patch or not patch.strip():
        return ""
    return patch if patch.endswith("\n") else patch + "\n"


def write_predictions(path: Path, model_name: str, patches: dict[str, str]) -> None:
    """The harness's prediction file, one line a task, in id order."""
    if not model_name:
        raise RecordError("model_name_or_path is required")
    with open(path, "w", encoding="utf-8") as handle:
        for instance_id in sorted(patches):
            line = {
                "instance_id": instance_id,
                "model_name_or_path": model_name,
                "model_patch": normalise_patch(patches[instance_id]),
            }
            handle.write(json.dumps(line) + "\n")


def read_predictions(path: Path) -> dict[str, str]:
    patches: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        data = json.loads(line)
        if not isinstance(data, dict) or not isinstance(data.get("instance_id"), str):
            raise RecordError(f"{path.name}:{number} is not a prediction")
        patch = data.get("model_patch")
        if patch is not None and not isinstance(patch, str):
            raise RecordError(f"{path.name}:{number} has a patch that is not text")
        if data["instance_id"] in patches:
            raise RecordError(f"{path.name}:{number} repeats {data['instance_id']}")
        patches[data["instance_id"]] = patch or ""
    return patches


#: The harness report's lists, and what each says about a task.
_GRADES = (
    ("resolved_ids", "resolved"),
    ("unresolved_ids", "unresolved"),
    ("empty_patch_ids", "empty_patch"),
    ("error_ids", "patch_failed"),
)


def read_grading(path: Path) -> dict[str, str]:
    """The official harness's run report (``results.json``, or ``<model>.<run_id>.json`` from
    older releases): each graded task's grade. A task that the harness lists as a failure of its
    own environment (``infra_failure_ids``) is ``error``, to be graded again."""
    report = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or "resolved_ids" not in report:
        raise RecordError(f"{path.name} is not a report of the official harness")
    grades: dict[str, str] = {}
    for key, grade in _GRADES:
        for instance_id in report.get(key) or []:
            if instance_id in grades and grades[instance_id] != grade:
                raise RecordError(f"{path.name} grades {instance_id} twice")
            grades[instance_id] = grade
    for instance_id in report.get("infra_failure_ids") or []:
        grades[instance_id] = "error"
    return grades


def outcome(record: Optional[TaskRecord], grade: Optional[str], patch: str) -> str:
    """One task's outcome (the rule in this module's docstring)."""
    if record is None:
        return "error"
    if record.run_end == "timeout" or record.wall_seconds > WALL_SECONDS:
        return "timeout"
    if grade == "resolved":
        return "resolved"
    if record.run_end != "finished":
        return record.run_end
    if not normalise_patch(patch):
        return "empty_patch"
    if grade in ("patch_failed", "unresolved", "error"):
        return grade
    if grade == "empty_patch":
        return "empty_patch"
    return "error"


def outcomes(
    ids: list[str],
    records: dict[str, TaskRecord],
    grades: dict[str, str],
    patches: dict[str, str],
) -> dict[str, str]:
    return {
        instance_id: outcome(
            records.get(instance_id),
            grades.get(instance_id),
            patches.get(instance_id, ""),
        )
        for instance_id in ids
    }
