# Data model: Knowledge (files, vector stores, ingestion)

Reverse-engineered from `packages/orm` (`models.py`), `packages/common` (`files_schema.py`,
`vectors_schema.py`), Core's `files_router.py` and `services/ingestion/`, and the services
package's `FileService`. Invariant ids refer to
[contracts/invariants.md](contracts/invariants.md).

## Aggregates

### File (root, table `files`)

| Field | Meaning | Rule |
|---|---|---|
| `id`, `user_id` | identity and owner | metadata and content readable only by the owner (INV-KNW-01) |
| `filename`, `purpose`, `mime_type`, `bytes` | description | size bounds admission to stores (INV-KNW-05) |
| `deleted_at` | soft deletion, by the owner only, once | unreadable on every path, no new links (INV-KNW-02, GAP-06) |
| `expires_at`, `created_at` | lifetime | |
| storage locations (`file_storage`) | Samba paths, one primary | erasure keeps locators until physical deletion succeeds |

### Signed download link (value object)

`payload = "{file_id}:{expires}:{use_real_filename}"`, signed with HMAC under
`SIGNED_URL_SECRET` and served from `DOWNLOAD_BASE_URL`. Minted by `generate_signed_url` only
for the owner of a live file; `_verify_sig` refuses any altered part (403) and an expired link
(400). Minting fails closed without the secret (PI-10). Today `expires_in` has no upper bound
(GAP-07), and the services package signs with a `"default_secret_key"` fallback in another
payload format (GAP-14).

### VectorStore (root, table `vector_stores`)

| Field | Meaning | Rule |
|---|---|---|
| `id`, `user_id` | identity and owner | usable only by its owner (INV-KNW-03) |
| `status`, `deleted_at` | lifecycle | usable only while active (INV-KNW-03) |
| `collection_name`, `vector_size`, `embedding_model`, `distance_metric`, `config` | embedding identity | |
| `file_count` | admitted sources | counts each source once (INV-KNW-05) |

**VectorStoreFile** (entity inside VectorStore, table `vector_store_files`): `source_file_id`,
`status`, `ingestion_generation`, `lease_expires_at`, `attempt_count`, `next_attempt_at`,
`indexed_chunk_count`, `error_message`, `processed_at`, `meta_data`.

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

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Identity and access ([002](../002-identity-access/spec.md)) | Upstream: owner and erasure fence; erasure waits for ingestion to drain |
| Conversation ([003](../003-conversation/spec.md)) | Downstream: message attachments must be live files of the author |
| Run execution ([005](../005-run-execution/spec.md)) and Agent configuration ([004](../004-agent-configuration/spec.md)) | Downstream: retrieval during runs; assistants name vector stores in `tool_resources` |

## State and lifecycle

- File: uploaded -> (soft-deleted by the owner) -> physically deleted by erasure or expiry.
- VectorStoreFile: `queued` -> claimed under a generation and lease -> `completed` (published with
  a verified chunk count) or re-`queued` with backoff -> `failed` after the last attempt.
