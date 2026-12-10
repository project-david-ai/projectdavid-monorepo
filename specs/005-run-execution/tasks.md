# Tasks: Run execution

**Input**: Design documents from `/specs/005-run-execution/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. AGENTS.md forbids edits under `apps/`
until the cutover, so each fix lands in the legacy repository in brackets and reaches this
monorepo through the catch-up import; its gap test then passes unexpectedly and the task ends by
flipping the catalogue entry. The same work is ordered across contexts in
[001 tasks](../001-platform-baseline/tasks.md) under the id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US4)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-RUN-01 to INV-RUN-07, PI-01 and PI-12 under context `runs` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove one active run per thread, admission authority, server-assigned identity, model resolution and the quarantine fence (INV-RUN-01 to INV-RUN-03, PI-01) in `tests/invariants/test_runs.py`
- [X] T003 [P] [US2] Prove status and timestamps together and irreversible cancellation (INV-RUN-04, INV-RUN-05), with GAP-13 as a strict expected failure, in `tests/invariants/test_runs.py`
- [X] T004 [P] [US3] Prove owner-only access, lifecycle-only patches, read-only usage and admin-only status writes (INV-RUN-06, INV-RUN-07) in `tests/invariants/test_runs.py`
- [X] T005 [P] [US4] Prove the evidence-preserving purge (PI-12) in `tests/invariants/test_runs.py`
- [X] T006 Required mutants M-RUN-01 to M-RUN-14, M-PI01-01 and M-PI12-01 to M-PI12-03 in `tests/invariants/mutation/kill_list.yaml`
- [X] T007 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 9 invariants proved by 14 test functions, 1 gap encoded, 18 of 18 mutants
killed.

## Phase 2: Convergence (remediation of registered gaps)

The task ends by setting the invariant's status and the gap entry in
`tests/invariants/invariants.yaml`, adding a required mutant for the new guard in
`mutation/kill_list.yaml`, and re-rendering the contracts.

- [ ] T008 [US2] GAP-13 (medium): drop `completed_at` and `failed_at` from `MUTABLE_RUN_FIELDS` in `runs_service.py` so that only status transitions write terminal timestamps [legacy: projectdavid-core] (001: T035)
- [ ] T009 [P] [US1] Prove the admission race under MySQL (two admissions on one thread, erasure during admission) once the concurrency harness exists (part of 001: T043)

## Dependencies and execution order

- Phase 1 is complete.
- T008 is independent. T009 depends on the MySQL concurrency harness of 001 T043.
- The GAP-10 fix ([002 tasks](../002-identity-access/tasks.md), T008) moves this context's 403
  assertions for strangers in `test_runs.py` to 404.
