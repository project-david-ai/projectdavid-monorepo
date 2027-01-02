# Feature Specification: Knowledge (files, vector stores, ingestion)

**Feature Branch**: `008-knowledge`

**Created**: 2026-12-10

**Updated**: 2026-12-26 (reverse-engineered from `dev` at e0e16e4)

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Knowledge bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code. The update of 2026-12-26 covers what was
built after that without a change here: the purge of soft-deleted files and stores, the text search
and embedding path, the shadow vector inventory, metered vector storage, the billing of
`file_search` and the file storage backends.

Knowledge owns the files tenants upload, the signed links that download them, the vector stores
that index them and the ingestion pipeline between the two. It takes the owner and the erasure
fence from Identity and access ([002](../002-identity-access/spec.md)), supplies attachments to
Conversation ([003](../003-conversation/spec.md)) and retrieval to Run execution
([005](../005-run-execution/spec.md)). Its rules are the invariants `INV-KNW-01` to
`INV-KNW-22` and the process invariants `PI-08` and `PI-10` in
[contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_knowledge.py` and, for the raw uploads, the inventory and storage billing,
in the `test_mysql_vector_*.py` modules. Where the code does not keep a rule, the rule still stands
and the shortfall is a registered gap. The requirements FR-008 to FR-019 and the gaps GAP-180 to
GAP-189 named below date from 2026-12-26; those gaps are now closed and in the catalogue (Phase 6 of
[tasks.md](tasks.md)).

The storage backends themselves (local, S3, Samba) are specified in
[018](../018-durable-object-storage/spec.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - My files are mine until I delete them (Priority: P1)

A tenant uploads files. Only the tenant reads their metadata and content; only the tenant
soft-deletes them; and once a file is soft-deleted it is unreadable on every path: by id, as
base64 and through links minted earlier. A soft-deleted file is destroyed after a grace period,
and the owner can also destroy it at once.

**Why this priority**: files hold the tenants' documents; a deleted file that stays readable
breaks the promise the delete button makes (GAP-06, high, is closed).

**Independent Test**: `cd tests/invariants && python -m pytest test_knowledge.py -k "file_metadata
or soft_delet"`.

**Acceptance Scenarios**:

1. **Given** A's file, **When** B reads its metadata or content, **Then** B is refused
   (INV-KNW-01).
2. **Given** A's file, **When** B soft-deletes it, **Then** nothing happens; **When** A does,
   **Then** it is deleted once and no new download link can be minted (404) (INV-KNW-02).
3. **Given** a soft-deleted file, **When** anyone reads it by id, as base64, as a stream, as
   a new link or through a link minted before the deletion, **Then** it answers 404, to its
   owner and to a stranger alike; only hard deletion still reaches the row, so that its bytes
   can be purged (INV-KNW-02; GAP-06 closed).
4. **Given** a file that was soft-deleted more than 48 hours ago, **When** the purge runs,
   **Then** every stored copy is removed from where it was written, its absence is confirmed, and
   only then does the row go (FR-008, INV-KNW-07; GAP-182, closed 2026-12-26).
5. **Given** an upload whose name the storage cannot hold (`: * ? < > "` or too long), **Then** it
   is refused with a 4xx; **Given** a name outside Latin-1, **When** it is downloaded under its
   real name, **Then** it streams (FR-009, INV-KNW-10; GAP-189, closed 2026-12-27).

---

### User Story 2 - Download links cannot be forged, altered or kept forever (Priority: P1)

The owner of a live file mints a signed download link. The link carries the file, an expiry and
a filename flag under an HMAC signature; changing any part breaks it, it expires within a bounded
lifetime, and no signer works without its configured secret.

**Why this priority**: a link is a bearer credential to a file; an unbounded or forgeable link
is a permanent leak.

**Independent Test**: `cd tests/invariants && python -m pytest test_knowledge.py -k "signed_link
or signing or link_signer"`.

**Acceptance Scenarios**:

1. **Given** A's live file, **When** B mints a link for it, **Then** B gets the answer for a
   missing file (404, INV-IAM-08); **When** A's link is altered (file, expiry, filename flag or signature), **Then** the download is
   refused (403); **When** it has expired, **Then** the download is refused (400) (PI-10).
2. **Given** no configured `SIGNED_URL_SECRET`, **When** a link is minted, **Then** minting
   fails closed (PI-10).
3. **Given** a link request for a lifetime outside 1 to 86,400 seconds (a day), **When** it is
   minted, **Then** it is refused (422), by Core and by the services signer (PI-10; GAP-07
   closed).
4. **Given** the services package's signer, **When** its secret or the download origin is
   missing, **Then** it fails closed (500) with no fallback key; **When** both are configured,
   **Then** it signs in Core's format, so that Core verifies its links and streams the file
   (PI-10; GAP-14 closed).
5. **Given** an uploaded HTML or SVG file, **When** its link is opened in a browser, **Then** the
   browser saves it and does not run it on Core's origin (FR-010, INV-KNW-08; GAP-183, closed
   2026-12-26).
