# Quickstart: the domain invariant suite

## Run it

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e packages/orm -e packages/common -e packages/services -e packages/sdk -e packages/platform
# Core's API dependencies, minus the projectdavid* pins that the editable installs above replace
grep -v '^projectdavid' apps/core/api_unhashed_reqs.txt > /tmp/core-reqs.txt
pip install -r /tmp/core-reqs.txt pytest pyyaml

cd tests/invariants
python -m pytest -m "not mutation"     # invariants, gaps and registry checks (about 40 s)
python -m pytest                       # everything, including the 116 required mutants (about 3 min)
```

Expected: every test passes, every gap test reports `XFAIL`, and every mutant is killed. An
`XPASS(strict)` failure means a gap was fixed: update the invariant's `status` and the gap entry
in `invariants.yaml`, then re-render the contracts.

## Work with the kill list

```bash
python mutation/run_kill_list.py --check             # fragments still match the code
python mutation/run_kill_list.py                     # all mutants, one job per CPU (max 4)
python mutation/run_kill_list.py M-RUN-01 M-IAM-03   # selected mutants
python mutation/run_kill_list.py --json /tmp/kill.json
```

The runner never writes to the checkout. A `survived` mutant means the mapped tests did not
notice the fault: strengthen the test (preferred) or, if a second guard makes the fault
invisible, mutate both layers in one mutant.

## Change an invariant

1. Edit `invariants.yaml` (rule, status, code locations, gaps).
2. Add or change the tests; mark them `@pytest.mark.invariant("INV-...")`, and gap tests with
   `@gap("GAP-..", "...")` from `invariant_support`.
3. Add a mutant to `mutation/kill_list.yaml` for every enforced invariant.
4. `python render_contracts.py` to refresh `specs/001-platform-baseline/contracts/` and the
   `contracts/invariants.md` of every context spec.
5. Update the context's spec if a requirement, a gap or a task changed (`test_registry.py`
   checks that its spec names every invariant, its tasks name every gap and its data model
   names every aggregate).
6. `python -m pytest` until everything is green.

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
proves it. This is how the kill list runs, and how a legacy repository's fix can be checked
before it is imported.
