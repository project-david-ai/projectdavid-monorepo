# Implementation Plan: Conversation

**Branch**: `003-conversation` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/003-conversation/spec.md`

## Summary

Specify the Conversation bounded context as it exists on `dev` and make its rules executable:
today 11 aggregate invariants on Thread and Scratchpad, proved by 30 test functions and guarded
by 41 required mutants. At baseline four invariants were only partly kept or not kept at all; their 5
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
M-CNV10-01 to M-CNV10-06. On 2026-12-24 INV-CNV-11 followed (a reply outlasts a short fault of
the database), with M-CNV-31 to M-CNV-35. The
method (read-only import of production code, strict expected failures for gaps, the
fragment-based kill list) is shared with every context and recorded in
[001 research](../001-platform-baseline/research.md).

On 2026-12-26 a brownfield pass read the code again (`dev` at e0e16e4), described what the
artifacts had left out (the message, scratchpad and thread record routes, what deletion removes,
the thread purge) and found four shortfalls, proposed as GAP-151, GAP-153, GAP-155 and GAP-156
with INV-CNV-12 and INV-CNV-13; the work is Phase 13 of [tasks.md](tasks.md).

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

**Performance Goals**: the context's tests in a few seconds; its mutants in a couple of minutes
on 4 cores (36 took about 75 seconds; one needs a MySQL server). No goal was stated for the
size of a thread or of the message table; FR-014 now states that a thread's history costs by the
thread.

**Constraints**: the baseline made no edit under `apps/` or `packages/`; convergence tasks
change `apps/core` only where the maintainer approves (T008, 2026-12-11); offline; no secrets in tests

**Scale/Scope**: 2 aggregates (Thread with Message, Scratchpad), 11 invariants, 6 gaps and a share of GAP-78 (all closed), 5 side findings fixed, 4 gaps proposed on 2026-12-26 (open)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v8.0.0, from dev at e0e16e4 (2026-12-26).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | **Fails** | foreign thread and message ids answer like missing ones (GAP-10, owned by [002](../002-identity-access/spec.md), closed 2026-12-12; a participant, who can see the thread, is told 403 on a change; M-IAM-29 to M-IAM-33 guard it). Closed: GAP-01 (critical) and GAP-02 (high). Open: the participants of an erased owner's thread pass the owner check (GAP-151), and naming a user as a participant gives their email and name (GAP-154, in 002) |
| II Erasure fenced and durable | **Fails** | GAP-03 (high) closed 2026-12-12: every message that arrives over HTTP carries its caller's id. Open: the thread, message and scratchpad writes take no fence (GAP-157, in 002), and the engine's tool messages survive in a thread that an erasure keeps (GAP-159, in 002) |
| III Aggregates own their invariants | **Fails** | GAP-11, GAP-12 and GAP-89 closed: every accepted change of a thread is persisted and one message never stands for the conversation. Open: a deleted message stays in the history that models are sent (GAP-153), and the assistant message route drops fields it accepts (GAP-156) |
| IV Evidence append-only and verifiable | Not applicable | the context keeps no evidence records |
| V Secrets never leave, errors say nothing | Passes, one point | no secret is handled; the thread update logs the caller's metadata (task T040) |
| VI Outbound access policy-gated | Not applicable | no outbound access |
| VII One published language | Passes, one point | schemas come from `projectdavid_common`; `MessageCreate` allows list content that the store cannot keep (task T037) |
| VIII Invariants are executable | Passes | 11 of 11 catalogued invariants proved, 41 of 41 mutants killed; INV-CNV-02 lost its mutation exemption when GAP-01's read check was added (M-CNV-12 to M-CNV-14); M-CNV-15 to M-CNV-22 guard the other four gaps, M-CNV-23 to M-CNV-29 the side findings, M-CNV-30 GAP-78, M-CNV10-01 to M-CNV10-06 GAP-89 and M-CNV-31 to M-CNV-35 INV-CNV-11 |
| IX to XI | Not applicable | no untrusted code, agent loop or tool authority in this context |

The baseline may fail principles I to III here because it describes existing behaviour; each
failure is a gap with a task in [tasks.md](tasks.md). The failures of 2026-12-26 are tasks of
Phase 13.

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
├── cache/scratchpad_cache.py              # the working data of a scratchpad in Redis, with its lifetime
├── daemons/purge_orphaned_threads.py      # never-used and ownerless threads are removed
└── services/
    ├── threads_service.py                 # _assert_owner, _assert_reader, get_thread, create_thread and update_thread (GAP-11, T018 to T020), _resolve_participants, owner on reads (GAP-12), delete_thread
    ├── message_service.py                 # _assert_thread_owner, attachments, create_message, the HTTP assistant route (GAP-03) and submit_tool_output (T021), delete_message
    ├── scratchpad_service.py              # the scratchpad's resource and data plane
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
also guarded where Core is built and released, besides the invariant suite, which CI runs on
every change (job `invariants`).

**Structure Decision**: the suite reads production code and never edits it; the context's tests
and mutants live in the shared suite under `tests/invariants/` so that one registry keeps every
context consistent. Fixes are made by convergence tasks in the production code itself.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
