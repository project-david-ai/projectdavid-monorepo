# Research: Execution authority

**Date**: 2026-12-16 | **Base**: `dev` at 6943406 | **Spec**: [spec.md](spec.md)

This file answers the investigation that the feature request asked for before any mechanism was
proposed, records the decisions that followed, and lists what is left to the maintainer. Every
claim says how it is known: **read** (in the code at the base commit, with the file and the
symbol), **measured** (by a test of this suite, named) or **inferred** (reasoned, not run). Line
numbers are not quoted because the change moves them; a symbol and a command find the place, and
`git grep -n PATTERN 6943406 -- PATH` shows the base without checking it out.

The work came in two steps in one pull request. The investigation found six gaps (GAP-31 to
GAP-36) and listed the findings that it had left for the maintainer (M1 to M10). The maintainer
then asked why those were not fixed in the same pull request, and they were: eight more gaps
(GAP-37 to GAP-44) were registered and closed, and the four items that are product decisions with
no single right answer (M1, M2, M3, M10) were built in the safest form that keeps existing
behaviour, or left alone. The maintainer then decided M10: the instruction files are updated in
this pull request, and they are (D25). The maintainer's review of 2026-12-17 accepted M1, M2 and
M3 as built, deferred keys with finer permissions to a separate piece of work, and set functional
acceptance on the development images before production (section 8).

After the investigation `dev` moved to 66792b8 (the agent orchestration stability change) and then
to ef5b9ac (the release candidate of that change, which touches only versions and a changelog).
Both were merged into this branch. The findings, the references and the commands in this file
describe the base, where the gaps were found; the first merge had one conflict, in the method that
builds the set of platform tools an Assistant may use (the decision of `services/tool_authority.py`
stays, and a research worker still never holds the scratchpad write tool), and the proofs were run
again on the merged tree (section 5).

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

The classification below therefore uses six words. **Verified** is a control that exists and is
proved by an invariant. **Verified, proof added** is one that exists and that nothing proved until
now. **Gap, fixed** is a control that exists but fails at an edge, registered as a gap and closed
in the same change. **Decision, built** is a product choice with no single right answer: the
safest form that keeps existing behaviour was built, and the alternative is named for the
maintainer, who accepted all three as built on 2026-12-17. **Left to the maintainer** is
something that this change does not touch and that only the maintainer can settle. **By design**
is behaviour that looks like a gap and is
not one.

## 2. Classification

How to reproduce: the command in the last column. "Base" means 6943406, before this change.
`pytest` commands run in `tests/invariants` (setup: [001 quickstart](../001-platform-baseline/quickstart.md)).
A `git grep -l` lists file names only, on purpose (row 22).

