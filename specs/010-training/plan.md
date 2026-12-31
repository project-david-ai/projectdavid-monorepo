# Implementation Plan: Training

**Branch**: `010-training` | **Date**: 2026-12-10, updated 2026-12-26 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/010-training/spec.md`

## Summary

Specify the Training bounded context as it exists on `dev` and make its rules executable: 11
aggregate invariants, proved by 36 test functions and guarded by 65 required mutants. The baseline
found INV-TRN-01 and -02 kept; GAP-45 (INV-TRN-03) closed on 2026-12-17. The pass of 2026-12-26
described the rest of the training application (FR-004 to FR-013, reverse engineered from `dev` at
e0e16e4), and its convergence tasks (Phase 4 of [tasks.md](tasks.md)) were done the same day. The
shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 (the training image); the suite runs Core on 3.11 and 3.12

**Primary Dependencies**: the training application under `apps/core/src/api/training/` (FastAPI
routers and services; `worker.py`, which runs a trainer as a subprocess; `inference_worker.py`,
which heads a Ray cluster and serves vLLM through Ray Serve); `training_schema.py` from
`projectdavid_common`; `projectdavid_orm`; the storage backends of `projectdavid_services`. The
training image pins the ORM, the common package and `bcrypt` of the API image, whose database it
shares ([015](../015-execution-authority/tasks.md) T043)

**Storage**: MySQL tables `training_jobs`, `datasets`, `fine_tuned_models`, `base_models`,
`inference_deployments` (and the legacy `compute_nodes`, `gpu_allocations`); Redis (the job queue,
cancel keys and the master lease); the storage backends for dataset files; `SHARED_PATH` for adapter
weights; the suite uses one SQLite database per test

**Testing**: pytest (`tests/invariants/test_training.py`; `test_openai_compat.py` for INV-TRN-03),
the required kill list (`python mutation/run_kill_list.py --context training`)

**Target Platform**: self-hosted compose stacks, the profiles `training` (worker) and `vllm` or
`training` (API and inference worker); not part of this repository's production deployment

**Project Type**: web service (the training API of Core) and two workers

**Performance Goals**: the context's tests in under a minute

**Constraints**: the suite is offline and needs no GPU

**Scale/Scope**: 4 catalogued aggregates, 11 invariants, no open gap

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v8.0.0, and v8.3.0 on 2026-12-30.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | jobs, datasets and models are their owner's alone, foreign ids answer 404 (INV-TRN-01, -04, -09); serving is changed by an administrator only (INV-TRN-05) |
| II Erasure fenced and durable | Passes | erasure stops the account's training, waits for it and removes its rows and adapters (INV-TRN-07) |
| III Aggregates own their invariants, final states stay final | Passes | status changes are conditional (INV-TRN-02), every job and preparation ends (INV-TRN-06), one deployment at a time (INV-TRN-10) |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Passes | unexpected failures and the disk preflight answer fixed words (INV-ARC-03); no shipped configuration hands `LOG_LEVEL` to the training application or its worker, so both log at INFO |
| VI Outbound access policy-gated | Not applicable | no tenant-chosen outbound access |
| VII One published language | Passes | no finding in this pass |
| VIII Invariants are executable | Passes | 11 of 11 invariants proved, 65 of 65 mutants killed |
| XI Every route authenticates | Passes | every route that is not on the closed list of open routes authenticates (INV-TRN-05) |

Principles IX and X do not apply: a tenant supplies data, not code, and training is no Agent Run.

## Project Structure

### Documentation (this feature)

```text
specs/010-training/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # aggregates, the other tables, status changes and keys
├── contracts/
│   └── invariants.md        # generated: this context's invariants and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks and the convergence of 2026-12-26
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Routes

The training API mounts these under `/v1` (the stack's gateway forwards them to port 9001 of
`training-api`):

| Routes | Who |
|---|---|
| `POST/GET /datasets`, `GET /datasets/{id}`, `POST /datasets/{id}/prepare`, `DELETE /datasets/{id}?hard=` | any authenticated owner (read-only keys may only read) |
| `POST/GET /training-jobs`, `GET /training-jobs/{id}`, `POST /training-jobs/{id}/cancel`, `GET /training-jobs/queue/peek` | the owner |
| `/registry/base-models` (register by id or local path, remove; list, get) | writes: administrator; reads: any authenticated user |
| `/deployments` (activate, update, list, runtime capabilities, take down) | administrator |
| `/fine-tuned-models` (deprecated: list, get, delete, activate, deactivate) | owner reads and deletes; activation and deactivation: administrator (INV-TRN-05) |

The API answers no `DELETE` for a training job.

### Source Code (repository root)

```text
apps/core/src/api/training/
├── app.py                  # application, master lease, error handling
├── dependencies.py         # platform keys, erasure and read-only fences (INV-AUT-21)
├── routers/                # datasets, training_jobs, registry, deployments, fine_tuned_models
├── services/               # training, dataset, deployment, model_registry, registry, lease,
│                           #   job_state, liveness, activation, artifacts, limits
├── worker.py               # the job consumer and trainer subprocess
└── inference_worker.py     # Ray head, reconciler and vLLM deployments
apps/core/docker/{training,inference}/    # the two images
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py   # the tables
tests/invariants/test_training.py        # INV-TRN-01 and 02
tests/invariants/test_openai_compat.py   # INV-TRN-03
tests/invariants/mutation/kill_list.yaml # M-TRN-01, M-TRN-02, M-TRN03-01, M-TRN03-02
```

**Structure Decision**: the context's tests and mutants live in the shared suite under
`tests/invariants/`; the code is changed in this monorepo (the convergence tasks).

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking). The violations above are open
work, not accepted designs.
