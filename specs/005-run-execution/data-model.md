# Data model: Run execution

Reverse-engineered from `packages/orm` (`models.py`), `packages/common` (`runs_schema.py`,
`enums.py`), Core's `runs_service.py`, `runs_router.py` and `daemons/purge_expired_runs.py`.
Invariant ids refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### Run (root)

| Field | Meaning | Rule |
|---|---|---|
| `id`, `user_id`, `created_at` | identity, owner, clock | server-assigned (INV-RUN-02) |
| `thread_id`, `assistant_id` | where and what runs | owned thread; owned or shared assistant (INV-RUN-02) |
| `model` | effective model | resolved once, trimmed, never blank (INV-RUN-03) |
| `status` | lifecycle state (`StatusEnum`) | written through `_apply_status_transition`; admin-only through the API (INV-RUN-07) |
| `started_at`, `completed_at`, `failed_at`, `cancelled_at` | lifecycle clocks | exactly the current terminal status's timestamp (INV-RUN-04, GAP-13) |
| `expires_at` | deadline used by purge and expiry | not a terminal timestamp |
| `usage` | token usage | read model fed by the usage attempt ledger; never patched (INV-RUN-06) |
| `current_turn`, `last_error`, `incomplete_details`, `meta_data` | lifecycle fields | the only fields a patch may write (`MUTABLE_RUN_FIELDS`), together with `started_at`, `completed_at` and `failed_at` |
| instructions, tools, generation settings, `required_action`, `tool_resources` | execution inputs and outputs | written by admission and the worker |

**Action** (entity inside Run, table `actions`): a tool call (`tool_call_id`, `tool_name`,
`function_args`, `turn_index`) awaiting its `result`, with `status`, `is_processed` and
expiry. A delegation in the ledger names the parent action
([006](../006-execution-ledger/data-model.md)).

## Status machine

Usual flow:

```text
queued -> in_progress -> action_required <-> in_progress
                      -> completed | failed | cancelled | expired      (terminal)
```

What the code enforces:

- `update_run_status` is the one status writer (admin-only over HTTP, INV-RUN-07). It accepts any
  target except when the run is cancelled (409: cancellation is irreversible, INV-RUN-05), so a
  finished run may re-enter `in_progress` for a new execution attempt, which the ledger records
  as a new epoch.
- `cancel_run` refuses a finished run with 400 (INV-RUN-05).
- `_apply_status_transition` moves the terminal timestamps with the status: `completed`, `failed`
  and `cancelled` set their own timestamp and clear the other two; `expired` and every active
  status clear all three (INV-RUN-04).
- One non-terminal run per thread (INV-RUN-01); the terminal statuses are `completed`, `failed`,
  `cancelled` and `expired`. `cancelling` exists in the vocabulary without special handling in
  `runs_service.py`.
- The published string of `StatusEnum.pending_action` is `action_required`; the SDK compares
  against the string (PI-11; GAP-09 in [012](../012-client-sdk/spec.md) was closed on 2026-12-12).

## Purge (PI-12)

`_batch_delete_runs` deletes an expired run only when none of these exists: an epoch whose
`run_id` or `root_run_id` is the run, an execution event that originated from it, an evidence
retention hold on it as root, or a delegation it parents.

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Identity and access ([002](../002-identity-access/spec.md)) | Upstream: owner, quarantine fence (PI-01, PI-02) |
| Conversation ([003](../003-conversation/spec.md)) and Agent configuration ([004](../004-agent-configuration/spec.md)) | Upstream: the thread and the assistant of every run |
| Execution ledger ([006](../006-execution-ledger/spec.md)) | Downstream conformist: one epoch per run attempt; reconciliation (PI-05) and lineage (PI-07) |
| Inference accounting ([007](../007-inference-accounting/spec.md)) | Downstream: attempts carry run lineage; usage flows back as a read model |
| Client SDK ([012](../012-client-sdk/spec.md)) | Downstream conformist: polls runs and must recognise every status |

## Locks (reviewed, not tested)

Admission takes **User row -> erasure receipt -> Thread** (`runs_service.py`: "Canonical lock
order"), then reads the thread's active runs. SQLite ignores `SELECT ... FOR UPDATE`, so the
order is reviewed rather than proved (task T043 in [001 tasks](../001-platform-baseline/tasks.md)).
