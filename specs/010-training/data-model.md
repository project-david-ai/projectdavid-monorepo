# Data model: Training

Reverse-engineered from `packages/orm` (`models.py`), `packages/common` (`training_schema.py`)
and Core's `training/services/training_service.py`. Invariant ids refer to
[contracts/invariants.md](contracts/invariants.md).

## Aggregates

### TrainingJob (root, table `training_jobs`)

| Field | Meaning | Rule |
|---|---|---|
| `id`, `user_id` | identity and owner | visible and cancellable only by the owner; others get 404 (INV-TRN-01) |
| `dataset_id`, `base_model`, `framework`, `config` | what to train | |
| `status` | `queued`, `in_progress`, `cancelling`, `cancelled`, `completed`, `failed` | cancellation never rewrites `completed` or `failed` (INV-TRN-02) |
| `started_at`, `completed_at`, `failed_at`, `cancelled_at` | lifecycle clocks | a finished job never gets `cancelled_at` (INV-TRN-02) |
| `last_error`, `metrics`, `output_path`, `node_id` | results and placement | `last_error` holds a fixed message, never the text of an exception (INV-ARC-03; GAP-18 closed 2026-12-12) |
| `created_at`, `updated_at`, `deleted_at` | clocks and soft deletion | |

## Cancellation

| Status before | After `cancel_training_job` |
|---|---|
| `queued` | `cancelled` |
| `in_progress` | `cancelling` (the worker stops the job) |
| `cancelling`, `cancelled` | unchanged (idempotent) |
| `completed`, `failed` | unchanged, no `cancelled_at` |

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Identity and access ([002](../002-identity-access/spec.md)) | Upstream: owner; erasure refuses to complete while datasets, jobs or fine-tuned models remain |
| Knowledge ([008](../008-knowledge/spec.md)) | Datasets may reference uploaded files |

Related entities in the same service without catalogued invariants yet: Dataset, FineTunedModel,
ComputeNode, GPUAllocation, BaseModel, InferenceDeployment.
