# Data model: Identity and access

Reverse-engineered from `packages/orm` (`models.py`), Core's `dependencies.py`,
`api_key_service.py`, `erasure_state.py`, `account_erasure.py` and `user_service.py`. Invariant
ids refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### User (root)

| Field | Meaning | Rule |
|---|---|---|
| `id` | server-assigned id | |
| `oauth_provider`, `provider_user_id` | external identity | unique together (`uq_user_oauth_provider_id`): one user per identity (INV-IAM-06) |
| `full_name`, `given_name`, `family_name`, `picture_url` | profile | a permitted update persists, or is refused with 422 when the field is not a profile column or the value is longer than its column (INV-IAM-09, GAP-05 closed 2026-12-12) |
| `email` | address | unique; only an administrator changes it (403 otherwise, 409 when another account holds the new address); a new address is unverified unless the same update sets its verification (INV-IAM-07, INV-IAM-09) |
| `email_verified` | verification | only an administrator changes it (INV-IAM-07) |
| `is_admin` | privilege | not a profile field: a body that carries it is refused (422), whoever sends it (INV-IAM-07) |
| `created_at`, `updated_at` | clocks | |

Mutation fence (INV-IAM-04): `require_mutable_user` answers 404 for an unknown user and 409 for
a user with an erasure receipt, inside the caller's transaction. From dev at e0e16e4, it is called
by the API key service (create, protect, revoke), the user service, the Playground bootstrap, the
run service, the execution ledger, the native execution service, usage accounting, the coding
steering, approval and credential services, the vector store routes, the ingestion services and
the expired-file purge. The request writers of assistants, threads, messages and scratchpads call
`fence_write`, which takes it for the caller and, after the caller's right is decided, refuses a
named user (participant, share target) under erasure; the scratchpad's notes in Redis are checked
before and after their write (INV-IAM-04). Provisioning reads the receipt itself.

### ApiKey (root)

| Field | Meaning | Rule |
|---|---|---|
| `prefix` | 8-character lookup prefix | lookup only; never proof of possession; a key begins `ea_`, a read-only one `ro_` |
| `hashed_key` | bcrypt hash of the full secret | the only stored form of the secret (INV-IAM-01) |
| `user_id` | owner | resolved by authentication (INV-IAM-02) |
| `is_active`, `expires_at` | revocation and expiry | admission requires active and unexpired (INV-IAM-02); `expires_at` is now plus the lifetime in days that the request names (from 1 to 36500, else 422), or empty for a key that never expires. Revoking sets both: a key that is off and has not expired waits for the access of its account to be opened (INV-IAM-18) |
| `is_protected` | platform service key | outside self-service management (INV-IAM-03); set only by the administrator route, and kept when the key ends, so that an ended one never turns up among its owner's keys |
| `key_name` (at most 100 characters), `created_at` | descriptive | |
| `last_used_at` | published by the key routes | the last admitted request, written by the admission at most every five minutes, in a transaction of its own (T029); a refused request and a failed write leave it; revoking keeps it |

Admission (`get_api_key`): find by prefix, verify the full secret against the hash, require
active and unexpired, require no erasure receipt for the owner, resolve the owner.

### Routes that manage users and keys (from dev at e0e16e4)

