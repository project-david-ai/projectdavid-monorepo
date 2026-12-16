# Feature Specification: Training

**Feature Branch**: `010-training`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Training bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

Training owns fine-tuning jobs: a tenant submits a job on a dataset and a base model, follows it,
and may cancel it; workers on GPU nodes run it and produce fine-tuned models. It takes the owner
from Identity and access ([002](../002-identity-access/spec.md)). Its rules are the invariants
`INV-TRN-01` and `INV-TRN-02` in [contracts/invariants.md](contracts/invariants.md), proved by
tests in `tests/invariants/test_training.py`. The code keeps both rules today, and it is the one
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

### Key Entities *(include if feature involves data)*

- **TrainingJob** (aggregate root): owner, dataset, base model, framework, configuration,
  status, lifecycle timestamps, metrics, output, compute node.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Both training invariants are proved by at least one test (2 test functions);
  checked by `test_registry.py`.
- **SC-002**: Both required training mutants are killed; checked by
  `python mutation/run_kill_list.py --context training`.
- **SC-003**: The context keeps zero open gaps.

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. The baseline did not edit it
  (AGENTS.md forbade edits under `apps/` until the cutover); since Core releases from this
  monorepo, changes land here (the legacy `projectdavid-core` repository is archived).
- Datasets, fine-tuned models, deployments and compute nodes share the training service but
  carry no catalogued invariant yet; they are candidates for a later amendment of this spec.
- The training application ships alone and authenticates a key by reading the shared database
  itself. It now applies the two fences that the main API applies: a key whose owner has an
  erasure receipt is refused like an invalid key, and a read-only key is refused for every method
  that changes anything, from its own small copy of the two rules (it imports nothing from the
  main API, and a proof compares the copies) ([015](../015-execution-authority/spec.md),
  INV-AUT-21, GAP-44). The invariants of this context are unchanged.
