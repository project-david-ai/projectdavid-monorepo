# Feature Specification: Identity and access

**Feature Branch**: `002-identity-access`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Identity and access bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

Identity and access owns users, their API keys and account erasure. It is upstream of every
other context: it authenticates each request, resolves the owner every other rule is decided
against, and holds the erasure quarantine that every admission path must honour. Its rules are
the invariants `INV-IAM-01` to `INV-IAM-18` and the process invariants `PI-02` and `PI-18` in
[contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_iam.py` (INV-IAM-10, the key of the OpenAI-compatible routes, in
`tests/invariants/test_openai_compat.py`; PI-18, erasure and the inference calls still running,
in `tests/invariants/test_inference_accounting.py` and `tests/invariants/test_openai_compat.py`;
requests that meet, on a MySQL server, in `tests/invariants/test_mysql_meetings.py`). Where the code
does not keep a rule, the rule still stands and the shortfall is a registered gap.

**Updated 2026-12-26**: the passages marked "from dev at e0e16e4" were reverse engineered from
`dev` at e0e16e4 (self-service and administrator routes, provisioning, the scope of erasure). The
same pass found behaviour that breaks a rule of this context, with a task for each in
[tasks.md](tasks.md), Phase 13. GAP-150 (INV-IAM-13), GAP-154 (INV-IAM-14) and GAP-159
(INV-IAM-16) are closed, and so are GAP-157 (INV-IAM-04) and GAP-158 (INV-IAM-15).

**Updated 2026-12-30**: an erasure waits until the two proxies of the coding agent have confirmed that they
dropped the account's access (scenario 7 of story 2, FR-021), and an account's own agents forget with it
([020](../020-agent-memory/spec.md)); against `dev` at 4607329a, Phase 15 of [tasks.md](tasks.md).

**Updated 2026-12-31**: an administrator can close the access of one account and open it again (scenarios 6
and 7 of story 5, FR-022, INV-IAM-18; GAP-263, Phase 16 of [tasks.md](tasks.md)).

**Updated 2027-01-01**: an administrator can end the protected key that a Portal holds for an account (scenario
8 of story 5, FR-003, INV-IAM-03; Phase 17 of [tasks.md](tasks.md)).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Only valid keys get in (Priority: P1)

A tenant creates API keys and uses them to call the platform. The plaintext secret is shown
once, only its salted hash is stored, and a request is admitted only with an active, unexpired,
fully verified key of an account that is not being erased. Service (protected) keys exist for
the platform's own use and stay outside self-service key management.

**Why this priority**: every other rule assumes that the authenticated owner is real.

**Independent Test**: `cd tests/invariants && python -m pytest test_iam.py -k "api_key or
authentication or protected_keys"`.

**Acceptance Scenarios**:

1. **Given** a newly created key, **When** its row is read, **Then** it holds a bcrypt hash and
   never the plaintext (INV-IAM-01).
2. **Given** a key that is inactive, expired, wrong after its prefix, or owned by an account
   with an erasure receipt, **When** it authenticates, **Then** it is refused; **Given** a valid
   key, **Then** exactly its owner is resolved (INV-IAM-02).
3. **Given** a protected service key, **When** its owner uses self-service key management,
   **Then** the key cannot be created, listed, revealed or revoked there (INV-IAM-03).
4. **Given** the OpenAI-compatible routes of [016](../016-coding-agent/spec.md) turned on,
   **When** a key is sent as `Authorization: Bearer`, **Then** those routes put it through the same
   key check and every other route ignores it; **When** a request sends two different keys, or
   a key that is unknown, expired, revoked or of an account being erased, **Then** it gets one
   fixed answer; **When** a read-only key asks for a completion, **Then** it is refused with 403
   (INV-IAM-10).
5. **Given** a key that is being checked, which takes a quarter of a second of a processor, **When**
   another request or a stream needs the process, **Then** it is served meanwhile, and a burst of
   checks takes neither the threads nor the database connections that the others need (INV-IAM-11).
6. **Given** a key that a process has found to match its hash, **When** it is presented again, **Then**
   no hash is computed for it, and it is refused at the very next request after its row was revoked,
   replaced or has expired; **Given** another key with the same first eight characters, **Then** it
   is checked against the hash and refused (INV-IAM-12).
7. (from dev at e0e16e4) **Given** a user's key that may write, **When** it calls
   `POST /v1/users/{own id}/apikeys`, **Then** a new key is made and its secret returned once,
   with an optional name (at most 100 characters), an optional lifetime in days (at least 1;
   without one it never expires, whether or not the calling key expires) and, with the query
   `read_only=true`, the right to read only. `GET` lists the user's ordinary keys (the active
   ones; all of them with `include_inactive=true`) or reads one by its prefix, and `DELETE`
   revokes one. An administrator may do the same for any user; any other user id answers 403.
