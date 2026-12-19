# Tasks: Training

**Input**: Design documents from `/specs/010-training/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 3
(Convergence) closes GAP-45, which the design of the coding agent
([016](../016-coding-agent/research.md), E34) found and its phase 1 closed.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US3)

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

- Phase 1 is complete; T006 is optional and independent; T007 is done.

## Phase 3: Convergence

- [X] T007 [US3] GAP-45 (medium): resolve a fine-tuned model for inference only for its owner, in the resolver that the Run path, the stateless mode and the OpenAI-compatible route share; catalogue INV-TRN-03 (aggregate FineTunedModel) with its proof in `tests/invariants/test_openai_compat.py` and the required mutants M-TRN03-01 and M-TRN03-02 [done in `apps/core`, 2026-12-17: `usable_by` in `services/inference_resolver.py`; every lookup of the resolver names the owner, and the stateless mode refuses an id that resolves nowhere instead of sending it to the configured server] (016: T014, T015; 001: T084)

**Checkpoint (2026-12-17)**: 3 invariants proved by 3 test functions, 4 of 4 mutants killed,
GAP-45 closed, no gap open.
