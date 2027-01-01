# Research: Agent Harness

**Date**: 2026-12-15 | **Base**: `dev` at 78a3ad7 | **Spec**: [spec.md](spec.md)

This file answers the investigation that the feature request asked for before any new mechanism
was introduced, records the decisions that followed, and lists what is left to the maintainer.
Every claim says how it is known: **read** (in the code at the base commit, with the file and the
symbol), **measured** (by a test of this suite, named), or **inferred** (reasoned, not run).
Line numbers are not quoted because the change moves them; a symbol and a command find the place.

## 1. The question

The request ("Project David Agent Harness", the short-term deliverable "Agent Mode MVP") asks for
the existing agentic execution loop to become a first-class, provider-independent harness with
eight acceptance criteria: ordinary chat unchanged; explicit Agent Mode activation; reuse of the
Run and Action lifecycle; provider-independent execution; authorised native and MCP tool
execution; operator-visible progress; durable checkpoints and persistent history; cancellation and
explicit failure states. Its constraints: extract and reuse instead of duplicating, preserve tenant
isolation and security, add no unnecessary infrastructure, and "standalone" does not mean a
separate microservice. Its follow-up asks to investigate, before building, twelve capabilities
(the request lists seven as already existing and six to examine) and to classify each as **already
implemented and verified**, **implemented but requiring extension**, **genuinely absent**, or
**unnecessary for the agreed execution model**, with source references and reproducible tests.
Evidence anchoring and the independent security assessment are out of scope.

## 2. Classification

How to reproduce: the command in the last column. The harness tests run the real
`OrchestratorCore.process_conversation` over the suite's database with a scripted provider and
scripted tools (`tests/invariants/test_agent_harness.py`), so they exercise the loop that production
runs. "Base" means 78a3ad7, before this change; `git grep -n PATTERN 78a3ad7 -- PATH` shows the
base without checking it out.

