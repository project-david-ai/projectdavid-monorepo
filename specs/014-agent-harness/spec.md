# Feature Specification: Agent harness (Agent Mode execution)

**Feature Branch**: `014-agent-harness`

**Created**: 2026-12-15

**Status**: Implemented. An Assistant that has Agent Mode on gets a harness around every Run that it
starts: one worker at a time, a record of every step, a checkpoint at every turn boundary, a way to
stop that works from any process, and an explicit end. Ordinary chat is not changed. All eleven
registered gaps of this context are closed (GAP-27 to GAP-30, GAP-65, GAP-71, GAP-73, GAP-74,
GAP-121, and GAP-208 and GAP-209, which a second reading of the code found on 2026-12-26).
The decisions that belong to the maintainer are listed in [research.md](research.md).

**Input**: The feature request "Project David Agent Harness" (from the short-term deliverable "Agent
Mode MVP" of 2026-12-04; priority high; target repository `projectdavid-core`, which is `apps/core`
here): extract and evolve the agentic execution loop that exists into a first-class,
provider-independent agent harness, and investigate, before introducing any mechanism, whether the
loop already has checkpoints, crash-safe resumption, idempotent recovery and worker leases. The
maintainer asked for every Spec Kit artifact, the constitution included, to be updated and for the
implementation to be completed in one pull request. Evidence anchoring and the independent security
assessment are out of scope. The investigation and its classification are in
[research.md](research.md).

An Agent Mode Run is a Run whose Assistant has the Level 3 switch on (`Assistant.agent_mode`): it
loops through model turns and tool Actions, up to hundreds of turns, calls tools that have side
effects and can outlive the process that began it. Until now nothing made that safe: no one owned a
Run that was executing, a worker that died left its Run `in_progress` and its Actions open for ever,
nothing recorded the steps, and the turn budget restarted at every call. This context specifies the
harness that fixes that without adding a lifecycle, a table or a service: a package of Core
(`apps/core/src/api/entities_api/harness/`) that hooks the loop and the two services that write a
Run's and an Action's status, and reuses the execution ledger. Its rules are the invariants
`INV-HRN-01` to `INV-HRN-10` and the process invariant `PI-15` in
[contracts/invariants.md](contracts/invariants.md), proved by `tests/invariants/test_agent_harness.py`
(offline, in every CI run). Where the code does not keep a rule the rule still stands, and the
shortfall is a registered gap or, until it is registered, a task; no registered gap is open.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Agent Mode is explicit, and ordinary chat does not change (Priority: P1)

An owner turns Agent Mode on for an Assistant. Runs of that Assistant are executed by the harness;
Runs of every other Assistant are executed exactly as before. Nothing in a request can switch the
harness on, and switching the Assistant on later starts nothing for a Run that exists.

**Why this priority**: the harness must not be able to break the product that already works, and an
agent behaviour that a caller could trigger would let a caller change what the owner configured.

**Independent Test**: `cd tests/invariants && python -m pytest test_agent_harness.py -k
"stored_affirmative or leaves_no_trace or standard_mode or leave_an_ordinary_run or statuses or
declares_no_table or revived or delegated_child"`.

**Acceptance Scenarios**:

1. **Given** a Run whose stored mode is `autonomous`, `1`, `true` or a true boolean, **When** the
   mode is read, **Then** it is Agent Mode; a stored `standard`, `0`, `false`, a false boolean, an
   empty string, an unknown word or no value is ordinary chat (INV-HRN-01).
2. **Given** an Assistant without Agent Mode, **When** a Run is executed, **Then** there is no
   session, no attempt, no actor, no event and no turn number, and the Actions say turn 0 as they
   did (INV-HRN-01).
3. **Given** a Run that was created in standard mode and an Assistant that is now in Agent Mode,
   **When** the engine executes the Run, **Then** nothing of the harness starts: the Run's own
   snapshot decides (INV-HRN-01).
4. **Given** a Run that is in the ledger for another reason (a research delegation), **When** its
   Actions and status change, **Then** the harness records and ends nothing, and a delegated child
   of an Agent Mode Run gets no session of its own (INV-HRN-01).
