# Quickstart: execution authority

How to prove it, reproduce the investigation, see what a deployer or an operator notices, and
change the rules safely. Setup for the invariant suite is in
[001 quickstart](../001-platform-baseline/quickstart.md).

## 1. The proofs that run everywhere (seconds)

```bash
cd tests/invariants
python -m pytest test_execution_authority.py test_execution_authority_boundaries.py   # 50 passed (48 test functions: INV-AUT-01 to 22 and the INV-ARC-03 proof of GAP-36)
python -m pytest test_iam.py -k every_route_that_names_a_resource   # the route walk, 71 route and method pairs, about 7 s
python -m pytest test_registry.py                      # catalogue, tests, kill list and specs agree
python mutation/run_kill_list.py --context authority   # 106 mutants, about 3 min with 4 jobs
python mutation/run_kill_list.py --check               # fragments still match the code
```

The proofs run the real dispatcher (`process_tool_calls`), the real consumer handover, the real
Run, Assistant, message and key services, the real signer, the real route table of the application,
the training application's dependency and the source of the production tree, over the suite's
SQLite database with stand-ins for the file store and the model providers: no model, no network,
no credential. Run the kill list as an unprivileged user, as CI does. One story at a time:

```bash
python -m pytest test_execution_authority.py -k "platform_tool or declared_tool_type or function_declaration or own_declaration or one_set_of_names or consumer_or_mcp or declaration_cannot_be_read or ephemeral_assistants"   # US1: the model proposes, the declaration decides
python -m pytest test_execution_authority.py -k "bookkeeping or reserved_key or owner_of_a_run"      # US2: a client's field is not the engine's fact
python -m pytest test_execution_authority.py -k "where_the_server_sends or model_endpoint or ticket_signer or secret_has_a_default"   # US3: destination and signer
python -m pytest test_execution_authority.py -k every_route_authenticates                            # US4: the closed list of open routes
python -m pytest test_execution_authority.py -k vector_store; python -m pytest test_execution_authority_boundaries.py -k attaches_a_vector_store   # US5: an Assistant answers with its owner's stores
python -m pytest test_execution_authority.py -k modules_that_decide                                   # US6: the decision is a leaf
python -m pytest test_execution_authority_boundaries.py -k "read_only or sandbox_token or training_application or training_copy"   # US7: the kind of a key
python -m pytest test_execution_authority_boundaries.py -k "orchestration_tool or reserved_name or turn_counter or names_only_an_assistant or message_routes or engine_still_records"   # US8: what a client names
python -m pytest test_execution_authority_boundaries.py -k "tenant_loaded or engines_web_tools or http_web_tools or web_reader_is_reached or share_lets_the_sharee"   # US9: tenants meet
python -m pytest test_execution_authority_boundaries.py -k "matcher or password_in_a_url or no_database_credential or webhook_fields or audit or removed_engineer"   # US10: loose ends
```

The commands that reproduce each classified control are in the last column of
[research.md](research.md) section 2; `git grep -n PATTERN 6943406 -- PATH` shows the code as it
was before this change.

## 2. What a deployer or an operator notices

- **A 422 for a reserved Run metadata key.** `POST /v1/runs`, `PUT /v1/runs/{run_id}/metadata` and
  `PATCH /v1/runs/{run_id}/fields` answer `422 Reserved Run metadata: <key>` when the metadata
  names one of the six keys the engine owns. A client's own keys are stored as before. The SDK and
  its examples never write the six keys.
- **A 422 for the turn counter.** A field patch that names `current_turn` is refused whole. The
  engine's own write is unchanged.
- **A 422 for a reserved function name.** Creating or changing an Assistant with a function named
  like a scratchpad or delegation tool (`read_scratchpad`, `update_scratchpad`, `append_scratchpad`,
  `delegate_research_task`, `delegate_engineer_task`) is refused. An Assistant that already has one
  keeps working and is refused only when an update names its tools again.
- **The endpoint override is gone.** A Run's or a request's metadata no longer selects the address
  of a vLLM or Ollama server. Use the registry of routes, or `VLLM_BASE_URL` and `OLLAMA_BASE_URL`.
  A vLLM model that needs a registered route and has none is refused before any request is made.