8. (from dev at e0e16e4) **Given** a valid key, **When** `GET /v1/auth/validate-key` is called,
   **Then** it returns the id of the key's owner.

---

### User Story 2 - Erasure stops everything at once (Priority: P1)

An administrator starts erasure of an account. In one idempotent transaction the platform
writes a pending erasure receipt and revokes every key, protected keys included, without
deleting data. From then on the account authenticates nowhere and no run, execution or
accounting attempt starts for it, while other tenants are unaffected. The work admitted before the
quarantine is allowed to end and record its evidence, and the erasure deletes nothing until it has
(since 2026-12-18 this covers the model calls that run on after their caller has gone).

**Why this priority**: erasure is a legal obligation; work that slips past the fence recreates
the data being erased.

**Independent Test**: `cd tests/invariants && python -m pytest test_iam.py -k "erasure or
unknown_user"` and `python -m pytest test_inference_accounting.py test_openai_compat.py -k erasure`.

**Acceptance Scenarios**:

1. **Given** an account with ordinary and protected keys, **When** erasure begins twice,
   **Then** one pending receipt exists, every key is inactive, the user row still exists and
   every admission path refuses the account (PI-02).
2. **Given** a user with a pending or complete receipt, **When** any mutation is attempted,
   **Then** it is refused with 409; **Given** an unknown user, **Then** 404 (INV-IAM-04).
3. **Given** a receipt, **When** its key is inspected, **Then** it is a domain-separated,
   versioned SHA-256 of the user id and the user id is not stored (INV-IAM-05).
4. **Given** an account whose inference call was admitted before the quarantine and has not ended
   (its attempt reserved or streaming, in this process or another, or a managed call still running
   after its caller left), **When** the erasure is completed, **Then** it is refused (409), the
   receipt stays pending and nothing is deleted; **When** the call ends, **Then** its end and its
   usage are recorded although the erasure is pending, and a retry deletes the account with its
   records; **Given** a call that died with its process, **Then** an operator closes its attempt
   only with proof that it cannot run, never because of its age; another tenant's calls neither
   block the erasure nor go with it (PI-18, INV-IAM-04).
5. **Given** an account whose work has ended, **When** its erasure is completed, **Then** what
   it owns goes: its assistants, shared or not, the threads that no other account takes part in,
   wrote in or ran on, its scratchpads, its messages (by sender and by Run, the tool outputs of
   its Runs included), its Runs and their evidence, its credentials, keys and user row and its
   cached keys in Redis, and its audit rows lose their identifiers. A thread that another account
   takes part in, wrote in or ran on is kept for that account: without anything that only the
   erased account wrote, with no owner, so that nobody manages it (INV-CNV-01), and with the time
   of the erasure in its metadata, from which the thread purge counts its retention
   (`ORPHAN_THREAD_RETENTION_DAYS`, 30 by default) (INV-IAM-16).
6. **Given** a Run that another account made on an assistant or a thread of the account, also
   after the share was removed, **When** the erasure is completed, **Then** it completes; the Run
   keeps its record, without the tool declarations and resources that it had copied from an
   assistant that goes (INV-IAM-13).
7. **Given** a proxy that holds access of the account (a network credential, a cached answer, a
   GitHub token) and is restarting or does not answer, **When** the erasure is completed, **Then** it
   is refused (409), the receipt stays pending and nothing is deleted. Core repeats the request by
   itself, less and less often but at least every 15 minutes, and a retry after the proxy confirmed
   it completes the erasure (INV-COD-59 of [016](../016-coding-agent/spec.md); GAP-246 closed).

---

### User Story 3 - Profiles change only through the rightful people (Priority: P2)

A user signs in through an external identity provider and edits their own profile;
administrators manage other users. An external identity maps to one user, privilege and
verification flags never change through self-service, and an accepted change is kept.

**Why this priority**: privilege escalation through a profile edit would bypass every tenant
rule, but the routes are narrow.

