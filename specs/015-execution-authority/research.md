# Research: Execution authority

**Date**: 2026-12-16 | **Base**: `dev` at 6943406 | **Spec**: [spec.md](spec.md)

This file answers the investigation that the feature request asked for before any mechanism was
proposed, records the decisions that followed, and lists what is left to the maintainer. Every
claim says how it is known: **read** (in the code at the base commit, with the file and the
symbol), **measured** (by a test of this suite, named) or **inferred** (reasoned, not run). Line
numbers are not quoted because the change moves them; a symbol and a command find the place, and
`git grep -n PATTERN 6943406 -- PATH` shows the base without checking it out.

After the investigation `dev` moved to 66792b8 (the agent orchestration stability change) and was
merged into this branch. The findings, the references and the commands in this file describe the
base, where the gaps were found; the merge had one conflict, in the method that builds the set of
platform tools an Assistant may use (the decision of `services/tool_authority.py` stays, and a
research worker still never holds the scratchpad write tool), and the proofs were run again on the
merged tree (section 5).

**Scope.** Core (`apps/core`) and the published contracts it enforces (`packages/orm`,
`packages/common`) at the base commit. Not examined: production infrastructure (network, cloud
roles, host settings) and any live system. The private portal was read on 2026-12-16 for its
calls into Core only, and the governance documents that `apps/core/AGENTS.md` refers to were read
the same day; nothing from either is copied here (section 7). Every dynamic probe ran against the
in-process application of the invariant suite, with its in-memory database and stand-ins for the
file store and the model providers; nothing was sent over a network.

## 1. The question

The request ("Agent Execution Security & Authorisation") has one objective: establish and verify
independent authorisation controls across the sensitive execution boundaries of Project David
agents. Its initial deliverables are eight investigations: identify the existing authentication
and authorisation controls; map the sensitive execution and trust boundaries; investigate tenant
isolation; investigate agent identity and delegated permissions; verify the authorisation of
native tool execution; evaluate the authorisation of MCP integrations; verify that model-generated
tool requests cannot independently grant execution privileges; and produce a source-backed gap
analysis. Its principles: the model is not an authorisation authority; sensitive operations need
independent enforcement; existing security primitives are reused; no parallel authentication or
authorisation system is built; a new mechanism needs a demonstrated requirement. It states that
the assessment "does not establish that these capabilities are absent" and asks to distinguish
verified existing functionality from genuine architectural gaps before anything is proposed. Its
relationship to the agent harness ([014](../014-agent-harness/spec.md)) is that the findings
inform the harness without coupling enforcement to one execution implementation.

The classification below therefore uses five words. **Verified** is a control that exists and is
proved by an invariant. **Verified, proof added** is one that exists and that nothing proved until
now. **Gap, fixed** is a control that exists but fails at an edge, registered as a gap and closed
in the same change. **Absent, left to the maintainer** is a capability that the code does not have
and that no demonstrated requirement asks for. **By design** is behaviour that looks like a gap
and is not one.

## 2. Classification

How to reproduce: the command in the last column. "Base" means 6943406, before this change.
`pytest` commands run in `tests/invariants` (setup: [001 quickstart](../001-platform-baseline/quickstart.md)).

