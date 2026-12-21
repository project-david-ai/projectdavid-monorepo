"""Arm B of the SWE-bench comparison: Core's own coding agent (spec 016 phase 4,
evaluation-protocol.md section 1).

For each task: an Assistant in Agent Mode with the coding tool in build mode and the task's
environment (environment_roots.py), a thread whose workspace is the task's ``/testbed`` (taken
from its image, with its build outputs and without ``.git``), the problem statement as the only
user message, and a Run that the driver streams. The driver stops the Run at the protocol's
limits (60 minutes, 100 model calls of the agent; a summary call of the condensation is not one
of them) by cancelling it, reads how it ended from the Run's harness progress, its tokens from
the usage route and its condensations from the Run's ledger events, and takes the workspace's
diff. The prediction is that diff applied to the task's ``/testbed`` and read back with git
against the base commit, as OpenHands' harness reads its own (``git add -A`` honours the
repository's ignore rules, so caches the agent's commands made are left out).

    python tools/eval/swebench/arm_core.py --list development --out runs/b \\
        --dataset-file swe-bench-verified.jsonl [--offset 0 --count 10]

The SDK reads ``PROJECT_DAVID_BASE_URL`` and ``PROJECT_DAVID_API_KEY`` (the evaluation account's
key). The dataset file is the operator's export of SWE-bench Verified (JSON lines with
``instance_id``, ``problem_statement`` and ``base_commit``); nothing of it is stored here.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess  # nosec B404 - docker and git run with fixed argument lists, never a shell
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import environment_roots  # noqa: E402
import instance_lists  # noqa: E402
import outcomes as oc  # noqa: E402

#: The model of both arms, Core's managed id (evaluation-protocol.md section 1).
MODEL = "bedrock/qwen.qwen3-coder-next"
MAX_TOKENS = 16_384
PREDICTION_NAME = "projectdavid-coding-agent"
#: The Assistant's instructions; tuned on the development list only (section 2).
INSTRUCTIONS = (Path(__file__).resolve().parent / "prompts" / "arm_b.md").read_text(
    encoding="utf-8"
)
#: The most a workspace may hold; the deployment's CODING_WORKSPACE_BYTES must allow it.
WORKSPACE_BYTES = 4 * 1024**3


@dataclass(frozen=True)
class Task:
    instance_id: str
    problem_statement: str
    base_commit: str


@dataclass(frozen=True)
class Limits:
    wall_seconds: float = oc.WALL_SECONDS
    turn_budget: int = oc.TURN_BUDGET
    poll_seconds: float = 5.0
    #: How long the stream may take to end once the Run was cancelled.
    grace_seconds: float = 120.0


class CoreApi:
    """What the driver needs from a deployment, through the SDK."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def create_assistant(self, environment: str) -> str:
        assistant = self.client.assistants.create_assistant(
            model=MODEL,
            name=f"swebench {environment}",
            instructions=INSTRUCTIONS,
            tools=[{"type": "coding", "mode": "build", "environment": environment}],
            max_tokens=MAX_TOKENS,
            agent_mode=True,
        )
        return assistant.id

    def delete_assistant(self, assistant_id: str) -> None:
        self.client.assistants.delete_assistant(assistant_id)

    def create_thread(self) -> str:
        return self.client.threads.create_thread().id

    def upload_workspace(self, thread_id: str, directory: Path) -> None:
        self.client.workspaces.upload_directory(
            thread_id,
            str(directory),
            include_ignored=True,
            include_git=False,
            max_bytes=WORKSPACE_BYTES,
        )

    def add_message(self, thread_id: str, assistant_id: str, text: str) -> str:
        return self.client.messages.create_message(
            thread_id=thread_id, role="user", content=text, assistant_id=assistant_id
        ).id

    def create_run(self, thread_id: str, assistant_id: str) -> str:
        return self.client.runs.create_run(
            assistant_id=assistant_id, thread_id=thread_id
        ).id

    def stream(self, thread_id: str, assistant_id: str, message_id: str, run_id: str):
        stream = self.client.synchronous_inference_stream
        stream.setup(
            thread_id=thread_id,
            assistant_id=assistant_id,
            message_id=message_id,
            run_id=run_id,
        )
        # A long command can be quiet for minutes; a stream that times out ends the Run.
        return stream.stream_events(model=MODEL, timeout_per_chunk=900.0)

    def progress(self, run_id: str) -> dict:
        response = self.client.runs.client.get(f"/v1/runs/{run_id}/harness")
        response.raise_for_status()
        return response.json()

    def cancel(self, run_id: str) -> None:
        self.client.runs.cancel_run(run_id)

    def workspace_diff(self, thread_id: str) -> str:
        return self.client.workspaces.download_diff(thread_id)

    def delete_workspace(self, thread_id: str) -> None:
        self.client.workspaces.delete(thread_id)

    def usage(self, run_id: str) -> dict:
        summary = self.client.usage.summary(run_id=run_id)
        return {
            "attempts": summary.attempt_count,
            "input_tokens": summary.input_tokens,
            "cached_input_tokens": summary.cached_input_tokens,
            "output_tokens": summary.output_tokens,
        }

    def event_types(self, run_id: str) -> list[str]:
        types: list[str] = []
        after = None
        while True:
            page = self.client.runs.list_execution_events(run_id, limit=100, after=after)
            types += [item.event_type for item in page.data]
            if not page.has_more or page.next_cursor is None:
                return types
            after = page.next_cursor


