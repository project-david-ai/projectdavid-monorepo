# Implementation Plan: Run execution

**Branch**: `005-run-execution` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/005-run-execution/spec.md`

## Summary

Specify the Run execution bounded context as it exists on `dev` and make its rules executable:
7 aggregate invariants on Run and the process invariants PI-01 (quarantine-first admission),
PI-12 (evidence-preserving purge) and PI-13 (a turn with no reply and no tool call completes no
run), proved by 28 test functions and guarded by 70 required mutants. One invariant was only
partly kept (GAP-13); it became a remediation task and was closed in `apps/core` on 2026-12-12.
The first convergence pass over the context then found proofs that
let 20 plausible faults live (the other clocks and the failure text after a status change, the
run lists, the deadline, two purge guards), closed by T012 to T015, and the run engine's raw
exception text, which belongs to GAP-18 and was closed with it by T011. The second pass found seven more (run routes that did
not hand the caller's id to the service, the create route's key kind, the order of the
quarantine fence and the thread checks, the deadline on expiry), closed by T019 to T022. The
third pass corrected wording (T027 to T029). The fourth found a rule the code did not keep: the
status write let a finished run be set back to an active status while another run of its thread
was active, which admission refuses (T030, closed with a lock and a check in `update_run_status`,
two test functions and four mutants), and a requirement that over-stated who refuses a finished
run's cancellation (T031). The fifth, after GAP-18 was closed, found that the proofs of the
engine's three ways of failing a run (a failed provider stream, the guard around the
conversation, the turn limit) let seven plausible faults live, closed by T032 to T034 with two
test functions and six mutants of INV-ARC-03. A fix that followed (2026-12-13) gave the context
its third process invariant: a run that completed with `<think></think>` as the agent's message,
because the model had streamed reasoning and nothing else, showed that no invariant said when a
model turn finishes a run. PI-13 says it, GAP-19 records the defect and its closure (T037 to
T040), and eight test functions and 21 mutants guard it. The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: FastAPI router `runs_router.py`, SQLAlchemy 2 service
`runs_service.py`, the purge daemon `daemons/purge_expired_runs.py`; Pydantic 2 schemas and the
status vocabulary from `projectdavid_common` (`runs_schema.py`, `enums.py::StatusEnum`)

**Storage**: MySQL tables `runs` and `actions` (`projectdavid_orm`), read alongside the ledger
tables for purge; the suite uses one SQLite database per test bound to Core's `SessionLocal`

**Testing**: pytest (`tests/invariants/test_runs.py`, and `test_run_completion.py` for PI-13;
GAP-13 and GAP-19 are closed, so no strict xfail is left), the required kill list
(`python mutation/run_kill_list.py --context runs`)

**Target Platform**: the Core API container and its purge daemon

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in about twenty-five seconds; its 70 mutants in about
100 seconds on 4 cores

**Constraints**: the baseline made no edit under `apps/` or `packages/`; convergence tasks
change `apps/core` on the maintainer's request to close every gap (T008 and T011, 2026-12-12);
offline; no real inference provider

**Scale/Scope**: 1 aggregate (Run with Action), 10 invariants (7 aggregate, 3 process), 2 gaps
(closed: GAP-13 and GAP-19) and the run engine's share of GAP-18 (closed); the publisher of the
run status language

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-RUN-02 and INV-RUN-06 enforced, on the service and on every route; foreign run, thread and assistant ids answer like missing ones (GAP-10, owned by [002](../002-identity-access/spec.md), closed 2026-12-12) |
| II Erasure fenced and durable | Passes | PI-01 enforced: admission takes the quarantine fence first |
| III Aggregates own their invariants | Passes | INV-RUN-01 enforced at admission and when a finished run resumes; INV-RUN-04 enforced, for every status change and not only the common ones; GAP-13 (medium, a field patch wrote terminal timestamps without a status change) closed 2026-12-12; PI-13 enforced: a model turn with no reply and no tool call completes no run and saves nothing, the engine asks once more and then fails the run in fixed words (GAP-19, medium, closed 2026-12-13) |
| IV Evidence append-only and verifiable | Passes | PI-12 enforced: purge keeps every evidence-bearing run |
| V Secrets never leave, errors say nothing | Passes | the run engine stores a fixed text, or the words of a failure raised for the caller, in `Run.last_error` and streams the same in its error frame; the exception goes to the server log with the run id, the `failed` transition does not depend on writing the reason, and a refused transition does not stop the frame: GAP-18 (INV-ARC-03) closed 2026-12-12, tasks T011 and T032 to T034; the run list route and the creation of an action, which belong to this aggregate, answer an unexpected failure with a fixed message too (M-ARC03-24 and M-ARC03-25) |
| VI Outbound access policy-gated | Passes (not owned here) | runs drive the web reader; PI-06 is enforced since GAP-04 closed on 2026-12-11 in [009](../009-tool-integration/spec.md) |
| VII One published language | Passes here | the vocabulary is one `StatusEnum` (INV-ARC-02 in [001](../001-platform-baseline/spec.md)); the SDK's mismatch, GAP-09 in [012](../012-client-sdk/spec.md), was closed on 2026-12-12 |
| VIII Invariants are executable | Passes | 10 of 10 invariants proved, 70 of 70 mutants killed |

The baseline was allowed to fail principle III here because it described existing behaviour; the
failure was a gap with a task in [tasks.md](tasks.md), closed on 2026-12-12.

## Project Structure

### Documentation (this feature)

```text
specs/005-run-execution/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # Run, Action, the status machine, purge rules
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
├── routers/runs_router.py               # admin-only PUT /runs/{id}/status, PATCH /runs/{id}/fields,
│                                        # each route's hand-over of the caller's id (INV-RUN-06)
├── services/runs_service.py             # create_run, _apply_status_transition, cancel_run,
│                                        # update_run_status (the thread lock and the resume check,
│                                        # INV-RUN-01), update_run_fields,
│                                        # TERMINAL_TIMESTAMP_FIELDS (INV-RUN-04),
│                                        # list_runs, list_runs_by_assistant_id, _assert_owner
├── daemons/purge_expired_runs.py        # _batch_delete_runs (PI-12)
├── orchestration/engine/orchestrator_core.py  # process_conversation: the three places where the engine
│                                        # fails a run (a failed provider stream, the guard around
│                                        # the conversation, the turn limit), each through fail_run;
│                                        # _flag_empty_turn and the second try of an empty turn (PI-13)
├── orchestration/workers/base_workers/  # deepseek_base.py, qwen_base.py, default_base.py: save nothing
│                                        # and complete nothing when a turn is empty (PI-13)
└── utilities/safe_errors.py             # fail_run, public_text, SafeError and the fixed texts (GAP-18,
                                         # EMPTY_REPLY for GAP-19)