5. **Given** an Agent Mode Run that fails, is cancelled or completes, **When** its statuses are
   read, **Then** they are Run statuses and Action statuses that existed before, its attempts are
   ordinary ledger epochs, the harness declares no table and no column, and a late write cannot
   revive a cancelled Run (INV-HRN-02).

---

### User Story 2 - The harness adds nothing between the engine, its providers and its tools (Priority: P1)

The harness works with whichever provider the engine streams from and whichever tool the model
calls. It does not change who may call which tool, and it does not widen who may see a Run.

**Why this priority**: tenant isolation and the tool opt-in are what the platform sells; a harness
that could call a provider or a tool, or that changed the gate, would be a second path to both.

**Independent Test**: `cd tests/invariants && python -m pytest test_agent_harness.py -k
"imports_no_provider or which_tools or another_tenants_run"`.

**Acceptance Scenarios**:

1. **Given** the modules of the harness, **When** their imports are read, **Then** they name the
   database, the execution ledger service, the request-activity helper, the logger and the fixed
   texts, and no provider client, tool handler, router or network library (INV-HRN-07).
2. **Given** a model that names a platform tool its Assistant did not declare, **When** the engine
   routes the call in Agent Mode and in ordinary chat, **Then** both refuse it with the same text
   and create no Action (INV-HRN-07).
3. **Given** a Run that belongs to another tenant, **When** its progress is requested, **Then** the
   answer is the one for a Run that does not exist (INV-HRN-07).

---

### User Story 3 - Every step is recorded, and each turn boundary is a checkpoint that can be checked (Priority: P1)

After a crash, a cancellation or a dispute, an operator can read what the agent did, in order, and
can show that the rows it relied on were not removed or reordered.

**Why this priority**: an agent loops for up to hundreds of turns and acts on a tenant's behalf;
without a durable, ordered record nothing can be reconstructed or defended.

**Independent Test**: `cd tests/invariants && python -m pytest test_agent_harness.py -k
"recorded_in_order or hash_chain or one_transaction or client_completes or only_the_terminal or
handoff or turn_boundary or no_longer_verifies or known_answer"`.

**Acceptance Scenarios**:

1. **Given** an Agent Mode Run of two tool turns and an answer, **When** its events are read,
   **Then** the start of each turn, the start and the end of each Action and each turn boundary are
   there in order, under one actor that stands for the Run's Assistant, in the attempt's hash chain,
   and each Action carries the number of the turn that asked for it (INV-HRN-03).
2. **Given** an Action write whose event cannot be written, **When** the write is attempted,
   **Then** neither lands (INV-HRN-03).
3. **Given** an Action that the client completes through the API, or completes twice, **When** the
   record is read, **Then** it shows the end once, like an Action that a handler completed
   (INV-HRN-03).
4. **Given** a turn that goes on and a turn that hands a tool to the client, **When** the turn
   ends, **Then** each leaves a checkpoint (`continue`, `handoff`) with an identifier made of the
   attempt, the turn and the last message of the thread, and a SHA-256 that recomputes true
   (INV-HRN-04).
5. **Given** a checkpoint, **When** a message or an Action that it covers is removed or changed,
   **Then** recomputing it gives a different digest, and a later checkpoint that covers other rows
   is not affected (INV-HRN-04).

---

### User Story 4 - An agent run never ends silently, and a cancel is final (Priority: P1)

Whichever way the engine stops, the Run is completed, failed with a reason, cancelled or waiting for
its client. Nothing is left open, and an owner's cancel from any process stops the agent.

**Why this priority**: the request asks for cancellation and explicit failure states; a Run that
stays `in_progress` for ever, or Actions that no one will ever complete, are what operators see today.

**Independent Test**: `cd tests/invariants && python -m pytest test_agent_harness.py -k
"every_way_an_agent_run_fails or has_left or dead_tool or turn_budget or not_ended_unless or
owner_cancel or cancelling_a_run or goes_away or never_opened or nobody_continues or only_lists or
keeps_an_action"`.

**Acceptance Scenarios**:

