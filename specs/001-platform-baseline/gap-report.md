# Gap report: constitution and spec versus the existing code

**Baseline**: `dev` at 25af2f7 (2026-12-10) | **Constitution**: v1.0.0 |
**Catalogue**: `tests/invariants/invariants.yaml` (73 invariants, 17 gaps)

## Summary

The platform's deepest guarantees hold. Erasure quarantine, the execution ledger, usage
accounting, provider secrets, MCP outbound safety, run lifecycle rules and training ownership are
enforced in code, and 116 of 116 required mutants of those guards are killed by the suite. The
gaps sit at the edges, where a route or a sibling component skips the rule its neighbours follow:

- **2 critical**: any tenant can read any thread by id (GAP-01), and a model can make the web
  reader fetch internal and cloud metadata addresses (GAP-04).
- **4 high**: thread enumeration of any user (GAP-02), forgeable message senders that also
  corrupt erasure (GAP-03), soft-deleted files that stay readable (GAP-06), and an SDK run
  monitor that never sees tool calls or completion (GAP-09).
- **10 medium** and **1 low**: an existence oracle (403 instead of 404), dropped updates,
  unbounded or forgeable download links, a replaceable license trust anchor, raw error text,
  duplicate module imports and an unanchored hash chain.

All 17 gaps are registered; 16 are encoded as strict expected failures (`xfail(strict=True)`),
so a fix makes its test pass unexpectedly and the suite fails until the catalogue is updated.
GAP-17 is an absent capability and is documented only. Nothing in `packages/` or `apps/` was
changed; per AGENTS.md, fixes belong in the legacy repositories (see the Convergence phase in
[tasks.md](tasks.md)).

| Gap | Severity | Principle | Invariant | Finding |
|---|---|---|---|---|
| GAP-01 | critical | I | INV-CNV-02 | `GET /v1/threads/{id}` returns any tenant's thread with its participants |
| GAP-04 | critical | VI | PI-06 | Model-directed web reads reach loopback, private and metadata addresses |
| GAP-02 | high | I | INV-CNV-03 | `GET /v1/threads/user/{user_id}[/records]` lists any user's threads |
| GAP-03 | high | I, II | INV-CNV-07 | A message's `sender_id` comes from the request body |
| GAP-06 | high | I | INV-KNW-02 | Soft-deleted files stay readable by id, as base64 and through earlier links |
| GAP-09 | high | VII | PI-11 | The SDK `HttpRunMonitor` never recognises `action_required` or a terminal status |
| GAP-05 | medium | III | INV-IAM-09 | `PUT /v1/users/{id}` answers 200 and persists nothing |
| GAP-07 | medium | V | PI-10 | The caller chooses a signed link's lifetime without an upper bound |
| GAP-08 | medium | V | INV-DST-02 | `PDAVID_PUBLIC_KEY_B64` and a future-dated grace marker defeat licensing |
| GAP-10 | medium | I | INV-IAM-08 | Foreign ids answer 403, confirming they exist |
| GAP-11 | medium | III | INV-CNV-01 | `PUT /v1/threads/{id}` drops every metadata change after the first |
| GAP-13 | medium | III | INV-RUN-04 | `PATCH /v1/runs/{id}/fields` writes terminal timestamps without a status change |
| GAP-14 | medium | V | PI-10 | The services package signs links with a fallback secret and a payload Core rejects |
| GAP-15 | medium | VII | INV-ARC-01 | 53 Core modules import `entities_api.*`, the rest `src.api.entities_api.*` |
| GAP-16 | medium | V | INV-ARC-03 | HTTP 500 responses carry raw internal exception text |
| GAP-17 | medium | IV | INV-LED-05 | The event hash chain has no in-product verifier or external anchor |
| GAP-12 | low | III | INV-CNV-01 | The detailed thread read never reports the owner |

## Critical gaps

### GAP-01: any tenant reads any thread

- **Where**: `apps/core/src/api/entities_api/routers/threads_router.py::get_thread` calls
  `ThreadService.get_thread(thread_id)` with no caller; neither checks ownership or
  participation. Writes on the same aggregate do check (`ThreadService._assert_owner`).
- **Impact**: with a thread id (ids appear in URLs, logs, shared links and the SDK), any
  authenticated user reads the thread's metadata and the ids and details of its participants.
- **Proof**: `test_conversation.py::test_a_stranger_cannot_read_a_thread` (strict xfail).
- **Fix**: authorise the read in the service (owner or participant) and answer 404 otherwise.

### GAP-04: server-side request forgery through the web reader

- **Where**: `apps/core/src/api/entities_api/services/web_reader.py::UniversalWebReader` drives
  a headless browser to model-chosen URLs without the outbound network policy. The favicon
  resolver and the MCP transport already use `outbound_network_policy`; the reader does not.
- **Impact**: a prompt (or a page the model reads) can make the platform fetch
  `http://169.254.169.254/...` (cloud instance metadata), `http://127.0.0.1:6333/...` (the vector
  database) or any private address and return the content into the conversation.
- **Proof**: `test_tooling.py::test_a_model_directed_web_read_passes_the_outbound_policy`,
  three internal URLs, with a stand-in browser that honours route interception (strict xfail).
- **Fix**: route every navigation and sub-request through the policy (resolve, check every
  address, pin the connection), the way `mcp_outbound_transport.py` does.

## High gaps

- **GAP-02** (`list_user_threads`, `list_user_thread_records`): the user id in the path is
  trusted, so any user enumerates any other user's threads. Derive the user from the key.
  Proof: `test_conversation.py::test_a_user_cannot_enumerate_another_users_threads`.