- **`SANDBOX_AUTH_SECRET` is required to mint a computer ticket.** Without it
  `GET /v1/computer/session` answers `500 Could not generate credentials`; the setting was already
  required by the sandbox that verifies the ticket.
- **An Assistant may not name another tenant's vector store.** An update that names one attaches
  nothing and answers as it does for an id that does not exist.
- **The tool gate covers every routed name.** An Assistant that never declared the scratchpad or
  the delegation tools no longer has them called for it; the platform's own ephemeral Assistants
  declare them as functions and are unaffected.
- **Read-only keys.** `POST /v1/users/{user_id}/apikeys?read_only=true` makes a key with the prefix
  `ro_`. It can read (GET, HEAD, OPTIONS) and every other method answers `403 This API key is
  read-only.`; it also cannot be used on the completions route, which authenticates for itself and
  has no method to offer. Keys issued before the change are ordinary keys. The SDK does not send
  the parameter yet.
- **A 404 for a message that names an Assistant its writer may not use.** The Assistant a message
  names must be the writer's own or one shared with them; the engine, the SDK's own flows and the
  Playground name the Run's own Assistant, which the caller owns or has the protected key for.
- **The web cache is per tenant.** The keys are `web_session:v4:<tenant>:<hash>` and
  `web_favicon:v2:<tenant>:<hash>`. Pages cached before the upgrade are not read again and expire
  within `REDIS_WEB_TTL` (an hour by default): a tenant's first read of a page fetches it again.
- **No database URL in a constant.** `projectdavid_common.constants.platform.DIRECT_DATABASE_URL`
  reads the environment variable of the same name and is empty when it is unset; Core defines no
  such constant. Nothing in this repository read the old value. A value that was ever real must be
  rotated (research.md, M11).
- **A call of `delegate_engineer_task` is answered**, as a failed Action in fixed words that name
  only the tool; nothing is delegated and the Run goes on.
- **`apps/core/SECURITY.md`** now lists the open routes and says what a key can be made to do, and
  **`packages/platform/SECURITY.md`** says the same about keys.

### Finding the Runs that a client wrote into

```bash
python /app/src/api/entities_api/daemons/run_metadata_audit.py                    # lists, changes nothing
python /app/src/api/entities_api/daemons/run_metadata_audit.py --max-runs 100000 --batch-size 500
```

It prints `MODE: READ ONLY`, the number of findings, one `FINDING kind=... run=... run_owner=...
key=...` line each (`kind` is `owner`, `lineage` or `endpoint`) and `READ ONLY COMPLETE - NO
CHANGES`. It has no option that writes. What to do with a row it names is the operator's decision.

## 3. Reproduce the investigation

```bash
git grep -n "def get_api_key" 6943406 -- apps/core/src/api/entities_api/dependencies.py          # row 1
git grep -n -A 10 "_PLATFORM_TOOL_NAMES: frozenset" 6943406 -- apps/core/src/api/entities_api/orchestration/mixins/tool_routing_mixin.py   # row 8, the seven names
git grep -n "meta_data" 6943406 -- apps/core/src/api/entities_api/orchestration/workers/base_workers  # row 6
git grep -n -E "vllm_base_url|ollama_base_url" 6943406 -- apps/core/src                          # row 13
git grep -n "sandbox/authorize" 6943406 -- apps packages                                          # row 16: no caller
git grep -n -e "web_session:" -e "web_favicon:" 6943406 -- apps/core/src                          # row 21: no tenant in the key
git grep -l -F DIRECT_DATABASE_URL 6943406 -- apps packages                                       # row 22: file names only
```

Never print the lines that the last command finds: they are the thing the gap is about. To see the
gaps as the base had them, check out 6943406 beside this tree and run this tree's suite against it:
`INVARIANTS_CODE_ROOT=/path/to/base python -m pytest test_execution_authority.py
test_execution_authority_boundaries.py`. 41 of the 50 cases fail there (16 of 19 in the first file,
25 of 31 in the second); the 9 that pass prove controls or behaviour that already existed (the
open-route list, the consumer gate, the sandbox token's contents, the share, the webhook fields, the
training application's independence, the engine's own Assistant record and the password matcher's
own check).

## 4. Legacy Runs