| Route | Who | Does |
|---|---|---|
| `POST /v1/users` | administrator | creates a user (409 for a taken email) |
| `GET /v1/users/{id}`, `PUT /v1/users/{id}` | the user or an administrator | reads or updates the profile (403 otherwise) |
| `DELETE /v1/users/{id}` | administrator, not for itself | erases the account (204, 409 pending, 503, 404) |
| `POST`, `GET /v1/users/{id}/apikeys`; `GET`, `DELETE .../{prefix}` | the user or an administrator | ordinary keys; protected keys behave as missing |
| `GET /v1/auth/validate-key` | any key | the key's owner |
| `POST /v1/admin/users/provision` | administrator | one user and one fresh key of a named kind for an external account (`full_name`, `email`, `external_reference`, `key_name`); the provider value of such a user is a constant of the service |
| `POST /v1/admin/users/{id}/keys` | administrator | an ordinary key for that user (name and lifetime; never read-only) |
| `PUT /v1/admin/users/{id}/keys/{prefix}/protection` | administrator | protects an active key |
| `GET /v1/admin/users/{id}/keys/protection` | administrator | the prefixes of the account's protected keys that work, so none that ended or expired (`keys`; an unknown account has none) |
| `DELETE /v1/admin/users/{id}/keys/{prefix}/protection` | administrator | ends a protected key for good (204, repeatable; 404 for an ordinary, foreign or unknown one; INV-IAM-03) |
| `GET /v1/admin/users/{id}/protected-resources` | administrator | state of a named key and of the Playground assistant, and how many other protected keys work (`other_protected_keys`) |
| `GET /v1/admin/users/{id}/access` | administrator | whether the account is `present`, an `administrator`'s, `deleting`, `deleted` or `unknown`, the prefixes of its owner's keys that work, and when one was last used |
| `POST /v1/admin/users/{id}/access/close` | administrator, not for an administrator's account | turns off the keys that the owner holds and cancels the Runs that have not ended; answers the prefixes and how many Runs (INV-IAM-18) |
| `POST /v1/admin/users/{id}/access/open` | administrator, not for an administrator's account | turns on the named keys, those that the owner holds alone (`keys`: prefixes, at most 1000) |

Closing and opening take the row of the account like the issue of a key and an erasure, so none of them
passes another. An erasure of a closed account works as of any other. A thread, a file or a price of the
account does not know that its access is closed, and a signed link to a file, which is no key, lasts its 24 hours.

### AccountErasure (root, the receipt)

| Field | Meaning | Rule |
|---|---|---|
| `subject_hash` | `sha256("core-account-erasure:v1:" + user_id)` | primary key; the user id is never stored (INV-IAM-05) |
| `state` | `pending` or `complete` | pending from quarantine until reconciliation finishes |
| `created_at`, `completed_at` | clocks (integers) | |

## Erasure process (PI-02)

1. **Quarantine** (`begin_erasure`, one idempotent transaction): lock the user row, lock the
   receipt, write `pending`, deactivate every API key including protected ones, and record that the
   egress proxy and the git proxy of the coding agent have to drop what they hold of the account
   (`coding_credential_revocations`, INV-COD-59). Nothing is
   deleted. After the commit, both proxies are told at once, the account's queued training jobs are cancelled, running ones asked to
   stop and the deployments of its fine-tuned models taken down (010 FR-010, INV-TRN-07).
2. **Fence**: from the commit on, authentication (INV-IAM-02), run admission (PI-01, in
   [005](../005-run-execution/spec.md)), ledger admission (INV-LED-08, in
   [006](../006-execution-ledger/spec.md)) and accounting (PI-03, in
   [007](../007-inference-accounting/spec.md)) refuse the account.
3. **Reconcile** (`erase_user`): refuse with 409 while admitted requests are still active (a
   managed call that runs on after its caller left counts until it has recorded its end and its
   request to settle has returned), runs are not terminal, ingestion has not drained, an inference
   attempt of the account is reserved or streaming in any process (PI-18), a training job or
   preparation of the account is still working (INV-TRN-07), sandboxes remain, or one of the two proxies
   has not confirmed that it dropped the account's access (INV-COD-59); otherwise delete
   the account's resources and mark the receipt `complete`. A refused attempt keeps the receipt
   `pending` for a retry.
4. **The end of admitted work** goes on while the receipt is pending: an ingestion worker
   acknowledges its job, and an inference attempt records its terminal observation, or an operator
   closes it with proof that its call cannot run
   (`python -m src.api.entities_api.daemons.recover_inference_attempts`, PI-04). Only an owner that
   is gone refuses it (INV-IAM-04).

### What the completion removes, keeps and refuses (from dev at e0e16e4)

