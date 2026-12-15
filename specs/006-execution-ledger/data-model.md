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
| `previous_digest`, `record_digest` | the per-epoch chain | each digest covers the event and its predecessor's digest; the hashed text is `event_record_digest` and is pinned by a known answer (INV-LED-05) |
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

## Anchors and verification (INV-LED-05, GAP-17)

`execution_ledger_integrity.py` (no new table, nothing is written to the database):

- **Anchor**: `epoch_id`, `event_count`, `head_digest` (the digest of the last event) and
  `anchored_at`, written as one line `LEDGER_ANCHOR {json}` (version 1, keys sorted). It carries no
  owner, run, assistant or payload. `anchor_epoch_heads` publishes the head of every epoch whose
  `last_seen_at` is at or after a start time (or of every epoch that holds events), in batches.
- **Cycle**: `LedgerAnchorer.run_once` reads from the start of the last successful cycle less an
  overlap (default 600 s; the first cycle of a process reaches back 86,400 s). A failed
  publication leaves the window where it was. The daemon runs a cycle every 300 s by default
  (`LEDGER_ANCHOR_INTERVAL_SECONDS`).
- **Sinks**: `log` (default, the `execution_ledger.anchor` logger of the process) or
  `file:<path>` (appended, flushed and synced); any other setting stops the daemon.
- **Verifier**: `verify_epoch_chain` recomputes each digest from the stored columns
  (`EVENT_RECORD_FIELDS`) and checks each link, then checks every anchor of the epoch: the event
  at the anchored position must carry the anchored digest, and the epoch must not hold fewer
  events. Problems are `bad_digest`, `bad_link`, `anchor_mismatch`, `anchor_ahead` and
  `epoch_missing`. Without anchors it finds an edited event or one removed from the middle; a
  chain rewritten consistently, or one that lost its newest events, shows only against an anchor.

## Lineage reads (PI-07)

`_ledger_owned_root` resolves a run to its root and checks the owner before and after the
resolution; anyone else gets 404, like a missing run.

## Locks (reviewed, not tested)

From the service's own documentation: admission prefix **User -> erasure receipt**; then
`reserve_epoch`: Run -> root Run -> latest epoch; `reserve_actor` and `activate_actor`: epoch ->
actor; `link_delegation`: parent epoch -> child epoch; `append_event`: epoch -> latest event.
SQLite ignores `SELECT ... FOR UPDATE`, so these orders are reviewed rather than proved (task
T043 in [001 tasks](../001-platform-baseline/tasks.md)). The agent harness
([014](../014-agent-harness/data-model.md)) takes the Run, then the Run's open Actions, then the
epoch, for the fence of every engine write and for the end of a Run.

## Use by the agent harness (014)

For a Run in Agent Mode the ledger gets no new table. An attempt is an epoch and its number is the
generation; the epoch's `last_seen_at` is the lease's heartbeat; the actor is one non-ephemeral
actor (slot `agent`, role `agent_harness`); and the harness writes fourteen event types into the
epoch's chain (`agent_session_*`, `agent_lease_expired`, `agent_turn_started`, `agent_checkpoint`,
`agent_action_*`, `agent_run_*`) whose details use the allow-list, which gained `turn` and
`turn_budget`. Only a Run that was created in Agent Mode gets any of it (INV-HRN-01).
