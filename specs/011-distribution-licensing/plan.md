# Implementation Plan: Distribution and licensing

**Branch**: `011-distribution-licensing` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/011-distribution-licensing/spec.md`

## Summary

Specify the Distribution and licensing bounded context as it exists on `dev` and make its rules
executable: 2 invariants on the License value object, proved by 4 test functions and guarded by
3 required mutants. Local trust can be extended today (GAP-08); the fix becomes a remediation
task for the legacy `projectdavid-platform` repository. The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; the platform CLI requires Python 3.9 or later

**Primary Dependencies**: `packages/platform/projectdavid_platform/license_validator.py`
(`validate_license`, `_get_public_key`, `enforce_license`); `cryptography` (Ed25519)

**Storage**: files only: the license file and the grace marker under `~/.pdavid/`

**Testing**: pytest (`tests/invariants/test_distribution.py`) with an isolated home directory and
keys generated at test time, strict xfail for GAP-08, the required kill list
(`python mutation/run_kill_list.py --context distribution`)

**Target Platform**: operator machines running the platform CLI

**Project Type**: CLI library

**Performance Goals**: the context's tests and its 3 mutants in seconds

**Constraints**: no edit under `apps/` or `packages/`; offline; no real license key

**Scale/Scope**: 1 value object, 2 invariants, 1 gap

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Not applicable | no tenant data |
| II Erasure fenced and durable | Not applicable | no tenant data |
| III Aggregates own their invariants | Passes | validity is decided in one validator |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Fails | GAP-08 (medium): the trust anchor can be replaced from the environment and the grace marker can be future-dated |
| VI Outbound access policy-gated | Not applicable | validation is offline |
| VII One published language | Passes | no finding in this context |
| VIII Invariants are executable | Passes | 2 of 2 invariants proved, 3 of 3 mutants killed |

The baseline may fail principle V here because it describes existing behaviour; the failure is a
gap with a task in [tasks.md](tasks.md).

## Project Structure

### Documentation (this feature)

```text
specs/011-distribution-licensing/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # License, grace marker, statuses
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
packages/platform/projectdavid_platform/license_validator.py   # validate_license, _get_public_key (GAP-08)
tests/invariants/test_distribution.py    # the proofs (new)
tests/invariants/mutation/kill_list.yaml # M-DST-01 to M-DST-03 (new)
```

**Structure Decision**: production code is read, never edited; the context's tests and mutants
live in the shared suite under `tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
