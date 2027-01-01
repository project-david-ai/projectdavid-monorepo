# Data model: Execution authority

Derived from `apps/core/src/api/entities_api/services/tool_authority.py`,
`services/run_metadata_policy.py`, `services/api_key_policy.py`, `services/assistant_access.py` and
the places that read them (the dispatcher, the consumer handover, the Run and message services, the
key dependency, the workers, the Assistant service, the web cache and the sandbox signer). Invariant
ids refer to [contracts/invariants.md](contracts/invariants.md). **This context declares no table
and no column.** Everything below is a rule about data that already exists: the Assistant's
`tools` array ([004](../004-agent-configuration/data-model.md)), the Run's `meta_data`, owner and turn
counter ([005](../005-run-execution/data-model.md)), the stored prefix of an API key
([002](../002-identity-access/data-model.md)), the vector stores an Assistant answers with
([008](../008-knowledge/data-model.md)) and the routes of the application.

## Where the decision sits

```text
 Assistant.tools  (written by its owner)  ──read by──>  services/tool_authority.authorised_tool_names
                                                                   │  leaf: imports constants/tools only
 model output (a tool name + arguments)                            ▼
        │  a request, never a grant                    names this Assistant authorises
        ▼                                                          │
 ToolRoutingMixin.process_tool_calls ──── name in routed names? ───┤── no: consumer / MCP gate
        │                                                          │       (_resolve_authorized_consumer_tool_names,
        │                                          authorised? ────┘        function definitions only)
        ├── yes: the platform handler runs (sandbox, outbound policy, knowledge)
        └── no:  an error tool message, in fixed words, and no handler, no Action

 client write of a Run ──> RunService ──reject_engine_owned_metadata / _fields──> 422, nothing changes
 engine write of a Run ──> NativeExecutionService (trusted_metadata)  ──> the reserved keys are written
 Run row (user_id) ─────────────────────────────────────────────────────> the identity every worker acts under

 X-API-Key ──> get_api_key ──> the key's stored prefix + the request's own method ──> services/api_key_policy
                                  │                                                     read-only key + unsafe method: 403
                                  └── a handler that authenticates for itself gives no request: a read-only key is refused
 message (create, tool output, assistant message) ──> MessageService ──> services/assistant_access (shared with Run admission)
 web tool (engine: the Run's owner; HTTP: the key's owner) ──> the reader's view of ONE tenant ──> Redis keys that carry the tenant
```

## Aggregates

### ToolAuthority

What an Assistant has authorised a model to call, and what the platform keeps for itself. It has no
table: the declaration is the Assistant's `tools` array; the registry and the decision are code.

| Part | Meaning | Rule |
|---|---|---|
| declaration | `Assistant.tools`: platform tool types (`{"type": "web_search"}`) and function definitions (`{"type": "function", "function": {"name": ...}}`) | written only by the Assistant's owner (INV-AGT-01); the only input of the decision; a Run's own `tools` override is stored and read by nothing that authorises (research.md, row 12) |
| registry | `ROUTED_TOOL_NAMES`: the names the dispatcher sends to a platform handler (twelve, and fourteen since the coding tool of [016](../016-coding-agent/spec.md) added `terminal` and `file_editor` on 2026-12-19) | the dispatcher's branches, the gate, the MCP alias check and the platform's tool lists are this one set (INV-AUT-02); five more names are routed only on a condition of the Run, and `CONDITIONAL_TOOL_NAMES` lists each with its condition, which the dispatcher reads (FR-025, INV-AUT-02) |
| decision | `authorised_tool_names(tools)`: the routed names that a declaration authorises | a platform tool type authorises the functions it provides; a function definition authorises only the scratchpad and delegation tools; a malformed or unreadable declaration authorises nothing and raises nothing (INV-AUT-01) |
| refusal | an error tool message in the thread that names the tool and says it is not available to this assistant | no handler runs, no Action exists, the model is told not to ask again; the text carries no cause (INV-AUT-01, INV-AUT-09) |
| consumer gate | the names of the Assistant's function definitions | a consumer or MCP function runs only if declared; a refused call creates no Action, looks up no MCP executor, hands nothing to a client and changes no Run status; an unreadable declaration authorises nothing (INV-AUT-09) |
| reserved function names | `FUNCTION_DECLARABLE_TOOL_NAMES`: the five orchestration names | a tenant that creates or changes an Assistant through the API cannot give a function one of these names (422, naming it, nothing stored); the platform's own ephemeral Assistants are built inside Core, declare them on purpose and still authorise their tools (INV-AUT-13) |
| what a share carries | a user an Assistant is shared with | may use it; its MCP integrations run for them as the owner of the registration, with that registration's own credential; nothing the sharee can read returns a token, a header or a credential reference (INV-AUT-17) |
| a removed tool | `delegate_engineer_task` | answered in fixed words that name only the tool; nothing is delegated, no Run is created, the Run goes on (INV-AUT-22) |
| a research worker | a worker of a research tree | `update_scratchpad` is never authorised for it (FR-026) |
| the web access switch | the Assistant's `web_access` | authorises the four web tools that it offers the model, for no research supervisor or engineer of either rank (FR-027, INV-AUT-23) |
| arguments | the parameters of the platform's definition, or of the Assistant's function | a call runs, or is handed to a client, only if its arguments fit them; otherwise a failed Action and the faults, never the values, to the model (FR-028, INV-AUT-24) |

