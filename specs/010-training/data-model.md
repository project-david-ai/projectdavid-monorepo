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

### FineTunedModel (root, table `fine_tuned_models`)

| Field | Meaning | Rule |
|---|---|---|
| `id`, `user_id` | identity and owner | resolved for inference only for the owner; anyone else is told what an unknown model is told (INV-TRN-03) |
| `training_job_id`, `base_model` | where it came from | |
| `hf_repo`, `storage_path`, `vllm_model_id` | where its weights are and how vLLM names it | |
| `status`, `is_active`, `node_id` | lifecycle and placement | |
| `created_at`, `updated_at`, `deleted_at` | clocks and soft deletion | |

An inference deployment (`inference_deployments`) that names it in `fine_tuned_model_id` serves
it. The resolver matches such a deployment by the model's id, its own id, its base model or the
base model's path, and uses it only for the model's owner, whichever matched (GAP-45, closed
2026-12-17).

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
| Inference accounting ([007](../007-inference-accounting/spec.md)) | Downstream: the OpenAI-compatible route serves a fine-tuned model to its owner only, through the shared resolver (INV-INF-13, INV-TRN-03) |

Related entities in the same service without catalogued invariants yet: Dataset, ComputeNode,
GPUAllocation, BaseModel, InferenceDeployment.
