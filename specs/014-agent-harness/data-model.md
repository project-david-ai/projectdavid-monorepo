# Data model: Agent harness

Derived from `apps/core/src/api/entities_api/harness/` and the five places that call it (the
engine, the Run service, the Action service, the native execution service and the Runs router).
Invariant ids refer to [contracts/invariants.md](contracts/invariants.md). **The harness declares
no table and no column.** Everything below is a rule about rows that already exist: the Run and
its Actions ([005](../005-run-execution/data-model.md)), the thread's messages
([003](../003-conversation/data-model.md)) and the execution ledger's epochs, actors and events
([006](../006-execution-ledger/data-model.md)). The one new thing in a table is a vocabulary: fourteen
event types, nine reason codes and two allow-listed detail keys (`turn`, `turn_budget`) in the
ledger (the coding agent of [016](../016-coding-agent/data-model.md) adds its own events and nine
more reason codes for a Run: `context_exhausted`, `reply_cut_off`, `reply_broken`, `reply_withheld`,
`model_away`, `billing_away`, `looping`, and `unverified` and `check_unavailable`, which only Runs
of earlier releases carry).

## Where the harness sits

```text
Assistant.agent_mode ──copied at creation──> Run.agent_mode ──read by──> harness.activation
                                                  │
        OrchestratorCore.process_conversation ────┤  open_session()  one attempt = one epoch
              (the one loop that exists)          │  per turn        agent_turn_started, agent_checkpoint
                                                  │  per Action      agent_action_started / _finished
                                                  │  at the end      agent_run_<status>, agent_session_released
                                                  ▼
   RunService / ActionService / NativeExecutionService  ──hooks──>  one transaction with the write
                                                  │
                                                  ▼
                       execution ledger: run_execution_epochs, execution_events, actors
```

Ordinary chat never reaches the right-hand side: a Run whose snapshot is not an affirmative
Agent Mode value gets `None` from `open_session` and every hook returns at once (INV-HRN-01).

## Aggregates

### AgentSession

The harness's view of one Agent Mode Run while an engine executes it. It has no table: it is the
Run, its Actions and the events of its attempts.

