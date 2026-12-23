# Implementation Plan: Conversation

**Branch**: `003-conversation` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/003-conversation/spec.md`

## Summary

Specify the Conversation bounded context as it exists on `dev` and make its rules executable:
10 aggregate invariants on Thread and Scratchpad, proved by 25 test functions and guarded by 36
required mutants. At baseline four invariants were only partly kept or not kept at all; their 5
gaps became remediation tasks for the legacy `projectdavid-core` repository. Convergence,
2026-12-11: the critical gap (GAP-01) was fixed in `apps/core` here at the maintainer's request,
which made INV-CNV-02 enforced and added 3 required mutants. Convergence, 2026-12-12: the other
four gaps (GAP-02, GAP-03, GAP-11, GAP-12) were fixed the same way, which makes INV-CNV-01,
INV-CNV-03 and INV-CNV-07 enforced and adds 8 required mutants; no conversation gap remains
open. Two more converge passes the same day found five defects the baseline had not catalogued
and fixed them (the metadata sent at creation was dropped, a participant list sent with an
update was dropped, an update wrote any field it carried onto the row, a tool output submitted
over HTTP had no author, and the create route answered a refused participant list with a 500),
which adds 7 required mutants (M-CNV-23 to M-CNV-29). On 2026-12-22 the first run of the suite on a
MySQL server found that the second of two requests to delete a thread answered 500 (GAP-78), which
adds M-CNV-30. On 2026-12-23 the work on prompt caching ([016](../016-coding-agent/tasks.md), T114)
read how the history of a long thread reaches a model and found that the first message after an hour's
pause replaced it (GAP-89): INV-CNV-10 says what the copy in Redis is, with 3 test functions and
M-CNV10-01 to M-CNV10-06. The
method (read-only import of production code, strict expected failures for gaps, the
fragment-based kill list) is shared with every context and recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: FastAPI routers and SQLAlchemy 2 services in Core; Pydantic 2 schemas
from `projectdavid_common` (`threads_schema.py`, `messages_schema.py`, `scratchpads_schema.py`)

**Storage**: MySQL tables `threads`, `thread_participants`, `messages`, `scratchpads`
(`projectdavid_orm`); the suite uses one SQLite database per test bound to Core's
`SessionLocal`, with `messages.sequence_no` assigned on insert as MySQL does

**Testing**: pytest (`tests/invariants/test_conversation.py`, and `test_prompt_cache.py` for
INV-CNV-10, against a stand-in for Redis), strict xfail for gaps, the
required kill list (`python mutation/run_kill_list.py --context conversation`)

**Target Platform**: the Core API container

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in a few seconds; its 36 mutants in
about 75 seconds on 4 cores (one of them needs a MySQL server)

**Constraints**: the baseline made no edit under `apps/` or `packages/`; convergence tasks
change `apps/core` only where the maintainer approves (T008, 2026-12-11); offline; no secrets in tests

**Scale/Scope**: 2 aggregates (Thread with Message, Scratchpad), 10 invariants, 6 gaps and a share of GAP-78 (all closed), 5 side findings fixed

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | foreign thread and message ids answer like missing ones (GAP-10, owned by [002](../002-identity-access/spec.md), closed 2026-12-12: a participant, who can see the thread, is told 403 on a change; M-IAM-29 to M-IAM-33 guard it). Closed: GAP-01 (critical, 2026-12-11) a stranger's thread read answers the missing-thread 404; GAP-02 (high, 2026-12-12) a listing is the key's own and any other user id answers 404 |
| II Erasure fenced and durable | Passes | GAP-03 (high) closed 2026-12-12: every message that arrives over HTTP carries its caller's id, so erasure deletes exactly the erased user's messages |
| III Aggregates own their invariants | Passes | GAP-11 (medium) and GAP-12 (low) closed 2026-12-12: metadata updates persist and every detailed read reports the owner. The second pass closed the rest of "every accepted change is persisted": creation metadata and participant lists are stored, and an update writes only its three schema fields. GAP-89 (medium) closed 2026-12-23: the copy of a thread in Redis is the thread's own, whole or its end, and one message never stands for the conversation |
| IV Evidence append-only and verifiable | Not applicable | the context keeps no evidence records |
| V Secrets never leave, errors say nothing | Passes | no secret is handled; no finding |
| VI Outbound access policy-gated | Not applicable | no outbound access |
| VII One published language | Passes | no finding; schemas come from `projectdavid_common` |
| VIII Invariants are executable | Passes | 10 of 10 invariants proved, 36 of 36 mutants killed; INV-CNV-02 lost its mutation exemption when GAP-01's read check was added (M-CNV-12 to M-CNV-14); M-CNV-15 to M-CNV-22 guard the other four gaps, M-CNV-23 to M-CNV-29 the side findings, M-CNV-30 GAP-78 and M-CNV10-01 to M-CNV10-06 GAP-89 |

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
├── routers/threads_router.py              # GET /v1/threads/{id} (GAP-01), /user/{user_id}, _own_user_id (GAP-02), both closed; the create route lets the service's refusals through (T024)
├── routers/messages_router.py             # _push_to_redis: a new message joins the copy in Redis, if there is one (GAP-89)
├── routers/scratchpads_router.py
├── cache/message_cache.py                 # MessageCache: the copy of a thread that a Run's first call is made from; _kept (INV-CNV-10)
└── services/
    ├── threads_service.py                 # _assert_owner, _assert_reader, get_thread, create_thread and update_thread (GAP-11, T018 to T020), _resolve_participants, owner on reads (GAP-12)
    ├── message_service.py                 # _assert_thread_owner, attachments, create_message, the HTTP assistant route (GAP-03) and submit_tool_output (T021)
    └── scratchpad_resource_service.py     # _owned_thread
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py   # Thread, Message, Scratchpad
tests/invariants/test_conversation.py      # the proofs (new)
tests/invariants/test_prompt_cache.py      # the proofs of INV-CNV-10, beside those of INV-RUN-08 and INV-INF-18
tests/invariants/mutation/kill_list_prompt_cache.yaml   # M-CNV10-01 to M-CNV10-06 (T030)
tests/invariants/mutation/kill_list.yaml   # M-CNV-01 to M-CNV-11 (new), M-CNV-12 to M-CNV-14 (T008), M-CNV-15 to M-CNV-22 (T009 to T013), M-CNV-23 to M-CNV-29 (T018 to T021, T024)
apps/core/tests/unit/test_thread_read_authorisation.py   # Core's own unit tests for the read check (T008)
apps/core/tests/unit/test_thread_listing_authorisation.py   # ... for the listing check (T009)
apps/core/tests/unit/test_message_sender_attribution.py     # ... for the sender, tool outputs included (T010, T021)
apps/core/tests/unit/test_thread_metadata_and_owner_reads.py   # ... for metadata updates, owner reads and creation (T011 to T013)
apps/core/tests/unit/test_thread_participants_and_creation_metadata.py   # ... on a real SQLite session, for creation metadata, participant lists, the schema-only update and the create route (T018 to T020, T024)
```

The Core unit tests run in Core's CI with the rest of `apps/core/tests`, so these fixes are
also guarded where Core is built and released, not only by the invariant suite, which CI does
not run yet (001 task T042).

**Structure Decision**: the suite reads production code and never edits it; the context's tests
and mutants live in the shared suite under `tests/invariants/` so that one registry keeps every
context consistent. Fixes are made by convergence tasks in the production code itself.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