6. **Given** any download, **Then** its signature reaches no log and no trace (FR-011, INV-KNW-09;
   GAP-184, closed 2026-12-26).
7. **Given** a link that the owner minted to save the file (`as_attachment=true`), **When** it is
   opened, **Then** the browser saves it whatever its type; **and When** that choice is taken off
   the link, turned round, or added to a link minted without it, **Then** the download is refused
   (403) (FR-021, INV-KNW-08).

---

### User Story 3 - Search sees only what the owner may see (Priority: P1)

A tenant creates vector stores, adds files and searches them. A store is usable only by its
owner while it is active, only live, owned, size-bounded files enter it, and search returns only
published generations of live, owned sources; a caller's filter can narrow that set but never
widen it.

**Why this priority**: retrieval feeds documents straight into model context; a leak here
exposes another tenant's documents to a model and its user.

**Independent Test**: `cd tests/invariants && python -m pytest test_knowledge.py -k "vector_store
or search or managed_store"`.

**Acceptance Scenarios**:

1. **Given** A's active store, **When** B uses it, **Then** it is refused; **Given** a deleted
   store, **Then** even A is refused; **Given** an account under erasure, **Then** use answers
   409 (INV-KNW-03).
2. **Given** an unpublished generation, a soft-deleted source or another owner's source, **When**
   a search runs, even with a caller filter, **Then** none of them is returned (INV-KNW-04).
3. **Given** a soft-deleted, foreign, empty or over-size (above 100 MiB) file, **When** it is
   added to a managed store, **Then** it is refused; adding the same live file twice admits it
   once and counts it once (INV-KNW-05).
4. **Given** an administrator who is not the owner, **When** they read, search, change or delete
   A's store, **Then** they get the answer for a missing store (FR-015, INV-KNW-03; GAP-185, closed
   2026-12-26).
5. **Given** a store id or a raw-file record id that another tenant already uses, **When** A
   chooses it, **Then** the answer does not tell A that it is in use (FR-014, INV-KNW-15; GAP-188,
   closed 2026-12-27).

---

### User Story 4 - Ingestion finishes or fails cleanly (Priority: P2)

Workers claim ingestion work under a generation and a lease. A stale worker cannot write, a
generation is published only with a verified chunk count, and failures retry with bounded
backoff before failing with a fixed public message.

**Why this priority**: a stale writer or an unverified publish makes search return half-indexed
or outdated documents.

**Independent Test**: `cd tests/invariants && python -m pytest test_knowledge.py -k ingestion`.

**Acceptance Scenarios**:

1. **Given** a leased claim, **When** a second worker claims, **Then** it gets nothing; **Given**
   a claim whose lease expired and was re-claimed under a new generation, **When** the stale
   worker publishes, **Then** it is refused; **Given** a chunk count that does not verify,
   **Then** the generation is not published (PI-08).
2. **Given** a retryable failure, **When** attempts remain, **Then** the work is re-queued after
   a backoff of 30 seconds doubling to at most 300; **When** the third attempt fails, **Then**
   the file is `failed` with the public message `"Document ingestion failed."` (PI-08).
3. **Given** a source read that fails, or an account erasure or a detach requested while the
   source is read, **When** the worker gives up, **Then** nothing it leaves behind blocks the
   owner's erasure for good (FR-012, INV-KNW-06; GAP-180, closed 2026-12-26).