| Part | Meaning | Rule |
|---|---|---|
| mode | `Run.agent_mode`, a snapshot of `Assistant.agent_mode` taken when the Run was created | the only input: `1`, `true` or `autonomous` (any case, trimmed) is on, anything else and a missing value is ordinary chat; no request carries a switch, and a later change of the Assistant starts nothing for a Run that exists (INV-HRN-01; one that switches it off in the middle of a Run is read once per call, research M3) |
| turn | `Run.current_turn`, which the engine writes at the start of every turn | the count is the Run's, not the call's: the session reads it from the row at the start of every call (the engine's own read model does not carry it, M4), and every call's turns count against the budget (INV-HRN-05) |
| turn budget | the `max_turns` the engine was called with: 200 unless the caller passes another value (research workers pass the Assistant's). For a Run that declares the coding tool it is the `max_turns` snapshot on the Run when that is more than one, and never more than what the engine was called with ([016](../016-coding-agent/spec.md), INV-COD-38); for every other Run the snapshot is advisory (M1) | recorded as `turn_budget` on the session event; a Run that reaches it fails with the reason code `max_turns` and leaves no Action open (INV-HRN-05) |
| steps | the Run's ordinary Actions, each with `turn_index` = the turn that asked for it | the start of each Action and its terminal status are events written in the transaction that writes the Action; an Action that a client completes is recorded like one a handler completes, once (INV-HRN-03) |
| record | the `agent_*` events of the Run's attempts | in the attempt's hash chain, under the actor of the Run's Assistant; never a prompt, a tool argument, a tool output, reasoning text or the text of an error (INV-HRN-03, INV-HRN-10) |
| outcome | the Run's terminal status, its `last_error`, one `agent_run_<status>` event and the attempt's end | changed together by whichever process ends the Run (PI-15); a reason code says why (INV-HRN-05) |

Lifecycle (nothing here is a new status; the statuses are the Run's):

```text
 queued ──> in_progress ──> completed | failed | cancelled | expired      (terminal)
                │  ▲
                │  └── the next call continues the same attempt (released) or takes it over (stalled)
                └── action_required (handed to a client: the lease is released, the attempt stays open)
```

| Session event | When | Attempt |
|---|---|---|
| `agent_session_started` | the first engine to execute the Run | a new epoch, number 1 |
| `agent_session_continued` | a call after the previous worker handed the Run to a client | the same epoch |
| `agent_session_recovered` | a call after the lease went stale | a new epoch, number + 1; the old one ended as failed |
| `agent_session_released` | the engine stops without ending the Run (a tool is handed to the client) | the epoch stays open and is not held |

### ExecutionLease

Who may execute the Run now. It is not a store of its own: it is the heartbeat of the Run's newest
attempt in the database, so any Core process that reads the epoch reaches the same answer.

| Part | Meaning | Rule |
|---|---|---|
| generation | the epoch number of the attempt, counted from 1 | the fencing token: every write of the engine to the Run, to an Action or to the thread's messages (a tool's answer, the model's reply) carries the epoch id of its attempt (INV-HRN-08) |
| heartbeat | `run_execution_epochs.last_seen_at`, renewed while the engine works | every 15 s (`AGENT_HARNESS_HEARTBEAT_SECONDS`, at least 1 s); renewing an epoch that has ended returns false and stops the worker; a release or a close stops it and first waits for a renewal that is under way, and a cancelled close leaves that renewal running (`session.close`, c8effec) |
| stall window | how long without a renewal makes a worker presumed lost | 120 s (`AGENT_HARNESS_STALL_SECONDS`), never less than three heartbeats so that one late renewal is not a lost worker |
| state | derived: `none`, `held`, `released`, `stalled`, `ended` | from the newest session event and the age of the heartbeat (table below); nothing stores it |
| fence | the check under the attempt's row lock | a write whose attempt is not the newest is refused with `HarnessFenced`; the refused engine stops without writing to the Run, its Actions or the thread (INV-HRN-08). A new Action in a Run that ended while the write waited is refused with `HarnessEnded`, and the engine stops as it does for a cancelled Run (PI-22) |

| State | Meaning | What the next call does |
|---|---|---|
| `none` | no worker has begun to execute the Run | begins attempt 1 |
| `held` | a worker renewed the lease inside the window | is refused in fixed words, before it touches anything (`RUN_ALREADY_EXECUTING`) |
| `released` | the worker handed the Run back to a client | continues the same attempt |
| `stalled` | nobody renewed for longer than the window and nobody released | takes over: the old attempt ends as failed (`agent_lease_expired`), a new one begins (`agent_session_recovered`), the Actions that were open are closed as unknown, never re-run (INV-HRN-09) |
| `ended` | the attempt is over (the Run is terminal) | nothing: a terminal Run gets no session |

Lock order, everywhere: the Run, then its open Actions, then the attempt. A takeover, a cancel and
every write of the harness take them in that order, each after it has asked for what is committed
(`db/isolation.py`), and decide once the Run's row is theirs, so two parties that meet on one Run
take turns: PI-22, with the whole order in [006](../006-execution-ledger/data-model.md), "Locks".
Until 2026-12-22 this paragraph said so and the code did not do it: a turn, a checkpoint and a new
Action took the attempt first, and came to the Run's row only with their event, whose foreign key
locks it (GAP-73, GAP-74).

The recovery program (`daemons/agent_run_recovery.py`) is the only process that ends a Run for a
worker that no longer exists. The API's container runs it under supervisord every
`AGENT_RUN_RECOVERY_INTERVAL_SECONDS` (300; 0 makes no pass). Each pass lists at most `--limit`
(500) stalled Runs, the longest silent first; an attempt that was handed back to a client is left
out before the limit is counted. It is a dry run by default; `--apply` closes the Runs whose
attempt is `stalled`, rereads the lease under the Run's lock first, never touches one that is
`held`, `released` or younger than `--older-than-seconds` (default 3600, never below the stall
window), and ends the Run as `failed` with the reason code `worker_lost` through
`RunService._transition_with_artifact_recovery`, the one place every Run status change passes.

### AgentCheckpoint

The commitment that a turn boundary leaves. An `agent_checkpoint` event of the attempt, in the
ledger's hash chain; there is no separate store and nothing to restore from it.

| Part | Meaning | Rule |
|---|---|---|
| checkpoint id | `<generation>.<turn>.<last message sequence>` | derived from the attempt, the turn and the last row of the thread that the checkpoint covers; parsed back by `parse_checkpoint_id` |
| outcome | `continue` (the next turn follows) or `handoff` (a tool goes to the client) | the two kinds of turn boundary (INV-HRN-04) |
| digest | `evidence_sha256`, a SHA-256 over the canonical record `{v, run_id, generation, turn, after, last, messages, actions}` | `messages` are `(id, sequence_no, role, tool_call_id)` of the thread's rows after the previous checkpoint up to this one; `actions` are `(id, tool_call_id, tool_name, turn_index)` of this turn's Actions; the ledger's own `event_record_digest` canonical form; `CHECKPOINT_VERSION = 1` |
| window | the rows between the previous checkpoint and this one | a checkpoint is not affected by a later one; a removed, added, reordered or renamed row is shown by recomputing (INV-HRN-04) |
| verified | `recorder.verify_checkpoint` recomputes the digest from the rows | the progress route reports it; the digest does not change between releases (a known-answer test pins `c78babb3d1a5655e9031dcc045a94b16a92415be69a5aca16828aa317faf6efc`) |

A checkpoint commits to **identities, not content**: no prompt, tool argument or tool output enters
it, so recomputing it needs no secret and the ledger never holds a message body. What a digest of
identities cannot show (a row whose text was edited in place) is the thread's own concern
([003](../003-conversation/spec.md)); the harness records what happened, not what was said.

## The event vocabulary

Every event is an ordinary ledger event of the Run's attempt (INV-LED-01 to INV-LED-08 apply to
it) with one of these types, written by `harness.recorder.record` inside the transaction that
makes the step. Its `details` use only the ledger's allow-list of detail keys.

| Event type | Written when | Details (the Action id and tool call id are columns of the event) |
|---|---|---|
| `agent_session_started`, `_continued`, `_recovered` | an engine opens its session | `status`, `attempt`, `turn`, `turn_budget`; `reason_code` = `lease_expired` on `_recovered` |
| `agent_session_released` | the engine hands the Run to a client and stops without ending it | `status` |
| `agent_lease_expired` | a call takes over a stalled lease (on the old attempt) | `reason_code` = `lease_expired`, `attempt` |
| `agent_turn_started` | a turn begins (`Run.current_turn` was written just before) | `turn`, `status` |
| `agent_checkpoint` | a turn reaches a boundary | `turn`, `status`, `outcome`, `checkpoint_id`; the digest is the event's `evidence_sha256` |
| `agent_action_started` | an Action is created | `tool_name`, `status`, `turn` |
| `agent_action_finished` | an Action reaches a terminal status | `tool_name`, `status`, `turn` |
| `agent_action_unresolved` | a takeover, or the end of a Run, closes an Action that was open | `tool_name`, `status`, `turn`, `reason_code` = `outcome_unknown` (or `cancelled` for the Actions of a cancelled Run) |
| `agent_run_completed`, `_failed`, `_cancelled`, `_expired` | the Run reaches that terminal status | `status`; `reason_code` for every status but `completed` |

Reason codes (the ledger's `reason_code`, machine-readable, never an exception text):
`empty_reply`, `internal_error`, `max_turns`, `worker_lost`, `run_failed`, `cancelled`, `expired`,
`lease_expired`, `outcome_unknown`, and, since the coding agent's phase 3, `context_exhausted` (a
coding Run whose context cannot fit its model's window, [016](../016-coding-agent/data-model.md)), and,
since 2026-12-23, `reply_cut_off` and `reply_broken` (a coding Run whose second reply in a row that was of no
use reached its limit of output tokens, or did not arrive whole), `reply_withheld`, `model_away` and `billing_away`
(one whose provider held the reply back, whose model's service gave none, or whose call the platform's billing
service did not admit or settle), `unverified` (one whose work the project's own tests do not bear out) and, since
2026-12-25, `looping` (one that kept repeating calls without new results). Since 2026-12-26
(constitution 8.0.0: the platform runs no test before a Run ends) no Run is failed with `unverified`
any more, and `check_unavailable`, its companion for tests that could not be run, is in the same
state; `recorder.failure_code` still reads both from the stored error of an earlier Run.
`run_failed` is the code for a failure that none of the others names; the Run's `last_error` is
always one of the fixed texts of `utilities/safe_errors.py`. The coding agent's events (its calls,
its sessions, its pushes and its context's condensation) are events of the attempt too, with
their own vocabulary ([016](../016-coding-agent/data-model.md), "Ledger vocabulary").

The actor of the attempt is one row in the ledger's actor table: slot `agent`, role
`agent_harness`, not ephemeral (the Assistant belongs to its user and the harness never deletes
it). It is retired when the attempt ends (INV-HRN-06, PI-15). Since 2026-12-19 the engine binds it
to the Run's accounting when it opens the attempt, before any model call, so that the usage
ledger accounts the Run's calls under it (INV-INF-02 of [007](../007-inference-accounting/data-model.md),
GAP-54).

## What the client is told

No frame, route or status of the existing API changes. The harness adds one read route and four
fixed texts.

**`GET /v1/runs/{run_id}/harness`**: the progress of an Agent Mode Run, readable by its owner
only (a foreign Run answers `404 Run not found.`, exactly like a missing one: INV-HRN-07). For a
Run that is not in Agent Mode the answer is `{"object": "agent_run.progress", "run_id", "agent_mode":
false, "status"}` and nothing else (INV-HRN-10).

| Field | Meaning |
|---|---|
| `agent_mode`, `status` | the Run's snapshot and its status |
| `turn`, `turn_budget` | the turns used and the budget of the Run |
| `attempt`, `attempts`, `epoch` | the number of the newest attempt, how many there were, and its state and times |
| `lease` | `state`, `seconds_since_seen`, `stall_after_seconds` |
| `actions` | the total and the count by status |
| `last_checkpoint` | `checkpoint_id`, `turn`, `outcome`, `recorded_at_us`, `sha256`, `verified` |
| `failure` | for a failed, cancelled or expired Run: `reason_code` and the fixed `message` |
| `resumable` | true when the lease is stalled and the Run is not terminal |

| Situation | Text |
|---|---|
| A worker was lost and the recovery program closed the Run (INV-HRN-05) | `The agent run stopped making progress and was closed. Start a new run in the thread to continue.` |
| A second call finds the lease held (INV-HRN-08) | the stream's error frame `This run is already being executed by another worker. Try again in a moment.` |
| An engine finds that a newer attempt owns the Run (INV-HRN-08) | the stream's error frame `This run is now executed by another worker, so this stream was closed.` |
| A takeover answers a call whose tool may or may not have run, and closes its Action (INV-HRN-09) | the tool message `Error: this tool call was interrupted before its result was recorded, so its outcome is unknown. It may or may not have taken effect. Check the current state before you repeat it.` |

The text of an error, a provider's reply and a tool's output never reach the client, the Run, the
Action's `result` or the ledger from the harness (INV-ARC-03 scans every handler that reaches
them, this package included).

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_HARNESS_HEARTBEAT_SECONDS` | 15 | how often a worker renews its lease (at least 1) |
| `AGENT_HARNESS_STALL_SECONDS` | 120 | how long without a renewal presumes a worker lost (never less than three heartbeats) |
| `--older-than-seconds` (recovery program) | 3600 | how old the last renewal must be before the program closes the Run (never below the stall window) |

None of these values was measured against production latencies (an assumption of the spec). No
variable switches the harness on: Agent Mode is the Assistant's own setting.

## Process invariants

| Id | Rule | Spans |
|---|---|---|
| PI-15 | Whichever process ends an Agent Mode Run (the engine, the owner's cancel, the recovery program) its status, its open Actions, its outcome event, its actor and its attempt change in one transaction: a Run is never terminal while its attempt is running or an Action of it is open (a completed Run keeps the Actions that still wait for a client), and an attempt is never ended while its Run is not. If the ledger cannot be written, the Run keeps its status. | 005 run execution, 006 execution ledger |

## Relationships to other contexts

- [002 identity access](../002-identity-access/spec.md): the progress route is owner-scoped like
  every Run route; an account under erasure holds a receipt that makes the ledger refuse a new
  attempt, so an engine cannot open its session and fails the Run in fixed words, without a model
  call (INV-HRN-08).
- [003 conversation](../003-conversation/spec.md): a checkpoint commits to the identities of the
  thread's rows; the harness adds one tool message at most per unresolved Action and never edits
  or deletes a message.
- [004 agent configuration](../004-agent-configuration/spec.md): `Assistant.agent_mode` is the
  activation; `max_turns` is copied to the Run as the budget.
- [005 run execution](../005-run-execution/spec.md): the lifecycle, the Run and Action services
  and the engine are reused; PI-15 spans both contexts.
- [006 execution ledger](../006-execution-ledger/spec.md): attempts are epochs, the actor is an
  ordinary actor, the events are in the hash chain; two detail keys are added to the allow-list.
- [007 inference accounting](../007-inference-accounting/spec.md): a model call is accounted by
  its own attempt records and is not an Action; the harness records the turn, not the call.
- [009 tool integration](../009-tool-integration/spec.md): the opt-in gate, consumer-tool
  authorisation and MCP outbound policy are the same in both modes (INV-HRN-07); a tool is never
  re-run by recovery.
- [012 client sdk](../012-client-sdk/spec.md): no new status and no new SDK method (T021).
- [013 execution sandbox](../013-execution-sandbox/spec.md): generated code is never run again after
  a lost worker; the unresolved Action says so.