**Independent Test**: `cd tests/invariants && python -m pytest test_iam.py -k
"external_identity or self_service or update"`.

**Acceptance Scenarios**:

1. **Given** a user linked to provider identity X, **When** a second user is linked to X,
   **Then** it is refused (INV-IAM-06).
2. **Given** a non-administrator, **When** they update another user, **Then** it is refused
   (403); **When** they try to change their own email address or its verification, **Then** it
   is refused (403) and nothing is stored, while repeating the stored values is not a change;
   **When** a body carries `is_admin`, **Then** it is refused (422), for an administrator too
   (INV-IAM-07).
3. **Given** a profile update that names only profile fields (full name, given name, family
   name, picture url, and for an administrator the email address and its verification),
   **When** it is accepted, **Then** it is persisted; **When** it names a field that is not a
   profile column, or a value longer than its column, **Then** it is refused (422), never
   dropped (INV-IAM-09; GAP-05 closed 2026-12-12).
4. **Given** an administrator who changes a user's email address, **When** another account
   holds the new address, **Then** the answer is 409; **Otherwise** the new address is
   unverified unless the same update sets its verification (INV-IAM-09).

---

### User Story 4 - Foreign ids reveal nothing (Priority: P2)

A tenant who guesses or learns another tenant's resource id gets exactly the answer they would
get for an id that does not exist.

**Why this priority**: an existence oracle confirms which ids are real and helps target the
other gaps; it exposes no content by itself.

**Independent Test**: `cd tests/invariants && python -m pytest test_iam.py -k "cross_tenant or inference_route"`; the proofs on the routes of
the other contexts are listed under GAP-10 in [contracts/invariants.md](contracts/invariants.md).

**Acceptance Scenarios**:

1. **Given** B's run, thread, message, assistant or file, **When** A, who cannot see it, reads,
   changes, deletes or uses it by id, **Then** A gets 404 with the same words as for a missing
   id (INV-IAM-08; GAP-10, closed 2026-12-12).
2. **Given** B's thread with participant P, or B's assistant shared with P, **When** P tries to
   change or delete it, **Then** P is told 403, because P can already see it, while a stranger
   is told what a missing id is told (INV-IAM-08).
3. **Given** a request without a valid key, **When** it names a run by id, **Then** the answer
   is 401 whether or not the run exists (INV-IAM-08).
4. **Given** an assistant that A does not own, **When** A tries to share it with a user id,
   **Then** A gets the assistant's answer first: only an owner learns whether that user exists
   (INV-IAM-08).

---

### User Story 5 - Administrators provision accounts and service credentials (Priority: P2)

(from dev at e0e16e4) An administrator creates users, provisions an account that an external
application signed in, makes and protects keys for it, reads the state of its protected
resources and erases it.

**Why this priority**: these routes hand out credentials for other people's accounts; only an
administrator's key reaches them.

**Independent Test**: `cd apps/core && python -m pytest tests/unit/test_admin_provisioning_service.py
tests/unit/test_protected_api_keys.py tests/unit/test_account_quarantine.py`; no invariant test
covers provisioning.

**Acceptance Scenarios**:

1. **Given** a key of a user who is not an administrator, **When** a route under `/v1/admin`,
   `POST /v1/users` or `DELETE /v1/users/{id}` is called, **Then** the answer is 403.
2. **Given** an administrator, **When** `POST /v1/users` creates a user, **Then** it answers 201;
   an email that another account holds answers 409 (a second account for one external identity
   is stopped by the unique constraint and answers 500 today).
3. **Given** an administrator, **When** `POST /v1/admin/users/provision` names a verified email,
   a full name, an external reference and a key name, **Then** one user holds that reference or
   email, verified; its ordinary keys of that name are revoked, one new one is returned and
   protected keys stay. A reference and an email that match two users answer 409, as do an
   account under erasure and a match on an administrator, and nothing is changed (INV-IAM-15).
