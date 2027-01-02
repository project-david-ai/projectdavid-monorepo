# Feature Specification: Conversation

**Feature Branch**: `003-conversation`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Conversation bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

The Conversation context owns threads, their messages and participants, and the scratchpad a
thread can carry. It takes the authenticated owner from Identity and access
([002](../002-identity-access/spec.md)) and supplies threads to Run execution
([005](../005-run-execution/spec.md)). Its rules are the invariants `INV-CNV-01` to `INV-CNV-14`
in [contracts/invariants.md](contracts/invariants.md), each proved by tests in
`tests/invariants/test_conversation.py`, INV-CNV-10 in `tests/invariants/test_prompt_cache.py` and
INV-CNV-11 also in `tests/invariants/test_coding_model_calls.py`.
Where the code does not keep a rule, the rule still stands and the shortfall is a registered gap.

**Updated 2026-12-26**: the passages marked "from dev at e0e16e4" were reverse engineered from
`dev` at e0e16e4 (the message and scratchpad routes, thread records, what deletion removes, the
thread purge). The same pass found behaviour that breaks a rule of this context, with a task for
each in [tasks.md](tasks.md), Phase 13. GAP-151 (INV-CNV-01), GAP-153 (INV-CNV-10) and GAP-155
(INV-CNV-12) and GAP-156 (INV-CNV-13) are closed (GAP-157 was
[002](../002-identity-access/spec.md)'s).

**Updated 2026-12-29**: a user's thread list holds the threads the user owns; those that others
share with the user are listed when the caller asks for them (FR-018, INV-CNV-14).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Only the people in a thread can see it (Priority: P1)

A tenant creates a thread and adds participants. The owner and the participants can read the
thread; nobody else can read it, list it or learn that it exists, whichever thread or user id
they put in the request.

**Why this priority**: threads hold the conversation itself; reading another tenant's thread is
the platform's most direct data breach (GAP-01 was critical; closed 2026-12-11).

**Independent Test**: `cd tests/invariants && python -m pytest test_conversation.py -k
"read_a_thread or read_their_thread or enumerate or lists_their_own or puts_nothing"`.

**Acceptance Scenarios**:

1. **Given** A's thread with participant P, **When** A or P reads it by id, **Then** the thread
   is returned (INV-CNV-02).
2. **Given** A's thread, **When** stranger S reads it by id, **Then** S gets the answer for a
   thread that does not exist (INV-CNV-02; GAP-01, closed).
3. **Given** threads owned by A and B, **When** A lists threads, **Then** only the threads A owns
   are returned, and with `include_shared=true` also those A takes part in (INV-CNV-03,
   INV-CNV-14).
4. **Given** B's threads, **When** A lists threads naming B's user id in the path, **Then** none
   of B's threads are returned and the answer is the one for a user that does not exist
   (INV-CNV-03; GAP-02, closed).
5. (from dev at e0e16e4) **Given** A's own user id, **When** A calls
   `GET /v1/threads/user/{id}` or `.../records`, **Then** the first returns the ids of the threads
   A owns (with `include_shared=true`, those A takes part in as well), the second their records,
   each with its owner and
   `materialized` (whether it holds a user message). Both are paged: the newest first, at most
   `limit` of them (10000, the most, by default), from behind the thread that `after` names,
   which is one of the caller's own list (else 404).
6. (from dev at e0e16e4) **Given** any user id, **When** A creates a thread with it as a
   participant, **Then** that user can read the thread and finds it in their list only when they
   ask for what is shared with them (INV-CNV-14), and the answer to A carries that user's id
   alone (INV-IAM-14 of [002](../002-identity-access/spec.md)).

---

### User Story 2 - Only the owner shapes a thread (Priority: P1)

The creator owns the thread for its whole life. Only the owner changes or deletes it, every
change the API accepts is kept, and reads say who the owner is.

**Why this priority**: ownership is what every other conversation rule is decided against.

**Independent Test**: `cd tests/invariants && python -m pytest test_conversation.py -k
"ownership_is_fixed or changes_or_deletes or update_is_persisted or reports_the_owner or
keeps_the_metadata or participant_list or only_the_fields or create_route"`.

**Acceptance Scenarios**:

1. **Given** a new thread, **When** it is created, **Then** its owner is the creator, the
   creator is a participant and no request can reassign the owner (INV-CNV-01).
2. **Given** A's thread, **When** a participant or a stranger updates or deletes it, **Then** the
   call is refused and nothing changes: the participant is told 403, the stranger gets the
   answer for a thread that does not exist (INV-CNV-01, INV-IAM-08).
3. **Given** A's thread, **When** A updates its metadata twice, **Then** both changes are
   persisted (INV-CNV-01; GAP-11, closed).
4. **Given** A's thread, **When** the detailed read is returned, **Then** it reports A as the
   owner (INV-CNV-01; GAP-12, closed).
5. **Given** a request that creates a thread with metadata, **When** the thread is read back,
   **Then** it carries that metadata (INV-CNV-01; side finding, task T018).
6. **Given** A's thread, **When** A sends a participant list, **Then** the list replaces the
   participants and A stays one; a list that names an unknown user is refused and changes
   nothing, and nobody but A may send one (INV-CNV-01; side finding, task T019).
7. (from dev at e0e16e4) **Given** A's thread, **When** A deletes it, **Then** its messages, its
   participants, its repository binding, its coding workspace, its scratchpad record and its
   history in Redis go with it; its Runs stay, naming a thread that is gone, without what the
   conversation put into them (INV-RUN-24 of [005](../005-run-execution/spec.md), since 2026-12-31).
8. **Given** a thread whose owner's account was erased, **Then** it has no owner and nobody may
   change it, delete it, post on it or run on it; its participants still read it (INV-CNV-01).

---

### User Story 3 - Messages are honest and ordered (Priority: P1)

The thread owner posts, lists, reads and deletes messages. Each message is attributed to the
person who sent it, attaches only that person's live files, cannot forge metadata the server
owns, and appears in the order it was stored.

**Why this priority**: forged senders impersonate tenants and corrupt account erasure, which
deletes messages by sender (GAP-03 was high; closed 2026-12-12).

**Independent Test**: `cd tests/invariants && python -m pytest test_conversation.py -k
"message or attachments or reserved or run_engine or tool_output"`, and for scenarios 6 and 7
`python -m pytest test_prompt_cache.py -k "pause or begins_a_history or long_history"`.

**Acceptance Scenarios**:

1. **Given** A's thread, **When** anyone other than A creates, lists, reads or deletes its
   messages, **Then** the call is refused and nothing is persisted: a participant is told 403, a
   stranger gets the answer for a thread or a message that does not exist (INV-CNV-04,
   INV-IAM-08).
2. **Given** a message from A that attaches B's file or a soft-deleted file, **When** it is
   created, **Then** it is refused (INV-CNV-05).
3. **Given** a message carrying the server-owned web media metadata, **When** a client creates
   it, **Then** it is refused (INV-CNV-06).
4. **Given** A's message request whose body names B as sender, **When** it is stored, **Then**
   the message is attributed to A, whether it is a user message, an assistant message posted over
   HTTP or a tool output (INV-CNV-07; GAP-03, closed; tool outputs, task T021).
5. **Given** messages whose clocks disagree with their insertion order, **When** they are
   listed, **Then** they come back in persistence order (INV-CNV-08).
6. **Given** a conversation in which nobody wrote for more than an hour, so that Redis let its
   history go, **When** its owner writes again, **Then** the assistant is sent the whole
   conversation and not the new message alone (INV-CNV-10; GAP-89, closed 2026-12-23).
7. **Given** a thread of more than two hundred messages, **When** messages are added one by one,
   **Then** the history that Redis holds is the thread's end and begins at the same message for
   fifty more, whoever adds them and whether it was read from the database or appended to
   (INV-CNV-10).
8. **Given** A's message, **When** A deletes it, **Then** no list shows it and no model is sent
   it again, also when a load of the copy in Redis was under way; **Given** that the copy cannot
   be dropped, **Then** the request answers 503 and nothing is deleted (INV-CNV-10).
9. (from dev at e0e16e4) **Given** A's thread, **When** A posts to `POST /v1/messages/assistant`,
   **Then** one complete message is stored with the body's role, content and assistant and A as
   its sender, whatever the body's `is_last_chunk`. Its `meta_data`, `tool_call_id`, `tool_id`
   and attachments are stored, under the checks of `POST /v1/messages` (INV-CNV-13).
10. (from dev at e0e16e4) **Given** A's thread, **When** A lists its messages, **Then** they come
    in persistence order, or its reverse with `order=desc`, at most `limit` of them (20 by
    default, 1 to 1000, else 422), with `has_more` when there are more; `after` names the last
    message of the page before (404 for one that is not of the thread).
    `.../formatted_messages` returns the newest `limit` messages in persistence order (10000,
    the most, by default), without a tool result whose call the page cut off.

---

### User Story 4 - A thread's scratchpad belongs to its owner (Priority: P3)

The thread owner can open one scratchpad for the thread and read it; nobody else can create or
read it, and a thread never has two.

**Why this priority**: the scratchpad is working memory of one thread; the risk is limited to
that thread's owner.

**Independent Test**: `cd tests/invariants && python -m pytest test_conversation.py -k scratchpad`.

**Acceptance Scenarios**:

1. **Given** A's thread, **When** a stranger opens or reads its scratchpad, **Then** the call is
   refused (INV-CNV-09).
2. **Given** a thread with a scratchpad, **When** a second one is created, **Then** the thread
   still has exactly one (INV-CNV-09).
3. (from dev at e0e16e4) **Given** A's scratchpad, **When** A reads or writes its content, appends
   or lists its entries, clears it or deletes it (`/v1/scratchpads/{id}/...`), **Then** only A
   may; the content and the ledger of entries live in Redis for
   `REDIS_SCRATCHPAD_TTL_SECONDS` (a day) after their last write, and deleting the scratchpad
   purges them. The content holds at most 100 000 characters, an entry at most 20 000 and the
   ledger at most 500 entries; a write past a limit answers 422.

### Edge Cases

- A participant is added by the owner without consent, so the thread is not put in the
  participant's list (INV-CNV-14); participants read the thread but never change it or its messages
  (INV-CNV-04 confines messages to the owner).
- `ThreadService.create_thread` called internally without participants (`participant_ids=None`)
  creates a thread that holds its creator alone; it used to fail (side finding, task T013, fixed
  2026-12-12). The router always passes a list.
- A participant list sent with an update replaces the participants; the owner is always kept in
  it, a repeated id counts once, an empty list leaves the owner alone, and a dropped participant
  loses read access. An id that is not a user answers 400 and stores nothing, not even the
  metadata sent in the same request, whether it comes with an update or with `POST /v1/threads`
  (the create route used to turn the service's 400 into a 500, task T024); `participant_ids:
  null` (what the SDK sends when it names none) changes nothing (side finding, task T019).
- The update applies only the three fields of `ThreadUpdate` (`meta_data`, `tool_resources`,
  `participant_ids`); a field added to the schema later is not written to the row, so an update
  can never reassign the owner (side finding, task T020).
- Two messages stored in the same clock tick: order comes from `sequence_no`, which the suite's
  SQLite harness assigns on insert like MySQL does.
- Redis holds a copy of a thread's newest messages for the first call of a Run, until an hour after a
  Run last wrote to it (`REDIS_HISTORY_TTL_SECONDS`). A message that comes while there is no copy is not written to
  Redis at all: a list with that one message would be taken for the whole conversation. The next read
  finds none and makes the copy from the database, so the first message of every thread, and the first
  after a pause, costs one read of the database (INV-CNV-10; M-CNV10-01 to M-CNV10-04 begin a list with
  it). The database is the record: nothing that Redis loses is lost.
- Erasure deletes messages by `sender_id`, so a forged sender (GAP-03) made erasure delete the
  wrong messages and miss the right ones; since GAP-03 was closed every message that arrives over
  HTTP carries its caller's id, so erasure reaches exactly the erased user's own messages.
- The scratchpad uniqueness rule is held twice, by a service check and a unique constraint; the
  kill list removes both layers together (M-CNV-11).
- A thread's coding workspace ([016](../016-coding-agent/spec.md)) goes with the thread, and since
  016's phase 2c so does its binding to a repository (the table `coding_workspace_repositories`):
  deleting the thread deletes the binding in the same transaction, and its foreign key to the
  thread cascades as well, so the binding never outlives its thread (016: INV-COD-04, INV-COD-22;
  the kill list removes both layers together, M-COD04-11).
- A coding Run's summary ([016](../016-coding-agent/spec.md), phase 3) is a message of its thread,
  role `user`, that the engine writes with its `context_summarised` event in one transaction, with
  the metadata key `condensation`. That key is reserved like the web media metadata of INV-CNV-06:
  a message or a tool output that carries it is refused with 422 and nothing is stored. A thread's
  message list shows a summary like any other message, and only the ledger's event, never the
  key, makes the engine trust it (016: INV-COD-13; M-COD13-04 removes the refusal).
- The owner's messages that a working coding Run takes in ([016](../016-coding-agent/spec.md),
  T079, steering) are `user` messages of its thread that the engine writes at a turn boundary with
  the Run's id and the metadata key `coding_steering` (the message's id). A message that a client
  creates never carries a Run's id, so only the engine's write is taken for one; the condensation
  never takes one for the Run's task or request (016: PI-20).
- (from dev at e0e16e4) The thread purge (`daemons/purge_orphaned_threads.py`, hourly) deletes a
  thread that was never used (no message, no Run) seven days after it was created
  (`ABANDONED_THREAD_RETENTION_DAYS`), and a thread without an owner, with its messages, thirty
  days after it was created (`ORPHAN_THREAD_RETENTION_DAYS`). A thread that an erasure kept is
  such a thread, and its thirty days run from the erasure (INV-IAM-16 of
  [002](../002-identity-access/spec.md)). Since 2026-12-27 it also removes the threads of ended
  deep research workers (INV-RUN-19 of [005](../005-run-execution/spec.md)), and since 2026-12-31 it
  empties the Runs of every thread that is gone (INV-RUN-24 there).
- (from dev at e0e16e4) `MessageCreate` allows `content` to be a list of parts, but the column is
  text: a list answers 422 on every message write (INV-CNV-13). The SDK sends a string with
  attachments.
- Every write of a thread, a message or a scratchpad takes the erasure fence (INV-IAM-04 of
  [002](../002-identity-access/spec.md)).
- (from dev at e0e16e4) Deleting a thread removes the keys of its scratchpad and its notebook;
  if Redis does not answer, they expire with their TTL. A thread update logs the thread's id and the names of the changed fields,
  never their values.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (ownership): A thread's owner MUST be its creator, who is also a participant, and
  MUST never change; only the owner changes or deletes the thread; every accepted change MUST be
  persisted (the metadata sent at creation, and later the metadata, tool resources and
  participant list the owner sends; a change that cannot be persisted is rejected, not
  acknowledged); reads MUST report the owner. Invariant: INV-CNV-01 (enforced since GAP-11 and
  GAP-12 were closed, and since the creation metadata and the participant list are stored).
- **FR-002** (read): Only the owner and the participants MUST be able to read a thread, and
  anyone else MUST get the answer for a missing thread. Invariant: INV-CNV-02 (enforced since
  GAP-01 was closed).
- **FR-003** (list): Listing MUST return only threads the caller owns or participates in,
  whatever user id the request names: the authenticated key decides, and any other user id
  MUST get the answer for a user that does not exist. Invariant: INV-CNV-03 (enforced since
  GAP-02 was closed).
- **FR-018** (whose list): A user's thread list MUST hold the threads the user owns. It MUST hold
  a thread that the user only takes part in when the caller asks for those (`include_shared`), and
  a page MUST start behind a thread of the list that is paged. Invariant: INV-CNV-14.
- **FR-004** (message access): Messages MUST be created, listed, read and deleted only by the
  thread owner, and a refused write MUST persist nothing. Invariant: INV-CNV-04.
- **FR-005** (attachments): A message MUST attach only live files owned by its author.
  Invariant: INV-CNV-05.
- **FR-006** (reserved metadata): Clients MUST NOT write the server-owned web media metadata.
  Invariant: INV-CNV-06. Since 016's phase 3 they MUST NOT write the `condensation` key either,
  which only the engine writes on a coding Run's summary (016: INV-COD-13).
- **FR-007** (attribution): A message that arrives over HTTP (a user message, an assistant
  message or a tool output) MUST be attributed to the authenticated principal, never to a body
  field; only the run engine, which has no principal, records an assistant as the sender of its
  replies. Invariant: INV-CNV-07 (enforced since GAP-03 was closed, and for tool outputs since
  task T021).
- **FR-008** (order): Messages MUST be ordered by their persistence sequence, never by a client
  or wall clock. Invariant: INV-CNV-08.
- **FR-009** (scratchpad): A thread MUST have at most one scratchpad, created and read only by
  the thread owner. Invariant: INV-CNV-09.
- **FR-010** (the history that Redis holds): The copy of a thread that Redis holds MUST be the thread's
  own messages, all of them or its end: a message MUST be appended to a copy that is there and MUST
  never begin one, and a read that finds none MUST load the thread from the database. The copy MUST hold
  at most two hundred messages and lose its oldest fifty at a time, so that the contexts made from it go
  on beginning alike ([005](../005-run-execution/spec.md), INV-RUN-08). Invariant: INV-CNV-10 (enforced
  since GAP-89 was closed).
- **FR-011** (a reply outlasts a short fault): A reply that the engine writes MUST NOT be lost to a
  fault of the database that passes: it MUST be written again, at most twice more, under the same id,
  so that a write of which only the answer was lost is not made a second time. A fault that lasts, and
  any other, MUST be reported, and nothing of the reply is released then. A caller over HTTP is told at
  once. Invariant: INV-CNV-11.
- **FR-012** (a deletion reaches the model, from dev at e0e16e4): A message that was deleted MUST
  NOT be sent to a model again, so the copy of its thread in Redis MUST lose it. Invariant:
  INV-CNV-10.
- **FR-013** (nobody inherits a thread, from dev at e0e16e4): A thread whose owner was erased
  MUST NOT be changed, deleted or run on by anyone; its participants keep what they had, which is
  to read it. Invariant: INV-CNV-01.
- **FR-014** (cost by the thread, from dev at e0e16e4): Reading, listing and deleting a thread's
  history MUST cost in proportion to that thread, not to all threads, and one call of a list route
  MUST return a bounded number of rows. Invariant: INV-CNV-12 (the cost of a history).
- **FR-015** (kept or refused, from dev at e0e16e4): A message route MUST store every field it
  accepts, or refuse it with 4xx; a body it cannot store MUST NOT answer 500 (INV-CNV-13,
  GAP-156 closed).
- **FR-016** (scratchpad data, from dev at e0e16e4): The content and entries of a scratchpad MUST
  be readable and writable by its owner alone, MUST expire a stated time after the last write,
  MUST stay within the stated limits of size and count and MUST be purged with the scratchpad
  and with its thread.
- **FR-017** (retention, from dev at e0e16e4): A thread MUST NOT be removed by housekeeping
  except as stated: never used for seven days, or without an owner for thirty days, counted from
  the erasure that left it without one.

### Key Entities *(include if feature involves data)*

- **Thread** (aggregate root): owner, participants, metadata, tool resources.
- **Message** (entity inside Thread): role, content, attachments, sender, `sequence_no`, run and
  assistant references.
- **Scratchpad** (aggregate root): one per thread, owned by the thread owner.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 14 invariants of this context (all aggregate) are proved by at least one test
  (41 test functions, some of them on a MySQL server); checked by `test_registry.py`.
- **SC-002**: All 52 required conversation mutants are killed; checked by
  `python mutation/run_kill_list.py --context conversation`, and with `--mysql`
  for M-CNV-30.
- **SC-003**: After remediation, the 5 gaps of the baseline (GAP-01 critical, GAP-02 and GAP-03
  high, GAP-11 medium, GAP-12 low) are closed, each detected by its strict expected failure
  turning into an unexpected pass. GAP-01 was closed on 2026-12-11 and the other four on
  2026-12-12. This context's part of GAP-78 (medium: the second of two requests to delete one thread
  answered 500) was registered and closed on 2026-12-22, and GAP-89 (medium: the first answer after a
  pause was given without the conversation before it) on 2026-12-23; none of these remains open. The
  pass of 2026-12-26 raised GAP-151, GAP-153 and GAP-155, registered and closed the same day, and
  GAP-156, closed the same day.
- **SC-005**: No model context holds a deleted message.
- **SC-006**: No history statement of the message service reads rows of another thread.
- **SC-004**: A stranger's read, list, change or delete of a thread, and a stranger's use of its
  messages, is indistinguishable from the same call on a missing thread or message (INV-IAM-08;
  GAP-10 of [002](../002-identity-access/spec.md), closed on 2026-12-12).

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. Remediation was planned for the
  legacy `projectdavid-core` repository (AGENTS.md forbade edits under `apps/` until the
  cutover); at the maintainer's request the critical fix (GAP-01) landed in `apps/core` here, on
  2026-12-11, and the other four on 2026-12-12, because Core fixes and releases now happen in
  this repository.
- Participants are other tenants the owner chose to add; read access is their only right. The
  owner manages the list: at creation, and afterwards with `participant_ids` on `PUT
  /v1/threads/{id}` as the published `ThreadUpdate` schema promises (the list replaces the
  participants).
- A foreign id answers like a missing one; the platform-wide rule is INV-IAM-08 in
  [002](../002-identity-access/spec.md), enforced here since 2026-12-12 (GAP-10). A participant,
  who can see the thread, is told 403 when they try to change it or to use its messages.
- Message content, tool calls and run linkage are written by Run execution and are specified
  there; this spec covers who may write and read messages and how they are attributed.
- The harness of an Agent Mode Run ([014](../014-agent-harness/spec.md)) reads the thread and
  writes to it almost nothing: a checkpoint commits to the identities, roles and order of the
  rows since the previous checkpoint (INV-HRN-04), and the one message it adds, a tool message in
  fixed words for an Action that a lost worker left open, goes through the path that every tool
  message uses; it edits and deletes none.
- The scratchpad that the platform's tools read and write is the thread's own and is owner-checked
  (INV-CNV-09), and its three tools are now behind the same gate as every other platform tool
  ([015](../015-execution-authority/spec.md), INV-AUT-01). The reserved message metadata of
  INV-CNV-06 is the model for the Run metadata that a client may not write (INV-AUT-03). A message
  that is created, answered with a tool output or saved as an assistant message over HTTP names
  only an Assistant that its writer owns or that was shared with them (a protected service key
  reaches the protected Assistants it owns), by the rule that Run admission uses and now shares
  with the message service; any other id answers 404 as an id that does not exist, and the engine,
  which writes with no caller, is unchanged (INV-AUT-15, GAP-38).
