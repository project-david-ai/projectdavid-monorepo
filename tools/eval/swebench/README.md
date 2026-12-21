# The SWE-bench comparison (spec 016, phase 4)

A measurement for the maintainer, not a rule of the platform: on the same model and budgets, does
Core's coding agent (arm B) resolve as many SWE-bench Verified tasks as OpenHands through Core's
route (arm A), and at what cost? The protocol is
[`specs/016-coding-agent/contracts/evaluation-protocol.md`](../../../specs/016-coding-agent/contracts/evaluation-protocol.md);
the choices made while building this tooling are research D68 to D72. Nothing here runs in CI except
the tests of its pure parts (`tools/tests/test_swebench_eval.py`); a run costs money and needs
Docker and a large disk.

| File | What it does |
|---|---|
| `instances/verified.txt` | the 500 task ids of SWE-bench Verified (research O32); ids only |
| `instances/development.txt`, `held_out.txt`, `lists.json` | the 50 and 100 ids drawn once with the recorded seed (`instance_lists.py check`) |
| `arm_openhands.py` | arm A: writes OpenHands' model configuration and selection, prints the command, converts its output |
| `environment_roots.py` | arm B: exports each task's image to an environment root and writes `CODING_ENVIRONMENTS` |
| `arm_core.py` | arm B: runs each task as a coding Run through the SDK, within the limits |
| `outcomes.py` | records, predictions, the harness's report and each task's outcome |
| `comparison_report.py` | the numbers-only report: rates with intervals, paired test, tokens, cost |
| `prompts/arm_b.md` | arm B's instructions (tuned on the development list only) |

## What a run needs

- An x86_64 machine for the harness and arm A with Docker, at least 120 GB of free disk, 16 GB of
  memory and 8 cores; Python 3.11 with `swebench` and a pinned checkout of `OpenHands/benchmarks`
  (both MIT, installed in the evaluation's own environment, never in a package of this repository).
- A deployment of Core with phase 1 (the route) and phases 2a and 3 (coding Runs), an evaluation
  account and its key, and the managed model `bedrock/qwen.qwen3-coder-next`. Both arms run without
  network beyond the model (arm B's sessions keep the `none` level).
- For arm B, the sandbox service's host: Docker to export the images, room for the roots of one
  batch (an exported image takes about what the image takes), and `CODING_WORKSPACE_BYTES` of at
  least 4 GiB (a task's `/testbed` with its build outputs).
- A JSON-lines export of SWE-bench Verified (`instance_id`, `problem_statement`, `base_commit`),
  made by the operator from the dataset; it is not stored here.

## Steps

1. `python tools/eval/swebench/instance_lists.py check` — the lists are the recorded draw.
2. Arm A:
   ```bash
   python tools/eval/swebench/arm_openhands.py prepare --list development --out runs/a \
       --base-url https://<deployment>/v1 --api-key-env PD_EVAL_KEY
   (cd <benchmarks checkout> && <the printed command>)
   python tools/eval/swebench/arm_openhands.py convert --list development --out runs/a \
       --output runs/a/openhands/<run>/output.jsonl
   ```
3. Arm B, in batches that the disk allows (the sandbox service reads `CODING_ENVIRONMENTS` when it
   starts, so it is restarted between batches):
   ```bash
   sudo python tools/eval/swebench/environment_roots.py prepare --list development \
       --roots /srv/coding-roots --env-out environments.json --offset 0 --count 10
   # set CODING_ENVIRONMENTS to the file's content for the sandbox service, mount /srv/coding-roots
   # read-only at the same path in it, and restart it
   PROJECT_DAVID_BASE_URL=https://<deployment> PROJECT_DAVID_API_KEY=... \
   python tools/eval/swebench/arm_core.py --list development --out runs/b \
       --dataset-file verified.jsonl --offset 0 --count 10
   sudo python tools/eval/swebench/environment_roots.py remove --list development \
       --roots /srv/coding-roots --offset 0 --count 10
   ```
   `arm_core.py` appends to `runs/b/records.jsonl` and skips tasks already recorded, so a batch can
   be run again after a failure.
4. Grade each arm with the official harness and copy its report into the arm's directory:
   ```bash
   python -m swebench.harness.run_evaluation --dataset_name SWE-bench/SWE-bench_Verified \
       --predictions_path runs/a/predictions.jsonl --max_workers 8 --run_id arm-a-<date>
   cp <the run's results.json> runs/a/grading.json
   ```
   Check the setup first with `--predictions_path gold` on a few tasks.
5. The report, with the operator's price table (never committed):
   ```bash
   python tools/eval/swebench/comparison_report.py --list development \
       --arm A=runs/a --arm B=runs/b --prices prices.json \
       --setting "OpenHands benchmarks=<commit>" --setting "Core=<commit>" --out report.md
   ```
6. Tune arm B (its instructions, settings and condensation thresholds) on the development list
   only; then run the held-out list once and commit its report, numbers only, under
   `specs/016-coding-agent/evaluation/`. Trajectories and logs stay with the operator.
