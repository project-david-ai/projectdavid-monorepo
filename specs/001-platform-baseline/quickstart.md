# Quickstart: the domain invariant suite

## Run it

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e packages/orm -e packages/common -e packages/services -e packages/sdk -e packages/platform
# Core's API dependencies, minus the projectdavid* pins that the editable installs above replace
# (both files: redis and mcp, which brings httpx2, are only in api_requirements.in)
grep -hv '^projectdavid' apps/core/api_unhashed_reqs.txt apps/core/api_requirements.in > /tmp/core-reqs.txt
pip install -r /tmp/core-reqs.txt pytest pyyaml

cd tests/invariants
python -m pytest -m "not mutation"     # invariants, gaps and registry checks (about half an hour)
python -m pytest -m "not mutation" --part 1/3   # the first of three parts, as CI runs them (about 12 min each)
python -m pytest                       # everything, including the 4713 required mutants (some hours on 4 cores)
```

The tests that let two requests meet on MySQL (marker `mysql`, and 49 of the mutants) are skipped
without a server. CI always runs them; to run them here, start one that lasts as long as you need it:

```bash
docker run --rm -d --name invariants-mysql -p 127.0.0.1:3306:3306 --tmpfs /var/lib/mysql \
  -e MYSQL_ALLOW_EMPTY_PASSWORD=yes mysql:8.0
