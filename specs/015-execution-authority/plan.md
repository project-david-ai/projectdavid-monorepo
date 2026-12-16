# Implementation Plan: Execution authority (who decides what an execution may do)

**Branch**: `015-execution-authority` | **Date**: 2026-12-16 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/015-execution-authority/spec.md`

## Summary

Make every decision about what an agent execution may do the platform's, from data that its owner
wrote, in code that depends on nothing that executes, without adding a service, a table, a status
or a dependency. The investigation that preceded the design ([research.md](research.md)) found the
existing controls sound at most boundaries (authentication, tenant isolation over the whole route
table, run admission, MCP registration and its outbound policy, the sandbox's admission, the
knowledge ownership checks) and six edges where one of them failed: a tool gate that covered seven
of twelve routed names (GAP-31), an engine that took the identity it acts under from a field that
the caller writes (GAP-32), two model workers that took the address of a prompt from the same
field (GAP-33), an Assistant update that read another tenant's vector store back (GAP-34), a
ticket signer with a published default secret (GAP-35) and a file search that described a failing
store to the model (GAP-36). The fixes reuse what exists: the Assistant's declaration is the one
input of the tool gate and is read through one registry and one function (`services/tool_authority.py`);
the engine's own keys of a Run's metadata are reserved by one list (`services/run_metadata_policy.py`)
and the engine's existing `trusted_metadata` mark is finally passed on; the workers take their
identity from the Run row; the override of the inference endpoint is removed; a lookup carries the
owner; a signer needs its secret. Make the rules executable: 10 invariants on three aggregates,
proved by 17 test functions of their own and the route walk of INV-IAM-08, guarded by 40 required
mutants, with every gap of the context closed (GAP-31 to GAP-36). The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.11, FastAPI and SQLAlchemy 2 (as Core)

**Primary Dependencies**: none new. The two decision modules import the tool definitions
(`constants/tools.py`) and FastAPI's `HTTPException`, nothing else of the platform (INV-AUT-10
pins the list)

**Storage**: none. No table, column or migration; the Assistant's `tools` array is the declaration
and the Run's `meta_data` carries the reserved keys as before

**Testing**: pytest `tests/invariants/test_execution_authority.py` (offline; the real dispatcher,
the real consumer handover, the real Run and Assistant services, the real signer, the real route
table of the application and the source of the production tree), the route walk in
`tests/invariants/test_iam.py` (a second tenant calls every route that takes a path parameter), the
required kill list (`python mutation/run_kill_list.py --context authority`) and the existing Core
unit tests

**Target Platform**: the Core API container (the dispatcher and the workers run in the API
process; the Run service and the signer too)

**Project Type**: module changes inside a web application (no new service)

**Performance Goals**: ordinary chat pays nothing: the checks are set membership and string
comparison in Python and read no table. Measured on the suite's database, on the base and on this
change: creating a Run runs 11 SQL statements, patching a Run's fields 3, replacing its metadata
3, updating an Assistant that names a vector store 5 and one that renames it 3, the same on both
trees; the ownership filter of the vector store lookup is one more predicate of a statement that
already ran

**Constraints**: reuse the Assistant's declaration and the Run row; no new infrastructure, no
parallel authorisation system; preserve tenant isolation and the tool opt-in; no change to the SDK,
the status vocabulary or any route; no edit to the code of a package (one paragraph of
`packages/platform/SECURITY.md` is corrected) and no ORM or common release. What a caller or an
operator can see changes in five places: a 422 for a reserved Run metadata key; an Assistant update
that names another tenant's vector store answers like a missing one; a Run that named an endpoint
of its own goes to the registered route or the configured server (`VLLM_BASE_URL`,
`OLLAMA_BASE_URL`); the computer ticket route needs `SANDBOX_AUTH_SECRET` and answers 500 in a
fixed message without it; and a model that calls a scratchpad or delegation tool its Assistant did
not declare, or whose file search fails, gets the platform's fixed refusal or failure text

**Scale/Scope**: 3 aggregates, 12 routed tool names, 6 reserved metadata keys, 8 open routes,
10 invariants, 6 gaps (all closed), 40 mutants

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.4.0, which this work amends (see the Sync Impact Report in that file).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | a foreign id answers like a missing one on every route that takes a path parameter (INV-IAM-08, measured over 71 route and method pairs); an Assistant update attaches and reads back only the caller's own stores (INV-AUT-06); the identity an execution acts under is the Run's owner (INV-AUT-04); GAP-32 and GAP-34 closed |
| II Erasure fenced and durable | Passes, unchanged | authentication still checks the erasure fence (INV-IAM-02, INV-IAM-04); this change adds no admission path and no write that bypasses it |
| III Aggregates own their invariants | Passes | the keys of a Run's metadata that the engine owns are written only through the engine's own entry point (INV-AUT-03); the Assistant's declaration is the one input of the tool gate (INV-AUT-01, INV-AUT-09) |
| IV Evidence append-only and verifiable | Passes, unchanged | nothing here writes or rewrites the ledger; a refused call creates no Action, so there is nothing to record that was not run |
| V Secrets never leave, errors say nothing | Passes | a signer has no default secret and a scan keeps every production read of a secret free of one (INV-AUT-07, GAP-35); a failing vector store says fixed words (INV-ARC-03, GAP-36); a refusal names only the tool that was asked for (INV-AUT-09) |
| VI Outbound access policy-gated | Passes | the destination of a model call is the registry's or the configuration's and no tenant field names it (INV-AUT-05, GAP-33 closed); MCP and the web reader are unchanged |
| VII One published language | Passes | no status, route or schema field is added; a write of a reserved Run metadata key answers 422 with the key named |
| VIII Invariants are executable | Passes | 10 of 10 invariants proved, 40 of 40 new mutants killed |
| IX Untrusted code in a disposable least-privilege sandbox | Passes, unchanged | the sandbox is as before; the computer-ticket signer refuses without its secret (INV-AUT-07) |
| X Agent execution is explicit, bounded and durable | Passes, unchanged | the harness consumes the decision and owns none of it (INV-AUT-10, INV-HRN-07) |
| XI Authority is decided by the platform, never by the model or by a field a client can write | Passes | INV-AUT-01 to INV-AUT-10; GAP-31 to GAP-36 closed |

Principle XI is new with this work and says what none of I to X said: that the question "may this
execution do that?" is answered by the platform from what the owner configured, in the same code in
every execution mode, and that a model's request, a field a client can write and an address a
tenant can name are inputs to be checked and never grounds for permission. Principle I gets one
cross-reference. The amendment is justified in the constitution's Sync Impact Report.

## Project Structure

### Documentation (this feature)

```text
specs/015-execution-authority/
├── spec.md                  # what the platform promises
├── plan.md                  # this file
├── research.md              # the investigation: 17 rows classified, the boundary map, decisions, maintainer items
├── data-model.md            # ToolAuthority, RunBookkeeping, ExecutionBoundary, the registry and the reserved keys
├── quickstart.md            # how to run it, check it, and what a deployer or an operator sees
├── contracts/
│   └── invariants.md        # generated: this context's invariants, gaps and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done tasks + Convergence tasks + follow-ups
```

### Source Code (repository root)

```text
apps/core/src/api/entities_api/services/tool_authority.py         # the registry of routed names and the decision (INV-AUT-01, 02, 10)
apps/core/src/api/entities_api/services/run_metadata_policy.py    # the reserved Run metadata keys (INV-AUT-03, 10)
apps/core/src/api/entities_api/orchestration/mixins/tool_routing_mixin.py             # the gate reads the decision
apps/core/src/api/entities_api/orchestration/mixins/consumer_tool_handlers_mixin.py   # the MCP alias check reads the registry; the consumer gate is as before and is proved (INV-AUT-09)
apps/core/src/api/entities_api/orchestration/mixins/file_search_mixin.py              # fixed words for a failing store
apps/core/src/api/entities_api/orchestration/workers/base_workers/*.py                # the acting identity is the Run's owner; no endpoint override (INV-AUT-04, 05)
apps/core/src/api/entities_api/services/{runs_service,native_execution_service,assistants_service}.py   # reserved keys, the engine's mark, the owner filter
apps/core/src/api/entities_api/utilities/mint_computer_ticket.py                      # no default secret
apps/core/src/api/entities_api/routers/sandbox_auth_router.py                         # a fixed 500 when the signer cannot sign
apps/core/SECURITY.md                                                                  # what is open, and that keys carry no scope
tests/invariants/test_execution_authority.py                                          # the proofs
tests/invariants/test_iam.py                                                          # the route walk (INV-IAM-08)
tests/invariants/mutation/kill_list.yaml                                              # M-AUT01-01 to M-AUT10-02 and M-ARC03-48
```

**Structure Decision**: the decision is two small modules under `services/`, not a package and not
inside the orchestration, so that the Run service and the workers can import them without a cycle
with the engine that calls them, and so that INV-AUT-10 can pin them as leaves: they know the tool
definitions and nothing above them. The dispatcher and the Run service hold the checks because
they are the only writers and routers of what the checks govern: the dispatcher is the one place
every platform tool call passes, and `RunService` is the one place every client write of a Run
passes.

## Complexity Tracking

| Departure | Why it is needed |
|---|---|
| Edits under `apps/core` although the root `AGENTS.md` still says `apps/` and `packages/` are not edited | the legacy repositories are archived and this monorepo is the source of truth since the cutover; earlier convergence work (PR 17, 27, 29, 31, 35) edited `apps/core` the same way. The rule in `AGENTS.md` and the matching line in the constitution's workflow section are stale and are left for the maintainer to correct (research.md, M10) |
| `apps/core/AGENTS.md` names governance documents and a project board in a private repository | read on 2026-12-16, after the first version of this work, at the maintainer's request (nothing from them is copied here). The work follows the workflow they describe: a short-lived branch, a pull request into `dev`, CI, a human reviewer, and no merge by an agent. How an agent session is meant to reach them is left for the maintainer (research.md, M10) |
| A new principle XI in the constitution | see the Constitution Check above |
| A 422 for a client write of a reserved Run metadata key | the field is a client's and the engine's at once; refusing the engine's keys is what separates them, and the client is told which key and why |
| The override of the inference endpoint is removed | it was a destination that a tenant could name, outside the outbound policy; an operator that used it sets `VLLM_BASE_URL` or `OLLAMA_BASE_URL` or registers the route (research.md, D6) |
| Edits to `apps/core/SECURITY.md` | two sentences described a stronger control than the code had ("no unauthenticated surface", keys "can be scoped"); a security document must say what is true |

Beyond those, the shared decisions in [001 plan](../001-platform-baseline/plan.md#complexity-tracking)
apply.
