# Feature Specification: Run execution

**Feature Branch**: `005-run-execution`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Run execution bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

Run execution owns runs: the admission of an assistant's work on a thread, its status lifecycle,
its tool-call actions and its retention. It takes the owner and the erasure fence from Identity
and access ([002](../002-identity-access/spec.md)), threads from Conversation
([003](../003-conversation/spec.md)) and assistants from Agent configuration
([004](../004-agent-configuration/spec.md)); it publishes the run status language that the
execution ledger ([006](../006-execution-ledger/spec.md)), accounting
([007](../007-inference-accounting/spec.md)) and the SDK ([012](../012-client-sdk/spec.md))
follow. Its rules are the invariants `INV-RUN-01` to `INV-RUN-07` and the process invariants
`PI-01` and `PI-12` in [contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_runs.py`.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - One run at a time, on my own thread and assistant (Priority: P1)

A tenant starts a run of an assistant on a thread. The run is admitted only on the tenant's own
thread, with an assistant the tenant owns or was shared, never for an account under erasure, and
never while another run on the thread is still active. The server assigns the run's id, owner,
status and clock and resolves the model once.

**Why this priority**: admission is the gate to compute, tools and provider credentials; a
wrong admission spends another tenant's resources or races a second run on one conversation.

**Independent Test**: `cd tests/invariants && python -m pytest test_runs.py -k "non_terminal or
does_not_block or admission or server_assigned or effective_model"`.

**Acceptance Scenarios**:

1. **Given** a thread with a non-terminal run, **When** a second run is requested, **Then** it
   answers 409 and the thread keeps one run; **Given** only finished runs, **Then** the next run
   is admitted as `queued` and blocks the thread in turn (INV-RUN-01).
2. **Given** B's thread, or an assistant A neither owns nor was shared, **When** A requests a run
   with it, **Then** admission answers 403 and stores nothing; an assistant shared with A is
   admitted; a soft-deleted assistant, or a protected one without its owner's protected key,
   answers 404 (INV-RUN-02).
3. **Given** a run request carrying its own id, owner, status or timestamps, **When** it is
   admitted, **Then** the server's values are stored instead (INV-RUN-02).
4. **Given** an assistant model `"  model-a  "`, **When** a run inherits it, **Then** the run's
   model is `model-a`; **Given** an explicit override, **Then** the override is used; **Given**
   a blank override or a blank assistant model, **Then** admission answers 422 and stores
   nothing (INV-RUN-03).
5. **Given** an account under erasure, **When** it requests a run, **Then** admission refuses it
   before any other check (PI-01).

---

### User Story 2 - A run's state tells the truth (Priority: P1)

Operators, the ledger and the SDK read a run's status and timestamps. A run carries exactly the
timestamp of its current terminal status and none while active, a finished run cannot be
cancelled, and a cancelled run stays cancelled.

**Why this priority**: reconciliation, billing and clients all decide from this state.

**Independent Test**: `cd tests/invariants && python -m pytest test_runs.py -k "timestamps or
contradict or cannot_be_cancelled or irreversible"`.

**Acceptance Scenarios**:

1. **Given** an in-progress run, **When** it fails, completes, resumes, expires or is cancelled,
   **Then** it carries only the matching terminal timestamp (none while active, none for
   `expired`) (INV-RUN-04).
2. **Given** an in-progress run, **When** a field patch writes `completed_at`, **Then** the run
   does not claim completion without a terminal status (INV-RUN-04; fails today: GAP-13).
3. **Given** a completed, failed, cancelled or expired run, **When** it is cancelled, **Then** the
   call answers 400 and the status is unchanged (INV-RUN-05).
4. **Given** a cancelled run, **When** anything moves it to another status, **Then** the call
   answers 409; cancelling again is idempotent (INV-RUN-05).

---

### User Story 3 - Only the owner touches a run, and only its lifecycle (Priority: P2)

The run owner reads, patches and cancels the run. A patch changes only lifecycle fields; usage
comes only from the usage attempt ledger; only an administrator sets a status through the API.

**Why this priority**: a writable owner, model or usage column would let a tenant rewrite
billing evidence or hijack a run.

**Independent Test**: `cd tests/invariants && python -m pytest test_runs.py -k "only_the_owner
or lifecycle_fields or administrator"`.

**Acceptance Scenarios**:

1. **Given** A's run, **When** stranger S reads, patches, updates or cancels it, **Then** each
   call is refused and nothing changes (INV-RUN-06).
2. **Given** A's run, **When** A patches `usage`, **Then** the call answers 422; **When** A
   patches owner, status, model, assistant or thread along with `current_turn` and
   `meta_data`, **Then** only the lifecycle fields change (INV-RUN-06).
3. **Given** a non-administrator, **When** they set a run's status through the API, **Then** the
   call answers 403; an administrator may (INV-RUN-07).

---

### User Story 4 - Housekeeping never destroys evidence (Priority: P2)

A daemon purges expired runs. It never deletes a run that the execution ledger, an evidence
retention hold or a delegation still depends on.

**Why this priority**: deleting a run that roots an epoch or parents a delegation breaks the
audit trail that billing disputes and incident reviews rely on.

**Independent Test**: `cd tests/invariants && python -m pytest test_runs.py -k purge`.

**Acceptance Scenarios**:

1. **Given** an expired run that owns or roots an epoch, originates an execution event, is under
   a retention hold or parents a delegation, **When** the purge runs, **Then** the run survives
   (PI-12).

### Edge Cases

- Concurrent admissions on one thread: admission locks the user row, the erasure receipt, then
  the thread before reading active runs. SQLite ignores these locks, so the race is reviewed,
  not proved (task T043 in [001 tasks](../001-platform-baseline/tasks.md)).
- A finished run may re-enter an active status for a new execution attempt, which the ledger
  records as a new epoch (INV-LED-01 in [006](../006-execution-ledger/spec.md)); its old terminal
  timestamps are cleared when it does (mutant M-RUN-08 keeps them and is killed).
- A late provider thread that reports completion after cancellation must not revive the run
  (mutant M-RUN-10).
- `expired` has no timestamp column; `expires_at` is the run's deadline, not a terminal
  timestamp.
- Foreign run ids answer 403 today (GAP-10 in [002](../002-identity-access/spec.md)).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (one active run): A thread MUST have at most one non-terminal run, and a finished
  run MUST NOT block the next. Invariant: INV-RUN-01.
- **FR-002** (admission authority): A run MUST be admitted only on a thread the caller owns with
  an assistant the caller owns or was shared, and its id, owner, status and clock MUST be
  assigned by the server. Invariant: INV-RUN-02.
- **FR-003** (model): The effective model MUST be resolved once at admission (explicit override,
  else the assistant's model), trimmed, and never blank. Invariant: INV-RUN-03.
- **FR-004** (status and timestamps): A run MUST carry exactly the timestamp of its current
  terminal status and none while active. Invariant: INV-RUN-04 (partial: GAP-13).
- **FR-005** (cancellation): A finished run MUST NOT be cancelled, and cancellation MUST be
  irreversible. Invariant: INV-RUN-05.
- **FR-006** (owner and fields): Only the owner MUST read, patch or cancel a run; only lifecycle
  fields MUST be writable and usage MUST be read-only. Invariant: INV-RUN-06.
- **FR-007** (status authority): Only an administrator MUST set a run's status through the API.
  Invariant: INV-RUN-07.
- **FR-008** (quarantine first): Run admission MUST take the account quarantine fence before any
  other check (lock order user, receipt, thread). Invariant: PI-01.
- **FR-009** (evidence-preserving purge): Retention purge MUST NOT delete a run that owns or roots
  an execution epoch, originates an execution event, is under an evidence retention hold or
  parents a delegation. Invariant: PI-12.

### Key Entities *(include if feature involves data)*

- **Run** (aggregate root): owner, thread, assistant, effective model, status, terminal
  timestamps, usage (read model), turn counters, metadata.
- **Action** (entity inside Run): a tool call awaiting its result.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 9 invariants of this context (7 aggregate, 2 process) are proved by at least
  one test (14 test functions); checked by `test_registry.py`.
- **SC-002**: All 18 required run mutants are killed; checked by
  `python mutation/run_kill_list.py --context runs`.
- **SC-003**: After remediation, GAP-13 (medium) is closed and detected by its strict expected
  failure turning into an unexpected pass.
- **SC-004**: The run status vocabulary is identical across runs, the ledger, the reconciler and
  the SDK (INV-ARC-02 in [001](../001-platform-baseline/spec.md), PI-11 in
  [012](../012-client-sdk/spec.md)).

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified; remediation lands in the legacy
  `projectdavid-core` repository first (AGENTS.md forbids edits under `apps/`).
- The run worker, inference providers and tool execution are infrastructure; this spec covers
  the run aggregate's rules and the purge, not model output.
- Process invariants this context takes part in but does not own (PI-02, PI-03, PI-04, PI-05,
  PI-06, PI-07, PI-11) are specified by their owners and listed in the contract.
