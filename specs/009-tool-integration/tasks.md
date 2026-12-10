# Tasks: Tool integration and outbound network

**Input**: Design documents from `/specs/009-tool-integration/`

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
- **[Story]**: the user story in spec.md (US1 to US3)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-TOL-01 to INV-TOL-05 and PI-06 under context `tooling` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Encode GAP-04 as a strict expected failure (PI-06) with a stand-in browser that honours route interception in `tests/invariants/test_tooling.py`
- [X] T003 [P] [US2] Prove public addresses and unambiguous origins (INV-TOL-01, INV-TOL-02) in `tests/invariants/test_tooling.py`
- [X] T004 [P] [US3] Prove canonical registration identity, owner scope, permitted destinations and pinned connections (INV-TOL-02 to INV-TOL-05) in `tests/invariants/test_tooling.py`
- [X] T005 Required mutants M-TOL-01 to M-TOL-10 in `tests/invariants/mutation/kill_list.yaml`
- [X] T006 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 6 invariants proved by 7 test functions, 1 gap encoded, 10 of 10 mutants
killed.

## Phase 2: Convergence (remediation of registered gaps)

- [ ] T007 [US1] GAP-04 (critical): route every web reader navigation and sub-request through `outbound_network_policy` with address pinning in `services/web_reader.py`, the way `mcp_outbound_transport.py` does; then add required mutants for the new guard (PI-06 has none today) [legacy: projectdavid-core] (001: T026)

## Dependencies and execution order

- Phase 1 is complete; T007 is independent and comes first in the cross-context order because
  GAP-04 is critical.
