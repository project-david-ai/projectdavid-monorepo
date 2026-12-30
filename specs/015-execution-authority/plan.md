# Implementation Plan: Execution authority (who decides what an execution may do)

**Branch**: `015-execution-authority` | **Date**: 2026-12-16 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/015-execution-authority/spec.md`

## Summary

Make every decision about what an agent execution may do the platform's, from data that its owner
wrote, in code that depends on nothing that executes, without adding a service, a table, a status
or a dependency. The investigation that preceded the design ([research.md](research.md)) found the
existing controls sound at most boundaries (authentication, tenant isolation over the whole route
table, run admission, MCP registration and its outbound policy, the sandbox's admission, the
knowledge ownership checks) and edges where one of them failed. The first six: a tool gate that
covered seven of twelve routed names (GAP-31), an engine that took the identity it acts under from a
field that the caller writes (GAP-32), two model workers that took the address of a prompt from the
same field (GAP-33), an Assistant update that read another tenant's vector store back (GAP-34), a
ticket signer with a published default secret (GAP-35) and a file search that described a failing
store to the model (GAP-36). The maintainer then asked for every finding that had been left for later
to be fixed in the same pull request, which added eight: a database credential in the source
(GAP-37), a message that named an Assistant nobody checked (GAP-38), a turn counter that a client
could write (GAP-39), a web cache that two tenants shared (GAP-40), orchestration names that a
tenant could declare for its own functions (GAP-41), a dispatcher that routed a tool to nothing
(GAP-42), two methods that attached a vector store without an ownership check (GAP-43) and a
training application that skipped the erasure fence and the kind of key (GAP-44). Three product
decisions that have no single right answer were built in the safest form that keeps existing
behaviour (a read-only kind of key, the standalone sandbox token kept and bounded, a share that
carries the use and never the credential), and the maintainer's review of 2026-12-17 accepted all
three as built.

The fixes reuse what exists: the Assistant's declaration is the one input of the tool gate and is
read through one registry and one function (`services/tool_authority.py`); the engine's own keys of
a Run's metadata and its turn counter are reserved by one list (`services/run_metadata_policy.py`)
and the engine's existing `trusted_metadata` mark is finally passed on; the workers take their
identity from the Run row; the override of the inference endpoint is removed; a lookup carries the
owner; a signer needs its secret; the rule that Run admission used for the Assistant is moved to one
function that the message service reads as well (`services/assistant_access.py`); the existing key
prefix carries the kind of a key (`services/api_key_policy.py`), so no column is needed; the web
cache's keys carry the tenant. Make the rules executable: 25 invariants on three aggregates, proved
by 59 test functions of their own (beside the proof of GAP-36 under INV-ARC-03) and the route walk
of INV-IAM-08, guarded by 132 required mutants, with every gap of the context closed (GAP-31 to
GAP-44, GAP-64, GAP-198 and GAP-254). What came after the first change (the coding tool's names, the names that
are routed on a condition of the Run, the web access switch, the arguments of a call, what a command
announces) is in [spec.md](spec.md), FR-025 to FR-029. The shared method is recorded in [001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.11, FastAPI and SQLAlchemy 2 (as Core)

**Primary Dependencies**: none new. The four decision modules import FastAPI's `HTTPException` and
`status`, and `tool_authority.py` the tool definitions (`constants/tools.py`), nothing else of the
platform (INV-AUT-10 pins the list)

**Storage**: none. No table, column or migration; the Assistant's `tools` array is the declaration,
the Run's `meta_data` carries the reserved keys as before and the stored prefix of a key carries its
kind (`ro_` for a read-only key)

**Testing**: pytest `tests/invariants/test_execution_authority.py` (the gate, the reserved keys, the
destination, the signer and the open routes) and `tests/invariants/test_execution_authority_boundaries.py`
(keys, messages, names, counters, the cache, credentials and the audit), both offline, with the real
dispatcher, the real consumer handover, the real Run, Assistant, message and key services, the real
route table of the application, the training application's dependency and the source of the
production tree; the route walk in `tests/invariants/test_iam.py` (a second tenant calls every route
that takes a path parameter); the required kill list (`python mutation/run_kill_list.py --context
authority`) and the existing Core unit tests

**Target Platform**: the Core API container (the dispatcher, the workers, the Run and message
services and the signer run in the API process) and the training image (its own copy of the key
rules)

**Project Type**: module changes inside a web application (no new service)

**Performance Goals**: the engine's own path pays nothing: the checks are set membership and string
comparison in Python and read no table. Measured on the suite's database, on `dev` at 66792b8 and on
this change: creating a Run runs 9 SQL statements before and 8 after (the owner is let through
before the share list is read), patching a Run's fields from a client 3 and 3, from the engine 3 and
3, replacing its metadata 3 and 3, updating an Assistant that names a vector store 5 and 5 and one
that renames it 3 and 3; a client's message write (create, tool output, assistant message) runs 3
statements before and 4 after (one Assistant read), and the engine's own message write 2 and 2; the
engine's first web tool call for a Run reads the Run's owner once (1 statement) and the next calls
none

**Constraints**: reuse the Assistant's declaration, the Run row and the key's prefix; no new
infrastructure, no parallel authorisation system; preserve tenant isolation and the tool opt-in; no
change to the SDK, the status vocabulary, the schema or any route (key creation takes one optional
query parameter); no ORM release and no release of `packages/common` except that its unused constant
no longer carries a database URL (the change is a non-releasing commit). What a caller or an operator
can see changes in a few places, all in spec.md FR-024: a 422 for a reserved Run metadata key, for
`current_turn` in a client's field patch and for a reserved function name in an Assistant; an
Assistant update that names another tenant's vector store answers like a missing one; a message that
names an Assistant its writer may not use answers 404; a Run that named an endpoint of its own goes
to the registered route or the configured server (`VLLM_BASE_URL`, `OLLAMA_BASE_URL`); the computer
ticket route needs `SANDBOX_AUTH_SECRET` and answers 500 in a fixed message without it; a model that
calls a scratchpad or delegation tool its Assistant did not declare, or whose file search fails, or
that calls the removed engineer delegation, gets the platform's fixed refusal or failure text; a key
can be made read-only; and each tenant's web pages are cached apart

**Scale/Scope**: 3 aggregates, 12 routed tool names, 6 reserved metadata keys and 1 reserved
column, 8 open routes, 72 routes that change something and depend on the key dependency, 22
invariants, 15 gaps (all closed), 116 mutants. At e0e16e4 (2026-12-26): 14 names in the registry and
3 routed on a condition of the Run, 84 routes that change something and depend on the key dependency,
112 mutants. At 4607329 (2026-12-30): 14 names in the registry and 5 routed on a condition of the Run
(the two memory tools of [020](../020-agent-memory/spec.md) came on 2026-12-29), 9 open routes, 78 routes
that change something and depend on the key dependency, 25 invariants, 132 mutants

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.5.0, which this work amends (see the Sync Impact Report in that file).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | a foreign id answers like a missing one on every route that takes a path parameter (INV-IAM-08, measured over 71 route and method pairs); an Assistant update attaches and reads back only the caller's own stores and nothing else can attach one (INV-AUT-06); a message names only an Assistant its writer may use (INV-AUT-15); the web cache is per tenant (INV-AUT-16); the identity an execution acts under is the Run's owner (INV-AUT-04); GAP-32, GAP-34, GAP-38, GAP-40 and GAP-43 closed |
| II Erasure fenced and durable | Passes | authentication still checks the erasure fence (INV-IAM-02, INV-IAM-04), and the training application, which read keys on its own and skipped it, now applies it (INV-AUT-21, GAP-44 closed); this change adds no admission path and no write that bypasses it |
| III Aggregates own their invariants | Passes | the keys of a Run's metadata and the turn counter that the engine owns are written only through the engine's own entry point (INV-AUT-03, INV-AUT-14); the Assistant's declaration is the one input of the tool gate (INV-AUT-01, INV-AUT-09); the Assistant service is the only writer of an Assistant's vector stores (INV-AUT-06) |
| IV Evidence append-only and verifiable | Passes, unchanged | nothing here writes or rewrites the ledger; a refused call creates no Action, so there is nothing to record that was not run |
| V Secrets never leave, errors say nothing | Passes | a signer has no default secret and a scan keeps every production read of a secret free of one (INV-AUT-07, GAP-35); no source file carries a password in a URL and a scan fails the build on one (INV-AUT-18, GAP-37); a failing vector store says fixed words (INV-ARC-03, GAP-36); a refusal names only the tool that was asked for (INV-AUT-09, INV-AUT-22); the audit program prints ids and never what a client wrote (INV-AUT-20) |
| VI Outbound access policy-gated | Passes | the destination of a model call is the registry's or the configuration's and no tenant field names it (INV-AUT-05, GAP-33 closed); the webhook fields that the schemas accept are read by nothing (INV-AUT-19); MCP and the web reader are unchanged |
| VII One published language | Passes | no status, route or schema field is added; a write of a reserved Run metadata key or of the turn counter answers 422 with the key named, and a read-only key answers 403 in fixed words |
| VIII Invariants are executable | Passes | 25 of 25 invariants proved, 132 required mutants |
| IX Untrusted code in a disposable least-privilege sandbox | Passes, unchanged | the sandbox is as before; the computer-ticket signer refuses without its secret (INV-AUT-07) and the standalone token admits running code for its owner and nothing else (INV-AUT-12) |
| X Agent execution is explicit, bounded and durable | Passes, unchanged | the harness consumes the decision and owns none of it (INV-AUT-10, INV-HRN-07); a client can no longer move the counter its turn budget is counted against (INV-AUT-14) |
| XI Authority is decided by the platform, never by the model or by a field a client can write | Passes | INV-AUT-01 to INV-AUT-24; GAP-31 to GAP-44 closed; the kind of a key is the prefix that the server issued, not a field a client sets |

Principle XI is new with this work and says what none of I to X said: that the question "may this
execution do that?" is answered by the platform from what the owner configured, in the same code in
every execution mode, and that a model's request, a field a client can write and an address a
tenant can name are inputs to be checked and never grounds for permission. Principle I gets one
cross-reference. The amendment is justified in the constitution's Sync Impact Report, and version
1.5.0 adds to it what the extension to the remaining findings made explicit (the kind of a key, the
rule that every write naming an Assistant shares the Run admission's rule, and no credential in
source).

Rechecked on 2026-12-26 against v8.0.0 (from dev at e0e16e4): XI holds in behaviour, every conditional
name is decided by the Run's own snapshot; VIII is weakened for those three names, which the proof of
INV-AUT-02 cannot see ([tasks.md](tasks.md), Phase 4). Closed the same day: the registry lists them
with their conditions and the proof reads every branch (T048, GAP-198).

Rechecked on 2026-12-30 against v8.3.0 (from dev at 4607329). XI says since that version that what others
wrote reaches a model as data and gives no orders: a saved note is INV-MEM-03 of 020, a web page or a
tenant's server's answer in a coding Run INV-COD-49 of 016. XII (what a caller sizes is bounded) asks
nothing of this context: its checks read data that is already in memory.

## Project Structure

### Documentation (this feature)

```text
specs/015-execution-authority/
├── spec.md                  # what the platform promises
├── plan.md                  # this file
├── research.md              # the investigation: rows classified, the boundary map, decisions, decisions for the maintainer
├── data-model.md            # ToolAuthority, RunBookkeeping, ExecutionBoundary, the registry, the reserved keys and the kinds of key
├── quickstart.md            # how to run it, check it, and what a deployer or an operator sees
├── contracts/
│   └── invariants.md        # generated: this context's invariants, gaps and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done tasks + follow-ups
```

### Source Code (repository root)

```text
apps/core/src/api/entities_api/services/tool_authority.py         # the registry of routed names, the decision and the reserved function names (INV-AUT-01, 02, 10, 13)
apps/core/src/api/entities_api/services/run_metadata_policy.py    # the reserved Run metadata keys and columns (INV-AUT-03, 10, 14)
apps/core/src/api/entities_api/services/api_key_policy.py         # what a kind of key may do (INV-AUT-10, 11)
apps/core/src/api/entities_api/services/assistant_access.py       # which Assistant a caller may use, shared by Runs and messages (INV-AUT-10, 15)
apps/core/src/api/entities_api/dependencies.py                    # the key dependency enforces the kind; the web reader is a tenant's view (INV-AUT-11, 16)
apps/core/src/api/entities_api/routers/{api_key_router,assistants_router,messages_router,runs_router}.py   # read_only, reserved names, the key kind handed to the service, the counter
apps/core/src/api/entities_api/services/{runs_service,message_service,native_execution_service,assistants_service,vectors_service}.py   # reserved keys and fields, the message check, the tenant's reader, the owner filter, the removed methods
apps/core/src/api/entities_api/cache/web_cache.py                 # keys that carry the tenant (INV-AUT-16)
apps/core/src/api/entities_api/services/web_reader.py             # a reader's view of one tenant
apps/core/src/api/entities_api/orchestration/mixins/{tool_routing,consumer_tool_handlers,file_search,delegation,web_search}_mixin.py   # the gate reads the decision; fixed words; the removed engineer delegation; the Run named for each web call
apps/core/src/api/entities_api/orchestration/workers/base_workers/*.py                # the acting identity is the Run's owner; no endpoint override (INV-AUT-04, 05)
apps/core/src/api/entities_api/daemons/run_metadata_audit.py      # the read-only audit of old Run metadata (INV-AUT-20)
apps/core/src/api/training/{dependencies.py,services/key_policy.py}   # the training application's own copy of the key rules and the erasure fence (INV-AUT-21)
apps/core/src/api/entities_api/utilities/mint_computer_ticket.py                      # no default secret
apps/core/src/api/entities_api/routers/sandbox_auth_router.py                         # a fixed 500 when the signer cannot sign
packages/common/src/projectdavid_common/constants/platform.py   # the database URL is read from the environment (INV-AUT-18)
apps/core/src/api/entities_api/constants/platform.py, apps/core/alembic.ini            # no database URL in a constant or a comment
apps/core/SECURITY.md, packages/platform/SECURITY.md                                   # what is open, the kinds of key, the sandbox token
tests/invariants/test_execution_authority.py                                          # the proofs of INV-AUT-01 to 10
tests/invariants/test_execution_authority_boundaries.py                               # the proofs of INV-AUT-11 to 22
tests/invariants/test_iam.py                                                          # the route walk (INV-IAM-08)
tests/invariants/mutation/kill_list.yaml                                              # M-AUT01-01 to M-AUT22-03 and M-ARC03-48
```

**Structure Decision**: the decision is four small modules under `services/`, not a package and not
inside the orchestration, so that the Run service, the message service, the key dependency and the
workers can import them without a cycle with the engine that calls them, and so that INV-AUT-10 can
pin them as leaves: they know the tool definitions and FastAPI's error type and nothing above them.
The dispatcher, the Run service, the message service and the key dependency hold the checks because
they are the only writers and routers of what the checks govern: the dispatcher is the one place
every platform tool call passes, `RunService` is the one place every client write of a Run passes,
`MessageService` the one place every message passes and `get_api_key` the one place every key is
resolved. The training application ships alone and imports nothing from `src/api/entities_api`, so it
carries its own copy of the two key rules and a proof compares the copies; its image pins `bcrypt`
to a version that every release of the ORM from 1.18.0 refuses, so it resolves an older release and
the application takes nothing from the ORM but the key model and reads the erasure receipts through a
description of their table.

## Complexity Tracking

| Departure | Why it is needed |
|---|---|
| Edits to the root `AGENTS.md`, the instruction files of the four packages and the constitution's workflow section, which the earlier pull requests of the series left alone | the root file said that `apps/` and `packages/` are not edited until the cutover, which is done: the legacy repositories are archived, this monorepo is the source of truth, and earlier convergence work (PR 17, 27, 29, 31, 35) edited `apps/core` the same way. The maintainer decided on 2026-12-16 that this pull request corrects them, because they govern agents (research.md, M10 and D25) |
| The four package instruction files named governance documents and a project board in a private repository, with commands that a cloud session cannot run | read on 2026-12-16, after the first version of this work, at the maintainer's request. They now carry a paraphrase of what the three documents require (nothing is quoted), keep the commands for a session that can read the originals, and ask a session that cannot to tell the maintainer and go on under the summary. The work follows the workflow they describe: a short-lived branch, a pull request into `dev`, CI, a human reviewer, and no merge by an agent (research.md, M10 and D25) |
| A new principle XI in the constitution, extended in 1.5.0 | see the Constitution Check above |
| A 422 for a client write of a reserved Run metadata key or of the turn counter, a 404 for a message that names an Assistant its writer may not use, a 422 for a reserved function name | the field is a client's and the engine's (or the platform's) at once; refusing what the platform owns is what separates them, and the client is told which key and why (a 404 for the Assistant, because an id that is not yours answers as one that does not exist) |
| The override of the inference endpoint is removed | it was a destination that a tenant could name, outside the outbound policy; an operator that used it sets `VLLM_BASE_URL` or `OLLAMA_BASE_URL` or registers the route (research.md, D6) |
| One optional query parameter on key creation (`read_only`) and a 403 for a read-only key | the kind of a key has to be chosen by the owner and issued by the server; the prefix that the service already stores carries it, so no column, no release of the ORM and no change to the SDK is needed (research.md, D13) |
| A second copy of the two key rules in the training application | the application ships alone, imports nothing from the main API and has an older ORM in its image; the copy is small and a proof compares it with the original (INV-AUT-21) |
| An edit to `packages/common/src/projectdavid_common/constants/platform.py` | it held a database URL with a literal password that nothing read; the constant now reads the environment and is empty when it is unset. The commit is non-releasing, so the published wheels keep the old value until the next release of the package: rotating a value that was ever real is the remedy (research.md, D16, M11) |
| Edits to `apps/core/SECURITY.md` and `packages/platform/SECURITY.md` | two sentences described a stronger control than the code had ("no unauthenticated surface", keys "can be scoped"); a security document must say what is true |

Beyond those, the shared decisions in [001 plan](../001-platform-baseline/plan.md#complexity-tracking)
apply.