4. **Given** a document whose parsing does not end, or one owner's long queue, **Then** other
   owners' documents are still processed (FR-017, INV-KNW-12).

---

### User Story 5 - A search is paid for once, or not at all (Priority: P2)

Where platform-tool billing is on (it is off by default), a `file_search` call is admitted by the
billing service before anything is searched, Core records one attempt for it, and the attempt ends
either billable (settled) or not billable (released).

**Why this priority**: an admission holds the tenant's money; a hold that nothing ever ends takes
it from them, and a search that was delivered and never settled is not paid for.

**Independent Test**: `cd apps/core && python -m pytest tests/unit/test_platform_tool_billing.py`.

**Acceptance Scenarios**:

1. **Given** billing is on and the owner has no credit, **When** the tool is called, **Then**
   nothing is searched and the model reads a fixed message; **Given** any other admission failure,
   **Then** nothing is searched (fail closed) (FR-016).
2. **Given** at least one store answered, even with no hit, **Then** the attempt is billable and
   settled; **Given** every store failed, **Then** it is not billable and released (FR-016).
3. **Given** the call is cancelled, its stream is closed, the process dies or the billing service
   does not answer, **Then** the attempt still ends settled or released (FR-016; INV-TOL-08 and
   INV-TOL-09 of [009](../009-tool-integration/spec.md); GAP-181, closed 2026-12-26).

---

### User Story 6 - Metered vector storage is counted exactly and fails closed (Priority: P3)

Where an operator turns the shadow inventory on, every logical byte that becomes visible,
invisible or unavailable is recorded as an event. Where an operator enrols an owner into storage
billing (off until the operator turns it on), that owner's vector reads and writes need
funded metering, and account erasure settles the storage account first.

**Why this priority**: it is money and it is off by default.

**Independent Test**: `cd tests/invariants && python -m pytest test_mysql_vector_publication.py
test_mysql_vector_lifecycle.py test_mysql_vector_reconciliation.py test_mysql_vector_billing.py`,
with `INVARIANTS_MYSQL_URL` set.

**Acceptance Scenarios**:

1. **Given** the inventory is on, **When** points or an association are published, detached,
   suspended or expire, **Then** an event with the byte change is written in the same transaction
   (FR-018).
2. **Given** an enrolled owner without funded metering, **When** they search or write, **Then** it
   is refused and nothing is published (FR-019).
3. **Given** an enrolled owner who asks to be erased, **Then** a billing cut-off is taken at the
   quarantine and deletion waits until the storage account is terminated and the inventory is
   empty (FR-019).
4. **Given** a metered raw upload that is retried with the same `Idempotency-Key`, **Then** it is
   not published twice; the same key with other content is refused (409) (FR-013).

### Edge Cases

- Erasure needs ingestion to drain before it deletes anything (`require_ingestion_drain` in
  [002](../002-identity-access/data-model.md)). The drain evidence is a row per running document
  or query (`ingestion_activities`); it has no expiry, and it is removed by its own process or,
  once that process is gone (its database lock is free), by the document worker (INV-KNW-06).
- An assistant may reference another tenant's vector store id; retrieval is authorised against
  the run owner here (INV-KNW-03, INV-KNW-04), so nothing leaks, but the reference is accepted
  silently (an observation, not a gap).
- Both copies of `SambaClient` (the services package's and Core's own
  `utilities/samba_client.py`) once carried a signer that could never run, because a storage
  client has no database; both are deleted (GAP-14, closed). `FileService.get_file_as_signed_url`
  has no caller in Core: the only module that called it, the unmounted `routers/samba_router.py`
  that omitted the required `user_id`, was removed on 2026-12-26 (001: T044). Core and the
  services file service each hold one live signer, because Core must not import a new symbol from
  a package that releases separately; the regression test keeps their formats in step.
- Several guards are layered (query filter and post-check); the kill list removes both layers
  where one alone is invisible.
- Storage failures must reach the client as fixed messages (INV-ARC-03 in
  [001](../001-platform-baseline/spec.md)): GAP-16 is closed for the services file service,
  and GAP-18, the same pattern in Core's own routers, services and engine, was closed on
  2026-12-12 (the Samba clients of Core and of the services package list the class of a failed
  connection attempt and no longer its text).
