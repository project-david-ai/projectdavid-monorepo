# Domain model: Project David platform

Reverse-engineered from `packages/orm` (the shared persistence model), `packages/common` (the
published request and response language), `apps/core` (the services that enforce the rules) and
`packages/sdk` (the main client). Invariant ids refer to
[contracts/invariants.md](contracts/invariants.md); the catalogue behind it is
`tests/invariants/invariants.yaml` (its gaps in `gaps.yaml`). Each context's own spec holds its detailed data model
(`specs/0NN-<context>/data-model.md`); this file keeps the map and the flows between contexts.
Brought up to date on 2026-12-26 from `dev` at e0e16e4 (durable object storage, the training
application's tables, the optional billing bridges).

## Context map

| Context | Aggregates (root: members) | Main code | Relationship | Spec |
|---|---|---|---|---|
| Identity and access | User; ApiKey; AccountErasure (receipt) | `services/api_key_service.py`, `erasure_state.py`, `account_erasure.py`, `dependencies.py` | Upstream of every context: supplies the authenticated owner and the quarantine fence | [002](../002-identity-access/spec.md) |
| Conversation | Thread: Message, participants; Scratchpad | `threads_service.py`, `message_service.py`, `scratchpad_resource_service.py` | Customer of identity; supplier of runs | [003](../003-conversation/spec.md) |
| Agent configuration | Assistant: tools, MCP-managed tools, shares | `assistants_service.py`, `mcp_tool_config.py` | Customer of identity and tooling | [004](../004-agent-configuration/spec.md) |
| Run execution | Run: Action | `runs_service.py`, `routers/runs_router.py`, `daemons/purge_expired_runs.py` | Customer of conversation and agent; publishes the run lifecycle language | [005](../005-run-execution/spec.md) |
| Execution ledger | ExecutionEpoch; ExecutionActor; ExecutionEvent (hash chain); RunDelegation; evidence retention holds | `execution_ledger_service.py`, `execution_lifecycle_reconciler.py` | Conformist to runs (one epoch per run attempt); feeds accounting lineage | [006](../006-execution-ledger/spec.md) |
| Inference accounting | InferenceUsageAttempt; ProviderKey; Credential | `inference_usage_service.py`, `inference_usage_query_service.py`, `provider_key_service.py`, `credential_service.py`, and the OpenAI-compatible route (`routers/openai_compat_router.py`, `services/openai_compat_service.py`, `services/openai_responses_service.py` for its Responses API, and `routers/anthropic_compat_router.py` with `services/anthropic_messages_service.py` for its Anthropic Messages API) | Customer of runs and ledger (lineage), of identity (quarantine) | [007](../007-inference-accounting/spec.md) |
| Knowledge | File; VectorStore: VectorStoreFile associations, ingestion generations | `packages/services` FileService, `routers/files_router.py`, `services/ingestion/*` | Customer of identity and of durable object storage (the bytes of a file); supplier of runs (retrieval) and of training (datasets) | [008](../008-knowledge/spec.md) |
| Durable object storage | StorageBackend (`local`, `s3`, `samba`); the `file_storage` record of where a file's bytes are (no catalogued aggregate) | `packages/services/src/projectdavid_services/storage/*`, the upload, download and purge paths | Supplier of knowledge and training; the backend is the operator's choice, and each record names the one that holds its bytes | [018](../018-durable-object-storage/spec.md) |
| Tool integration | McpServerRegistration; OutboundOrigin (value object); McpConnection (pinned session) | `outbound_network_policy.py`, `mcp_registration_service.py`, `orchestration/mcp_outbound_transport.py`, `web_reader.py` | Anti-corruption layer between tenants, models and the network | [009](../009-tool-integration/spec.md) |
| Training | TrainingJob; FineTunedModel | `apps/core/src/api/training/` (the training API, its worker and the inference worker), `services/inference_resolver.py` (the owner check on inference) | Customer of identity and of knowledge (a dataset names an uploaded file); supplier of inference (its fine-tuned models, to their owner only). Runs in self-hosted stacks only | [010](../010-training/spec.md) |
| Distribution | License | `packages/platform/projectdavid_platform/license_validator.py` | Separate deployment concern (operator CLI) | [011](../011-distribution-licensing/spec.md) |
| Client SDK | RunMonitor, CommandLineClient | `packages/sdk/src/projectdavid/utils/run_monitor.py`, `packages/sdk/src/projectdavid_code/__init__.py` | Conformist consumer of the published run language | [012](../012-client-sdk/spec.md) |
| Execution sandbox | ExecutionSandbox; SandboxWorkspace; IsolationPolicy (value object) | `apps/core/src/api/sandbox/services/isolation/*`, `code_execution_service.py`, `shell_session.py`, and the compose files that start the sandbox container | Supplier to runs (the code interpreter tool); anti-corruption layer between tenants and the code a model wrote | [013](../013-execution-sandbox/spec.md) |
| Agent harness | AgentSession; ExecutionLease; AgentCheckpoint (rules over the Run, its Actions and the ledger's epochs, actors and events; no table of their own) | `harness/*`, `daemons/agent_run_recovery.py`, and the hooks in `orchestrator_core.py`, `runs_service.py`, `actions_service.py`, `native_execution_service.py`, `routers/runs_router.py` | Conformist to runs and the ledger: extends both through their own services and adds a read route; supplier of the operator's progress view | [014](../014-agent-harness/spec.md) |
| Execution authority | ToolAuthority; RunBookkeeping; ExecutionBoundary (rules over the Assistant's `tools`, the Run's metadata and owner, and the routes; no table of their own) | `services/tool_authority.py`, `services/run_metadata_policy.py`, `services/api_key_policy.py`, `services/assistant_access.py`, and the places that read them: `orchestration/mixins/tool_routing_mixin.py`, `consumer_tool_handlers_mixin.py`, `services/runs_service.py`, `message_service.py`, `native_execution_service.py`, `dependencies.py`, `api/training/dependencies.py`, `cache/web_cache.py`, the workers, `assistants_service.py`, `utilities/mint_computer_ticket.py`, `daemons/run_metadata_audit.py` | Cross-cutting and decoupled: a leaf that every execution mode consumes (the harness included) and that imports none of them; conformist to the Assistant's declaration and the Run's owner | [015](../015-execution-authority/spec.md) |
| Coding | CodingWorkspace; WorkspaceSession; GitAccountLink (phase 2c); ContextCondensation (phase 3); NetworkCredential (T047, rows of the credentials table that already exists) (a directory tree of the sandbox service and sandbox state whose lease is the Run's attempt; since phase 2c two tables, an owner's linked account and a workspace's repository) | `services/coding_tool.py`, `orchestration/mixins/coding_mixin.py`, `routers/workspaces_router.py`, `services/coding_workspaces.py`, the admission in `routers/sandbox_auth_router.py`, the egress proxy `egress/*` (phase 2b), Core's opening of its sockets `services/coding_egress.py` (T059), the operator's private origins (T058, `outbound/private.py` since spec 017) and the owner's network credentials `services/coding_credentials.py`, `routers/coding_credentials_router.py` and `egress/credentials.py` (T047), the egress proxy's cache of anonymous downloads `egress/cache.py` (T083), the git proxy `gitproxy/*`, `services/coding_git.py`, `services/github_app.py` and `routers/git_links_router.py` (phase 2c), `services/coding_condensation.py` and `orchestration/mixins/condensation_mixin.py` (phase 3), and the sandbox's `services/coding/*` and `routers/coding.py` | Customer of the harness (a session's lease is the Run's attempt), of the execution sandbox (gVisor only), of the outbound policy (the egress proxy's and the git proxy's every address), of the operator's GitHub App (phase 2c) and of the credentials service (encryption of an owner's network credentials); supplier of runs (two tools of an Agent Mode Run) | [016](../016-coding-agent/spec.md) |
| Outbound gateway | EgressPlane; EgressTunnel; NetworkPlacement (a container and its rules, a connection that Core opens through it, and where the browser and SearxNG sit; no table) | the agent egress plane `agentegress/*`, the outbound planes' shared core `outbound/*`, Core's side `services/agent_egress_client.py` and its callers (`orchestration/mcp_outbound_transport.py`, `services/web_egress.py`, `services/favicon_resolver.py`), and the compose files and their generator | Downstream of tooling: carries out the outbound policy's decisions and checks each pinned address again; shares one core with the coding egress proxy and the git proxy, whose planes stay apart | [017](../017-outbound-gateway/spec.md) |
| Workload identity | WorkloadIdentity; MetadataGuard; StorageErasure; DeploymentCheck (a cloud role for one Compose service, the host's firewall rules, the removal of an object with its versions, one preflight run; no table) | the host broker, preflight, firewall rules and IAM policies `apps/core/deploy/workload-identity/*`, Core's side `workload_identity/*` and `services/storage_erasure.py`, and the deployment engine `tools/deploy/core-production.py` | Beneath knowledge and identity on a cloud host: gives the API and the ingestion worker their rights on object storage and removes versions for erasure; decoupled from every other context | [019](../019-workload-identity/spec.md) |
| Memory across sessions | MemoryPartition (the notes of one account about one end user, or about itself; table `user_memories`) | `services/agent_memory.py`, `orchestration/mixins/memory_mixin.py`, `routers/memories_router.py`, and the hooks in the context builder, the dispatcher and account erasure | Customer of identity (owner, erasure fence), conversation (the Thread names the end user) and agent configuration (the declaration); supplier of runs (two tools and a block of the context) | [020](../020-agent-memory/spec.md) |
| Platform | (cross-cutting rules) | all of Core | Shared kernel: `projectdavid_orm` models and `projectdavid_common` schemas | this baseline |

The coding agent's context (`coding`, [016](../016-coding-agent/spec.md)) entered the catalogue and
this map with phase 2a of its plan on 2026-12-19 (016: T017): INV-COD-01 to INV-COD-11, INV-COD-18
and PI-16, with phase 2b the same day: INV-COD-14 to INV-COD-17, and with phase 2c the same day:
INV-COD-19 to INV-COD-24, and with phase 3 the same day: INV-COD-12 and INV-COD-13, beside PI-19
of runs, which every Run's context must keep, and with the pull requests from a session's branch
the same day: INV-COD-25, and with the operator's git host the same day: INV-COD-26, and with
approve mode on 2026-12-20: INV-COD-27, and with steering the same day: PI-20, and with Runs
that keep running when their stream closes the same day: PI-21, and with explorer sub-runs the
same day: INV-COD-28, and with the owner's network credentials the same day: INV-COD-29 and
INV-COD-30, and with the egress proxy's cache of anonymous downloads the same day: INV-COD-31.
Its phase 1
added rules to
existing contexts only: identity (INV-IAM-10), accounting (INV-INF-08 to INV-INF-14, the OpenAI-compatible route in
the row of inference accounting, and a managed call that runs to its end whoever stops reading
it) and training (INV-TRN-03, the owner check in the row of training); its route's Responses API
added INV-INF-15 to accounting on 2026-12-19 (016: T048), and its Anthropic Messages API added
INV-INF-16 on 2026-12-20 (016: T076). Prompt caching added a rule to each of three contexts on
2026-12-23 (016: T114): INV-RUN-08 to runs, INV-CNV-10 to conversation and INV-INF-18 to accounting.
The form in which a model is asked for its calls added INV-RUN-09 to runs the same day (005: T058), and how
a model's reply ended INV-COD-39 to this context and INV-RUN-10 to runs (016: T116, 005: T059). What Core's
log may hold of a run added INV-RUN-11 (005: T062).

The outbound gateway's context (`gateway`, [017](../017-outbound-gateway/spec.md)) entered the
catalogue and this map on 2026-12-20 (017: T016): INV-GWY-01 to INV-GWY-06, with INV-ARC-04 of
the platform, which keeps the outbound planes on one shared core and apart from one another. It
restates PI-06 and INV-TOL-04 and INV-TOL-05 of tooling (a web read's requests and an MCP
connection leave through the plane) and INV-AUT-18 of authority (SearxNG's secret key).

The context of workload identity (`workload`, [019](../019-workload-identity/spec.md)) entered the
catalogue and this map on 2026-12-26: INV-WLD-01 to INV-WLD-07.

The context of memory across sessions (`memory`, [020](../020-agent-memory/spec.md)) entered the
catalogue and this map on 2026-12-29: INV-MEM-01 to INV-MEM-05.

`projectdavid_orm` and `projectdavid_common` form a shared kernel: one database model and one
validation language used by Core, the services package and the SDK. That kernel is why a
vocabulary split (GAP-09, closed on 2026-12-12) or a second import spelling (GAP-15, closed on 2026-12-12) can break
several contexts at once.

## Aggregates

### Identity and access

- **User** (root): id, email, oauth provider and provider user id, `is_admin`,
  `email_verified`. Invariants: one external identity per user (INV-IAM-06); privilege and
  verification change only through administrators (INV-IAM-07); updates persist or fail
  (INV-IAM-09, enforced since GAP-05 closed on 2026-12-12); a user with a receipt admits no
  mutation (INV-IAM-04).
- **ApiKey** (root): prefix (8 characters, unique), bcrypt hash, owner, `is_active`,
  `is_protected`, `expires_at`. Invariants: hash-only storage (INV-IAM-01), admission rule
  (INV-IAM-02), protected keys outside self-service (INV-IAM-03).
- **AccountErasure** (root): receipt keyed by `sha256("core-account-erasure:v1:" + user_id)`,
  state `pending` or `complete` (INV-IAM-05). Process invariants PI-02 (quarantine first) and
  PI-18 (deletion waits until the inference calls admitted before the quarantine have ended).

### Conversation

- **Thread** (root): owner (fixed at creation), participants, metadata, **Message** entities
  (role, content, attachments, sender, `sequence_no`). Invariants: INV-CNV-01 to 08, INV-CNV-10. Messages
  are inside the Thread boundary because ownership, ordering and attachment rules are all decided by
  the thread. Redis holds a copy of a thread's newest messages for an hour, from which a Run's first call
  is made; it is the thread's own, whole or its end (INV-CNV-10).
- **Scratchpad** (root): one per thread, owner = thread owner (INV-CNV-09).

### Agent configuration

- **Assistant** (root): owner, shares (users), model, tools, MCP-managed tools, `is_protected`
  (playground), `max_tokens` (a cap on one model turn that counts a thinking model's hidden
  reasoning; SQL NULL is Auto and the playground assistant starts on it), soft deletion.
  Invariants: INV-AGT-01 to 05.

### Run execution

- **Run** (root): owner, thread, assistant, effective model, status
  (`queued`, `in_progress`, `action_required` (enum member `pending_action`), `cancelling`,
  `completed`, `failed`, `cancelled`, `expired`), terminal timestamps, usage (read model),
  **Action** entities (tool calls awaiting results). Invariants: INV-RUN-01 to 12.
- Lifecycle (state machine): `queued -> in_progress -> {action_required <-> in_progress} ->
  {completed | failed | cancelled | expired}`; a terminal run may re-enter an active epoch only
  through the ledger's explicit new attempt, and a cancelled run never transitions again
  (INV-RUN-05). Status writes go through `_apply_status_transition`, which moves timestamps with
  the status, and its engine writes no field of a cancelled run (INV-RUN-04). A model turn that ends with
  no reply and no tool call completes no run: the
  engine asks once more and then fails the run (PI-13). Nor does a call to the model that failed: every
  worker raises what fails, and the engine alone ends the run (INV-RUN-10). A prompt that Core writes as text itself
  carries every tool call and result of the run, and two calls written back to back stay two calls
  (PI-17). What a run sends its model grows at its end, so a host that keeps prompts can serve each call
  from the one before it (INV-RUN-08). A model is asked for its calls in the form that its worker reads:
  the managed ones, whose calls come as data, are told nothing of a call written as text (INV-RUN-09).

### Execution ledger

- **ExecutionEpoch** (root): run, root run, owner, epoch number, state (active or terminal),
  outcome. INV-LED-01, INV-LED-02, INV-LED-08.
- **ExecutionActor** (root): epoch, role, ephemeral flag, state (active, retired), assistant
  snapshot. INV-LED-03, INV-LED-04.
- **ExecutionEvent** (append-only): epoch, type, allow-listed scalar details, opaque evidence
  reference and digest, `previous_digest`, `record_digest`. INV-LED-05, INV-LED-06.
- **RunDelegation** (root): parent epoch, child epoch, parent Action, initiating actor.
  INV-LED-07.
- Evidence retention holds pin a root run against purge (PI-12).

### Inference accounting

- **InferenceUsageAttempt** (root): attempt id, owner, provider, models, run lineage (run, root
  run, epoch, actor, provider key), transport status (`pending -> streaming -> terminal`),
  authority (`provider_reported`, `estimated`, `unavailable`), token counts (the input read from a host's
  prompt cache and the input written to it among them), finality. INV-INF-01 to 03, PI-03, PI-04. A request
  to a managed model whose host may serve a prompt again begins with its owner's mark (INV-INF-18).
- **ProviderKey** (root): owner, provider, keyed fingerprint, credential reference, revocation.
  INV-INF-04, INV-INF-05, INV-INF-07, PI-09.
- **Credential** (root): owner, kind, encryption version, encrypted payload. INV-INF-06.
- Optional bridges to an external billing service (managed model calls, vector storage, platform
  tools) are off unless the operator turns them on; each takes its secret from a file and refuses
  plain HTTP unless a development setting allows it. Their rules belong to the contexts whose work
  is charged ([007](../007-inference-accounting/spec.md), [008](../008-knowledge/spec.md),
  [009](../009-tool-integration/spec.md)).

### Knowledge

- **File** (root): owner, storage record (the backend and locator of its bytes, table
  `file_storage`; [018](../018-durable-object-storage/spec.md)), purpose, `deleted_at`, `expires_at`.
  INV-KNW-01, INV-KNW-02. Signed download links are a value object (file id, expiry,
  real-name flag, HMAC signature) governed by PI-10.
- **VectorStore** (root): owner, status, embedding identity, **VectorStoreFile** associations
  (status, ingestion generation, lease, attempt count, chunk count). INV-KNW-03 to 05, PI-08.

### Tool integration

- **McpServerRegistration** (root): owner, canonical URL (identity), auth, enabled flag.
  INV-TOL-02, INV-TOL-03, INV-TOL-04.
- **OutboundOrigin** (value object): scheme, lower-cased host, port; constructed only through
  `origin()`, which rejects ambiguity (INV-TOL-02). Public addresses: INV-TOL-01.
- **McpConnection** (session): one authorised origin, one pinned address (INV-TOL-05).

### Execution sandbox

- **ExecutionSandbox** (root): one code execution, its own workspace directory, one isolation
  runtime (`none`, `firejail` or `gvisor`), an allow-listed environment, nine limits, one
  ending (finished, timed out, limit exceeded, refused). The workspace and every process of the
  execution are gone when it ends (INV-SBX-01 to 03, INV-SBX-06, INV-SBX-08).
- **SandboxWorkspace** (entity): a directory of one run or one one-off execution, owned by one
  tenant, removed without following links (INV-SBX-02, INV-SBX-07).
- **IsolationPolicy** (value object): the nine limits (wall time, CPU time, memory, processes,
  file size, open files, temporary space, workspace, output), network denied (INV-SBX-04,
  INV-SBX-05).
- Default state: gVisor, selected when `SANDBOX_RUNTIME` is unset; `none` and Firejail, which do
  not separate tenants or hide the host, are refused unless the operator states the
  acknowledgement; `DISABLE_FIREJAIL` chooses nothing. The computer shell starts through the same
  runtime, with the same environment and no network, and there is no elevated shell
  (INV-SBX-10). The sandbox container holds only the settings that its service reads and shares a
  network only with the API, which has no route out and no gateway address on the host
  (INV-SBX-11).
  Control inventory, threat model and the eight closed gaps are in
  [013](../013-execution-sandbox/spec.md).

### Agent harness

- **AgentSession** (root): one Agent Mode Run while an engine executes it. It is the Run, its
  Actions and the events of its attempts, not a table: the mode is the Run's snapshot of the
  Assistant's setting (the only input), the turn is the Run's `current_turn`, every step is an
  event of the attempt, and the end is a terminal status with a reason code (INV-HRN-01,
  INV-HRN-02, INV-HRN-03, INV-HRN-05, INV-HRN-06, PI-15). A client that goes away cancels the
  Run, except a coding Run that its owner streamed to keep running (016: PI-21, since
  2026-12-20).
- **ExecutionLease** (entity): who may execute the Run now: its newest attempt (ledger epoch),
  kept alive by a heartbeat; the attempt number is the generation and every write of the engine
  carries it and is refused under the attempt's lock once a newer one exists (INV-HRN-08,
  INV-HRN-09).
- **AgentCheckpoint** (value object): the commitment at a turn boundary, an identifier and a
  SHA-256 over the identities of the thread's rows since the previous checkpoint and the turn's
  Actions, recomputable (INV-HRN-04). The read model of all three, without content, is
  `GET /v1/runs/{run_id}/harness` (INV-HRN-07, INV-HRN-10). The model, the fourteen event types
  and the settings are in [014](../014-agent-harness/spec.md).

### Execution authority

- **ToolAuthority** (root): what an Assistant has authorised a model to call. It is the
  Assistant's `tools` array read by one decision (`authorised_tool_names`) against one registry of
  the names that the dispatcher routes (fourteen since the coding tool's two, which only a coding
  Run's own snapshot authorises); a model's request is never a grant, and a refused
  call runs nothing and creates no Action (INV-AUT-01, INV-AUT-02, INV-AUT-09).
- **RunBookkeeping** (entity of the Run): the keys that the engine keeps in a Run's metadata and
  the turn counter are reserved, so a client write that names one is refused, the user that a
  worker acts as is the Run's owner, and a read-only audit tells an operator which old Runs a
  client wrote into (INV-AUT-03, INV-AUT-04, INV-AUT-14, INV-AUT-20).
- **ExecutionBoundary** (policy): where a tenant's or a model's input meets something that
  executes: the destination of a model call is the platform's, an Assistant update names only the
  caller's stores and nothing else writes the link, a signer has no default secret, the open
  routes are a closed list, the kind of a key (a read-only key may only read, in the main API and
  in the training application), the Assistant that a message names follows the Run admission's
  rule, the web cache is a tenant's, no source file carries a credential, and the decision modules
  import nothing that executes (INV-AUT-05 to INV-AUT-08, INV-AUT-10 to INV-AUT-12, INV-AUT-15,
  INV-AUT-16, INV-AUT-18, INV-AUT-19, INV-AUT-21). No new table; the model, the reserved keys and
  the kinds of key are in [015](../015-execution-authority/data-model.md).

### Coding

- **CodingWorkspace** (root): a thread's coding files, a directory tree that the sandbox service
  keeps for the thread's owner beside a baseline and an undo history that no guest sees; imported
  from an archive and exported as a diff or an archive in one-off sandboxes, stored through the
  Files service, and deleted with its thread, by its retention or by its owner's erasure
  (INV-COD-03, INV-COD-04).
- **WorkspaceSession** (entity whose lease is the Run's attempt): one gVisor sandbox with a shell on
  a terminal and the file editor, opened by the attempt's first admitted coding call, admitting a
  call only while that attempt is the Run's current one, and closed with it; only the Run's own
  snapshot of an Assistant in Agent Mode offers its tools (INV-COD-01, INV-COD-02, INV-COD-05 to
  INV-COD-11, INV-COD-18, PI-16). In approve mode each call but a view waits, bounded by the
  operator's setting, for its owner's yes, which Core's admission requires too, and a call that is
  declined or that nobody decided in time never reaches the session (INV-COD-27, since
  2026-12-20). The owner's messages to a working Run wait, bounded, under the owner's key and
  enter its thread only at a turn boundary (PI-20, since 2026-12-20). A Run that its owner streams
  to keep running goes on when its stream closes, its frames in a bounded buffer under the
  owner's key that expires and that only the owner follows again (PI-21, since 2026-12-20). A Run
  that declares explorers may send read-only explorers to search its workspace: each is a Run of
  the same owner whose calls Core admits only on that workspace, while the call is open, in a
  session of its own with no network and no git (INV-COD-28, since 2026-12-20). Its
  network, when the Run's
  snapshot turns the allow-list on and
  the operator permits its owner, is one socket of the platform's egress proxy, which forwards
  HTTPS downloads from the session's listed hosts only, each address checked by principle VI's
  policy, with no credential of its own and within bounds, and from the operator's private origins
  only at addresses inside the networks that the operator listed for them (INV-COD-14 to
  INV-COD-17); for a listed host that the Run's snapshot names and whose credential its owner
  stored, the proxy adds that credential to the request after every check, and the session never
  holds it (INV-COD-30, since 2026-12-20); and, with a cache of the operator's size, the proxy
  gives the sessions of one owner what they downloaded anonymously and the host made fit to keep,
  from its memory, after the same checks and within the same bounds (INV-COD-31, since
  2026-12-20). Its git, when the Run's
  snapshot asks for it, the operator permits its owner and the owner bound its workspace to a
  repository, is one socket of the platform's git proxy, which holds a token that Core minted for
  that session alone, narrowed to that repository's contents for at most an hour, and forwards
  only fetches and pushes that create or fast-forward the session's own branch, each push once,
  telling git at once when the host's answer was lost and recording such a push as failed, its
  result unknown (INV-COD-19 to INV-COD-21, INV-COD-23, INV-COD-24; since 2026-12-20 for the
  push sent once). Its record is events of the attempt with no content, a
  push's commit ids and sizes included, and the proxies' log lines with no path, query, header
  value or body; the model and the vocabulary are in [016](../016-coding-agent/data-model.md).
- **GitAccountLink** (root, phase 2c): an owner's linked GitHub account, proved by GitHub's own
  sign-in and kept as the account's id and login, never a token, beside each workspace's binding
  to a repository and a branch; both answer another owner like missing ones and go with their
  owner, and the binding with its thread and its workspace (INV-COD-22, INV-COD-04). Tables
  `coding_git_links` and `coding_workspace_repositories`. Through them the owner asks Core for a
  pull request from the workspace's branch, opened with a token for that request alone that never
  reaches a session (INV-COD-25, since 2026-12-19), and asked again, after a crash, a race or a
  lost answer too, gets the pull request that is open instead of a second one (since 2026-12-20);
  it leaves no row. A link and a binding
  record their git host and count only while it is the deployment's: github.com, a GHE.com
  subdomain or a GitHub Enterprise Server that the operator names (INV-COD-26, since 2026-12-19).
- **ContextCondensation** (phase 3): one recorded change to what a coding Run's model calls see,
  never to the thread: a mask boundary, a summary or a truncation, each an event of the Run's
  attempt with message ids and token counts only. Every context keeps the system message, the
  task, the request and whole tool exchanges, the newest one among them, within the window that
  the managed registry, the deployment's record, the operator's model limits or a default give; a
  summary is a `user` message of the thread, made by one accounted call of the Run's own model with
  no tools, written with its event in one transaction and trusted only while an event of a Run of
  the same thread and owner records its digest (INV-COD-12, INV-COD-13). No table: the thread's
  messages and the ledger's events hold it. Every other Run keeps the legacy truncation (PI-19,
  GAP-53 open).
- **NetworkCredential** (root, T047, since 2026-12-20): an owner's secret for one exact host name,
  a bearer token, basic credentials or one header, stored with the owner's own key (a read-only
  key stores none), encrypted in the credentials table (kind `network`, an id derived from the
  owner and the host: no new table), shown to its owner as the host, the kind and the times and
  never its value, answered to another owner like a missing one, bounded by the operator's
  number, and deleted with the account (INV-COD-29). Core reads it only for the hosts that a
  Run's snapshot names and hands it to the egress proxy alone, which adds one header for the
  tunnel's own host and forgets it when it is replaced, deleted or erased (INV-COD-30).

Since 2026-12-21 the context also keeps what long outputs and background commands leave, what the
repository tells agents, reads that run together, what a Run asks outside its session, the reading
of a Run's change and the stop of a Run that goes in circles (INV-COD-32 to INV-COD-55), modelled in
[016](../016-coding-agent/data-model.md).

### Outbound gateway

- **EgressPlane** (root): the agent egress plane, a container of its own on a network of its own,
  whose routing rules refuse every private, shared, link-local, multicast and reserved
  destination but the operator's listed MCP networks; it serves on Unix sockets only (Core's,
  which only Core's API mounts, and the search socket of SearxNG's relay), only once its rules
  are in place and checked, as an unprivileged user with no capability, no credential and a
  read-only file system (INV-GWY-03). Its search socket forwards only `CONNECT` to port 443 of a
  listed host name that it resolves itself, every answer public (INV-GWY-05).
- **EgressTunnel** (entity): one connection that Core opens through the plane for an MCP call or
  discovery, a web read or its page's requests, or a favicon, to the address that Core's policy
  pinned; the plane checks that address again for the tunnel's purpose and origin, never
  terminates TLS, adds no byte, bounds the tunnel per owner, per Run and in all and in its bytes,
  life and idle time, and records it once with the owner's pseudonym and no content (INV-GWY-01,
  INV-GWY-02, INV-GWY-04). Without the plane Core fails closed; only a named unsafe setting
  connects directly.
- **NetworkPlacement** (value object of the compose files and their generator): the browser and
  SearxNG each share an internal network with Core's API alone, with no way out and no port;
  SearxNG reaches its engines only through a relay in its own namespace and the plane, and keeps
  nothing in the platform's stores (INV-GWY-06).

### Training, distribution, SDK

- **TrainingJob** (root): owner, status, cancellation (INV-TRN-01, INV-TRN-02).
- **FineTunedModel** (root): owner, base model, the deployments that serve it; resolved for
  inference only for its owner on every path (INV-TRN-03, GAP-45 closed 2026-12-17).
- **Dataset**, **BaseModel** and **InferenceDeployment**: the training application's other tables,
  with no catalogued invariant yet; their rules and the convergence of 2026-12-26 are in
  [010](../010-training/data-model.md). Erasure refuses to complete while a dataset, job or
  fine-tuned model row remains, and nothing removes one (010: T012).
- **License** (value object validated offline): Ed25519-signed payload, expiry, grace marker
  (INV-DST-01, INV-DST-02).
- **RunMonitor** (SDK): polls a run and must recognise every published status (PI-11).

## Process invariants (cross-context policies)

| Id | Flow | Contexts | Status |
|---|---|---|---|
| PI-01 | Run admission takes the quarantine fence first | identity, runs | enforced |
| PI-02 | Erasure quarantines first, every admission path honours it | identity, runs, ledger, accounting | enforced |
| PI-03 | Dispatch once, observe once, fenced by quarantine | identity, runs, accounting | enforced |
| PI-04 | Recovery only with proof of inactivity, never invented usage | runs, accounting | enforced |
| PI-05 | Reconciliation classifies without treating inactivity as proof | runs, ledger | enforced |
| PI-06 | Model-directed web reads pass the outbound policy, and their connections leave through the agent egress plane | runs, tooling | enforced (GAP-04 and GAP-60 closed) |
| PI-07 | Lineage readable only by the run owner | identity, runs, ledger | enforced |
| PI-08 | Ingestion fenced by generation and lease, bounded retries | identity, knowledge | enforced |
| PI-09 | Provider secret released only for an active matching key | identity, accounting | enforced |
| PI-10 | Signed download links: owner-minted, unalterable, bounded, fail closed | identity, knowledge | enforced (GAP-07 and GAP-14 closed) |
| PI-11 | The SDK monitor recognises every published status | runs, sdk | enforced (GAP-09 closed) |
| PI-12 | Purge never deletes evidence-bearing runs | runs, ledger | enforced |
| PI-13 | A model turn with no reply and no tool call completes no run and saves nothing (every worker of the engine) | runs, conversation | enforced (GAP-19, GAP-91 and GAP-93 closed) |
| PI-14 | One code execution is one disposable sandbox: however it ends, its process group is killed and reaped, the runtime's state is cleaned up once, the one-off workspace is removed, only regular files are uploaded and as the owner, and the client is told in fixed words | runs, sandbox | enforced (GAP-20 to GAP-25 closed) |
| PI-15 | Whichever process ends an Agent Mode Run (the engine, the owner's cancel, the recovery program) its status, its open Actions, its outcome event, its actor and its attempt change in one transaction; a Run is never terminal while its attempt is running or an Action of it is open, and an attempt is never ended while its Run is not | runs, ledger | enforced (GAP-29 closed) |
| PI-16 | A coding command runs only while its Run's attempt is current, in the sandbox made for that attempt, and has no effect after the attempt ends: whichever way the attempt ends, Core asks the sandbox, once the ending has committed, to close the attempt's session, whose processes are killed; a later call is refused at admission and closes what is left | coding, harness, sandbox | enforced |
| PI-17 | A prompt that Core writes as text itself carries each tool call in its assistant turn, as the `<fc>` block of Core's protocol, and each result in a user turn named after its tool, for every model family; a history sent to Ollama's chat API carries each call with its arguments as the JSON object they encode and each result named after its tool, and a call whose arguments encode no object is never sent; the end of each call closes its block | runs, conversation, accounting | enforced (GAP-46, GAP-47 and GAP-51 closed) |
| PI-18 | Erasure deletes nothing while an inference call admitted before the quarantine has not ended (an attempt reserved or streaming in any process; a managed call until it has recorded its end and its request to settle has returned); the end of such a call is recorded while erasure is pending, and only proof that it cannot run closes it in its place | identity, accounting | enforced (GAP-50 closed) |
| PI-22 | The writers of one Run's record (the engine, a client, the owner, another worker, the recovery program, the sandbox's reports, the claim of a model call, the workers of a research tree) take turns at the Run's row: each asks the database for what is committed before its first statement, takes the rows it needs in one order (the owner's, the thread's, the Run's, a research worker's before its root's, and the attempt's) and decides once the Run's row is its own | runs, ledger, harness, coding, accounting | enforced (GAP-73 to GAP-75 closed) |

PI-19 (what every Run's context keeps), PI-20 (the owner's messages to a coding Run) and PI-21 (a
coding Run that keeps running) are in the contracts of [005](../005-run-execution/contracts/invariants.md)
and [016](../016-coding-agent/contracts/invariants.md).

## Lock order (proved on MySQL)

The code documents one canonical lock order for work that can race with erasure: **User row,
erasure receipt, then the resource** (thread, run, credential). Run admission additionally locks
the thread before reading active runs, and provider key resolution locks the key row against
revocation. A transaction that looks for a row that may not exist yet, and then writes it, asks for
READ COMMITTED first, because at MySQL's default level the search locks the gap where the row would
go.

Until 2026-12-22 these orders were recorded and reviewed, because the suite's SQLite ignores
`SELECT ... FOR UPDATE`. Since then `test_mysql_meetings.py` runs them on the MySQL image that the
platform ships, with every change: two parties meet at each step of each one's work, and must leave
what they leave when they take turns. The first run found seven places where the review had been
wrong (GAP-78). One of them shows what a reading misses: MySQL checks a foreign key again when a change
touches the index that serves it, so the revocation of a key locks its owner's row last, although no
line of Core asks for it.

Erasure's wait for inference calls (PI-18) keeps that order: under the user row and the receipt,
`erase_user` locks the account's unfinished attempts, and the end of an attempt (its terminal
observation or its recovery with proof) locks the user row before the attempt row, so a late end
and the erasure's check take turns instead of interleaving.