1. **Given** an empty reply, a provider failure or the turn limit, **When** the engine stops,
   **Then** the Run is `failed` with its fixed text and the ledger carries the reason code
   `empty_reply`, `internal_error` or `max_turns`, or, for a coding Run that had no try left, `reply_cut_off`,
   `reply_broken`, `reply_withheld`, `model_away` or `billing_away`, whichever its last call met (INV-HRN-05).
2. **Given** a tool that died after it started, **When** the Run fails, **Then** its Action is
   closed as failed with the reason `outcome_unknown` in the same transaction, before the outcome
   event (INV-HRN-05, PI-15).
3. **Given** a provider or a tool that said something with a hostname in it, **When** the Run
   fails, **Then** that text reaches neither the client, nor the Run, nor the ledger (INV-HRN-05).
4. **Given** a Run that uses two of three turns in a call, hands a tool to its client and is called
   again, **When** the second call runs, **Then** it has one turn left, and the turn numbers go on
   (INV-HRN-05; GAP-30 closed).
5. **Given** a worker that was lost and that nobody continues, **When** the recovery program runs
   with `--apply`, **Then** the Run is failed with the reason `worker_lost`, its open Actions are
   closed and its attempt ends in one transaction; run without `--apply` it only lists
   (INV-HRN-05, PI-15).
6. **Given** an owner who cancels a Run from another process, or a client that goes away (unless
   the Run is a coding Run that its owner streamed to keep running, 016 T080), **When** the engine
   reaches its next check, **Then** it stops, starts no Action, records nothing after the outcome,
   the Run's open Actions are cancelled with the reason `cancelled`, and its actor is retired
   (INV-HRN-06, PI-15).
7. **Given** a cancelled Run, **When** anyone asks the engine to execute it, **Then** no session
   opens and nothing is recorded (INV-HRN-06).
8. **Given** the ledger cannot record the outcome, **When** a Run is moved to a terminal status,
   **Then** the Run keeps its status (PI-15; GAP-29 closed).

---

### User Story 5 - One worker executes a Run, a lost worker is noticed and fenced out, and nothing is replayed (Priority: P1)

A Run is executed by one worker at a time. If that worker disappears, the next call takes the Run
over, closes what was left open without running it again, and the old worker, if it was only slow,
can no longer write.

**Why this priority**: a tool with a side effect that runs twice, or a Run that nobody notices is
lost, are the failures that make an agent unusable in production.

**Independent Test**: `cd tests/invariants && python -m pytest test_agent_harness.py -k
"holds_the_lease or held_released or stall_window or goes_stale or taken_over or carries_its_attempt
or renews or cannot_open or lost_worker_left_open or still_waits_for_its_client_is_not_failed or
second_recovery or did_write or between_the_scan"`.

**Acceptance Scenarios**:

1. **Given** a worker that renews the lease of a Run, **When** a second call asks to execute it,
   **Then** the call is refused in fixed words before it touches the Run, and the Run, its Actions
   and the thread are as they were (INV-HRN-08; GAP-28 closed).
2. **Given** a Run that was handed to a client, **When** the client answers and the Run is called
   again, **Then** the same attempt continues, however long ago the hand-over was (INV-HRN-08).
3. **Given** a lease that nobody renewed for the stall window (120 seconds, never less than three
   heartbeats of 15), **When** the next call arrives, **Then** it takes over: the old attempt ends
   as failed, a new attempt begins, and the expiry and the recovery are recorded (INV-HRN-08).
4. **Given** a worker that was taken over and wakes up, **When** it writes the Run, an Action or a
   message of the thread (a tool's answer, the model's reply), **Then** the write is refused under
   the attempt's row lock, the engine stops without writing, and a write that names no attempt (an
   owner's, a client's) is never refused (INV-HRN-08; GAP-71 closed).
5. **Given** a worker that works, **When** a turn takes longer than the stall window, **Then** its
   heartbeat keeps the lease, and it stops renewing when the engine stops, also when it stops because
   the client of the Run went away (INV-HRN-08; GAP-121 closed).
6. **Given** an account under erasure, **When** its Agent Mode Run is executed, **Then** the ledger
   admits no attempt, the engine does not execute the Run and fails it in fixed words (INV-HRN-08).
