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
([005](../005-run-execution/spec.md)). Its rules are the invariants `INV-CNV-01` to `INV-CNV-09`
in [contracts/invariants.md](contracts/invariants.md), each proved by tests in
`tests/invariants/test_conversation.py`. Where the code does not keep a rule, the rule still
stands and the shortfall is a registered gap.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Only the people in a thread can see it (Priority: P1)

A tenant creates a thread and adds participants. The owner and the participants can read the
thread; nobody else can read it, list it or learn that it exists, whichever thread or user id
they put in the request.

**Why this priority**: threads hold the conversation itself; reading another tenant's thread is
the platform's most direct data breach (GAP-01 was critical; closed 2026-12-11).

**Independent Test**: `cd tests/invariants && python -m pytest test_conversation.py -k
"read_a_thread or read_their_thread or enumerate or lists_their_own"`.

**Acceptance Scenarios**:

1. **Given** A's thread with participant P, **When** A or P reads it by id, **Then** the thread
   is returned (INV-CNV-02).
2. **Given** A's thread, **When** stranger S reads it by id, **Then** S gets the answer for a
   thread that does not exist (INV-CNV-02; GAP-01, closed).
3. **Given** threads owned by A and B, **When** A lists threads, **Then** only the threads A owns
   or participates in are returned (INV-CNV-03).
4. **Given** B's threads, **When** A lists threads naming B's user id in the path, **Then** none
   of B's threads are returned (INV-CNV-03; fails today: GAP-02).

---

### User Story 2 - Only the owner shapes a thread (Priority: P1)

The creator owns the thread for its whole life. Only the owner changes or deletes it, every
change the API accepts is kept, and reads say who the owner is.

**Why this priority**: ownership is what every other conversation rule is decided against.

**Independent Test**: `cd tests/invariants && python -m pytest test_conversation.py -k
"ownership_is_fixed or changes_or_deletes or update_is_persisted or reports_the_owner"`.

**Acceptance Scenarios**:

1. **Given** a new thread, **When** it is created, **Then** its owner is the creator, the
   creator is a participant and no request can reassign the owner (INV-CNV-01).
2. **Given** A's thread, **When** a participant or a stranger updates or deletes it, **Then** the
   call is refused and nothing changes (INV-CNV-01).
3. **Given** A's thread, **When** A updates its metadata twice, **Then** both changes are
   persisted (INV-CNV-01; fails today: GAP-11).
4. **Given** A's thread, **When** the detailed read is returned, **Then** it reports A as the
   owner (INV-CNV-01; fails today: GAP-12).

---

### User Story 3 - Messages are honest and ordered (Priority: P1)

The thread owner posts, lists, reads and deletes messages. Each message is attributed to the
person who sent it, attaches only that person's live files, cannot forge metadata the server
owns, and appears in the order it was stored.

**Why this priority**: forged senders impersonate tenants and corrupt account erasure, which
deletes messages by sender (GAP-03 is high).

**Independent Test**: `cd tests/invariants && python -m pytest test_conversation.py -k
"message or attachments"`.

**Acceptance Scenarios**:

1. **Given** A's thread, **When** anyone other than A creates, lists, reads or deletes its
   messages, **Then** the call is refused and nothing is persisted (INV-CNV-04).
2. **Given** a message from A that attaches B's file or a soft-deleted file, **When** it is
   created, **Then** it is refused (INV-CNV-05).
3. **Given** a message carrying the server-owned web media metadata, **When** a client creates
   it, **Then** it is refused (INV-CNV-06).
4. **Given** A's message request whose body names B as sender, **When** it is stored, **Then**
   the message is attributed to A (INV-CNV-07; fails today: GAP-03).
5. **Given** messages whose clocks disagree with their insertion order, **When** they are
   listed, **Then** they come back in persistence order (INV-CNV-08).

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

### Edge Cases

- A participant is added by the owner without consent; participants read the thread but never
  change it or its messages (INV-CNV-04 confines messages to the owner).
- `ThreadService.create_thread` fails when called internally with `participant_ids=None`; the
  router always passes a list (side finding, task T013).
- Two messages stored in the same clock tick: order comes from `sequence_no`, which the suite's
  SQLite harness assigns on insert like MySQL does.
- Erasure deletes messages by `sender_id`, so a forged sender (GAP-03) makes erasure delete the
  wrong messages and miss the right ones; fixing GAP-03 restores erasure's reach.
- The scratchpad uniqueness rule is held twice, by a service check and a unique constraint; the
  kill list removes both layers together (M-CNV-11).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (ownership): A thread's owner MUST be its creator, who is also a participant, and
  MUST never change; only the owner changes or deletes the thread; every accepted change MUST be
  persisted; reads MUST report the owner. Invariant: INV-CNV-01 (partial: GAP-11, GAP-12).
- **FR-002** (read): Only the owner and the participants MUST be able to read a thread, and
  anyone else MUST get the answer for a missing thread. Invariant: INV-CNV-02 (enforced since
  GAP-01 was closed).
- **FR-003** (list): Listing MUST return only threads the caller owns or participates in,
  whatever user id the request names. Invariant: INV-CNV-03 (partial: GAP-02).
- **FR-004** (message access): Messages MUST be created, listed, read and deleted only by the
  thread owner, and a refused write MUST persist nothing. Invariant: INV-CNV-04.
- **FR-005** (attachments): A message MUST attach only live files owned by its author.
  Invariant: INV-CNV-05.
- **FR-006** (reserved metadata): Clients MUST NOT write the server-owned web media metadata.
  Invariant: INV-CNV-06.
- **FR-007** (attribution): A user message MUST be attributed to the authenticated principal,
  never to a body field. Invariant: INV-CNV-07 (violated: GAP-03).
- **FR-008** (order): Messages MUST be ordered by their persistence sequence, never by a client
  or wall clock. Invariant: INV-CNV-08.
- **FR-009** (scratchpad): A thread MUST have at most one scratchpad, created and read only by
  the thread owner. Invariant: INV-CNV-09.

### Key Entities *(include if feature involves data)*

- **Thread** (aggregate root): owner, participants, metadata, tool resources.
- **Message** (entity inside Thread): role, content, attachments, sender, `sequence_no`, run and
  assistant references.
- **Scratchpad** (aggregate root): one per thread, owned by the thread owner.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 9 conversation invariants are proved by at least one test (14 test functions);
  checked by `test_registry.py`.
- **SC-002**: All required conversation mutants are killed (11 at baseline, 14 since GAP-01
  was closed); checked by `python mutation/run_kill_list.py --context conversation`.
- **SC-003**: After remediation, the 5 gaps of the baseline (GAP-01 critical, GAP-02 and GAP-03
  high, GAP-11 medium, GAP-12 low) are closed, each detected by its strict expected failure
  turning into an unexpected pass. GAP-01 was closed on 2026-12-11; 4 remain open.
- **SC-004**: A stranger's read, list, change or delete of a thread is indistinguishable from
  the same call on a missing thread (with GAP-10 of [002](../002-identity-access/spec.md)).

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. Remediation was planned for the
  legacy `projectdavid-core` repository (AGENTS.md forbids edits under `apps/` until the
  cutover); at the maintainer's request the critical fix (GAP-01) landed in `apps/core` here, on
  2026-12-11, because Core fixes and releases now happen in this repository.
- Participants are other tenants the owner chose to add; read access is their only right.
- A foreign id answers like a missing one; the platform-wide rule is INV-IAM-08 in
  [002](../002-identity-access/spec.md).
- Message content, tool calls and run linkage are written by Run execution and are specified
  there; this spec covers who may write and read messages and how they are attributed.
