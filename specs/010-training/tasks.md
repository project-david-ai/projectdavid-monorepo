# Tasks: Training

**Input**: Design documents from `/specs/010-training/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 3
(Convergence) closes GAP-45, which the design of the coding agent
([016](../016-coding-agent/research.md), E34) found and its phase 1 closed. Phase 4 is the
convergence of 2026-12-26 over `dev` at e0e16e4; the gap ids it gives are proposals that are not
registered yet.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US3)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-TRN-01 and INV-TRN-02 under context `training` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove owner-only visibility and cancellation with 404 for others (INV-TRN-01) in `tests/invariants/test_training.py`
- [X] T003 [P] [US2] Prove that cancellation never rewrites a finished job and is idempotent (INV-TRN-02) in `tests/invariants/test_training.py`
- [X] T004 Required mutants M-TRN-01 and M-TRN-02 in `tests/invariants/mutation/kill_list.yaml`
- [X] T005 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 2 invariants proved by 2 test functions, 2 of 2 mutants killed, no gap.

## Phase 2: Extend the catalogue (optional)

- [ ] T006 [P] Catalogue owner-scoping rules for datasets and fine-tuned models, with tests and mutants, if the maintainers want them covered (no gap is known today)

## Dependencies and execution order

- Phase 1 is complete; T006 is optional and independent; T007 is done.
- Phase 4: T008 and T009 first (they are independent). T010 before T011, and T011 before T012,
  because erasure needs jobs that can be stopped and that end. T013 to T018 are independent.
  T006's remark that no gap is known predates Phase 4 (T008 is one).

## Phase 3: Convergence

- [X] T007 [US3] GAP-45 (medium): resolve a fine-tuned model for inference only for its owner, in the resolver that the Run path, the stateless mode and the OpenAI-compatible route share; catalogue INV-TRN-03 (aggregate FineTunedModel) with its proof in `tests/invariants/test_openai_compat.py` and the required mutants M-TRN03-01 and M-TRN03-02 [done in `apps/core`, 2026-12-17: `usable_by` in `services/inference_resolver.py`; every lookup of the resolver names the owner, and the stateless mode refuses an id that resolves nowhere instead of sending it to the configured server] (016: T014, T015; 001: T084)

**Checkpoint (2026-12-17)**: 3 invariants proved by 3 test functions, 4 of 4 mutants killed,
GAP-45 closed, no gap open.

## Phase 4: Convergence (2026-12-26)

Found against `dev` at e0e16e4 by the reverse engineering of that day. "Verified" says how.

- [X] T008 CRITICAL [US4] A dataset can be registered over another tenant's file, which is then read, trained on and deleted for the second tenant: `create` takes any `file_id`, `_run_preparation` and the worker read the `FileStorage` rows of that id, and `_hard_delete` marks the file deleted, none of them naming the owner (`apps/core/src/api/training/services/dataset_service.py:124-165`, `:281-310`, `:358-381`; `worker.py:261-262`). Done when: a dataset is registered only over a live file of the caller (404 otherwise), preparation, training and hard deletion read and touch only a file of the dataset's owner, rows that name another owner's file are refused, and a two-tenant test with a planted fault proves it (FR-004, proposed INV-TRN-04, proposed GAP-210). Verified: probe (the second tenant registered the first one's file, its preparation read it, and its hard delete marked it deleted). [done 2026-12-26: `owned_file` and `dataset_storage` in `services/dataset_service.py`; INV-TRN-04, GAP-210 closed, mutants M-TRN04-01 to 04]
- [X] T009 HIGH [US5] Anyone can take down or replace what is served, through the deprecated `/v1/fine-tuned-models` routes: `POST /{model_id}/deactivate` and `POST /base/{base_model_id}/deactivate` authenticate nobody; `activate`, `base/{id}/activate` and `deactivate-all` ask for any key; an activation takes another tenant's model; and `deactivate_all_models` deletes every `InferenceDeployment` with a node, whoever owns it (`apps/core/src/api/training/routers/fine_tuned_models_router.py:64-165`; `services/model_registry_service.py:250-300`). The gateway of the shipped stack forwards these routes. Also remove the unused `services/fine_tuned_models_router.py`. Done when: every route of the training application that changes a deployment answers 401 without a key and 403 to a tenant (or is removed), no path deletes a deployment the caller was not allowed to take down, the SDK's `client.models.activate` and `deactivate` keep working for an administrator, and a test that walks the application's routes finds them by itself (FR-009, proposed INV-TRN-05, proposed GAP-211). Verified: probe (anonymous teardown of a model and of a base deployment answered 200; a tenant's `deactivate-all` removed every tenant's deployment) and a probe of the shipped gateway configuration (the paths reach the API unchanged). [done 2026-12-26: the legacy lifecycle routes require an administrator (`get_admin_user_id`) and are kept; the unused `services/fine_tuned_models_router.py` is removed; INV-TRN-05, GAP-211 closed, mutants M-TRN05-01 to 04]
- [X] T010 HIGH [US2] A job's status changes are not conditional on the status they leave: the worker checks only for a cancel and then writes `in_progress`, and writes `completed` or `failed` without looking; `cancel_training_job` reads and then writes. A cancel answered `cancelled` can end as `completed` with a model; a job that ends between the cancel's read and write stays `cancelling` for ever and blocks its dataset's deletion; a message delivered twice runs a finished job again; and the worker takes the model's owner from the queue message rather than the job row (`apps/core/src/api/training/worker.py:232-253`, `:446-476`; `services/training_service.py:254-350`). Done when: each change is a conditional update on the status it leaves (claim only from `queued`, finish only from `in_progress`, `cancelling` only where `in_progress`), a claim that loses does nothing, the owner comes from the job row, and tests for the interleavings and a planted fault prove it (INV-TRN-02, proposed GAP-212). Verified: probe (both interleavings, on SQLite); the redelivery and owner points by reading. [done 2026-12-26: `services/job_state.py::move` makes every status change conditional; the owner is the job row's; INV-TRN-02 restated, GAP-212 closed, mutants M-TRN02-01 to 05]
- [X] T011 HIGH [US6] A job or a preparation whose process dies stays unfinished for ever: the worker pops the message before it runs the job and nothing reaps a job left `in_progress`; its failure handler commits without a rollback; `prepare` starts a task of the API process whose end nothing watches, and the dataset stays `processing`, which cannot be deleted (`apps/core/src/api/training/worker.py:464-476`, `:493-503`; `services/dataset_service.py:322-350`). Done when: a claimed job and a preparation carry a heartbeat or lease, a sweeper moves those that stopped to `failed` (or `queued` once) within a stated time, a queue message is not lost with its worker, and a test that stops the worker proves it (FR-007, proposed INV-TRN-06, proposed GAP-219). Verified: by reading. [done 2026-12-26: `services/liveness.py` (heartbeat and sweeper, run by the training API), `services/artifacts.py`; a stopped job is failed, not requeued; INV-TRN-06, GAP-219 closed, mutants M-TRN06-01 to 05]
- [X] T012 HIGH [US6] An account that ever trained cannot be erased: erasure refuses while any `datasets`, `training_jobs` or `fine_tuned_models` row of the user remains, soft-deleted rows included, no route deletes a job or removes a model's record, and quarantine stops neither jobs nor deployments, so a running job can still produce an active model for a quarantined account (`apps/core/src/api/entities_api/services/account_erasure.py:272-285`; `apps/core/src/api/training/worker.py:446-462`). Done when: erasure cancels and waits for the owner's jobs, takes down their deployments, removes adapter directories and checkpoints, dataset files, jobs, datasets and models, then completes; a test erases an account with each kind of row and finds nothing of it left (FR-010, PI-02, proposed GAP-213). The erasure path belongs to Identity and access ([002](../002-identity-access/spec.md)); this task is the training part of it. Verified: probe (erasure of an account with a finished job, a soft-deleted dataset or a soft-deleted model answered 409; without training history 204). [done 2026-12-26: `services/training_erasure.py` (entities API) stops the account's jobs and deployments at the quarantine, waits for them and removes adapters and rows; the trainer works in a per-run directory that is removed; INV-TRN-07, GAP-213 closed, mutants M-TRN07-01 to 10]
- [ ] T013 MEDIUM [US4] One tenant can stall or exhaust the shared training service: no limit on a dataset's size beyond the gateway's 500 MB body; the split runs on the event loop that also renews the master lease, so a large file stops every request and, past 30 seconds, ends the process (`os._exit`) and leaves the dataset `processing`; no limit on queued jobs per owner; `limit` of the lists is unbounded; shutdown deletes the lease even when another instance holds it (`apps/core/src/api/training/services/dataset_service.py:50-90`, `:403`; `app.py:29-85`; `services/training_service.py:230-250`). Done when: stated limits for dataset bytes and records, queued jobs per owner and page size are refused beyond; the split runs off the loop; the lease is released only when held; tests prove each (FR-011). Verified: probe (splitting 105 MB, 1.19 million records, took 5.9 s on the loop); the rest by reading.
- [ ] T014 MEDIUM [US5] A deleted fine-tuned model is still served: soft deletion leaves its deployment rows, and neither the resolver nor the reconciler looks at `deleted_at` (`apps/core/src/api/training/services/model_registry_service.py:238-248`, `services/deployment_service.py:254-267`; `apps/core/src/api/entities_api/services/inference_resolver.py:32-46`; `apps/core/src/api/training/inference_worker.py:838-844`). Done when: deleting a model takes its deployments down, the resolver and the reconciler ignore deleted models, and a test proves a deleted model is answered like an unknown one (FR-012). Verified: by reading.
- [ ] T015 LOW [US1] The disk preflight's 507 answers any tenant with server paths and free space (`apps/core/src/api/training/services/training_service.py:136-158`). Done when: the answer is a fixed message and the details are only logged, with a test (INV-ARC-03). Verified: by reading.
- [ ] T016 LOW [US1] The lists of datasets, jobs and fine-tuned models report the length of the page as `total` (`apps/core/src/api/training/routers/datasets_router.py:84`, `training_jobs_router.py:66`, `fine_tuned_models_router.py:32`). Done when: `total` counts the owner's matching rows, or the field is documented as the page's length, with a test. Verified: by reading.
- [ ] T017 LOW [US5] Two administrators who activate at once can both pass the one-deployment check, which reads without a lock (`apps/core/src/api/training/services/deployment_service.py:149-190`, `:405-460`). Done when: the check and the insert are one serialised step and a test with two sessions proves one of them gets 409 (FR-009). Verified: by reading.
- [ ] T018 LOW [US1] Prove the rules that the code keeps and no test drives: a dataset in preparation or in use is not deleted (FR-005); a job needs an active dataset of its owner, a cached base model and disk space, and a failed push fails it (FR-006); only administrators write the base-model catalogue (FR-008); a second activation is refused while one deployment is blocking and a teardown ends only when Ray Serve has let go (FR-009); an instance that loses the master lease stops (FR-013). Done when: each has a test in `tests/invariants/test_training.py` or an invariant of its own with a mutant. Verified: no such test exists.
