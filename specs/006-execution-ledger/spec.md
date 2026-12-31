# Feature Specification: Execution ledger

**Feature Branch**: `006-execution-ledger`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature). Extended on
2026-12-26 from `dev` at e0e16e4.

**Input**: The Execution ledger bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

The Execution ledger records how runs actually executed: one epoch per run attempt, the actors
(assistant slots) that worked in it, an append-only event chain, the delegations from a parent
run's action to a child run, and evidence retention holds. It conforms to Run execution
([005](../005-run-execution/spec.md)), honours the erasure fence of Identity and access
([002](../002-identity-access/spec.md)) and feeds lineage to Inference accounting
([007](../007-inference-accounting/spec.md)). Its rules are the invariants `INV-LED-01` to
`INV-LED-09` and the process invariants `PI-05`, `PI-07` and `PI-22` in
[contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_execution_ledger.py`, for `INV-LED-09`
`tests/invariants/test_evidence_retention.py` and, for `PI-22`,
`tests/invariants/test_run_record_locks.py`.

**Updated 2026-12-26**: passages marked "from dev at e0e16e4" were reverse engineered at that commit
(what deep research writes into the ledger, what the evidence expiry does). The one writer of a Run that
did not keep PI-22 does since 2026-12-26 (GAP-166, [tasks.md](tasks.md) Phase 5).

**Updated 2026-12-31**: evidence goes after a year and an operator can hold it (User Story 6, FR-014,
FR-015, INV-LED-09; GAP-261, [tasks.md](tasks.md) Phase 6). Until then nothing removed any of it.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Each attempt is recorded once and stays recorded (Priority: P1)

Operators and billing read which attempt of a run did what. Epochs are numbered per run, a
finished epoch is never reused, its outcome is written once, and actor slots keep one role,
one lifecycle and one identity snapshot.

**Why this priority**: billing disputes and incident reviews depend on attempts that cannot be
merged, reopened or relabelled after the fact.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_ledger.py -k
"epoch or actor"`.

**Acceptance Scenarios**:

1. **Given** a run with a terminal epoch, **When** execution reserves again without an explicit
   new attempt, **Then** the ledger refuses; with one, **Then** the next epoch number is used
   (INV-LED-01).
2. **Given** a terminal epoch, **When** a different outcome is written, **Then** it is a
   conflict; the same outcome again is accepted without re-stamping the end time (INV-LED-02).
3. **Given** an actor slot, **When** it is reserved again with another role or another lifecycle
   policy, after it was retired, or in a finished epoch, **Then** the ledger refuses
   (INV-LED-03); **When** its assistant snapshot is rewritten, **Then** the ledger refuses
   (INV-LED-04).

---

### User Story 2 - Events form a chain that can be checked (Priority: P1)

Every event of an epoch links to its predecessor's digest and carries only allow-listed scalar
details and an opaque evidence reference, normalised and retained by evidence class.

**Why this priority**: the chain is the platform's tamper evidence; unrestricted details would
leak URLs or tokens into long-retained records.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_ledger.py -k
"events or anchor or verif or digest or publication"`.

**Acceptance Scenarios**:

1. **Given** an epoch's events, **When** each record digest is recomputed from the event and its
   predecessor's digest, **Then** the chain verifies, and altering any event breaks it
   (INV-LED-05).
2. **Given** an event with a detail field outside the allow list, a nested, over-long or
   multi-line value, a URL as evidence reference, a malformed digest or an unknown evidence
   class, **When** it is appended, **Then** it is refused and nothing is stored (INV-LED-06).
3. **Given** an event of an evidence class, **When** it is stored, **Then** it carries the date from
   which that class lets it go (structured 365 days, tool output 30 days, security 180 days)
   (INV-LED-06). It goes with the whole ledger of its Run (User Story 6).
4. **Given** the anchors the product published for an epoch, **When** its chain was rewritten
   consistently or lost its newest events, **Then** the verifier reports it against the anchor,
   although the chain alone looks fine; a chain that merely outgrew its anchor still verifies
   (INV-LED-05).
5. **Given** a sink that refuses a write, **When** the anchor cycle fails, **Then** the next
   cycle covers the same window; **Given** a mistyped sink, **Then** the daemon stops instead
   of anchoring nowhere (INV-LED-05).

---

### User Story 3 - Delegation and lineage stay inside one tenant (Priority: P1)

A run can delegate work to a child run. The delegation names an action of the parent run, the
child is a different run under the same root and owner, and only that owner can read the
lineage.

**Why this priority**: lineage joins runs; a cross-tenant join would expose another tenant's
execution and attribute its usage wrongly.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_ledger.py -k
"delegat or lineage"`.

**Acceptance Scenarios**:

1. **Given** a delegated run, **When** its epoch is reserved, **Then** it shares its root run's
   owner (INV-LED-01).
2. **Given** a delegation to the parent itself or citing an action of an unrelated run, **When**
   it is linked, **Then** it is refused (INV-LED-07).
3. **Given** A's run and a child run under A's root, **When** B reads their lineage, **Then**
   B gets 404, the same as for a missing run (PI-07).

---

### User Story 4 - Erasure and reconciliation never invent outcomes (Priority: P2)

No new execution starts for an account under erasure. The reconciler reports inconsistencies
and repairs only runs whose own status is already terminal; inactivity alone never proves that
a run was abandoned.

**Why this priority**: a reconciler that guesses would end live runs or bill invented outcomes.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_ledger.py -k
"erasure or reconciliation"`.

**Acceptance Scenarios**:

1. **Given** an owner under erasure, **When** an epoch or actor is reserved, **Then** it is
   refused (INV-LED-08).
2. **Given** a run waiting on the client (`action_required`), **When** it is classified,
   **Then** it is awaiting the user and never age-expired; **Given** a long-inactive active run,
   **Then** it is only suspect (PI-05).
3. **Given** live runs and terminal runs with incomplete ledger finalisation, **When** repair is
   applied, **Then** only the terminal runs' ledger rows change (PI-05).

---

### User Story 5 - The writers of one Run take turns (Priority: P1)

An engine, the Run's owner, a client that answers a tool, another worker, the recovery program,
the sandbox service and the workers of a research tree all write to one Run's record, each from a
process of its own and often at the same moment. The owner's cancel always lands, and the record
says one thing whoever was faster.

**Why this priority**: a cancel that fails while a Run is busy fails exactly when it is needed, and
two workers on one Run spend its owner's money twice and write two answers.

**Independent Test**: `cd tests/invariants && python -m pytest test_run_record_locks.py`.

**Acceptance Scenarios**:

1. **Given** any writer of a Run's record, **When** its transaction begins, **Then** it first asks
   the database for what is committed and then takes its rows in one order: the owner's, the
   thread's, the Run's (a research worker's before its root's), the attempt's, and any other only
   with the row above it in its hands (PI-22; GAP-73 and GAP-75 closed).
2. **Given** a worker that asks for a Run while its owner cancels it, or while another worker is
   given it, **When** the Run's row is free, **Then** the first gets no session and the second is
   told that a worker holds the Run (PI-22; GAP-74 closed).
3. **Given** an engine's new Action, a client's answer or a session's report that waited for a
   cancel, **When** the Run's row is free, **Then** the Action does not begin, the answer is not
   recorded and the report is refused (PI-22; GAP-74 closed).
4. **Given** a cancel that waited for the start of a session or of an Action, **When** the Run's row
   is free, **Then** it ends the attempt and the Action that it finds (PI-22).
5. (from dev at e0e16e4) **Given** an owner who writes a Run's metadata while its engine writes the
   Run, **When** both have written, **Then** neither has lost what the other wrote (PI-22). Met since
   2026-12-26 (GAP-166).

---

### User Story 6 - Evidence goes after a year, unless somebody holds it (Priority: P2)

The record of what an agent did is kept for a year. After that it is gone, without anybody's doing.
Where an investigation or a legal duty needs it for longer, an operator holds it and later lets it go.

**Why this priority**: a date that no program reads ends nothing, and evidence that is needed must not
go in the middle of a case.

**Independent Test**: `cd tests/invariants && python -m pytest test_evidence_retention.py`.

**Acceptance Scenarios**:

1. **Given** a Run and everything it delegated, **When** nothing in their ledger is younger than 365
   days, **Then** the next pass deletes the ledger as a whole; **Given** one younger epoch or event in
   it, **Then** all of it stays (INV-LED-09).
2. **Given** a ledger that is gone, **When** the Run's conversation still exists, **Then** the Run
   stays with it; **When** the conversation is gone, **Then** the Run goes with its Actions, a
   worker's before the one that it worked for (INV-LED-09, PI-12).
3. **Given** an open hold on a Run, **When** the period ends, **Then** the ledger, the Run and
   everything it delegated stay; **When** an operator releases the hold, **Then** the next pass
   deletes what is due (INV-LED-09).
4. **Given** a ledger that cannot be deleted, **When** the pass meets it, **Then** it logs an error
   and goes on with the others (INV-LED-09).
5. **Given** audit records and the monthly files of anchors, **When** they are older than the period,
   **Then** the records go by their own date and a file goes only once every ledger that it could
   still prove is gone (INV-LED-09).
6. **Given** an epoch that is gone, **When** its last anchor says that it was last alive longer ago
   than the period, **Then** the verifier counts it as expired; **When** it was alive since, **Then** it
   reports `epoch_missing` (INV-LED-09).
7. **Given** a Run that never told its end, **When** its ledger goes after a year, **Then** the Run
   stays with its conversation, although the program for Runs that never started finds no ledger that
   protects it (INV-LED-09).

### Edge Cases

- The hash chain detects alteration only against an anchor held outside the database. The
  anchor daemon publishes one per active epoch, but where the anchors are kept is the
  operator's choice and the product cannot protect them; an alteration made between two cycles,
  or to an event whose transaction stays open longer than the overlap, is not covered yet
  (GAP-17, closed 2026-12-12).
- An erased account removes its epochs, so the verifier reports the anchors of an erased
  epoch as `epoch_missing`; it cannot tell erasure from deletion, so the report is read next
  to the erasure receipts. An epoch that went after its period is counted as expired instead. One
  that a hold should have kept past its period counts as expired too when somebody deletes it, so an
  operator compares the open holds with what is there.
- Layered owner checks: reservation checks the run's owner and the root's owner; lineage reads
  check the owner before and after resolving the root. M-LED-02 and M-PI07-01 remove both layers.
- Concurrency: the service documents its lock order (admission prefix user -> erasure receipt,
  then run -> root run -> latest epoch, epoch -> actor, epoch -> latest event), and an event names
  its run by a foreign key, so the database locks the run's row for each: whoever appends one
  holds that row already (PI-22). SQLite ignores row locks, so the suite reads the order off the
  statements that Core sends to it as to a MySQL server, for every writer, and lets the other
  writer commit where this one would wait. The same meetings were run on a MySQL 8.0 server by hand
  on 2026-12-22, before and after the fix ([gap report](../001-platform-baseline/gap-report.md),
  GAP-73 to GAP-75), and since then with every change: each writer beside the owner's cancel, another
  worker and itself, at each step of both (T009), which found two more (GAP-78).
- Evidence retention holds pin a root run against purge (PI-12, owned by
  [005](../005-run-execution/spec.md)). An open one also keeps what a deleted conversation left in
  the Run (INV-RUN-24) and keeps the account from being erased. A hold's own expiry date is a
  reminder: only a person releases one.
- Taking one expired event out would break the chain of the others, so `evidence_expires_at` never
  removes an event by itself: the ledger of a Run goes as a whole once the last of its dates is over.
- Only the ledger says that a thread was a worker's. One that a killed engine left behind, and what
  research left, therefore go before the ledger that names them.
- Age decides and never a status: a Run that was never told that it had ended is as old as the others.
- Billing evidence (usage attempts and settlements,
  [007](../007-inference-accounting/spec.md)) names its Run by id only. It has another period and is
  not touched here.
- (from dev at e0e16e4) The budgets of a research tree (FR-020 of
  [009](../009-tool-integration/spec.md)) are counted from events of the latest attempt of the tree's
  first Run, appended under that Run's row lock before the work that they admit.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (epochs): Epochs MUST be numbered per run, a terminal epoch MUST NOT be reused
  without an explicit new attempt, and a delegated run MUST share its root run's owner.
  Invariant: INV-LED-01.
- **FR-002** (outcome): An epoch's terminal outcome MUST be written once; a different outcome
  MUST be a conflict. Invariant: INV-LED-02.
- **FR-003** (actor slots): An actor slot MUST keep one role and one lifecycle policy, and a
  retired slot MUST NOT be recycled. Invariant: INV-LED-03.
- **FR-004** (identity snapshot): An actor's assistant snapshot MUST be write-once.
  Invariant: INV-LED-04.
- **FR-005** (hash chain): Each event's record digest MUST cover the event and its predecessor's
  digest within the epoch. Invariant: INV-LED-05 (enforced; GAP-17 closed: anchors are FR-011,
  the verifier FR-012).
- **FR-006** (evidence hygiene): Events MUST carry only allow-listed scalar details and opaque
  evidence references (no URLs or signed tokens), normalised, and the date from which their evidence
  class lets them go. Invariant: INV-LED-06.
- **FR-007** (delegation): A delegation MUST link an action of the parent run to a different
  child run under the same root and owner. Invariant: INV-LED-07.
- **FR-008** (erasure fence): New execution MUST be refused for an owner under erasure.
  Invariant: INV-LED-08.
- **FR-009** (reconciliation): Reconciliation MUST classify run and ledger state without
  treating inactivity as proof of termination, and MUST repair only runs whose canonical status
  is already terminal. Invariant: PI-05.
- **FR-010** (lineage privacy): Execution lineage MUST be readable only by the owner of the run,
  resolved to its root. Invariant: PI-07.
- **FR-011** (anchors): The product MUST publish, for every epoch that was active in a window,
  the number of events of its chain and the digest of the last one to a sink outside the
  database (the log of the process, a file that is appended and synced, or a directory with a file a
  month), at an interval an operator can set. An anchor MUST hold an epoch id, a count, a digest, its
  own time and the time at which the epoch was last alive, and nothing about the work; a failed
  publication MUST leave its window open; an unknown sink MUST stop the daemon. The compose file of the
  platform MUST keep the anchors in a volume of their own, since a container's log goes long before the
  evidence; where that volume is mounted and no sink is named, the anchors MUST go there. An anchor of an
  earlier version MUST stay readable. Invariant: INV-LED-05.
- **FR-012** (verifier): The product MUST ship a read-only verifier that recomputes every chain
  from the stored rows and names the event that was edited or removed, and that, given collected
  anchors, reports a chain rewritten consistently, a chain that lost its newest events and an
  anchored epoch that is gone before its period was over. The text that is hashed MUST NOT change
  between releases (a known-answer proof pins it). Invariants: INV-LED-05, INV-LED-09.
- **FR-013** (turns): Every transaction that writes to a Run's record MUST begin by asking the
  database for what is committed, MUST take its rows in one order (owner, thread, Run, attempt; a
  research worker's Run before its root's) and MUST decide what it writes once the Run's row is its
  own. Invariant: PI-22. `PUT /v1/runs/{run_id}/metadata` meets it since 2026-12-26 (GAP-166).
- **FR-014** (the period): Evidence MUST go 365 days after it was made: the ledger of a root Run as a
  whole with that of everything it delegated, once nothing in it is younger; a Run whose conversation
  is gone, with its Actions, once the ledger has let go of it; an audit record by its own date; the
  monthly files of anchors after the ledgers that they prove. The program that deletes MUST start with
  the API image and look every hour, MUST be able to say what would go, and MUST NOT let one that
  cannot go stop the others. The period is no setting.
  Invariant: INV-LED-09.
- **FR-015** (holds): An operator MUST be able to place a hold on a Run with the reference of a case
  and a reason, to list the open ones and to release one, inside the API's container. An open hold MUST
  keep the Run and everything it delegated from FR-014, from the emptying of deleted conversations
  (FR-030 of [005](../005-run-execution/spec.md)) and from the erasure of the account.
  Invariant: INV-LED-09.

### Key Entities *(include if feature involves data)*

- **ExecutionEpoch** (aggregate root): one attempt of a run; owner, root run, number, state,
  terminal outcome.
- **ExecutionActor** (aggregate root): a slot in an epoch; role, ephemeral flag, state, assistant
  and model snapshots.
- **ExecutionEvent** (append-only): typed, class-retained evidence with a digest chain.
- **LedgerAnchor** (published, never stored): the head of one epoch's chain at one moment: epoch
  id, event count, last digest, the time, and when the epoch was last alive.
- **RunDelegation** (aggregate root): parent epoch, child epoch, parent action, initiating actor.
- **EvidenceRetentionHold** (aggregate root): keeps a root run's evidence past its period, for a named
  case, until a person releases it.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 12 invariants of this context (9 aggregate, 3 process) are proved by at least one test
  (63 test functions, some of them on a MySQL server); checked by `test_registry.py`.
- **SC-002**: All 117 required ledger mutants are killed; checked by
  `python mutation/run_kill_list.py --context ledger`, and with `--mysql`
  for M-PI22-33 to M-PI22-37, M-PI22-60 and M-LED-74.
- **SC-003**: GAP-17 is closed (2026-12-12): the latest digest of each epoch is anchored
  outside the database and a verifier ships with the product; proved by the ten anchor and
  verifier test functions and guarded by M-LED-14 to M-LED-36.
- **SC-004**: GAP-73, GAP-74, GAP-75 and this context's part of GAP-78 are closed (2026-12-22): on a
  MySQL server no cancel fails because the Run is busy, no writer decides from what it read before it
  waited, and no Run fails because another one began; proved by the 13 test functions of
  `test_run_record_locks.py` and 5 of `test_mysql_meetings.py`, and guarded by M-PI22-01 to M-PI22-37.
- **SC-005**: GAP-261 is closed (2026-12-31): nothing of a Run's evidence is older than 365 days and the hour
  until the next pass, unless a person holds it, and every shipped stack keeps the anchors as long; proved by
  `test_evidence_retention.py`, `test_log_retention.py` and `test_mysql_meetings.py`, and guarded by M-LED-37 to
  M-LED-85.

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. The baseline did not edit it
  (AGENTS.md forbade edits under `apps/` until the cutover); since Core releases from this
  monorepo, remediation lands here (GAP-17 on 2026-12-12; the legacy `projectdavid-core`
  repository is archived).
- MySQL/InnoDB is the intended concurrency engine (the service says so), at its default isolation
  level but for the writers of a Run's record, which ask for READ COMMITTED for their one
  transaction (PI-22). A server whose binary log is set to statements (`binlog_format=STATEMENT`)
  refuses a write at that level; row-based, MySQL's default since 5.7, and mixed do not. The suite
  proves the rules on SQLite, and what two writers do to each other on MySQL.
- The reconciler runs only when an operator selects dry run or ledger-only apply; there is no
  scheduler.
- The agent harness ([014](../014-agent-harness/spec.md)) uses the ledger as it is: an attempt of
  an Agent Mode Run is an epoch, its heartbeat is `last_seen_at`, its actor is one non-ephemeral
  actor (slot `agent`), and its steps are fourteen event types in the epoch's hash chain, with
  two more allow-listed detail keys (`turn`, `turn_budget`). The reconciler is unchanged: it
  still repairs only what is already terminal, and a stale lease is never a reason for it to end
  a Run.
- The coding agent ([016](../016-coding-agent/spec.md)) writes into the same chains: a coding
  call's end (`coding_call_finished`) and its session's opening and closing
  (`coding_session_opened`, `coding_session_closed`), and since 016's phase 2c each push of the
  call (`coding_push_finished`). Their details use the allow-list, which gained the keys of a
  call and of a session (phase 2a), of the session's network (`network`, `egress_*`, phase 2b) and
  of its git (`git`, `git_requests`, `git_refused`, `git_pushes`, `git_bytes_in`, `git_bytes_out`,
  and a push's `refusal_code`, `old_commit`, `new_commit` and `pack_bytes`, phase 2c): commit ids
  and sizes, never a repository's or a branch's name, a command, a path, content or a token
  (016: INV-COD-10, INV-COD-17, INV-COD-24). Since 016's phase 3 a coding Run's context is
  condensed with events of the same chains (`context_masked`, `context_truncated`,
  `context_summarised`), whose details gained the keys `boundary_message_id`,
  `summary_message_id`, `tokens_before`, `tokens_after` and `usage_attempt_id`: message ids,
  token counts and the summary call's usage attempt, never a text; a summary's SHA-256 is the
  event's evidence digest, which is what makes the engine trust the summary (016: INV-COD-12,
  INV-COD-13). Since 016's T045 an approve-mode Run records its owner's decision on a waiting call
  (`coding_call_decided`, with the call's Action) in the decision's own transaction; its details
  are keys the allow-list already holds (`tool_name`, `outcome`, `operation`), so it names the
  decision and never the call's content (016: INV-COD-27). Since 016's T079 a coding Run records the
  owner's messages that a turn boundary took in (`coding_steering_taken`), written with the
  messages in one transaction by the attempt that holds the Run; its details are the turn and the
  key that the allow-list gained, `steering_messages` (how many), so it never holds what they say
  (016: PI-20). Since 016's T081 a coding Run records the end of an explore call
  (`coding_explore_finished`, with the call's Action), written by the engine when the Action
  reaches its end; its details are the turn, the outcome, the duration and the keys that the
  allow-list gained, `explorers` and `explorers_completed` (how many explorers started and how
  many completed), so it holds no task and no report; the explorers' Run ids stay in the call's
  Action (016: INV-COD-28).
- The delegation links, the epochs that sit under a root and the owner-scoped lineage are the
  controls that keep a delegated Run inside its parent's owner ([015](../015-execution-authority/spec.md),
  research row 7); that context changes none of them. The keys that name a child Run's parent and
  root in its metadata are reserved, so a client cannot write them (INV-AUT-03), and the user a
  child acts as is its owner (INV-AUT-04).
