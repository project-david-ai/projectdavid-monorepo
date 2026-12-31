# Implementation Plan: Memory across sessions

**Branch**: `020-agent-memory` | **Date**: 2026-12-29 | **Spec**: [spec.md](spec.md)

## Summary

One Core service (`services/agent_memory.py`) holds the rules: whose memory a Run has, what the
model reads of it, the two tools and the owner's reading and deleting. The engine loads a Run's
memory once, the context builder adds it, the dispatcher routes `save_memory` and `delete_memory`
like its other conditional names (`CONDITIONAL_TOOL_NAMES`), and `routers/memories_router.py` serves
the owner. The SDK gets `client.memories`, `end_user` for new Threads and one stream event.

## Technical Context

**Language/Version**: Python 3.11 (Core), 3.9 and later (SDK).

**Primary Dependencies**: none new.

**Storage**: one table of Core's own, `user_memories` (migration `e5b9d3a7c1f2`), so no release of
the ORM package is needed; its rows reference their owner and go with it.

**Testing**: the invariant suite (`test_memory.py`: 16 functions, 39 cases; `kill_list_memory.yaml`: 38
required mutants) on SQLite; the SDK's unit tests.

**Constraints**: off unless declared; no new setting; no change to a price or a meter (the notes are
input tokens of the model call like the rest of the context); no new outbound access.

## Constitution Check

*Checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md) v8.0.0 when it
was built, and again on 2026-12-30 against v8.3.0 at `dev` 4607329. That version took two of its
requirements from here: what an agent remembers is kept apart for each person that a tenant's app names
(I), and what others wrote reaches a model as data (XI).*

- **I. Tenant isolation**: passes, and it is the part that needed care: ownership of Thread and
  Assistant, one partition per end user, none where nobody is named (INV-MEM-01, INV-MEM-02).
- **II. Erasure**: passes: erasure deletes the notes in its transaction, and they go with the
  user's row (INV-MEM-04).
- **III. Aggregates own their invariants**: passes; the context `memory`, one aggregate.
- **V. Secrets never leave and errors say nothing**: passes: the model is told never to save a
  secret, a failure answers in fixed words, and the logs name a failure's class only.
- **VI. Outbound access**: unchanged.
- **VII. One published language**: passes: one new stream frame type (`memory_status`) with its SDK
  event; new routes and SDK client.
- **VIII. Invariants are executable**: passes; five invariants with proofs and required mutants.
- **IV, IX and X**: not touched. A save or a deletion is an Action of the Run like every other tool
  call, so it is on record, and a Run that ends stops writing.
- **XI. Authority is the platform's**: passes: the partition comes from the Thread's own metadata,
  which only the account writes; the model names no partition, and a note cannot add a tool.
- **XII. What a caller sizes is bounded**: passes (INV-MEM-05).

## Design decisions

- **Off unless the end user is named** (the maintainer's choice). The alternative, one memory per
  account when nobody is named, would mix a tenant's users when an app forgets the field. A
  person's own agent asks for it with `scope: account`.
- **Saved by tool calls**, not extracted by a second model call: no hidden spend, and every save is
  on record and shown to the client.
- **Read once per execution**, so a Run's calls see the same notes and a provider's prompt cache
  still serves them.
- **Shared by the account's memory agents**: a user's preference holds for each of them.
- **The notes go into the context**, bounded small, instead of being searched.
- **A coding Run writes nothing**: it reads repositories and pages that others wrote, which must not
  become lasting instructions.
