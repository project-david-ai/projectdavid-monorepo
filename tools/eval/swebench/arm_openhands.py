"""Arm A of the SWE-bench comparison: OpenHands through Core's OpenAI-compatible route (spec 016
phase 4, evaluation-protocol.md section 1).

OpenHands runs unmodified, from a pinned commit of its benchmarks repository (which pins its
agent SDK), with its default agent and condenser, in the evaluation's own environment. This
driver writes the model configuration and the instance selection, prints the command that runs
the arm, and converts OpenHands' output into the comparison's predictions and records.

    python tools/eval/swebench/arm_openhands.py prepare --list development --out runs/a \\
        --base-url https://<deployment>/v1 --api-key-env PD_EVAL_KEY
    (cd <benchmarks checkout> && <the printed command>)
    python tools/eval/swebench/arm_openhands.py convert --list development --out runs/a \\
        --output <output-dir>/output.jsonl

The configuration file holds the evaluation key: it is written with mode 0600 into the run's
directory, which stays with the operator.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import instance_lists  # noqa: E402
import outcomes as oc  # noqa: E402

#: The model of both arms, through Core's route (evaluation-protocol.md section 1).
MODEL = "openai/bedrock/qwen.qwen3-coder-next"
#: The completion cap of every call, and the managed model's window (research O8).
MAX_OUTPUT_TOKENS = 16_384
CONTEXT_WINDOW = 262_144
DATASET = "princeton-nlp/SWE-bench_Verified"
PREDICTION_NAME = "openhands-via-core"


def llm_config(base_url: str, api_key: str, model: str = MODEL) -> dict[str, Any]:
    """OpenHands' LLM configuration: the model, the route and the same completion cap as arm B."""
    if not base_url.startswith("https://") and not base_url.startswith("http://"):
        raise ValueError("the base URL is the deployment's /v1 address")
    if not api_key:
        raise ValueError("the evaluation key is empty")
    return {
        "model": model,
        "base_url": base_url.rstrip("/"),
        "api_key": api_key,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "max_input_tokens": CONTEXT_WINDOW,
    }


def command(
    config_path: Path, select_path: Path, output_dir: Path, workers: int
) -> list[str]:
    """``swebench-infer`` with the protocol's budgets: 100 iterations, one attempt (the ``pass``
    critic and no critic runs or retries beyond the first), Docker workspaces."""
    return [
        "uv",
        "run",
        "swebench-infer",
        str(config_path),
        "--dataset",
        DATASET,
        "--split",
        "test",
        "--workspace",
        "docker",
        "--max-iterations",
        str(oc.TURN_BUDGET),
        "--n-critic-runs",
        "1",
        "--critic",
        "pass",
        "--max-retries",
        "0",
        "--num-workers",
        str(workers),
        "--select",
        str(select_path),
        "--output-dir",
        str(output_dir),
    ]


def prepare(
    list_name: str, out: Path, base_url: str, api_key: str, workers: int = 4
) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    ids = instance_lists.read_ids(instance_lists.INSTANCES / f"{list_name}.txt")
    select_path = out / "instances.txt"
    select_path.write_text("\n".join(ids) + "\n", encoding="utf-8")
    config_path = out / "llm_config.json"
    descriptor = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(llm_config(base_url, api_key), handle, indent=2)
    return command(config_path, select_path, out / "openhands", workers)


# -- converting OpenHands' output ------------------------------------------------------------


def _timestamps(history: Iterable[Any]) -> list[float]:
    found = []
    for event in history or []:
        if not isinstance(event, dict):
            continue
        value = event.get("timestamp")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            found.append(float(value))
        elif isinstance(value, str):
            try:
                found.append(datetime.fromisoformat(value).timestamp())
            except ValueError:
                continue
    return found


def _finished(history: Iterable[Any]) -> bool:
    """Whether the agent ended the conversation itself (a finish action)."""
    for event in history or []:
        if not isinstance(event, dict):
            continue
        if event.get("tool_name") == "finish":
            return True
        action = event.get("action")
        if isinstance(action, dict) and action.get("kind") == "FinishAction":
            return True
    return False


def record_from_output(line: dict[str, Any], max_iterations: int = oc.TURN_BUDGET):
    """One OpenHands ``EvalOutput`` line as the comparison's patch and record."""
    instance_id = line.get("instance_id")
    if not isinstance(instance_id, str) or not instance_id:
        raise oc.RecordError("an OpenHands output line has no instance_id")
    test_result = line.get("test_result") or {}
    patch = test_result.get("git_patch") if isinstance(test_result, dict) else None
    metrics = line.get("metrics") or {}
    usage = metrics.get("accumulated_token_usage") or {}
    calls = metrics.get("token_usages")
    calls = len(calls) if isinstance(calls, list) else None
    times = _timestamps(line.get("history"))
    wall = (max(times) - min(times)) if len(times) >= 2 else 0.0
    error = line.get("error")
    if error:
        text = str(error)
        run_end = "timeout" if "timed out" in text or "timeout" in text.lower() else "error"
        detail = text.splitlines()[0][:200] if text.strip() else "error"
    elif not _finished(line.get("history")) and calls is not None and calls >= max_iterations:
        run_end, detail = "turn_budget", ""
    else:
        run_end, detail = "finished", ""

    def count(name: str) -> Optional[int]:
        value = usage.get(name) if isinstance(usage, dict) else None
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    record = oc.TaskRecord(
        instance_id=instance_id,
        arm="A",
        run_end=run_end,
        wall_seconds=round(wall, 3),
        model_calls=calls,
        input_tokens=count("prompt_tokens"),
        cached_input_tokens=count("cache_read_tokens"),
        output_tokens=count("completion_tokens"),
        detail=detail,
    )
    return patch or "", record


def convert(output: Path, ids: list[str]):
    """The patches and records of the list's ids; a task that OpenHands did not write is an
    error with no patch."""
    wanted = set(ids)
    patches: dict[str, str] = {}
    records: dict[str, oc.TaskRecord] = {}
    for line in output.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        patch, record = record_from_output(json.loads(line))
        if record.instance_id not in wanted:
            continue
        # The newest line of a task wins (a resumed run appends).
        patches[record.instance_id] = patch
        records[record.instance_id] = record
    for instance_id in ids:
        if instance_id not in records:
            patches[instance_id] = ""
            records[instance_id] = oc.TaskRecord(
                instance_id=instance_id,
                arm="A",
                run_end="error",
                wall_seconds=0.0,
                detail="no output",
            )
    return patches, records


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--list", required=True, choices=("development", "held_out"))
    prep.add_argument("--out", required=True, type=Path)
    prep.add_argument("--base-url", required=True)
    prep.add_argument("--api-key-env", required=True)
    prep.add_argument("--workers", type=int, default=4)
    conv = sub.add_parser("convert")
    conv.add_argument("--list", required=True, choices=("development", "held_out"))
    conv.add_argument("--out", required=True, type=Path)
    conv.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.command == "prepare":
        key = os.environ.get(args.api_key_env, "")
        argv_out = prepare(args.list, args.out, args.base_url, key, args.workers)
        print(" ".join(argv_out))
        return 0
    ids = instance_lists.read_ids(instance_lists.INSTANCES / f"{args.list}.txt")
    patches, records = convert(args.output, ids)
    args.out.mkdir(parents=True, exist_ok=True)
    oc.write_predictions(args.out / "predictions.jsonl", PREDICTION_NAME, patches)
    oc.write_records(args.out / "records.jsonl", [records[i] for i in sorted(records)])
    print(f"{len(records)} tasks converted into {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