export INVARIANTS_MYSQL_URL=mysql+pymysql://root@127.0.0.1:3306
python -m pytest -m mysql                      # about 10 min
python mutation/run_kill_list.py --mysql       # their mutants, about 5 min
```

A run makes a database of its own there and drops it at the end. One that was killed leaves its
database, named `invariants_` and twelve characters, behind.

Run it as a normal user, as CI does: the sandbox proofs include directories without permission
bits and files that another user owns, which root ignores, so a sandbox mutant can survive as root.

Expected: every test passes and every mutant is killed, and two tests are expected failures:
GAP-53 (an ordinary Run's context, cut by the legacy truncation, loses its task first), open by
decision since 2026-12-19 until the maintainer decides whether ordinary Runs adopt the
condensation of coding Runs (see [005](../005-run-execution/tasks.md) and
[016](../016-coding-agent/research.md), M11), and GAP-223 (a file deleted before the erasure keeps its
old versions on a versioned bucket, see [008](../008-knowledge/tasks.md)). GAP-97 (a coding Run ends as completed on its
model's word) is open too, accepted by the maintainer on 2026-12-26, and recorded without a test;
every other registered gap is closed. A gap that is registered and not yet fixed is a strict expected
failure; an `XPASS(strict)` failure means that a gap was fixed: update the invariant's
`status` in `invariants.yaml` and the gap entry in `gaps.yaml`, then re-render the contracts.

## Work with the kill list

```bash
python mutation/run_kill_list.py --check             # fragments still match the code
python mutation/run_kill_list.py                     # all that need no server, one job per CPU (max 4)
python mutation/run_kill_list.py M-RUN-01 M-IAM-03   # selected mutants
python mutation/run_kill_list.py --context runs      # one context's (its 293 took 9 min on 4 cores)
python mutation/run_kill_list.py --json /tmp/kill.json
python mutation/run_kill_list.py --part 2/8          # the second of eight parts, as the nightly jobs run them
```

The runner never writes to the checkout. A `survived` mutant means the mapped tests did not
notice the fault: strengthen the test (preferred) or, if a second guard makes the fault
invisible, mutate both layers in one mutant.

## Change an invariant

1. Edit `invariants.yaml` (rule, status, code locations) and `gaps.yaml` (the gaps).
2. Add or change the tests; mark them `@pytest.mark.invariant("INV-...")`, and gap tests with
   `@gap("GAP-..", "...")` from `invariant_support`.
3. Add a mutant to `mutation/kill_list.yaml` (or, for a context or a subject that has a file of its
   own, to that one, each of which says at its head what it holds: identity, conversation and agent
   configuration `mutation/kill_list_identity.yaml`, runs, ledger and accounting
   `mutation/kill_list_runs.yaml`, knowledge, tools and authority `mutation/kill_list_knowledge_tools.yaml`,
   training `mutation/kill_list_training.yaml`, the sandbox `mutation/kill_list_sandbox.yaml`, what the
   repository ships `mutation/kill_list_platform.yaml`, workload identity
   `mutation/kill_list_workload.yaml`, memory `mutation/kill_list_memory.yaml`, billed sandbox time
   `mutation/kill_list_sandbox_billing.yaml`, withdrawn access, key rotation and how the API starts
   `mutation/kill_list_upkeep.yaml`, how long evidence, deleted conversations and logs last
   `mutation/kill_list_retention.yaml`, for the coding agent's context,
   `mutation/kill_list_coding.yaml`, for what its session may send while it downloads,
   `mutation/kill_list_downloads.yaml`, for the tools of a long task,
   `mutation/kill_list_tools.yaml`, for the check of a coding Run's work,
   `mutation/kill_list_check.yaml`, for a context where room is scarce,
   `mutation/kill_list_context.yaml`, for calls that run at the same time,
   `mutation/kill_list_together.yaml`, for web searches, pages and MCP servers,
   `mutation/kill_list_outside.yaml`, for the outbound gateway's,
   `mutation/kill_list_gateway.yaml`, for what a prompt cache can serve,
   `mutation/kill_list_prompt_cache.yaml`, for how a model's reply ended,
   `mutation/kill_list_reply_ends.yaml`, for what an independent reading of released code found,
   `mutation/kill_list_second_reading.yaml`, for what one of the whole change before its merge found,
   `mutation/kill_list_second_check.yaml`, and for a fault that only MySQL shows,
   `mutation/kill_list_mysql.yaml`) for every enforced invariant.
4. `python render_contracts.py` to refresh `specs/001-platform-baseline/contracts/` and the
   `contracts/invariants.md` of every context spec.
5. Update the context's spec if a requirement, a gap or a task changed (`test_registry.py`
   checks that its spec names every invariant, its tasks name every gap and its data model
   names every aggregate).
6. `python -m pytest` until everything is green.

## Close a gap

When a fix makes a gap's strict expected failures report `XPASS(strict)`:

1. Remove the `@gap(...)` marker from those tests; they stay as the gap's regression tests.
2. In `invariants.yaml`, set the invariant's `status` (usually `enforced`) and drop the gap from
   its `gaps` list; on the gap, in `gaps.yaml`, set `status: closed`, `encoded_by: []`, a `resolution` and the
   `regression_tests`. The gap stays registered and in `gap-report.md`.
3. Add at least one required mutant that reopens the gap and maps to its regression tests
   (`test_registry.py` checks this), then run the steps of "Change an invariant" from step 4.

GAP-01 and GAP-04 were closed this way on 2026-12-11.

## Work on one bounded context

Each context has its own spec under `specs/` (the table in [spec.md](spec.md)), and its
`contracts/invariants.md` starts with the commands that verify it, for example:

```bash
cd tests/invariants
python -m pytest test_conversation.py
python mutation/run_kill_list.py --context conversation
python -m pytest test_registry.py
```

To run the Spec Kit commands (`/speckit-analyze`, `/speckit-converge`, `/speckit-implement`) on
one context, point Spec Kit at its directory, for example
`export SPECIFY_FEATURE_DIRECTORY=specs/003-conversation` (or set `feature_directory` in
`.specify/feature.json`). Spec Kit features are directories here, not branches: AGENTS.md allows
only `main`, `dev` and short-lived pull request branches.

## Point the suite at other code

```bash
INVARIANTS_CODE_ROOT=/path/to/another/checkout python -m pytest -m "not mutation"
```

The suite then imports `apps/core/src` and `packages/*` from that root; `test_harness.py`
proves it. This is how the kill list runs, and how a fix is checked against the code from
before it: the proofs of the fix fail there and pass here.

## In CI

The `invariants` job of `ci.yml` runs `python -m pytest -m "not mutation"` on every pull request
and push, in three parts beside each other (`--part K/N`), and `ci-gate` requires it.
`invariants-nightly.yml` runs the kill list every night against `dev` (and on demand from the
Actions tab), in eight parts. Both use `.github/workflows/_invariants.yml`;
the installation steps there are the canonical ones, and the commands above are their local
equivalent. When the job fails on your change, run the same command in `tests/invariants` with
Python 3.11. A failure of the nightly run names the surviving mutant: strengthen the test, as
"Work with the kill list" says.
