# Tasks: Execution authority (who decides what an execution may do)

**Input**: Design documents from `/specs/015-execution-authority/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: this context is new: it was not part of the baseline. Phase 1 records what this
change delivered (done). Phase 2 (Convergence) holds one task per gap of this context; all six
are closed. The gaps were registered and closed in the same change: the investigation that the
request asked for ([research.md](research.md)) found most controls sound and six edges where one
of them failed, and the request asked for the implementation to be completed, so none was left
open. The same work is ordered across contexts in [001 tasks](../001-platform-baseline/tasks.md)
under the id given as "001: Tnnn". The follow-ups at the end are decisions and operations that
belong to the maintainer, listed in [research.md](research.md) as M1 to M10; none of them blocks
the context.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US6)

## Phase 1: Delivered with this change (done)

- [X] T001 Catalogue the context `authority` with INV-AUT-01 to INV-AUT-10 in `tests/invariants/invariants.yaml` (aggregates ToolAuthority, RunBookkeeping, ExecutionBoundary)
- [X] T002 [US1] The investigation that the request asked for: seventeen controls and boundaries classified from the source with a command that reproduces each, the boundary map, the eight deliverables mapped to invariants, twelve decisions and ten items for the maintainer, in [research.md](research.md)
- [X] T003 [US1] The registry and the decision in `apps/core/src/api/entities_api/services/tool_authority.py`: the routed names, derived from the platform's tool definitions, and the function that turns an Assistant's declaration into the names it authorises; the dispatcher's gate and the MCP alias check read it (INV-AUT-01, INV-AUT-02)
- [X] T004 [US1] The proof of the consumer and MCP gate, which existed and was unproved: an undeclared name, a declaration of another type, a malformed entry and an unreadable declaration each get the refusal, and nothing runs (INV-AUT-09)
- [X] T005 [US2] The reserved Run metadata in `services/run_metadata_policy.py`, refused by `RunService` on the create, the metadata replacement and the field patch, with the engine's own entry point marking its writes as trusted (INV-AUT-03)
- [X] T006 [US2] The acting identity of every worker is the Run's owner, and nothing reads it out of the metadata (INV-AUT-04)
- [X] T007 [US3] The override of the inference endpoint removed from the vLLM and Ollama workers; the registered route first, then the configuration; a model that needs a route and has none is refused before any request (INV-AUT-05)
- [X] T008 [US3] The computer-ticket signer reads its secret when it signs and has no default; the route answers a fixed 500; a scan of the production tree finds no secret read with a literal default (INV-AUT-07)
- [X] T009 [US4] The closed list of open routes and the route walk: every route authenticates or is listed with a reason, and a second tenant gets the same answer for a foreign id and a missing id on every route that takes a path parameter (INV-AUT-08, INV-IAM-08)
- [X] T010 [US5] The Assistant update looks a vector store up by id and owner (INV-AUT-06); file search says fixed words for a failing store (INV-ARC-03)
- [X] T011 [US6] The decision modules are leaves: they import nothing that executes, and the dispatcher and the Run service read them (INV-AUT-10)
- [X] T012 [P] The proofs in `tests/invariants/test_execution_authority.py` (19 test functions: 18 of INV-AUT-01 to 10 and the one of GAP-36) and the route walk in `tests/invariants/test_iam.py`, none an expected failure. They run the real dispatcher, the real consumer handover, the real Run and Assistant services, the real signer and the real route table, over the suite's database. Four existing unit-test files copy the engine's loop with a stand-in for `self`; the engine's loop is not changed by this work. `apps/core/tests/` gives 2179 passed and 103 skipped on the base (6943406) and on this change, after one existing unit test was updated: `test_worker_fallback_guard` in `test_model_hub_variant_routing.py` allowed a model that needs a registered route to start on a URL that the caller had written into the Run's metadata, which is the behaviour that GAP-33 removes, so its case for a caller-given URL is gone and the other four cases are unchanged. After `dev` moved to 66792b8 (the agent orchestration stability change) and was merged into this branch, the same directory gave 2452 passed and 103 skipped on `dev` and on the merged branch alike
- [X] T013 Required mutants M-AUT01-01 to M-AUT10-02 (39) and M-ARC03-48 in `tests/invariants/mutation/kill_list.yaml`, constitution v1.4.0 (principle XI), the corrections of `apps/core/SECURITY.md`, this specification and its generated [contracts/invariants.md](contracts/invariants.md) (`python tests/invariants/render_contracts.py`)

**Checkpoint**: 10 invariants proved, 6 gaps registered and closed, 40 of 40 new mutants killed,
registry green.

## Phase 2: Convergence (remediation of registered gaps)

### Closed

- [X] T014 [US1] GAP-31 (medium): put every name that the dispatcher routes under one decision derived from one registry [done in `apps/core`, 2026-12-16: `services/tool_authority.py`; the gate and the MCP alias check read it; M-AUT01-01 to M-AUT01-07, M-AUT02-01 to M-AUT02-03] (INV-AUT-01, INV-AUT-02) (001: T066)
- [X] T015 [US2] GAP-32 (high): reserve the engine's keys in a Run's metadata and take the acting identity from the Run row [done in `apps/core`, 2026-12-16: `services/run_metadata_policy.py`, `RunService`, `NativeExecutionService`, eight workers; M-AUT03-01 to M-AUT03-11, M-AUT04-01 to M-AUT04-03] (INV-AUT-03, INV-AUT-04) (001: T067)
- [X] T016 [US3] GAP-33 (critical): remove the endpoint override from the vLLM and Ollama workers [done in `apps/core`, 2026-12-16: the registry and the configuration are the only destinations; M-AUT05-01 to M-AUT05-03] (INV-AUT-05) (001: T068)
- [X] T017 [US5] GAP-34 (low): look a vector store up by id and owner when an Assistant is updated [done in `apps/core`, 2026-12-16: `AssistantService.update_assistant`; M-AUT06-01] (INV-AUT-06) (001: T069)
- [X] T018 [US3] GAP-35 (low): no default secret in the computer-ticket signer [done in `apps/core`, 2026-12-16: `utilities/mint_computer_ticket.py`, `routers/sandbox_auth_router.py`; M-AUT07-01 to M-AUT07-03] (INV-AUT-07) (001: T070)
- [X] T019 [US5] GAP-36 (low): fixed words for a failing vector store in file search [done in `apps/core`, 2026-12-16: `orchestration/mixins/file_search_mixin.py`; M-ARC03-48] (INV-ARC-03) (001: T071)

### Follow-ups that are not registered gaps

Each is a decision or an operation for the maintainer; the number is the item in
[research.md](research.md) section 8.

- [ ] T020 (M1) Decide whether API keys need scopes (read only, one Assistant, a list of tools). It needs a column in the ORM (a package release), a check where the key is resolved and an SDK change; no requirement was shown, so none was built
- [ ] T021 (M2) Decide the future of `POST /v1/tools/sandbox/authorize`: it signs a 60-second execution token for any key holder without naming an Assistant or a Run, and nothing in this repository calls it. Remove it, or bind it to an Assistant's declaration
- [ ] T022 (M3) Decide what a share of an Assistant carries: today a sharee's Run uses the MCP tools of the registrations that the owner attached, while the owner's vector stores answer only to the owner
- [ ] T023 (M4) Decide whether the five orchestration tool names (the scratchpad and delegation tools) are reserved for tenants at creation (a release of `packages/common`) or stay the opt-in that the platform's own ephemeral Assistants use
- [ ] T024 (M5) Decide whether to look for Runs written before this change whose metadata names a reserved key, and what to do with `scratch_pad_thread` and `delegated_model` of those rows
- [ ] T025 (M6) Remove, or restore, the authorisation code that nothing reaches: the unused `ToolValidator` registry, the unguarded `VectorStoreDBService.attach_vector_store_to_assistant`, the second `PLATFORM_TOOLS` list and the handler-less `delegate_engineer_task`
- [ ] T026 (M7) Key the web reader's cache by tenant if it ever holds more than public pages
- [ ] T027 (M8) Route any future sender to a tenant-supplied URL (`webhook_url`) through the outbound policy
- [ ] T028 (M9) Reserve `current_turn` in the fields a Run's owner may patch, if the turn budget of the harness must bind the owner
- [ ] T029 (M10) Correct the stale rule in the root `AGENTS.md` ("Do not edit anything under `packages/` or `apps/`", the cutover is done and every pull request of this series edits `apps/core`) and the pointers of `apps/core/AGENTS.md` to governance documents and a project board in a private repository, which a cloud session's GitHub access does not reach (decide how an agent session is meant to reach them)

**Checkpoint (2026-12-16)**: all ten invariants are enforced; GAP-31 to GAP-36 are closed and none
is open. Nothing in this context needs a table, a column, a status, a process or a dependency. The
follow-ups T020 to T029 are the maintainer's: three decisions about what a key, a route and a share
carry (T020 to T022), one about reserved names (T023), one question about rows that exist
(T024), three clean-ups and reminders (T025 to T027), one reservation (T028) and one repository
rule (T029).

## Dependencies and execution order

- Phase 1 is complete. T001 comes first: the catalogue names the invariants that every other task
  refers to; T003 before T004 (the proof of the consumer gate reuses the dispatcher's test engine);
  T005 before T006 (the engine's own entry point must carry the mark before the workers stop
  reading the metadata); T011 after T003 and T005 (the leaf modules exist first).
- Phase 2 is complete, and its tasks are the same work as Phase 1 seen from the gap: each gap was
  registered, then closed with its resolution, its regression tests and its required mutants in
  the same change.
- T020 to T029 are independent of each other. T020 and T023 release other packages
  (`projectdavid-orm`, `projectdavid-common`, the SDK) and follow their release flow; T024 needs
  the production database, which this repository does not hold.