The agent harness adds one order inside the run context: the Run, then its open Actions, then the
attempt (the ledger epoch). The engine's fenced writes, the takeover of a stalled lease, the end
of a Run and a client's tool output take the locks in that order, so a cancel and a completion
that meet cannot wait for each other. That this holds on MySQL was read and not run until
2026-12-22, and the reading was wrong: an event names its Run by a foreign key, so MySQL
locked the Run's row last where the code meant to have it first, and a writer that had waited
decided from what it had read before (GAP-73 to GAP-75). Since then PI-22 states the whole order
([006](../006-execution-ledger/data-model.md), "Locks"). The suite proves it twice: it reads the
order off the statements that Core sends, for each of the writers, and it lets each writer meet the
owner's cancel, another worker and itself on MySQL.

The coding context adds no order of its own: its admission, the owner's decision on a call and the
sandbox's reports lock the Run, then the Action, then the attempt, the harness's order, and answer
from the Run's own rows.

The execution authority context adds no lock: its checks are set membership, prefix and string
comparison over data that is already in memory, which the suite measured as the same number of
statements on a plain chat turn before and after; the two reads that its rules need and that were
not loaded (the Assistant of a client's message, the owner of a Run once per Run for the web tools)
are measured too ([015 research](../015-execution-authority/research.md), section 5).
