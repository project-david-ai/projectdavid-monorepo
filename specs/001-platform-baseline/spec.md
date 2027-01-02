# Feature Specification: Platform domain invariant baseline

**Feature Branch**: `001-platform-baseline`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Updated**: 2026-12-26, reverse engineered again from `dev` at e0e16e4: the context table, FR-016,
FR-021 to FR-024, the success criteria and the assumptions about how the platform is deployed.
2026-12-30, held against `dev` at 4607329: the context table (with workload identity, 019), the rules
that each requirement names, FR-022, FR-026, FR-028 and FR-029, the key entities and the success
criteria. The same day the repairs that this comparison had left were made (T213, T229 to T233): FR-008,
FR-027 and FR-029. 2026-12-31, read for how long information is kept and what a deletion reaches
(T234 to T238): FR-003, FR-008, FR-009, FR-033 and FR-034, scenario 4 of stories 2 and 3
and the context table. The same day the images of Core and what they contain (T244): FR-024 and FR-035.

**Input**: User description: "Reverse engineer this brownfield monorepo into a SpecKit scaffold with
a constitution, a DDD domain model with non-negotiable aggregate and process invariants, each
covered by at least one test, a required mutation kill list, and a report on the gaps between
the constitution and spec and the existing code. Do not modify the existing code."

This specification describes what the platform already promises its tenants, as found in the
code on `dev` (commit 25af2f7), stated as testable requirements. Where the code does not keep a
promise, the requirement still stands and the shortfall is a registered gap
([gap-report.md](gap-report.md)). Every requirement maps to catalogued invariants
([contracts/invariants.md](contracts/invariants.md)), and every invariant maps to tests in
`tests/invariants/`.

## Bounded context specifications

This baseline is the overview: the context map, the requirements that cut across contexts, the
platform's architecture rules (INV-ARC-01, INV-ARC-02, INV-ARC-03, INV-ARC-04, INV-ARC-05, INV-ARC-06, INV-ARC-07, INV-ARC-08, INV-ARC-09, INV-ARC-10, INV-ARC-11, INV-ARC-12, INV-ARC-13, INV-ARC-14, INV-ARC-15, INV-ARC-16, INV-ARC-17, INV-ARC-18, INV-ARC-19, INV-ARC-20, INV-ARC-21), the gap report
and the kill list. Each bounded context has its own Spec Kit spec, with its user stories,
requirements, data model, plan, tasks and a generated contract of its invariants, gaps and
mutants:

