# Quickstart: execution authority

How to prove it, reproduce the investigation, see what a deployer or an operator notices, and
change the rules safely. Setup for the invariant suite is in
[001 quickstart](../001-platform-baseline/quickstart.md).

## 1. The proofs that run everywhere (seconds)

```bash
cd tests/invariants
python -m pytest test_execution_authority.py           # 19 passed (INV-AUT-01 to 10 and the INV-ARC-03 proof of GAP-36)
python -m pytest test_iam.py -k every_route_that_names_a_resource   # the route walk, 71 route and method pairs, about 7 s
python -m pytest test_registry.py                      # catalogue, tests, kill list and specs agree
python mutation/run_kill_list.py --context authority   # 39 mutants, about 1 min with 4 jobs
python mutation/run_kill_list.py --check               # fragments still match the code
```

The proofs run the real dispatcher (`process_tool_calls`), the real consumer handover, the real
Run and Assistant services, the real signer and the real route table of the application, over the
suite's SQLite database with stand-ins for the file store and the model providers: no model, no
network, no credential. Run the kill list as an unprivileged user, as CI does. One story at a time:

```bash
python -m pytest test_execution_authority.py -k "platform_tool or declared_tool_type or function_declaration or one_set_of_names or consumer_or_mcp or declaration_cannot_be_read or ephemeral_assistants"   # US1: the model proposes, the declaration decides
python -m pytest test_execution_authority.py -k "bookkeeping or reserved_key or owner_of_a_run"      # US2: a client's field is not the engine's fact
python -m pytest test_execution_authority.py -k "where_the_server_sends or model_endpoint or ticket_signer or secret_has_a_default"   # US3: destination and signer
python -m pytest test_execution_authority.py -k every_route_authenticates                            # US4: the closed list of open routes
python -m pytest test_execution_authority.py -k vector_store                                          # US5: an Assistant answers with its owner's stores
python -m pytest test_execution_authority.py -k modules_that_decide                                   # US6: the decision is a leaf
```

The commands that reproduce each classified control are in the last column of
[research.md](research.md) section 2; `git grep -n PATTERN 6943406 -- PATH` shows the code as it
was before this change.

## 2. What a deployer or an operator notices

- **A 422 for a reserved Run metadata key.** `POST /v1/runs`, `PUT /v1/runs/{run_id}/metadata` and
  `PATCH /v1/runs/{run_id}/fields` answer `422 Reserved Run metadata: <key>` when the metadata
  names one of the six keys the engine owns. A client's own keys are stored as before. The SDK and
  its examples never write the six keys.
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
- **`apps/core/SECURITY.md`** now lists the open routes and says that keys carry no scope.

## 3. Reproduce the investigation

```bash
git grep -n "def get_api_key" 6943406 -- apps/core/src/api/entities_api/dependencies.py          # row 1
git grep -n -A 10 "_PLATFORM_TOOL_NAMES: frozenset" 6943406 -- apps/core/src/api/entities_api/orchestration/mixins/tool_routing_mixin.py   # row 8, the seven names
git grep -n "meta_data" 6943406 -- apps/core/src/api/entities_api/orchestration/workers/base_workers  # row 6
git grep -n -E "vllm_base_url|ollama_base_url" 6943406 -- apps/core/src                          # row 13
git grep -n "sandbox/authorize" 6943406 -- apps packages                                          # row 16: no caller
```

To see the gaps as the base had them, check out 6943406 beside this tree and run this tree's suite
against it: `INVARIANTS_CODE_ROOT=/path/to/base python -m pytest test_execution_authority.py`. 16
of the 19 proofs fail there; the 3 that pass (INV-AUT-08 and the two of INV-AUT-09) prove controls
that already existed.

## 4. Legacy Runs

A Run created before this change keeps its metadata. The engine no longer reads an owner out of it
(INV-AUT-04); `scratch_pad_thread` and `delegated_model` are still read (research.md, M5). Whether a
client ever wrote one of the six keys is a question about the database, not about the code.

## 5. Measured: what ordinary chat pays

Statements counted with a SQLAlchemy listener on both trees, on the suite's database (the same
test, `INVARIANTS_CODE_ROOT` pointing at the base and at this change):

| Operation | Base (6943406) | This change |
|---|---|---|
| `RunService.create_run` with a client's own metadata | 11 | 11 |
| `RunService.update_run_fields` from a client (metadata) | 3 | 3 |
| `RunService.update_run_fields` from the engine | 3 | 3 |
| `RunService.update_run` (metadata replacement) | 3 | 3 |
| `AssistantService.update_assistant` naming one vector store | 5 | 5 |
| `AssistantService.update_assistant` renaming | 3 | 3 |

The checks are set membership and string comparison in Python; the ownership predicate of the vector
store lookup is part of a statement that already ran. The dispatcher's gate reads the Assistant's
configuration from the same cache as before.

## 6. Change the rules

1. **A new platform tool.** Add its handler and its dispatcher branch, add its function name to the
   tool definitions that `PLATFORM_TOOL_MAP` reads (or to the orchestration names of
   `services/tool_authority.py`), and `test_the_dispatcher_the_gate_and_the_tool_lists_agree_on_one_set_of_names`
   fails until the dispatcher, the registry and the proofs' expectation tables (`HANDLERS`,
   `PROVIDED_BY_TYPE`) agree.
2. **A new key the engine keeps in a Run's metadata.** Add it to `ENGINE_OWNED_RUN_METADATA` and
   write it only through `NativeExecutionService` with `trusted_metadata=True`; the proof's list of
   reserved keys (`test_a_client_cannot_write_the_engines_bookkeeping_into_a_run`) names them.
3. **A new route.** Give it `Depends(get_api_key)`. A route that must be open goes on `PUBLIC_ROUTES`
   in `test_execution_authority.py` with the reason, and the reviewer decides whether the reason
   holds.
4. **A new execution mode.** Authorise through `authorised_tool_names` and take the identity from
   the Run row; do not copy either. `test_the_modules_that_decide_import_nothing_that_executes`
   keeps the decision a leaf.
5. Add a test with `@pytest.mark.invariant("INV-AUT-..")` and a mutant for the guard in
   `mutation/kill_list.yaml` (the mutant's tests must carry the mutant's invariant marker), run
   `python render_contracts.py`, then `python -m pytest test_registry.py`.