- A soft delete of a file or vector store cannot be undone: no route restores one, it is destroyed
  after 48 hours, and what the platform publishes about it says so (INV-KNW-14).
- An enrolled owner whose renewal the billing service refused gets 402 from a search and from a
  write, and a queued document of theirs waits: it is neither parsed nor embedded and no attempt is
  counted, and it is taken up after funds are added (INV-KNW-16). Between a cut-off and its renewal,
  and while the billing service cannot be reached, the answer is 503. A document whose funding
  lapses while it is ingested fails that attempt.
- `Idempotency-Key` on a raw upload is honoured only while the shadow inventory is on, as the
  route's description says (it is for metered requests); otherwise it is read and ignored, so a
  retry inserts the points again.
- A hard delete of a file marks its associations deleted and removes the source; the chunk text
  in the vector database goes when the ingestion worker reclaims it.
- Records of tool invocations, raw upload receipts, inventory events and storage billing are kept
  after account erasure with the owner's id; they hold ids, sizes and digests, not content. They
  are the evidence of billed work (Constitution II), not of what an agent did, so the year of
  INV-LED-09 ([006](../006-execution-ledger/spec.md)) does not end them: the platform sets no period for
  them and does not replace the id, so they stay as long as the operator keeps them.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (file access): File metadata and content MUST be readable only by the owner.
  Invariant: INV-KNW-01.
- **FR-002** (soft deletion): Only the owner MUST soft-delete a file, and a soft-deleted file
  MUST be unreadable on every path and get no new download links. Invariant: INV-KNW-02
  (GAP-06 closed).
- **FR-003** (store use): A vector store MUST be usable only by its owner while it is active.
  Invariant: INV-KNW-03.
- **FR-004** (search visibility): Search MUST see only published generations of live, owned
  sources, and a caller filter MUST only narrow that set. Invariant: INV-KNW-04.
- **FR-005** (store admission): Only live, owned, size-bounded sources MUST enter a managed
  store, and admission MUST be idempotent. Invariant: INV-KNW-05.
- **FR-006** (ingestion fencing): Ingestion claims MUST be fenced by generation and lease, a
  generation MUST be published only with a verified chunk count, and failures MUST retry with
  bounded backoff, then fail with a fixed public message. Invariant: PI-08.
- **FR-007** (signed links): A download link MUST be minted only by the owner of a live file,
  signed with a configured secret in Core's format, unalterable, bounded in lifetime (1 to
  86,400 seconds), and every signer MUST fail closed without its secret. Invariant: PI-10
  (GAP-07 and GAP-14 closed).
- **FR-008** (deletion and purge): A hard delete by the owner, and the purge of a soft-deleted
  file or vector store 48 hours after its soft deletion (`SOFT_DELETE_GRACE_HOURS`), MUST remove
  every stored copy from the place it was written to and confirm its absence before the rows go.
  A deletion that cannot be confirmed MUST keep the rows, and no stored copy may be left without
  a row that leads to it. Invariant: INV-KNW-07 (since 2026-12-26, when GAP-182 was closed). The
  bytes of an upload that stopped before its commit MUST be removable (INV-KNW-17): the upload's
  key carries the day of its write, and the purge program counts the objects of that form and of an
  earlier day that no row names, and removes them where the operator sets
  `PURGE_ORPHANED_UPLOADS=true`. Removal is off by default: it can't be undone, and a bucket that
  two databases write to, or a database restored from an older copy, would lose files.
- **FR-009** (names and types): An upload MUST be accepted only for a supported file extension
  (400 otherwise, and 400 for a content type that contradicts it), stored under a server-made id,
  and refused with a 4xx where its name cannot be stored; a download under the real name MUST work
  for every accepted name. INV-KNW-10; GAP-189, closed 2026-12-27.
- **FR-010** (no active content): A download MUST NOT make a browser run what a tenant or a model
  put in a file on the platform's origin. Only PNG, JPEG, GIF, WebP, PDF and plain text are sent
  inline; every other file is an attachment; an inline answer other than a PDF carries
  `Content-Security-Policy: default-src 'none'; sandbox`. Invariant: INV-KNW-08 (since 2026-12-26,
  when GAP-183 was closed).