7. **Given** Actions that a lost worker left open (one begun, one only asked for), **When** the next
   call takes the Run over, **Then** each is closed as failed with the result `{"outcome":
   "unknown"}`, the thread gets one tool message in fixed words for each call that has no answer,
   the ledger records each as unresolved with the reason `outcome_unknown`, and no tool runs again
   (INV-HRN-09; GAP-28 closed). The same holds for a call of the lost worker's reply that had no
   Action yet, one whose Action had ended before its answer was written, and one that an earlier
   takeover left because it stopped between its writes (GAP-208 closed).
8. **Given** an Action whose tool the client runs and that still waits for it, or a call whose answer
   the lost worker had already written, **When** the Run is taken over, **Then** the first is left
   alone and the second gets no second message (INV-HRN-09).

---

### User Story 6 - An operator can see how far an agent run has got, without content (Priority: P2)

Someone who runs the platform can see, for one Run, its mode and status, how many turns it has used,
which attempt it is on, whether a worker holds it, what its Actions are doing, whether its newest
checkpoint still matches the thread, why it failed, and whether it can be continued.

**Why this priority**: the request asks for operator-visible progress; the data already exists, it
only has to be shown, safely.

**Independent Test**: `cd tests/invariants && python -m pytest test_agent_harness.py -k
"progress_of or progress_says or carry_no_prompt"`.

**Acceptance Scenarios**:

1. **Given** an ordinary Run, **When** its progress is requested, **Then** the answer states its mode
   and status only (INV-HRN-10).
2. **Given** a finished Agent Mode Run, **When** its progress is requested, **Then** it states the
   turn and the budget, the attempt and the number of attempts, the lease, the Actions by status,
   the newest checkpoint and that it verifies, and no failure (INV-HRN-10).
3. **Given** a failed Run, **When** its progress is requested, **Then** it states the reason code and
   the fixed message (INV-HRN-10).
4. **Given** a Run whose worker was lost, **When** its progress is requested, **Then** the lease is
   `stalled` and the Run is `resumable` until someone continues it (INV-HRN-10).
5. **Given** a message that was removed from the thread, **When** progress is requested, **Then** the
   newest checkpoint says that it no longer verifies (INV-HRN-10).
6. **Given** Runs whose tools received a distinctive argument and whose provider or tool raised a
   distinctive error, **When** the events and the progress are read, **Then** neither string is in
   them (INV-HRN-10).

### Edge Cases

- **The Assistant is switched off in the middle of a Run.** The engine reads the Assistant's setting
  once per call to decide whether to look at the Run at all; the Run's own snapshot decides what
  the harness does. A call that starts after the switch-off does not open a session for the rest
  of that call, while the hooks keep recording what they see because they read the Run (research.md,
  M3).
- **The Run waits for its client for a long time.** A released lease is never stalled: the client may
  answer a day later and the same attempt continues. The purge daemon's rule for zombie
  `pending_action` Runs (24 hours) still applies, and it skips Runs that have ledger events.
- **A call arrives while the Run waits for its client.** The same attempt continues; a second call
  while a worker holds the Run is refused.
- **A takeover of a worker that was only slow.** The slow worker is fenced: its next write, and its
  next checkpoint, turn record or release, raise a refusal and its engine stops with a fixed error
  frame. Presumed lost is not proved lost; the fence is what makes the presumption safe.
- **The ledger cannot be written.** A status change that must also end the attempt does not land
  (PI-15); an Action write that must also record its event does not land (INV-HRN-03). A failed
  heartbeat is logged and retried at the next beat; if the database is unreachable for the stall
  window the worker is presumed lost and fenced when it returns.
- **Clocks.** The lease is measured with the wall clock of the Core process that reads it; Core
  processes are assumed to agree to within a small fraction of the stall window.
- **A tool that the client runs.** Its Action waits for the client (status `pending`); a takeover
  leaves it alone, and only a Run that ends without completing closes it.
- **A Run that completes while an Action still waits for a client.** Completion is the engine's own
  verdict: it changes no Action (research.md, M9) and ends the attempt.
