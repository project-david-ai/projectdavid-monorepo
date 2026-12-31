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
| `evidence_class`, `evidence_expires_at` | `structured` 365 days, `tool_output` 30 days, `security` 180 days | the date from which the class lets it go (INV-LED-06); it goes with its whole ledger (INV-LED-09) |
| `evidence_ref`, `evidence_sha256` | opaque reference and lower-cased digest | no URLs or signed tokens (INV-LED-06) |
| `previous_digest`, `record_digest` | the per-epoch chain | each digest covers the event and its predecessor's digest; the hashed text is `event_record_digest` and is pinned by a known answer (INV-LED-05) |
| `occurred_at_us`, `recorded_at_us`, action and tool call snapshots | clocks and links | |

### RunDelegation (root, table `run_delegations`)

`parent_epoch_id`, `child_epoch_id`, `parent_action_id`, `initiating_actor_id`: the parent
action belongs to the parent run, the child is a different run, and both share the root and
the owner (INV-LED-07).

### EvidenceRetentionHold (root, table `evidence_retention_holds`)

`root_run_id`, `case_reference`, `reason_code`, `authorised_by`, review, expiry and release
times. While `released_at` is empty the hold is open, whatever its expiry date says, and a held root
run survives purge (PI-12 in [005](../005-run-execution/spec.md)). `daemons/evidence_holds.py` places,
lists and releases them; a worker's Run is held with the one that it worked for (INV-LED-09).

## How evidence goes (INV-LED-09)

`evidence_retention.py`, run once an hour by `daemons/purge_expired_evidence.py` (no new table, no
setting for the period: `EVIDENCE_PERIOD_SECONDS` is the longest of the classes, 365 days):

| What | When | After |
|---|---|---|
| what research and killed workers left behind (threads, temporary Assistants) | before the ledger that names them | INV-RUN-19, INV-RUN-24 |
| the ledger of a root Run: events, delegations, actors, epochs, released holds, in one transaction | no epoch alive, no event recorded and no class's date open since the period began; no open hold | the row above |
| a Run and its Actions | older than the period, its conversation gone, nothing of the ledger and no open hold naming it (PI-12) | its ledger, and the Runs that worked for it |
| an audit record (`audit_logs`) | older than the period | nothing |
| a month's file of anchors (`dir:` sink) | the month is over and older than the period and than the oldest epoch that is left | the ledgers |

Each ledger and each Run is a transaction of its own that takes the owner's row, the Runs' and the
epochs' in the order of PI-22 and decides once they are its own. One that fails is logged and skipped.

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
  `anchored_at`, with `last_seen_at`, the epoch's last sign of life by then, written as one line
  `LEDGER_ANCHOR {json}` (version 2, keys sorted; one of version 1, which has no `last_seen_at`, is
  read as before). It carries no owner, run, assistant or payload. `anchor_epoch_heads` publishes the head of every epoch whose
  `last_seen_at` is at or after a start time (or of every epoch that holds events), in batches.
- **Cycle**: `LedgerAnchorer.run_once` reads from the start of the last successful cycle less an
  overlap (default 600 s; the first cycle of a process reaches back 86,400 s). A failed
  publication leaves the window where it was. The daemon runs a cycle every 300 s by default
  (`LEDGER_ANCHOR_INTERVAL_SECONDS`).
- **Sinks**: `dir:<path>` (a file a month: `ledger-anchors-2027-01.log`), `file:<path>` (both
  appended, flushed and synced) or `log` (the `execution_ledger.anchor` logger of the process); any
  other setting stops the daemon. Without one the anchors go to `/app/ledger_anchors`, where the
  platform's compose file mounts a volume, and to the log where nothing is mounted there. The setting is
  not in that file: an earlier API would stop at a kind of sink that it does not know.
- **Verifier**: `verify_epoch_chain` recomputes each digest from the stored columns
  (`EVENT_RECORD_FIELDS`) and checks each link, then checks every anchor of the epoch: the event
  at the anchored position must carry the anchored digest, and the epoch must not hold fewer
  events. Problems are `bad_digest`, `bad_link`, `anchor_mismatch`, `anchor_ahead` and
  `epoch_missing`. Without anchors it finds an edited event or one removed from the middle; a
  chain rewritten consistently, or one that lost its newest events, shows only against an anchor. An
  epoch that is gone and that no anchor saw alive since the period began is `expired`, not a problem.

