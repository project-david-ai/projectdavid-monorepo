<!--
Sync Impact Report
- Version change: template (unversioned) -> 1.0.0
- Ratification: first constitution of the Project David monorepo, reverse-engineered from the
  code on dev at 25af2f7 (2026-12-10). It takes effect when the pull request that adds it merges.
- Principles added: I Tenant isolation, II Erasure is fenced and durable, III Aggregates own
  their invariants, IV Evidence is append-only and verifiable, V Secrets never leave,
  VI Outbound access is policy-gated, VII One published language, VIII Invariants are executable
- Sections added: Domain model and invariant catalogue; Development workflow and repository
  boundaries; Governance
- Templates: .specify/templates/plan-template.md (Constitution Check reads these principles; no
  edit needed), spec-template.md and tasks-template.md (unchanged; specs/001-platform-baseline
  and the bounded context specs specs/002 to specs/012 show the expected use)
- Deferred: none. The known violations are not deferred items but registered gaps
  (specs/001-platform-baseline/gap-report.md), each encoded as a strict expected failure.
-->

# Project David Constitution

Project David is a multi-tenant agent platform: tenants hold API keys, threads, assistants,
runs, files, vector stores, MCP registrations, provider keys and training jobs, and the platform
executes model-directed work on their behalf. This constitution states the rules that every
component (Core, the ORM, common, services, the SDK and the platform CLI) must uphold. The rules
are not aspirations: each is backed by catalogued invariants in
`tests/invariants/invariants.yaml`, proved by tests and guarded by a mutation kill list.

## Core Principles

### I. Tenant isolation is absolute

Every resource has exactly one owning user, fixed by the server from the authenticated identity
at creation and never taken from a request body. Reading, changing, listing or deleting a
resource requires ownership (or an explicit, owner-granted share where the aggregate defines
one). A tenant MUST NOT be able to enumerate, read or infer the existence of another tenant's
resources: a foreign id answers exactly like a missing one (404). Rationale: the platform stores
conversations, files and credentials of many customers in one database; one missing check is a
cross-tenant breach.
Invariants: INV-IAM-02, INV-IAM-07, INV-IAM-08, INV-CNV-01 to 05, INV-CNV-07, INV-CNV-09,
INV-AGT-01, INV-RUN-02, INV-RUN-06, INV-INF-02, INV-INF-05, INV-INF-06, INV-KNW-01 to 05,
INV-TOL-03, INV-TRN-01, PI-07.

### II. Erasure is fenced and durable

Account erasure begins with a quarantine that is durable (a receipt keyed by a pseudonymous,
domain-separated hash), idempotent and complete (every key, protected ones included, is
revoked). From that commit on, every admission path (authentication, run admission, execution
ledger, inference accounting, credential issuance) MUST refuse new work for the account, in the
same transaction and lock order (user, receipt, resource). Quarantine deletes nothing; deletion
is a later, retryable step. Rationale: erasure must not race with new work, and a failed
erasure must leave enough state to finish it.
Invariants: INV-IAM-04, INV-IAM-05, INV-LED-08, PI-01, PI-02, PI-03.

### III. Aggregates own their invariants

State changes go through the aggregate's service, which checks the invariant in the same
transaction that writes it. Status and its timestamps move together; terminal states are final
(a finished run cannot be cancelled, a cancelled run cannot be revived, a terminal epoch is never
reused); server-owned fields (ids, owners, clocks, usage, reserved metadata) are never writable by
clients; every accepted change is persisted, and a change that cannot be persisted is rejected
rather than acknowledged. Rationale: these rules are what clients, workers and reconcilers rely
on when they act concurrently.
Invariants: INV-RUN-01 to 07, INV-CNV-06, INV-CNV-08, INV-AGT-02 to 04, INV-IAM-09, INV-TRN-02,
INV-LED-01 to 04, INV-LED-07.

### IV. Evidence is append-only and verifiable

Execution and usage evidence is written once and never rewritten: an epoch's outcome, an actor's
identity snapshot and an attempt's identity are immutable; events form a per-epoch hash chain;
evidence references are opaque; usage counts are never self-contradictory and never invented;
dispatch happens at most once per attempt; recovery needs explicit proof of inactivity;
reconciliation repairs only what is already terminal; retention purge never deletes a run that
anchors evidence, a hold or a delegation. Rationale: billing, audits and incident reviews depend
on this record being both complete and honest.
Invariants: INV-LED-05, INV-LED-06, INV-INF-01, INV-INF-03, PI-04, PI-05, PI-12.