- **GAP-03** (`MessageService.create_message`): `sender_id` is copied from the body. Users can
  impersonate each other, and account erasure deletes messages by `sender_id`
  (`account_erasure.py`), so erasing a user also deletes messages another tenant forged in that
  user's name in the other tenant's own thread, and misses messages the erased user forged
  under someone else's id. Proof:
  `test_conversation.py::test_a_user_message_is_attributed_to_the_authenticated_principal`.
- **GAP-06** (`files_router.py`: `retrieve_file_metadata`, `get_file_as_base64`,
  `download_file`): soft deletion only stops new links; metadata, base64 content and links
  minted before the deletion keep working. Proof:
  `test_knowledge.py::test_a_soft_deleted_file_is_unreadable_on_every_path`.
- **GAP-09** (`packages/sdk/src/projectdavid/utils/run_monitor.py::HttpRunMonitor`):
  `TERMINAL_STATUSES` is a tuple wrapping a set and `ACTION_REQUIRED_STATUS` is
  `("pending_action",)` while the server publishes `action_required`, so membership tests against
  a status string never match; clients using the monitor never see tool calls or completion.
  Proof: `test_sdk.py::test_the_sdk_monitor_observes_action_required_and_completion`.

## Medium and low gaps

- **GAP-05**: Core's `UserUpdate` serializer has only `name`, which is not a `User` column, so
  `UserService.update_user` finds nothing to set and answers 200. Align the schema or answer 422.
- **GAP-07**: `generate_signed_url` accepts any `expires_in`; the suite mints a 32-year link.
  Bound it (for example 1 to 3600 seconds).
- **GAP-08**: `_get_public_key` prefers `PDAVID_PUBLIC_KEY_B64` from the environment, so anyone
  can self-sign a license; a grace marker dated in the future gives a negative age and an
  endless grace period. Pin the anchor in code; reject future markers.
- **GAP-10**: runs, threads, messages, assistants and files answer 403 for foreign ids and 404
  for missing ones. The services `FileService._assert_owner` docstring promises the opposite;
  training jobs already answer 404. Answer 404 everywhere.
- **GAP-11**: `ThreadService.update_thread` mutates the stored metadata dict in place, so the
  ORM sees no change after the first update. Assign a new dict or flag it modified.
- **GAP-13**: `update_run_fields` lets `completed_at` and `failed_at` (both in
  `MUTABLE_RUN_FIELDS`) be patched while the status is unchanged. Only status transitions should
  write them.
- **GAP-14**: `FileService.get_file_as_signed_url` and `SambaClient.get_file_as_signed_url` sign
  with `"default_secret_key"` when `SIGNED_URL_SECRET` is unset, in a payload format Core's
  `_verify_sig` rejects. Only the unmounted `samba_router` calls them today; remove the fallback
  or the signers.
- **GAP-15**: 53 Core modules import `entities_api.*`, others `src.api.entities_api.*`, and some
  (`dependencies.py`) mix both. Python loads two copies of such modules, duplicating singletons,
  caches and locks. Pick one root and lint for the other.
- **GAP-16**: `FileService.get_file_as_base64` (services package) returns `str(exc)` in a 500,
  disclosing storage hosts and account names. Log with a correlation id; return a fixed message.
- **GAP-17**: `ExecutionLedgerService.append_event` builds a per-epoch hash chain but, as its
  docstring says, the chain only detects alteration against a trusted anchor, which the product
  does not keep. Anchor the latest digest externally and ship a verifier.
- **GAP-12** (low): `_create_thread_read_detailed` never sets `owner_id`.

## Other observations (not invariant violations)

- `api_key_router` is included twice in `routers/__init__.py` (lines 45 and 47): duplicate
  routes and OpenAPI operations.
- `routers/samba_router.py` is not mounted anywhere; it is the only caller of the GAP-14 signers.
- `ThreadService.create_thread` crashes (`in_(None)`) when `participant_ids` is omitted at the
  service level; the router always passes a list, so only internal callers can hit it.
- Users are added to threads as participants without their consent; participants can read the
  thread but cannot change it or its messages (INV-CNV-04 confines messages to the owner).
- `validate_license` subtracts a timezone-aware `now` from the license's `expires_at`; a license
  signed with a naive timestamp raises `TypeError` instead of returning INVALID.
- An assistant can reference another tenant's vector store id; retrieval is still authorised
  against the run owner (INV-KNW-03, INV-KNW-04), so nothing leaks, but the reference is
  accepted silently.
- Several guards are layered (query filter plus post-check, service check plus unique
  constraint, owner check before and after root resolution). Good practice; the kill list
  removes both layers where removing one is invisible.

## What was verified and what was not

- **Verified offline**: 204 invariant test cases against the real production code (73
  invariants, 12 contexts), 116 required mutants (all killed), registry checks for catalogue,
  markers, kill list and rendered contracts. Total suite time about 3 minutes on 4 cores.
- **Not verified**: MySQL row locks and lock ordering (SQLite ignores `FOR UPDATE`), Redis,
  Samba, Qdrant filters at the server, real HTTP and browser traffic, GPU training workers,
  Core's Rust extensions, and the private portal and governance repositories (out of scope by
  rule). Core's own unit tests were run once as a baseline; their failures come from a missing
  compiled Rust extension in this environment, not from this work.
- **Reproduce**: see [quickstart.md](quickstart.md).