| # | Capability or boundary | State at the base (read) | Classification | What this change does | Reproduce |
|---|---|---|---|---|---|
| 1 | Authentication of a caller | `get_api_key` (`dependencies.py`) admits a key only if it is active, unexpired, its secret verifies against a salted bcrypt hash and its owner has no erasure receipt; every failure answers 401 in the same words. `get_current_user` and `get_protected_service_key` build on it | **Verified** (INV-IAM-01, INV-IAM-02, INV-IAM-04) | Nothing; INV-AUT-08 and INV-AUT-11 build on it | `pytest test_iam.py`; `git grep -n "def get_api_key" 6943406 -- apps/core/src/api/entities_api/dependencies.py` |
| 2 | Which routes authenticate | Eight routes carry no API-key dependency: the root greeting, the health probe, the API description, two documentation pages and the OAuth redirect page, the signed file download (the link's signature is the credential, PI-10) and the completions route (which authenticates inside its handler, before it looks anything up). `apps/core/SECURITY.md` said that "there is no unauthenticated surface" | **Verified, proof added**; the sentence was inexact | INV-AUT-08: the open routes are a closed list with a reason each, and a route added without authentication fails until its author lists it. `SECURITY.md` now says what is open | `pytest test_execution_authority.py -k every_route_authenticates`; `git grep -c "Depends(get_api_key)" 6943406 -- apps/core/src/api/entities_api/routers` |
| 3 | Levels of privilege and what a key may do | Three kinds of key: ordinary (acts as its owner), administrator (the owner's `is_admin` flag is read from the database on every request) and protected service key (`ApiKey.is_protected`; it reaches the Playground's own assistants and is never listed, revealed or revoked through self-service). `ApiKey` has no scope: a key could not be made to do less than its owner, so a key handed to a dashboard or a job was the account. `SECURITY.md` said that keys "can be scoped" | **Verified** for the three kinds (INV-IAM-03, INV-IAM-07, INV-RUN-07, INV-AGT-02). **Decision, built** for a fourth kind, a read-only key (M1, accepted 2026-12-17) | A key made with `read_only=true` carries the server-issued prefix `ro_`, may use GET, HEAD and OPTIONS and is refused (403, fixed words) for every other method wherever a key is resolved, with no column and no schema release (INV-AUT-11, D13). `SECURITY.md` says what is true | `pytest test_execution_authority_boundaries.py -k "read_only"`; `git grep -n -A 22 "^class ApiKey" 6943406 -- packages/orm/src/projectdavid_orm/projectdavid_orm/models.py` |
| 4 | Tenant isolation: a resource named in the path | A second tenant that names the first tenant's id gets the answer for an id that does not exist, in status and in words. The proof was one service at a time (GAP-10, closed 2026-12-12). **Measured** over the whole route table: 71 route and method pairs that take a path parameter were called as a second tenant with a foreign id and with a missing id, and the two answers were equal in status and text on all 71 (404 or 403 for both; an empty list for the two list routes). Three kinds of id the suite cannot create (an MCP registration, a provider key, an inference attempt) are proved by their own aggregates (INV-TOL-03, INV-INF-05, INV-INF-02, INV-INF-03) | **Verified** (INV-IAM-08, GAP-10); **proof extended** to the route table | The walk is a permanent test: a route that is added with a kind of path parameter it cannot fill fails until the walk learns it or the parameter is listed with the proof that covers it | `pytest test_iam.py -k every_route_that_names_a_resource` |
| 5 | Tenant isolation: ids inside a request body or query | Creating a Run, a message or an Action with another tenant's thread, assistant or Run answers 404 (`RunService._assert_assistant_access`, the thread lock, the message and Action services; INV-RUN-02, INV-CNV-04); a list filtered by a foreign thread returns nothing. **Measured** with a throwaway probe of the in-process application, not kept: the existing invariants prove the same through the services. One lookup did not carry the owner: an Assistant update that named a vector store looked it up by id alone and answered with the store's record (GAP-34). The Assistant a message names is row 20 | **Verified** for admission and lists. **Gap, fixed**: GAP-34 (low) | The lookup filters on the caller's ownership, so a foreign store answers like a missing one (INV-AUT-06) | `pytest test_runs.py test_conversation.py`; `pytest test_execution_authority.py -k vector_store` |
| 6 | Agent identity: which user an execution acts as | The Run row's `user_id` is the owner. At the base the workers took the acting user from a key of the Run's metadata before the Run's owner, and the metadata is a field the client fills when it creates or changes a Run (`POST /v1/runs`, `PUT /v1/runs/{run_id}/metadata`, `PATCH /v1/runs/{run_id}/fields`). The flag that separates the engine's writes from a client's (`trusted_metadata`) existed in `NativeExecutionService.create_run` and was never passed on | **Gap, fixed**: GAP-32 (high) | The engine's keys are reserved: a client write that names one is refused (422) and changes nothing (INV-AUT-03); every worker takes its identity from the Run's owner and nothing reads it from the metadata (INV-AUT-04) | `git grep -n "meta_data" 6943406 -- apps/core/src/api/entities_api/orchestration/workers/base_workers`; `pytest test_execution_authority.py -k "bookkeeping or reserved_key or owner_of_a_run"` |
| 7 | Delegated permissions: child Runs and ephemeral workers | A delegated child Run is created by the engine under the parent's owner, with the tools that the platform chose for the ephemeral worker (`create_ephemeral_worker_assistant`: the model cannot add one); `link_research_delegation` refuses a link whose owners differ; the child's epoch sits under the root's and the lineage is readable by the owner only (PI-07). What delegation spends is the caller's own account. The model a delegation uses was read from the parent's metadata (`delegated_model`) | **Verified** (INV-LED-01 to INV-LED-04, INV-LED-07, PI-05, PI-07, PI-12). Two edges fixed: the delegation tools were not behind the gate (GAP-31) and the delegated model was a client field (GAP-32) | INV-AUT-01 (with a proof that the platform's own research roles keep exactly the tools they use) and INV-AUT-03 | `pytest test_execution_ledger.py`; `git grep -n "def link_research_delegation" 6943406 -- apps/core/src/api/entities_api/services/native_execution_service.py` |
| 8 | Native tools: who may call which tool | `ToolRoutingMixin.process_tool_calls` refuses a platform tool that the Assistant did not declare (`_resolve_allowed_platform_tool_names`, which fails closed when the configuration cannot be read). The gate compared seven names (`_PLATFORM_TOOL_NAMES`) with a dispatcher that routes twelve: the three scratchpad tools and the two delegation tools reached their handlers with no declaration, and even when the configuration could not be read. The dispatcher's own description said that a model cannot get a platform tool its Assistant did not declare | **Gap, fixed**: GAP-31 (medium) | One registry of routed names and one decision (`services/tool_authority.py`); the dispatcher's gate, the MCP alias check and the platform's tool lists read it, and the dispatcher's branches are proved equal to it (INV-AUT-01, INV-AUT-02) | `git grep -n -A 10 "_PLATFORM_TOOL_NAMES: frozenset" 6943406 -- apps/core/src/api/entities_api/orchestration/mixins/tool_routing_mixin.py`; `pytest test_execution_authority.py -k "platform_tool or declaration or one_set_of_names"` |
| 9 | Native tools: what each tool may touch once it runs | `file_search` takes its store ids only from the Assistant's `tool_resources` (the model supplies `query_text` and nothing else) and `query_text_store` checks the Run's owner against the store (INV-KNW-03, INV-KNW-04); attachments are admitted through the ingestion lifecycle with an ownership check (INV-KNW-05); the web tools pass the outbound policy on every request (PI-06, INV-TOL-01); the scratchpad is the thread's own and owner-checked (INV-CNV-09); the code interpreter and the computer run in the sandbox ([013](../013-execution-sandbox/spec.md)) after Core's admission, which resolves only signed identities and an active Run (`_resolve_sandbox_owner`). Two edges: the computer-ticket signer fell back to a published default when its secret was missing (GAP-35), and file search put the text of a vector-store exception into the output that the model and the caller read (GAP-36) | **Verified**. **Gaps, fixed**: GAP-35 (low), GAP-36 (low) | INV-AUT-07 (no signer without a secret, and a scan: no production code reads a secret from the environment with a literal default); GAP-36 closes under INV-ARC-03 | `pytest test_knowledge.py test_tooling.py test_sandbox.py`; `pytest test_execution_authority.py -k "ticket_signer or secret or not_described"` |
| 10 | MCP integrations: registration, credential, destination | A registration, and the attachment of its tools to an Assistant, are owner-scoped (`McpRegistrationService`, `_assert_assistant_owner`; INV-TOL-03). A registration holds a credential id, and Core resolves the credential only when it opens the connection (`CredentialService`); the destination must be HTTPS and resolve to public addresses unless an operator allow-list names its exact origin (`resolve_mcp_destination`; INV-TOL-01, INV-TOL-02, INV-TOL-04) and is pinned to one origin and address for its lifetime (INV-TOL-05). An MCP alias cannot take the name of a routed tool (`_MCP_RESERVED_ROUTED_NAMES`), a second literal copy of the routed names | **Verified** | The copy of the routed names is replaced by the registry, so it cannot drift (INV-AUT-02) | `pytest test_tooling.py`; `git grep -n "def resolve_mcp_destination" 6943406 -- apps/core/src/api/entities_api/services/outbound_network_policy.py` |
| 11 | Consumer and MCP functions: who may call a function when the model names it | `_handover_to_consumer` resolves the names of the `function` definitions in the Assistant's configuration (`_resolve_authorized_consumer_tool_names`, which fails closed), answers an undeclared name with an error tool message and creates no Action, and only then looks up the MCP executor or hands the call to the client. No invariant and no test covered it (INV-AGT-04 covers how the definitions change, not the call) | **Verified, proof added** | INV-AUT-09: an undeclared name, a declaration of any other type, a malformed entry and an unreadable configuration each get the refusal and nothing runs | `pytest test_execution_authority.py -k "consumer_or_mcp or declaration_cannot_be_read"` |
| 12 | A model's request cannot grant itself anything | The gate reads the Assistant's stored configuration and nothing the model sends. A declared tool type authorises exactly the functions it provides; a function definition authorises only the scratchpad and delegation tools, never a sandboxed or outbound tool; the arguments name the tool they want and widen nothing. A Run's own `tools` and `tool_resources` overrides are stored and returned by the read model (`RunService.create_run`), and no code in `apps/core/src` reads them as an authority, so a Run can neither add nor remove what a model may call | **Verified** as a property (it was true of seven of the twelve names until GAP-31) | INV-AUT-01 and INV-AUT-09 prove it through the real dispatcher and the real consumer handover | `pytest test_execution_authority.py -k "platform_tool or declaration or consumer_or_mcp"`; `git grep -n "tools_override" 6943406 -- apps/core/src/api/entities_api/services/runs_service.py` |
| 13 | Where a prompt is sent | The vLLM and Ollama workers took the endpoint from a key of the Run's metadata, or of the request, before the registry of endpoints or the configured server. They use a plain HTTP client, outside the outbound policy that guards every other destination a tenant can influence. The inference route never forwarded the request's copy; the Run's was reachable from `POST /v1/runs` | **Gap, fixed**: GAP-33 (critical by the constitution's own scale: a server-side request that a tenant can point, reachable by any tenant that can create a Run, because the worker is chosen by the prefix of the model name, `vllm/` or `ollama/` (`InferenceProviderSelector`), and a Run's model is any non-blank string; not exercised against a real server) | The override is removed: the destination is the registry's or the configuration's, and a model that needs a registered route and has none is refused before any request is made (INV-AUT-05) | `git grep -n -e vllm_base_url -e ollama_base_url 6943406 -- apps/core/src`; `pytest test_execution_authority.py -k "where_the_server_sends or model_endpoint"` |
| 14 | Secrets and signers | Every other signer reads its key from the environment with no default and refuses to sign without it (`shell_execution_mixin`, `code_interpreter_mixin`, `generated_artifact_registration`, the services package since GAP-14); the sandbox side verifies with the same variable | **Verified**, one exception (row 9, GAP-35) | INV-AUT-07 | `git grep -n "SANDBOX_AUTH_SECRET" 6943406 -- apps/core/src` |
| 15 | Assistant sharing | A Run is admitted on an Assistant that the caller owns or that was shared with them (INV-RUN-02). A shared Assistant carries its MCP attachments (the executors are built from the Assistant's attachments, with the credential of the registration its owner attached, which the sharee never sees), while its vector stores answer only to their owner, so file search fails closed for a sharee | **Decision, built** (M3, accepted 2026-12-17): a share carries the use of the Assistant and never the credential | The behaviour is kept and proved: nothing a sharee can read returns a token, a header or a credential reference, and the executor acts as the owner of the registration with that registration's own credential (INV-AUT-17) | `pytest test_execution_authority_boundaries.py -k share_lets_the_sharee`; `git grep -n "def build_runtime_executors" 6943406 -- apps/core/src/api/entities_api/services/mcp_registration_service.py` |
| 16 | The standalone sandbox token | `POST /v1/tools/sandbox/authorize` signs a 60-second `sandbox_access` token for the key's owner and names no Assistant or Run; Core's admission (`POST /internal/sandbox/admission`, administrator key) re-resolves the owner from the signed claim and, for this kind of token, admits running code only (never a computer session, a room or a viewer's role). Nothing in this repository calls the route (the SDK uses `GET /v1/computer/session`, which mints a 30-second observation-only viewer ticket) | **Decision, built** (M2, accepted 2026-12-17): kept, and bounded by proof. **Removed 2026-12-29** at the maintainer's request (T051) | The route takes nothing but the authenticated key; the token carries the owner, its issue and expiry (sixty seconds apart) and its type; admission admits it for running code for its owner and nothing else; a read-only key cannot ask for one (INV-AUT-12) | `pytest test_execution_authority_boundaries.py -k sandbox_token`; `git grep -n "sandbox/authorize" 6943406 -- apps packages` |
| 17 | Authorisation code that nothing reaches | `ToolValidator` is built without a schema registry in most handlers (it validates arguments and is not a control: nothing relies on it to authorise); `VectorStoreDBService.attach_vector_store_to_assistant` and its detach twin have no owner check and no caller in Core; `constants/assistant.PLATFORM_TOOLS` is a second, unused list; `delegate_engineer_task` is routed to a handler that does not exist (the Network Engineer feature was backed out in February 2026), so a call that the gate authorises raised `AttributeError` | **Gap, fixed**: GAP-42 (low) and GAP-43 (low); the unused list is removed; `ToolValidator` is an **observation** with no change (it authorises nothing) | The two vector-store methods are removed and the Assistant service is the only writer of the link (INV-AUT-06); the second list is removed; the call of the removed tool is answered in fixed words that name only the tool, as a failed Action, and the Run goes on (INV-AUT-22) | `git grep -n "attach_vector_store_to_assistant" 6943406 -- apps/core/src`; `git grep -n "def handle_delegate_engineer_task" 6943406 -- apps/core/src` (no output; the dispatcher calls it); `pytest test_execution_authority_boundaries.py -k "removed_engineer or attaches_a_vector_store"` |
| 18 | Names a tenant may give its own functions | The common schema reserves nine names for platform tools (`PLATFORM_TOOLS` in `packages/common`) and not the five orchestration names (the scratchpad and delegation tools), because the platform's own ephemeral Assistants declare those as functions. A tenant's function with the name of one of them was authorised by the gate and routed to the platform's handler instead of to the tenant's client | **Gap, fixed**: GAP-41 (low) | Creating or changing an Assistant through the API answers 422 for such a name and stores nothing; the platform's own Assistants are built inside Core and still authorise their tools; `packages/common` is not changed (no release) (INV-AUT-13, D20) | `git grep -n -A 12 "^PLATFORM_TOOLS" 6943406 -- packages/common/src/projectdavid_common/constants/tools.py`; `pytest test_execution_authority_boundaries.py -k "orchestration_tool or reserved_name"` |
| 19 | The turn counter | `current_turn` is among the fields a Run's owner may patch (`MUTABLE_RUN_FIELDS`), so an owner could reset the counter that the harness counts the turn budget against ([014](../014-agent-harness/spec.md)) | **Gap, fixed**: GAP-39 (low) | A client's field patch that names the counter is refused whole (422, naming the field); the engine writes it through its own entry point as before (INV-AUT-14) | `git grep -n -A 8 "^MUTABLE_RUN_FIELDS" 6943406 -- apps/core/src/api/entities_api/services/runs_service.py`; `pytest test_execution_authority_boundaries.py -k turn_counter` |
| 20 | The Assistant a message names | A message created, answered with a tool output or saved as an assistant message over HTTP stored the Assistant id it was given and checked nothing about it, while Run admission applies a rule to the same id (the caller owns the Assistant or it was shared with them, and anything else answers like an id that does not exist) | **Gap, fixed**: GAP-38 (low) | The rule moves to one function (`services/assistant_access.py`) that Run admission and the message service both read; the routes hand over the kind of key, so a protected service key keeps reaching its own Assistants; the engine, which writes with no caller, is unchanged (INV-AUT-15, D17) | `git grep -n "assistant_id" 6943406 -- apps/core/src/api/entities_api/services/message_service.py`; `pytest test_execution_authority_boundaries.py -k "names_only_an_assistant or message_routes or engine_still_records"` |
| 21 | The web reader's cache | The cache key carried the URL and no tenant (`web_session:v3:<hash>`, `web_favicon:<hash>`), so two tenants that read the same page shared one cached copy, and a tenant could scroll, search or fetch the icon of a page that only another tenant had loaded. The value was what the server had fetched from a public address for someone else (the outbound policy admits public addresses only), and a hit told the second tenant that the page had been read | **Gap, fixed**: GAP-40 (low) | Every key carries a digest of the tenant (`web_session:v4:<tenant>:<hash>`, `web_favicon:v2:<tenant>:<hash>`); the engine takes the tenant from the owner of the Run (one read per Run, never a tool argument), the HTTP web tools from the owner of the key, and a scan proves that nothing reaches the reader without a view of one tenant (INV-AUT-16, D18) | `git grep -n -e "web_session:" -e "web_favicon:" 6943406 -- apps/core/src`; `pytest test_execution_authority_boundaries.py -k "tenant_loaded or engines_web_tools or http_web_tools or web_reader_is_reached"` |
| 22 | Credentials in source | Two constants files (Core's `constants/platform.py` and the common package's) carried a database connection URL with a literal password, which no code read, and two commented lines of the migration tool's configuration (`alembic.ini`) carried another. The value is in the history of this repository and in the published releases of the common package | **Gap, fixed**: GAP-37 (high, a credential in a public source tree) | Both constants are gone (the common package's reads `DIRECT_DATABASE_URL` from the environment and is empty when it is unset), the comment uses a placeholder, and a scan of `apps` and `packages` fails the build on a password inside a connection URL, naming the file and the line and never the password (INV-AUT-18, D16). Removing a value from the tree does not remove it from history or from published releases: whoever owns a database that the value ever opened has to rotate it (M11) | `git grep -l -F DIRECT_DATABASE_URL 6943406 -- apps packages` (file names only: never print the lines); `pytest test_execution_authority_boundaries.py -k "matcher or password_in_a_url or no_database_credential"` |
| 23 | The training application's key check | The training application ships alone and authenticates a key on its own (`api/training/dependencies.py`): it looked the key up by prefix, verified the hash and stopped there. It did not apply the erasure fence of the main API (INV-IAM-02) and had no notion of the kind of a key | **Gap, fixed**: GAP-44 (medium) | The application refuses a key whose owner has an erasure receipt like an invalid key and a read-only key for every unsafe method, from its own small copy of the two rules (it imports nothing from the main API, as it ships alone, and takes only the key model from an ORM whose release in the image is older than the main API's), and a proof compares the copies (INV-AUT-21, D19) | `git grep -n -E "ApiKey|is_active|verify_key" 6943406 -- apps/core/src/api/training/dependencies.py`; `pytest test_execution_authority_boundaries.py -k "training_application or training_copy"` |
| 24 | Webhook fields | The Assistant schemas accept `webhook_url` and `webhook_secret`; Core has no column and no sender for them | **Verified, proof added** | INV-AUT-19: nothing stores or reads the two fields, so no sender exists; one that is added must pass the outbound policy (constitution VI) and change the proof (M8) | `git grep -n -E "webhook_(url\|secret)" 6943406 -- apps/core/src packages/orm packages/common`; `pytest test_execution_authority_boundaries.py -k webhook_fields` |
| 25 | Runs written before the change | A Run keeps the metadata it was written with. The engine no longer reads an owner out of it, but it still reads `scratch_pad_thread` (bounded by the scratchpad's owner check, INV-CNV-09) and `delegated_model` (a model name for the owner's own child Run) | **Decision, built** (M5): a read-only way to find out | `daemons/run_metadata_audit.py` lists the Runs a client wrote into (an owner that is not the Run's, a lineage that belongs to someone else, a removed endpoint override); it only reads and prints ids and key names (INV-AUT-20) | `pytest test_execution_authority_boundaries.py -k audit` |
| 26 | The instruction files for agents | The root `AGENTS.md` said that `packages/` and `apps/` are not edited until the cutover (this and every earlier pull request of the series edits `apps/core`), that `main` is frozen and that nothing is published; `apps/core/AGENTS.md` (and the same block in the files of common, the SDK and the platform package) and the constitution's workflow section pointed to governance documents and a project board in a private repository, and told a session that could not read them to stop before it began | **Corrected** on the maintainer's decision (M10, D25) | The files say how the repository works since the cutover; the governance block is a paraphrase of the private documents that a session without access can follow | `git grep -n -e "until the cutover" -e "private" 6943406 -- AGENTS.md apps/core/AGENTS.md` shows what they said at the base |

The statements marked read were checked against the files named. Three are inferred and say so
where they occur: that nothing in front of Core refuses a model name with the prefix `vllm/` or
`ollama/` in a given deployment (row 13: the code selects the worker by that prefix and keeps no
list of model names), that an unreachable `tools` override stays unreachable for a worker that is
added later (row 12), and that no request in the wild used the reserved Run metadata or the turn
counter before the change (rows 6, 19 and 25: the audit program is how an operator finds out).

### The eight deliverables and where each is answered

| Deliverable of the request | Answer | Where it is proved |
|---|---|---|
| Identify the existing authentication and authorisation controls | Rows 1 to 3, 8 to 11, 14, 23; the boundary map in section 3 | INV-IAM-01 to 04, INV-IAM-07, INV-RUN-02, INV-RUN-06, INV-AUT-08, INV-AUT-11, INV-AUT-21 |
| Map the sensitive execution and trust boundaries | Section 3 | The invariant named in each row of the map |
| Investigate tenant isolation | Rows 4, 5, 20 and 21 | INV-IAM-08 (the route walk), INV-RUN-02, INV-CNV-04, INV-AUT-06, INV-AUT-15, INV-AUT-16 |
| Investigate agent identity and delegated permissions | Rows 6, 7, 15, 16 and 19 | INV-AUT-03, INV-AUT-04, INV-AUT-12, INV-AUT-14, INV-AUT-17, INV-LED-01 to 04, PI-07 |
| Verify the authorisation of native tool execution | Rows 8, 9, 14, 17 and 18 | INV-AUT-01, INV-AUT-02, INV-AUT-07, INV-AUT-13, INV-AUT-22, INV-KNW-03, INV-KNW-04, PI-06 |
| Evaluate the authorisation of MCP integrations | Rows 10, 11 and 15 | INV-TOL-01 to INV-TOL-05, INV-AUT-02, INV-AUT-09, INV-AUT-17 |
| Verify that model-generated tool requests cannot independently grant execution privileges | Rows 12, 13 and 18 | INV-AUT-01, INV-AUT-05, INV-AUT-09, INV-AUT-13 |
| Produce a source-backed security gap analysis | This file, and [the baseline gap report](../001-platform-baseline/gap-report.md) (GAP-31 to GAP-44) | `test_registry.py` (every gap has a resolution, regression tests and a required mutant) |

## 3. The trust boundaries

```text
 caller ──API key──> Core routes ──ownership──> tenant resources (threads, assistants, runs, files, stores)
   │ the kind of key (INV-AUT-11)  │                       ▲
   │ ro_ : GET, HEAD, OPTIONS only │ client-written fields │ foreign id == missing id (INV-IAM-08)
   │                               │ (Run metadata, Assistant configuration, messages,
   ▼                               │  the Assistant a message names: INV-AUT-15)
 training application (own copy)   ▼
                      engine (one loop: ordinary chat, Agent Mode, research workers)
                         │  identity = the Run row's owner (INV-AUT-04)
                         │  engine bookkeeping = reserved keys and counter (INV-AUT-03, INV-AUT-14)
                         ├── model call ──> endpoint chosen by the platform (INV-AUT-05)
                         │
                         │  the model's output is a request, never a grant
                         ▼
                      gate (services/tool_authority.py, INV-AUT-01, 02, 09)
                         ├── platform handlers ──> sandbox (013) | outbound policy (PI-06) | knowledge (INV-KNW-03)
                         │                         | web cache, one tenant's view (INV-AUT-16)
                         └── consumer / MCP ──> the client (SDK)  or  an MCP server (INV-TOL-01 to 05, INV-AUT-17)
```

| Boundary | Who decides | Where | Invariants |
|---|---|---|---|
| B1 caller to Core | the API key, its kind, its owner and the erasure fence | `get_api_key`, `services/api_key_policy.py`; the training application's own copy | INV-IAM-01, INV-IAM-02, INV-IAM-04, INV-AUT-08, INV-AUT-11, INV-AUT-21 |
| B2 tenant to tenant | the owner of the resource, in the service that reads or writes it | every service; the route walk proves the answer is the same for a missing id; the message service reads the Run admission's rule; the web cache is keyed by tenant | INV-IAM-08, INV-CNV-01 to 05, INV-RUN-02, INV-RUN-06, INV-AUT-06, INV-AUT-15, INV-AUT-16, INV-AUT-17 |
| B3 client-written data to the engine | the platform: engine-owned keys and the turn counter are reserved, identity comes from the Run row, a tenant's function cannot take an orchestration name | `run_metadata_policy.py`, `RunService`, the workers, `tool_authority.py` | INV-AUT-03, INV-AUT-04, INV-AUT-13, INV-AUT-14, INV-CNV-06 |
| B4 engine to a model provider | the operator's registry or configuration | the workers and `InferenceResolver` | INV-AUT-05, INV-INF-02 |
| B5 model output to a tool | the Assistant's declaration, read by the dispatcher | `tool_authority.py`, `tool_routing_mixin.py` | INV-AUT-01, INV-AUT-02, INV-AUT-09, INV-AUT-10, INV-AUT-22 |
| B6 tool to generated code | the sandbox's isolation and Core's admission | `api/sandbox`, `sandbox_auth_router.py` | INV-SBX-01 to 09, PI-14, INV-AUT-07, INV-AUT-12 |
| B7 tool to the network | the outbound policy | `outbound_network_policy.py`, the web reader | INV-TOL-01, INV-TOL-04, INV-TOL-05, PI-06, INV-AUT-19 |
| B8 tool to tenant knowledge | the Run's owner against the store's owner | `query_text_store`, the ingestion lifecycle | INV-KNW-03 to INV-KNW-05 |
| B9 parent Run to child Run | the owner of the parent, the platform's tool set for the worker | `DelegationMixin`, `link_research_delegation` | PI-05, PI-07, INV-LED-01 to 04, INV-AUT-03, INV-AUT-04 |
| B10 any execution mode to the decision | one code path that depends on nothing that executes | `tool_authority.py`, `run_metadata_policy.py`, `api_key_policy.py`, `assistant_access.py` | INV-AUT-10, INV-HRN-07 |
| B11 the source tree to the outside | no file carries a credential | every file of `apps` and `packages` | INV-AUT-18 |

## 4. Decisions

- **D1. The platform decides, and the decision is a leaf.** `services/tool_authority.py` holds the
  one registry of routed names and the one function that turns an Assistant's declaration into the
  names it authorises; `services/run_metadata_policy.py` holds the one list of reserved Run
  metadata and columns; `services/api_key_policy.py` holds what a kind of key may do and
  `services/assistant_access.py` which Assistant a caller may use. All four import nothing that
  executes (INV-AUT-10), so ordinary chat, an Agent Mode Run, a research worker and a mode added
  later are decided by the same code, and the harness consumes the decision without owning a copy.
  Rejected: a policy engine or a new authorisation service (the request asks for none, and each
  decision is a set membership or a comparison over data that exists).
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
  the platform, never by the model or by a field a client can write" (v1.4.0); version 1.5.0 adds
  to it what the extension made explicit: the kind of a key is the prefix that the server issued,
  every write that names an Assistant follows the rule that Run admission follows, and no source
  file carries a credential.
- **D11. Severity follows the constitution's scale.** GAP-33 is critical because the scale names
  a server-side request forgery reachable by any tenant as critical; GAP-32 is high (an identity
  taken from a client-written field; reaching it needs another account's id); GAP-37 is high (a
  credential in a public source tree, whether or not the value is still live); GAP-31 and GAP-44
  are medium (the calls spend the caller's own account; a fence that one application skipped);
  GAP-34 to GAP-36 and GAP-38 to GAP-43 are low.
- **D12. Nothing here depends on a lock.** The checks are set membership, prefix and string
  comparison in Python; they add no row lock, and the one extra statement they cost is a read
  (measured, section 5), so unlike the harness they need no MySQL proof.
- **D13. The kind of a key is its prefix (M1).** A key's stored prefix is the first characters of
  the key that the server issued and the key's hash covers all of them, so a holder cannot change
  it and no column is needed (a column is an ORM release and a migration). `ApiKeyService.create_key`
  already took a prefix; key creation takes one optional query parameter, `read_only`, and passes
  `ro_`. `get_api_key` reads the stored prefix and the request's own method, nothing that the caller
  sends, and refuses an unsafe method with a 403 in fixed words. The safe methods are GET, HEAD and
  OPTIONS (RFC 9110); the one GET route that mints anything, the computer session ticket, mints an
  observation-only viewer ticket that admission treats as a read (row 16). A handler that
  authenticates for itself (the completions route) gives the dependency no request, so a read-only
  key is refused there: failing closed is the rule when a caller has no method to offer, and an
  ordinary key is not affected. A key issued before the change is an ordinary key. Rejected: a
  column (a release), a list of scopes carried in the key or in a header (a field a holder can
  read and a client can send), a read-only flag on the request body of other routes (the kind
  belongs to the credential), and fine-grained scopes (no requirement is shown; this is the
  smallest form that makes a credential that can be shared with a dashboard or a job). The
  maintainer's review of 2026-12-17 accepted this form and moved finer-grained permissions to a
  separate piece of work.
- **D14. The standalone sandbox token is kept and bounded (M2).** Nothing in this repository calls
  the route, but removing a route is a breaking change for a client that is not in this repository,
  and the route is harmless when the token it signs is bounded: the token carries the owner, its
  issue and expiry (sixty seconds apart) and its type, and Core's admission takes the owner from the
  signed subject and admits this kind for running code only, in the owner's own sandbox, so it can
  neither start a computer session nor reach another tenant's room (INV-AUT-12). A read-only key
  cannot ask for one. The alternative, to remove the route or to bind it to an Assistant's
  declaration (a Run or an Assistant named in the request, checked against the opt-in of INV-AUT-01),
  was not taken: the maintainer's review of 2026-12-17 accepted the route as kept and bounded.
  *Superseded 2026-12-29: the route is removed (T051).*
- **D15. A share carries the use, never the credential (M3).** The behaviour is the one that exists:
  a Run of a user that an Assistant was shared with uses the Assistant's MCP tools as the owner of
  the registration, with that registration's own credential, and the sharee reads no credential
  anywhere; the vector stores answer only to their owner. That is what sharing an Assistant means
  for a tool that the owner chose to attach, and it keeps every existing share working. The proof
  (INV-AUT-17) is that nothing a sharee can read returns a token, a header or a reference to a
  stored credential, and that the executor acts as the owner of the registration. The alternative,
  to strip MCP attachments from a share, was not taken: the maintainer's review of 2026-12-17
  accepted the share as built.
- **D16. No credential in source (GAP-37).** Both constants are removed or read from the environment,
  the comment in the migration tool's configuration uses a placeholder, and a scan of every file of
  `apps` and `packages` (skipping tests, dependencies and build output) fails on a password inside
  a connection URL: a placeholder that a person replaces, a value read from the environment and a
  name that says it is an example pass, and the scan names the file and the line and never the
  password. The common package's constant now reads `DIRECT_DATABASE_URL` from the environment and
  is empty when it is unset; nothing read it. The commit that changes the common package is
  non-releasing, so the published wheels keep the old value until the next release of the package;
  the history keeps it for good, so the remedy for a value that was ever real is to rotate it (M11),
  which only the owner of the database can do. Rejected: leaving the value and relying on a secret
  scanner that does not run on published artefacts, and rewriting history (the branch rules forbid
  it and the published releases would still carry the value).
- **D17. Every write that names an Assistant follows the Run admission's rule.** The rule moved
  from `RunService` to `services/assistant_access.py`, so there is one place that says that the
  owner and a shared user may use an Assistant, that a protected service key reaches the protected
  Assistants that it owns, and that anything else answers like an id that does not exist. The
  owner is let through before the share list is read, which is why a Run creation costs one
  statement fewer than before (section 5). The engine writes with no caller and is unchanged.
- **D18. The web cache is a tenant's view (GAP-40).** The key carries a digest of the tenant id, and
  the reader is reached only through `for_tenant`, so a call site that forgets the tenant cannot be
  written without the scan failing. The engine takes the tenant from the Run row, once per Run,
  never from a tool argument; the HTTP tools take it from the key. A page that was cached before the
  change is never read again and expires within the hour: one cache miss per page.
- **D19. The training application keeps its own copy of the two key rules (GAP-44).** It ships
  alone and imports nothing from the main API (a proof says so), so the erasure fence and the kind
  of a key are two small functions that it carries itself, and a proof compares them with the main
  API's, so the copies cannot drift. The copy also asks nothing of the ORM that the image's release
  may lack, and this was learned the hard way: the first version imported the ORM's model of the
  receipts (`AccountErasure`, in the ORM since 1.18.0) and raised the requirement file's floor to
  match, and the build of the training image in CI failed, because the image pins `bcrypt==3.2.0`
  and every release of the ORM from 1.18.0 requires `bcrypt==4.0.1`. The image has therefore been
  resolving an older release (a resolver run on 2026-12-16 gave 1.13.0), which has no such model, so
  the first version would have built with the old floor and failed when the application started.
  To reproduce the resolution: `uv pip install --dry-run 'bcrypt==3.2.0' 'projectdavid-orm>=1.18.0'`
  finds no solution, and with `'projectdavid-orm>=1.8.1' 'projectdavid-common>=0.64.1'
  'projectdavid-services>=1.3.0'` instead it resolves `projectdavid-orm==1.13.0`. In a virtual
  environment built that way, with the image's web and database lines, the first version failed at
  import (`cannot import name 'AccountErasure'`) and this one admits, refuses and fences keys as
  the proofs say (run on 2026-12-16 against SQLite, with the training application's own modules).
  The floor is back where it was, the receipts are read through a description of their table (its
  name and the two columns that are read, which a proof checks against the model), and a proof
  fails if the key check takes anything but the key model from the ORM. Raising the pin of
  `bcrypt` so that the image can take a newer ORM is a separate decision (M14).
- **D20. Reserve the orchestration names in Core, not in the common package (GAP-41).** Reserving
  them in `packages/common` would be a release of a published package, and the platform's own
  ephemeral Assistants declare them as functions on purpose. Core's Assistant routes refuse the
  five names for a tenant's function (422, the name is the only thing said) and nothing else about
  the declaration changes. An Assistant that already carries such a function keeps working, and is
  refused only when an update names its tools again.
- **D21. The audit of old Runs reads and says little (M5).** It finds the Runs whose metadata names
  an owner that is not the Run's, a lineage that belongs to someone else or a removed endpoint
  override, prints ids and key names (the id a client claimed is quoted and cut short, so it cannot
  add a line, and no other value is printed) and has no option or call that writes. What to do with
  a row it finds is the operator's.
- **D22. Remove what nothing reaches; answer what was removed (M6).** The two unguarded vector-store
  methods and the second tool list are deleted, since nothing calls them and a later caller would
  have skipped a check; the call to the removed engineer delegation is answered as a failed Action
  in fixed words (a handler that does nothing is better than an `AttributeError` in the engine's
  loop). The feature itself is not restored.
- **D23. The webhook fields stay inert, with a tripwire (M8).** The schemas accept two fields that
  nothing stores or reads. Removing them from the schemas is a release of the common package;
  the proof makes sure that no sender can be added without the outbound policy and without
  changing the proof.
- **D24. The turn counter is the engine's (M9).** `current_turn` joins the reserved fields: a
  client's field patch that names it is refused whole, the engine writes it through its own entry
  point as before, and the harness's turn budget now binds the owner as well.
- **D25. The instruction files say how the repository works now (M10).** The root `AGENTS.md`, the
  instruction files of Core, common, the SDK and the platform package, and the workflow section of
  the constitution govern what agents do, so the first version of this work left them alone and
  named them for the maintainer. The maintainer decided that they are updated in this pull request,
  and they are. The root file and the constitution say that the repository is the source of truth
  since the cutover: `packages/` and `apps/` change like any other code, in pull requests into
  `dev`; `main` follows `dev` only through the promotion pull request, which a maintainer merges;
  an agent never starts a release or a publication and never changes a switch. The four package
  files carried the same block of pointers to the organisation's private governance repository,
  with commands that a cloud session cannot run and a rule to stop if a document could not be
  read. They now carry a paraphrase of what the three private documents require (the board's rules
  for agents, the workflow from a feature branch to a promotion, and the engineering principles),
  keep the commands for a session that can read the originals, say that the originals win where
  they differ, and ask a session that cannot read them to tell the maintainer and go on under the
  summary. Nothing is quoted from the private documents. Verification: `git grep -n -e "until the
  cutover" -- AGENTS.md apps packages` finds nothing (in `.specify` the phrase remains only in the
  constitution's earlier Sync Impact Reports, which record what the old text said).

## 5. Measured, before and after

- **Ordinary chat**: the SQL statements of a plain chat turn, an Action create and an Action end
  were counted with a listener on both trees (the first six changes: the numbers are in the pull
  request and in [quickstart.md](quickstart.md) section 5). The new checks run in Python, before
  the work they guard, and read no table, with the three exceptions below.
- **The extension, on `dev` at 66792b8 and on this change** (SQLAlchemy `before_cursor_execute` on
  the suite's database, one throwaway test copied to both trees and removed): `RunService.create_run`
  with a client's metadata 9 and 8 statements (the owner of the Assistant is let through before the
  share list is read); `update_run_fields` from a client 3 and 3, from the engine 3 and 3, with
  `current_turn` from the engine 3 and 3; `update_run` (metadata replacement) 3 and 3;
  `AssistantService.update_assistant` naming one vector store 5 and 5, renaming 3 and 3; a client's
  message write (`create_message`, `submit_tool_output`, `save_assistant_message_chunk` with a
  caller) 3 and 4, one read of the Assistant; the engine's own message write 2 and 2;
  `NativeExecutionService._web_reader_for(run_id)` reads the Run's owner once per Run (1 statement
  the first time, 0 after). Authentication adds no statement: the kind of a key is read from the
  row that authentication already loads.
- **The route walk**: 71 route and method pairs, about 7 seconds. The read-only walk calls the 72
  routes that change something and depend on the key dependency, in about as long.
- **The proofs against the base**: run with `INVARIANTS_CODE_ROOT` pointing at a checkout of
  6943406, 3 of the 19 proofs of `test_execution_authority.py` pass (INV-AUT-08 and the two of
  INV-AUT-09: controls that existed and had no proof) and 16 fail, which is what a gap is: the
  modules of the fix are missing, an unreserved key is stored, the endpoint of the worker is
  the metadata's, a foreign store is read back, the signer has a default. The proofs of
  `test_execution_authority_boundaries.py` were run against the same base in the same way (see
  [quickstart.md](quickstart.md) section 3).
- **The kill list**: 107 required mutants of the context and the one of INV-ARC-03, all killed.
  Survivors found on the way were fixed in the proof, not in the mutant (the scan for a secret with
  a default missed `os.getenv(name, "literal")`; a web wrapper that dropped the Run it was called
  for was not seen until the gateway test read every call site).
- **On the final tree** (`dev` at ef5b9ac merged into the branch, all fourteen gaps closed): the
  fast suite gave 1031 passed in 165 seconds (118 invariants in 15 contexts, 44 gaps and none
  open; 188 seconds in an earlier run of the same code, 166 and 169 seconds before the correction of
  the training application); the
  kill list killed all 647 mutants, none survived and none errored, in 878 seconds on 4
  cores as an unprivileged user (an earlier run, made while the Core tests and the fast suite ran
  at the same time, timed out one mutant of the sandbox context at 300 seconds, which is a test
  that takes 6 seconds alone; that mutant was killed when run alone and all 98 mutants of its
  context were killed when the context was run again, so the load was the cause); and
  `apps/core/tests/` gave 2454 passed and 103 skipped on the branch against 2452 passed and 103
  skipped on `dev` (the two extra tests are new cases of the field-patch unit test).

## 6. Relation to each bounded context

| Context | Relation | What this change does there |
|---|---|---|
| [001 platform](../001-platform-baseline/spec.md) | Architecture rules apply | INV-ARC-03 (fixed words, GAP-36 closes under it); the baseline's counts, context map, plan, data model, tasks and gap report name the new context and GAP-31 to GAP-44 |
| [002 identity-access](../002-identity-access/spec.md) | Consumed and extended | The API key, the erasure fence and the privilege levels are the controls that the open-route list (INV-AUT-08) and the route walk (INV-IAM-08) stand on; a fourth kind of key, read-only, is a prefix of the key that the existing creation path already took (INV-AUT-11). `SECURITY.md` is corrected |
| [003 conversation](../003-conversation/spec.md) | Consumed and changed | The scratchpad is the thread's own; the reserved message metadata of INV-CNV-06 is the model for the reserved Run metadata; a message that names an Assistant follows the Run admission's rule (INV-AUT-15) |
| [004 agent-configuration](../004-agent-configuration/spec.md) | Consumed and changed | The Assistant's declaration is the one input of the tool gate (INV-AUT-01, INV-AUT-09); an update names only the caller's own vector stores (INV-AUT-06) and cannot give a function an orchestration name (INV-AUT-13) |
| [005 run-execution](../005-run-execution/spec.md) | Extended | `RunService` refuses reserved metadata and the turn counter on the client write paths and the engine's own entry point marks its writes as trusted (INV-AUT-03, INV-AUT-14); the acting identity is the Run's owner (INV-AUT-04); the Assistant rule is shared with messages (INV-AUT-15) |
| [006 execution-ledger](../006-execution-ledger/spec.md) | Consumed | Delegation links, epochs and the owner-scoped lineage are the delegated-permission controls (row 7); unchanged |
| [007 inference-accounting](../007-inference-accounting/spec.md) | Consumed | Where a model call is sent is the platform's choice (INV-AUT-05); admission and settlement are untouched |
| [008 knowledge](../008-knowledge/spec.md) | Consumed and changed | Store ids come from the Assistant, the owner is checked at search time (INV-KNW-03, INV-KNW-04); file search no longer describes a failing store (GAP-36); nothing but the Assistant service writes the link between an Assistant and a store (INV-AUT-06) |
| [009 tool-integration](../009-tool-integration/spec.md) | Extended | The routed-tool registry, the platform gate and the consumer and MCP gate are proved (INV-AUT-01, 02, 09); a share carries the use and never the credential (INV-AUT-17); the web reader's cache is per tenant (INV-AUT-16); the removed engineer delegation answers in fixed words (INV-AUT-22); the outbound policy and MCP registration are consumed unchanged |
| [010 training](../010-training/spec.md) | Changed | The training application applies the erasure fence and the kind of a key, from its own copy of the rules (INV-AUT-21) |
| [011 distribution-licensing](../011-distribution-licensing/spec.md) | Not changed | The change ships in the Core image; it adds no key, no licence check and no generated setting. The one edit under `packages/` removes a database URL from a constant of the common package and does not release it |
| [012 client-sdk](../012-client-sdk/spec.md) | Not changed | A client that wrote a reserved Run metadata key or `current_turn` now gets a 422; the SDK does not send either. Key creation takes one optional query parameter; the SDK does not send it yet (a follow-up). No status and no route is added |
| [013 execution-sandbox](../013-execution-sandbox/spec.md) | Consumed and changed | The computer-ticket signer refuses without its secret (INV-AUT-07); the standalone sandbox token admits running code for its owner and nothing else (INV-AUT-12); the sandbox's isolation is unchanged |
| [014 agent-harness](../014-agent-harness/spec.md) | Cross-cutting, decoupled | The harness consumes the decision and owns none of it: it imports no tool authority, and its own proof that Agent Mode does not change which tools a model may call (INV-HRN-07) passes unchanged. The decision modules import nothing of the harness or the engine (INV-AUT-10). The turn counter that the harness counts against is the engine's (INV-AUT-14) |
| [015 execution-authority](spec.md) | Owner | INV-AUT-01 to INV-AUT-22, GAP-31 to GAP-44 |

## 7. Assumptions made (no sign-off was waited for)

- The existing Assistant declaration is the authority for what a model may call, as the dispatcher
  already says; no per-Run or per-key override was added (rows 3 and 12).
- A client that wrote a reserved key or the turn counter into a Run did so by mistake or in an
  attack; no documented use of either by a client exists in the repository, the SDK or its examples.
- Fields that a client may write and that no code reads as an authority are not gaps. Those that
  the engine does read are listed in `run_metadata_policy.py`, and a new one must be added there.
- Severity follows the constitution's scale. In the code, any tenant that can create a Run
  selects the vLLM or Ollama worker by the prefix of a model name; what stands in front of Core
  and what Core's network can reach in a given deployment were out of reach, so the gap was rated
  by what the code allows and not exercised against a real server.
- Production and the cloud account were out of reach and were not examined. The private portal
  was read on 2026-12-16 for its calls into Core only (code reading, no live run): none of the
  changes that a caller or an operator can see (plan.md, Constraints) breaks a call that it
  makes, and the roles that the platform builds for deep research keep exactly the tools they use
  (INV-AUT-01). The governance documents that `apps/core/AGENTS.md` refers to were read the same
  day.
- The kind of a key is part of the key that the server issued, so no column is needed; a key that
  was issued before this change is an ordinary key, and nothing about it changes.
- Callers inside Core that write a message with no caller (the engine) or that authenticate for
  themselves (the completions route) were read one by one: the first records the Assistant it runs
  for as before, the second is the one place that a read-only key is refused for lack of a method.

## 8. Left to the maintainer

The first ten items are the ones that the investigation listed. What became of each is stated
first; what still needs the maintainer follows.

**Built in the safest form that keeps existing behaviour, and accepted as built by the
maintainer's review of 2026-12-17:**

- **M1. Key scopes.** Built the smallest form: a read-only kind of key, by prefix, no column
  (D13, INV-AUT-11, INV-AUT-21). Alternative: finer scopes (one Assistant, a list of tools), which
  need a column in the ORM (a package release), a check where the key is resolved and an SDK change;
  no requirement for them is shown. Accepted, and finer-grained permissions are deferred to a
  separate piece of work (T035).
- **M2. The standalone sandbox token route.** Kept and bounded (D14, INV-AUT-12). Alternative:
  remove it, or bind it to an Assistant's declaration. Nothing in this repository calls it.
  Accepted (T036).
  *Superseded 2026-12-29: the route is removed (T051).*
- **M3. What a share carries.** Kept: the use, never the credential (D15, INV-AUT-17).
  Alternative: strip an Assistant's MCP attachments from a share, or let a share choose. Accepted
  (T037).

**Fixed in this change (no decision left):**

- **M4. Reserved names.** The five orchestration names cannot be a tenant's function (GAP-41,
  D20). The common schema is not changed.
- **M5. Runs written before this change.** A read-only audit program tells an operator which Runs a
  client wrote the engine's bookkeeping into (INV-AUT-20, D21). Running it is the operator's step
  and needs the production database, which this repository does not hold.
- **M6. Leftovers that nothing reaches.** Removed or answered (GAP-42, GAP-43, D22).
- **M7. The web cache.** Keyed by tenant (GAP-40, D18).
- **M8. Future senders.** The webhook fields are inert and a proof keeps them so (INV-AUT-19, D23).
  Whatever sends to a tenant-supplied URL must pass the outbound policy (constitution VI), as MCP
  and the web reader do.
- **M9. The turn counter.** Reserved (GAP-39, D24).
- **M10. The instruction files for agents.** Corrected on the maintainer's decision (D25): the root
  `AGENTS.md`, the constitution's workflow section and the four package instruction files.

**New items:**

- **M11. Rotate any credential that was ever real.** The database URL that the two constants and
  the migration tool's configuration carried stays in the history of this repository and in the
  published releases of the common package (D16, GAP-37). Rotating it belongs to whoever owns the
  database; nothing in this change can do it.
- **M12. The SDK.** Key creation takes the optional parameter `read_only`; the SDK sends it
  (`client.keys.create_key(..., read_only=True)`) since T041, and revokes what it gets back if
  that is not a read-only key.
  Adding a method or an argument is a release of the SDK.
- **M13. The common package's webhook fields and reserved names.** Removing the two webhook fields
  from the Assistant schemas, or reserving the orchestration names there as well, are releases of
  the common package; Core's checks already do the work.
- **M14. The training image's ORM.** The image pins `bcrypt==3.2.0` and every release of the ORM
  from 1.18.0 requires `bcrypt==4.0.1`, so the image resolves an ORM from before the erasure
  receipts, the account fences of the main API and every other change since (1.13.0 in a resolver
  run on 2026-12-16). Nothing here depends on a newer release (INV-AUT-21 keeps the key check to the
  key model); whether the image should move to the current ORM, and with it to `bcrypt==4.0.1`,
  belongs to whoever owns the training image. **Decided 2026-12-26 (T043)**: it moves. The image
  pins the ORM, the common package and `bcrypt` of the API image, which shares its database, and
  `test_training.py` compares the pins.
- **M15. Documents that still say "until the cutover".** The README, ARCHITECTURE, MIGRATION and
  RELEASING documents still describe the repository as it was before the cutover in places (a
  frozen `main`, a release plan that only prints, a catch-up import still to come). They are not
  instruction files and were outside the decision on M10, so they are not edited; they now disagree
  with the root `AGENTS.md` and need a pass by whoever owns them.

## 9. Alternatives considered

| Alternative | Why not |
|---|---|
| A policy engine or an authorisation service | A new moving part for a decision that is set membership over data that exists; the request forbids a parallel system |
| Per-key scopes beyond read-only | No requirement is shown, a column is a release of the ORM, and the gap list does not depend on it (M1; the maintainer deferred them to a separate piece of work on 2026-12-17) |
| The kind of a key in a column or in a header the client sends | A field a client can write is never an authority (constitution XI); the server-issued prefix is covered by the key's hash |
| Move the engine's bookkeeping out of the Run's metadata | A schema release for no extra safety once the keys are reserved (D4) |
| Strip reserved keys silently | A client would not learn that its write was dropped (GAP-05's lesson) |
| Gate the endpoint override with the outbound policy | Keeps a second path to a destination for no legitimate caller (D6) |
| Tie the gate to Agent Mode | The gate must be the same in every mode; INV-HRN-07 and INV-AUT-10 prove it is |
| Let a Run's `tools` override authorise | A client could widen what a model may call; the Assistant's owner is the authority (row 12) |
| Remove the sandbox token route | A breaking change for a client that is not in this repository, for no gain once the token is bounded (D14) |
| Strip MCP attachments from a share | Breaks every existing share; the credential is never shown to the sharee anyway (D15) |
| Reserve the orchestration names in the common schema | A release of a published package, and the platform's own Assistants declare them (D20) |
| Rewrite history to remove the old credential | The branch rules forbid it and the published releases would still carry the value (D16) |
| Restore the engineer delegation | The Network Engineer feature was backed out on purpose; a fixed answer is enough (D22) |
