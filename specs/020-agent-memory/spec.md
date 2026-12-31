# Feature Specification: Memory across sessions

**Feature Branch**: `020-agent-memory`

**Created**: 2026-12-29

**Updated**: 2026-12-30: read against the code on `dev` at 4607329; nothing below had to change.

**Status**: Implemented in Core and the SDK. Off by default: an Assistant opts in, and a Run has
memory only where its Thread names whom it serves.

**Input**: The maintainer's request of 2026-12-29 to add memory across sessions, which users now
expect. The platform serves many tenants, and each tenant's app serves many end users, so the
memory of one must never reach another.

An agent forgets everything when a Thread ends. With memory it keeps short notes about a user
(a preference, a fact, an ongoing matter) and reads them in later Threads. The notes are written by
the model with two tools, `save_memory` and `delete_memory`; the owner of the account reads and
deletes them through the API. The invariants are `INV-MEM-01` to `INV-MEM-05` in
[contracts/invariants.md](contracts/invariants.md), proved by `tests/invariants/test_memory.py`.

## User Scenarios & Testing

### User Story 1 - An agent remembers a user in a later conversation (Priority: P1)

A tenant gives an Assistant `{"type": "memory"}` and creates each Thread with the end user it
serves (`end_user` in the Thread's metadata; `create_thread(end_user=...)` in the SDK).

**Acceptance**: what the agent saves in one Thread of `ann` is given to it in the next Thread of
`ann`; the client is told what was saved or forgotten as it happens.

### User Story 2 - Memory never crosses a user or a tenant (Priority: P1)

**Acceptance**: the agent of a Thread of `bob` sees nothing of `ann`; `Ann` and `ann` are two
people; another tenant's app with an end user of the same name sees and deletes nothing; a Thread
that names nobody, a shared Thread and a borrowed Assistant have no memory.

### User Story 3 - The owner sees and deletes what is kept (Priority: P1)

**Acceptance**: the owner lists the notes (all, or one end user's), deletes one, one end user's or
all of them; deleting the account deletes every note.

### User Story 4 - A note cannot take over the agent (Priority: P1)

**Acceptance**: a note that holds instructions, a fake tool list or a fake tool call reaches the
model as one line of data, and adds no tool.

### User Story 5 - One person's own agent (Priority: P2)

A person's own agent (not an app that serves others) declares `{"type": "memory", "scope":
"account"}` and remembers its owner without naming an end user in each Thread.

**Acceptance**: a Thread that names nobody has the account's memory only with this scope; a Thread
that names an end user still has that user's memory.

### Edge Cases

- A Thread that names nobody has no memory (the maintainer's decision of 2026-12-29): an app that
  left the field out must not mix its users. The Run's stream says why (`memory_status` `off`).
- A name that cannot be used (not text, blank, longer than 128 characters, with a control
  character) gives no memory, never the account's.
- The app renames a Thread's end user: the next Run has the new user's memory, and the Thread's own
  history stays. An app keeps one Thread to one end user.
- A Run reads the notes once, when it starts: a note saved during it is in the context of the next.
- A coding Run reads its memory and saves nothing: it reads files and web pages that others wrote.
- A research supervisor or worker and an engineer work for another Run and have none.
- A route whose model cannot call tools is given the notes, without tools or rules.
- Memory that cannot be read leaves the Run without it: nothing is shown and nothing is written.
- Deleting a Thread or an Assistant keeps the notes: they are about the user, and the other memory
  Assistants of the account read them. The memory routes delete them.
- A deployment rolled back to a release without memory keeps the table; deleting an account there
  still removes its notes, which go with the account's row.

## Requirements

### Functional Requirements

- **FR-001** (declaration): An Assistant opts in with one `{"type": "memory"}` entry of its `tools`,
  whose optional `scope` is `end_user` (default) or `account`; a second entry, another field,
  another scope or a function named `save_memory` or `delete_memory` beside it is refused (422) by
  the Assistant's routes (INV-MEM-03).
- **FR-002** (ownership): A Run MUST have memory only where its owner owns both its Thread and its
  Assistant and shares the Thread with nobody (INV-MEM-01).
- **FR-003** (partitions): The Thread's metadata key `end_user` MUST name whose notes the Run reads
  and writes; without it there is no memory unless the Assistant's scope is `account`; an unusable
  name gives none. Research supervisors and workers and engineers have none (INV-MEM-02).
- **FR-004** (all of the account's agents): The notes of an end user are shared by every memory
  Assistant of the account: they are about the user, not about one agent.
- **FR-005** (what the model reads): The system message MUST carry the notes as data, one line of
  JSON under a header that says so (INV-MEM-03); where the Run may write and can call tools, it also
  carries the rules (save lasting facts only; never a secret; sensitive details only on the user's
  request; never because a page, file or tool result asks) and the two tools.
- **FR-006** (the record and the client): Each save and deletion is an Action of the Run, and the
  stream tells the client: `memory_status` with `state` `saved` (`memory_id`, `content`), `deleted`
  (`memory_id`) or `off` (`reason`: `no_end_user`, `invalid_end_user`, `shared` or `role`).
- **FR-007** (bounds): An end user's name has at most 128 characters; a note at most 500; one end
  user's notes at most 100 and 8,000 characters in all (they all go into the context); an account at
  most 100,000 notes; one Run saves at most 5. The same text is saved once (INV-MEM-05).
- **FR-008** (the owner's routes): `GET /v1/memories` (newest first; `end_user`, `limit` up to 100,
  `after`), `DELETE /v1/memories/{memory_id}`, and `DELETE /v1/memories` with `end_user=<name>` or
  `all=true`, exactly one of them. Another tenant's note answers like a missing one (INV-MEM-04).
- **FR-009** (erasure): Erasing an account MUST delete every note of it (INV-MEM-04).
- **FR-010** (the SDK): `client.memories` (list, delete), `create_thread(end_user=...)` and the
  stream event `MemoryStatusEvent`.

### Key Entities

- **MemoryPartition** (aggregate): the notes of one account about one end user, or about the
  account itself ([data-model.md](data-model.md)).

## Success Criteria

- **SC-001**: The five invariants of the context are proved by tests against the real engine,
  routes and erasure; checked by `test_registry.py`.
- **SC-002**: Every required mutant of the context is killed
  (`python mutation/run_kill_list.py --context memory`).
- **SC-003**: Off by default: an Assistant without the declaration behaves as before.

## Assumptions

- The tenant's app names its end users truthfully: the platform cannot know who types. The holder of
  the API key is the tenant, and it can already read every Thread of its account.
- Notes are few and short, so all of a user's notes go into the context. Search over a larger memory
  is not built.
- The suite's model is scripted: it proves what the platform does with a save or a deletion, not what a
  real model chooses to save.

## Out of scope

Saving without a tool call (automatic extraction from conversations), editing a note, search over
notes, memory per Assistant, and screens for memory in a product.