- **FR-011** (link secrecy): The signature of a download link MUST NOT be written to logs or
  traces (constitution V). The download route gets no span and the shipped `nginx.conf` files turn
  their access log off for it. Invariant: INV-KNW-09 (since 2026-12-26, when GAP-184 was closed).
- **FR-012** (erasure can finish): Erasure MUST wait for ingestion and query work that could still
  write, and MUST be able to finish after any failure: a failed or interrupted source read, the
  owner's own detach, delete or erasure request while work runs, or a worker that died MUST NOT
  block it for good (constitution II). Invariant: INV-KNW-06 (since 2026-12-26, when GAP-180 was
  closed).
- **FR-013** (two kinds of store): A store with a pinned embedding model MUST take only uploaded
  sources, which the platform chunks and embeds; a store without one takes vectors and file
  records from its owner. A raw upload whose file record cannot be saved MUST be undone (a
  metered one MUST leave no visible point), and a metered raw upload MUST be idempotent under its
  `Idempotency-Key`. Invariant: INV-KNW-21.
- **FR-014** (chosen ids): An id that a client chooses (a store's `shared_id`, a raw file
  record's id) MUST NOT tell the caller whether another tenant uses it (constitution I). The id of a
  new store and of a raw file's record is the server's, made of the owner (or the store) and the name
  that the caller sent; the same owner who sends it again is answered 409 (INV-KNW-15; GAP-188,
  closed 2026-12-27).
- **FR-015** (administrators): FR-003 MUST hold for administrators too. An administrator MAY
  create a store for a user and list a user's stores; reading, searching, changing and deleting
  another user's store MUST answer as for a missing one. Invariant: INV-KNW-03 (since 2026-12-26,
  when GAP-185 was closed).
- **FR-016** (billing of file search): With platform-tool billing on
  (`PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED=true`, default off), a `file_search` call MUST be
  admitted before anything is searched, MUST record one attempt, MUST be billable when any store
  answered and not billable when every store failed or the call was cancelled, and every admitted
  attempt MUST end settled or released. Invariants: INV-TOL-08 and INV-TOL-09 (since 2026-12-26,
  when GAP-181 was closed). A process that dies leaves its attempt to
  `daemons/reconcile_tool_invocations.py`, which closes it only when its Run or Action has ended or is
  gone, never by its age.
- **FR-017** (bounds): What one tenant can make the platform store or do MUST be bounded per
  owner and per request (stores, files and bytes, the size of an upload and of a download held in
  memory, the stores one call searches) by limits that an operator can set and that have safe
  defaults, and the cost of one search or one upload MUST NOT grow with everything already stored;
  a search still reads one row for each processed file of the store, which the file limit bounds.
  INV-KNW-11 to INV-KNW-13 (GAP-186, closed 2026-12-27) and INV-KNW-22 (GAP-187, closed
  2026-12-27).
- **FR-018** (shadow inventory): With `VECTOR_INVENTORY_SHADOW=1`, each publication, detach,
  suspension, resumption and expiry of vector content MUST be recorded as an append-only event
  with its byte change, in the transaction that changes the state. Invariant: INV-KNW-19.
- **FR-019** (enrolled storage): For an owner enrolled into storage billing, a vector read or a
  write that adds content MUST fail closed unless metering is funded, growth MUST be authorised
  by the billing service before it becomes visible, and account erasure MUST take a billing
  cut-off at quarantine and delete only after the storage account is terminated and the
  inventory is empty. Invariant: INV-KNW-20.
- **FR-020** (local files): With `STORAGE_BACKEND=local`, the files that Core stores MUST be
  readable by the ingestion worker of the shipped stack, which does not run as root, and by no
  other user (INV-KNW-18; GAP-239, found by a run of the whole stack on 2026-12-27).
- **FR-021** (save on request): The owner MUST be able to mint a link that saves the file whatever
  its type (`as_attachment=true` on the signed-URL route, `get_signed_url(as_attachment=True)` in
  the SDK). The signature covers the choice, a link minted without it is what it was before, and a
  download MUST refuse (422) a value other than `true` or `false` given once. Invariant:
  INV-KNW-08.
