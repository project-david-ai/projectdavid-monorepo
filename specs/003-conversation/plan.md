# Implementation Plan: Conversation

**Branch**: `003-conversation` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/003-conversation/spec.md`

## Summary

Specify the Conversation bounded context as it exists on `dev` and make its rules executable:
9 aggregate invariants on Thread and Scratchpad, proved by 14 test functions and guarded by 11
required mutants. Four invariants are only partly kept or not kept at all; their 5 gaps become
remediation tasks for the legacy `projectdavid-core` repository. The method (read-only import
of production code, strict expected failures for gaps, the fragment-based kill list) is shared
with every context and recorded in [001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: FastAPI routers and SQLAlchemy 2 services in Core; Pydantic 2 schemas
from `projectdavid_common` (`threads_schema.py`, `messages_schema.py`, `scratchpads_schema.py`)

**Storage**: MySQL tables `threads`, `thread_participants`, `messages`, `scratchpads`
(`projectdavid_orm`); the suite uses one SQLite database per test bound to Core's
`SessionLocal`, with `messages.sequence_no` assigned on insert as MySQL does

**Testing**: pytest (`tests/invariants/test_conversation.py`), strict xfail for gaps, the
required kill list (`python mutation/run_kill_list.py --context conversation`)

**Target Platform**: the Core API container

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in a few seconds; its 11 mutants in well under a
minute on 4 cores

**Constraints**: no edit under `apps/` or `packages/`; offline; no secrets in tests

**Scale/Scope**: 2 aggregates (Thread with Message, Scratchpad), 9 invariants, 5 gaps

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Fails | GAP-01 (critical), GAP-02 and GAP-03 (high); thread and message routes also answer 403 for foreign ids (GAP-10, owned by [002](../002-identity-access/spec.md)) |
| II Erasure fenced and durable | Fails partly | GAP-03: erasure deletes messages by a sender id the client chose |
| III Aggregates own their invariants | Fails partly | GAP-11 (medium), GAP-12 (low) |
| IV Evidence append-only and verifiable | Not applicable | the context keeps no evidence records |
| V Secrets never leave, errors say nothing | Passes | no secret is handled; no finding |
| VI Outbound access policy-gated | Not applicable | no outbound access |
| VII One published language | Passes | no finding; schemas come from `projectdavid_common` |
| VIII Invariants are executable | Passes | 9 of 9 invariants proved, 11 of 11 mutants killed; INV-CNV-02 is exempt with a recorded reason (no read check exists to mutate) |

The baseline may fail principles I to III here because it describes existing behaviour; each
failure is a gap with a task in [tasks.md](tasks.md).

## Project Structure

### Documentation (this feature)

```text
specs/003-conversation/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # Thread, Message, Scratchpad
├── contracts/
│   └── invariants.md        # generated: this context's invariants, gaps and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks + Convergence tasks
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Source Code (repository root)

```text
apps/core/src/api/entities_api/
├── routers/threads_router.py              # GET /v1/threads/{id} (GAP-01), /user/{user_id} (GAP-02)
├── routers/messages_router.py
├── routers/scratchpads_router.py
└── services/
    ├── threads_service.py                 # _assert_owner, create_thread, update_thread (GAP-11)
    ├── message_service.py                 # _assert_thread_owner, attachments, create_message (GAP-03)
    └── scratchpad_resource_service.py     # _owned_thread
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py   # Thread, Message, Scratchpad
tests/invariants/test_conversation.py      # the proofs (new)
tests/invariants/mutation/kill_list.yaml   # M-CNV-01 to M-CNV-11 (new)
```

**Structure Decision**: production code is read, never edited; the context's tests and mutants
live in the shared suite under `tests/invariants/` so that one registry keeps every context
consistent.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