| # | Capability | State at the base (read) | Classification | What this change does | Reproduce |
|---|---|---|---|---|---|
| 1 | Persisted Run and Action lifecycle | `RunService._apply_status_transition` and `_transition_with_artifact_recovery` (the one place every Run status change passes), `ActionService.create_action` and `update_action_status`; terminal statuses are final, a cancelled Run cannot be revived (INV-RUN-01 to 07, PI-01, PI-12, PI-13). One field is dead: `Action.turn_index` is never written (every Action says turn 0) | **Already implemented and verified**; one field extended | Reuses it unchanged. Writes `turn_index` for Agent Mode Runs only | `pytest test_runs.py` (existing); `pytest test_agent_harness.py -k "statuses or revived or ordinary"` |
| 2 | Provider-independent orchestration | One loop, `OrchestratorCore.process_conversation`, over a `stream` that each provider mixin implements; the loop knows no provider. One model route leaves it: `deepseek-ai/deepseek-flash` calls `stream_flash` directly with tools disabled, so Agent Mode does not apply there (maintainer item M2) | **Already implemented and verified** | Hooks the loop, adds no provider code; the harness may not import a provider, a tool handler or a network client (INV-HRN-07) | `pytest test_agent_harness.py -k "imports or scripted"` (the scripted provider is the proof that the harness needs none) |
| 3 | Multi-agent supervisor and worker delegation | `DelegationMixin`, `NativeExecutionService.research_control`, ephemeral supervisor and workers, one epoch per delegated Run under the root's epoch (INV-LED-01 to 04, INV-LED-07, PI-05, PI-12). `delegate_engineer_task` routes to a handler that does not exist (the Network Engineer feature was backed out in February 2026) | **Already implemented and verified** for research; the engineer path is dead code | Leaves delegation alone: a delegated child Run is never an agent session and its attempt is its parent's (INV-HRN-01) | `pytest test_agent_harness.py -k delegated_child`; `pytest test_ledger.py -k delegat` |
| 4 | Execution epochs and actor lineage | `ExecutionLedgerService.reserve_epoch`, `reserve_actor`, `activate_actor`, `retire_actor`, `complete_epoch`; immutable identity snapshots; one active epoch per Run, a terminal epoch is never reused (INV-LED-01 to 04, 06, 07) | **Already implemented and verified** | Uses an epoch as the unit of one execution attempt and its number as the generation; one non-ephemeral actor per attempt | `pytest test_ledger.py`; `pytest test_agent_harness.py -k "takes_over or attempt"` |
| 5 | Structured execution-event ledger | `ExecutionLedgerService.append_event` writes allow-listed, scalar, size-bounded details (`SAFE_EVENT_DETAIL_KEYS`). Only the research path wrote events (`research_*`); a plain Run, however long, wrote none | **Implemented but requiring extension** | Fourteen harness event types on the same chain, two allow-listed keys added (`turn`, `turn_budget`); nothing that is content (INV-HRN-03, INV-HRN-10) | `pytest test_agent_harness.py -k "recorded_in_order or carry_no_prompt"` |
| 6 | Queryable execution history | `GET /v1/runs/{run_id}/execution`, `/delegations` and `/execution-events` (`routers/runs_router.py`) page the ledger, owner-scoped, allow-listed details | **Already implemented and verified**; one read model added | Harness events appear in those routes without a change; `GET /v1/runs/{run_id}/harness` adds the progress read model (INV-HRN-07, INV-HRN-10) | `pytest test_agent_harness.py -k "progress"` |
| 7 | Hash-chained evidence records | Per-epoch chain, `event_record_digest`, `verify_epoch_chain`; evidence classes; purge never deletes a Run that anchors evidence (INV-LED-05, INV-LED-06, PI-04, PI-05). Anchoring is out of scope | **Already implemented and verified** | Writes to the chain; a checkpoint carries its own digest in the event's `evidence_sha256` | `pytest test_agent_harness.py -k hash_chain`; `pytest test_ledger.py -k chain` |
| 8 | Is every LLM inference an Action? | No. An Action is a tool call (`ActionCreate`: tool name, call id, arguments). Model calls are accounted separately as inference attempts (`clients/inference_accounting_context.py`, `InferenceUsageService.reserve_attempt`), and only for `hyperbolic`, `together-ai` and `bedrock` (`_SUPPORTED`) when durable accounting is on; the stateless route (`routers/inference_router.py`, `stateless: true`) has no Run at all | **Implemented but requiring extension**, and the Action representation is **unnecessary** (see the next column) | One `agent_turn_started` event per model turn (the turn number is the order of inference), Actions numbered by the turn that asked for them. An inference is not turned into an Action: clients list Actions to find tool calls, so a new kind of row would change ordinary chat | `pytest test_agent_harness.py -k "recorded_in_order"` |
| 9 | General-purpose Run checkpoint and replay | No checkpoint of a Run exists (`git grep -n -i checkpoint 78a3ad7 -- apps/core/src` finds the `checkpoint_id` detail key, used by research to mark that a worker's synthesis was admitted, and nothing that commits to a Run's state). Replay: none | **Checkpoint: genuinely absent**, added. **Replay: unnecessary and unsafe** | Each turn boundary writes a checkpoint event whose SHA-256 commits to the identities and order of the thread's rows since the previous checkpoint and to the turn's Actions; recomputing it shows a removed, added or reordered row (INV-HRN-04). No replay: a model is not deterministic and a tool has effects, so the state is re-derived from the thread and the Actions that exist (D6) | `pytest test_agent_harness.py -k "checkpoint"` |
| 10 | Crash-safe resumption at Action boundaries | A Run whose worker died stays `in_progress` and its Actions `pending` or `processing` for ever: `daemons/purge_expired_runs.py` says "`in_progress` / `cancelling` never touched here", `ExecutionLifecycleReconciler.reconcile_terminal` repairs only terminal records ("deletion and leases are out of scope"), and the next call re-enters the loop with those Actions still open | **Genuinely absent** | A stalled lease is taken over by the next call with a new attempt; what the lost worker left open is closed as failed with an unknown outcome and the model is told once; a Run that nobody continues is failed by the recovery program with the reason `worker_lost` (INV-HRN-05, INV-HRN-08, INV-HRN-09, PI-15) | `pytest test_agent_harness.py -k "lost_worker or takes_over or recovery"`; at the base `git grep -n -i "lease\|fenc" 78a3ad7 -- apps/core/src/api/entities_api/services/runs_service.py apps/core/src/api/entities_api/services/actions_service.py` finds nothing |
| 11 | Idempotent recovery of external side effects | None. A tool call has no idempotency key, and MCP servers declare no idempotency contract (`MCPToolExecutor` forwards the call as it is) | **Genuinely absent**, and deliberately **not built as a replay** | At most once: a call whose outcome is unknown is never run again by the harness; it is closed as `failed` with `{"outcome": "unknown"}`, the thread gets one tool message in fixed words and the ledger an `agent_action_unresolved` event with the reason `outcome_unknown` (INV-HRN-09). Exactly-once needs a contract with the tool; M7 | `pytest test_agent_harness.py -k "never_run_again or lost_worker"` |
| 12 | Worker ownership, distributed Action leases, fencing | Only document ingestion has a lease and a generation (`services/ingestion`, PI-08). A Run has none: an owner can start the stream of a Run again while it is still `in_progress` and two workers then execute it, each calling the model and the tools (`NativeExecutionService` sets `in_progress` and goes on) | **Genuinely absent** for Runs and Actions | The newest attempt of a Run is its lease, renewed by a heartbeat; a second call is refused while it is held; a takeover begins the next attempt; every write of the engine to the Run or an Action carries its attempt and is refused once a newer attempt exists, under the attempt's row lock (INV-HRN-08). A lease per Action is unnecessary: Actions belong to a Run, and the Run has one owner | `pytest test_agent_harness.py -k "lease or fenc or taken_over or carries_its_attempt"` |