The routed names and who authorises them:

| Name | Handler | Authorised by |
|---|---|---|
| `code_interpreter` | the sandbox ([013](../013-execution-sandbox/spec.md)) | the type `code_interpreter` |
| `computer` | the sandbox's shell | the type `computer` |
| `file_search` | knowledge search ([008](../008-knowledge/spec.md)) | the type `file_search` |
| `read_web_page`, `scroll_web_page`, `search_web_page`, `perform_web_search` | the web reader, behind the outbound policy | the type `web_search` |
| `read_scratchpad`, `update_scratchpad`, `append_scratchpad` | the thread's scratchpad | the type `scratchpad`, or a function definition with the name (declared by the platform's own Assistants only, INV-AUT-13) |
| `delegate_research_task`, `delegate_engineer_task` | delegation to a child Run (the second answers in fixed words, INV-AUT-22) | a function definition with the name (declared by the platform's own Assistants only); no platform type provides them |
| `terminal`, `file_editor` | the coding session of the Run's attempt ([016](../016-coding-agent/spec.md)) | no declaration of the Assistant: only the Run's own snapshot of an Assistant in Agent Mode that declares the type `coding` (INV-COD-01); an Assistant that declares the coding tool cannot also have a function of either name |
| `invoke_skill`, `task_tracker` (`CONDITIONAL_TOOL_NAMES`) | the coding tool's skills and task list ([016](../016-coding-agent/spec.md)) | the coding Run's snapshot, where the tool serves them and the Assistant has no function of the name; otherwise the Assistant's own function |
| `explore` (`CONDITIONAL_TOOL_NAMES`) | explorer sub-runs ([016](../016-coding-agent/spec.md)) | only a Run whose own snapshot declares explorers; the Assistant routes refuse a function named `explore` beside that declaration |
| `save_memory`, `delete_memory` (`CONDITIONAL_TOOL_NAMES`) | the notes of the Run's memory ([020](../020-agent-memory/spec.md)) | only a Run that may write its memory; the Assistant routes refuse a function of either name beside a declaration of memory; otherwise the Assistant's own function |

### RunBookkeeping

What the engine keeps in a Run's metadata and columns, and where an execution's identity comes from.

| Part | Meaning | Rule |
|---|---|---|
| reserved keys | `batfish_owner_user_id`, `scratch_pad_thread`, `root_run_id`, `parent_run_id`, `parent_action_id`, `delegated_model`, since 016 T081 `coding_explorer`, `execution_claim`, the claim of the request that executes the Run (INV-RUN-13), and since 2026-12-31 `conversation_deleted_at`, when the Run lost the words of its conversation (INV-RUN-24) (`ENGINE_OWNED_RUN_METADATA`) | a client write that names one is refused with a 422 that names it, before anything changes, on `POST /v1/runs`, `PUT /v1/runs/{run_id}/metadata` and `PATCH /v1/runs/{run_id}/fields`; the patch takes an object only, which it merges, so that a null clears nothing (`reject_cleared_metadata`, since 2026-12-30); a client's own keys are stored as before (INV-AUT-03) |
| reserved column | `Run.current_turn` (`ENGINE_OWNED_RUN_FIELDS`), the counter that the turn budget is counted against | a client's field patch that names it is refused whole (422, naming the field, nothing changes); the engine writes it through the internal entry point, which carries no caller (INV-AUT-14) |
| engine's entry point | `NativeExecutionService.create_run(..., trusted_metadata=True)` and the internal field updates, which carry no caller | the only writers of the reserved keys and the counter: a delegated child Run is created through it, and so is a coding Run's explorer (016 T081); the same call without the mark is refused like a client's (INV-AUT-03, INV-AUT-14) |
| identity | `Run.user_id` | the user every worker acts for; nothing reads it out of the metadata, so a delegation creates its Assistants, threads, messages and child Runs under the Run's owner and no one else (INV-AUT-04) |
| audit | `daemons/run_metadata_audit.py` | reads Runs in batches and prints, for each Run whose metadata names an owner that is not the Run's, a lineage that belongs to someone else or the removed endpoint override, its id, its owner and the key (the id a client claimed is shown quoted and cut short, and no endpoint or other value is printed); it has no write call and no option that writes (INV-AUT-20) |

A Run that was written before this change keeps whatever its metadata held. The engine no longer
reads an owner out of it; `scratch_pad_thread` (bounded by the scratchpad's owner check) and
`delegated_model` are still read (research.md, M5), and the audit program tells an operator which
Runs a client wrote into.

### ExecutionBoundary

The points where something that executes meets something that a tenant or a model supplies.

| Part | Meaning | Rule |
|---|---|---|
| destination | where the vLLM and Ollama workers send a prompt | the registered route or the configured server (`VLLM_BASE_URL`, `OLLAMA_BASE_URL`); neither the request nor the Run's metadata names it; a model that needs a registered route and has none is refused before any request is made (INV-AUT-05) |
| an Assistant's stores | the vector stores an Assistant update names | looked up by id and owner: a foreign id is not attached and nothing of it is read back, exactly as for an id that does not exist; the Assistant service is the only writer of the link (INV-AUT-06) |
| signer | the sandbox ticket signer (`mint_computer_ticket`) | reads `SANDBOX_AUTH_SECRET` when it signs and has no default; without it the route answers 500 in a fixed message; no production code reads a secret from the environment with a literal default (INV-AUT-07) |
| open routes | the routes that carry no API-key dependency | a closed list of ten with a reason each: `GET /`, `GET /v1/health`, `GET /openapi.json`, `GET /mydocs`, `GET /mydocs/try`, `GET /altredoc`, `GET /docs/oauth2-redirect`, `GET /v1/files/download` (the signature is the credential, PI-10), `POST /v1/completions` (authenticates inside its handler) and `WS /ws/computer` (a viewer's ticket for one room, INV-SBX-18); a route added without authentication fails until it is listed (INV-AUT-08) |
| leaf modules | `services/tool_authority.py`, `services/run_metadata_policy.py`, `services/api_key_policy.py`, `services/assistant_access.py` | import only the tool definitions of the platform (and FastAPI's `HTTPException` and `status`): no engine, harness, provider, router, client or service, so every execution mode is decided by the same code (INV-AUT-10) |
| kind of a key | the stored prefix of an `ApiKey` (`ea_` ordinary, `ad_` the bootstrap administrator, `ro_` read-only; a protected service key is `is_protected`) | made on request by `POST /v1/users/{user_id}/apikeys?read_only=true` and issued by the server, so a holder cannot turn it into another kind and no field a client writes decides it; a read-only key may use GET, HEAD and OPTIONS and is refused (403, fixed words) for every other method in every place that resolves a key; a handler that authenticates for itself has no method and refuses it (INV-AUT-11) |
| sandbox tokens | the admission check (`POST /v1/internal/sandbox/admission`) | Core signs a token that runs code for its own Runs and the coding tool alone; one that names a user and no Run admits nothing; the signature is verified, a Run's program takes no room and no viewer's role, and the one sandbox token a client is given (`GET /v1/computer/session`) watches a computer session (INV-AUT-12) |
| a computer shell's files | the frames that the sandbox sends to Core's shell client | a file is what the sandbox announced in a frame of its own, never what the terminal's text says; the link is the one made for the file's owner, and the engine signs none (INV-AUT-25) |
| a message's Assistant | `assistant_id` of a message created, answered with a tool output or saved as an assistant message over HTTP | the caller owns the Assistant, it was shared with the caller, or (protected) the protected key owns it; otherwise the 404 for an id that does not exist and nothing stored; the engine, which writes with no caller, is unchanged (INV-AUT-15) |
| web cache | the Redis keys of `WebSessionCache` | `web_session:v4:<tenant>:<hash of the URL>` and `web_favicon:v2:<tenant>:<hash of the URL>`, where `<tenant>` is a digest of the tenant's id; the engine's tenant is the Run's owner (read once per Run from the Run row), the HTTP tools' the key's owner; the reader is reached only through a view of one tenant (INV-AUT-16) |
| webhook fields | `webhook_url` and `webhook_secret`, accepted by the Assistant schemas | stored in no column and read by nothing; a sender must pass the outbound network policy and change the proof with it (INV-AUT-19) |
| credentials in source | every file of the applications and the packages | none holds a password in a connection URL; the platform's constants hold no database URL (INV-AUT-18) |
| the training application | `src/api/training/dependencies.py` and its own `services/key_policy.py` | refuses a key whose owner has an erasure receipt like an invalid key, and a read-only key for every unsafe method; imports nothing from the main API and takes only the key model from the ORM (its image's release is older); a proof compares the two copies of the rules (INV-AUT-21) |

## Reuse

Nothing here is new infrastructure. The declaration is the Assistant's `tools` array, which the
context builder already reads to show the model its tools (`PLATFORM_TOOL_MAP`); the reserved
metadata is the Run's `meta_data`, guarded as the message metadata of INV-CNV-06 is; the identity is
the Run's `user_id`; the destination is the route registry and the environment that the workers
already consulted after the override; the ownership filter is the predicate that every other
lookup of a tenant's resource carries; the open-route list is the application's own route table; the
kind of a key is the prefix that `ApiKeyService.create_key` already took as an argument and already
stored; the Assistant rule for messages is the one that Run admission used, moved to one function;
the web cache's tenant is a part of the same Redis keys.
