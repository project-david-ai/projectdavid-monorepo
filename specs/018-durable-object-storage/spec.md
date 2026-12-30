# Feature Specification: Durable object storage

**Feature Branch**: `018-durable-object-storage`

**Created**: 2026-12-22

**Updated**: 2026-12-30: written in the form of the other contexts, from the code on `dev` at 4607329.
What was in one page is now in [plan.md](plan.md) (which code reads and writes a stored file),
[contracts/storage-backend.md](contracts/storage-backend.md) (the backends' contract and the
settings) and [quickstart.md](quickstart.md) (moving files to another backend). The runbook was
corrected on the way: its copy step copied nothing, and its verification came after the step that
leaves nothing to verify.

**Status**: Phase 1, the bytes of single files, is built and in use. Phase 2, the directories that
training writes, is not built (US5).

**Input**: "Make where uploaded files are kept a choice of the deployment: S3 for a hosted one, the
local disk for a self-hosted or sovereign one, with nothing to do for the files that are already on
the share."

This is a facility that other contexts use, not a context of the catalogue: it has no aggregate and
no invariant of its own. What must hold for the bytes of a file is catalogued where the file is
owned: [008 Knowledge](../008-knowledge/spec.md) (INV-KNW-01, -02, -07, -10, -13, -17, -18 and
PI-10), [002 Identity](../002-identity-access/spec.md) (INV-IAM-08, INV-IAM-17) and
[019 Workload identity](../019-workload-identity/spec.md) (INV-WLD-02, -04, -05). The requirements
below name those rules, and the tests of the storage package for the rest.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The operator chooses where files are kept, and a wrong choice stops the start (Priority: P1)

One setting, `STORAGE_BACKEND`, says where new files go: a directory (`local`), an object store
(`s3`) or, for a deployment that has one, the share that came before (`samba`). A choice that is
unknown or incomplete is an error at the start, never another place.

**Why this priority**: a fallback would write a tenant's files where nobody looks for them, and the
fault would show only when they are missing.

**Independent Test**: `cd packages/services && python -m pytest tests/test_storage_backends.py -k
config`; `cd packages/platform && python -m pytest tests/test_runtime_storage.py`.

**Acceptance Scenarios**:

1. **Given** no storage setting, **When** the configuration is loaded, **Then** the backend is
   `local` and nothing of AWS is needed or imported.
2. **Given** `STORAGE_BACKEND=s3` without a bucket or a region, or an unknown name, **When** the API
   starts, **Then** it stops with the name of the setting that is wrong.
3. **Given** an S3-compatible endpoint over plain HTTP, **When** the configuration is loaded,
   **Then** it is refused unless the operator has allowed it for a local test.
4. **Given** the shipped Compose file, **When** `STORAGE_BACKEND` is not set, or the API and the
   ingestion worker would disagree on a storage setting, or the worker would not see the API's
   directory, **Then** the launcher refuses to start and prints names, never values.
5. **Given** a running deployment, **When** `GET /v1/health?check_storage=true` is asked, **Then** it
   answers 200 where the active backend answers and 503 where it does not.

### User Story 2 - What is stored is what was sent, whole or not at all (Priority: P1)

A reader never sees half a file, and a file that changed on its way is refused, not served.

**Why this priority**: an ingestion that indexes a cut-off file answers questions from it for good.

**Independent Test**: `cd packages/services && python -m pytest tests/test_storage_backends.py
tests/test_file_upload_transaction.py`.

**Acceptance Scenarios**:

1. **Given** an upload, **When** its bytes are stored, **Then** their size and SHA-256 are compared
   with what the platform received, and a difference stores nothing under the file's key.
2. **Given** a local store, **When** a write stops half way, **Then** no reader finds the key: the
   bytes are written beside it, flushed to the disk and then renamed.
3. **Given** a stored object whose bytes no longer have the recorded SHA-256, **When** it is
   downloaded to a file, **Then** the download fails and leaves no file.
4. **Given** an upload whose database transaction fails before the commit, **When** it ends, **Then**
   its bytes are removed; **Given** a commit whose outcome is not known, **Then** they are kept,
   because a committed record may name them.
