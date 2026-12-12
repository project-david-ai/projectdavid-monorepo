# Implementation Plan: Training

**Branch**: `010-training` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/010-training/spec.md`

## Summary

Specify the Training bounded context as it exists on `dev` and make its rules executable: 2
aggregate invariants on TrainingJob, proved by 2 test functions and guarded by 2 required
mutants. The code keeps both rules today, so the context has no remediation tasks. The shared
method is recorded in [001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core's training service runs on Python 3.11 and
3.12

**Primary Dependencies**: the training API under `apps/core/src/api/training/`
(`routers/training_jobs_router.py`, `services/training_service.py`); schemas
`training_schema.py` from `projectdavid_common`

**Storage**: MySQL table `training_jobs` (with `datasets`, `fine_tuned_models`, `compute_nodes`);
the suite uses one SQLite database per test

**Testing**: pytest (`tests/invariants/test_training.py`), the required kill list
(`python mutation/run_kill_list.py --context training`)

**Target Platform**: the training API container and GPU workers

**Project Type**: web service (the training API of Core)

**Performance Goals**: the context's tests and its 2 mutants in seconds

**Constraints**: no edit under `apps/` or `packages/`; offline; no GPU

**Scale/Scope**: 1 aggregate, 2 invariants, no open gap

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-TRN-01 enforced, with 404 for foreign ids (the platform's convention since GAP-10 closed) |
| II Erasure fenced and durable | Passes | erasure refuses to complete while training artifacts remain ([002](../002-identity-access/spec.md)) |
| III Aggregates own their invariants | Passes | INV-TRN-02 enforced inside the training service |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Passes | the training services and worker answer an unexpected failure with fixed words and log the exception, and a dataset's validation messages stay for its owner: GAP-18 (INV-ARC-03, owned by [001](../001-platform-baseline/spec.md)) closed 2026-12-12 |
| VI Outbound access policy-gated | Not applicable | no tenant-chosen outbound access |
| VII One published language | Passes | no finding in this context |
| VIII Invariants are executable | Passes | 2 of 2 invariants proved, 2 of 2 mutants killed |

## Project Structure

### Documentation (this feature)

```text
specs/010-training/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # TrainingJob and its cancellation rules
├── contracts/
│   └── invariants.md        # generated: this context's invariants and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Source Code (repository root)

```text
apps/core/src/api/training/
├── routers/training_jobs_router.py      # POST /, GET, POST /{job_id}/cancel
└── services/training_service.py         # get_training_job, cancel_training_job, list_training_jobs
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py   # TrainingJob
tests/invariants/test_training.py        # the proofs (new)
tests/invariants/mutation/kill_list.yaml # M-TRN-01, M-TRN-02 (new)
```

**Structure Decision**: production code is read, never edited; the context's tests and mutants
live in the shared suite under `tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