#: The ledger events of a condensation (spec 016 phase 3) and their kinds in a record.
CONDENSATION_EVENTS = {
    "context_masked": "masked",
    "context_summarised": "summarised",
    "context_truncated": "truncated",
}


def run_end(progress: dict, stopped: Optional[str]) -> str:
    """How the Run ended: the driver's own stop, else the Run's status and reason code."""
    if stopped:
        return stopped
    status = progress.get("status")
    if status == "completed":
        return "finished"
    reason = ((progress.get("failure") or {}).get("reason_code")) or ""
    if reason == "context_exhausted":
        return "context_exhausted"
    if reason == "max_turns":
        return "turn_budget"
    return "error"


def run_task(
    api: CoreApi,
    task: Task,
    testbed: Path,
    limits: Limits = Limits(),
    clock: Callable[[], float] = time.monotonic,
    normalise: Optional[Callable[[Path, str, str], str]] = None,
) -> tuple[str, oc.TaskRecord]:
    """One task end to end: its prediction's patch and its record."""
    normalise = normalise or patch_from_workspace_diff
    started = clock()
    environment = environment_roots.environment_name(task.instance_id)
    assistant_id = api.create_assistant(environment)
    thread_id = None
    try:
        thread_id = api.create_thread()
        api.upload_workspace(thread_id, testbed)
        message_id = api.add_message(thread_id, assistant_id, task.problem_statement)
        run_id = api.create_run(thread_id, assistant_id)
        finished = threading.Event()
        failures: list[str] = []

        def consume() -> None:
            try:
                for _ in api.stream(thread_id, assistant_id, message_id, run_id):
                    pass
            except Exception as error:  # the Run's own end is read from its progress
                failures.append(type(error).__name__)
            finally:
                finished.set()

        threading.Thread(target=consume, daemon=True).start()
        stopped = None
        while not finished.wait(limits.poll_seconds):
            if clock() - started >= limits.wall_seconds:
                stopped = "timeout"
            elif int(api.progress(run_id).get("turn") or 0) >= limits.turn_budget:
                stopped = "turn_budget"
            if stopped:
                api.cancel(run_id)
                finished.wait(limits.grace_seconds)
                break
        wall = clock() - started
        end = run_end(api.progress(run_id), stopped)
        diff = api.workspace_diff(thread_id)
        patch = normalise(testbed, diff, task.base_commit) if diff.strip() else ""
        usage = api.usage(run_id)
        kinds = [CONDENSATION_EVENTS.get(t) for t in api.event_types(run_id)]
        record = oc.TaskRecord(
            instance_id=task.instance_id,
            arm="B",
            run_end=end,
            wall_seconds=round(wall, 3),
            model_calls=usage.get("attempts"),
            input_tokens=usage.get("input_tokens"),
            cached_input_tokens=usage.get("cached_input_tokens"),
            output_tokens=usage.get("output_tokens"),
            condensations={
                kind: kinds.count(kind) for kind in oc.CONDENSATION_KINDS
            },
            detail=(f"stream: {failures[0]}" if failures else ""),
        )
        return patch, record
    finally:
        if thread_id is not None:
            try:
                api.delete_workspace(thread_id)
            except Exception:  # nosec B110 - cleanup only; the record is already made
                pass
        try:
            api.delete_assistant(assistant_id)
        except Exception:  # nosec B110 - cleanup only
            pass


