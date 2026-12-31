# Implementation Plan: Execution ledger

**Branch**: `006-execution-ledger` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/006-execution-ledger/spec.md`

## Summary

Specify the Execution ledger bounded context as it exists on `dev` and make its rules
executable: 9 aggregate invariants on ExecutionEpoch, ExecutionActor, ExecutionEvent,
RunDelegation and EvidenceRetentionHold, and the process invariants PI-05 (conservative reconciliation), PI-07
(lineage privacy) and PI-22 (the writers of one Run take turns), proved by 63 test functions and
guarded by 127 required mutants. Every rule is enforced; GAP-17 (an external anchor and a verifier
for the hash chain) was closed on 2026-12-12 with a new integrity service, an anchor daemon and a
verify command, and GAP-73 to GAP-75 and a share of GAP-78 (what the writers of one Run did to each
other on MySQL) on 2026-12-22. A pass of 2026-12-26 added what deep research writes (from dev at e0e16e4)
and found that the owner's metadata write of a Run kept no lock (GAP-166, T020, closed the same day). On
2026-12-31 evidence got an end: a year after it was made it goes, unless an operator holds it (GAP-261,
INV-LED-09, T021 to T023). The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: SQLAlchemy 2 services `execution_ledger_service.py` and
`execution_lifecycle_reconciler.py`; the lineage routes in `runs_router.py`
(`/runs/{id}/execution`, `/delegations`, `/execution-events`); ORM module
`projectdavid_orm/execution_ledger.py`; schemas `execution_ledger_schema.py`

**Storage**: MySQL/InnoDB tables `run_execution_epochs`, `execution_actors`,
`execution_events`, `run_delegations`, `evidence_retention_holds`; the suite uses one SQLite
database per test bound to Core's `SessionLocal`, and a MySQL server for the writers that meet

**Testing**: pytest (`tests/invariants/test_execution_ledger.py`,
`tests/invariants/test_evidence_retention.py`, `tests/invariants/test_run_record_locks.py`,
`tests/invariants/test_mysql_meetings.py`, `tests/invariants/test_mysql_run_claim.py`), the required kill list
(`python mutation/run_kill_list.py --context ledger`, and with `--mysql` for the six that need a server)

**Target Platform**: the Core API container and the run worker that writes the ledger

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in half a minute, and on MySQL in about seven more; its 78
mutants in about three minutes on 4 cores

**Constraints**: offline; evidence stays opaque (no URLs or tokens in fixtures); the anchor sinks
are exercised with a list, the log and a temporary file, never a real log store

**Scale/Scope**: 5 aggregates, 12 invariants (9 aggregate, 3 process), 7 gaps (closed)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v8.3.0 (2026-12-30).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-LED-01, INV-LED-07 and PI-07 enforced with layered owner checks |
| II Erasure fenced and durable | Passes | INV-LED-08 enforced |
| III Aggregates own their invariants | Passes | write-once outcomes, slots and snapshots are decided inside the ledger service; the writers of one Run take turns at its row (PI-22; GAP-73 to GAP-75, GAP-78 and GAP-166 closed) |
| IV Evidence append-only and verifiable | Passes | INV-LED-05 and INV-LED-06 enforced; GAP-17 (medium) closed 2026-12-12: anchors outside the database and a verifier. Evidence goes as a whole after its period and never while a hold is open (INV-LED-09; GAP-261, medium, closed 2026-12-31) |
| V Secrets never leave, errors say nothing | Passes | events refuse URLs and signed references (INV-LED-06) |
| VI Outbound access policy-gated | Not applicable | no outbound access |
| VII One published language | Passes | terminal states match the run vocabulary (INV-ARC-02 in [001](../001-platform-baseline/spec.md)) |
| VIII Invariants are executable | Passes | 12 of 12 invariants proved, 127 required mutants |
| IX, XI | Not applicable | no untrusted code and no tool authority in this context |
| X Agent execution explicit, bounded, durable | Passes | an attempt is the ledger's epoch and its number the generation; what an engine writes under it is [014](../014-agent-harness/spec.md)'s |
| XII What a caller sizes is bounded | Passes | an event holds allow-listed scalars, never a text that a caller sized (INV-LED-06) |

## Project Structure

### Documentation (this feature)

```text
specs/006-execution-ledger/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # epochs, actors, events, delegations, holds, reconciliation
├── contracts/
│   └── invariants.md        # generated: this context's invariants, gaps and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks + Convergence tasks
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Source Code (repository root)

```text
apps/core/src/api/entities_api/
├── services/execution_ledger_service.py        # reserve_epoch, reserve_actor, append_event,
│                                               # link_delegation, complete_epoch, _require_admissible_owner
├── services/execution_ledger_integrity.py      # anchors, sinks, LedgerAnchorer, verify_epoch_chain (GAP-17)
├── services/execution_lifecycle_reconciler.py  # classify, reconcile_terminal
├── services/evidence_retention.py              # expire_evidence: ledgers, Runs, audit records, anchors (GAP-261)
├── daemons/anchor_execution_ledger.py          # the supervisord program that publishes the anchors
├── daemons/purge_expired_evidence.py           # the supervisord program that deletes what is a year old
├── daemons/evidence_holds.py                   # the operator command that places, lists and releases holds
├── daemons/verify_execution_ledger.py          # the operator command that verifies chains against anchors
└── routers/runs_router.py                      # _ledger_owned_root (lineage reads)
apps/core/docs/execution-ledger-anchors.md      # operator guide: settings, storage, verification, what goes after a year
packages/orm/src/projectdavid_orm/projectdavid_orm/execution_ledger.py   # the five tables
tests/invariants/test_execution_ledger.py       # the proofs (new)
tests/invariants/test_evidence_retention.py     # the proofs of INV-LED-09
tests/invariants/mutation/kill_list.yaml        # M-LED-01 to M-LED-36, M-PI05-01, M-PI05-02, M-PI07-01 (new)
tests/invariants/mutation/kill_list_retention.yaml  # M-LED-37 to M-LED-73
```

**Structure Decision**: the baseline only read production code; GAP-17 added the integrity
service and the two daemons on 2026-12-12 and moved the digest text into one function of the
ledger service. The context's tests and mutants live in the shared suite under
`tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
