# Tasks: Execution authority (who decides what an execution may do)

**Input**: Design documents from `/specs/015-execution-authority/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: this context is new: it was not part of the baseline. Phase 1 records what the
first step of this change delivered (done). Phase 2 (Convergence) holds one task per gap of this
context; all fourteen are closed. The gaps were registered and closed in the same change: the
investigation that the request asked for ([research.md](research.md)) found most controls sound and
six edges where one of them failed, and the request asked for the implementation to be completed,
so none was left open; the maintainer then asked why the findings that the investigation had left
for later were not fixed too, and eight more gaps were closed in the same pull request (GAP-37 to
GAP-44). Phase 3 holds the decisions that close no gap and the proofs that were added for controls
that already existed. The same work is ordered across contexts in
[001 tasks](../001-platform-baseline/tasks.md) under the id given as "001: Tnnn". The follow-ups at
the end are confirmations and operations that belong to the maintainer, listed in
[research.md](research.md) section 8; none of them blocks the context.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US10)

## Phase 1: Delivered with the first step (done)

- [X] T001 Catalogue the context `authority` with INV-AUT-01 to INV-AUT-10 in `tests/invariants/invariants.yaml` (aggregates ToolAuthority, RunBookkeeping, ExecutionBoundary)
- [X] T002 [US1] The investigation that the request asked for: seventeen controls and boundaries classified from the source with a command that reproduces each, the boundary map, the eight deliverables mapped to invariants, twelve decisions and ten items for the maintainer, in [research.md](research.md) (extended to twenty-six rows, twenty-five decisions and thirteen items by the second step)
- [X] T003 [US1] The registry and the decision in `apps/core/src/api/entities_api/services/tool_authority.py`: the routed names, derived from the platform's tool definitions, and the function that turns an Assistant's declaration into the names it authorises; the dispatcher's gate and the MCP alias check read it (INV-AUT-01, INV-AUT-02)
- [X] T004 [US1] The proof of the consumer and MCP gate, which existed and was unproved: an undeclared name, a declaration of another type, a malformed entry and an unreadable declaration each get the refusal, and nothing runs (INV-AUT-09)
- [X] T005 [US2] The reserved Run metadata in `services/run_metadata_policy.py`, refused by `RunService` on the create, the metadata replacement and the field patch, with the engine's own entry point marking its writes as trusted (INV-AUT-03)
- [X] T006 [US2] The acting identity of every worker is the Run's owner, and nothing reads it out of the metadata (INV-AUT-04)
- [X] T007 [US3] The override of the inference endpoint removed from the vLLM and Ollama workers; the registered route first, then the configuration; a model that needs a route and has none is refused before any request (INV-AUT-05)
- [X] T008 [US3] The computer-ticket signer reads its secret when it signs and has no default; the route answers a fixed 500; a scan of the production tree finds no secret read with a literal default (INV-AUT-07)
- [X] T009 [US4] The closed list of open routes and the route walk: every route authenticates or is listed with a reason, and a second tenant gets the same answer for a foreign id and a missing id on every route that takes a path parameter (INV-AUT-08, INV-IAM-08)
- [X] T010 [US5] The Assistant update looks a vector store up by id and owner (INV-AUT-06); file search says fixed words for a failing store (INV-ARC-03)
- [X] T011 [US6] The decision modules are leaves: they import nothing that executes, and the dispatcher and the Run service read them (INV-AUT-10)
- [X] T012 [P] The proofs in `tests/invariants/test_execution_authority.py` (19 test functions: 18 of INV-AUT-01 to 10 and the one of GAP-36) and the route walk in `tests/invariants/test_iam.py`, none an expected failure. They run the real dispatcher, the real consumer handover, the real Run and Assistant services, the real signer and the real route table, over the suite's database. Four existing unit-test files copy the engine's loop with a stand-in for `self`; the engine's loop is not changed by this work. `apps/core/tests/` gives 2179 passed and 103 skipped on the base (6943406) and on the first step, after one existing unit test was updated: `test_worker_fallback_guard` in `test_model_hub_variant_routing.py` allowed a model that needs a registered route to start on a URL that the caller had written into the Run's metadata, which is the behaviour that GAP-33 removes, so its case for a caller-given URL is gone and the other four cases are unchanged. After `dev` moved to 66792b8 (the agent orchestration stability change) and was merged into this branch, the same directory gave 2452 passed and 103 skipped on `dev` and on the merged branch alike
- [X] T013 Required mutants M-AUT01-01 to M-AUT10-02 (39) and M-ARC03-48 in `tests/invariants/mutation/kill_list.yaml`, constitution v1.4.0 (principle XI), the corrections of `apps/core/SECURITY.md`, this specification and its generated [contracts/invariants.md](contracts/invariants.md) (`python tests/invariants/render_contracts.py`)

**Checkpoint (first step)**: 10 invariants proved, 6 gaps registered and closed, 40 of 40 new
mutants killed, registry green.

## Phase 2: Convergence (remediation of registered gaps)

### Closed

- [X] T014 [US1] GAP-31 (medium): put every name that the dispatcher routes under one decision derived from one registry [done in `apps/core`, 2026-12-16: `services/tool_authority.py`; the gate and the MCP alias check read it; M-AUT01-01 to M-AUT01-07, M-AUT02-01 to M-AUT02-03] (INV-AUT-01, INV-AUT-02) (001: T066)
- [X] T015 [US2] GAP-32 (high): reserve the engine's keys in a Run's metadata and take the acting identity from the Run row [done in `apps/core`, 2026-12-16: `services/run_metadata_policy.py`, `RunService`, `NativeExecutionService`, eight workers; M-AUT03-01 to M-AUT03-11, M-AUT04-01 to M-AUT04-03] (INV-AUT-03, INV-AUT-04) (001: T067)
- [X] T016 [US3] GAP-33 (critical): remove the endpoint override from the vLLM and Ollama workers [done in `apps/core`, 2026-12-16: the registry and the configuration are the only destinations; M-AUT05-01 to M-AUT05-03] (INV-AUT-05) (001: T068)
- [X] T017 [US5] GAP-34 (low): look a vector store up by id and owner when an Assistant is updated [done in `apps/core`, 2026-12-16: `AssistantService.update_assistant`; M-AUT06-01] (INV-AUT-06) (001: T069)
- [X] T018 [US3] GAP-35 (low): no default secret in the computer-ticket signer [done in `apps/core`, 2026-12-16: `utilities/mint_computer_ticket.py`, `routers/sandbox_auth_router.py`; M-AUT07-01 to M-AUT07-03] (INV-AUT-07) (001: T070)
- [X] T019 [US5] GAP-36 (low): fixed words for a failing vector store in file search [done in `apps/core`, 2026-12-16: `orchestration/mixins/file_search_mixin.py`; M-ARC03-48] (INV-ARC-03) (001: T071)
- [X] T020 [US10] GAP-37 (high): no credential in source [done in `apps/core` and `packages/common`, 2026-12-16: the database URL with a literal password is removed from the two platform constants (the common package's reads the environment and is empty when it is unset, in a non-releasing commit) and from the comment of `alembic.ini`; a scan of `apps` and `packages` fails on a password inside a connection URL and prints the file and the line, never the password; M-AUT18-01, M-AUT18-02] (INV-AUT-18) (001: T074)
- [X] T021 [US8] GAP-38 (low): a message names only an Assistant its writer may use [done in `apps/core`, 2026-12-16: the Run admission's rule moved to `services/assistant_access.py` and `MessageService` reads it for a message created, answered with a tool output or saved as an assistant message over HTTP; the routes hand over the kind of key; the engine, which writes with no caller, is unchanged; M-AUT15-01 to M-AUT15-09, M-RUN-03, M-IAM-37 retargeted] (INV-AUT-15) (001: T075)
- [X] T022 [US8] GAP-39 (low): a client cannot write the turn counter [done in `apps/core`, 2026-12-16: `current_turn` joins the reserved fields; a field patch that names it is refused whole (422); M-AUT14-01 to M-AUT14-03] (INV-AUT-14) (001: T076)
- [X] T023 [US9] GAP-40 (low): the web reader's cache is a tenant's view [done in `apps/core`, 2026-12-16: every key carries a digest of the tenant, the engine takes it from the owner of the Run, the HTTP tools from the owner of the key, and a scan reads every call site; M-AUT16-01 to M-AUT16-09] (INV-AUT-16) (001: T077)
- [X] T024 [US8] GAP-41 (low): a tenant cannot give a function the name of a scratchpad or delegation tool [done in `apps/core`, 2026-12-16: `reject_reserved_function_names` in `services/tool_authority.py`, called by the Assistant routes before anything is stored; the platform's own Assistants still authorise their tools; M-AUT13-01 to M-AUT13-04] (INV-AUT-13) (001: T078)
- [X] T025 [US10] GAP-42 (low): a call of the removed engineer delegation is answered in fixed words [done in `apps/core`, 2026-12-16: `handle_delegate_engineer_task` records a failed Action and tells the model not to ask again; nothing is delegated; M-AUT22-01 to M-AUT22-03] (INV-AUT-22) (001: T079)
- [X] T026 [US5] GAP-43 (low): nothing attaches a vector store to an Assistant without the owner's check [done in `apps/core`, 2026-12-16: the unguarded `attach_vector_store_to_assistant` and `detach_vector_store_from_assistant` of `VectorStoreDBService` are removed, and the unused second `PLATFORM_TOOLS` list with them; a scan proves that the Assistant service is the only writer of the link; M-AUT06-02] (INV-AUT-06) (001: T080)
- [X] T027 [US7] GAP-44 (medium): the training application applies the erasure fence and the kind of a key [done in `apps/core`, 2026-12-16: `api/training/dependencies.py` and its own copy of the two rules, `api/training/services/key_policy.py`, compared with the main API's by a proof; the receipts are read through a description of their table and the key check takes only the key model from the ORM, because the image's ORM is older (D19, M14); M-AUT21-01 to M-AUT21-06] (INV-AUT-21) (001: T081)

## Phase 3: Decisions built, and controls that existed without a proof (done)

- [X] T028 [US7] The kind of a key (M1): `services/api_key_policy.py`, the prefix `ro_` issued on `read_only=true`, `get_api_key` refuses an unsafe method with a 403 and the handlers that authenticate for themselves refuse a read-only key; a walk calls the 72 routes that change something and depend on the key dependency [done in `apps/core`, 2026-12-16, no column and no release of the ORM; M-AUT11-01 to M-AUT11-10] (INV-AUT-11) (001: T073)
- [X] T029 [US7] The standalone sandbox token (M2): proved to carry the owner, its issue and expiry (sixty seconds apart) and its type, to admit running code for its owner only, and to be refused to a read-only key; the route is kept [done 2026-12-16; M-AUT12-01 to M-AUT12-04] (INV-AUT-12) (001: T073)
- [X] T030 [US9] What a share carries (M3): proved that nothing a sharee can read returns a token, a header or a credential reference and that the executor acts as the owner of the registration; the behaviour is kept [done 2026-12-16; M-AUT17-01 to M-AUT17-05] (INV-AUT-17) (001: T073)
- [X] T031 [US10] The webhook fields that the schemas accept are stored by no column and read by nothing; a proof keeps a sender from being added without the outbound policy [done 2026-12-16; M-AUT19-01, M-AUT19-02] (INV-AUT-19) (001: T073)
- [X] T032 [US10] The audit of old Run metadata (M5): `daemons/run_metadata_audit.py` lists the Runs a client wrote the engine's bookkeeping into, only reads, and prints ids and key names [done in `apps/core`, 2026-12-16; M-AUT20-01 to M-AUT20-06] (INV-AUT-20) (001: T073)
- [X] T033 [P] The proofs in `tests/invariants/test_execution_authority_boundaries.py` (29 test functions, 31 cases: INV-AUT-11 to INV-AUT-22 and the attach and detach scan of INV-AUT-06), the extension of INV-AUT-10 to four decision modules (M-AUT10-03 to M-AUT10-06) and 68 new mutants; the Core unit tests that named a changed signature were updated (`test_web_status_metadata`, `test_message_sender_attribution`, `test_run_field_patch_terminal_clocks`) [done 2026-12-16] (001: T073)
- [X] T034 The documents: this specification and its siblings rewritten for the second step, the constitution at v1.5.0 (principle XI extended), the baseline documents, the corrections of `apps/core/SECURITY.md` and `packages/platform/SECURITY.md`, and the generated contracts [done 2026-12-16] (001: T082)

**Checkpoint (2026-12-16)**: all twenty-two invariants are enforced; GAP-31 to GAP-44 are closed and
none is open. Nothing in this context needs a table, a column, a status, a process or a dependency.
The one change under `packages/` is a database URL removed from a constant of the common package,
in a commit that does not release it.

## Follow-ups (the maintainer's)

Each is a confirmation or an operation; the number is the item in [research.md](research.md)
section 8.

- [X] T035 (M1) Confirm the read-only key as the answer to "keys have no scopes", or ask for finer scopes (one Assistant, a list of tools), which need a column in the ORM (a package release), a check where the key is resolved and an SDK change [done 2026-12-17: the maintainer's review accepted the read-only key and deferred finer-grained permissions to a separate piece of work]
- [X] T036 (M2) Confirm that `POST /v1/tools/sandbox/authorize` stays as the bounded route it is now, or remove it, or bind it to an Assistant's declaration [done 2026-12-17: the maintainer's review accepted the route as kept and bounded]
- [X] T037 (M3) Confirm that a share carries the use of an Assistant and never the credential behind its MCP tools, or strip MCP attachments from a share [done 2026-12-17: the maintainer's review accepted that a share carries the use and never the credential]
- [X] T038 (M10) Correct the stale rule in the root `AGENTS.md` ("Do not edit anything under `packages/` or `apps/`": the cutover is done and every pull request of this series edits `apps/core`), the matching bullet of the constitution's workflow section and the pointers of `apps/core/AGENTS.md` to governance documents and a project board in a private repository [done 2026-12-16 on the maintainer's decision: the root `AGENTS.md`, the constitution's workflow section and Sync Impact Report, and the governance block of the instruction files of Core, common, the SDK and the platform package, which carried the same pointers; the private documents are paraphrased, never quoted]
- [ ] T039 (M11) Rotate any credential that was ever real and that the removed database URLs carried: it stays in the history of this repository and in the published releases of the common package, and only the owner of the database can rotate it [waits for the owner of the database, who alone can rotate the credential]
- [ ] T040 (M5) Run the read-only audit of old Run metadata against the production database and decide what to do with a row it names (this repository does not hold the database) [waits for the operator: it reads the production database]
- [X] T041 (M12) Add `read_only` to the SDK's key creation (a release of the SDK) [code done 2026-12-26: `client.keys.create_key(..., read_only=True)`; a server that ignores the parameter gets its key revoked and the SDK raises; reaches users with the next SDK release]
- [X] T042 (M13) Remove the two webhook fields from the Assistant schemas and reserve the orchestration names there as well, if Core's checks should not be the only ones (releases of the common package) [2026-12-26: the webhook fields are removed. The orchestration names are not added to the common package: Core's checks cover every write of an Assistant (INV-AUT-13), and the platform's own Assistants are built with these schemas and declare those names.]
- [X] T043 (M14) Decide whether the training image should move to the current ORM, which needs `bcrypt==4.0.1` where the image pins `bcrypt==3.2.0` (the image resolves an ORM from before the erasure receipts; nothing in this change depends on a newer one) [done 2026-12-26: it moves. `training_reqs_unhashed.txt` pins `projectdavid-orm==1.27.0`, `projectdavid-common==0.85.0` and `bcrypt==4.0.1`, the API image's; a pip dry run for Python 3.12 resolves them; `test_training.py` compares the pins (INV-AUT-21)]
- [X] T044 (M15) Bring the README, ARCHITECTURE, MIGRATION and RELEASING documents in line with the repository after the cutover (they still say `main` is frozen, that a release plan only prints and that a catch-up import is to come); they are not instruction files and were outside the decision on M10 [done 2026-12-26: MIGRATION.md is kept as the dated record of the move and says so; RELEASING.md describes both release flows and the switches without stating their values]

## The coding agent's explorers (spec 016 T081)

- [X] T045 Reserve the key `coding_explorer` of a Run's metadata, which binds an explorer to the coding Run whose workspace it reads and to the call that started it: a client's create, replacement or patch that names it is refused (422, naming it) and the engine writes it through its trusted entry point; INV-AUT-03 restated, proved by `test_a_client_cannot_write_the_engines_bookkeeping_into_a_run` with the required mutant M-AUT03-12 (016: T081; INV-COD-28) [done 2026-12-20]

## The coding agent's network credentials (spec 016 T047)

- [X] T046 Record that the owner's network-credential routes are ordinary routes of the key dependency: a read-only key's `PUT` and `DELETE` answer the same 403 before anything changes, which the route walk of INV-AUT-11 proves without a change, and `host` joins the path parameters that INV-IAM-08's tenant walk leaves to the aggregate that proves them, INV-COD-29, since a credential has no identifier to guess (016: T047; INV-AUT-11, INV-IAM-08) [done 2026-12-20: `tests/invariants/test_iam.py`; no invariant of this context changes]

## The outbound gateway (spec 017)

- [X] T047 Restate INV-AUT-18: a shipped service's settings hold no secret key either; SearxNG's key is generated for each deployment and reaches SearxNG from the deployment's settings, under the name that SearxNG reads (`SEARXNG_SECRET`). Register and close GAP-64 (low: the key was fixed in the shipped settings, and the generated one was passed under a name that SearxNG does not read) (017: T014; research, section 11) [done 2026-12-20: the required mutants M-AUT18-03 to M-AUT18-05; the old key was public, so a deployment's operator rotates it as the migration plan says]

## Dependencies and execution order

- Phase 1 is complete. T001 comes first: the catalogue names the invariants that every other task
  refers to; T003 before T004 (the proof of the consumer gate reuses the dispatcher's test engine);
  T005 before T006 (the engine's own entry point must carry the mark before the workers stop
  reading the metadata); T011 after T003 and T005 (the leaf modules exist first).
- Phase 2 and Phase 3 are complete, and their tasks are the same work as Phase 1 seen from the gap
  or the decision: each gap was registered, then closed with its resolution, its regression tests
  and its required mutants in the same change. T021 follows T028 in the code (the message check
  needs the kind of a key) and T027 follows T028 (the training application's copy of the key rule
  is compared with the original).
- T035 to T044 are independent of each other (T038 is done). T035, T041 and T042 release other
  packages (`projectdavid-orm`, the SDK, `projectdavid-common`) and follow their release flow; T039
  and T040 need the production database, which this repository does not hold; T043 changes the
  training image's requirements; T044 only edits documents.

## Phase 4: Convergence (2026-12-26)

- [X] T048 MEDIUM [US1] Put the conditionally routed names under the registry and the proof, per FR-025 and INV-AUT-02 (partial): `apps/core/src/api/entities_api/orchestration/mixins/tool_routing_mixin.py` routes `invoke_skill` (:701), `task_tracker` (:714) and `explore` (:728) to platform handlers, and none is in `ROUTED_TOOL_NAMES` (`services/tool_authority.py`); `_dispatcher_names` of `tests/invariants/test_execution_authority.py:335-354` collects only comparisons with a string literal, so the set equality at :357-399 passes without them, and a handler added the same way without a gate would pass too (probe: the three comparisons are invisible to the extractor; the gates hold today). Done when: the decision lists each conditional name with its condition, the dispatcher reads it from there, the proof reads every branch whatever form its comparison takes and fails on a routed name that is in neither list, and a required mutant removes a condition. [done 2026-12-26: GAP-198]

## What a model's call may do with its arguments (2026-12-29)

- [X] T049 HIGH [US1] Hold every call's arguments against the parameters of its tool before anything runs or a client is asked, per FR-028: the engine's check had no rules loaded, so `{}` ran a tool (INV-AUT-24; proved in `tests/invariants/test_execution_authority.py`) [done 2026-12-29: `services/tool_arguments.py`; the unused `ToolValidator` call is removed]
- [X] T050 MEDIUM [US1] Authorise the web tools that the web access switch offers, per FR-027: the switch added them to the model's prompt, and the gate refused the calls (INV-AUT-23) [done 2026-12-29]

## What a sandbox admits and what a command announces (2026-12-29)

- [X] T051 HIGH [US7] Remove the standalone sandbox token route (M2) and the admission of a token that names a user and no Run, per FR-013 as restated: nothing in the SDK or the platform called it [done 2026-12-29: INV-AUT-12 restated, M-AUT12-01 to M-AUT12-05]
- [X] T052 HIGH [US1] Take a computer shell's file events from the sandbox's frames alone, per FR-029: the shell client yields a `SandboxFile`, and the engine signs no link [done 2026-12-29: INV-AUT-25, M-AUT25-01 to M-AUT25-03]

## The specs held against the code (2026-12-30)

- [X] T053 LOW [US1] Follow the code in the documents: the memory tools `save_memory` and `delete_memory` under the gate (FR-025, scenario 8 of the first story), the ninth open route, `/ws/computer`, whose signed ticket is checked where the socket opens, and the counts of routes, tools, tests and mutants (001: T220) [done 2026-12-30]
- [X] T054 MEDIUM [US2] Keep a client from clearing the engine's keys, per FR-004: a patch of a Run's fields refused a reserved key by its name, but took a null in the place of the whole metadata, which cleared them all, the claim of the request that executes the Run among them (GAP-254, INV-AUT-03 restated). 1 test function in `test_execution_authority.py`; 2 required mutants (M-AUT03-13, M-AUT03-14) [done 2026-12-30: `run_metadata_policy.reject_cleared_metadata`]
