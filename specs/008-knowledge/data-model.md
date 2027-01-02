# Data model: Knowledge (files, vector stores, ingestion)

Reverse-engineered from `packages/orm` (`models.py`, `vector_inventory.py`,
`ingestion_activity.py`), `packages/common` (`files_schema.py`, `vectors_schema.py`), Core's
`files_router.py`, `vectors_router.py` and `services/ingestion/`, and the services package's
`FileService`. The parts added on 2026-12-26 describe `dev` at e0e16e4. Invariant ids refer to
[contracts/invariants.md](contracts/invariants.md).

## Aggregates

### File (root, table `files`)

| Field | Meaning | Rule |
|---|---|---|
| `id`, `user_id` | identity and owner | metadata and content readable only by the owner (INV-KNW-01) |
| `filename`, `purpose`, `mime_type`, `bytes` | description | size bounds admission to stores (INV-KNW-05); the type follows the extension, and a name with a path separator or a control character is refused |
| `deleted_at` | soft deletion, by the owner only, once | unreadable on every path, no new links, and the same 404 for the owner and for a stranger: `FileService._live_file` selects only live rows for every read in the services package, and Core's download, signing and list routes filter `deleted_at` in their own queries; only hard deletion still reaches the row, to purge its bytes (INV-KNW-02) |
| `expires_at`, `created_at` | lifetime | Core sets no `expires_at` |
| storage locations (`file_storage`) | `storage_system` (`local`, `s3` or `samba`), `storage_path` (`pd-up-{day}-{file_id}_` and the end of the name with only letters, digits, `.`, `_` and `-`, INV-KNW-10; the day of the write lets the purge program find an upload that stopped before its commit, INV-KNW-17), one primary | erasure keeps locators until physical deletion succeeds; a storage or database failure reaches the client as a fixed message such as `"Failed to retrieve file."` (INV-ARC-03); backends in [018](../018-durable-object-storage/spec.md) |

### Signed download link (value object)

`payload = "{file_id}:{expires}:{use_real_filename}"`, signed with HMAC under
`SIGNED_URL_SECRET` and served from `DOWNLOAD_BASE_URL`. Minted by `generate_signed_url` only
for the owner of a live file, for 1 to 86,400 seconds (`expires_in`, 600 by default; 422 outside
the bound). The download route answers 400 for an expired link, 403 when `_verify_sig` (a
boolean check of the signature over the whole payload) rejects any altered part, and 404 once
the file is soft-deleted or missing. Minting fails closed without the secret or the origin
(PI-10, 500). The services `FileService.get_file_as_signed_url` signs the
same payload from the same configuration, with the same bound and a default of 3,600 seconds,
so Core verifies and streams its links; no signer has a fallback key (GAP-07 and GAP-14
closed). The signature travels in the query string. The route sends only PNG, JPEG, GIF, WebP, PDF
and plain text `inline`, everything else as an attachment, always with `nosniff`, and every inline
answer but a PDF with `Content-Security-Policy: default-src 'none'; sandbox` (FR-010, INV-KNW-08).
A link minted with `as_attachment=true` carries that in its address and in the signed payload
(which ends in `:attachment`), and the route then sends every type as an attachment; without it the
payload is what it always was (FR-021). The route gets no span and the
shipped proxies write none of its requests to their access logs (FR-011, INV-KNW-09).

### VectorStore (root, table `vector_stores`)

| Field | Meaning | Rule |
|---|---|---|
| `id`, `user_id` | identity and owner | usable only by its owner (INV-KNW-03); the id is the server's, made of the owner and the client's `shared_id` (INV-KNW-15) |
| `status`, `deleted_at` | lifecycle | usable only while active (INV-KNW-03) |
| `collection_name`, `vector_size`, `embedding_model`, `distance_metric`, `config` | embedding identity | a store with an `embedding_model` takes only uploaded sources, one without takes raw vectors (FR-013); `config._pd_permanent_delete` is reserved for the committed intent to destroy |
| `file_count` | admitted sources | counts each source once (INV-KNW-05) |

**VectorStoreFile** (entity inside VectorStore, table `vector_store_files`): `source_file_id`
(empty for a raw file record, whose id is the server's, made of the store and the client's `file_id`), `status`, `ingestion_generation`,
`lease_expires_at`, `attempt_count`, `next_attempt_at`, `indexed_chunk_count`, `error_message`,
`processed_at`, `meta_data`.

- Admission (`lifecycle.admit`, INV-KNW-05): only a live file of the store's owner, larger than 0
  and at most `MAX_SOURCE_BYTES` (100 MiB); admitting the same file again returns the existing
  association.
- Claim and publish (PI-08): a claim takes a new generation and a lease (300 seconds by default);
  a leased association cannot be claimed again; only the current generation may publish, and
  only with a verified chunk count.
