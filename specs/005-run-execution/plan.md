# Implementation Plan: Run execution

**Branch**: `005-run-execution` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/005-run-execution/spec.md`

## Summary

Specify the Run execution bounded context as it exists on `dev` and make its rules executable:
7 aggregate invariants on Run and the process invariants PI-01 (quarantine-first admission) and
PI-12 (evidence-preserving purge), proved by 14 test functions and guarded by 18 required
mutants. One invariant is only partly kept (GAP-13); it becomes a remediation task for the
legacy `projectdavid-core` repository. The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: FastAPI router `runs_router.py`, SQLAlchemy 2 service
`runs_service.py`, the purge daemon `daemons/purge_expired_runs.py`; Pydantic 2 schemas and the
status vocabulary from `projectdavid_common` (`runs_schema.py`, `enums.py::StatusEnum`)

**Storage**: MySQL tables `runs` and `actions` (`projectdavid_orm`), read alongside the ledger
tables for purge; the suite uses one SQLite database per test bound to Core's `SessionLocal`

**Testing**: pytest (`tests/invariants/test_runs.py`), strict xfail for GAP-13, the required kill
list (`python mutation/run_kill_list.py --context runs`)

**Target Platform**: the Core API container and its purge daemon

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in a few seconds; its 18 mutants in well under a
minute on 4 cores

**Constraints**: no edit under `apps/` or `packages/`; offline; no real inference provider

**Scale/Scope**: 1 aggregate (Run with Action), 9 invariants (7 aggregate, 2 process), 1 gap;
the publisher of the run status language

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes, with a platform gap | INV-RUN-02 and INV-RUN-06 enforced; foreign run ids answer 403 (GAP-10, owned by [002](../002-identity-access/spec.md)) |
| II Erasure fenced and durable | Passes | PI-01 enforced: admission takes the quarantine fence first |
| III Aggregates own their invariants | Fails partly | GAP-13 (medium): a field patch writes terminal timestamps without a status change |
| IV Evidence append-only and verifiable | Passes | PI-12 enforced: purge keeps every evidence-bearing run |
| V Secrets never leave, errors say nothing | Passes | no finding in this context |
| VI Outbound access policy-gated | Passes (not owned here) | runs drive the web reader; PI-06 is enforced since GAP-04 closed on 2026-12-11 in [009](../009-tool-integration/spec.md) |
| VII One published language | Passes here | the vocabulary is one `StatusEnum` (INV-ARC-02 in [001](../001-platform-baseline/spec.md)); the SDK's mismatch, GAP-09 in [012](../012-client-sdk/spec.md), was closed on 2026-12-12 |
| VIII Invariants are executable | Passes | 9 of 9 invariants proved, 18 of 18 mutants killed |

The baseline may fail principle III here because it describes existing behaviour; the failure
is a gap with a task in [tasks.md](tasks.md).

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
├── routers/runs_router.py               # admin-only PUT /runs/{id}/status, PATCH /runs/{id}/fields
├── services/runs_service.py             # create_run, _apply_status_transition, cancel_run,
│                                        # update_run_fields (GAP-13), _assert_owner
└── daemons/purge_expired_runs.py        # _batch_delete_runs (PI-12)
packages/common/src/projectdavid_common/schemas/enums.py     # StatusEnum
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py # Run, Action
tests/invariants/test_runs.py            # the proofs (new)
tests/invariants/mutation/kill_list.yaml # M-RUN-01 to M-RUN-14, M-PI01-01, M-PI12-01 to 03 (new)
```

**Structure Decision**: production code is read, never edited; the context's tests and mutants
live in the shared suite under `tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
