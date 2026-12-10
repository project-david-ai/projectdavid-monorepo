# Tasks: Distribution and licensing

**Input**: Design documents from `/specs/011-distribution-licensing/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. AGENTS.md forbids edits under `packages/`
until the cutover, so each fix lands in the legacy repository in brackets and reaches this
monorepo through the catch-up import; its gap tests then pass unexpectedly and the task ends by
flipping the catalogue entry. The same work is ordered across contexts in
[001 tasks](../001-platform-baseline/tasks.md) under the id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1, US2)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-DST-01 and INV-DST-02 under context `distribution` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove signature, expiry and the finite grace period (INV-DST-01) in `tests/invariants/test_distribution.py`
- [X] T003 [P] [US2] Encode GAP-08 as two strict expected failures (INV-DST-02) in `tests/invariants/test_distribution.py`
- [X] T004 Required mutants M-DST-01 to M-DST-03 in `tests/invariants/mutation/kill_list.yaml`
- [X] T005 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 2 invariants proved by 4 test functions, 1 gap encoded, 3 of 3 mutants killed.

## Phase 2: Convergence (remediation of registered gaps)

- [ ] T006 [US2] GAP-08 (medium): pin the license trust anchor in code (drop the `PDAVID_PUBLIC_KEY_B64` override) and treat a future-dated grace marker as no grace; then add required mutants for both guards [legacy: projectdavid-platform] (001: T039)
- [ ] T007 [P] [US1] Side finding: make `validate_license` return `invalid` for a license with a naive `expires_at` instead of raising `TypeError` [legacy: projectdavid-platform] (part of 001: T044)

## Dependencies and execution order

- Phase 1 is complete; T006 and T007 are independent.