- Retry (PI-08): a retryable failure re-queues with `next_attempt_at = now + min(300, 30 *
  2^(attempt - 1))`; after 3 attempts the association is `failed` with the public message
  `"Document ingestion failed."`.
- Visibility (INV-KNW-04): `query_visible_store` returns only published generations of live
  sources the owner owns; a caller filter is combined with it, never substituted for it.
- Parsing bounds (`processor.py`): at most 100,000 chunks, 10,000 PDF pages and 256 MiB of
  expanded office documents.

## Supporting records

### Ingestion activity (table `ingestion_activities`)

`id`, `user_id` (the user row cannot be deleted while one exists), `worker_id`, `kind`
(`document` or `query`), `started_at`. Written before a worker or the query encoder touches the
owner's content (for a question that waits for its turn at the encoder, when its turn has come),
removed by that process when it can show that nothing it started can still write
(a source read writes nothing, so a failed or refused one keeps none). Each process holds a
database lock named after its `worker_id` for as long as it runs (`ProcessLock`); the document
worker removes the records of a process whose lock it finds free twice, 15 seconds apart
(`recover_activities`). Erasure answers 409 while one exists. It has no expiry (FR-012,
INV-KNW-06; GAP-180, closed 2026-12-26).

### Tool invocation attempt (table `tool_invocation_attempts`)

`attempt_id`, `owner_user_id`, `tool_name` (`file_search`), `run_id`, `thread_id`,
`assistant_id`, `action_id` (unique), `tool_call_id`, `price_version` (given by the billing
service at admission), the counts of stores asked, answered and failed, `result_count`,
`terminal_status`, `billing_outcome`, `started_at_us`, `finished_at_us`.

`pending`/`pending` -> `completed`/`billable`, `failed`/`non_billable_failure` or
`cancelled`/`cancelled`; a terminal row is never changed (FR-016). An administrator reads one by
id (`GET /v1/tool-invocations/{attempt_id}`); the billing service settles or releases on what it
reads there.
Core also keeps `asked_at_us`, `confirm_asks` and `confirmed_at_us`, its bookkeeping of the
settlement or release (INV-TOL-09 of [009](../009-tool-integration/spec.md)).

### Shadow vector inventory (only with `VECTOR_INVENTORY_SHADOW=1`; FR-018)

| Table | Holds |
|---|---|
| `pd_native_bytes`, `pd_raw_bytes` | what is live now: per association or raw point, the owner, store and byte count (a raw point also its `file_path`) |
| `pd_native_events` | the append-only stream of publish, detach, suspend and resume changes, numbered per owner and per store, with the byte total before and after |
| `pd_inventory_pauses` | units that are temporarily unavailable (a soft deletion, an expiry) |
| `pd_raw_receipts` | one receipt per keyed raw upload, for the replay of its `Idempotency-Key` |
| `pd_vector_erasure_cutoffs` | the billing cut-off of an erasure, keyed by the subject hash |

### Storage billing (off by default; FR-019)

`pd_storage_billing_owners`, one row per enrolled owner: `phase` (`enrolling`, `open`,
`closed`, `renewing`, `activating`, `rejecting`, `terminated`), the time it is funded until,
the acknowledged event number, the indexed bytes and the settlement cursors.
`pd_storage_billing_intents`, one row per request for growth: `prepared`, `granted`, `fenced`,
`accepted`, `rejected`, `denied`. Only an operator command enrols an owner.

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Identity and access ([002](../002-identity-access/spec.md)) | Upstream: owner and erasure fence; erasure waits for ingestion to drain |
| Conversation ([003](../003-conversation/spec.md)) | Downstream: message attachments must be live files of the author |
| Run execution ([005](../005-run-execution/spec.md)) and Agent configuration ([004](../004-agent-configuration/spec.md)) | Downstream: retrieval during runs; assistants name vector stores in `tool_resources` |
| Durable object storage ([018](../018-durable-object-storage/spec.md)) | Upstream: where the bytes of a file are kept |
| Billing service (outside this repository) | Core calls it to admit, settle and release a `file_search`, and to fund and close metered storage; both bridges are off by default and authenticate with a secret of their own |

## State and lifecycle

- File: uploaded -> destroyed by its owner at once (`DELETE /v1/files/{id}`), or soft-deleted by
  the owner and purged 48 hours later by the purge daemon, or destroyed by account erasure.
  Expiry is supported by the daemon `purge_expired_files`, which does not start by default.
- VectorStore: `active` -> soft-deleted (`deleted`) and purged 48 hours later, or deleted
  permanently at once: a committed intent, then the collection is shown to be gone, then the
  rows. No route restores a soft-deleted store.
- VectorStoreFile: `queued` -> claimed under a generation and lease -> `completed` (published with
  a verified chunk count) or re-`queued` with backoff -> `failed` after the last attempt;
  `deleted` once detached, kept so that late writes are still reclaimed.