| Spec | Bounded context | Invariants it owns | Open gaps |
|---|---|---|---|
| [002-identity-access](../002-identity-access/spec.md) | Identity and access | INV-IAM-01 to INV-IAM-18, PI-02, PI-18 | GAP-223 (on a versioned bucket without a rule for old versions, a file deleted before an erasure keeps them; GAP-05, GAP-10, GAP-50, GAP-77, GAP-78, GAP-83, GAP-150, GAP-154, GAP-157 to GAP-159 and GAP-263 closed) |
| [003-conversation](../003-conversation/spec.md) | Conversation | INV-CNV-01 to INV-CNV-14 | none (GAP-01 to GAP-03, GAP-11, GAP-12, GAP-78, GAP-89, GAP-151, GAP-153, GAP-155 and GAP-156 closed) |
| [004-agent-configuration](../004-agent-configuration/spec.md) | Agent configuration | INV-AGT-01 to INV-AGT-07 | none (GAP-26, GAP-151, GAP-152 and GAP-156 closed) |
| [005-run-execution](../005-run-execution/spec.md) | Run execution | INV-RUN-01 to INV-RUN-26, PI-01, PI-12, PI-13, PI-17, PI-19 | GAP-53 (open by decision; GAP-13, GAP-19, GAP-46, GAP-47, GAP-51, GAP-76, GAP-87, GAP-91, GAP-93, GAP-117, GAP-122, GAP-132, GAP-160 to GAP-165, GAP-167 to GAP-169, GAP-175, GAP-238, GAP-240, GAP-243, GAP-244, GAP-251, GAP-257, GAP-260, GAP-268, GAP-269, GAP-274 and GAP-275 closed) |
| [006-execution-ledger](../006-execution-ledger/spec.md) | Execution ledger | INV-LED-01 to INV-LED-09, PI-05, PI-07, PI-22 | none (GAP-17, GAP-73 to GAP-75, GAP-78, GAP-166 and GAP-261 closed) |
| [007-inference-accounting](../007-inference-accounting/spec.md) | Inference accounting and credentials | INV-INF-01 to INV-INF-32, PI-03, PI-04, PI-09 | none (GAP-52, GAP-54, GAP-70, GAP-78, GAP-88, GAP-90, GAP-109, GAP-112, GAP-114 to GAP-116, GAP-133, GAP-134, GAP-170, GAP-171, GAP-173, GAP-174, GAP-176, GAP-178, GAP-179, GAP-241 and GAP-245 closed) |
| [008-knowledge](../008-knowledge/spec.md) | Knowledge | INV-KNW-01 to INV-KNW-23, PI-08, PI-10 | none (GAP-06, GAP-07, GAP-14, GAP-180, GAP-182 to GAP-189, GAP-239 and GAP-273 closed) |
| [009-tool-integration](../009-tool-integration/spec.md) | Tool integration and outbound network | INV-TOL-01 to INV-TOL-23, PI-06 | none (GAP-04, GAP-118, GAP-120, GAP-181, GAP-190 to GAP-196, GAP-199, GAP-230, GAP-256, GAP-270 and GAP-271 closed; GAP-60 closed under PI-06 and INV-GWY-06) |
| [010-training](../010-training/spec.md) | Training | INV-TRN-01 to INV-TRN-11 | none (GAP-45, GAP-210 to GAP-213 and GAP-219 closed) |
| [011-distribution-licensing](../011-distribution-licensing/spec.md) | Distribution and licensing | INV-DST-01 to INV-DST-05 | none (GAP-08, GAP-216, GAP-217 and GAP-242 closed) |
| [012-client-sdk](../012-client-sdk/spec.md) | Client SDK | PI-11, INV-SDK-01 to INV-SDK-07 | none (GAP-09, GAP-108, GAP-218, GAP-257 to GAP-259, GAP-265 and GAP-272 closed) |
| [013-execution-sandbox](../013-execution-sandbox/spec.md) | Execution sandbox (Code Interpreter and computer shell isolation) | INV-SBX-01 to INV-SBX-20, PI-14 | none (GAP-20 to GAP-25, GAP-48, GAP-49, GAP-101, GAP-131, GAP-200 to GAP-207, GAP-236, GAP-237, GAP-252, GAP-255 and GAP-278 closed) |
| [014-agent-harness](../014-agent-harness/spec.md) | Agent harness (Agent Mode execution) | INV-HRN-01 to INV-HRN-10, PI-15 | none (GAP-27 to GAP-30, GAP-65, GAP-71, GAP-73, GAP-74, GAP-121, GAP-208 and GAP-209 closed) |
| [015-execution-authority](../015-execution-authority/spec.md) | Execution authority (who decides what an execution may do) | INV-AUT-01 to INV-AUT-25 | none (GAP-31 to GAP-35, GAP-37 to GAP-44, GAP-64, GAP-198 and GAP-254 closed; GAP-36 closed under INV-ARC-03) |
| [016-coding-agent](../016-coding-agent/spec.md) | Coding (coding sessions, thread workspaces, their network and git, the condensation of a coding Run's context, approve mode, steering, Runs that keep running when their stream closes, explorer sub-runs, the owner's network credentials, the egress proxy's cache of anonymous downloads, long outputs, commands in the background, what the repository tells agents and its skills, the task tracker, the one reading of a Run's change before it ends, the stop of a Run that goes in circles, reads that run together, what a Run asks outside its session, billed sandbox time, access that is taken away, what a host learns of a download and the lists that a workspace's repository is chosen from) | INV-COD-01 to INV-COD-62, PI-16, PI-20, PI-21 | GAP-97 (open: accepted by the maintainer on 2026-12-26; GAP-55 to GAP-58, GAP-65 to GAP-70, GAP-72, GAP-79 to GAP-87, GAP-92, GAP-94 to GAP-96, GAP-98 to GAP-100, GAP-102, GAP-107, GAP-109 to GAP-111, GAP-113, GAP-116, GAP-119, GAP-121, GAP-123 to GAP-128, GAP-131, GAP-134 to GAP-137, GAP-140 to GAP-142, GAP-221, GAP-222, GAP-246, GAP-247 and GAP-266 closed) |
| [017-outbound-gateway](../017-outbound-gateway/spec.md) | Outbound gateway (the agent egress plane, the browser's and SearxNG's networks, the outbound planes' shared core) | INV-GWY-01 to INV-GWY-06 | none (GAP-59 to GAP-62, GAP-197 and GAP-231 closed) |
| [018-durable-object-storage](../018-durable-object-storage/spec.md) | Durable object storage (the bytes of uploaded files, held by the backend that each file's record names: local, S3 or Samba) | none of its own: what holds for a file's bytes is catalogued in knowledge, identity and workload identity (INV-KNW-01, INV-KNW-02, INV-KNW-07, INV-KNW-13, INV-KNW-17, INV-KNW-18, INV-IAM-17, INV-WLD-02, INV-WLD-04, INV-WLD-05) | none (GAP-223 is identity's) |
| [019-workload-identity](../019-workload-identity/spec.md) | Workload identity (which rights on object storage the API and the ingestion worker hold on a cloud host, and who removes the versions of an object) | INV-WLD-01 to INV-WLD-07 | none |
| [020-agent-memory](../020-agent-memory/spec.md) | Memory across sessions (what an agent keeps about a user for later conversations) | INV-MEM-01 to INV-MEM-05 | none |
| this spec | Platform architecture | INV-ARC-01 to INV-ARC-21 | none (GAP-15, GAP-16, GAP-18, GAP-36, GAP-63, GAP-214, GAP-215, GAP-248 to GAP-250, GAP-253, GAP-258, GAP-262, GAP-264, GAP-267, GAP-276 and GAP-277 closed) |

A process invariant belongs to the context that owns its flow and is listed in the contract of
every context it spans. `tests/invariants/invariants.yaml` names each context's spec, and
`test_registry.py` checks that each spec names its invariants, gaps and aggregates. Durable object
storage (018) is no context of the catalogue: its rules are those of the contexts whose bytes it
keeps. The work that the convergence of 2026-12-26 found, what holding the specs against the code found
on 2026-12-30 and what reading it for how long it keeps information found on 2026-12-31 are phases of each
context's `tasks.md`.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - My data stays mine (Priority: P1)

A tenant uses API keys to create threads, messages, assistants, runs, files, vector stores, MCP
registrations, provider keys and training jobs. No other tenant can read, change, list or detect
any of it, and nothing the tenant sends can make the server act as someone else.

**Why this priority**: tenant isolation is the precondition for selling a multi-tenant platform;
one breach outweighs every feature.

**Independent Test**: `pytest test_iam.py test_conversation.py test_assistants.py test_runs.py
test_knowledge.py test_tooling.py test_training.py test_execution_authority.py -m "not mutation"`
with two users, asserting every cross-tenant call is refused like a missing id.

**Acceptance Scenarios**:

1. **Given** user A's thread, **When** user B reads, lists, updates or deletes it, **Then** B
   gets the same answer as for a thread that does not exist and nothing changes.
2. **Given** user A's message request naming B as sender, **When** it is stored, **Then** the
   message is attributed to A.
3. **Given** A's file, run, assistant or training job, **When** B asks for it by id, **Then** B
   cannot tell that it exists.
4. **Given** a soft-deleted file, **When** anyone requests its metadata, content or a new link,
   **Then** the file is not served.
5. **Given** a client that writes a key that the engine keeps for itself into a run's metadata,
   **When** it creates or changes the run, **Then** the write is refused and nothing changes, and
   the user a worker acts as is the run's owner whatever the metadata says; **Given** every route
   that names a resource, **When** a second tenant names the first tenant's id, **Then** the answer
   equals the answer for an id that does not exist (context
   [015](../015-execution-authority/spec.md)).

---

### User Story 2 - Erasure stops everything at once (Priority: P1)

An administrator starts erasure of an account. From that moment no key of the account
authenticates and no new run, execution, accounting attempt or key can start, while other
tenants are unaffected and nothing is deleted until the erasure completes, which waits until the
work admitted before the quarantine has ended and recorded its evidence.

**Why this priority**: erasure is a legal obligation; work that slips past the fence recreates
the data being erased.

**Independent Test**: `pytest test_iam.py -k erasure` plus the quarantine checks in
`test_runs.py`, `test_execution_ledger.py` and `test_inference_accounting.py`, and
`pytest test_inference_accounting.py test_openai_compat.py -k erasure` for the calls that are
still running; `pytest test_deletion_journal.py` for a backup that is restored afterwards.

**Acceptance Scenarios**:

1. **Given** an account with ordinary and protected keys, **When** erasure begins (twice),
   **Then** one pending receipt exists, every key is inactive and the user row still exists.
2. **Given** a quarantined account, **When** it authenticates, starts a run, reserves an epoch
   or reserves an inference attempt, **Then** each is refused.
3. **Given** an inference call admitted before the quarantine that has not ended (its attempt
   reserved or streaming in any process, or a managed call still running after its caller left),
   **When** the erasure is completed, **Then** it is refused (409) and deletes nothing; the call's
   end and usage are still recorded, and once it has ended, or an operator has closed it with proof
   that it cannot run, a retry completes (PI-18).
4. (since 2026-12-31) **Given** an account, a conversation and a file that were deleted after a backup of
   the database was made, **When** an operator restores that backup and runs the command that repeats what
   was deleted since, **Then** the account is erased again and the others are deleted again through the
   routes that did it first, nothing else changes, and the command says what still waits (INV-ARC-14).

---

### User Story 3 - Execution and usage evidence can be trusted (Priority: P2)

Operators, auditors and billing read the execution ledger and the usage attempt ledger. Each
record is written once, internally consistent, owned by one tenant and linked into a verifiable
chain, and housekeeping never destroys it before its period is over.

**Why this priority**: billing disputes, incident reviews and audits depend on it, but it is
not reachable by other tenants, so it ranks after isolation.

**Independent Test**: `pytest test_execution_ledger.py test_inference_accounting.py
test_credentials.py`.

**Acceptance Scenarios**:

1. **Given** a terminal epoch, **When** someone writes a different outcome or reuses it without
   a new attempt, **Then** the ledger refuses.
2. **Given** usage counts where total is not input plus output, **When** they are recorded
   through the service or written straight to the database, **Then** both refuse.
3. **Given** an expired run that roots an epoch, has a retention hold or parents a delegation,
   **When** the purge runs, **Then** the run survives.
4. (since 2026-12-31) **Given** a run whose conversation is gone, **When** nothing in the ledger of it and
   of all that it delegated is younger than 365 days, **Then** the hourly pass deletes the ledger as a whole
   and the run with it; **Given** an open hold on the run, **Then** all of it stays until a person releases
   the hold (INV-LED-09).

---

### User Story 4 - Tools cannot be turned against the platform (Priority: P2)

Tenants register MCP servers and models read web pages. The platform only connects to public
destinations (or operator-approved private ones), over pinned connections, whatever a URL or
DNS answer says.

**Why this priority**: server-side request forgery reaches cloud metadata and internal services
of every tenant.

**Independent Test**: `pytest test_tooling.py test_sandbox.py test_execution_authority.py
test_coding_agent.py`.

**Acceptance Scenarios**:

1. **Given** an MCP URL that resolves to a private address, **When** it is registered or
   connected, **Then** the connection is refused.
2. **Given** a model-directed web read of a loopback, private or metadata URL, **When** the
   reader runs, **Then** the request never leaves the platform.
3. **Given** code that a model wrote, **When** the code interpreter runs it, **Then** it runs in a
   disposable sandbox of its own with an allow-listed environment (never the service's
   credentials), no network under an isolating runtime, and its workspace and processes are gone
   when it ends (context [013](../013-execution-sandbox/spec.md)).
4. **Given** a tool that a model names, **When** its Assistant did not declare it, **Then** the
   call gets a refusal in fixed words and creates no Action and runs nothing, whatever the tool
   (a platform tool, a function of the client or an MCP tool) and whatever the execution mode;
   **Given** a model served by the vLLM or Ollama worker, **When** the run's metadata or the
   request names an endpoint, **Then** the request still goes where the platform's registry or
   configuration says (context [015](../015-execution-authority/spec.md)).
5. **Given** an Agent Mode Run whose own snapshot declares the coding tool, **When** the model runs
   commands or edits files, **Then** they run in a gVisor session made for that attempt of the Run,
   with no network and no credential of the platform, on its thread's workspace only, and the
   session and every process in it end with the attempt (context [016](../016-coding-agent/spec.md)).

---

### User Story 5 - Clients and contexts speak one run language (Priority: P3)

SDK users poll runs and handle tool calls; internal contexts (runs, ledger, reconciler, erasure)
decide when a run is finished.

**Why this priority**: a vocabulary split causes stuck clients and wrong reconciliation, but
not data exposure.

**Independent Test**: `pytest test_sdk.py test_structure.py test_agent_harness.py`.

**Acceptance Scenarios**:

1. **Given** a run that reaches `action_required` or a terminal status, **When** the SDK monitor
   polls it, **Then** the monitor reports it.
2. **Given** the terminal status sets of every context, **When** they are compared, **Then**
   they are equal.
3. **Given** a run whose assistant is in Agent Mode, **When** an engine executes it, **Then** one
   worker holds it, every step and turn boundary is recorded, it ends in a status of that same
   vocabulary with a reason, and a worker that was lost is fenced out without any tool running
   again; **Given** ordinary chat, **Then** nothing of this applies (context
   [014](../014-agent-harness/spec.md)).

---

### User Story 6 - Only licensed installations run beyond the grace period (Priority: P3)

The platform CLI validates an offline license signed by Project David.

**Why this priority**: commercial protection; no tenant data at stake.

**Independent Test**: `pytest test_distribution.py`.

**Acceptance Scenarios**:

1. **Given** a forged, expired or malformed license, **When** it is validated, **Then** it is
   invalid; **Given** no license, **Then** the grace period ends.
2. **Given** a replaced public key in the environment or a future-dated grace marker, **When**
   validation runs, **Then** neither extends trust.

### Edge Cases

- Concurrency: two run admissions on one thread, revocation during resolution, erasure during
  admission. The code serialises them with row locks (`SELECT ... FOR UPDATE`), which SQLite
  ignores, so these pairs and the others like them meet on a MySQL server, at each step of both
  (research.md, D11).
- Replays: an exact replay of an attempt reservation returns the original; any difference
  conflicts.
- Defense in depth: several guards exist twice (a query filter and a post-check, a service
  check and a database constraint). The kill list mutates both layers where one alone is
  invisible.
- Missing configuration: signing, fingerprinting and encryption fail closed when their secret
  is absent or malformed.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (isolation): Every user-facing read, list, change and delete MUST be scoped to the
  authenticated owner, and a foreign id MUST answer like a missing one. Invariants: INV-IAM-08,
  INV-IAM-14, INV-CNV-01 to 05, INV-CNV-14, INV-AGT-01, INV-RUN-06, INV-INF-20, INV-KNW-01 to 03,
  INV-KNW-15, INV-TOL-03, INV-TRN-01, INV-TRN-09, INV-MEM-04, PI-07.
- **FR-002** (attribution): Owners, senders, ids, status and clocks MUST be assigned by the
  server. Invariants: INV-CNV-01, INV-CNV-07, INV-RUN-02.
- **FR-003** (authentication): Only active, unexpired, verified, unquarantined keys
  authenticate; protected keys stay outside self-service; secrets are stored hashed. The check of a
  key holds up no other request. An administrator can stop the access of one account and give the same
  access back, and nothing that the account owns changes; and can end the service key that a Portal holds for an
  account, for good. Invariants: INV-IAM-01 to 03, INV-IAM-10 to 12, INV-IAM-18.
- **FR-004** (erasure): Erasure MUST quarantine first, every admission path MUST honour the
  quarantine, and deletion MUST wait until the work admitted before it has ended and recorded its
  evidence and until every place outside the database that holds the account's access has confirmed
  that it dropped it. No other account's work holds it open, and it leaves nobody anything that only
  the erased account wrote or stored. Invariants: INV-IAM-04, INV-IAM-05, INV-IAM-13, INV-IAM-16,
  INV-IAM-17, INV-LED-08, INV-KNW-06, INV-TRN-07, INV-SBX-12, INV-COD-59, PI-01, PI-02, PI-03, PI-18.
- **FR-005** (profiles): Only administrators change other users; privilege and verification
  never change through self-service; accepted updates persist; no flow that takes an external
  identity reaches an administrator's account. Invariants: INV-IAM-06, INV-IAM-07, INV-IAM-09,
  INV-IAM-15.
- **FR-006** (conversation integrity): Messages are owner-only, attach only owned live files,
  cannot forge reserved metadata and keep persistence order; one scratchpad per thread; the copy of a
  thread that Redis holds is the thread's own, whole or its end. A field that a route accepts is
  stored or refused, and a reply is not lost to a fault of the database that passes.
  Invariants: INV-CNV-04 to 06, INV-CNV-08 to 13.
- **FR-007** (assistants): Assistant ids are unique, the playground namespace and protected
  assistants (one for the Playground's chat and one for its coding tasks) are reserved, MCP-managed tools change only through MCP, and Auto max tokens is
  stored as NULL and never replaced by the column's default (the playground assistant starts
  on Auto). What a create or an update accepts is stored, and leaves the assistant readable.
  Invariants: INV-AGT-02 to 07.
- **FR-008** (run lifecycle): One active run per thread, a resolved non-blank model, coherent
  status and timestamps, final terminal states, read-only usage, admin-only status writes, and
  no completed run for a model turn that had
  neither a reply nor a tool call, nor for a call to the model that failed. A model is asked for its
  calls in the form that is read. One request executes a Run at a time, a setting that a request
  sends is applied or refused, a stream always ends and says how, a stop of the API leaves no Run
  open, a call of the client's own function keeps the answer that it got first, and what a Run says or
  runs is not in the log. A conversation that its owner deletes leaves nothing of itself in the records of
  its Runs. Invariants: INV-RUN-01 to 24, PI-13, PI-17.
- **FR-009** (execution ledger): Epochs, actors, events and delegations follow their write-once
  and lineage rules, and reconciliation never treats inactivity as proof. Evidence goes by itself and as a
  whole 365 days after it was made, unless a person holds it for a case. Invariants:
  INV-LED-01 to 07, INV-LED-09, PI-05, PI-12.
- **FR-010** (accounting): Usage evidence is consistent, owner-bound and immutable, summarised
  only from the owner's ledger, dispatched once and recovered only with proof. Invariants:
  INV-INF-01 to 03, PI-03, PI-04.
- **FR-011** (secrets): Provider secrets and credentials are encrypted, write-only,
  owner-scoped, released only for active matching keys; keyed operations fail closed; and the keys
  that protect what is stored can be replaced without losing any of it.
  Invariants: INV-INF-04 to 07, INV-INF-19, INV-INF-21, INV-INF-31, PI-09.
- **FR-012** (knowledge): Search sees only published generations of live owned sources;
  ingestion is fenced and retried with backoff; download links are owner-minted, unalterable,
  bounded and fail closed, and what they open runs nothing on the platform's origin; what one owner
  stores and one search reads is bounded, and what is purged is gone where it was written.
  Invariants: INV-KNW-02 to 23, PI-08, PI-10.
- **FR-013** (outbound): Every tenant- or model-influenced outbound access passes the outbound
  policy and is pinned; the connections that Core opens for one leave only through the agent
  egress plane, which checks each pinned address again; the browser and SearxNG reach no network
  but Core's API's, SearxNG's engines only through the plane; the outbound planes share one core
  and import nothing of one another. What a page or a tenant's server sends has a bound that the
  platform sets. Invariants: INV-TOL-01 to 05, INV-TOL-07, INV-TOL-10 to 15, INV-TOL-17, PI-06,
  INV-GWY-01 to 06, INV-ARC-04.
- **FR-014** (published language): One run vocabulary across contexts and the SDK; one import
  root in Core (the wheel's two entry points aside); fixed public error messages (what a client,
  a stream or a stored public field says about a failure that nobody planned is a fixed text and
  the exception goes to the server log; words that the product wrote for the caller stay).
  Invariants: INV-ARC-01, INV-ARC-02, INV-ARC-03, PI-11.
- **FR-015** (licensing): Only trust-anchor-signed, unexpired licenses are valid; the grace
  period is finite and a local marker cannot extend it. Invariants: INV-DST-01, INV-DST-02.
- **FR-016** (training): Training jobs are owner-only, cancellation never rewrites a finished
  job, and a fine-tuned model is resolved for its owner only. Invariants: INV-TRN-01, INV-TRN-02,
  INV-TRN-03 (context [010](../010-training/spec.md) holds the rest of the training application).
- **FR-017** (executable invariants): Every invariant MUST be proved by at least one test, every
  gap MUST be a strict expected failure or documented, and every enforced invariant MUST have a
  required mutant that the suite kills. Constitution principle VIII.
- **FR-018** (agent execution): A Run executes as an agent only when its stored snapshot says so;
  one worker executes it at a time and a lost one is fenced out; every step is recorded by the
  transaction that makes it and every turn boundary is a checkpoint that can be recomputed; the
  Run ends in an explicit status with a reason, its Actions and attempt end with it, a cancel is
  final, and nothing that a lost worker left open is run again. All that write to one Run take turns
  and decide from what is committed, whichever comes first. Ordinary chat is unchanged.
  Invariants: INV-HRN-01 to INV-HRN-10, PI-15, PI-22. Constitution principle X.
- **FR-019** (execution authority): The platform decides what an execution may do, and neither a
  model's output nor a field that a client can write is an authority. A tool that a model names
  runs only if the Assistant declared it, by one decision and one registry that cover every name
  the dispatcher routes and the functions of the client and of MCP; the keys that the engine keeps
  in a Run's metadata cannot be written by a client, and the user that a worker acts as is the
  Run's owner; the destination of a model call is the registry's or the operator's and never a
  field of the request; every route authenticates or is on a closed list, and a foreign id
  answers like a missing one on every route; a key can be made to read and nothing else, in the
  main API and in the training application; a message names only an Assistant its writer may use;
  a tenant cannot give a function the name of an orchestration tool or move the counter of its
  own turn budget; the web cache is kept per tenant; no source file carries a credential; a signer
  has no default secret and a tool failure says nothing about its cause. The decision is the same
  in every execution mode. Invariants: INV-AUT-01 to INV-AUT-25. Constitution principle XI.
- **FR-020** (prompt caching): What a Run sends its model grows at its end, so that a host that keeps
  prompts can serve each call from the one before it; in such a cache, which all owners share, no owner is
  served what another owner's request left there; and what a host served and stored is recorded, settled
  and shown as such. Invariants: INV-RUN-08, INV-INF-18, INV-COD-37, INV-COD-38. Constitution principles I
  and X. Contract: [prompt-caching.md](../007-inference-accounting/contracts/prompt-caching.md).
- **FR-021** (published services): A compose file that the repository ships or generates MUST NOT
  publish, beyond the loopback interface, a service that does not authenticate its callers, and a
  data store MUST require a credential of its own. Constitution principles I and V and the rule for
  controls in deployment configuration. A cluster of several hosts joins over an interface that the
  operator names, on a private network, or a private overlay, and the platform's model server serves a
  fine-tuned adapter only under its own id (INV-TRN-03). Invariant: INV-ARC-05, kept since 2026-12-26
  ([tasks.md](tasks.md) T205, T206).
- **FR-022** (images): An image that the repository builds MUST NOT accept a login or a key that
  its operator did not configure. Invariant: INV-ARC-06, kept since 2026-12-26
  ([tasks.md](tasks.md) T207) and published with the images of Core 1.93.0 on 2026-12-28. Whoever runs
  a GPU node on an older inference image updates it: the platform package's
  [UPDATING.md](../../packages/platform/docs/UPDATING.md) says how.
- **FR-023** (container privileges): A container of a shipped stack MUST receive only the
  capabilities, devices, sockets and settings that its service uses. Constitution principle IX asks
  this of the sandbox. Invariant: INV-ARC-07, kept since 2026-12-26 ([tasks.md](tasks.md) T208): no
  container gets the Docker socket, only the network planes get capabilities, and the training and
  inference services are handed by name the settings that they read, never the whole `.env`.
- **FR-024** (image inputs): Every image MUST be built from a base pinned by digest and from pinned
  packages. Invariant: INV-ARC-08, for the inference image, kept since 2026-12-26
  ([tasks.md](tasks.md) T209): its base and what it copies from are named by digest, its Python
  packages have exact versions and no build runs a script from the network. Not kept by the other
  images, whose bases are named by tag and some of whose packages float: [tasks.md](tasks.md) T221,
  open. Which of this repository's packages every image contains is FR-035.
- **FR-025** (memory across sessions): An agent keeps notes about a user for later conversations
  only where its Assistant declares memory, for one end user of one tenant at a time, and never
  where the Thread names nobody (unless the Assistant keeps the account's own). The notes are data
  to the model, bounded, readable and deletable by their owner and erased with the account.
  Invariants: INV-MEM-01 to INV-MEM-05. Constitution principles I, II and XII.
- **FR-026** (framework upgrades): An upgrade of the web framework MUST keep what Core does for
  its callers: a request's database session is released when the route returns, before its answer
  is sent, so that a stream holds none, and a JSON body sent without a Content-Type is read. Core's
  package MUST ask for the versions that its API image installs, so that whoever installs it to work
  on it gets what is run. Invariant: INV-ARC-09 ([tasks.md](tasks.md) T211, T219).
- **FR-027** (browser security headers): Every answer of the Core API, a redirect, a refusal, a
  preflight and an unhandled failure among them, MUST carry `X-Content-Type-Options: nosniff` and
  `Referrer-Policy: same-origin`, unless its route states its own. No framing rule is added,
  because an application may show a file of Core's or a watched computer in a frame of its own.
  Every answer MUST also carry `Strict-Transport-Security` with the max-age of `HSTS_MAX_AGE`, or
  300 seconds where the operator sets none, and MUST carry none where the value is empty or not a
  number of seconds; it MUST NOT ask for `preload` or `includeSubDomains`. Core cannot see the
  caller's transport and need not: a browser ignores the header over plain HTTP, so a Core without
  HTTPS works as it did, and five minutes soon free a host that also serves something else over
  plain HTTP (its operator sets an empty value). Where every client reaches Core over HTTPS and
  every certificate renews by itself, the operator raises it in stages: 86400, 2592000 and
  31536000, each after checking that sign-in, API clients, the SDK and integrations work. A refusal
  that a proxy in front makes itself (its rate limit, a body too large, an upstream that does not
  answer) carries none of these, and the training service sends none: browsers keep the policy from
  earlier answers. A deployment MUST read these headers in an answer of the API that it has started,
  `Strict-Transport-Security` with the operator's number of seconds among them where it is on, and MUST take
  the release back where one is missing or says otherwise.
  Invariant: INV-ARC-10 ([tasks.md](tasks.md) T212, T213, T225).
- **FR-028** (the migration that an image expects): The API image MUST name the one newest migration
  that it expects without a setting, a database or a network, because a release asks the new image for
  it before anything changes. A migration that takes a table's definition from the service that uses
  it MUST open no database by importing it. Invariant: INV-ARC-11 ([tasks.md](tasks.md) T217).
- **FR-029** (the API's log): The API's log MUST be set up once, by the program that starts, with the
  time, the level and the name of its module on each line, and the operator's `LOG_LEVEL` MUST decide
  its level. No level that an operator can choose shows what a Run says, runs or searches for: a lower
  one than INFO counts as INFO, as an empty or unknown one does. No logger of Core, of its shared packages
  or of the SDK MAY have a handler or a level of its own, which would write its lines whatever the operator
  asked for. Invariants: INV-ARC-12, INV-RUN-11, INV-TOL-06 ([tasks.md](tasks.md) T218, T231).
- **FR-030** (workload identity): Where a deployment runs on a cloud host and uses workload
  identities, each container MUST get only the rights of its own work, from the host's broker and
  never from the cloud's metadata service, and one service alone MAY remove the versions of an
  object. Without them nothing changes and nothing needs a cloud. Invariants: INV-WLD-01 to
  INV-WLD-07 (context [019](../019-workload-identity/spec.md)).
- **FR-031** (paid use): What costs the platform money MUST be admitted by the billing service before
  it starts (a managed model call and, where the operator turned its charging on, a call of a platform
  tool and the time of a coding session) or before it is shown (the growth of vector storage), MUST
  buy no more than was held for it, and MUST end in one recorded outcome that is settled or released.
  Charging for tools, storage and sandbox time is off by default, and nothing asks while it is.
  Invariants: INV-INF-23, INV-INF-26 to INV-INF-30, INV-TOL-08, INV-TOL-09, INV-TOL-16, INV-KNW-16,
  INV-KNW-19 to INV-KNW-21, INV-COD-56 to INV-COD-58 (contexts [007](../007-inference-accounting/spec.md), [008](../008-knowledge/spec.md),
  [009](../009-tool-integration/spec.md) and [016](../016-coding-agent/spec.md)).
- **FR-032** (what a column cannot hold): What a client sends for an Assistant, a Run, a message, an
  Action or an upload MUST be stored as it came or refused with 422 before anything is written, in
  fixed words that name the field and what it may hold: at most so many characters, or bytes of UTF-8
  where the column counts bytes; no half of an emoji that a client cut in two; a whole number that fits
  the column; a value that JSON has a form for. The limits are those of the database that the migrations
  build, so an Assistant's instructions hold 65,535 bytes and its name 128 characters. A message for a
  coding Run at work is refused before it waits, not when the engine writes it. Invariant: INV-ARC-13
  ([tasks.md](tasks.md) T222).
- **FR-033** (how long a log lasts): A host that the release workflow deploys to MUST keep no line of a log
  for longer than 30 days, whether a container, the journal or the system wrote it; what the host notes of
  itself, its packages and who signed in to it, is not among them. The deployment MUST set these limits
  itself, after each release that is live, each by itself; it MUST leave a limit alone that is there. One
  that did not take effect MUST be said, MUST be tried again by the next release and MUST NOT fail this one,
  and so MUST another rule that logrotate reads for the same logs be said, which would win. The tracing service of a shipped stack MUST
  forget a trace after three days, also in a stack that was installed before. The anchors of the execution
  ledger are evidence and no log: they last as long as what they prove (INV-LED-05, INV-LED-09). A container's
  log in a stack that an operator runs is limited by that operator. Invariant: INV-ARC-15
  ([tasks.md](tasks.md) T238; the change for a compose file of one's own is in [plan.md](plan.md)).
- **FR-034** (a restored backup): What was deleted MUST stay deleted when a backup of the database is
  restored. Each deletion through the API that a restore would undo, each note that an agent deletes for its
  user and each account erasure MUST be noted in the file storage before it is answered, with its time, a
  hash of the account and the request, and MUST NOT name an account or hold content. It MUST be noted too
  where the answer is an error although the deletion stands. What stands outside the database MUST NOT be
  deleted again, since that would take what was made since: of a deleted workspace only the repository that
  it was cloned from, which the database held, MUST go once more. A route that deletes is in one of the two
  lists of `test_deletion_journal.py`. One command MUST repeat what was deleted since the backup, accounts first and
  each deletion once, through the same route and as the account that did it, or as the owner whom the path
  names where the backup does not know that account or its rights. The key of a Portal that an administrator
  ended MUST end again also where the backup knows no administrator, or has the key as it was before the Portal
  took it. It MUST say what waits, what it cannot read and what it cannot know. An entry MUST last as long as routine backups are kept, and no longer. A
  storage that fails MUST NOT refuse a deletion. The API of the training service is not covered. Invariant:
  INV-ARC-14 ([tasks.md](tasks.md) T236; the operator's guide is `apps/core/docs/restoring-a-backup.md`).
- **FR-035** (this repository's packages in an image): An image of Core MUST contain the packages of this
  repository at the versions of the release that it belongs to, each package once, and MUST NOT be built where one
  package changed a file of another. A version of such a package MUST NOT be written by hand: a release publishes
  its packages before it builds an image, installs the files that it published and says no version of an image
  before the image was pulled again and answered; the API has migrated an empty database by then. A release of a
  package that an image contains MUST release Core as well. A change MUST be checked with the images that contain
  that change, not with the packages of the last release. Invariant: INV-ARC-16
  ([tasks.md](tasks.md) T244; the order of a release is in `RELEASING.md`).
- **FR-036** (the reference of the API): A deployment MUST serve the reference of its own API, without a key, at
  `/mydocs`: for each operation that it offers its words, its parameters and fields with theirs, an example for the
  shell and, where the SDK has the call, for Python, and the answer. The same words MUST stand in `/openapi.json`. An
  operation or a field MUST NOT be added without them, each example MUST run as it stands, and its answer MUST be the
  one that is shown. The page MUST load nothing from elsewhere, MUST NOT run a script that is not its own, MUST show
  words of the description as text only, and MUST NOT keep anything in the browser. Where the calls can be tried
  (`/mydocs/try`) stays Swagger's own page, and the former address `/altredoc` MUST lead to the reference.
  Invariant: INV-ARC-17 ([tasks.md](tasks.md) T256; how the words are written is told in
  `apps/core/src/api/entities_api/reference/words.py`).
- **FR-037** (an allowance of requests): The proxy of the shipped stack MUST count the requests of each API key by
  themselves, 300 a minute and 50 at once, wherever they come from, and those without a key for each visitor, with the
  same numbers. It MUST let ten more wait for their turn, so that a program that asks for one thing after the other is
  slowed down and never refused, and nobody waits longer than two seconds. It MUST NOT let one visitor further than ten
  times that, whatever it presents. It MUST take a visitor's address from a proxy in front, where that one is on a
  private network, and from nobody else. A refusal MUST be a 429 in the form of Core's errors and of the compatible
  APIs', MUST say when to ask again, and MUST NOT bring the address of the request into the error log, where the
  signature of a download link would stand. Nothing is done with a request that was refused, so the SDK MUST repeat it
  where it repeats one that the server failed. An upgrade MUST bring this to an installation whose `nginx.conf` is one
  that a release shipped, and MUST leave one of the operator's own as it is.
  Invariant: INV-ARC-18 ([tasks.md](tasks.md) T261; the numbers are in `nginx.conf`, the change of a deployment with files
  of its own is in [plan.md](plan.md)).
- **FR-038** (how much room there is): Core MUST tell an administrator in one answer, `GET /v1/admin/capacity`, how full the
  platform is: the disk of its containers as `df` counts it, with its files, the memory that a new program can have, the
  swap, for how long the processors worked, had nothing to do or waited for the machine below a virtual one, what is
  asked of the sandbox ([016](../016-coding-agent/spec.md) FR-122), and how the coding tasks that had a session in the last
  day ended, each once with the explorers that it sent. It MUST answer in numbers that name nobody, and tell
  nobody else. A part that cannot be read MUST be empty and MUST NOT fail the answer. The request MUST NOT hold a
  connection to the database while it asks the sandbox, which it MUST ask directly and for ten seconds at most. Core keeps
  none of it and judges nothing: an operator's own monitoring reads it every few minutes, compares and sends the alarms.
  Invariant: INV-ARC-19 ([tasks.md](tasks.md) T263).
- **FR-039** (what a container may take): Every service of a shipped stack MUST keep a log of a bounded size, and every service
  MUST have a ceiling of memory but those whose need follows the operator's data, their models or a setting of their own.
  Both MUST be settings with a default that the examples list, and `0` MUST take a ceiling away. The collector of traces
  MUST NOT write them into its log. An upgrade MUST bring this to an installation of an earlier release, MUST replace the
  collector's configuration where it is one that a release shipped, and MUST leave an operator's own configuration, logging
  and limits as they are. Invariant: INV-ARC-20 (GAP-277 closed; [tasks.md](tasks.md) T264; the change of a deployment with
  files of its own is in [plan.md](plan.md)).
- **FR-040** (a deployment of Core): A release MUST reach the host of production through one program on that host, by the digests
  of images that the release verified, and nothing else of the release MUST have to be installed there by hand. What the
  host's operator has not allowed in a file of their own, and what cannot work there, MUST be refused before anything has
  changed. A release MUST stand only once its containers are ready and stay up, its API reaches its stores and sends its
  security headers and, where the operator named an account for it, the public address has done what a customer asks: a Run
  whose model works with the code interpreter and makes a file that can be downloaded. Otherwise, and when the deployment is
  told to stop, the files, images and containers of before MUST run again. A migration MUST be tried on a copy of the database
  first, MUST run behind a whole copy that nobody else can read, and MUST NOT run without a person where the release before
  could not work with its result. Where the way back is not possible, or a deployment was killed, the next one MUST NOT begin
  until a person has settled it, with one command of the same program. A release MUST define those other services alone
  that the operator named, never a store, and MUST leave what the operator wrote. What a deployment prints is public: it
  MUST NOT name a customer, work under way or a setting of the host. Invariant: INV-ARC-21 ([tasks.md](tasks.md) T265; for the
  operator: [RELEASING.md](../../RELEASING.md), "Deployment"; research D16).

### Key Entities *(include if feature involves data)*

- **User, ApiKey, AccountErasure** (identity): the tenant, its hashed credentials and the
  pseudonymous erasure receipt.
- **Thread** (with Message and participants) and **Scratchpad** (conversation).
- **Assistant** (agent configuration, including MCP-managed tools).
- **Run** (with Action) (run execution).
- **ExecutionEpoch, ExecutionActor, ExecutionEvent, RunDelegation** and the **EvidenceRetentionHold** that
  keeps some of them for a case (execution ledger).
- **InferenceUsageAttempt, ProviderKey, Credential** (accounting and secrets).
- **File, VectorStore** (with VectorStoreFile associations) (knowledge).
- **McpServerRegistration**, the **OutboundOrigin** value object, the pinned **McpConnection**, the
  **ToolInvocationAttempt** of a billed tool and the rules of a **WebRead** (tooling).
- **TrainingJob, Dataset, FineTunedModel, InferenceDeployment** (training), **License, Runtime**
  (distribution), **RunMonitor, RunsClient, CommandLineClient, PublishedPackage, EventStream** (SDK).
- **ExecutionSandbox, SandboxWorkspace, IsolationPolicy** (execution sandbox), **AgentSession,
  ExecutionLease, AgentCheckpoint** (agent harness), **ToolAuthority, RunBookkeeping,
  ExecutionBoundary** (execution authority) and **CodingWorkspace, WorkspaceSession,
  ContextCondensation, NetworkCredential** (coding): rules over rows that exist, or sandbox state, and
  no table of their own.
- **GitAccountLink, BilledSession, CredentialRevocation** (coding, a table each), **MemoryPartition**
  (memory, one table).
- **EgressPlane, EgressTunnel, NetworkPlacement** (outbound gateway) and **WorkloadIdentity,
  MetadataGuard, StorageErasure, DeploymentCheck** (workload identity): containers, connections and
  the host's own files, and no table.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 100% of catalogued invariants (353) are proved by at least one test; checked by
  `test_registry.py`.
- **SC-002**: 100% of required mutants (4828, 61 of them on MySQL) are killed; checked by
  `test_kill_list.py` and `mutation/run_kill_list.py`.
- **SC-003**: Every registered gap (250) is either open, and then encoded as a strict expected
  failure or documented, or closed (247), and then guarded by its regression tests and at least one
  required mutant; fixing an encoded open gap is detected automatically. Three are open today: GAP-53
  and GAP-223 (strict expected failures) and GAP-97 (documented, accepted by the maintainer).
- **SC-004**: After remediation of the baseline's gaps, zero critical and zero high gaps remained
  (at baseline: 2 critical, 4 high; GAP-01 and GAP-04 closed on 2026-12-11 and GAP-02, GAP-03,
  GAP-06 and GAP-09 on 2026-12-12). The execution sandbox context registered on 2026-12-14 added
  one critical gap (GAP-21) and two high gaps (GAP-22, GAP-23), first left open by decision and
  then closed the same day when the maintainer decided that gVisor becomes the default (its
  migration plan says what a deployer does): no gap of any severity is open. The agent harness
  context registered on 2026-12-15 added two high gaps (GAP-27, GAP-28) and two medium ones
  (GAP-29, GAP-30), closed in the same change: still no gap of any severity is open. The
  execution authority context registered on 2026-12-16 added one critical gap (GAP-33), one high
  gap (GAP-32), one medium gap (GAP-31) and three low ones (GAP-34, GAP-35, GAP-36), closed in the
  same change; the same pull request then closed the findings that the investigation had left for
  the maintainer, one high gap (GAP-37, a credential in a public source tree), one medium (GAP-44)
  and six low ones (GAP-38 to GAP-43): again no gap of any severity is open. Phase 1 of the coding
  agent ([016](../016-coding-agent/spec.md)) closed on 2026-12-17 the medium gap that its design
  had found (GAP-45, a fine-tuned model resolved for any owner who had its id), and on 2026-12-18
  the two medium gaps that checking its local source found (GAP-46 and GAP-47, a run's tool
  exchanges lost in prompts that Core writes itself). The same day the sandbox context registered
  and closed, at the maintainer's request, one critical gap (GAP-48, the computer shell outside the
  sandbox) and one high gap (GAP-49, a sandbox container with the whole configuration and the
  stack's network), and the review of that pull request one medium gap (GAP-50, erasure and a call
  that outlives its request): no gap of any severity is open. Phase 2a of the coding agent
  registered no gap on 2026-12-19. Running OpenHands against phase 1 the same day registered and
  closed one high gap (GAP-52, the route refused the prompt cache key that OpenHands sends) and one
  medium gap (GAP-51, Ollama refused every history with a tool call): no gap of any severity is
  open. Phase 3 of the coding agent registered and closed one high gap the same day (GAP-54, the
  usage ledger refused every managed call of an Agent Mode Run), and registered one medium gap
  that stays open by decision (GAP-53, the legacy truncation of ordinary Runs, until the
  maintainer decides 016 research M11). The outbound gateway
  ([017](../017-outbound-gateway/spec.md)) registered and closed on 2026-12-20 three medium gaps
  (GAP-59 to GAP-61, connections that left Core's API container with one wall, and a browser and a
  search engine on the platform's network with a way out) and three low ones (GAP-62 to GAP-64).
  The second reading of the merged coding agent registered and closed on 2026-12-21 and 22 three high
  gaps (GAP-65, no Run that was asked for at the route got its Agent Mode attempt or its coding
  tool; GAP-66, a call without an answer stopped every later coding Run of its thread; GAP-67, a
  workspace in use could be emptied or removed), three medium ones (GAP-68, one request of a guest
  could stop a shared proxy; GAP-71, a worker that had lost its Run could still write into its thread;
  GAP-72, nothing deleted the workspaces that were kept once the coding tool was switched off) and
  two low ones (GAP-69 and GAP-70). Running the same Runs on a MySQL server, which the suite's SQLite
  cannot stand in for, registered and closed on 2026-12-22 two more high gaps (GAP-73, a cancel failed
  when it met a write of the Run's worker; GAP-74, a writer that had waited for a Run decided from
  what it had read before), one medium one (GAP-75, the first writes of different Runs refused each
  other) and one low one (GAP-76, a cancelled Run could carry the text of a failure). The server that
  then went into CI, and a check of an API key that held up every other request, registered and closed
  the same day two medium gaps more (GAP-77, GAP-78), and so did the first pull request that Core was
  asked for in a private repository on GitHub itself (GAP-79, medium, a token that could not read the
  two branches). The coding agent's first trials beside another harness registered and closed two
  medium gaps and one low one on 2026-12-23 (GAP-80, what a model writes beside its calls was not given
  back to it; GAP-81, one answer that broke off ended the Run; GAP-82, a folder that is not there), and
  their records, read again the same day, three medium ones more (GAP-83, a second of the platform's own
  for every call; GAP-84, a model that nobody told how many steps it has; GAP-85, a clock that kept every
  prompt cache from serving a coding Run). What the coding agent keeps in the Files service, read
  against that service's new storage, registered and closed one medium gap more on the same day
  (GAP-86, no archive could be imported into a workspace), and prompt caching, which the maintainer asked
  for, three medium ones and a low one (GAP-87, contexts that no prompt cache could serve; GAP-88, a cache
  that did not tell owners apart; GAP-89, a chat that forgot what was said before a pause; GAP-90, stored
  tokens that no caller was shown). Five tasks of a public benchmark on another managed model registered
  and closed one medium gap more the same day (GAP-91, a Run on Ergo could be completed with nothing
  done), and what the terminal had answered in them a medium and a high one (GAP-94, a silent command
  held up the terminal after it had ended; GAP-95, a failed test run could be told as passed). The code of
  the coding session's network, read against its contract once more, registered and closed one high gap
  more the same day (GAP-107, the egress proxy asked less of a request than its rule says). Every end that a
  model's reply can have, played on every kind of worker, registered and closed two medium ones and a high
  one the same day (GAP-92 and GAP-93, a reply that was cut off or never came could complete a Run; GAP-96,
  four kinds of worker kept a coding Run's results from its model), and an independent reading of the
  released code a high one and eight medium ones (GAP-108, the settings of the command-line client were not
  held to its user's; GAP-109 to GAP-116, what the calls to a model promise did not hold at their edges).
  One coding task on every kind of model, on the whole stack, registered and closed the last high one the
  same day (GAP-117, on Llama models a call that came as data was lost).
  The command-line client's words for commands in the background registered and closed one medium gap more
  the same day (GAP-102, a yes ran a command that was not shown), and Core's log after the runs on the whole
  stack another (GAP-121, the last steps of a Run whose client went away were cut short). The check of a
  coding Run's work and the reads that run together registered and closed one medium gap (GAP-97, a Run was
  completed on its model's word) and three low ones the same day (GAP-98 to GAP-100), and running a large
  project's tests in a session one high one (GAP-101, a sandbox's memory limit was held to a wrong count) and
  a medium one (GAP-125, `localhost` had no address in a session).
  What a coding Run asks outside its session registered and closed three medium gaps more the same day
  (GAP-118, the log held what Runs searched for and the whole address of MCP servers; GAP-119, such a
  call was neither shown nor asked about; GAP-120, a session with an MCP server outlived its Run). Core's
  log, read for every kind of model, and the question what becomes of a call that nobody can read registered
  and closed one medium gap each the same day (GAP-122, the log held what was said in Runs; GAP-123, such a call
  was lost and could complete a coding Run). A second independent check of the coding agent's spec registered and
  closed a high one the same day (GAP-124, the results of one reply could end a Run and its thread), and one in the
  sandbox (GAP-131, a coding session's memory was looked at too seldom), and one that asked what a stop of Core
  leaves (GAP-132, every open reply stayed in progress and blocked its thread), and a medium one the day after
  (GAP-126, beside a long task text a Run paid for a summary at nearly every step), and two more
  (GAP-127, a yes ran more of a long call than its owner was shown; GAP-128, a late yes ran a command in another
  folder than its owner had seen): zero
  critical and zero high gaps were open. GAP-97 was reopened on 2026-12-26 and accepted by the
  maintainer. Rebuilding every spec from the code on 2026-12-26 and 27 registered 74 gaps more (two
  critical, 28 high, 33 medium, 11 low) and closed all but GAP-223 (old versions of files on a
  versioned bucket), which was registered as high and is medium since an erasure removes them for
  every file the account still has. Running the whole stack, a new local install, the public API played
  end to end and a review of request settings registered and closed eight more by 2026-12-29 (two high,
  four medium, two low), and holding the specs against the code seven more on 2026-12-30 (four medium,
  three low). Three readings registered and closed eight more on 2026-12-31. That day's work, read with a fresh context before
  its release, showed two that the released Core had too: one high (GAP-270, an MCP server that failed during a call
  cancelled the whole Run) and one medium (GAP-271, a server that never answered the goodbye held up whoever left it). The
  code, read for how long it keeps information and what a deletion reaches, showed five, all medium (GAP-260 to
  GAP-264), and an installation of the SDK, looked at package by package, one low (GAP-265). Open work finished the
  same day registered and closed four more, three medium: what a host learns of a download (GAP-266), what an image
  of Core contains (GAP-267), a model's tool call in the form of its own family (GAP-268), and one low, the call of a
  cancelled Run (GAP-269). Four more came on 2027-01-01: two Assistants of one name (GAP-272, low), a search that was
  refused beside another one (GAP-273, medium), a managed reply at its limit (GAP-274, medium), and the end of a
  cancelled reply (GAP-275, medium). Three came on 2027-01-02: callers behind one proxy shared one allowance of requests
  (GAP-276, high), a container's log and memory had no end but the host's (GAP-277, medium), and an upgrade stopped the
  sandbox of an older installation (GAP-278, medium).
  Today no critical or high gap is open. The critical
  defects of this spec that the convergence of 2026-12-26 found are closed (T205 to T207; the fix of
  T207 reached users with the inference image of Core 1.93.0 on 2026-12-28).
- **SC-005**: The suite runs offline on a 4-core machine: the tests in some 40 minutes, the tests on
  MySQL against a server on it in some 8 more, and the kill list in about four and a half hours. CI runs
  the tests with every change in three parts at once, of 11 to 15 minutes each, beside the ones on MySQL;
  the kill list runs every night, in eight parts and one on MySQL, each held under an hour. (The baseline's suite
  took 5 minutes with its kill list; what a rule, a test and a mutant for each fix added is in
  [plan.md](plan.md).)

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour being specified. The baseline assumed that the
  six legacy repositories stay the source of truth until the cutover; since then core and
  services release from this monorepo (core 1.70.2 and services 1.3.0), and so does the SDK
  (1.124.0), so remediation lands here: GAP-01 and GAP-04 were closed on `dev` by the
  convergence of 003 and 009, and the conversation, files, SDK, identity and run gaps (GAP-02,
  GAP-03, GAP-11, GAP-12, GAP-06, GAP-07, GAP-14, GAP-16, GAP-09, GAP-05 and GAP-13) on
  2026-12-12 by the convergence of 003, 008, 012, 002 and 005. The licensing, import root,
  ledger anchor, non-disclosure and error text gaps (GAP-08, GAP-15, GAP-17, GAP-10 and GAP-18)
  followed the same day, by the convergence of 011, this spec, 006, 002 and 005. Later gaps
  did not come from a convergence pass: GAP-19 (an empty model turn, 2026-12-13) and GAP-26 (the
  playground assistant's token cap, 2026-12-14) from a run that was read, GAP-20 to GAP-25
  (2026-12-14) from the sandbox story, GAP-27 to GAP-30 (2026-12-15) from the agent harness
  request, GAP-31 to GAP-36 (2026-12-16) from the investigation of who decides what an
  execution may do ([015 research](../015-execution-authority/research.md)), GAP-37 to GAP-44
  (2026-12-16) from the findings that investigation had left for the maintainer, and GAP-45
  (2026-12-17) from the design of the coding agent ([016 research](../016-coding-agent/research.md),
  E34), closed by its first phase. The gaps since are named with their source in the
  [gap report](gap-report.md): GAP-150 to GAP-237 come from the second convergence of every context
  (2026-12-26 and 27), GAP-246 to GAP-254, GAP-257 and GAP-259 from holding the specs against the code
  (2026-12-30), and the same day GAP-255 from trying a memory cap on the sandbox's own image, GAP-256 from
  trying GitHub's own MCP server and GAP-258 from taking the SDK's old log helper out. GAP-270 and GAP-271 (2026-12-31)
  come from an independent reading of that day's work, and GAP-260 to GAP-264 (2026-12-31) from reading the code
  for how long it keeps information and what a deletion reaches. GAP-265 (2026-12-31) comes from the question what
  somebody installs who installs the SDK.
- Since 2026-12-26 this overview also describes `dev` at e0e16e4, and since 2026-12-30 `dev` at 4607329.
  The platform ships in two
  ways: as a self-hosted stack that the `pdavid` CLI (`packages/platform`) configures and runs from
  its packaged compose files ([011](../011-distribution-licensing/spec.md)), and as a deployment of
  Core that the release workflow hands to a host, running the API, router, sandbox and ingestion
  worker images pinned by digest (`.github/workflows/deploy-core.yml`). Training and local
  inference run in self-hosted stacks only. The bytes of files live in the storage backend that
  each record names ([018](../018-durable-object-storage/spec.md)). The bridges to an external
  billing service are off unless an operator turns them on.
- Owner-scoped 404 for foreign ids is the intended contract: the services package's own
  docstring promises non-disclosure and the training context already behaves that way.
- Infrastructure (Redis, the storage backends, Qdrant, the browser, GPUs) is replaced by
  in-process stand-ins; behaviour that only exists in that infrastructure (Qdrant filters, network)
  is specified but verified by review, not by this suite. MySQL is replaced by SQLite, except for
  what its row locks do, which the tests with the marker `mysql` prove on a server.
- Private portal repositories and the private governance repository are out of scope and were
  not read.