5. **Given** a process that stopped between the two, **When** the purge program runs, **Then** it
   counts the bytes that no record names, and removes them where the operator has said so
   (INV-KNW-17).

### User Story 3 - A file is found where it was written, and removed from there (Priority: P1)

Each file's record names the backend and the key. A deployment may change its choice at any time:
new files go to the new place and the old ones stay readable and deletable where they are.

**Why this priority**: a deletion that looks in the wrong place reports a file erased that is still
there.

**Independent Test**: `cd tests/invariants && python -m pytest test_knowledge.py -k purge`;
`cd apps/core && python -m pytest tests/unit/test_user_erasure_storage.py`.

**Acceptance Scenarios**:

1. **Given** a file whose record says `samba` in a deployment that writes to `s3`, **When** its owner
   reads or deletes it, **Then** the share is asked.
2. **Given** a deletion, **When** the bytes cannot be confirmed absent where they were written,
   **Then** the record stays and the deletion is not reported as done (INV-KNW-07).
3. **Given** a versioned bucket, **When** an account is erased, **Then** no version of its files
   remains, unless the operator keeps versions on purpose (INV-IAM-17); **Given** a deployment with
   workload identities, **Then** its purge service removes and confirms them (INV-WLD-04, INV-WLD-05).
4. **Given** a record that names no backend that Core knows, **When** the account is erased, **Then**
   the erasure answers 409 and keeps the record.

### User Story 4 - An operator moves the files to another backend and can go back (Priority: P2)

**Why this priority**: without a verified way, a deployment keeps its first choice for ever or loses
files.

**Independent Test**: `cd apps/core && python -m pytest tests/unit/test_migrate_storage.py`.

**Acceptance Scenarios**:

1. **Given** the migration program without `--execute`, **When** it runs, **Then** it copies nothing,
   changes no record and writes down each file's size and SHA-256.
2. **Given** `--execute --update-db`, **When** a file is copied, **Then** its record changes only
   after the copy was read back and has the source's SHA-256, and the source stays.
3. **Given** a manifest of what was moved, **When** the operator goes back, **Then** each record
   returns only where the source still holds the recorded bytes, and files written since the change
   are counted, so that none is left behind.
4. **Given** files under a directory other than the one in use now, **When** `--source-local-root`
   names it, **Then** they are read there.

### User Story 5 - The directories that training writes are durable too (Priority: P3, not built)

A trained adapter is a directory below `SHARED_PATH/models`, written by the training worker and read
as a directory by the inference worker ([010](../010-training/spec.md)). A deployment that trains
needs that shared path beside its chosen backend.

### Edge Cases

- A key with `..`, a backslash, a wildcard, a control character, a leading or trailing slash or an
  empty part: refused by every backend, before anything is asked of the store.
- A symbolic link below the local root that points out of it: refused.
- A name that the store cannot hold: it never reaches the store; the key is the file's id and a
  cleaned end of the name (INV-KNW-10).
- A role that may list only its own prefix: S3 answers a question for a missing key with 403, so
  presence is asked by a listing under the key ([019](../019-workload-identity/spec.md)).
- A store without versions that answers `NotImplemented` to a listing of them: the plain deletion is
  all there is, and the erasure stands.
- A file deleted before an account's erasure on a versioned bucket: its versions go when the bucket's
  lifecycle rule removes them, unless the deployment removes versions at every deletion or has a
  purge service (GAP-223, open: doing that by default would end what versioning protects against, a
  mistaken deletion).
- A migrated file whose source is gone: counted as missing, never recorded as moved.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `STORAGE_BACKEND` MUST name the one backend that takes new files, `local`, `s3` or
  `samba`; without it the backend is `local`. An unknown name or a missing or malformed setting of
  the chosen backend MUST stop the API's start. Nothing falls back to another backend. The shipped
  Compose file MUST ask for the choice, and the launcher MUST refuse services that disagree on it.