- **No model route leaves the loop.** `deepseek-ai/deepseek-flash` was streamed outside the engine
  with tools disabled. It could not be built (005 T066) and was not served from 2026-12-26 until a worker
  of the engine took its place on 2027-01-01 (005 FR-032), so every Run is executed by the engine
  (research.md, M2).
- **Delegated Runs.** The Run of a research worker is part of its parent's execution; it gets no
  session and the harness records nothing for it.
- **The calls of an Agent Mode Run are accounted under the attempt's actor.** The engine binds the
  actor of the attempt to the Run's accounting when it opens the attempt, before any model call,
  and a supervisor that a role activates replaces it for its turn; the usage ledger verifies each
  call against that live actor. Until 2026-12-19 only supervisors were bound, so the ledger refused
  every managed call of an Agent Mode Run (GAP-54 of [007](../007-inference-accounting/spec.md),
  INV-INF-02, closed by the coding agent's phase 3).
- **A coding Run's context no longer fits** ([016](../016-coding-agent/spec.md), phase 3). The
  condensation's records (`context_masked`, `context_truncated`, and `context_summarised`, which
  the harness writes with the summary's message in one transaction) are events of the attempt like
  any other; when the system message, the task, the request and the newest exchange alone do not
  fit, no call is sent and the Run fails with its fixed text and the reason code
  `context_exhausted` (016: INV-COD-12, INV-COD-13).
- **The owner's messages to a working coding Run** ([016](../016-coding-agent/spec.md), T079,
  steering). At a turn boundary, after the turn's checkpoint, the engine takes in the messages that
  wait for the Run, and the harness writes them as `user` messages of the thread together with a
  `coding_steering_taken` event of the attempt (`HarnessSession.take_in`), under the attempt's
  fence: a superseded attempt writes nothing and leaves them for the attempt that holds the Run.
  The queue is the coding tool's own, so the harness still adds no queue (016: PI-20).
- **Coding Runs that keep running when their stream closes** ([016](../016-coding-agent/spec.md),
  T080). A coding Run that its owner streams with `keep_running` is the one Run that a client
  going away does not cancel (INV-HRN-06 restated): its attempt runs in a task of the API's
  process, and the owner's cancel, the Run's own end or a stop of the process ends it, the cancel
  honoured at the engine's next check from any process as before. The task and the buffer of its
  frames are the coding tool's own; the harness package is unchanged and still adds no table, no
  status, no queue and no process (016: PI-21).
- **Explorer sub-runs** ([016](../016-coding-agent/spec.md), T081). An explorer of a coding Run is
  an Agent Mode Run of its own, with its own attempt and lease, since the harness opens none for a
  delegation's child and Core admits a coding call only under the Run's own attempt (016 E60); it
  is bound to its Run by the engine's metadata, never by a delegation link. When the engine ends
  an explore call's Action, the harness's Action hook writes a `coding_explore_finished` event of
  the attempt with counts and the outcome. The harness still adds no table, no status, no queue
  and no process: an explorer is an ordinary Run that the same engine runs (016: INV-COD-28).

- **What a takeover answers.** A takeover answers from the replies of the Run, not only from the
  Actions that are still open: every call that no later tool message answers gets the fixed words,
  where "later" means after the last reply that asked for the call's id, since some providers use
  an id again. A call that waits for its client is not answered, and a second takeover writes
  nothing twice (INV-HRN-09; GAP-208 closed).
- **A recovery scan over many waiting Runs.** An attempt handed back to a client waits with no time
  limit, so such attempts become the oldest of all. The scan leaves them out in its query and counts
  its `--limit` over the stalled Runs only, so they cannot hide a lost worker (INV-HRN-05; GAP-209
  closed).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (activation): An Agent Mode Run is a Run whose stored snapshot says so; the snapshot is
  the only input, no request carries a switch, a later change of the Assistant starts nothing for a
  Run that exists (switching it off in the middle of a Run is the edge case above), and a Run that
  is not in Agent Mode gets no session, attempt, actor, event or turn number. Invariant:
  INV-HRN-01.
