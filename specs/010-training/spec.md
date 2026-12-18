# Feature Specification: Training

**Feature Branch**: `010-training`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Training bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

Training owns fine-tuning jobs: a tenant submits a job on a dataset and a base model, follows it,
and may cancel it; workers on GPU nodes run it and produce fine-tuned models, which only their
owner may use for inference. It takes the owner from Identity and access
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

### Edge Cases

- Erasure refuses to complete while the account still has datasets, training jobs or fine-tuned
  models whose external artifacts have no verified erasure acknowledgement
  ([002](../002-identity-access/data-model.md)).
- GPU workers, datasets on storage and model registries are infrastructure outside the suite.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (owner-only): A training job MUST be visible and cancellable only by its owner, and
  others MUST get 404. Invariant: INV-TRN-01.
- **FR-002** (cancellation): Cancellation MUST NOT rewrite a finished job and MUST be idempotent.
  Invariant: INV-TRN-02.
- **FR-003** (fine-tuned models): A fine-tuned model MUST be resolved for inference only for its
  owner, on the Run path, in the stateless mode and on the OpenAI-compatible route, and anyone
  else MUST be answered as for an unknown model. Invariant: INV-TRN-03 (enforced since 2026-12-17;
  was GAP-45).

### Key Entities *(include if feature involves data)*

- **TrainingJob** (aggregate root): owner, dataset, base model, framework, configuration,
  status, lifecycle timestamps, metrics, output, compute node.
- **FineTunedModel** (aggregate root): owner, the training job that produced it, base model,
  where its weights are, status; served through the inference deployments that name it.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 3 training invariants are proved by at least one test (3 test functions);
  checked by `test_registry.py`.
- **SC-002**: All 4 required training mutants are killed (M-TRN-01, M-TRN-02, M-TRN03-01 and
  M-TRN03-02); checked by `python mutation/run_kill_list.py --context training`.
- **SC-003**: The context keeps zero open gaps (GAP-45 closed on 2026-12-17).

## Assumptions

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