| # | Capability or boundary | State at the base (read) | Classification | What this change does | Reproduce |
|---|---|---|---|---|---|
| 1 | Authentication of a caller | `get_api_key` (`dependencies.py`) admits a key only if it is active, unexpired, its secret verifies against a salted bcrypt hash and its owner has no erasure receipt; every failure answers 401 in the same words. `get_current_user` and `get_protected_service_key` build on it | **Verified** (INV-IAM-01, INV-IAM-02, INV-IAM-04) | Nothing; INV-AUT-08 builds on it | `pytest test_iam.py`; `git grep -n "def get_api_key" 6943406 -- apps/core/src/api/entities_api/dependencies.py` |
| 2 | Which routes authenticate | Eight routes carry no API-key dependency: the root greeting, the health probe, the API description, two documentation pages and the OAuth redirect page, the signed file download (the link's signature is the credential, PI-10) and the completions route (which authenticates inside its handler, before it looks anything up). `apps/core/SECURITY.md` said that "there is no unauthenticated surface" | **Verified, proof added**; the sentence was inexact | INV-AUT-08: the open routes are a closed list with a reason each, and a route added without authentication fails until its author lists it. `SECURITY.md` now says what is open | `pytest test_execution_authority.py -k every_route_authenticates`; `git grep -c "Depends(get_api_key)" 6943406 -- apps/core/src/api/entities_api/routers` |
| 3 | Levels of privilege | Three kinds of key: ordinary (acts as its owner), administrator (the owner's `is_admin` flag is read from the database on every request) and protected service key (`ApiKey.is_protected`; it reaches the Playground's own assistants and is never listed, revealed or revoked through self-service). `ApiKey` has no scope: its columns are a name, an expiry, an active flag and the protected flag | **Verified** for the three kinds (INV-IAM-03, INV-IAM-07, INV-RUN-07, INV-AGT-02). **Per-key scopes: absent, left to the maintainer** (M1): no requirement is shown | `SECURITY.md` no longer says that keys "can be scoped" | `pytest test_iam.py test_runs.py test_assistants.py`; `git grep -n -A 22 "^class ApiKey" 6943406 -- packages/orm/src/projectdavid_orm/projectdavid_orm/models.py` |
| 4 | Tenant isolation: a resource named in the path | A second tenant that names the first tenant's id gets the answer for an id that does not exist, in status and in words. The proof was one service at a time (GAP-10, closed 2026-12-12). **Measured** over the whole route table: 71 route and method pairs that take a path parameter were called as a second tenant with a foreign id and with a missing id, and the two answers were equal in status and text on all 71 (404 or 403 for both; an empty list for the two list routes). Three kinds of id the suite cannot create (an MCP registration, a provider key, an inference attempt) are proved by their own aggregates (INV-TOL-03, INV-INF-05, INV-INF-02, INV-INF-03) | **Verified** (INV-IAM-08, GAP-10); **proof extended** to the route table | The walk is a permanent test: a route that is added with a kind of path parameter it cannot fill fails until the walk learns it or the parameter is listed with the proof that covers it | `pytest test_iam.py -k every_route_that_names_a_resource` |
| 5 | Tenant isolation: ids inside a request body or query | Creating a Run, a message or an Action with another tenant's thread, assistant or Run answers 404 (`RunService._assert_assistant_access`, the thread lock, the message and Action services; INV-RUN-02, INV-CNV-04); a list filtered by a foreign thread returns nothing. **Measured** with a throwaway probe of the in-process application, not kept: the existing invariants prove the same through the services. One lookup did not carry the owner: an Assistant update that named a vector store looked it up by id alone and answered with the store's record (GAP-34) | **Verified** for admission and lists. **Gap, fixed**: GAP-34 (low) | The lookup filters on the caller's ownership, so a foreign store answers like a missing one (INV-AUT-06) | `pytest test_runs.py test_conversation.py`; `pytest test_execution_authority.py -k vector_store` |
| 6 | Agent identity: which user an execution acts as | The Run row's `user_id` is the owner. At the base the workers took the acting user from a key of the Run's metadata before the Run's owner, and the metadata is a field the client fills when it creates or changes a Run (`POST /v1/runs`, `PUT /v1/runs/{run_id}/metadata`, `PATCH /v1/runs/{run_id}/fields`). The flag that separates the engine's writes from a client's (`trusted_metadata`) existed in `NativeExecutionService.create_run` and was never passed on | **Gap, fixed**: GAP-32 (high) | The engine's keys are reserved: a client write that names one is refused (422) and changes nothing (INV-AUT-03); every worker takes its identity from the Run's owner and nothing reads it from the metadata (INV-AUT-04) | `git grep -n "meta_data" 6943406 -- apps/core/src/api/entities_api/orchestration/workers/base_workers`; `pytest test_execution_authority.py -k "bookkeeping or reserved_key or owner_of_a_run"` |
| 7 | Delegated permissions: child Runs and ephemeral workers | A delegated child Run is created by the engine under the parent's owner, with the tools that the platform chose for the ephemeral worker (`create_ephemeral_worker_assistant`: the model cannot add one); `link_research_delegation` refuses a link whose owners differ; the child's epoch sits under the root's and the lineage is readable by the owner only (PI-07). What delegation spends is the caller's own account. The model a delegation uses was read from the parent's metadata (`delegated_model`) | **Verified** (INV-LED-01 to INV-LED-04, INV-LED-07, PI-05, PI-07, PI-12). Two edges fixed: the delegation tools were not behind the gate (GAP-31) and the delegated model was a client field (GAP-32) | INV-AUT-01 (with a proof that the platform's own research roles keep exactly the tools they use) and INV-AUT-03 | `pytest test_execution_ledger.py`; `git grep -n "def link_research_delegation" 6943406 -- apps/core/src/api/entities_api/services/native_execution_service.py` |
| 8 | Native tools: who may call which tool | `ToolRoutingMixin.process_tool_calls` refuses a platform tool that the Assistant did not declare (`_resolve_allowed_platform_tool_names`, which fails closed when the configuration cannot be read). The gate compared seven names (`_PLATFORM_TOOL_NAMES`) with a dispatcher that routes twelve: the three scratchpad tools and the two delegation tools reached their handlers with no declaration, and even when the configuration could not be read. The dispatcher's own description said that a model cannot get a platform tool its Assistant did not declare | **Gap, fixed**: GAP-31 (medium) | One registry of routed names and one decision (`services/tool_authority.py`); the dispatcher's gate, the MCP alias check and the platform's tool lists read it, and the dispatcher's branches are proved equal to it (INV-AUT-01, INV-AUT-02) | `git grep -n -A 10 "_PLATFORM_TOOL_NAMES: frozenset" 6943406 -- apps/core/src/api/entities_api/orchestration/mixins/tool_routing_mixin.py`; `pytest test_execution_authority.py -k "platform_tool or declaration or one_set_of_names"` |
| 9 | Native tools: what each tool may touch once it runs | `file_search` takes its store ids only from the Assistant's `tool_resources` (the model supplies `query_text` and nothing else) and `query_text_store` checks the Run's owner against the store (INV-KNW-03, INV-KNW-04); attachments are admitted through the ingestion lifecycle with an ownership check (INV-KNW-05); the web tools pass the outbound policy on every request (PI-06, INV-TOL-01); the scratchpad is the thread's own and owner-checked (INV-CNV-09); the code interpreter and the computer run in the sandbox ([013](../013-execution-sandbox/spec.md)) after Core's admission, which resolves only signed identities and an active Run (`_resolve_sandbox_owner`). Two edges: the computer-ticket signer fell back to a published default when its secret was missing (GAP-35), and file search put the text of a vector-store exception into the output that the model and the caller read (GAP-36) | **Verified**. **Gaps, fixed**: GAP-35 (low), GAP-36 (low) | INV-AUT-07 (no signer without a secret, and a scan: no production code reads a secret from the environment with a literal default); GAP-36 closes under INV-ARC-03 | `pytest test_knowledge.py test_tooling.py test_sandbox.py`; `pytest test_execution_authority.py -k "ticket_signer or secret or not_described"` |
| 10 | MCP integrations: registration, credential, destination | A registration, and the attachment of its tools to an Assistant, are owner-scoped (`McpRegistrationService`, `_assert_assistant_owner`; INV-TOL-03). A registration holds a credential id, and Core resolves the credential only when it opens the connection (`CredentialService`); the destination must be HTTPS and resolve to public addresses unless an operator allow-list names its exact origin (`resolve_mcp_destination`; INV-TOL-01, INV-TOL-02, INV-TOL-04) and is pinned to one origin and address for its lifetime (INV-TOL-05). An MCP alias cannot take the name of a routed tool (`_MCP_RESERVED_ROUTED_NAMES`), a second literal copy of the routed names | **Verified** | The copy of the routed names is replaced by the registry, so it cannot drift (INV-AUT-02) | `pytest test_tooling.py`; `git grep -n "def resolve_mcp_destination" 6943406 -- apps/core/src/api/entities_api/services/outbound_network_policy.py` |
| 11 | Consumer and MCP functions: who may call a function when the model names it | `_handover_to_consumer` resolves the names of the `function` definitions in the Assistant's configuration (`_resolve_authorized_consumer_tool_names`, which fails closed), answers an undeclared name with an error tool message and creates no Action, and only then looks up the MCP executor or hands the call to the client. No invariant and no test covered it (INV-AGT-04 covers how the definitions change, not the call) | **Verified, proof added** | INV-AUT-09: an undeclared name, a declaration of any other type, a malformed entry and an unreadable configuration each get the refusal and nothing runs | `pytest test_execution_authority.py -k "consumer_or_mcp or declaration_cannot_be_read"` |
| 12 | A model's request cannot grant itself anything | The gate reads the Assistant's stored configuration and nothing the model sends. A declared tool type authorises exactly the functions it provides; a function definition authorises only the scratchpad and delegation tools, never a sandboxed or outbound tool; the arguments name the tool they want and widen nothing. A Run's own `tools` and `tool_resources` overrides are stored and returned by the read model (`RunService.create_run`), and no code in `apps/core/src` reads them as an authority, so a Run can neither add nor remove what a model may call | **Verified** as a property (it was true of seven of the twelve names until GAP-31) | INV-AUT-01 and INV-AUT-09 prove it through the real dispatcher and the real consumer handover | `pytest test_execution_authority.py -k "platform_tool or declaration or consumer_or_mcp"`; `git grep -n "tools_override" 6943406 -- apps/core/src/api/entities_api/services/runs_service.py` |
| 13 | Where a prompt is sent | The vLLM and Ollama workers took the endpoint from a key of the Run's metadata, or of the request, before the registry of endpoints or the configured server. They use a plain HTTP client, outside the outbound policy that guards every other destination a tenant can influence. The inference route never forwarded the request's copy; the Run's was reachable from `POST /v1/runs` | **Gap, fixed**: GAP-33 (critical by the constitution's own scale: a server-side request that a tenant can point, reachable by any tenant that can create a Run, because the worker is chosen by the prefix of the model name, `vllm/` or `ollama/` (`InferenceProviderSelector`), and a Run's model is any non-blank string; not exercised against a real server) | The override is removed: the destination is the registry's or the configuration's, and a model that needs a registered route and has none is refused before any request is made (INV-AUT-05) | `git grep -n -e vllm_base_url -e ollama_base_url 6943406 -- apps/core/src`; `pytest test_execution_authority.py -k "where_the_server_sends or model_endpoint"` |
| 14 | Secrets and signers | Every other signer reads its key from the environment with no default and refuses to sign without it (`shell_execution_mixin`, `code_interpreter_mixin`, `generated_artifact_registration`, the services package since GAP-14); the sandbox side verifies with the same variable | **Verified**, one exception (row 9, GAP-35) | INV-AUT-07 | `git grep -n "SANDBOX_AUTH_SECRET" 6943406 -- apps/core/src` |
| 15 | Assistant sharing | A Run is admitted on an Assistant that the caller owns or that was shared with them (INV-RUN-02). A shared Assistant carries its MCP attachments (the executors are built from the Assistant's attachments, with the credential of the registration its owner attached, which the sharee never sees), while its vector stores answer only to their owner, so file search fails closed for a sharee | **By design in code; the policy is a decision** (M3) | Nothing | `git grep -n "def build_runtime_executors" 6943406 -- apps/core/src/api/entities_api/services/mcp_registration_service.py` |
| 16 | The sandbox token route | `POST /v1/tools/sandbox/authorize` signs a 60-second `sandbox_access` token for the key's owner and names no Assistant or Run; Core's admission (`POST /internal/sandbox/admission`, administrator key) re-resolves the owner from the signed claim and checks a computer ticket's room against the thread's owner and participants. Nothing in this repository calls the route (the SDK uses `GET /v1/computer/session`) | **By design or left over: a decision** (M2) | Nothing | `git grep -n "sandbox/authorize" 6943406 -- apps packages` |
| 17 | Authorisation code that nothing reaches | `ToolValidator` is built without a schema registry in most handlers; `VectorStoreDBService.attach_vector_store_to_assistant` has no owner check and no caller in Core; `constants/assistant.PLATFORM_TOOLS` is a second, unused list; `delegate_engineer_task` is routed to a handler that does not exist (the Network Engineer feature was backed out in February 2026) | **Observations** (M6) | Nothing | `git grep -n "attach_vector_store_to_assistant" 6943406 -- apps/core/src`; `git grep -n "def handle_delegate_engineer_task" 6943406 -- apps/core/src` (no output; the dispatcher calls it) |

The statements marked read were checked against the files named. Three are inferred and say so
where they occur: that nothing in front of Core refuses a model name with the prefix `vllm/` or
`ollama/` in a given deployment (row 13: the code selects the worker by that prefix and keeps no
list of model names), that an unreachable
`tools` override stays unreachable for a worker that is added later (row 12), and that no
request in the wild used the reserved Run metadata before the change (see M5).

### The eight deliverables and where each is answered

| Deliverable of the request | Answer | Where it is proved |
|---|---|---|
| Identify the existing authentication and authorisation controls | Rows 1 to 3, 8 to 11, 14; the boundary map in section 3 | INV-IAM-01 to 04, INV-IAM-07, INV-RUN-02, INV-RUN-06, INV-AUT-08 |
| Map the sensitive execution and trust boundaries | Section 3 | The invariant named in each row of the map |
| Investigate tenant isolation | Rows 4 and 5 | INV-IAM-08 (the route walk), INV-RUN-02, INV-CNV-04, INV-AUT-06 |
| Investigate agent identity and delegated permissions | Rows 6 and 7 | INV-AUT-03, INV-AUT-04, INV-LED-01 to 04, PI-07 |
| Verify the authorisation of native tool execution | Rows 8, 9 and 14 | INV-AUT-01, INV-AUT-02, INV-AUT-07, INV-KNW-03, INV-KNW-04, PI-06 |
| Evaluate the authorisation of MCP integrations | Rows 10, 11 and 15 | INV-TOL-01 to INV-TOL-05, INV-AUT-02, INV-AUT-09 |
| Verify that model-generated tool requests cannot independently grant execution privileges | Rows 12 and 13 | INV-AUT-01, INV-AUT-05, INV-AUT-09 |
| Produce a source-backed security gap analysis | This file, and [the baseline gap report](../001-platform-baseline/gap-report.md) (GAP-31 to GAP-36) | `test_registry.py` (every gap has a resolution, regression tests and a required mutant) |

## 3. The trust boundaries

```text
 caller ──API key──> Core routes ──ownership──> tenant resources (threads, assistants, runs, files, stores)
                       │                              ▲
                       │ client-written fields        │ foreign id == missing id (INV-IAM-08)
                       │ (Run metadata, Assistant     │
                       │  configuration, messages)    │
                       ▼                              │
        engine (one loop: ordinary chat, Agent Mode, research workers)
           │  identity = the Run row's owner (INV-AUT-04)
           │  engine bookkeeping = reserved keys (INV-AUT-03)
           ├── model call ──> endpoint chosen by the platform (INV-AUT-05)
           │
           │  the model's output is a request, never a grant
           ▼
        gate (services/tool_authority.py, INV-AUT-01, 02, 09)
           ├── platform handlers ──> sandbox (013) | outbound policy (PI-06) | knowledge (INV-KNW-03)
           └── consumer / MCP ──> the client (SDK)  or  an MCP server (INV-TOL-01 to 05)
```

| Boundary | Who decides | Where | Invariants |
|---|---|---|---|
| B1 caller to Core | the API key, its owner and the erasure fence | `get_api_key` | INV-IAM-01, INV-IAM-02, INV-IAM-04, INV-AUT-08 |
| B2 tenant to tenant | the owner of the resource, in the service that reads or writes it | every service; the route walk proves the answer is the same for a missing id | INV-IAM-08, INV-CNV-01 to 05, INV-RUN-02, INV-RUN-06, INV-AUT-06 |
| B3 client-written data to the engine | the platform: engine-owned keys are reserved, identity comes from the Run row | `run_metadata_policy.py`, `RunService`, the workers | INV-AUT-03, INV-AUT-04, INV-CNV-06 |
| B4 engine to a model provider | the operator's registry or configuration | the workers and `InferenceResolver` | INV-AUT-05, INV-INF-02 |
| B5 model output to a tool | the Assistant's declaration, read by the dispatcher | `tool_authority.py`, `tool_routing_mixin.py` | INV-AUT-01, INV-AUT-02, INV-AUT-09, INV-AUT-10 |
| B6 tool to generated code | the sandbox's isolation and Core's admission | `api/sandbox`, `sandbox_auth_router.py` | INV-SBX-01 to 09, PI-14, INV-AUT-07 |
| B7 tool to the network | the outbound policy | `outbound_network_policy.py`, the web reader | INV-TOL-01, INV-TOL-04, INV-TOL-05, PI-06 |
| B8 tool to tenant knowledge | the Run's owner against the store's owner | `query_text_store`, the ingestion lifecycle | INV-KNW-03 to INV-KNW-05 |
| B9 parent Run to child Run | the owner of the parent, the platform's tool set for the worker | `DelegationMixin`, `link_research_delegation` | PI-05, PI-07, INV-LED-01 to 04, INV-AUT-03, INV-AUT-04 |
| B10 any execution mode to the decision | one code path that depends on nothing that executes | `tool_authority.py`, `run_metadata_policy.py` | INV-AUT-10, INV-HRN-07 |

## 4. Decisions

- **D1. The platform decides, and the decision is a leaf.** `services/tool_authority.py` holds the
  one registry of routed names and the one function that turns an Assistant's declaration into the
  names it authorises; `services/run_metadata_policy.py` holds the one list of reserved Run
  metadata. Both import nothing that executes (INV-AUT-10), so ordinary chat, an Agent Mode Run,
  a research worker and a mode added later are decided by the same code, and the harness consumes
  the decision without owning a copy. Rejected: a policy engine or a new authorisation service
  (the request asks for none, and the decision is a set membership over data that exists).
- **D2. The registry is derived, not typed again.** The names a platform tool type provides come
  from `constants/tools.PLATFORM_TOOL_MAP`, which the context builder already reads to show the
  model its tools; the five orchestration names are the only literals. The dispatcher, the gate,
  the MCP alias check and the tests compare against the one set (INV-AUT-02). The expectation
  tables of the tests are written out by hand, so that a proof does not read its expectation from
  the code it judges.
- **D3. A function definition authorises only the orchestration tools.** The platform's own
  ephemeral Assistants declare the scratchpad and delegation tools as plain function definitions,
  so the gate must accept that spelling for exactly those names. A function with the name of a
  sandboxed or outbound tool authorises nothing: those need their platform type.
- **D4. Reserve the engine's keys; do not add a column.** The engine keeps its bookkeeping in the
  Run's metadata, and a column would be a schema release of a published wheel. Reserving the keys
  (a client write that names one is a 422, as for the reserved message metadata of INV-CNV-06)
  closes the hole with the field that exists, and the `trusted_metadata` flag that the engine's own
  entry point already carried is finally passed on. Rejected: moving the keys to new columns
  (a migration and a release for no extra safety once the keys are reserved) and stripping them
  silently (a client would not learn that its write was dropped, the lesson of GAP-05).
- **D5. Identity comes from the Run row.** Every worker takes the user it acts for from the owner
  of the Run, and no code reads that identity out of the metadata. This is the one place where an
  identity was taken from a field that the caller writes.
- **D6. Remove the endpoint override instead of gating it.** The override has no caller in the
  repository (three integration scripts passed it and the server never read it), the registry and
  the environment variables `VLLM_BASE_URL` and `OLLAMA_BASE_URL` serve every legitimate use, and
  a gated override would keep a second path to a destination that the outbound policy does not
  govern for these two workers. An operator who relied on the override sets the variable or
  registers the route.
- **D7. Refuse, do not widen, when a store is not the caller's.** The Assistant update looks a
  store up by id and owner, so a foreign id answers like a missing one (constitution I).
- **D8. A signer reads its secret when it signs and has no default.** The missing-secret case
  answers 500 in fixed words, as the sibling route already did; a scan keeps every production
  read of a secret free of a literal default.
- **D9. The list of open routes is closed.** INV-AUT-08 enumerates the routes of the real
  application and names the eight that do not authenticate; a new route that does not
  authenticate fails the suite until its author adds it with a reason.
- **D10. A new principle, XI.** The rules that bind every execution mode (a model's request is not
  an authorisation; a field a client can write is not a fact; a destination is the platform's
  choice) are not a feature note: they bind the dispatcher, the Run service, every worker and
  every execution mode that follows. The constitution gets principle XI "Authority is decided by
  the platform, never by the model or by a field a client can write" (v1.4.0).
- **D11. Severity follows the constitution's scale.** GAP-33 is critical because the scale names
  a server-side request forgery reachable by any tenant as critical; GAP-32 is high (an identity
  taken from a client-written field; reaching it needs another account's id); GAP-31 is medium
  (the calls spend the caller's own account); GAP-34 to GAP-36 are low.
- **D12. Nothing here depends on a lock.** The checks are set membership and string comparison in
  Python; they add no SQL statement (measured, section 5) and no row lock, so unlike the harness
  they need no MySQL proof.

## 5. Measured, before and after

- **Ordinary chat**: the SQL statements of a plain chat turn, an Action create and an Action end
  were counted with a listener on both trees; the numbers are in the pull request and in
  [quickstart.md](quickstart.md) section 5. The new checks run in Python, before the work they
  guard, and read no table.
- **The route walk**: 71 route and method pairs, about 7 seconds.
- **The proofs against the base**: run with `INVARIANTS_CODE_ROOT` pointing at a checkout of
  6943406, 3 of the 19 proofs of `test_execution_authority.py` pass (INV-AUT-08 and the two of
  INV-AUT-09: controls that existed and had no proof) and 16 fail, which is what a gap is: the
  modules of the fix are missing, an unreserved key is stored, the endpoint of the worker is
  the metadata's, a foreign store is read back, the signer has a default.
- **The kill list**: 40 new mutants (39 of the context and one in INV-ARC-03), all killed; one
  survivor was found and its cause fixed in the proof, not in the mutant (the scan for a secret
  with a default missed `os.getenv(name, "literal")`).
- **On the merged tree** (`dev` at 66792b8 merged into the branch): the fast suite passed (972
  tests, 134 seconds), the whole kill list killed 579 of 579 (688 seconds, none survived, none
  errored; one fragment, M-AUT01-06, followed the line that the merge changed), and
  `apps/core/tests/` gave 2452 passed and 103 skipped, as `dev` itself does.

## 6. Relation to each bounded context

| Context | Relation | What this change does there |
|---|---|---|
| [001 platform](../001-platform-baseline/spec.md) | Architecture rules apply | INV-ARC-03 (fixed words, GAP-36 closes under it); the baseline's counts, context map, plan, data model, tasks and gap report name the new context |
| [002 identity-access](../002-identity-access/spec.md) | Consumed | The API key, the erasure fence and the privilege levels are the controls that the open-route list (INV-AUT-08) and the route walk (INV-IAM-08) stand on; the route walk is one more proof of INV-IAM-08. `SECURITY.md` is corrected |
| [003 conversation](../003-conversation/spec.md) | Consumed | The scratchpad is the thread's own; the reserved message metadata of INV-CNV-06 is the model for the reserved Run metadata |
| [004 agent-configuration](../004-agent-configuration/spec.md) | Consumed and changed | The Assistant's declaration is the one input of the tool gate (INV-AUT-01, INV-AUT-09); an update names only the caller's own vector stores (INV-AUT-06) |
| [005 run-execution](../005-run-execution/spec.md) | Extended | `RunService` refuses reserved metadata on the three client write paths and the engine's own entry point marks its writes as trusted (INV-AUT-03); the acting identity is the Run's owner (INV-AUT-04) |
| [006 execution-ledger](../006-execution-ledger/spec.md) | Consumed | Delegation links, epochs and the owner-scoped lineage are the delegated-permission controls (row 7); unchanged |
| [007 inference-accounting](../007-inference-accounting/spec.md) | Consumed | Where a model call is sent is the platform's choice (INV-AUT-05); admission and settlement are untouched |
| [008 knowledge](../008-knowledge/spec.md) | Consumed | Store ids come from the Assistant, the owner is checked at search time (INV-KNW-03, INV-KNW-04); file search no longer describes a failing store (GAP-36) |
| [009 tool-integration](../009-tool-integration/spec.md) | Extended | The routed-tool registry, the platform gate and the consumer and MCP gate are proved (INV-AUT-01, 02, 09); the outbound policy and MCP registration are consumed unchanged |
| [010 training](../010-training/spec.md) | Not changed | No relation |
| [011 distribution-licensing](../011-distribution-licensing/spec.md) | Not changed | The change ships in the Core image; it adds no key, no licence check and no generated setting |
| [012 client-sdk](../012-client-sdk/spec.md) | Not changed | A client that wrote a reserved Run metadata key now gets a 422; the SDK does not send one. No status and no route is added |
| [013 execution-sandbox](../013-execution-sandbox/spec.md) | Consumed and changed | The computer-ticket signer refuses without its secret (INV-AUT-07); the sandbox's isolation is unchanged |
| [014 agent-harness](../014-agent-harness/spec.md) | Cross-cutting, decoupled | The harness consumes the decision and owns none of it: it imports no tool authority, and its own proof that Agent Mode does not change which tools a model may call (INV-HRN-07) passes unchanged. The decision modules import nothing of the harness or the engine (INV-AUT-10) |
| [015 execution-authority](spec.md) | Owner | INV-AUT-01 to INV-AUT-10, GAP-31 to GAP-36 |

## 7. Assumptions made (no sign-off was waited for)

- The existing Assistant declaration is the authority for what a model may call, as the dispatcher
  already says; no per-Run or per-key override was added (rows 3 and 12).
- A client that wrote a reserved key into a Run's metadata did so by mistake or in an attack; no
  documented use of those keys by a client exists in the repository, the SDK or its examples.
- Fields that a client may write and that no code reads as an authority are not gaps. Those that
  the engine does read are listed in `run_metadata_policy.py`, and a new one must be added there.
- Severity follows the constitution's scale. In the code, any tenant that can create a Run
  selects the vLLM or Ollama worker by the prefix of a model name; what stands in front of Core
  and what Core's network can reach in a given deployment were out of reach, so the gap was rated
  by what the code allows and not exercised against a real server.
- Production and the cloud account were out of reach and were not examined. The private portal
  was read on 2026-12-16 for its calls into Core only (code reading, no live run): none of the
  five changes that a caller or an operator can see (plan.md, Constraints) breaks a call that it
  makes, and the roles that the platform builds for deep research keep exactly the tools they use
  (INV-AUT-01). The governance documents that `apps/core/AGENTS.md` refers to were read the same
  day.

## 8. Left to the maintainer

- **M1.** API keys have no scopes: a key acts with all the rights of its owner (and an
  administrator or protected key with its own). Least-privilege keys (read only, one Assistant, a
  list of tools) would need a column in the ORM (a package release), a check where the key is
  resolved and an SDK change. No requirement was shown, so none was built, and `SECURITY.md` no
  longer says that keys can be scoped.
- **M2.** `POST /v1/tools/sandbox/authorize` signs a 60-second execution token for any key holder
  without naming an Assistant or a Run, so the opt-in of INV-AUT-01 does not apply to a person who
  calls it directly. Core's admission re-resolves the owner from the signed claim, so the code
  runs as the caller in the caller's own sandbox (INV-SBX-04). Nothing in this repository calls
  the route. Decide whether to remove it or bind it to an Assistant's declaration.
- **M3.** What a share carries. A tenant that was shared an Assistant can run it; its MCP tools
  then run with the credential of the registration that its owner attached, and its vector stores
  answer only to their owner. Decide which tools a share is meant to give.
- **M4.** Reserved names. The common schema reserves nine names (`PLATFORM_TOOLS` in
  `packages/common`) and not the five orchestration names, because the platform's own ephemeral
  Assistants declare those as functions. A tenant's function with the name of one of them is
  authorised by the gate and routed to the platform handler instead of to the client. Reserve
  the names for tenants at creation (a release of `packages/common`), or keep it as the opt-in.
- **M5.** Runs written before this change keep their metadata. The engine no longer reads an owner
  out of it, but it still reads `scratch_pad_thread` (bounded by the scratchpad's owner check,
  INV-CNV-09) and `delegated_model` (a model name for the owner's own child Run). An operator who
  wants to know whether the keys were ever written by a client can compare them with the Run's
  owner; the query is in the private report.
- **M6.** Leftovers that nothing reaches (row 17): the unused `ToolValidator` registry, the
  unguarded `VectorStoreDBService.attach_vector_store_to_assistant`, the second `PLATFORM_TOOLS`
  list in `constants/assistant.py`, and `delegate_engineer_task`, which the gate authorises when
  an Assistant declares it and which the dispatcher routes to a handler that was backed out in
  February 2026 (a call raises `AttributeError`; what the worker does next was not traced).
  Remove them, or restore the feature.
- **M7.** The web reader's cache is keyed by URL and not by tenant, so two tenants that read the
  same public page share a cached copy. No tenant data is in the key or the value, since the
  outbound policy admits public addresses only; key it by tenant if the cache ever holds more.
- **M8.** Future senders. The Assistant schemas accept `webhook_url` and `webhook_secret` and Core
  has no column and no sender for them. Whatever sends to a tenant-supplied URL must pass the
  outbound policy (constitution VI), as MCP and the web reader do.
- **M9.** `current_turn` is in the fields a Run's owner may patch (`MUTABLE_RUN_FIELDS`), so an
  owner can reset the turn budget that the harness counts against the Run (014). The budget limits
  the platform's own loop, not the owner, who can start a new Run; reserve the field if it must
  bind the owner.
- **M10.** Repository rules: the root `AGENTS.md` still says that `packages/` and `apps/` are not
  edited until the cutover (this and earlier pull requests edit `apps/core`), and
  `apps/core/AGENTS.md` points to governance documents and a project board in a private
  repository. A cloud session's GitHub access does not reach them; this work read them on
  2026-12-16, at the maintainer's request, after first concluding that they were out of reach.
  Decide how an agent session is meant to reach them.

## 9. Alternatives considered

| Alternative | Why not |
|---|---|
| A policy engine or an authorisation service | A new moving part for a decision that is set membership over data that exists; the request forbids a parallel system |
| Per-key scopes now | No requirement is shown, a column is a release of the ORM, and the gap list does not depend on it (M1) |
| Move the engine's bookkeeping out of the Run's metadata | A schema release for no extra safety once the keys are reserved (D4) |
| Strip reserved keys silently | A client would not learn that its write was dropped (GAP-05's lesson) |
| Gate the endpoint override with the outbound policy | Keeps a second path to a destination for no legitimate caller (D6) |
| Tie the gate to Agent Mode | The gate must be the same in every mode; INV-HRN-07 and INV-AUT-10 prove it is |
| Let a Run's `tools` override authorise | A client could widen what a model may call; the Assistant's owner is the authority (row 12) |