- **FR-002** (reuse): The harness MUST run on the Run and Action statuses and the ledger epochs that
  exist, declare no table and no column, and let no write revive a cancelled Run. Invariant:
  INV-HRN-02.
- **FR-003** (record): Each turn, each Action (start and terminal status) and each turn boundary of
  an Agent Mode Run MUST be an event of the Run's attempt, in the transaction that makes the step,
  under one actor that stands for the Assistant; an Action completed by a client is recorded like one
  completed by a handler, once; every Action carries the turn that asked for it. Invariant:
  INV-HRN-03 (GAP-27 closed).
- **FR-004** (checkpoint): Each turn boundary MUST be a checkpoint event with an identifier and a
  SHA-256 over the thread's rows since the previous checkpoint and the turn's Actions, in the
  ledger's canonical form, that can be recomputed and that does not change between releases.
  Invariant: INV-HRN-04 (GAP-27 closed).
- **FR-005** (end): A Run that an Agent Mode engine stops executing MUST be terminal with a fixed text
  and a reason code, or waiting for its client; it MUST leave no Action open; nothing that a provider
  or a tool said may reach the client, the Run or the ledger; the turn budget MUST belong to the Run.
  Invariants: INV-HRN-05 (GAP-29, GAP-30 closed), PI-15.
- **FR-006** (cancel): An owner's cancel, from any process, and a client that goes away MUST cancel the
  Run, its open Actions and its attempt, retire its actor, stop the engine at its next check and
  leave nothing recorded after the outcome; a cancelled Run MUST get no session. Invariants:
  INV-HRN-06, PI-15 (GAP-29 closed).
- **FR-007** (boundary): The harness MUST NOT import a provider, a tool handler, a router or a network
  client, MUST NOT change which tools a model may call, and its read model MUST answer a foreign Run
  like a missing one. Invariant: INV-HRN-07.
- **FR-008** (lease and fence): One worker MUST execute a Run: the newest attempt is its lease, kept by
  a heartbeat; a second call MUST be refused while it is held; a stalled lease MUST be taken over by a
  new attempt; every engine write MUST carry its attempt and be refused under the attempt's lock once
  a newer one exists; an engine that cannot open its session MUST NOT execute the Run; the recovery
  program MUST reread the lease under the Run's lock. Invariant: INV-HRN-08 (GAP-28 closed).
- **FR-009** (no replay): What a lost worker left open MUST be closed as an unknown outcome and told to
  the model once, for every call of the Run that no tool message answers, and no tool MUST run again;
  an Action that waits for the client MUST be left alone. Invariant: INV-HRN-09 (GAP-28, GAP-208
  closed).
- **FR-010** (progress): The progress of an Agent Mode Run MUST be readable by its owner and MUST carry
  no content. Invariant: INV-HRN-10.
- **FR-011** (one transaction): Whichever process ends an Agent Mode Run, its status, its open
  Actions, its outcome event, its actor and its attempt MUST change together. Invariant: PI-15.
- **FR-012** (compatibility): The Run, Action and ledger routes, the SDK and the status vocabulary
  MUST be unchanged. Proved by the existing suites (INV-RUN-01 to 07, INV-LED-01 to 08, PI-11) and by
  INV-HRN-01 and INV-HRN-02, not by a rule of this context alone.
- **FR-013** (release and close): Before a session hands the Run back or closes, its heartbeat MUST
  be stopped and a renewal that is under way MUST be waited for, so that no renewal follows a release;
  a close that is itself cancelled MUST NOT cancel the renewal. Invariant: INV-HRN-08. From `dev` at
  e0e16e4 (c8effec).

### Key Entities *(include if feature involves data)*

- **AgentSession** (aggregate): the harness's view of one Agent Mode Run while an engine executes it:
  the Run's snapshot, its turn, its record and its outcome. It has no table: it is the Run, its
  Actions and the events of its attempts.
- **ExecutionLease** (aggregate): who may execute the Run now: its newest attempt (epoch), renewed by
  a heartbeat, with the attempt number as the generation.
