# Data model: Execution authority

Derived from `apps/core/src/api/entities_api/services/tool_authority.py`,
`services/run_metadata_policy.py` and the places that read them (the dispatcher, the consumer
handover, the Run service, the workers, the Assistant service and the sandbox signer). Invariant
ids refer to [contracts/invariants.md](contracts/invariants.md). **This context declares no table
and no column.** Everything below is a rule about data that already exists: the Assistant's
`tools` array ([004](../004-agent-configuration/data-model.md)), the Run's `meta_data` and owner
([005](../005-run-execution/data-model.md)), the vector stores an Assistant answers with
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

 client write of a Run ──> RunService ──reject_engine_owned_metadata──> 422, nothing changes
 engine write of a Run ──> NativeExecutionService (trusted_metadata)  ──> the reserved keys are written
 Run row (user_id) ─────────────────────────────────────────────────────> the identity every worker acts under
```

## Aggregates

### ToolAuthority

What an Assistant has authorised a model to call. It has no table: the declaration is the
Assistant's `tools` array; the registry and the decision are code.

| Part | Meaning | Rule |
|---|---|---|
| declaration | `Assistant.tools`: platform tool types (`{"type": "web_search"}`) and function definitions (`{"type": "function", "function": {"name": ...}}`) | written only by the Assistant's owner (INV-AGT-01); the only input of the decision; a Run's own `tools` override is stored and read by nothing that authorises (research.md, row 12) |
| registry | `ROUTED_TOOL_NAMES`: the twelve names the dispatcher sends to a platform handler | the dispatcher's branches, the gate, the MCP alias check and the platform's tool lists are this one set (INV-AUT-02) |
| decision | `authorised_tool_names(tools)`: the routed names that a declaration authorises | a platform tool type authorises the functions it provides; a function definition authorises only the scratchpad and delegation tools; a malformed or unreadable declaration authorises nothing and raises nothing (INV-AUT-01) |
| refusal | an error tool message in the thread that names the tool and says it is not available to this assistant | no handler runs, no Action exists, the model is told not to ask again; the text carries no cause (INV-AUT-01, INV-AUT-09) |
| consumer gate | the names of the Assistant's function definitions | a consumer or MCP function runs only if declared; a refused call creates no Action, looks up no MCP executor, hands nothing to a client and changes no Run status; an unreadable declaration authorises nothing (INV-AUT-09) |

The twelve routed names and who authorises them:

| Name | Handler | Authorised by |
|---|---|---|
| `code_interpreter` | the sandbox ([013](../013-execution-sandbox/spec.md)) | the type `code_interpreter` |
| `computer` | the sandbox's shell | the type `computer` |
| `file_search` | knowledge search ([008](../008-knowledge/spec.md)) | the type `file_search` |
| `read_web_page`, `scroll_web_page`, `search_web_page`, `perform_web_search` | the web reader, behind the outbound policy | the type `web_search` |
| `read_scratchpad`, `update_scratchpad`, `append_scratchpad` | the thread's scratchpad | the type `scratchpad`, or a function definition with the name |
| `delegate_research_task`, `delegate_engineer_task` | delegation to a child Run (the second has no handler, research.md M6) | a function definition with the name; no platform type provides them |

### RunBookkeeping

What the engine keeps in a Run's metadata, and where an execution's identity comes from.

| Part | Meaning | Rule |
|---|---|---|
| reserved keys | `batfish_owner_user_id`, `scratch_pad_thread`, `root_run_id`, `parent_run_id`, `parent_action_id`, `delegated_model` (`ENGINE_OWNED_RUN_METADATA`) | a client write that names one is refused with a 422 that names it, before anything changes, on `POST /v1/runs`, `PUT /v1/runs/{run_id}/metadata` and `PATCH /v1/runs/{run_id}/fields`; a client's own keys are stored as before (INV-AUT-03) |
| engine's entry point | `NativeExecutionService.create_run(..., trusted_metadata=True)` and the internal field updates, which carry no caller | the only writers of the reserved keys: a delegated child Run is created through it; the same call without the mark is refused like a client's (INV-AUT-03) |
| identity | `Run.user_id` | the user every worker acts for; nothing reads it out of the metadata, so a delegation creates its Assistants, threads, messages and child Runs under the Run's owner and no one else (INV-AUT-04) |

A Run that was written before this change keeps whatever its metadata held. The engine no longer
reads an owner out of it; `scratch_pad_thread` (bounded by the scratchpad's owner check) and
`delegated_model` are still read (research.md, M5).

### ExecutionBoundary

The points where something that executes meets something that a tenant or a model supplies.

| Part | Meaning | Rule |
|---|---|---|
| destination | where the vLLM and Ollama workers send a prompt | the registered route or the configured server (`VLLM_BASE_URL`, `OLLAMA_BASE_URL`); neither the request nor the Run's metadata names it; a model that needs a registered route and has none is refused before any request is made (INV-AUT-05) |
| an Assistant's stores | the vector stores an Assistant update names | looked up by id and owner: a foreign id is not attached and nothing of it is read back, exactly as for an id that does not exist (INV-AUT-06) |
| signer | the sandbox ticket signer (`mint_computer_ticket`) | reads `SANDBOX_AUTH_SECRET` when it signs and has no default; without it the route answers 500 in a fixed message; no production code reads a secret from the environment with a literal default (INV-AUT-07) |
| open routes | the routes that carry no API-key dependency | a closed list of eight with a reason each: `GET /`, `GET /v1/health`, `GET /openapi.json`, `GET /mydocs`, `GET /altredoc`, `GET /docs/oauth2-redirect`, `GET /v1/files/download` (the signature is the credential, PI-10) and `POST /v1/completions` (authenticates inside its handler); a route added without authentication fails until it is listed (INV-AUT-08) |
| leaf modules | `services/tool_authority.py`, `services/run_metadata_policy.py` | import only the tool definitions of the platform (and FastAPI's `HTTPException`): no engine, harness, provider, router, client or service, so every execution mode is decided by the same code (INV-AUT-10) |

## Reuse

Nothing here is new infrastructure. The declaration is the Assistant's `tools` array, which the
context builder already reads to show the model its tools (`PLATFORM_TOOL_MAP`); the reserved
metadata is the Run's `meta_data`, guarded as the message metadata of INV-CNV-06 is; the identity is
the Run's `user_id`; the destination is the route registry and the environment that the workers
already consulted after the override; the ownership filter is the predicate that every other
lookup of a tenant's resource carries; the open-route list is the application's own route table.