4. **Given** an administrator, **When** `POST /v1/admin/users/{id}/keys` is called, **Then** an
   ordinary key is made for that user; `PUT .../keys/{prefix}/protection` turns an active key
   into a protected one (204; 404 when there is none), which self-service no longer sees; and
   `GET .../protected-resources?key_prefix=` reports the state of that key and of the user's
   Playground assistant, without any secret (409 for an account under erasure or an
   administrator's account, 404 for an unknown user).
5. **Given** an administrator, **When** `DELETE /v1/users/{own id}` is called, **Then** it is
   refused (403). For another id the answer is 204 once erasure completed, 409 while it is
   pending, 503 when a service it needs is unavailable and 404 when completion cannot be
   confirmed.
6. (since 2026-12-31) **Given** an account whose access has to stop, **When** an administrator calls
   `POST /v1/admin/users/{id}/access/close`, **Then** every key that its owner holds is refused from
   the next request on, its Runs that have not ended are cancelled, nothing that it owns changes, and
   the answer names the keys that this call turned off; **When** the administrator later sends that
   list to `.../access/open`, **Then** exactly those keys work again, and one that was revoked before or
   meanwhile, or that has expired, stays off (INV-IAM-18).
7. (since 2026-12-31) **Given** the account of an administrator, **Then** its access is not closed
   (409); **Given** an account under erasure or an unknown one, **Then** both routes refuse it, and
   `GET .../access` says which of the two it is (INV-IAM-18).
8. (since 2027-01-01) **Given** a Portal whose own keys may have been read, **When** it makes and protects a
   new key for an account and an administrator calls `DELETE /v1/admin/users/{id}/keys/{prefix}/protection`
   for the old one, **Then** the old key is refused from the next request on (204, also when it is said again),
   its owner still sees nothing of it, the account's other keys go on working, and the old one no longer
   counts in `other_protected_keys`; an ordinary key, another account's or an unknown one answers 404
   (INV-IAM-03).
9. (since 2027-01-01) **Given** a Portal whose database was restored from a backup, **When** an administrator calls
   `GET /v1/admin/users/{id}/keys/protection`, **Then** the prefixes of the account's protected keys that work are
   answered, also of those that the Portal made after the backup, and of no other key, so that each can be ended; anybody
   else is refused (403; INV-IAM-03).

### Edge Cases

- Erasure on a versioned bucket removes every version of the files the account still has,
  unless the operator keeps versions (`STORAGE_S3_HARD_DELETE_VERSIONS=false`; INV-IAM-17). A
  role that may not list or remove versions makes the erasure answer 503. Files deleted before
  the erasure keep their versions until the bucket removes them (GAP-223, open).
- Erasure while requests are in flight: quarantine admits no new request, and completion is
  refused (409) while already admitted requests are still counted, so the receipt stays pending
  and erasure can be retried.
- Erasure while a model call is in flight: a managed call runs on after its request ends (016
  research, D38), and any call can run in another process than the one that erases. Completion is
  refused (409) while an attempt of the account is reserved or streaming, and while a managed call
  of the account still runs in the erasing process (until its end is recorded and its request to
  settle has returned). The call's end is recorded while the erasure is pending, because the end
  of admitted work is not new work. A call whose process died leaves its attempt `streaming`: an
  operator closes it with `python -m src.api.entities_api.daemons.recover_inference_attempts`
  (a dry run unless `--confirmed-inactive`) after checking that it cannot run (PI-18, PI-04).
- Erasure and the coding agent's git (016 phase 2c): the quarantine closes the git sockets of the
  owner's coding sessions at once, which revokes their tokens, the erasure waits until the git proxy
  has confirmed it (INV-COD-59), and its later step deletes the owner's linked GitHub account and the repository bindings of their workspaces, before the
  threads they point at. A link holds the account's id and login, never a token, so nothing else of
  the owner's GitHub account is kept (016: INV-COD-22, INV-COD-23).
- Erasure and the coding agent's steering (016 T079): an owner under erasure sends a coding Run no
  message, as with every write of such an owner, and the erasure's later step removes the messages
  that still wait for the owner's Runs (the Redis keys `coding:steering:{owner}:*`) with the
  owner's other cached keys; a message that a Run took in is a message of its thread and goes with
  it (016: PI-20).
- Erasure and the coding agent's Runs that keep running when their stream closes (016 T080): such
  a Run's attempt runs in a task of its own that counts its owner as active, so the erasure is not
  finished while it runs, as with an open request of the owner; the erasure's later step removes
  the buffers of the owner's Runs' frames (the Redis keys `coding:frames:{owner}:*`) with the
  owner's other cached keys, and an owner under erasure starts and follows no such Run, as with
  every request of such an owner (016: PI-21).
- Erasure and the coding agent's network credentials (016 T047): the quarantine tells the egress
  proxy to forget every network credential that it holds for the owner's live sessions, and the
  erasure waits until it has confirmed that (INV-COD-59), an owner under erasure stores no new one (409, as with every write of such an
  owner), and the erasure's later step deletes the owner's credentials with the rest of their
  rows in the credentials table, so nothing of a secret that the owner chose outlives the
  account (016: INV-COD-29).
- Erasure and the egress proxy's cache (016 T083): the same `forget` that drops an owner's network
  credentials drops every answer that the proxy's cache kept for the owner, so nothing that the owner's sessions downloaded outlives the account in the proxy's memory; the
  cache is memory alone, so no later step of the erasure has anything of it to delete (016:
  INV-COD-31).
- Core serves a call's usage record only to a key of its owner, and the quarantine revokes every
  key, so a billing service that holds credit for an account settles or releases it before it asks
  for the erasure; an erasure started in Core alone leaves such holds to the service's own
  reconciliation.
- Erasure of an account that still has non-terminal runs or sandboxes: completion is refused (409)
  and the receipt stays pending; nothing is deleted half-way.
- Erasure of an account that trained (INV-TRN-07, in [010](../010-training/spec.md)): the quarantine
  cancels its queued jobs and asks the running ones to stop, and the erasure waits until no worker
  or preparation works for it. Its adapters, deployments, fine-tuned models, training jobs and
  datasets then go with it.
- Concurrency between erasure and key issuance: both lock the user row, then the receipt, then
  the keys, and so does a key's revocation. SQLite ignores row locks, so these requests, two accounts
  that an application asks for with a key and two erasures meet on a MySQL server, at each step of
  both. The first run found that the last three still failed there now and then (GAP-78).
- Many requests with a key at once: the checks take turns at a limit of their own, one for each
  processor, and only the checks wait (INV-IAM-11; GAP-77).
- A key that a process has checked: it remembers a fingerprint of what matched, for the stored hash
  that it matched, never that "the key was checked". So a new hash in the row is checked before it
  counts, and what matched before lets nothing else in. The fingerprint is made with a secret that
  the process draws at its start, so it says nothing of the key (INV-IAM-12; GAP-83, GAP-276).
- Keys share an 8-character lookup prefix; admission always verifies the full secret against the
  hash (mutant M-IAM-03 trusts the prefix and is killed).
- The protected-key listing guard is layered (query filter and post-check); M-IAM-07 removes
  both.
- Two administrators who move accounts to the same new address at once: the look-up and the
  unique constraint both answer 409; M-IAM-23 removes both layers.
- A client that sends its whole profile back, with the address and verification it already has,
  is not refused: only a change to either needs an administrator.
- The sign-in flows link an external identity to the account that holds its verified email, so
  an address that a user could claim for themselves before its owner signs in would hand that
  owner's identity to the claimant; that is why the address and its verification are an
  administrator's to change.
- Naming a user as a thread participant, or as the one to share an assistant with, is itself a
  lookup of that user, so the owner learns whether the id exists; user ids are random and only
  an owner can reach the lookup (INV-IAM-08). The answer of a thread create or read carries the
  caller's own profile and only the ids of the other participants, so naming a user's id tells
  nobody that user's email or name (INV-IAM-14).
- Some 403s stay because they say nothing about an id: another user's id on the users routes
  and on the API key routes (refused before the user is looked up), the administrator routes,
  the signature check of a signed link or a sandbox token, the key-type check on a caller's own
  registrations, and the inference route's thread and assistant checks against a run the caller
  owns.
- (from dev at e0e16e4) Requests in progress are counted in the process that serves them. The
  Core image runs one API process (`uvicorn` under supervisord, without workers), so the count
  sees every request; with more than one API process an erasure would not see the requests of
  another (reviewed, not tested).
- The engine records the Run on every tool message that it writes; a tool output from before
  that names the Action of its Run, by which an erasure finds it in another account's thread. A
  reply or a tool output that names neither, in a thread of another account, cannot be
  attributed and stays (INV-IAM-16).
- (from dev at e0e16e4) Provisioning matches an account by the external reference or by the
  email, and takes the caller's word that the email was verified.
- (from dev at e0e16e4) A key is made for 1 to 36500 days or for good: a longer lifetime
  answers 422 (task T028). `last_used_at` is the time of
  the last request a key was admitted for, written at most every five minutes by the admission of
  either application; a revoked key keeps it (task T029).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (secret storage): An API key secret MUST be stored only as a salted, slow hash and
  returned in plaintext only once, at creation. Invariant: INV-IAM-01.
- **FR-002** (authentication): Authentication MUST admit only an active, unexpired key whose full
  secret verifies and whose owner has no erasure receipt, and MUST resolve exactly that key's
  owner. Invariant: INV-IAM-02.
- **FR-003** (protected keys): Self-service key management MUST NOT create, list, reveal or
  revoke protected keys. Since 2027-01-01 an administrator, and nobody else, MUST be able to end one, for the
  Portal that replaces it: for good, and without a word to the account's owner. To find one that the Portal no
  longer knows, an administrator alone MUST be able to ask for the prefixes of those that work. Invariant: INV-IAM-03.
- **FR-004** (mutation fence): A user with an erasure receipt MUST admit no mutation (409), an
  unknown user MUST be not found (404), and every mutation path MUST take this fence in its own
  transaction; the end of work admitted before the quarantine (an ingestion worker's
  acknowledgement, an inference attempt's terminal observation or proven recovery) is not new work
  and MUST still be recorded. A write that names another user takes the fence for that user too.
  Invariant: INV-IAM-04.
- **FR-005** (receipt privacy): The erasure receipt MUST be keyed by a domain-separated,
  versioned SHA-256 of the user id and MUST NOT store the user id. Invariant: INV-IAM-05.
- **FR-006** (external identity): An external identity MUST map to at most one user.
  Invariant: INV-IAM-06.
- **FR-007** (profile authority): Only an administrator MUST change another user, and the email
  address, its verification and the privilege flag MUST NOT change through self-service (the
  privilege flag is not a profile field at all). Invariant: INV-IAM-07.
- **FR-008** (non-disclosure): A foreign id MUST answer exactly like a missing id (404, in the
  same words) on every read, change and use, except for a caller who can already see the
  resource (a thread participant, a user an assistant is shared with), who is told 403 when it
  is not theirs to change; a caller without a valid key MUST learn nothing about an id.
  Invariant: INV-IAM-08 (enforced since 2026-12-12; was violated: GAP-10).
- **FR-009** (profile durability): A permitted profile update MUST be persisted or rejected,
  never acknowledged and dropped. Invariant: INV-IAM-09 (enforced since 2026-12-12; was
  violated: GAP-05).
- **FR-010** (quarantine first): Erasure MUST start with one idempotent transaction that writes
  the pending receipt and revokes every key without deleting data, after which authentication,
  run admission, ledger admission and accounting all refuse the account. Invariant: PI-02.
- **FR-011** (bearer key): A key sent as `Authorization: Bearer` MUST be accepted only on the
  OpenAI-compatible routes and there MUST pass the one key check (hash, expiry, the erasure
  fence, the kind of key); a request that sends a key in both headers MUST send the same key, and
  every refused key MUST get one fixed answer. Invariant: INV-IAM-10 (since 2026-12-17, spec 016
  phase 1).
- **FR-013** (a check holds up nobody): Nothing in the check of a key that waits or computes MUST run
  on the event loop, and a burst of checks MUST NOT take the threads or the database connections of
  the other requests; no coroutine of Core MUST compute the hash of a key. Invariant: INV-IAM-11
  (since 2026-12-22; was violated: GAP-77).
- **FR-014** (a key that was checked): The hash of a key MUST be computed once in a process, and again
  after its stored hash was replaced. What the process keeps MUST say nothing of the key, MUST NOT leave the
  process and MUST have a bound; the row of any key MUST be read at every request, and decides. Until
  2027-01-01 this held for the service's own key alone, and every other one was checked against its hash at
  every request; the maintainer decided on 2027-01-02 that a process may remember all of them (001
  research D14). Invariant: INV-IAM-12 (since 2026-12-23; was violated: GAP-83, GAP-276).
- **FR-012** (erasure waits for calls): Erasure MUST delete nothing while an inference call
  admitted before the quarantine has not ended, in any process; a managed call that runs on after
  its caller left MUST keep its owner active until it has recorded its end and its request to
  settle has returned; only proof that a call cannot run, never its age, MUST close its attempt in
  its place. Invariant: PI-18 (since 2026-12-18; was violated: GAP-50).
- **FR-015** (key self-service, from dev at e0e16e4): A user MUST be able to create, list, read
  and revoke their own ordinary keys, and an administrator those of any user; a key is made with
  an optional name and an optional lifetime, and may be made read-only; no answer after the one
  that creates it MUST carry a secret or a hash. Covered by INV-IAM-01 to INV-IAM-03 where they
  apply; the routes have no invariant of their own.
- **FR-016** (administration, from dev at e0e16e4): Only an administrator MUST create a user,
  erase an account, make or protect a key of another user, read a user's protected resources or
  provision a user; an administrator MUST NOT erase their own account.
- **FR-017** (provisioning, from dev at e0e16e4): Provisioning MUST converge one verified
  external account to one user and one active ordinary key of the given name, revoke the earlier
  ordinary keys of that name and leave protected keys; it MUST refuse an account under erasure
  and MUST NOT return a credential of an administrator account or change that account. Invariant:
  INV-IAM-15.
- **FR-018** (what erasure keeps, from dev at e0e16e4): Erasure MUST delete what only the account
  holds, and a resource that it keeps for others MUST NOT hold content that only the account
  wrote, MUST NOT pass to anyone else's management and MUST NOT be deleted by housekeeping before
  a stated retention period from the erasure. Invariants: INV-IAM-16, INV-CNV-01, INV-AGT-01.
- **FR-019** (erasure can finish, from dev at e0e16e4): An erasure that has begun MUST be able to
  complete once the account's own work has ended: no record of another tenant may hold it open.
  Invariant: INV-IAM-13.
- **FR-020** (profiles are private, from dev at e0e16e4): A user's email and name MUST NOT be
  given to another tenant who holds nothing but the user's id. The participants of a thread see
  each other by id alone; whether a user must consent to being named is open (naming one puts
  nothing in that user's thread list: [003](../003-conversation/spec.md), INV-CNV-14). Invariant:
  INV-IAM-14.
- **FR-021** (access that lies outside the database, 2026-12-29): The transaction that puts an account
  under quarantine MUST also record that each proxy which holds access of the account has to drop it, and
  the request MUST be repeated until the proxy confirms it, also after a restart of Core. Erasure MUST
  delete nothing before that, and MUST delete those records with the account. Invariant: INV-COD-59 of
  [016](../016-coding-agent/spec.md) (GAP-246 and GAP-247 closed).
- **FR-022** (closing an account's access, 2026-12-31): An administrator, and nobody else, MUST be able to
  close the access of one account and to open it again without deleting or changing anything that it
  owns. Closing MUST turn off every key that the owner holds and cancel the Runs that have not ended. The
  protected key of a Portal MUST go on working: only the Portal holds it, which refuses the person itself
  and reads with it what the account still owes. Core keeps no record of the suspension: closing MUST
  answer which keys it turned off, and opening MUST turn on the named ones alone, of the keys that the
  owner holds, and none that was revoked or replaced or that expired meanwhile: revoking a key sets its
  expiry too, and so does an administrator who issues a new one of the same name. A signed link to a file is
  no key and lasts its 24 hours. The access of an administrator MUST NOT be closed, since the platform's
  services work with such keys. What the account stores goes on being kept, and charged where storage is. Invariant:
  INV-IAM-18 (GAP-263, closed 2026-12-31).

### Key Entities *(include if feature involves data)*

- **User** (aggregate root): external identity, profile, `is_admin`, `email_verified`.
- **ApiKey** (aggregate root): prefix, bcrypt hash, owner, active, protected and expiry flags.
- **AccountErasure** (aggregate root): the pseudonymous receipt, `pending` or `complete`.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 20 invariants of this context (18 aggregate, 2 process) are proved by at least one test
  (83 test functions, some of them on a MySQL server); checked by `test_registry.py`. INV-IAM-17 is proved as far
  as it is kept (GAP-223).
- **SC-002**: All 135 required identity mutants are killed; checked by
  `python mutation/run_kill_list.py --context identity`, and with `--mysql`
  for M-IAM-44, M-IAM-45, M-PI02-03, M-PI02-04 and M-PI18-08.
- **SC-003**: After remediation, the 6 gaps of this context (GAP-05, GAP-10, GAP-50, GAP-77, GAP-78
  and GAP-83, all medium) are closed. GAP-05 and GAP-10 were detected by their strict expected failures
  turning into unexpected passes and closed on 2026-12-12; GAP-50 was raised in a review and
  registered and closed together on 2026-12-18, and GAP-77, raised in another, and GAP-78, which the
  first run on a MySQL server showed, on 2026-12-22. GAP-83, which the coding agent's own time for
  each call showed (its other part is that of [016](../016-coding-agent/spec.md)), followed on
  2026-12-23. The pass of 2026-12-26 raised GAP-150, GAP-154 and GAP-159, registered and closed
  the same day, as were GAP-157 and GAP-158; GAP-223 (old
  versions of files that were deleted before an erasure) stays open.
  GAP-246 and GAP-247 (what an erasure does about the proxies) are gaps of 016, closed on 2026-12-29 and
  2026-12-30. GAP-263 (no way to stop the access of one account and give it back) was registered and closed
  on 2026-12-31.
- **SC-004**: Zero admission paths accept an account under erasure (PI-02 together with PI-01,
  PI-03 and INV-LED-08 in the contexts that own them).
- **SC-005**: Every erasure that began can be completed by retrying it once the account's own
  work has ended and the proxies that held its access have answered.
- **SC-006**: After a completed erasure, no tenant can read content that only the erased account
  wrote, but for the unattributable records of the edge case above.

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. The baseline did not edit it
  (AGENTS.md forbade edits under `apps/` and `packages/` until the cutover); since Core and the
  services package release from this monorepo, the maintainer has had the gaps closed here
  (GAP-05 and GAP-10 on 2026-12-12).
- Answering 404 for foreign ids is the intended contract: the services package's
  `FileService._assert_owner` docstring promised non-disclosure and training jobs already
  answered 404 (research decision D5 in [001 research](../001-platform-baseline/research.md)). A
  caller who can already see the resource (a thread participant, a user an assistant is shared
  with) is told 403 when it is not theirs to change, because a 404 would deny what they see.
- Sign-in through external identity providers happens before the API and is out of scope; this
  spec starts at the user row and the API key.
- Erasure completion (deleting resources after quarantine) is specified only as far as the
  invariants reach: the quarantine, the receipt, the fence and, since 2026-12-18, the wait for the
  inference calls admitted before the quarantine (PI-18). The rest of its reconciliation is
  reviewed, not tested, except where another context's invariant proves its part (the vector
  inventory, the sandboxes' workspaces).
- The workspaces that the code interpreter keeps for an account are part of what the erasure
  drain removes, and the drain refuses to finish while one is left (INV-SBX-07, GAP-25); that
  rule is specified in [013](../013-execution-sandbox/spec.md).
- An Agent Mode Run ([014](../014-agent-harness/spec.md)) stays inside this context's rules: the
  progress route answers a Run that the caller does not own like a missing one (INV-HRN-07), and
  an attempt is admitted through the ledger's erasure fence, so a quarantined account's Agent Mode
  Run gets no session and no model call (INV-LED-08, INV-HRN-08).
- The execution boundaries of [015](../015-execution-authority/spec.md) stand on this context's
  controls. The routes that do not authenticate are a closed list with a reason each (INV-AUT-08),
  and the walk of the whole route table, in which a second tenant names a first tenant's id and
  gets the answer for an id that does not exist on every route that names a resource, is one more
  proof of INV-IAM-08. An API key made without further ado acts with all the rights of its owner;
  a key made with `read_only=true` carries the prefix `ro_` that the key service issues, may use
  GET, HEAD and OPTIONS and is refused with a 403 for every other method wherever a key is
  resolved: the key dependency, the handlers that authenticate for themselves (which have no
  method to offer and so refuse it) and the training application, which also applies the erasure
  fence that it used to skip (INV-AUT-11, INV-AUT-21, GAP-44). The kind of a key is its stored
  prefix, covered by the key's hash, so no column was added; finer scopes are the maintainer's
  decision (015 research, M1).
- The OpenAI-compatible routes of [016](../016-coding-agent/spec.md) (phase 1, off unless the
  operator sets `OPENAI_COMPAT_ENABLED=true`) take the key the way OpenAI clients send it, as
  `Authorization: Bearer`, besides `X-API-Key`. They resolve it with the same dependency as every
  other route, so the hash, the expiry, the erasure fence and the kind of key apply unchanged, and
  they answer every refusal in OpenAI's error shape with one fixed text. No other route reads the
  bearer (INV-IAM-10).
- (from dev at e0e16e4) Administrators are trusted: an administrator's key manages every user's
  keys and starts erasures, and the application that provisions accounts passes only addresses
  it has verified. A key that may write can make further keys for its owner, also ones that never
  expire; if a key's expiry is meant to contain a leaked key, that is a decision still to be made.