### V. Secrets never leave and errors say nothing

API keys are stored only as salted slow hashes; provider secrets and credentials are encrypted at
rest, write-only and released only to the owner's active, matching key; keyed fingerprints and
signers fail closed when their key is missing or malformed (no fallback secrets). Signed links
are minted by the owner, unalterable and short-lived. Errors that reach a client or a persisted
public field are fixed messages: no raw exception text, hosts, credentials or other tenants'
identifiers. Rationale: a leak through a log line, an error message or a default secret is
still a leak.
Invariants: INV-IAM-01, INV-IAM-03, INV-INF-04, INV-INF-06, INV-INF-07, PI-09, PI-10, INV-ARC-03,
INV-DST-01, INV-DST-02.

### VI. Outbound access is policy-gated

Every server-side network access whose destination a tenant or a model can influence (MCP
servers, web reads, favicons, downloads) MUST pass the outbound network policy: an unambiguous
origin, HTTPS for public endpoints, every resolved address public (or inside an operator
allow-list for that exact origin), and a connection pinned to the vetted address. Rationale: the
platform runs inside private networks and cloud hosts with metadata services; an unguarded
fetch is a server-side request forgery.
Invariants: INV-TOL-01 to 05, PI-06.

### VII. One published language

Contexts and clients share one vocabulary for the run lifecycle and one set of terminal
statuses; the SDK recognises every status the server publishes. Core imports its own modules
under one canonical package name so each module and singleton exists once per process.
Rationale: two spellings of a status or a module silently split behaviour.
Invariants: INV-ARC-01, INV-ARC-02, PI-11.

### VIII. Invariants are executable

Every invariant in the catalogue is proved by at least one test in `tests/invariants/`; a known
violation is registered as a gap and encoded as a strict expected failure, so fixing it forces
the catalogue to be updated; every invariant the code enforces has at least one required mutant,
and the whole kill list MUST be killed. Changing a rule means changing the catalogue, its tests
and the kill list in the same pull request. Rationale: a rule that no test can fail is not a
rule.

## Domain model and invariant catalogue

- The domain model (bounded contexts, aggregates, value objects, process invariants) is
  `specs/001-platform-baseline/data-model.md` (the context map and the flows between contexts)
  together with the data model in each bounded context's own spec. The catalogue
  `tests/invariants/invariants.yaml` is the single source of truth for invariant ids, rules,
  status and gaps; the human-readable contracts (the whole catalogue in
  `specs/001-platform-baseline/contracts/invariants.md`, each context's slice in its spec) are
  generated from it.
- Every bounded context has its own spec under `specs/`, named in the catalogue; a new context
  gets a new spec. The platform's cross-cutting rules live in `specs/001-platform-baseline`.
- Invariant ids are stable. A retired invariant keeps its id with a note; a new one takes the
  next number in its context.
- Severity of a gap: critical (cross-tenant data exposure or server-side request forgery
  reachable by any tenant), high (cross-tenant read of identifiers or integrity loss), medium
  (misleading or weakened guarantees), low (missing information).

## Development workflow and repository boundaries

- Until the cutover, `packages/` and `apps/` mirror the legacy repositories and are not edited
  here (AGENTS.md); remediation of a gap lands in the legacy repository and arrives through the
  catch-up import. Specs, the constitution and the invariant suite live outside those
  directories.
- Work lands on `dev` through pull requests; `main` is frozen until the cutover. Nothing is
  published from this repository (`RELEASES_ENABLED` and `PUBLISH_ENABLED` stay unset).
- Nothing from the private portal repositories or the private organisation governance
  repository is copied here.
- A change to production code that touches an invariant runs the invariant suite including the
  kill list (`cd tests/invariants && python -m pytest`) before review.

## Governance

This constitution supersedes conflicting practice in this repository. Amendments are pull
requests to `dev` that update this file, the catalogue, the tests and the kill list together,
with a Sync Impact Report at the top of this file. Versioning is semantic: MAJOR for removing or
weakening a principle, MINOR for adding a principle or a section, PATCH for clarifications.
Reviewers check new work against the principles (the plan template's Constitution Check) and
reject a pull request that makes a catalogued invariant unprovable, deletes a gap test without
fixing the gap, or leaves a required mutant alive. Exceptions are recorded as gaps, never as
silent omissions.

**Version**: 1.0.0 | **Ratified**: 2026-12-10 | **Last Amended**: 2026-12-10
