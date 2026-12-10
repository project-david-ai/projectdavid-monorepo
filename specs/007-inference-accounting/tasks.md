# Tasks: Inference accounting and credentials

**Input**: Design documents from `/specs/007-inference-accounting/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). The
context has no registered gap, so there is no Convergence phase; Phase 2 keeps the rules held
as the code changes.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US3)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-INF-01 to INV-INF-07, PI-03, PI-04 and PI-09 under context `accounting` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove consistent, owned and immutable usage evidence and owner-only summaries (INV-INF-01 to INV-INF-03) in `tests/invariants/test_inference_accounting.py`
- [X] T003 [P] [US2] Prove dispatch once, the quarantine fence and honest recovery (PI-03, PI-04) in `tests/invariants/test_inference_accounting.py`
- [X] T004 [P] [US3] Prove keyed fingerprints, owner scope, permanent revocation, encrypted credentials, the write-only secret and secret release (INV-INF-04 to INV-INF-07, PI-09) in `tests/invariants/test_credentials.py`
- [X] T005 Required mutants M-INF-01 to M-INF-12, M-PI03-01, M-PI03-02, M-PI04-01 and M-PI09-01 in `tests/invariants/mutation/kill_list.yaml`
- [X] T006 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 10 invariants proved by 14 test functions, 16 of 16 mutants killed, no gap.

## Phase 2: Keep the rules held

- [ ] T007 [P] [US3] Prove revocation versus resolution and duplicate claims under MySQL once the concurrency harness exists (part of 001: T043)

## Dependencies and execution order

- Phase 1 is complete; T007 depends on the MySQL concurrency harness of 001 T043.
