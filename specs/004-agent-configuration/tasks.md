# Tasks: Agent configuration

**Input**: Design documents from `/specs/004-agent-configuration/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). The
context has no registered gap, so there is no Convergence phase; Phase 2 keeps the rules held
as the code changes.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US3)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-AGT-01 to INV-AGT-04 under context `agent` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove owner-only management and soft deletion (INV-AGT-01) in `tests/invariants/test_assistants.py`
- [X] T003 [P] [US2] Prove the protected playground assistant and the reserved id namespace (INV-AGT-02, INV-AGT-03) in `tests/invariants/test_assistants.py`
- [X] T004 [P] [US3] Prove that generic updates preserve MCP-managed tools (INV-AGT-04) in `tests/invariants/test_assistants.py`
- [X] T005 Required mutants M-AGT-01 to M-AGT-05 in `tests/invariants/mutation/kill_list.yaml`
- [X] T006 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 4 invariants proved by 6 test functions, 5 of 5 mutants killed, no gap.

## Phase 2: Keep the rules held

- [ ] T007 When GAP-10 is fixed ([002 tasks](../002-identity-access/tasks.md), T008), move the 403 assertions for shared users and strangers in `tests/invariants/test_assistants.py` to 404 in the same change (001: T031)

## Dependencies and execution order

- Phase 1 is complete; T007 follows the GAP-10 fix.