- **AgentCheckpoint** (aggregate): the commitment that a turn boundary leaves: an identifier, the
  turn, the outcome and a digest of the rows it covers.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All eleven invariants of the context (`INV-HRN-01` to `INV-HRN-10`, `PI-15`) are proved
  by at least one test (86 test functions, 194 cases, 73 of them on a MySQL server, none an expected
  failure); checked by `test_registry.py`.
- **SC-002**: All 120 required harness mutants are killed, as an unprivileged user as in CI; checked
  by `python mutation/run_kill_list.py --context harness` (CI runs the kill list nightly).
- **SC-003**: GAP-27 (high), GAP-28 (high), GAP-29 (medium) and GAP-30 (medium), and what was found
  later (GAP-65, GAP-73 and GAP-74, high, and GAP-71 and GAP-121, medium), and GAP-208 and GAP-209 (medium), are closed with regression tests and
  required mutants; no gap of the context is open and none is encoded as a strict expected failure.
- **SC-004**: Ordinary chat is the same: every other test of the invariant suite (run as a whole,
  including the rest of the context suites) passes unchanged, and so do the Core unit tests. Four
  of those, which copy the engine's loop with a stand-in for `self`, gained the attribute that the
  loop now reads (`assistant_config`, an Assistant that is not in Agent Mode) and no expectation
  changed (tasks T011). The cost to ordinary chat is one indexed read of the Run row for each
  Action that it creates or ends (plan, Performance Goals).
- **SC-005**: The harness adds no table, column, route other than the progress route, status, process,
  queue or dependency (INV-HRN-02, INV-HRN-07; `git diff --stat` shows `apps/core` and the tests
  only, and no change to `packages/` or to a lockfile).
- **SC-006**: Every one of the twelve capabilities that the request asked about is classified, with
  source references and a reproducible command, in [research.md](research.md).

## Assumptions

- The existing `Assistant.agent_mode` toggle is the "explicit Agent Mode activation" of the request;
  a request-level switch was not added ([research.md](research.md), D2).
- The lease is the heartbeat of the attempt in the database, not a second store; the defaults (15
  seconds, 120 seconds, 3600 seconds for the recovery program) are settable with
  `AGENT_HARNESS_HEARTBEAT_SECONDS` and `AGENT_HARNESS_STALL_SECONDS` and were not measured against
  production latencies.
- Core processes that share a database agree on the time to within a small fraction of the stall
  window.
- The suite's database is SQLite, which has no row locks: the refusal of an old generation, the
  order of the writes and the order of the row locks, read off the statements that Core sends
  (PI-22), are proved on it; the locking itself, which makes them linearisable, is proved on a MySQL
  server, where each writer of a Run meets the owner's cancel, another worker and itself, two at a time
  ([research.md](research.md), M6).
- Other bounded contexts reach this one through the Run and Action services and the ledger:
  [002-identity-access](../002-identity-access/spec.md) (owner scoping, the erasure fence),
  [003-conversation](../003-conversation/spec.md) (the thread that a checkpoint commits to),
  [004-agent-configuration](../004-agent-configuration/spec.md) (the Assistant's mode and tools),
  [005-run-execution](../005-run-execution/spec.md) (the lifecycle, PI-15),
  [006-execution-ledger](../006-execution-ledger/spec.md) (epochs, actors, events),
  [007-inference-accounting](../007-inference-accounting/spec.md) (model calls are accounted, not
  Actions), [009-tool-integration](../009-tool-integration/spec.md) (the tool gate and MCP),
  [012-client-sdk](../012-client-sdk/spec.md) (no new status) and
  [013-execution-sandbox](../013-execution-sandbox/spec.md) (generated code is never run again).
- The decision about which tools a model may call, and the list of Run metadata that a client may
  not write, are made by two modules that import nothing that executes, so the harness consumes
  them and owns no copy ([015-execution-authority](../015-execution-authority/spec.md),
  INV-AUT-10). The proof here that Agent Mode changes no tool rule (INV-HRN-07) passes unchanged.
  `current_turn` is the engine's: a field patch that names it is refused whole with a 422, so the
  turn budget binds the Run's owner as well (INV-AUT-14, GAP-39).