## Lineage reads (PI-07)

`_ledger_owned_root` resolves a run to its root and checks the owner before and after the
resolution; anyone else gets 404, like a missing run.

## Locks (PI-22)

From the service's own documentation: admission prefix **User -> erasure receipt**; then
`reserve_epoch`: Run -> root Run -> latest epoch; `reserve_actor` and `activate_actor`: epoch ->
actor; `link_delegation`: parent epoch -> child epoch; `append_event`: epoch -> latest event.

An event and an Action name their Run by a foreign key, so MySQL locks the Run's row for each,
whatever the code locks. Every transaction that writes to a Run's record therefore keeps one order
over its rows, and holds the Run's row before it writes:

| Place | Row | Taken before it by |
|---|---|---|
| 1 | the owner's (`users`), then its erasure receipt | an admission, a claim, an owner's decision |
| 2 | the thread's | a status write that makes the Run active, a tool's answer |
| 3 | the Run's; of a research tree, a worker's Run before its root's | every writer of the record but one that changes an attempt's row alone (a supervisor goes to work or leaves, an attempt is completed) |
| 4 | the attempt's (the epoch) | the fence of every engine write, the record itself |
| none | an Action, a generated file (with the Run's row), an actor, an event, a delegation (with the attempt's) | only whoever holds the row above it |

Each of these transactions begins with `read_committed` (`db/isolation.py`), which asks MySQL for
READ COMMITTED for that one transaction. At the default, REPEATABLE READ, a transaction's plain
reads go on showing the rows as they were at the first one, also after it waited for a lock, and a
locking read that finds no row locks the gap where the row would go, so that two transactions
that each look for a row before they write it refuse each other. A row lock and the level
together make "decide once the Run's row is yours" true.

SQLite ignores `SELECT ... FOR UPDATE`. The suite reads the locks off the statements that Core sends
(`test_run_record_locks.py`), for each of the writers, and a scan of the code finds a transaction
that writes to the record without the request. What waiting itself does is run on a MySQL server
(`test_mysql_meetings.py`): each writer beside the owner's cancel, another worker and itself, and the
first writes of different Runs, at each step of both. Its first run corrected two places (GAP-78). The
check of an attempt took that attempt by its id and then the newest one by the index of the Run's
attempts, which MySQL locks before the row, so a writer and a takeover came to one row from two sides;
it takes the Run's row first now (`hooks.assert_current`). And a delegation read its supervisor's
attempt before it waited for the Runs' rows, so it could be recorded in the attempt that a takeover had
just ended; it reads it again behind the wait (`link_research_delegation`).

## Use by the agent harness (014)

For a Run in Agent Mode the ledger gets no new table. An attempt is an epoch and its number is the
generation; the epoch's `last_seen_at` is the lease's heartbeat; the actor is one non-ephemeral
actor (slot `agent`, role `agent_harness`); and the harness writes fourteen event types into the
epoch's chain (`agent_session_*`, `agent_lease_expired`, `agent_turn_started`, `agent_checkpoint`,
`agent_action_*`, `agent_run_*`) whose details use the allow-list, which gained `turn` and
`turn_budget`. Only a Run that was created in Agent Mode gets any of it (INV-HRN-01).

## Use by deep research (from dev at e0e16e4)

A research tree uses the same tables ([005](../005-run-execution/spec.md) FR-023). The supervisor is an
actor (slot `supervisor`) of the first Run's epoch; each worker's Run has an epoch under the same
`root_run_id`. `link_research_delegation` writes the delegation, `delegation_linked` into the parent's
epoch and `research_worker_assigned` into the worker's; `research_worker_retired` goes into the worker's
when its actor is retired. The budget events (`research_tool_admitted`, `research_retrieval`,
`research_search_blocked`, `research_excerpt`, `research_synthesis`) all go into the first Run's latest
epoch: `research_control` takes that Run's row, reads them and appends under the lock. In them the
details are codes (`tool_name`, `checkpoint_id` = the Run that acted, `status`), the evidence digest is
that of the call, the address or the excerpt, and an excerpt's reference is the id of the tool's message.
No address, text or credential is written (009 FR-020).
