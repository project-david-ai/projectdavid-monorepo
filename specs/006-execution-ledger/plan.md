# Implementation Plan: Execution ledger

**Branch**: `006-execution-ledger` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/006-execution-ledger/spec.md`

## Summary

Specify the Execution ledger bounded context as it exists on `dev` and make its rules
executable: 8 aggregate invariants on ExecutionEpoch, ExecutionActor, ExecutionEvent and
RunDelegation, and the process invariants PI-05 (conservative reconciliation) and PI-07
(lineage privacy), proved by 13 test functions and guarded by 16 required mutants. Every rule is
enforced; GAP-17 records a missing capability (an external anchor and a verifier for the hash
chain) and becomes a remediation task for the legacy `projectdavid-core` repository. The shared
method is recorded in [001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: SQLAlchemy 2 services `execution_ledger_service.py` and
`execution_lifecycle_reconciler.py`; the lineage routes in `runs_router.py`
(`/runs/{id}/execution`, `/delegations`, `/execution-events`); ORM module
`projectdavid_orm/execution_ledger.py`; schemas `execution_ledger_schema.py`

**Storage**: MySQL/InnoDB tables `run_execution_epochs`, `execution_actors`,
`execution_events`, `run_delegations`, `evidence_retention_holds`; the suite uses one SQLite
database per test bound to Core's `SessionLocal`

**Testing**: pytest (`tests/invariants/test_execution_ledger.py`), the required kill list
(`python mutation/run_kill_list.py --context ledger`)

**Target Platform**: the Core API container and the run worker that writes the ledger

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in a few seconds; its 16 mutants in well under a
minute on 4 cores

**Constraints**: no edit under `apps/` or `packages/`; offline; evidence stays opaque (no URLs or
tokens in fixtures)

**Scale/Scope**: 4 aggregates plus retention holds, 10 invariants (8 aggregate, 2 process),
1 documented gap

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-LED-01, INV-LED-07 and PI-07 enforced with layered owner checks |
| II Erasure fenced and durable | Passes | INV-LED-08 enforced |
| III Aggregates own their invariants | Passes | write-once outcomes, slots and snapshots are decided inside the ledger service |
| IV Evidence append-only and verifiable | Passes with a gap | INV-LED-05 and INV-LED-06 enforced; GAP-17 (medium): no external anchor or verifier |
| V Secrets never leave, errors say nothing | Passes | events refuse URLs and signed references (INV-LED-06) |
| VI Outbound access policy-gated | Not applicable | no outbound access |
| VII One published language | Passes | terminal states match the run vocabulary (INV-ARC-02 in [001](../001-platform-baseline/spec.md)) |
| VIII Invariants are executable | Passes | 10 of 10 invariants proved, 16 of 16 mutants killed |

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
├── services/execution_lifecycle_reconciler.py  # classify, reconcile_terminal
└── routers/runs_router.py                      # _ledger_owned_root (lineage reads)
packages/orm/src/projectdavid_orm/projectdavid_orm/execution_ledger.py   # the five tables
tests/invariants/test_execution_ledger.py       # the proofs (new)
tests/invariants/mutation/kill_list.yaml        # M-LED-01 to M-LED-13, M-PI05-01, M-PI05-02, M-PI07-01 (new)
```

**Structure Decision**: production code is read, never edited; the context's tests and mutants
live in the shared suite under `tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
