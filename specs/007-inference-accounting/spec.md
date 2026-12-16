# Feature Specification: Inference accounting and credentials

**Feature Branch**: `007-inference-accounting`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Inference accounting and credentials bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

This context owns the usage attempt ledger (one row per inference attempt, with its lineage,
transport status, authority and token counts), the tenants' provider keys and the encrypted
credentials behind them. It takes the owner and the erasure fence from Identity and access
([002](../002-identity-access/spec.md)) and run lineage from Run execution
([005](../005-run-execution/spec.md)) and the Execution ledger
([006](../006-execution-ledger/spec.md)); run usage flows back to runs as a read model. Its
rules are the invariants `INV-INF-01` to `INV-INF-07` and the process invariants `PI-03`,
`PI-04` and `PI-09` in [contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_inference_accounting.py` and `tests/invariants/test_credentials.py`. The
code keeps every rule today.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Usage evidence is consistent and owned (Priority: P1)

Billing reads token usage per attempt and per run. Every attempt belongs to one owner, its
counts never contradict each other, its identity never changes after reservation, and a run's
usage is summarised only from the owner's own attempts.

**Why this priority**: usage is what tenants pay for; contradictory or foreign counts are
billing errors that cannot be explained afterwards.

**Independent Test**: `cd tests/invariants && python -m pytest test_inference_accounting.py -k
"self_contradictory or inconsistent or belongs or lineage or summarised"`.

**Acceptance Scenarios**:

1. **Given** counts where total is not input plus output, cached exceeds input, reasoning
   exceeds output, or the authority does not fit the counts, **When** they are recorded through
   the service or written straight to the database, **Then** both refuse (INV-INF-01).
2. **Given** a reserved attempt, **When** the exact reservation is replayed, **Then** the
   original is returned; **When** any field differs, **Then** it conflicts with
   `"Attempt reservation conflicts with ledger"` (INV-INF-02).
3. **Given** lineage naming another tenant's run, a thread that does not match the run, an
   actor without verified epoch lineage, or lineage on a stateless attempt, **When** an attempt
   is reserved, **Then** it is refused and nothing is stored (INV-INF-02).
4. **Given** attempts of two tenants naming the same run, and a conflicted attempt, **When** the
   owner's run usage is summarised, **Then** only the owner's unconflicted attempts count and
   the run row is not written (INV-INF-03).

---

### User Story 2 - Each attempt is dispatched once and never invented (Priority: P1)

The run worker claims an attempt before calling the provider and finalises it once. A stuck
attempt is recovered only with explicit proof that its worker is inactive, and recovery never
replaces a real observation or makes up token counts. Accounts under erasure start no attempt.

**Why this priority**: double dispatch double-bills; invented usage bills work that never
happened.

**Independent Test**: `cd tests/invariants && python -m pytest test_inference_accounting.py -k
"dispatched or quarantine or recovery"`.

**Acceptance Scenarios**:

1. **Given** a reserved attempt, **When** it is finalised before being claimed, **Then** it
   conflicts; **When** it is claimed, **Then** the first claim moves it to `streaming` and every
   later claim is refused; **When** it is finalised, **Then** an exact replay changes nothing and
   a different observation conflicts (PI-03).
2. **Given** an account under erasure, **When** an attempt is reserved, **Then** it is refused
   (PI-03).
3. **Given** a stuck attempt, **When** recovery is asked with anything but an explicit `True`
   proof of inactivity, **Then** it is refused; with the proof, **Then** the attempt becomes
   `incomplete` with authority `unavailable` and no token counts (PI-04).
4. **Given** an attempt that already has a terminal observation, **When** recovery runs,
   **Then** the observation is kept (PI-04).

---

### User Story 3 - Provider secrets stay locked (Priority: P1)

A tenant registers provider API keys. The secret is write-only, encrypted at rest, released only
to the owner's active key of the requested provider, and destroyed on revocation. Without valid
encryption and fingerprint keys, the platform refuses to store secrets.

**Why this priority**: a leaked provider key spends the tenant's money at the provider.

**Independent Test**: `cd tests/invariants && python -m pytest test_credentials.py`.

**Acceptance Scenarios**:

1. **Given** a missing or short fingerprint key, **When** a provider key is registered,
   **Then** registration fails closed; **Given** two users with the same secret, **Then** their
   fingerprints differ (INV-INF-04).
2. **Given** A's provider key, **When** B reads, renames or revokes it, **Then** it is not found;
   **When** A revokes it (twice), **Then** the fingerprint and ciphertext are destroyed and the
   key never returns, even when the same secret is registered again (INV-INF-05).
3. **Given** a credential, **When** it is stored, **Then** only ciphertext is persisted;
   **When** another owner or another kind resolves it, or the encryption key is wrong or
   missing, **Then** resolution fails closed (INV-INF-06).
4. **Given** a provider key request or read model, **When** it is serialised, logged or listed,
   **Then** the secret, fingerprint and credential id never appear (INV-INF-07).
5. **Given** a revoked key, or a key of another provider, **When** its secret is requested or it
   is named in usage lineage, **Then** nothing is released and the reservation conflicts
   (PI-09).

### Edge Cases

- Exact replays of an attempt reservation return the original row; any difference conflicts.
- A check constraint in the database repeats the service's usage arithmetic, so a direct write
  cannot bypass it (M-INF-03 removes the database rule and is killed).
- Recovery accepts only the literal `True` as proof: `"yes"`, `1`, `None` and `False` are
  refused (M-PI04-01 accepts a truthy value and is killed).
- Concurrency: resolution locks the provider key row against revocation. SQLite ignores row
  locks, so this is reviewed, not proved.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (consistent usage): Usage evidence MUST never be self-contradictory, in the service
  and in the database. Invariant: INV-INF-01.
- **FR-002** (attempt identity): An attempt MUST belong to one owner, its identity MUST be
  immutable (an exact replay returns it, any difference conflicts) and its lineage MUST be
  verified against live rows the owner owns. Invariant: INV-INF-02.
- **FR-003** (run usage): Run usage MUST be summarised only from the owner's attempt ledger,
  conflicted attempts MUST be excluded, and the summary MUST NOT write the run.
  Invariant: INV-INF-03.
- **FR-004** (fingerprints): A provider key fingerprint MUST be an HMAC under a configured
  32-byte key, bound to owner and provider; without a valid key, registration MUST fail closed.
  Invariant: INV-INF-04.
- **FR-005** (key scope): Provider keys MUST be owner-scoped and revocation MUST be permanent,
  destroying the secret. Invariant: INV-INF-05.
- **FR-006** (credentials): Credentials MUST be encrypted at rest and resolved only for their
  owner and kind; a wrong or missing key MUST fail closed. Invariant: INV-INF-06.
- **FR-007** (write-only secret): No read model, log representation or listing MUST carry a
  provider secret. Invariant: INV-INF-07.
- **FR-008** (dispatch once): Each attempt MUST be dispatched at most once and observed at most
  once, and accounting admission MUST be fenced by account quarantine. Invariant: PI-03.
- **FR-009** (honest recovery): Recovery of a stuck attempt MUST need explicit proof that the
  worker is inactive, MUST NOT replace a terminal observation and MUST NOT invent token counts.
  Invariant: PI-04.
- **FR-010** (secret release): A provider secret MUST be released only for the owner's active
  key of the requested provider, and usage lineage MUST refuse revoked or mismatched keys.
  Invariant: PI-09.

### Key Entities *(include if feature involves data)*

- **InferenceUsageAttempt** (aggregate root): attempt id, owner, provider and models, run
  lineage, transport status, authority, token counts, finality.
- **ProviderKey** (aggregate root): owner, provider, name, keyed fingerprint, credential,
  revocation time.
- **Credential** (aggregate root): owner, kind, encryption version, encrypted payload.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 10 invariants of this context (7 aggregate, 3 process) are proved by at least
  one test (14 test functions); checked by `test_registry.py`.
- **SC-002**: All 16 required accounting mutants are killed; checked by
  `python mutation/run_kill_list.py --context accounting`.
- **SC-003**: The context keeps zero open gaps; any new gap fails the registry until it is
  catalogued with a test.

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. The baseline did not edit it
  (AGENTS.md forbade edits under `apps/` until the cutover); since Core releases from this
  monorepo, changes land here (the legacy `projectdavid-core` repository is archived).
- Inference providers are infrastructure; the suite never calls one, and keys are generated at
  test time, never committed.
- The encryption key (`PROJECT_DAVID_CREDENTIAL_KEY`, a Fernet key) and the fingerprint key
  (`PROJECT_DAVID_PROVIDER_KEY_HMAC_KEY`) are deployment configuration; their rotation is out of
  scope.
- A model call of an Agent Mode Run is accounted by its own attempt records, as before. It is not
  an Action, and the agent harness ([014](../014-agent-harness/spec.md)) records the turn, not the
  call: its events and the attempts only share the Run id.
- Where a model call is sent is the platform's choice and never a field of the Run or of the
  request: the vLLM and Ollama workers take the endpoint from the registry of routes or from the
  operator's configuration, and a model that needs a registered route and has none is refused
  before any request is made ([015](../015-execution-authority/spec.md), INV-AUT-05, GAP-33).
  Admission, settlement and the attempt records are untouched.
