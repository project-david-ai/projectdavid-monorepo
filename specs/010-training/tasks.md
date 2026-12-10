# Tasks: Training

**Input**: Design documents from `/specs/010-training/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). The
context has no registered gap, so there is no Convergence phase.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1, US2)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-TRN-01 and INV-TRN-02 under context `training` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove owner-only visibility and cancellation with 404 for others (INV-TRN-01) in `tests/invariants/test_training.py`
- [X] T003 [P] [US2] Prove that cancellation never rewrites a finished job and is idempotent (INV-TRN-02) in `tests/invariants/test_training.py`
- [X] T004 Required mutants M-TRN-01 and M-TRN-02 in `tests/invariants/mutation/kill_list.yaml`
- [X] T005 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 2 invariants proved by 2 test functions, 2 of 2 mutants killed, no gap.

## Phase 2: Extend the catalogue (optional)

- [ ] T006 [P] Catalogue owner-scoping rules for datasets and fine-tuned models, with tests and mutants, if the maintainers want them covered (no gap is known today)

## Dependencies and execution order

- Phase 1 is complete; T006 is optional and independent.
