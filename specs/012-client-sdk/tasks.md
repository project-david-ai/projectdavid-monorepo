# Tasks: Client SDK (published language consumer)

**Input**: Design documents from `/specs/012-client-sdk/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds the task for this context's gap. AGENTS.md forbids edits under `packages/`
until the cutover, so the fix lands in the legacy repository in brackets and reaches this
monorepo through the catch-up import; its gap test then passes unexpectedly and the task ends by
flipping the catalogue entry. The same work is ordered across contexts in
[001 tasks](../001-platform-baseline/tasks.md) under the id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1)

## Phase 1: Baseline (done)

- [X] T001 Catalogue PI-11 under context `sdk` in `tests/invariants/invariants.yaml`
- [X] T002 [US1] Encode GAP-09 as a strict expected failure (PI-11) against a stand-in run API in `tests/invariants/test_sdk.py`
- [X] T003 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 1 invariant proved by 1 test function, 1 gap encoded; no mutant is required
until code enforces the rule.

## Phase 2: Convergence (remediation of registered gaps)

- [ ] T004 [US1] GAP-09 (high): compare against the published status strings in `HttpRunMonitor` (`action_required` and the terminal set as plain strings), then add required mutants for the comparison [legacy: projectdavid (SDK)] (001: T030)

## Dependencies and execution order

- Phase 1 is complete; T004 is independent.
