# Implementation Plan: Client SDK (published language consumer)

**Branch**: `012-client-sdk` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/012-client-sdk/spec.md`

## Summary

Specify the SDK's side of the published run language and make it executable: the process
invariant PI-11, proved by 1 test function. The monitor does not recognise the published
statuses today (GAP-09, high), so nothing enforces the rule and no mutant is required yet; the
fix becomes a remediation task for the legacy `projectdavid` SDK repository. The shared method is
recorded in [001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; the SDK requires Python 3.10 or later

**Primary Dependencies**: `packages/sdk/src/projectdavid/utils/run_monitor.py` (`HttpRunMonitor`);
the status vocabulary from `projectdavid_common` (`enums.py::StatusEnum`)

**Storage**: none (client side)

**Testing**: pytest (`tests/invariants/test_sdk.py`) against an in-process stand-in for the run
API, strict xfail for GAP-09

**Target Platform**: client machines and services that embed the SDK

**Project Type**: client library

**Performance Goals**: the context's test in seconds

**Constraints**: no edit under `apps/` or `packages/`; offline

**Scale/Scope**: 1 aggregate (RunMonitor), 1 process invariant, 1 gap

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Not applicable | the SDK authenticates as the tenant; isolation is the server's |
| II Erasure fenced and durable | Not applicable | |
| III Aggregates own their invariants | Not applicable | |
| IV Evidence append-only and verifiable | Not applicable | |
| V Secrets never leave, errors say nothing | Passes | no finding in this context |
| VI Outbound access policy-gated | Not applicable | |
| VII One published language | Fails | GAP-09 (high): the monitor compares against tuples instead of the published strings |
| VIII Invariants are executable | Passes | PI-11 is proved by a strict expected failure; mutants follow the fix |

The baseline may fail principle VII here because it describes existing behaviour; the failure is
a gap with a task in [tasks.md](tasks.md).

## Project Structure

### Documentation (this feature)

```text
specs/012-client-sdk/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # RunMonitor and the published statuses
├── contracts/
│   └── invariants.md        # generated: this context's invariant and gap
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks + Convergence tasks
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Source Code (repository root)

```text
packages/sdk/src/projectdavid/utils/run_monitor.py   # HttpRunMonitor (GAP-09)
packages/common/src/projectdavid_common/schemas/enums.py   # StatusEnum, the published values
tests/invariants/test_sdk.py             # the proofs (new)
```

**Structure Decision**: production code is read, never edited; the context's test lives in the
shared suite under `tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