A Run created before this change keeps its metadata. The engine no longer reads an owner out of it
(INV-AUT-04); `scratch_pad_thread` and `delegated_model` are still read (research.md, M5). Whether a
client ever wrote one of the six keys is a question about the database, not about the code: the
audit program above answers it.

## 5. Measured: what ordinary chat pays

Statements counted with a SQLAlchemy listener on the suite's database, one throwaway test run on
`dev` at 66792b8 and on this change (the engine's own path and the client's):

| Operation | dev (66792b8) | This change |
|---|---|---|
| `RunService.create_run` with a client's own metadata | 9 | 8 |
| `RunService.update_run_fields` from a client (metadata) | 3 | 3 |
| `RunService.update_run_fields` from the engine | 3 | 3 |
| `RunService.update_run_fields` from the engine, with `current_turn` | 3 | 3 |
| `RunService.update_run` (metadata replacement) | 3 | 3 |
| `AssistantService.update_assistant` naming one vector store | 5 | 5 |
| `AssistantService.update_assistant` renaming | 3 | 3 |
| A client's message write (create, tool output, assistant message) | 3 | 4 |
| The engine's own message write (no caller) | 2 | 2 |
| `_web_reader_for(run_id)`, first call for a Run, then the next calls | 0 | 1, then 0 |

The checks are set membership, prefix and string comparison in Python. Two reads were added where
the rule needs a fact that was not loaded: the Assistant of a client's message (one statement) and
the owner of a Run the first time one of its web tools runs (one statement per Run); a Run creation
pays one statement fewer because the Assistant's owner is let through before its share list is read.
Authentication adds none: the kind of a key is read from the row that authentication already loads.
An earlier measurement of the first six changes alone, on 6943406, found every count equal.

## 6. Change the rules

1. **A new platform tool.** Add its handler and its dispatcher branch, add its function name to the
   tool definitions that `PLATFORM_TOOL_MAP` reads (or to the orchestration names of
   `services/tool_authority.py`), and `test_the_dispatcher_the_gate_and_the_tool_lists_agree_on_one_set_of_names`
   fails until the dispatcher, the registry and the proofs' expectation tables (`HANDLERS`,
   `PROVIDED_BY_TYPE`) agree. A new orchestration name that a tenant must not use goes in
   `FUNCTION_DECLARABLE_TOOL_NAMES`.
2. **A new key the engine keeps in a Run's metadata, or a new column the engine owns.** Add it to
   `ENGINE_OWNED_RUN_METADATA` (or `ENGINE_OWNED_RUN_FIELDS`) and write it only through
   `NativeExecutionService` with `trusted_metadata=True`; the proofs' lists of reserved keys name them.
3. **A new route.** Give it `Depends(get_api_key)`. A route that must be open goes on `PUBLIC_ROUTES`
   in `test_execution_authority.py` with the reason, and the reviewer decides whether the reason
   holds. A route that changes something is refused to a read-only key by the dependency; one that
   authenticates for itself must call `enforce_key_kind` or hand `get_api_key` its request.
4. **A new kind of key.** Give it a prefix in `services/api_key_policy.py`, extend the rule there and
   in the training application's copy (`api/training/services/key_policy.py`); the proof that
   compares the two fails until they agree.
5. **A new write that names an Assistant.** Call `assert_assistant_access` in
   `services/assistant_access.py` (the routes hand it the kind of key); do not copy the rule.
6. **A new execution mode.** Authorise through `authorised_tool_names` and take the identity from
   the Run row; do not copy either. `test_the_modules_that_decide_import_nothing_that_executes`
   keeps the decision a leaf.
7. **A new caller of the web reader.** Reach it through `for_tenant`; the gateway test reads every
   call site and fails on one that names no Run.
8. **A new sender to a tenant-supplied URL (a webhook).** It must pass the outbound policy and change
   `test_nothing_stores_or_reads_the_webhook_fields_an_assistant_accepts` with it.
9. **A connection URL in a file.** Use a placeholder or the environment; the scan names the file and
   the line of a literal password and nothing else.
10. Add a test with `@pytest.mark.invariant("INV-AUT-..")` and a mutant for the guard in
    `mutation/kill_list.yaml` (the mutant's tests must carry the mutant's invariant marker), run
    `python render_contracts.py`, then `python -m pytest test_registry.py`.
