"""The numbers-only report of the SWE-bench comparison (spec 016 phase 4, evaluation-protocol.md
section 5).

Inputs, for each arm and one list: the list's ids, the arm's ``records.jsonl`` and
``predictions.jsonl`` (outcomes.py), the official harness's run report, and a price table that the
operator supplies when the report is made (prices are never stored in the repository):

    {"currency": "USD", "per_million": {"input": 0.0, "cached_input": 0.0, "output": 0.0}}

Per arm: the resolve rate with a 95% Wilson interval, the outcome counts, the mean tokens, model
calls and cost per task, and the cost per resolved task. Between the arms, on the same ids:
McNemar's exact test on the paired outcomes and the difference in resolve rate (B less A) with
Newcombe's hybrid score interval for paired proportions (method 10 of his 1998 paper).

    python tools/eval/swebench/comparison_report.py --list held_out \\
        --arm A=runs/a --arm B=runs/b --prices prices.json --out report.md

Each arm's directory holds ``records.jsonl``, ``predictions.jsonl`` and ``grading.json`` (the
harness's report, copied).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import instance_lists  # noqa: E402
import outcomes as oc  # noqa: E402

#: The two-sided 95% normal quantile.
Z95 = 1.959963984540054


class ReportError(ValueError):
    """Inputs that cannot make a report."""


# -- statistics ------------------------------------------------------------------------------


def wilson(successes: int, total: int, z: float = Z95) -> tuple[float, float]:
    """The Wilson score interval of a proportion."""
    if total <= 0 or not 0 <= successes <= total:
        raise ReportError("a proportion needs 0 <= successes <= total and total > 0")
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    half = (
        z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    )
    return max(0.0, centre - half), min(1.0, centre + half)


def mcnemar_exact(only_first: int, only_second: int) -> float:
    """Two-sided exact McNemar p-value from the discordant pairs (a binomial test at 1/2)."""
    if only_first < 0 or only_second < 0:
        raise ReportError("discordant counts are at least 0")
    n = only_first + only_second
    if n == 0:
        return 1.0
    k = min(only_first, only_second)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


def paired_difference(
    both: int, only_first: int, only_second: int, neither: int, z: float = Z95
) -> tuple[float, float, float]:
    """The difference p_first - p_second of paired proportions and Newcombe's hybrid score
    interval (Newcombe 1998, Statistics in Medicine 17:2635, method 10)."""
    counts = (both, only_first, only_second, neither)
    if any(c < 0 for c in counts) or sum(counts) == 0:
        raise ReportError("paired counts are at least 0 and not all 0")
    n = sum(counts)
    first, second = both + only_first, both + only_second
    p1, p2 = first / n, second / n
    l1, u1 = wilson(first, n, z)
    l2, u2 = wilson(second, n, z)
    margins = (first, n - first, second, n - second)
    if 0 in margins:
        phi = 0.0
    else:
        phi = (both * neither - only_first * only_second) / math.sqrt(
            math.prod(margins)
        )
    difference = p1 - p2
    lower = math.sqrt(
        max(0.0, (p1 - l1) ** 2 - 2 * phi * (p1 - l1) * (u2 - p2) + (u2 - p2) ** 2)
    )
    upper = math.sqrt(
        max(0.0, (u1 - p1) ** 2 - 2 * phi * (u1 - p1) * (p2 - l2) + (p2 - l2) ** 2)
    )
    return difference, max(-1.0, difference - lower), min(1.0, difference + upper)


# -- one arm ---------------------------------------------------------------------------------


@dataclass
class Prices:
    currency: str
    input: float
    cached_input: float
    output: float

    @classmethod
    def read(cls, path: Path) -> "Prices":
        data = json.loads(path.read_text(encoding="utf-8"))
        rates = data.get("per_million") if isinstance(data, dict) else None
        if not isinstance(rates, dict) or set(rates) != {
            "input",
            "cached_input",
            "output",
        }:
            raise ReportError(
                "the price table needs per_million input, cached_input and output"
            )
        for value in rates.values():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ReportError("a price is a number of at least 0")
        currency = data.get("currency")
        if not isinstance(currency, str) or not currency:
            raise ReportError("the price table names its currency")
        return cls(currency, rates["input"], rates["cached_input"], rates["output"])

    def cost(self, record: oc.TaskRecord) -> Optional[float]:
        """A task's cost, or None when a count it needs is unknown."""
        if record.input_tokens is None or record.output_tokens is None:
            return None
        cached = record.cached_input_tokens or 0
        return (
            (record.input_tokens - cached) * self.input
            + cached * self.cached_input
            + record.output_tokens * self.output
        ) / 1_000_000