| | |
|---|---|
| Removed | the account's Runs, Actions and ledger records; messages by thread (of the threads below), by sender and by Run, and the tool outputs of its Runs that name their Action instead; scratchpads; what the account's agents remember about themselves and their end users ([020](../020-agent-memory/spec.md)); git link and workspace bindings; the coding agent's network credentials and the records of access that was taken away (INV-COD-59); datasets, training jobs, fine-tuned models, their deployments and adapter directories (INV-TRN-07); threads that no other account takes part in, wrote in or ran on; the account's assistants, shared or not (soft-deleted ones included); credentials; keys; the user row. A thread or assistant without an owner whose only participant or user is the account goes with it |
| Removed from Redis | the cached configurations of the removed assistants, the histories of affected threads (fenced for five minutes, so that a load under way keeps nothing, INV-CNV-10), scratchpad keys, inventory, coding steering and frame keys; a Redis that cannot be reached answers 503 |
| Minimised | audit rows of the account and of the removed ids lose user, entity, address and details |
| Kept | a thread that another account takes part in, wrote in or ran on: without an owner, without the erased account's messages, metadata and tool resources, with the time of the erasure in `meta_data.erasure_orphaned_at`, and with the other accounts' messages, Runs and participants; a Run of another account on a removed assistant, without its tool declarations and resources (INV-IAM-13, INV-IAM-16) |
| Refused (409, stays pending) | requests still counted; a Run of the account not ended; ingestion not drained; a model call not ended; sandboxes left; a proxy that has not confirmed that it dropped the account's access; a training job or preparation still working, or training files that cannot be reached; an execution actor not retired; a delegation across accounts; a retention hold not released |

A thread that is kept has no owner: nobody changes, deletes or runs on it (INV-CNV-01). The thread
purge (`daemons/purge_orphaned_threads.py`) deletes it, with its messages,
`ORPHAN_THREAD_RETENTION_DAYS` (30) after the erasure; an ownerless thread without that record is
purged by its creation time.

## Relationships to other contexts

Upstream of every context: each one takes its owner from `get_api_key` and its erasure fence
from `require_mutable_user` or the receipt. Erasure deletes messages by `sender_id`, which is why
GAP-03 in [003](../003-conversation/spec.md) once weakened erasure; since 2026-12-12 Core records
the authenticated caller as the sender, so a body cannot put another tenant's messages in an
erasure's reach.

## Locks (proved on MySQL)

`account_erasure.py` documents the order shared with credential issuance: **user row, erasure
receipt, then API credentials**. The wait for inference calls keeps it: `erase_user` locks the
account's unfinished attempts after the user row and the receipt, and the end of an attempt locks
the user row before the attempt row. A key's revocation keeps it too (`revoke_key`): `is_active` is
part of the index that serves the key's reference to its user, so MySQL locks the user's row for the
change in any case, and without the lock at the start it would come last.

`begin_erasure` and `ensure_user_api_key`, with which an application asks for a user's account and a
key of it, look for a row that may not exist yet, and then write it. At MySQL's default isolation
level such a search locks the gap where the row would go, for everyone else whose row goes there, so
both ask for READ COMMITTED first (`db/isolation.py`), and the second begins a transaction of its own
for it.

SQLite ignores `SELECT ... FOR UPDATE`, so until 2026-12-22 the order was reviewed rather than proved.
Since then `test_mysql_meetings.py` lets these requests meet on a MySQL server, two at a time and at
each step of both, with every change (T043 in [001 tasks](../001-platform-baseline/tasks.md)). Its
first run found that a revocation, two accounts asked for with a key and two erasures did not keep the
rule (GAP-78).

## The check of a key

`get_api_key` answers a missing or malformed key itself and hands the rest (the look-up, the bcrypt
hash of about 230 milliseconds, the erasure fence, the clocks) to a worker thread. A limiter of its own admits
one check for each processor, eight at most; a request that waits there holds no thread and no
database connection (INV-IAM-11, GAP-77).

A key pays for its hash once in a process. `_is_key_of` keeps, in the memory of the process, a fingerprint
of the key that matched (HMAC-SHA-256 under 32 random bytes that the process draws at its start) for the
stored hash that it matched, and compares the next request with it; a new hash in the row, or another
key, goes through the hash. 10,000 are kept, and the one that was not presented for longest goes first.
The row is read for every request, so whether the key is active, its expiry, the erasure fence and its
kind are decided as before (INV-IAM-12, GAP-83, GAP-276). The training application has a check of its own,
without this.
