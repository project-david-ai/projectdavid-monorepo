# Data model: Training

Reverse-engineered from `packages/orm` (`models.py`), `packages/common` (`training_schema.py`)
and Core's `training/services/training_service.py`; the sections on datasets, the base-model
catalogue, deployments, status changes and Redis keys were reverse engineered from `dev` at e0e16e4
(2026-12-26). Invariant ids refer to [contracts/invariants.md](contracts/invariants.md). A task id
(GAP…) names a closed finding ([tasks.md](tasks.md)).

## Aggregates

### TrainingJob (root, table `training_jobs`)

| Field | Meaning | Rule |
|---|---|---|
| `id`, `user_id` | identity and owner | visible and cancellable only by the owner; others get 404 (INV-TRN-01) |
| `dataset_id`, `base_model`, `framework`, `config` | what to train | the dataset is the owner's and `active` at creation (INV-TRN-11); `config` holds the resolved execution plan, not the request |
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
| `created_at`, `updated_at`, `deleted_at` | clocks and soft deletion | a soft-deleted model is not served (INV-TRN-03) |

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

The cancel changes the status only from the status it read: when a worker changed it in between,
the cancel reads again and answers with what is stored (INV-TRN-02).

## Status changes of a job

| From | To | Who | When |
|---|---|---|---|
| (new) | `queued` | API | the job is created and pushed to `training_jobs` |
| `queued` | `failed` | API | the push fails |
| `queued`, `in_progress` | `cancelled`, `cancelling` | API | the owner cancels (table above) |
| `queued` | `in_progress` | worker | it takes the message and claims the job; `output_path` names where it writes |
| `in_progress` | `completed` | worker | the trainer exits 0; the fine-tuned model is recorded in the same transaction |
| `in_progress` | `failed` | worker | any error; `last_error` holds fixed words |
| `cancelling` | `cancelled` | worker | it stops the process group and discards what it wrote |

Every change is one conditional update on the status it leaves (`services/job_state.py`,
INV-TRN-02), a preparation's too (`pending` or `failed` to `processing`, `processing` to `active`
or `failed`): a message delivered again finds a job that is not `queued` and does nothing.
The worker and the preparation touch `updated_at` every 30 seconds; the training API's sweeper
moves a job in progress silent for five minutes to `failed`, a cancelling one to `cancelled` and a
preparation to `failed`, and queues a queued job again whose message is not in the queue
(INV-TRN-06). No route deletes a job; the account's erasure removes its jobs, models, datasets
and deployments once nothing works for it (INV-TRN-07).

## Other tables of the training application

### Dataset (root, table `datasets`)

A dataset is its owner's alone (INV-TRN-09), its preparation is bounded (INV-TRN-08) and it is not
deleted while it is in use (INV-TRN-11).

| Field | Meaning | Rule |
|---|---|---|
| `id`, `user_id`, `name`, `description` | identity and owner | every route looks a dataset up by id and owner |
| `format` | `chatml`, `alpaca`, `sharegpt` or `jsonl` | decides the field every line needs |
| `file_id` | the uploaded file that holds the data | a live file of the same owner; nothing else is read or changed (INV-TRN-04) |
| `storage_path`, `train_samples`, `eval_samples`, `config` | result of the preparation | the split is a tenth to eval, one at least |
| `status` | `pending`, `processing`, `active`, `failed` | only an `active` dataset trains |
| `created_at`, `updated_at`, `deleted_at` | clocks and soft deletion | deletion is refused while `processing` or used by a `queued`, `in_progress` or `cancelling` job |

### BaseModel (table `base_models`)

`id` (a Hugging Face id or a path under the Model Hub root), `name`, `family`, `parameter_count`,
`is_multimodal`, `endpoint`, `created_at`. Written only by administrators, read by any
authenticated user. It has no owner.

### InferenceDeployment (root, table `inference_deployments`)

Only an administrator changes what is served (INV-TRN-05).

| Field | Meaning | Rule |
|---|---|---|
| `id`, `node_id`, `internal_hostname`, `port` | where it is served | |
| `base_model_id`, `fine_tuned_model_id` | what is served | a fine-tuned deployment is resolved for its owner only (INV-TRN-03) |
| `status` | `pending`, `active`, `failed`, `cancelling`, `cancelled` | `active` means Ray Serve reports the application `RUNNING` |
| `tensor_parallel_size`, engine and vision settings | how vLLM loads it | null falls back to the worker's environment defaults |
| `last_seen`, `current_throughput` | liveness | |

An administrator creates a row as `pending`. The inference worker's reconciler turns `pending` rows
into Ray Serve applications and `active` ones back to `pending` when their application is gone, and
marks a `cancelling` row `cancelled` only when Ray Serve no longer holds it and its GPU is free. At
most one row is `pending`, `active` or `cancelling` at an activation, which holds the base models'
rows while it checks and inserts (INV-TRN-10). The reconciler also cancels the deployment of a model
that is deleted (INV-TRN-03).

## Redis keys and files

| Key or path | Holds | Notes |
|---|---|---|
| `training_jobs` (list) | `{job_id, user_id, target_node}` | the worker pops the message before it claims the job; a lost message is queued again by the sweeper (INV-TRN-06) |
| `cancel:job:{id}` | a cancel request | expires after an hour |
| `cluster:active_training_api` | the master lease of the training API | 30 seconds, renewed every 20 (FR-013) |
| storage backend (`FileStorage` rows) | dataset files | read through the backend that the file's record names |
| `SHARED_PATH/models/…` | adapter weights | written by the training worker, read by the inference worker, removed by the account's erasure (INV-TRN-07) |

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Identity and access ([002](../002-identity-access/spec.md)) | Upstream: owner; its quarantine stops the account's jobs and deployments, and its erasure waits for them and removes the training rows and adapters (INV-TRN-07) |
| Knowledge ([008](../008-knowledge/spec.md)) | A dataset names a file that its owner uploaded through the Files API (INV-TRN-04) |
| Inference accounting ([007](../007-inference-accounting/spec.md)) | Downstream: the OpenAI-compatible route serves a fine-tuned model to its owner only, through the shared resolver (INV-INF-13, INV-TRN-03) |

Related entities without catalogued invariants yet: BaseModel
(above), and the legacy ComputeNode and GPUAllocation, which Ray's own scheduling replaced.
