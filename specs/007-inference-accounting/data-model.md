# Data model: Inference accounting and credentials

Reverse-engineered from `packages/orm` (`inference_usage.py`, `provider_keys.py`,
`models.py::Credential`), `packages/common` (`usage_schema.py`, `provider_keys_schemas.py`) and
Core's usage, provider key and credential services. Invariant ids refer to
[contracts/invariants.md](contracts/invariants.md).

## Aggregates

### InferenceUsageAttempt (root, table `inference_usage_attempts`)

| Field | Meaning | Rule |
|---|---|---|
| `attempt_id`, `owner_user_id` | identity and owner | immutable; exact replay returns the row, any difference conflicts (INV-INF-02) |
| `provider`, `requested_model`, `upstream_model`, `provider_key_id`, `logical_request_id` | what was asked of whom | the provider key must be the owner's active key of that provider (PI-09) |
| `run_id`, `root_run_id`, `thread_id`, requested and effective assistant, `execution_epoch_id`, `execution_actor_id` | lineage | verified against live rows the owner owns; a call of a run that executes under an attempt of its own is verified under the live root actor that the run's accounting is bound to (the harness's actor of the attempt, bound by the engine before any call, or a supervisor for its turn; GAP-54 closed 2026-12-19); stateless attempts carry none (INV-INF-02) |
| `transport_status` | `pending` -> `streaming` -> `completed`, `failed`, `incomplete`, `cancelled` or `closed` | claimed once, finalised once (PI-03); a managed call ends `cancelled` or `closed` only when the process stops, since it runs to its end whoever stops reading it (INV-INF-14) |
| `authority`, `usage_is_final`, `estimator` | `provider_reported`, `estimated` or `unavailable` | consistent with the counts (INV-INF-01) |
| `input_tokens`, `output_tokens`, `total_tokens`, `cached_input_tokens`, `cache_write_input_tokens`, `reasoning_output_tokens` | counts | total = input + output; the input read from the host's prompt cache and the input written to it lie within the input, together too; reasoning within output; held by the service and by check constraints (INV-INF-01). For a managed model whose host is known to keep no cache a report of either is not settled (INV-INF-18) |
| `provider_response_id`, `invalid_usage_frames`, `conflicting_response_ids` | stream diagnostics | conflicted attempts are excluded from summaries (INV-INF-03) |
| `created_at_us`, `started_at_us`, `finished_at_us` | clocks | finished only in a terminal transport status |

Lifecycle: `reserve_attempt` (fenced by quarantine, PI-03) -> `claim_attempt` (first claim moves
to `streaming`; later claims are refused) -> `finalize_attempt` (once; exact replay is a no-op;
a different outcome conflicts) or `recover_abandoned_attempt` (only with
`confirmed_inactive=True`; sets `incomplete`, authority `unavailable`, no counts; never replaces
a terminal observation, PI-04). Reservation and claim take the quarantine fence; the terminal
observation and the recovery do not, because the end of admitted work is not new work: they
refuse only an owner that is gone, and they lock the user row before the attempt row, as erasure
does. While an attempt of the owner is `pending` or `streaming`, erasure refuses with 409 (PI-18,
owned by [002](../002-identity-access/data-model.md)). The operator command
`python -m src.api.entities_api.daemons.recover_inference_attempts` lists an owner's unfinished
attempts (a dry run) and recovers one only with `--attempt-id` and `--confirmed-inactive`.

**A managed model** (value object, code and no table: `BedrockModel` in `clients/bedrock_models.py`): the
upstream name, the family, the caps and window, which counts its usage must report, and `prompt_reuse`,
whether its host may serve the start of a prompt again. Where it may, the request carries the **owner's
mark**, `[cache mark <16 hex digits>: not part of the task]`: the first 64 bits of a SHA-256 digest of
`owner_user_id` under a fixed prefix, made for each request and stored nowhere (INV-INF-18; GAP-88 closed
2026-12-23; [contracts/prompt-caching.md](contracts/prompt-caching.md), sections 3 and 5). What the callers of
the compatible routes are shown of the two cache counts is in its section 6 (GAP-90 closed 2026-12-23).

Run usage (INV-INF-03): `inference_usage_query_service.py` sums the owner's attempts for a run,
excluding conflicted ones, and never writes the run row; the run's `usage` column is a read
model.

### ProviderKey (root, table `provider_keys`)

| Field | Meaning | Rule |
|---|---|---|
| `owner_id`, `provider`, `name` | owner-scoped key | foreign ids are not found (INV-INF-05) |
| `fingerprint` | HMAC-SHA256 under `PROJECT_DAVID_PROVIDER_KEY_HMAC_KEY` (32 bytes), bound to owner and provider | no valid key: registration fails closed (INV-INF-04); deduplicates an owner's identical secrets |
| `credential_id` | the encrypted secret | released only by `resolve_for_inference` for an active key of the requested provider (PI-09) |
| `revoked_at` | permanent revocation | fingerprint cleared, ciphertext retired, never revived (INV-INF-05) |

The secret itself is write-only: `ProviderKeyCreate` keeps it out of `repr` and serialisation,
and no read model or listing carries the secret, the fingerprint or the credential id
(INV-INF-07).

### Credential (root, table `credentials`)

`owner_id`, `kind`, `encryption_version`, `encrypted_payload` (Fernet under
`PROJECT_DAVID_CREDENTIAL_KEY`). Resolved only for its owner and kind; a wrong or missing key
fails closed (INV-INF-06). MCP registrations also reference credentials
([009](../009-tool-integration/data-model.md)).

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Identity and access ([002](../002-identity-access/spec.md)) | Upstream: owner and quarantine fence (PI-02, PI-03); erasure waits for the owner's unfinished attempts (PI-18) |
| Run execution ([005](../005-run-execution/spec.md)) and Execution ledger ([006](../006-execution-ledger/spec.md)) | Upstream: lineage an attempt must match; usage flows back to runs as a read model |
| Tool integration ([009](../009-tool-integration/spec.md)) | Shares the Credential aggregate for MCP authentication |

## Locks (proved on MySQL)

Provider key resolution locks the key row against concurrent revocation; attempt operations lock
the attempt row (`_locked`). Each of these takes the owner's row before: a claim and an attempt's end in
their fences, and the revocation because MySQL locks that row for it in any case. The fingerprint, which
a revocation clears, is part of the index that serves the key's reference to its owner, so without the
lock at the start (`revoke`) the owner's row would come last, behind the key's, and a claim that begins
with the key takes the two the other way round.

The claim of a model call writes to its Run's record, so it keeps that record's order and asks for
what is committed before its first statement (PI-22, [006](../006-execution-ledger/data-model.md),
"Locks"): the owner's row, the erasure receipt, the Run's (a research worker's before its root's) and
the attempt's. The suite reads this off the statements that Core sends.

SQLite ignores `SELECT ... FOR UPDATE`, so since 2026-12-22 `test_mysql_meetings.py` lets these requests
meet on a MySQL server, two at a time and at each step of both: a call's claim, its end and its closure
with proof, a revocation beside a resolution, a claim and itself, a key registered twice, and claims of
different Runs. Until its first run the order of the revocation was reviewed only, and was wrong
(GAP-78).