The read-only inspection that produced the table is reproducible with the commands above; the
statements marked read were checked against the files named. Two statements are inferred: that the
engine of an ordinary Run has no guard against a second stream (read: nothing in
`process_conversation` or in `inference_router.py` checks for one; not exercised, because ordinary
chat is deliberately unchanged), and that an MCP server cannot be asked whether a call took effect
(read: the MCP client has no such operation; the MCP specification defines none).

### Acceptance criteria and where each is proved

| Acceptance criterion | Invariants | Tests |
|---|---|---|
| Ordinary chat remains unchanged | INV-HRN-01 | `test_ordinary_chat_leaves_no_trace_of_the_harness`, `test_a_run_created_in_standard_mode_ignores_an_assistant_that_is_now_in_agent_mode`, `test_the_hooks_leave_an_ordinary_run_alone_even_when_it_has_an_attempt` |
| Explicit Agent Mode activation | INV-HRN-01 | `test_agent_mode_is_on_only_for_a_stored_affirmative` |
| Reuse of the Run and Action lifecycle | INV-HRN-02 | `test_an_agent_run_uses_only_the_statuses_the_lifecycle_already_has`, `test_the_harness_declares_no_table_and_no_column` |
| Provider-independent execution | INV-HRN-07 | `test_the_harness_imports_no_provider_no_tool_handler_and_no_network_client` and every engine test (a scripted provider) |
| Authorised native and MCP tool execution | INV-HRN-07 | `test_agent_mode_does_not_change_which_tools_a_model_may_call` (the engine's own routing and opt-in gate) |
| Operator-visible execution progress | INV-HRN-10 | `test_the_progress_of_*`, `test_progress_says_when_a_checkpoint_no_longer_matches_the_thread` |
| Durable checkpoints and persistent execution history | INV-HRN-03, INV-HRN-04 | `test_every_turn_and_action_of_an_agent_run_is_recorded_in_order`, `test_each_turn_boundary_has_a_checkpoint_that_recomputes_true`, `test_a_checkpoint_no_longer_verifies_when_a_row_it_covers_is_removed_or_changed` |
| Cancellation and explicit failure states | INV-HRN-05, INV-HRN-06, PI-15 | `test_every_way_an_agent_run_fails_is_an_explicit_status_with_a_reason_code`, `test_an_owner_cancel_from_another_process_stops_the_engine_and_ends_the_attempt` |

## 3. Decisions

- **D1. A module of Core, not a service.** The harness is the package
  `apps/core/src/api/entities_api/harness/`. It adds no process, no queue, no table, no column and
  no dependency (INV-HRN-02 proves the first and the last two for the code that is there). The
  request said that standalone does not have to mean a microservice; here it means that the harness
  has its own boundary (a package that imports only the database, the ledger service and fixed
  texts, INV-HRN-07) and its own spec. Rejected: a separate service (a second deployment unit, a
  network hop inside every write, a second place that must know the tenant rules).
- **D2. Activation is the Assistant's existing switch, read from the Run.** Core already has an
  explicit toggle: `Assistant.agent_mode`, copied onto `Run.agent_mode` when the Run is created
  (`RunService`, `agent_mode=assistant.agent_mode`) and used by the context builder to choose the
  autonomous instructions. The harness hooks that switch. The Run's snapshot is the only input, so
  a change to the Assistant starts and stops nothing for a Run that exists, and no request carries
  a switch. Consequence to know: an Assistant that already has the toggle on gets the harness for
  every new Run (a lease, ledger rows, a refusal of a second concurrent stream); M3. Rejected: a new
  flag on the request (it would let a caller change what the owner configured) and a new column (a
  schema release, and a second meaning of "agent").
- **D3. The lease is the attempt's heartbeat, read from the database.** The newest epoch of the Run
  is the lease; `last_seen_at` is renewed every 15 seconds while the worker works
  (`AGENT_HARNESS_HEARTBEAT_SECONDS`); the stall window is 120 seconds and never less than three
  beats (`AGENT_HARNESS_STALL_SECONDS`). The state is derived: `held`, `released` (the newest
  session event is a release: the Run was handed to the client), `stalled`, `ended`, `none`. Any
  Core process reads the same answer. Rejected: Redis or another store (a second source of truth
  that can disagree with the ledger and a new dependency the request forbade), and the Run's own
  `updated_at` (a long tool call writes nothing).
- **D4. The generation is the epoch number, and fencing is a row lock.** A takeover ends the old
  attempt as failed, begins the next one and records both. Every engine write carries its epoch id;
  `hooks.assert_current` reads the attempt under its row lock and the newest attempt under a lock,
  and refuses when a newer one exists (since 2026-12-22 under the Run's row lock first, D12). A write
  therefore lands before the takeover or waits for it and is refused. The lock order is Run, then open Actions, then the attempt, the order of every
  writer, so a cancel and a client's answer that meet cannot wait for each other. Measured on
  SQLite, which has no row locks: the suite proves the refusal and the order of the writes, not the
  locking; the locking was read (M6). *Corrected on 2026-12-22: it had been read wrongly. On a MySQL
  8.0 server the engine's own writes broke that order through the foreign key of each event, and a
  writer that had waited went on with what it had read before it waited; both are closed (GAP-73,
  GAP-74), the rule is PI-22 and D12 says how.*
- **D5. Recovery never replays.** An Action that was open when its worker was lost has an unknown
  outcome (the tool may have run). It is closed, the model is told once, the ledger says so, and no
  tool runs again. An Action whose tool the client runs and that still waits for the client is left
  alone. Rejected: re-running idempotent-looking tools (the platform cannot know which are), and
  asking the model to repeat the call (it can, after it has been told what is unknown).
- **D6. A checkpoint is a commitment, not a snapshot.** It stores identities and order (message id,
  sequence, role, tool call id; Action id, call id, tool name, turn), never content, so it is small,
  carries no secret and can be recomputed by anyone who can read the rows. It detects a removed,
  added or reordered row; it does not restore anything. Rejected: serialising the model context
  (large, holds content, and the platform already keeps it in the thread).
- **D7. Record at the write points, not in the engine.** `ActionService` and `RunService` are the
  only writers of Action and Run status; the engine, the cancel route, the client's tool-output
  route and the handlers all pass through them. Hooking them records a client-completed Action like
  a handler-completed one, ends the attempt in the transaction that cancels the Run (whichever
  process cancels), and cannot be bypassed by a new caller. Rejected: events written by the engine
  after the fact (lost when the process dies between the write and the event).
- **D8. The turn counter is the Run's.** The engine writes `current_turn` to the Run, but the Run
  read model (`projectdavid_common.schemas.runs_schema.Run`) has no `current_turn` field, so the
  value that comes back is always 0 and every call counts from zero. For an Agent Mode Run the
  session reads the column and the engine starts from it; ordinary chat keeps its behaviour (M4).
- **D9. The progress route is a read model.** `GET /v1/runs/{run_id}/harness` states the mode,
  status, turn and budget, attempt, lease, Actions by status, newest checkpoint and whether it still
  verifies, the failure reason code and message, and whether the Run is resumable. It reads rows
  that exist, owner-scoped (a foreign id answers like a missing one), and carries no content.
- **D10. Failure texts and codes are fixed.** Four texts in `safe_errors` (`RUN_STALLED`,
  `RUN_ALREADY_EXECUTING`, `RUN_SUPERSEDED`, `ACTION_OUTCOME_UNKNOWN`) and nine reason codes
  (`empty_reply`, `internal_error`, `max_turns`, `worker_lost`, `run_failed`, `cancelled`,
  `expired`, `lease_expired`, `outcome_unknown`; the coding agent added `context_exhausted`,
  `reply_cut_off`, `reply_broken`, `reply_withheld`, `model_away`, `billing_away` and `unverified`). The ledger refuses a detail that is not on its
  allow-list, so a harness event cannot carry a prompt, an argument, an output or an error text
  (INV-HRN-10; INV-ARC-03's scan covers the new code).
- **D11. Who schedules the recovery program.** `daemons/agent_run_recovery.py` lists by default
  and fails stalled Runs with `--apply`. Since 2026-12-26 (T020) the API's container runs it under
  supervisord beside the other daemons, with `--apply --serve`; an operator switches it off with
  `AGENT_RUN_RECOVERY_INTERVAL_SECONDS=0`. A Run that its owner continues is taken over without it.
- **D12. The writers of one Run take turns at its row, and read what is committed (2026-12-22).**
  Every transaction that writes to a Run's record asks MySQL for READ COMMITTED before its first
  statement (`db/isolation.py`) and takes the Run's row before the attempt's (PI-22). Rejected: a
  retry of a transaction that MySQL ended (it hides the wrong order, repeats what the caller has
  begun, and does nothing for a decision that rested on an old read, which fails nobody); READ
  COMMITTED for the whole engine (it changes every route of Core for a rule about one table's rows,
  and no reader of a page asked for it); and a lock in Redis (a second source of truth, D3).

## 4. Relation to each bounded context

| Context | Relation | What this change does there |
|---|---|---|
| [001 platform](../001-platform-baseline/spec.md) | Architecture rules apply | INV-ARC-01 (the harness imports under the canonical name), INV-ARC-02 (no status is added), INV-ARC-03 (fixed texts); the baseline's counts, context table, plan, data model, tasks and gap report name the new context |
| [002 identity-access](../002-identity-access/spec.md) | Consumed | Owner scoping of the progress route (INV-IAM-08's rule: a foreign id is a 404); an attempt is admitted through the ledger's erasure fence, so a quarantined account's Agent Mode Run gets no session (the ledger's INV-LED-08, unchanged) |
| [003 conversation](../003-conversation/spec.md) | Consumed | Checkpoints commit to message identities and order (`sequence_no`); the one message the harness writes (the unknown-outcome tool message) goes through `submit_tool_output`, the path every tool message uses |
| [004 agent-configuration](../004-agent-configuration/spec.md) | Consumed | `Assistant.agent_mode` is the explicit activation, snapshotted by the Run; `Assistant.max_turns` stays advisory but for coding Runs (M1); the tool opt-in of the Assistant is unchanged (INV-HRN-07) |
| [005 run-execution](../005-run-execution/spec.md) | Extended | The Run and Action lifecycle is reused unchanged; `RunService` ends the attempt in the transition (PI-15), carries the generation fence and writes the turn; `ActionService` records Actions; a new read route |
| [006 execution-ledger](../006-execution-ledger/spec.md) | Extended | Epochs are attempts and leases, a new non-ephemeral actor slot `agent`, fourteen event types, two allow-listed keys; the reconciler is unchanged |
| [007 inference-accounting](../007-inference-accounting/spec.md) | Not changed | Admission, dispatch and settlement of a model call are untouched; the turn events and the inference attempts share the Run id; a model call is not an Action (row 8) |
| [008 knowledge](../008-knowledge/spec.md) | Not changed | `file_search` is a tool under the same gate |
| [009 tool-integration](../009-tool-integration/spec.md) | Consumed | The opt-in gate, the authorised consumer tools and MCP are the same in both modes; a tool call that was open when its worker was lost is never re-sent to an MCP server (INV-HRN-09) |
| [010 training](../010-training/spec.md) | Not changed | No relation |
| [011 distribution-licensing](../011-distribution-licensing/spec.md) | Not changed | The harness ships in the Core image; it adds no key, no licence check and no generated setting |
| [012 client-sdk](../012-client-sdk/spec.md) | Not changed | No status is added (PI-11); the SDK has no method for the progress route (M5) |
| [013 execution-sandbox](../013-execution-sandbox/spec.md) | Consumed | Code that a model wrote still runs only in the sandbox; the sandbox call of a lost worker is never repeated (INV-HRN-09), and the sandbox's own disposal (PI-14) is what ends a process the worker left |
| [014 agent-harness](spec.md) | Owner | INV-HRN-01 to 10, PI-15, GAP-27 to GAP-30 |

## 5. Assumptions made (no sign-off was waited for)

- The existing `Assistant.agent_mode` toggle is the "explicit Agent Mode activation" of the
  request (D2). A request-level switch was not added.
- One execution attempt per call that executes a Run from `queued` or after a takeover; a call that
  continues a Run that its worker handed to the client continues the same attempt.
- A tool that the client runs (a consumer function) is an Action that waits for the client, not a
  lost one.
- The defaults (15 s heartbeat, 120 s stall window, 3600 s before the recovery program fails a Run)
  are reasonable and settable; they were not measured against production latencies.
- Evidence anchoring and the security assessment are out of scope, as the request says.

## 6. Left to the maintainer

- **M1.** `Assistant.max_turns` is advisory (the engine's default is 200; only research workers
  read the field). Making it a limit changes ordinary chat. The harness counts against the
  engine's `max_turns`. Since 2026-12-23 the field is the budget of a Run that declares the coding
  tool, when it is more than one (016 D102, INV-COD-38). Decided on 2026-12-26 (T017): for every
  other Run it stays advisory, because a limit would end Runs of Assistants that work today.
- **M2.** The route `deepseek-ai/deepseek-flash` calls `stream_flash` outside the loop with tools
  disabled; Agent Mode does not apply to it. Decide whether it should enter the loop. Settled on
  2026-12-26 (T019): the route could not be built and is refused now, so nothing leaves the loop. Since
  2027-01-01 a worker of the engine serves DeepSeek's API (005 T123), and Agent Mode applies to it.
- **M3.** Hooking the existing toggle changes behaviour for Assistants that already have it on:
  a lease and a refusal of a second concurrent stream of the same Run, ledger rows, and the purge
  daemon no longer deletes such a Run (it skips Runs that have ledger events; their structured
  events are kept 365 days). An Assistant that is switched off in the middle of a Run is not
  checked again by the engine (its gate reads the Assistant), which skips the lease for the rest of
  that call; the hooks still record, because they read the Run.
- **M4.** The `Run` read model lacks `current_turn` (published in `projectdavid-common`). Adding it
  fixes the budget for ordinary chat too and needs a release of that package.
- **M5.** No SDK method for `GET /v1/runs/{run_id}/harness`; an SDK change releases a package.
- **M6.** The fence is linearisable on MySQL because every check reads under row locks and the lock
  order is fixed; the suite's database (SQLite) cannot prove locking. A concurrency harness on MySQL
  would (the same gap exists for the rest of Core, see the notes on the portal's PostgreSQL harness).
  *On 2026-12-22 the lease, the fence and every meeting of two writers were run on a MySQL 8.0 server
  by hand: the order was not what this said, and two writers could each believe that a Run was
  theirs (GAP-73, GAP-74). On the changed code no meeting fails or leaves a wrong record, and the
  suite now reads the order off the statements that Core sends (`test_run_record_locks.py`). Since the
  same day it also runs them on a MySQL server in CI, with every change (`test_mysql_meetings.py`, 001:
  T043): each writer beside the owner's cancel, another worker and itself, at each step of both. The
  first run found one meeting that the runs by hand had missed, a tool's answer beside a takeover
  (GAP-78), because `hooks.assert_current` came to the attempt's row from another side.*
- **M7.** Exactly-once recovery of a tool with an external effect needs a contract with the tool
  (an idempotency key that the tool honours). MCP defines none.
- **M8.** Settled on 2026-12-26 (T020): a supervisord program in the API's container (D11).
- **M9.** A `completed` Run keeps the Actions that still wait for a client (the lifecycle does
  today); an operator may prefer that completion closes them. Decided on 2026-12-26 (T022): both
  stay as they are. A Run with ledger events is kept while its events are (365 days), and a
  completed Run keeps the Action that its client may still answer.
- **M10.** Repository rules: the root `AGENTS.md` still says that `packages/` and `apps/` are not
  edited until the cutover (this and earlier convergence pull requests edit `apps/core`), and
  `apps/core/AGENTS.md` points to governance documents in a private repository that this work could
  not read. *Done on 2026-12-16 in the execution-authority change, on the maintainer's decision (015
  research.md, D25): the instruction files now say how the repository works.*

Added on 2026-12-26, from `dev` at e0e16e4:

- **Heartbeat drain (c8effec, made without a specification).** `close()` used to cancel the heartbeat
  task, which does not stop the database write that the task had handed to a thread; `release()`
  could then record the hand-over and a late renewal touch the lease afterwards. It now sets the stop
  event and waits, shielded, for the task, and `release()` calls it first (FR-013). The wait has no
  bound of its own: it lasts as long as the database takes to answer or refuse the renewal.
- **What a takeover does not answer** (T036) and **what the recovery scan can miss** (T037) are in
  the spec's edge cases.

## 7. Alternatives considered

| Alternative | Why not |
|---|---|
| A separate agent service | A new deployment unit and a network hop in every write; the request says standalone need not mean a microservice |
| A lease in Redis | A second source of truth beside the ledger, a new dependency, and a lease that can disagree with the epoch it protects |
| New tables for sessions, checkpoints and leases | A schema release (the ORM is a published wheel) for facts the ledger already stores; INV-HRN-02 forbids it |
| Event sourcing and replay | A model is not deterministic and a tool has side effects; replay would repeat both |
| Checkpoints that serialise the context | Large, content-bearing and redundant with the thread |
| An inference as an Action | Clients list Actions to find tool calls; a new row kind changes ordinary chat |
| A request-level Agent Mode switch | A caller could change what the owner configured |