- **FR-002**: Every stored file MUST have a record of its backend and its key (`file_storage`), and
  every read, copy and deletion MUST go to the backend of the record, not to the one in use now
  (INV-KNW-07; GAP-86 and GAP-182 were readers that did not).
- **FR-003**: Keys MUST be relative, portable and free of traversal, and MUST be checked by every
  backend. The key is made by the server and carries only a cleaned end of the client's file name
  (INV-KNW-10).
- **FR-004**: A write MUST be complete or absent for readers, and MUST be confirmed before the
  database commits the file's record.
- **FR-005**: Integrity MUST be checked with SHA-256 over the bytes, never with a store's ETag: at
  the write against what was received, at a download to a file against the digest recorded with the
  object, and on both sides of a migration.
- **FR-006**: Who may read a file MUST be decided by the database before the store is asked
  (INV-IAM-08, INV-KNW-01, INV-KNW-02). A store knows no tenants, and no route answers with a store's
  own link: downloads go through Core's signed route (PI-10), so a deleted file stops at once.
- **FR-007**: A deletion MUST confirm that the bytes are gone before the record goes (INV-KNW-07). An
  account's erasure MUST remove every version of the files the account still has, unless
  `STORAGE_S3_HARD_DELETE_VERSIONS=false` (INV-IAM-17); `true` removes them at every deletion.
- **FR-008**: What an interrupted upload left MUST be findable by its key alone (INV-KNW-17).
- **FR-009**: With local storage a stored file MUST be readable by the ingestion worker of the
  shipped stack and by no other user (INV-KNW-18).
- **FR-010**: No setting takes a credential of the object store: the process uses the standard chain
  of its environment, which [019](../019-workload-identity/spec.md) narrows to one role per service.
  Local storage MUST need no package or credential of a cloud.
- **FR-011**: A failure of a store MUST reach a client as a fixed text without a path, a key or a
  setting (INV-ARC-03).
- **FR-012**: The migration program MUST copy nothing unless told to, MUST never delete a source, MUST
  change a record only after its copy was read back and matches, and MUST write a manifest from which
  the change can be undone.
- **FR-013**: `GET /v1/health?check_storage=true` MUST ask the active backend something its role may
  ask, and MUST change nothing in it.
- **FR-014**: What one owner stores and what one read holds in memory are bounded (INV-KNW-13).

### Key Entities

- **StorageBackend**: one place that keeps bytes under keys, with one contract for all three.
- **`file_storage` record**: which backend holds a file, and under which key.
- **StorageConfig**: the validated settings of a process.
- **Migration manifest**: one line per file with its key, size, SHA-256 and outcome.

## Success Criteria *(mandatory)*

- **SC-001**: The storage package's tests pass without an AWS package, credential or network
  (`test_storage_backends.py`, `test_file_upload_transaction.py`: 29 cases), and so do Core's for
  erasure, bounded reads and the migration (28 cases) and the platform's for the launcher (32 cases).
- **SC-002**: Every rule named above is proved and has required mutants in its own context
  ([contracts/invariants.md of 008](../008-knowledge/contracts/invariants.md),
  [002](../002-identity-access/contracts/invariants.md),
  [019](../019-workload-identity/contracts/invariants.md)).
- **SC-003**: After a migration, a verification of every file reports as many verified as there are
  files, and the exit status is 0 only then ([quickstart.md](quickstart.md), step 4).
- **SC-004**: A deployment that never sets a storage variable of S3 runs as it did before.

## Assumptions

- The bucket is private, versioned and encrypted, and has a lifecycle rule for old versions and
  unfinished uploads; `apps/core/deploy/storage-s3/` is a Terraform module that makes one, without
  any account, bucket or role name in it.
- An operator who changes the backend moves the old files, or keeps the old place reachable for as
  long as a record names it.
- Whoever administers the store or the host is trusted.

## Out of scope

- Links signed by the object store itself: they would outlive a deletion.
- Storage of the vectors ([008](../008-knowledge/spec.md)), of session workspaces and their snapshots
  ([013](../013-execution-sandbox/spec.md), [016](../016-coding-agent/spec.md)) and of logs.
- A second copy of a file in another backend or region: that is the store's own replication.