packages/common/src/projectdavid_common/schemas/enums.py     # StatusEnum
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py # Run, Action
tests/invariants/test_runs.py            # the proofs (new)
tests/invariants/test_error_text.py      # the engine's three ways of failing a run (INV-ARC-03, GAP-18)
tests/invariants/test_run_completion.py  # a turn with no reply and no tool call finishes nothing (PI-13, GAP-19)
tests/invariants/mutation/kill_list.yaml # M-RUN-01 to M-RUN-42, M-PI01-01 and 02, M-PI12-01 to 05 (new),
                                         # M-PI13-01 to 21; the engine's failure paths: M-ARC03-11 to 16
                                         # and 42 to 47
apps/core/tests/unit/test_run_field_patch_terminal_clocks.py   # a patch never writes a terminal clock (GAP-13)
apps/core/tests/unit/test_run_resume_beside_active_run.py      # a resume is refused beside an active run; lock order
apps/core/tests/unit/test_empty_turn.py                        # the three workers and the engine over reasoning-only, empty and
                                                               # white-space turns (PI-13, GAP-19)
```

**Structure Decision**: the baseline read the production code and never edited it; the
context's tests and mutants live in the shared suite under `tests/invariants/`. The Core unit
test file runs the same refusal against a stand-in session, so it also proves that nothing is
committed and that no session is opened for a refused patch. The resume test uses a file
database and records the statements of one resume: SQLite ignores row locks, but it shows which
statements lock, in which order, and that the check reads in a session of its own.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