# -- the task's repository ---------------------------------------------------------------------


def _git(directory: Path, *args: str, stdin: Optional[str] = None) -> str:
    return subprocess.run(  # nosec B603 B607
        ["git", "-C", str(directory), *args],
        input=stdin,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def patch_from_workspace_diff(testbed: Path, diff: str, base_commit: str) -> str:
    """The workspace's diff applied to a copy of the task's ``/testbed`` and read back with git
    against the base commit, as OpenHands' harness reads its own."""
    with tempfile.TemporaryDirectory(prefix="swebench-patch-") as scratch:
        copy = Path(scratch) / "testbed"
        shutil.copytree(testbed, copy, symlinks=True)
        _git(copy, "apply", "--binary", "--whitespace=nowarn", "-", stdin=diff)
        _git(copy, "add", "-A")
        return _git(copy, "diff", "--no-color", "--cached", base_commit)


def copy_testbed(image: str, destination: Path) -> Path:
    """The image's ``/testbed`` (with ``.git`` and the build outputs) in ``destination``."""
    created = subprocess.run(  # nosec B603 B607
        ["docker", "create", image, "/bin/true"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    try:
        subprocess.run(  # nosec B603 B607
            ["docker", "cp", f"{created}:/testbed", str(destination)],
            check=True,
            capture_output=True,
        )
    finally:
        subprocess.run(  # nosec B603 B607
            ["docker", "rm", "-f", created], check=False, capture_output=True
        )
    return destination


def read_tasks(path: Path, ids: Iterable[str]) -> dict[str, Task]:
    wanted = set(ids)
    tasks: dict[str, Task] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("instance_id") in wanted:
            tasks[row["instance_id"]] = Task(
                row["instance_id"], row["problem_statement"], row["base_commit"]
            )
    missing = wanted - set(tasks)
    if missing:
        raise SystemExit(f"the dataset file lacks {len(missing)} of the list's tasks")
    return tasks


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", required=True, choices=("development", "held_out"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--dataset-file", required=True, type=Path)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--count", type=int)
    parser.add_argument("--image-template", default=environment_roots.IMAGE_TEMPLATE)
    args = parser.parse_args(argv)
    from projectdavid import Entity  # the SDK, installed in the evaluation's environment

    ids = instance_lists.read_ids(instance_lists.INSTANCES / f"{args.list}.txt")
    ids = ids[args.offset : None if args.count is None else args.offset + args.count]
    tasks = read_tasks(args.dataset_file, ids)
    api = CoreApi(
        Entity(
            base_url=os.environ["PROJECT_DAVID_BASE_URL"],
            api_key=os.environ["PROJECT_DAVID_API_KEY"],
        )
    )
    args.out.mkdir(parents=True, exist_ok=True)
    records_path = args.out / "records.jsonl"
    patches_path = args.out / "patches.jsonl"
    done = oc.read_records(records_path) if records_path.exists() else {}
    for instance_id in ids:
        if instance_id in done:
            continue
        with tempfile.TemporaryDirectory(prefix="swebench-testbed-") as scratch:
            image = environment_roots.image_name(instance_id, args.image_template)
            testbed = copy_testbed(image, Path(scratch) / "testbed")
            patch, record = run_task(api, tasks[instance_id], testbed)
        with open(patches_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"instance_id": instance_id, "patch": patch}) + "\n")
        with open(records_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record.__dict__, sort_keys=True) + "\n")
        print(f"{instance_id}: {record.run_end} in {record.wall_seconds:.0f} s")
    patches = {}
    for line in patches_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            patches[row["instance_id"]] = row["patch"]
    oc.write_predictions(args.out / "predictions.jsonl", PREDICTION_NAME, patches)
    return 0


if __name__ == "__main__":
    sys.exit(main())
