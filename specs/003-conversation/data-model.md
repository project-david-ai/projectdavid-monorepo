# Data model: Conversation

Reverse-engineered from `packages/orm` (`models.py`), `packages/common` (`threads_schema.py`,
`messages_schema.py`, `scratchpads_schema.py`) and Core's thread, message and scratchpad
services. Invariant ids refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### Thread (root)

Consistency boundary for ownership, participation and messages: every message rule is decided
against the thread's owner, so messages live inside this boundary.

| Field | Meaning | Rule |
|---|---|---|
| `id` | server-assigned id | |
| `owner_id` | the creator | fixed at creation, never reassigned (INV-CNV-01) |
| participants (`thread_participants`) | users the owner added; includes the owner | read access only (INV-CNV-02); the owner's `participant_ids` replaces the list on update and the owner always stays in it (INV-CNV-01) |
| `meta_data` | owner-editable JSON | stored as sent at creation; every accepted change persists, and every detailed read reports the owner (INV-CNV-01; GAP-11 and GAP-12, closed) |
| `tool_resources`, `created_at`, `object` | descriptive | |

**Message** (entity inside Thread, table `messages`): `role`, `content`, `attachments`
(`[{type, file_id}]`), `sender_id`, `sequence_no` (unique, assigned by the database), `run_id`,
`assistant_id`, tool call fields, `status`, `meta_data`, timestamps.

- Only the thread owner creates, lists, reads and deletes messages (INV-CNV-04).
- Attachments reference live files of the author (INV-CNV-05), checked against Knowledge's File
  aggregate ([008](../008-knowledge/data-model.md)).
- `meta_data.web_media` is server-owned; client writes are refused with 422 (INV-CNV-06).
- `sender_id` of a message that arrives over HTTP (user message, assistant message, tool output) is
  the authenticated principal, whatever the body names; only the run engine records an assistant
  as the sender of its replies (INV-CNV-07; GAP-03, closed).
- Lists are ordered by `sequence_no` (INV-CNV-08).

**History in Redis** (a copy, no entity of its own; `thread:<thread id>:history`, written by
`cache/message_cache.py` and `routers/messages_router.py`): the thread's messages as the model path
needs them (role, content, attachments by file id, tool call ids), for the first call of a Run. It holds
the whole thread or its end, at most 200 messages; when there would be more, the oldest 50 go at once.
It expires an hour after a Run last wrote to it (`REDIS_HISTORY_TTL_SECONDS`). A message is appended only to a
copy that is there; a read that finds none loads the thread from `messages`, which stays the record, and
writes the copy (INV-CNV-10; GAP-89 closed 2026-12-23). A Run's later calls, every call of a coding Run
or to a managed vision model, and a call whose copy holds a message with an attachment read the database.

### Scratchpad (root)

| Field | Meaning | Rule |
|---|---|---|
| `id` | server-assigned id | |
| `thread_id` | the thread it serves | unique: one scratchpad per thread (INV-CNV-09) |
| `owner_id` | the thread owner | only the thread owner creates and reads it (INV-CNV-09) |
| `meta_data`, timestamps | working memory | |

The one-per-thread rule is held twice: a service check in `scratchpad_resource_service.py` and a
unique constraint on `scratchpads`. Mutant M-CNV-11 removes both.

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Identity and access ([002](../002-identity-access/spec.md)) | Upstream: supplies the authenticated owner; erasure deletes the user's messages by `sender_id` |
| Knowledge ([008](../008-knowledge/spec.md)) | Upstream: attachments must be live files of the author |
| Run execution ([005](../005-run-execution/spec.md)) | Downstream: runs execute on a thread and write assistant and tool messages |
| Agent configuration ([004](../004-agent-configuration/spec.md)) | Messages reference the assistant that wrote them |

## State and lifecycle

- Thread: created (owner + participants + metadata) -> updated by the owner (metadata, tool
  resources, participants; nothing else is applied) -> deleted by the owner. No
  status field; deletion removes the thread and, through foreign keys, its scratchpad.
- Message: written once by the owner or by a run; tool and assistant messages carry run linkage.
- History in Redis: made by the first read -> appended to by every message while it lasts -> gone an hour
  after a Run last wrote to it -> made again by the next read.

## Locks (proved on MySQL)

The deletion of a thread locks the thread's row before anything else, so a second request to delete it
waits, finds it gone and answers 404 like any other missing thread; the other conversation services take
no row locks. Run admission locks the thread third, after the user row and the erasure receipt
(`runs_service.py`: "Canonical lock order: User -> erasure receipt -> Thread"), so at most one active
run starts per thread ([005 data model](../005-run-execution/data-model.md)), and a run is admitted on
a thread before its deletion or not at all.

SQLite ignores `SELECT ... FOR UPDATE`, so `test_mysql_meetings.py` lets the deletion of a thread meet
the same request, the admission of a run, the cancel of its run and the deletion of another thread on a
MySQL server, at each step of both. Until its first run (2026-12-22) the deletion took no lock, and the
second of two requests answered 500 (GAP-78).
