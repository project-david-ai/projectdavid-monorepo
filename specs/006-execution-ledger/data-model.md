# Data model: Execution ledger

Reverse-engineered from `packages/orm` (`execution_ledger.py`), `packages/common`
(`execution_ledger_schema.py`), Core's `execution_ledger_service.py`,
`execution_lifecycle_reconciler.py` and the lineage routes in `runs_router.py`. Invariant ids
refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### ExecutionEpoch (root; ORM `RunExecutionEpoch`, table `run_execution_epochs`)

| Field | Meaning | Rule |
|---|---|---|
| `run_id`, `epoch_number` | the attempt of a run | numbered per run; a terminal epoch is reused only with `new_attempt=True` (INV-LED-01) |
| `root_run_id`, `owner_user_id` | lineage root and owner | a delegated run shares its root's owner (INV-LED-01); owner under erasure: refused (INV-LED-08) |
| `state` | `reserved`, `running`, then terminal | |
| `terminal_status`, `ended_at` | `completed`, `failed`, `cancelled`, `expired` | written once; a different outcome conflicts, the same one is idempotent (INV-LED-02) |
| `created_at`, `started_at`, `last_seen_at` | clocks | |

### ExecutionActor (root, table `execution_actors`)

| Field | Meaning | Rule |
|---|---|---|
| `epoch_id`, `slot` | a named slot in an epoch | |
| `execution_role`, `ephemeral` | role and lifecycle policy | fixed for the slot (INV-LED-03) |
| `state` | `reserved`, `active`, `retired` | a retired slot is never recycled; no new slot in a finished epoch (INV-LED-03) |
| `assistant_id_snapshot`, `model_snapshot` | identity snapshot | write-once (INV-LED-04) |
| `reserved_at`, `activated_at`, `retired_at`, `last_seen_at` | clocks | |

### ExecutionEvent (append-only, table `execution_events`)

| Field | Meaning | Rule |
|---|---|---|
| `epoch_id`, `actor_id`, `origin_run_id` | where it happened | |
| `event_type`, `schema_version` | a code, not free text | validated (INV-LED-06) |
| `details` | allow-listed scalar details | no free text, nesting, over-long or multi-line values (INV-LED-06) |
| `evidence_class`, `evidence_expires_at` | `structured` 365 days, `tool_output` 30 days, `security` 180 days | retention by class (INV-LED-06) |
| `evidence_ref`, `evidence_sha256` | opaque reference and lower-cased digest | no URLs or signed tokens (INV-LED-06) |
| `previous_digest`, `record_digest` | the per-epoch chain | each digest covers the event and its predecessor's digest (INV-LED-05) |
| `occurred_at_us`, `recorded_at_us`, action and tool call snapshots | clocks and links | |

### RunDelegation (root, table `run_delegations`)

`parent_epoch_id`, `child_epoch_id`, `parent_action_id`, `initiating_actor_id`: the parent
action belongs to the parent run, the child is a different run, and both share the root and
the owner (INV-LED-07).

### EvidenceRetentionHold (table `evidence_retention_holds`)

`root_run_id`, `case_reference`, `reason_code`, `authorised_by`, review, expiry and release
times. A held root run survives purge (PI-12 in [005](../005-run-execution/spec.md)).

## Reconciliation (PI-05)

`classify(run_status, epoch_status, actor_status, ...)` is pure and returns one of:
`INCONSISTENT`, `TERMINAL_LEDGER_REPAIR` (the run is terminal but the ledger is not finalised),
`ASSISTANT_DELETION_PENDING`, `CLEAN`, `AWAITING_USER` (`action_required`: never age-expired),
`SUSPECT_NONTERMINAL` (inactivity alone proves nothing) and `HEALTHY`. `reconcile_terminal`
writes only ledger rows of runs whose canonical status is already terminal, and only when the
caller selects apply over dry run.

## Lineage reads (PI-07)

`_ledger_owned_root` resolves a run to its root and checks the owner before and after the
resolution; anyone else gets 404, like a missing run.

## Locks (reviewed, not tested)

From the service's own documentation: admission prefix **User -> erasure receipt**; then
`reserve_epoch`: Run -> root Run -> latest epoch; `reserve_actor` and `activate_actor`: epoch ->
actor; `link_delegation`: parent epoch -> child epoch; `append_event`: epoch -> latest event.
SQLite ignores `SELECT ... FOR UPDATE`, so these orders are reviewed rather than proved (task
T043 in [001 tasks](../001-platform-baseline/tasks.md)).
