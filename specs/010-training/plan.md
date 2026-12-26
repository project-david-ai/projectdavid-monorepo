# Implementation Plan: Training

**Branch**: `010-training` | **Date**: 2026-12-10, updated 2026-12-26 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/010-training/spec.md`

## Summary

Specify the Training bounded context as it exists on `dev` and make its rules executable: 3
aggregate invariants (two on TrainingJob, one on FineTunedModel), proved by 3 test functions and
guarded by 4 required mutants. The baseline found the first two kept; GAP-45 (the third) closed on
2026-12-17. The pass of 2026-12-26 described the rest of the training application (FR-004 to
FR-013, reverse engineered from `dev` at e0e16e4) and appended its convergence tasks (Phase 4 of
[tasks.md](tasks.md)). The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 (the training image); the suite runs Core on 3.11 and 3.12

**Primary Dependencies**: the training application under `apps/core/src/api/training/` (FastAPI
routers and services; `worker.py`, which runs a trainer as a subprocess; `inference_worker.py`,
which heads a Ray cluster and serves vLLM through Ray Serve); `training_schema.py` from
`projectdavid_common`; `projectdavid_orm`; the storage backends of `projectdavid_services`. The
training image installs the shared packages without pins, so it resolves an older ORM than the
repository ([015](../015-execution-authority/tasks.md) T043 holds that decision)

**Storage**: MySQL tables `training_jobs`, `datasets`, `fine_tuned_models`, `base_models`,
`inference_deployments` (and the legacy `compute_nodes`, `gpu_allocations`); Redis (the job queue,
cancel keys and the master lease); the storage backends for dataset files; `SHARED_PATH` for adapter
weights; the suite uses one SQLite database per test

**Testing**: pytest (`tests/invariants/test_training.py`; `test_openai_compat.py` for INV-TRN-03),
the required kill list (`python mutation/run_kill_list.py --context training`)

**Target Platform**: self-hosted compose stacks, the profiles `training` (worker) and `vllm` or
`training` (API and inference worker); not part of this repository's production deployment

**Project Type**: web service (the training API of Core) and two workers

**Performance Goals**: the context's tests and its 4 mutants in seconds

**Constraints**: the suite is offline and needs no GPU

**Scale/Scope**: 2 catalogued aggregates, 3 invariants, no registered open gap; 11 convergence tasks

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v8.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Fails | jobs keep it (INV-TRN-01, 404 for foreign ids); a dataset can name another tenant's file (T008); two legacy routes that take down deployments need no key, and others reach every tenant's (T009) |
| II Erasure fenced and durable | Fails | erasure refuses to complete while training rows remain, and nothing removes them (T012) |
| III Aggregates own their invariants, final states stay final | Fails | a job's status changes are not conditional on the status they leave (T010), and a job or a dataset can stay unfinished for ever (T011) |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Partial | unexpected failures are answered with fixed words (GAP-18, INV-ARC-03); the disk preflight's 507 names server paths and free space (T015) |
| VI Outbound access policy-gated | Not applicable | no tenant-chosen outbound access |
| VII One published language | Passes | no finding in this pass |
| VIII Invariants are executable | Partial | 3 of 3 catalogued invariants proved, 4 of 4 mutants killed; FR-004 to FR-013 have no catalogued invariant |
| XI Every route authenticates | Fails | two deactivation routes authenticate nobody and are on no closed list of open routes (T009) |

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
| `/fine-tuned-models` (deprecated: list, get, delete, activate, deactivate) | owner reads and deletes; activation any authenticated user; two deactivations no key at all (T009) |

The API answers no `DELETE` for a training job.

### Source Code (repository root)

```text
apps/core/src/api/training/
├── app.py                  # application, master lease, error handling
├── dependencies.py         # platform keys, erasure and read-only fences (INV-AUT-21)
├── routers/                # datasets, training_jobs, registry, deployments, fine_tuned_models
├── services/               # training, dataset, deployment, model_registry, registry, lease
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