@dataclass
class Arm:
    name: str
    outcomes: dict[str, str]
    records: dict[str, oc.TaskRecord]

    @classmethod
    def read(cls, name: str, directory: Path, ids: list[str]) -> "Arm":
        records = oc.read_records(directory / "records.jsonl")
        for record in records.values():
            if record.arm != name:
                raise ReportError(f"{directory} holds a record of arm {record.arm}")
        patches = oc.read_predictions(directory / "predictions.jsonl")
        grades = oc.read_grading(directory / "grading.json")
        return cls(name, oc.outcomes(ids, records, grades, patches), records)

    def resolved(self) -> set[str]:
        return {i for i, outcome in self.outcomes.items() if outcome == "resolved"}

    def summary(self, prices: Prices) -> dict:
        ids = sorted(self.outcomes)
        n = len(ids)
        resolved = len(self.resolved())
        low, high = wilson(resolved, n)
        tasks = [self.records[i] for i in ids if i in self.records]

        def mean(values):
            known = [v for v in values if v is not None]
            return (sum(known) / len(known), len(known)) if known else (None, 0)

        costs = [prices.cost(record) for record in tasks]
        known_costs = [c for c in costs if c is not None]
        total_cost = sum(known_costs) if len(known_costs) == n else None
        condensations = {
            kind: sum((r.condensations or {}).get(kind) or 0 for r in tasks)
            for kind in oc.CONDENSATION_KINDS
        }
        return {
            "tasks": n,
            "resolved": resolved,
            "resolve_rate": resolved / n,
            "interval": (low, high),
            "outcomes": {
                name: sum(1 for o in self.outcomes.values() if o == name)
                for name in oc.OUTCOMES
            },
            "mean_input_tokens": mean(r.input_tokens for r in tasks),
            "mean_cached_input_tokens": mean(r.cached_input_tokens for r in tasks),
            "mean_output_tokens": mean(r.output_tokens for r in tasks),
            "mean_model_calls": mean(r.model_calls for r in tasks),
            "mean_wall_seconds": mean(r.wall_seconds for r in tasks),
            "mean_cost": (total_cost / n) if total_cost is not None else None,
            "cost_per_resolved": (
                total_cost / resolved
                if total_cost is not None and resolved
                else None
            ),
            "condensations": condensations,
            "tasks_with_known_cost": len(known_costs),
        }


def comparison(first: Arm, second: Arm) -> dict:
    """Arm ``second`` against arm ``first`` on the same ids (the difference is second less
    first)."""
    if set(first.outcomes) != set(second.outcomes):
        raise ReportError("the arms were not run on the same ids")
    a, b = first.resolved(), second.resolved()
    ids = set(first.outcomes)
    both, only_a, only_b = len(a & b), len(a - b), len(b - a)
    neither = len(ids) - both - only_a - only_b
    difference, low, high = paired_difference(both, only_b, only_a, neither)
    return {
        "both": both,
        "only_first": only_a,
        "only_second": only_b,
        "neither": neither,
        "difference": difference,
        "interval": (low, high),
        "mcnemar_p": mcnemar_exact(only_a, only_b),
    }


# -- the report ------------------------------------------------------------------------------


def _number(value, digits: int = 0) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, tuple):
        value = value[0]
        if value is None:
            return "unknown"
    return f"{value:,.{digits}f}"


def _money(value, currency: str) -> str:
    return "unknown" if value is None else f"{value:,.4f} {currency}"


