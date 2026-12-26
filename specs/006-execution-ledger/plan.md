# Implementation Plan: Execution ledger

**Branch**: `006-execution-ledger` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/006-execution-ledger/spec.md`

## Summary

Specify the Execution ledger bounded context as it exists on `dev` and make its rules
executable: 8 aggregate invariants on ExecutionEpoch, ExecutionActor, ExecutionEvent and
RunDelegation, and the process invariants PI-05 (conservative reconciliation), PI-07
(lineage privacy) and PI-22 (the writers of one Run take turns), proved by 41 test functions and
guarded by 76 required mutants. Every rule is enforced; GAP-17 (an external anchor and a verifier
for the hash chain) was closed on 2026-12-12 with a new integrity service, an anchor daemon and a
verify command, and GAP-73 to GAP-75 and a share of GAP-78 (what the writers of one Run did to each
other on MySQL) on 2026-12-22. A pass of 2026-12-26 added what deep research writes (from dev at e0e16e4)
and found that the owner's metadata write of a Run keeps no lock (T020). The shared method is recorded in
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
`tests/invariants/test_run_record_locks.py`, `tests/invariants/test_mysql_meetings.py`), the required kill list
(`python mutation/run_kill_list.py --context ledger`)

**Target Platform**: the Core API container and the run worker that writes the ledger

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in half a minute, and on MySQL in about seven more; its 76
mutants in about three minutes on 4 cores

**Constraints**: offline; evidence stays opaque (no URLs or tokens in fixtures); the anchor sinks
are exercised with a list, the log and a temporary file, never a real log store

**Scale/Scope**: 4 aggregates plus retention holds, 11 invariants (8 aggregate, 3 process),
4 gaps and a share of GAP-78 (closed)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-LED-01, INV-LED-07 and PI-07 enforced with layered owner checks |
| II Erasure fenced and durable | Passes | INV-LED-08 enforced |
| III Aggregates own their invariants | Passes | write-once outcomes, slots and snapshots are decided inside the ledger service |
| IV Evidence append-only and verifiable | Passes | INV-LED-05 and INV-LED-06 enforced; GAP-17 (medium) closed 2026-12-12: anchors outside the database and a verifier |
| V Secrets never leave, errors say nothing | Passes | events refuse URLs and signed references (INV-LED-06) |
| VI Outbound access policy-gated | Not applicable | no outbound access |
| VII One published language | Passes | terminal states match the run vocabulary (INV-ARC-02 in [001](../001-platform-baseline/spec.md)) |
| VIII Invariants are executable | Passes | 11 of 11 invariants proved, 76 of 76 mutants killed |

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
├── daemons/anchor_execution_ledger.py          # the supervisord program that publishes the anchors
├── daemons/verify_execution_ledger.py          # the operator command that verifies chains against anchors
└── routers/runs_router.py                      # _ledger_owned_root (lineage reads)
apps/core/docs/execution-ledger-anchors.md      # operator guide: settings, storage, verification
packages/orm/src/projectdavid_orm/projectdavid_orm/execution_ledger.py   # the five tables
tests/invariants/test_execution_ledger.py       # the proofs (new)
tests/invariants/mutation/kill_list.yaml        # M-LED-01 to M-LED-36, M-PI05-01, M-PI05-02, M-PI07-01 (new)
```

**Structure Decision**: the baseline only read production code; GAP-17 added the integrity
service and the two daemons on 2026-12-12 and moved the digest text into one function of the
ledger service. The context's tests and mutants live in the shared suite under
`tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
