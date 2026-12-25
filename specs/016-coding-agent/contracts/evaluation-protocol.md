# Contract: the SWE-bench comparison (phase 4)

The tooling is built (phase 4, T042, `tools/eval/swebench/`); the runs and the report are the
operator's step (T043). The comparison answers one question: on the same model and budgets, does
Core's own coding agent resolve as many real tasks as an established open-source agent, and at what
cost? It is a measurement for the maintainer, not a rule of the platform, so it has no invariant and
does not run in CI (it costs money and needs Docker and a large disk); only the tests of the
tooling's pure parts do. How each condition below is enforced in each arm is research D68 to D72.

## 1. Arms

| Arm | Agent | Model access |
|---|---|---|
| A | OpenHands, a pinned release, its default agent and default condenser, unmodified | Core's route (phase 1): custom model `openai/bedrock/qwen.qwen3-coder-next`, base URL of the deployment, a key of the evaluation account |
| B | Core's coding agent: an Assistant in Agent Mode with `{"type": "coding", "mode": "build", "environment": "<instance root>"}` | Core's managed path for Runs |

Both arms use Qwen3 Coder Next (the default coding model until 2026-12-23, research M23); a second
pass with GPT-OSS 120B is optional. Versions, settings and the deployment's commit are written into
the report.

## 2. Tasks

- SWE-bench Verified (500 tasks). A development list of 50 task ids and a disjoint held-out list of
  100, drawn once with a recorded seed and stratified by repository, are committed under
  `tools/eval/swebench/instances/` with the population they were drawn from (research O32, D68).
  Only ids are committed, no dataset content (the dataset's own terms are checked before anything
  else is stored).
- Arm B is tuned (prompts, settings, condensation thresholds) on the development list only; the
  held-out list is run once per compared version.
- Each task's text is its problem statement, with no hints and no test names, for both arms.

## 3. Same conditions for both arms

| Condition | Value (accepted on 2026-12-17; research M10) |
|---|---|
| model and completion cap | Qwen3 Coder Next, 16,384 tokens per call |
| turn budget per task | 100 model calls of the agent (a condensation's summary call is not one) |
| wall time per task | 60 minutes |
| attempts per task | 1 (pass@1) |
| network | none beyond what the arm needs to reach the model (arm A's runtime is started without outside network; arm B's sessions use the `none` level) |
| environment | the task's own SWE-bench image: arm A runs in it as OpenHands' runtime; arm B mounts it as an environment root with the workspace at `/testbed`, seeded from the image's `/testbed` |
| result | the diff of `/testbed` against the task's base commit |

## 4. Grading

The official harness grades each arm's predictions offline:

```text
python -m swebench.harness.run_evaluation \
  --dataset_name SWE-bench/SWE-bench_Verified \
  --predictions_path <arm>.jsonl --max_workers 8 --run_id <arm>-<date>
```

Predictions are JSON lines with `instance_id`, `model_name_or_path` and `model_patch`. The setup is
checked first with `--predictions_path gold` on a few tasks. The machine is x86_64 with at least
120 GB of free disk, 16 GB of memory and 8 cores (the harness's own recommendation).

## 5. What is measured

Per task and arm:

- outcome: `resolved`, `unresolved`, `empty_patch`, `patch_failed`, `timeout`, `turn_budget`,
  `context_exhausted` or `error`;
- input, cached input and output tokens: arm A from OpenHands' own usage metrics (the route returns
  the settled usage, contracts/chat-completions.md), arm B from `GET /v1/usage` filtered by the
  task's Run; both reconciled with the usage ledger's total for the evaluation account and window;
- model calls, wall time, and for arm B condensations by kind;
- cost: tokens times a price table that the operator supplies when the report is made; prices are
  not stored in the repository (Core holds no monetary rates).

Per arm: resolve rate with a 95% Wilson interval, mean tokens and cost per task, cost per resolved
task, outcome counts. Between arms on the held-out list: McNemar's test on the paired outcomes and
the difference in resolve rate with its interval.

## 6. Acceptance (the maintainer's decision, research M10)

The starting point, accepted with M10 on 2026-12-17: arm B is acceptable when its held-out resolve
rate is not more than 5 points below arm A's and its cost per resolved task is at most 1.2 times
arm A's. Published figures for this model differ by setup (research O8), so only this paired
comparison is evidence.

## 7. Where it lives

- `tools/eval/swebench/`: the instance lists, a driver per arm, the predictions writer, the usage
  collector and the report generator. Pure parts (list sampling, report arithmetic) get unit tests
  under `tools/tests/`.
- The report is committed as a numbers-only table under `specs/016-coding-agent/evaluation/`; raw
  trajectories and logs stay with the operator.
- OpenHands and `swebench` (both MIT) are installed in the evaluation's own environment and are not
  dependencies of any package of this repository.