def render(
    list_name: str, arms: list[Arm], prices: Prices, settings: dict[str, str]
) -> str:
    summaries = {arm.name: arm.summary(prices) for arm in arms}
    names = [arm.name for arm in arms]
    lines = [
        f"# SWE-bench comparison: {list_name} list",
        "",
        "Numbers only (spec 016, contracts/evaluation-protocol.md). Arm A: OpenHands through "
        "Core's route. Arm B: Core's coding agent. Prices are the operator's, supplied when the "
        "report was made.",
        "",
    ]
    if settings:
        lines += ["| Setting | Value |", "|---|---|"]
        lines += [f"| {key} | {value} |" for key, value in sorted(settings.items())]
        lines.append("")
    header = "| Measure | " + " | ".join(f"Arm {n}" for n in names) + " |"
    lines += [header, "|---|" + "---|" * len(names)]

    def row(label, render_value):
        lines.append(
            f"| {label} | "
            + " | ".join(render_value(summaries[n]) for n in names)
            + " |"
        )

    row("tasks", lambda s: str(s["tasks"]))
    row("resolved", lambda s: str(s["resolved"]))
    row(
        "resolve rate (95% Wilson interval)",
        lambda s: f"{s['resolve_rate']:.1%} ({s['interval'][0]:.1%} to {s['interval'][1]:.1%})",
    )
    for outcome in oc.OUTCOMES[1:]:
        row(f"outcome: {outcome}", lambda s, o=outcome: str(s["outcomes"][o]))
    row("mean input tokens", lambda s: _number(s["mean_input_tokens"]))
    row("mean cached input tokens", lambda s: _number(s["mean_cached_input_tokens"]))
    row("mean output tokens", lambda s: _number(s["mean_output_tokens"]))
    row("mean model calls", lambda s: _number(s["mean_model_calls"], 1))
    row("mean wall time (s)", lambda s: _number(s["mean_wall_seconds"]))
    row("mean cost per task", lambda s: _money(s["mean_cost"], prices.currency))
    row("cost per resolved task", lambda s: _money(s["cost_per_resolved"], prices.currency))
    for kind in oc.CONDENSATION_KINDS:
        row(f"condensations: {kind}", lambda s, k=kind: str(s["condensations"][k]))
    lines.append("")
    if len(arms) == 2:
        paired = comparison(arms[0], arms[1])
        first, second = names
        lines += [
            f"Paired, on the same {summaries[first]['tasks']} ids: both resolved "
            f"{paired['both']}, only arm {first} {paired['only_first']}, only arm {second} "
            f"{paired['only_second']}, neither {paired['neither']}. Difference in resolve "
            f"rate (arm {second} less arm {first}): {paired['difference']:+.1%} (95% interval "
            f"{paired['interval'][0]:+.1%} to {paired['interval'][1]:+.1%}, Newcombe's hybrid "
            f"score). McNemar's exact test: p = {paired['mcnemar_p']:.3f}.",
            "",
        ]
        cost_first = summaries[first]["cost_per_resolved"]
        cost_second = summaries[second]["cost_per_resolved"]
        if cost_first and cost_second is not None:
            lines += [
                f"Cost per resolved task, arm {second} over arm {first}: "
                f"{cost_second / cost_first:.2f} times.",
                "",
            ]
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", required=True, choices=("development", "held_out"))
    parser.add_argument("--arm", action="append", required=True, metavar="NAME=DIRECTORY")
    parser.add_argument("--prices", required=True, type=Path)
    parser.add_argument(
        "--setting",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="a line of the settings table (versions, model, deployment commit)",
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    ids = instance_lists.read_ids(instance_lists.INSTANCES / f"{args.list}.txt")
    arms = []
    for item in args.arm:
        name, _, directory = item.partition("=")
        if name not in ("A", "B") or not directory:
            parser.error("--arm takes A=DIRECTORY or B=DIRECTORY")
        arms.append(Arm.read(name, Path(directory), ids))
    if len({arm.name for arm in arms}) != len(arms):
        parser.error("each arm once")
    arms.sort(key=lambda arm: arm.name)
    settings = {}
    for item in args.setting:
        key, _, value = item.partition("=")
        if not key or not value:
            parser.error("--setting takes NAME=VALUE")
        settings[key] = value
    text = render(args.list, arms, Prices.read(args.prices), settings)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