- **FR-022** (searches at the same moment): The encoder works on one question at a time. A question
  that comes meanwhile MUST wait for its turn, for less time than its caller waits for the answer,
  and MUST be refused only when it got none by then, or when as many are there already as the service
  takes at once (16 connections). While it waits it MUST NOT hold up an erasure of its owner.
  Invariant: INV-KNW-23 (GAP-273, closed 2027-01-01).

FR-009, FR-010, FR-012 to FR-019 were written from what the code does or plainly sets out to do;
where the code falls short, the requirement names the gap.

### Key Entities *(include if feature involves data)*

- **File** (aggregate root): owner, purpose, size, MIME type, storage locations, soft deletion,
  expiry.
- **Signed download link** (value object): file id, expiry, filename flag, whether it saves the
  file, HMAC signature.
- **VectorStore** (aggregate root): owner, status, embedding identity, and its
  **VectorStoreFile** associations with ingestion generation, lease, attempts and chunk count.
- **Ingestion activity**: the durable record that a document or query is being processed for an
  owner; erasure waits for it.
- **Tool invocation attempt**: the billing evidence of one `file_search` call.
- **Vector inventory event** and **storage billing owner**: the metered record of an owner's
  vector content.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 25 invariants of this context (23 aggregate, 2 process) are proved by at least one test
  (103 test functions); checked by `test_registry.py`. The file also holds a function that proves
  INV-ARC-03 for the file service's error messages, GAP-16 of
  [001](../001-platform-baseline/spec.md).
- **SC-002**: All 110 required knowledge mutants are killed; checked by
  `python mutation/run_kill_list.py --context knowledge`, and with `--mysql`
  for the 27 that need MySQL (M-KNW04-01, M-KNW06-05, M-KNW06-06 and M-KNW19-01 to M-KNW22-06).
- **SC-003**: The 3 gaps of this context registered before 2026-12-26 (GAP-06 high, GAP-07 and
  GAP-14 medium) are closed: each strict expected failure became a regression test, and a required
  mutant reopens each one.
- **SC-004**: Each of GAP-180 to GAP-189 has a test that fails on e0e16e4 and passes, and the
  inventory and storage billing requirements (FR-018, FR-019) are proved by tests that run in CI
  (met 2026-12-27). GAP-239, which a run of the whole stack found the same day, is closed the same way,
  and so is GAP-273 (2027-01-01).

## Assumptions

- The code on `dev` at 25af2f7 was the behaviour specified; GAP-06, GAP-07 and GAP-14 were
  remediated in this monorepo after the cutover (2026-12-12). FR-008 to FR-019 describe `dev`
  at e0e16e4.
- Samba storage and the Qdrant vector database are infrastructure; the suite replaces them with
  in-process stand-ins, so server-side filters inside Qdrant are reviewed, not tested.
- Files that the code interpreter produces reach their owner through this context's file service:
  the sandbox uploads only the regular files of an execution's workspace, as the owner of the run
  (PI-14, [013](../013-execution-sandbox/spec.md)); this spec's rules for a stored file apply to
  them from then on.
- The lifetime bound is 86,400 seconds (a day), not the 3,600 the gap report suggested, so that
  no plausible client breaks. It is one constant, `MAX_SIGNED_URL_LIFETIME_SECONDS`, in Core's
  files router and another in the services file service; a tighter bound changes both, and
  `test_a_signed_link_has_a_bounded_lifetime` pins 86,400 for both signers until it is updated.
- The vector stores that file search reads are the ones in the Assistant's configuration; the model
  supplies the query text and its options (`top_k`, filters), never a store, and the owner is checked at search time (INV-KNW-03,
  INV-KNW-04). In [015](../015-execution-authority/spec.md), an Assistant update that names a
  vector store reaches only a store that the caller owns, and the Assistant service is the only
  code that writes the link (two unguarded methods of the vector store service that did so by id
  alone were removed) (INV-AUT-06, GAP-34, GAP-43), and file search no longer puts the text of a
  failing store's exception into its output (GAP-36, INV-ARC-03).
- Storage billing is off until an operator turns it on, and nothing enrols automatically: only an
  operator command does. The billing service that answers Core's bridges lives outside this
  repository, and the price is its own.
