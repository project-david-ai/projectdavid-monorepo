# Feature Specification: Training

**Feature Branch**: `010-training`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Training bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

**Updated**: 2026-12-26, reverse engineered again from `dev` at e0e16e4: datasets, the base-model
catalogue, inference deployments, the worker and the training application's routes are now
described (FR-004 to FR-013, User Stories 4 to 6). Where the code does not keep a rule, the rule
stands and a task of the convergence of that day names it ([tasks.md](tasks.md), Phase 4); none of
those findings is a registered gap yet.

Training owns fine-tuning jobs: a tenant submits a job on a dataset and a base model, follows it,
and may cancel it; workers on GPU nodes run it and produce fine-tuned models, which only their
owner may use for inference. The same application (the training API, its worker and the inference
worker) also holds a tenant's datasets, the administrator's catalogue of base models and the
inference deployments that serve models on the deployment's own GPUs. It takes the owner from
Identity and access
([002](../002-identity-access/spec.md)). Its rules are the invariants `INV-TRN-01` to
`INV-TRN-03` in [contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_training.py` and (INV-TRN-03) `tests/invariants/test_openai_compat.py`. The
code keeps every rule today (INV-TRN-03 since 2026-12-17, when GAP-45 was closed), and it is the one
context that answered 404 for another tenant's id from the start, the convention the platform
now follows everywhere (INV-IAM-08 in [002](../002-identity-access/spec.md), enforced since
2026-12-12).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - My training jobs are invisible to others (Priority: P1)

A tenant submits training jobs. Only the tenant sees and cancels them; anyone else gets the same
404 as for a job that does not exist.

**Why this priority**: training jobs reveal datasets, models and spend; a foreign cancel destroys
paid GPU time.

**Independent Test**: `cd tests/invariants && python -m pytest test_training.py -k
only_by_its_owner`.

**Acceptance Scenarios**:

1. **Given** A's training job, **When** B reads or cancels it, **Then** B gets 404 and the job is
   unchanged; B's listing is empty and A's listing shows the job (INV-TRN-01).

---

### User Story 2 - Cancelling never rewrites history (Priority: P2)

A tenant cancels a job. A finished job keeps its outcome, and cancelling twice is harmless.

**Why this priority**: a completed job rewritten as cancelled would hide a model that exists and
was paid for.

**Independent Test**: `cd tests/invariants && python -m pytest test_training.py -k
never_rewrites`.

**Acceptance Scenarios**:

1. **Given** a queued job, **When** it is cancelled, **Then** it is `cancelled`; **Given** an
   in-progress job, **Then** it is `cancelling` until its worker stops (INV-TRN-02).
2. **Given** a completed or failed job, **When** it is cancelled, **Then** its status is
   unchanged and it gets no cancellation time (INV-TRN-02).
3. **Given** any job, **When** it is cancelled a second time, **Then** the answer and the stored
   status are the same as after the first (INV-TRN-02).

---

### User Story 3 - Only I can use my fine-tuned model (Priority: P1)

A tenant's training job produces a fine-tuned model that is deployed for inference, possibly on a
deployment that other owners use too. Only its owner reaches it: by its id, through a Run, in the
stateless mode of the inference route and on the OpenAI-compatible route of
[016](../016-coding-agent/spec.md); anyone else is told what an unknown model is told.

**Why this priority**: a fine-tuned model holds what its owner trained it on; serving it to
another owner who has its id leaks that and spends the owner's GPU time.

**Independent Test**: `cd tests/invariants && python -m pytest test_openai_compat.py -k
fine_tuned`.

**Acceptance Scenarios**:

1. **Given** an owner's fine-tuned model with an active deployment, **When** its owner lists the
   models of the OpenAI-compatible route or asks for it there, by a Run or in the stateless mode,
   **Then** it is served by its deployment (INV-TRN-03).
2. **Given** the same model, **When** another owner asks for it on any of those paths, **Then** it
   is answered exactly like a model that does not exist and its deployment is not reached; a
   request for its base model's name does not reach that deployment either (INV-TRN-03; GAP-45,
   closed 2026-12-17).

### User Story 4 - My data trains only my models (Priority: P1)

A tenant uploads a file, registers it as a dataset and trains on it. No other tenant can register,
read, train on or delete that file through the training application.

**Why this priority**: a training file is the tenant's own data; whoever trains on it holds it.

**Independent Test**: two tenants; the second registers the first one's file id as a dataset and
is answered like for a file that does not exist, and nothing is read or changed
(`test_training.py`, INV-TRN-04).

**Acceptance Scenarios**:

1. **Given** A's file, **When** B registers a dataset over its id, **Then** B is answered 404 and
   the file is neither read nor changed (INV-TRN-04; GAP-210, closed 2026-12-26).
2. **Given** A's dataset, **When** B reads, prepares or deletes it, **Then** B gets 404
   (kept: every dataset lookup names the owner).

---

### User Story 5 - Only the operator changes what is served (Priority: P1)

The GPUs of the deployment are shared. Only an administrator changes which models they serve.

**Why this priority**: one tenant that can tear down or replace deployments takes the service from
every other.

**Independent Test**: every route of the training application, called without a key and with a
tenant's key (`test_training.py`, INV-TRN-05).

**Acceptance Scenarios**:

1. **Given** no key, **When** a route that changes a deployment is called, **Then** it answers 401
   and changes nothing (INV-TRN-05).
2. **Given** a tenant's key, **When** it calls a route that changes a deployment, **Then** it
   answers 403 and changes nothing (INV-TRN-05; GAP-211, closed 2026-12-26).

---

### User Story 6 - My training ends, and can be erased (Priority: P2)

A job or a dataset preparation always reaches an end, and an account that trained can be erased.

**Why this priority**: a job stuck forever blocks the dataset's deletion, and erasure is a legal
obligation.

**Independent Test**: stop the worker while a job runs (`test_training.py`, INV-TRN-06); erase an
account with a finished job (`test_training.py`, INV-TRN-07).

**Acceptance Scenarios**:

1. **Given** a job whose worker died, **When** a bounded time has passed, **Then** the job is in a
   final state (INV-TRN-06; GAP-219, closed 2026-12-26).
2. **Given** an account with finished jobs, datasets and models, **When** it is erased, **Then**
   the erasure completes and nothing of them stays (INV-TRN-07; GAP-213, closed 2026-12-26).

### Edge Cases

- An erasure answers 409 while a job or a preparation of the account is still at work (one that
  has been silent for five minutes is over), and while the API cannot reach the adapter directory
  (`SHARED_PATH`); the operator retries it. Soft-deleted datasets and models are erased too.
- A preparation runs as a task of the API process; if that process ends first, the sweeper of the
  next one fails the dataset after five minutes, and its owner prepares it again (INV-TRN-06).
- A cancel that arrives between the worker's check and its claim, or between the cancel's read and
  its write when the job ends, loses nothing: the change that finds another status reads again
  (INV-TRN-02).
- GPU workers, datasets on storage and model registries are infrastructure outside the suite.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (owner-only): A training job MUST be visible and cancellable only by its owner, and
  others MUST get 404. Invariant: INV-TRN-01.
- **FR-002** (cancellation): Cancellation MUST NOT rewrite a finished job and MUST be idempotent, and
  every change of a job's or a preparation's status MUST depend on the status that it leaves.
  Invariant: INV-TRN-02.
- **FR-003** (fine-tuned models): A fine-tuned model MUST be resolved for inference only for its
  owner, on the Run path, in the stateless mode and on the OpenAI-compatible route, and anyone
  else MUST be answered as for an unknown model. Invariant: INV-TRN-03 (enforced since 2026-12-17;
  was GAP-45).

FR-004 to FR-013 were reverse engineered from `dev` at e0e16e4. They have no catalogued invariant
yet; "not kept" names the task.

- **FR-004** (datasets): A dataset is registered over a file that its owner uploaded through the
  Files API, in the format `chatml`, `alpaca`, `sharegpt` or `jsonl`, and starts `pending`. Its
  owner starts its preparation, which reads the file from the storage backend that the file's
  record names, checks that every line is JSON with the field of its format (`messages`,
  `instruction`, `conversations`, nothing for `jsonl`), splits it into train and eval samples (a
  tenth to eval, one at least) and makes the dataset `active`, or `failed` with words for the owner.
  A dataset MUST name only a live file of its own owner, and nothing of training MUST read or delete
  another owner's file. Invariant: INV-TRN-04 (since 2026-12-26; was GAP-210).
- **FR-005** (dataset deletion): Deletion is soft unless `hard=true` is asked for, which removes the
  dataset row and marks its file for the purge daemons. Both are refused (409) while the dataset is
  `processing` or a `queued`, `in_progress` or `cancelling` job uses it.
- **FR-006** (job creation): A job needs an `active` dataset of its owner, a base model in the
  local Hugging Face cache and free disk space (otherwise a fixed 507; which path is short is only
  logged). Its configuration is resolved when it
  is created, from the deployment's `TRAINING_PROFILE` (`laptop` or `standard`) and the request's
  bounded overrides, and stored on the job. The job is pushed to the Redis list `training_jobs`; a
  push that fails makes the job `failed`.
- **FR-007** (job execution): A worker takes a queued job, downloads its dataset, runs the trainer
  as a subprocess with the stored configuration, writes its progress into `metrics`, and on success
  records an `active` fine-tuned model for the job's owner; a failure records a fixed message; a
  cancel stops the process group (SIGTERM, then SIGKILL after 30 seconds) and discards the partial
  output. Every change of a job's status MUST depend on the status that it leaves (INV-TRN-02; was
  GAP-212), and every job and preparation MUST reach a final state, also when its process dies
  (INV-TRN-06; was GAP-219): a claimed job and a preparation keep a heartbeat, the training API's
  sweeper ends what has been silent for five minutes and queues a job again whose message was lost.
- **FR-008** (base-model catalogue): Administrators register base models, by their Hugging Face id
  or by a path under the Model Hub root, and remove them; any authenticated user lists and reads
  them.
- **FR-009** (deployments): An administrator activates one deployment at a time (409 while one is
  `pending`, `active` or `cancelling`), updates it and takes it down; a teardown is reported
  `cancelled` only when Ray Serve no longer holds it and its GPU is free again. The inference
  worker's reconciler turns the rows into Ray Serve applications. Every route that changes a
  deployment MUST authenticate and require an administrator, the legacy `/v1/fine-tuned-models`
  routes included. Invariant: INV-TRN-05 (since 2026-12-26; was GAP-211).
- **FR-010** (erasure): An owner's erasure MUST stop their training and remove their jobs,
  datasets, fine-tuned models, deployments and adapter files, so that it can complete. Invariant:
  INV-TRN-07 (since 2026-12-26; was GAP-213).
- **FR-011** (bounds): What one tenant's training costs the shared service MUST be bounded: the size
  of a dataset, the work that its preparation does beside other requests, the number of queued jobs
  and the size of a page. A dataset file is at most 100 MiB (413 at registration) and 500,000
  records; an owner holds at most 10 unfinished jobs and 2 running preparations (429); a page is at
  most 200 rows. The operator may change the first four (`TRAINING_MAX_DATASET_BYTES`,
  `TRAINING_MAX_DATASET_RECORDS`, `TRAINING_MAX_UNFINISHED_JOBS`, `TRAINING_MAX_PREPARATIONS`).
  Invariant: INV-TRN-08 (since 2026-12-26). A list's `total` counts the caller's matching rows
  (INV-TRN-09).
- **FR-012** (deleted models): A fine-tuned model that its owner deleted MUST NOT be served:
  the deletion takes its deployments down, the resolver answers it like an unknown model and the
  model server cancels a deployment whose model is deleted. Invariant: INV-TRN-03.
- **FR-013** (the application): One instance of the training API is the master, by a Redis lease of
  30 seconds that it renews every 20; an instance that loses it stops. It authenticates platform
  keys itself, with the fences of the main API (INV-AUT-21, in
  [015](../015-execution-authority/spec.md)), and answers an unexpected failure with fixed words.

### Key Entities *(include if feature involves data)*

- **TrainingJob** (aggregate root): owner, dataset, base model, framework, configuration,
  status, lifecycle timestamps, metrics, output, compute node.
- **FineTunedModel** (aggregate root): owner, the training job that produced it, base model,
  where its weights are, status; served through the inference deployments that name it.
- **Dataset**, **BaseModel** and **InferenceDeployment**: rows of the same application without a
  catalogued invariant yet ([data-model.md](data-model.md)).

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 3 training invariants are proved by at least one test (3 test functions);
  checked by `test_registry.py`.
- **SC-002**: All 4 required training mutants are killed (M-TRN-01, M-TRN-02, M-TRN03-01 and
  M-TRN03-02); checked by `python mutation/run_kill_list.py --context training`.
- **SC-003**: The context keeps zero open gaps (GAP-45 closed on 2026-12-17). This counts
  registered gaps: the convergence of 2026-12-26 found one critical and four high defects that
  await registration ([tasks.md](tasks.md), Phase 4).

## Assumptions

- Since 2026-12-26 the behaviour specified is that of `dev` at e0e16e4 (FR-004 to FR-013).
- The training API, the training worker and the inference worker run in self-hosted stacks only
  (compose profiles `training` and `vllm`); the production deployment of this repository does not
  include them ([001 plan](../001-platform-baseline/plan.md)).
- A fine-tuned adapter is a directory under `SHARED_PATH`, which the worker writes and the
  inference worker reads directly; it is not in the storage backends of
  [018](../018-durable-object-storage/spec.md).
- The SDK calls the deployment routes (`client.deployments`), the registry, datasets, jobs and the
  legacy fine-tuned-model routes (`client.models.activate` and `deactivate`), which T009 keeps for
  administrators.
- The code on `dev` at 25af2f7 is the behaviour specified. The baseline did not edit it
  (AGENTS.md forbade edits under `apps/` until the cutover); since Core releases from this
  monorepo, changes land here (the legacy `projectdavid-core` repository is archived).
- Datasets, deployments and compute nodes share the training service but carry no catalogued
  invariant yet; they are candidates for a later amendment of this spec. Fine-tuned models carry
  one since 2026-12-17 (INV-TRN-03): the owner check sits in the resolver that every inference
  path shares, so the training service's own routes keep their checks and nothing in training
  changed.
- The training application ships alone and authenticates a key by reading the shared database
  itself. It now applies the two fences that the main API applies: a key whose owner has an
  erasure receipt is refused like an invalid key, and a read-only key is refused for every method
  that changes anything, from its own small copy of the two rules (it imports nothing from the
  main API, and a proof compares the copies) ([015](../015-execution-authority/spec.md),
  INV-AUT-21, GAP-44). The invariants of this context are unchanged.
