# Implementation Plan: Distribution and licensing

**Branch**: `011-distribution-licensing` | **Date**: 2026-12-10, updated 2026-12-30 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/011-distribution-licensing/spec.md`

## Summary

Specify the Distribution and licensing bounded context as it exists on `dev` and make its rules
executable: 2 invariants on the License value object and 3 on the runtime directory, proved by 15 test
functions and guarded by 21 required mutants. Local trust could be extended (GAP-08); it was closed on
2026-12-12 in this monorepo. INV-DST-03 and INV-DST-04 hold the runtime directory (GAP-217 and GAP-216,
closed on 2026-12-26), and INV-DST-05 its share on Linux (GAP-242, closed on 2026-12-28). The pass of 2026-12-26 described the rest of the platform CLI (FR-003 to FR-012, from
`dev` at e0e16e4) and appended its convergence tasks (Phase 5 of [tasks.md](tasks.md)). The shared
method is recorded in [001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; the platform CLI requires Python 3.9 or later

**Primary Dependencies**: `packages/platform/projectdavid_platform/license_validator.py`
(`validate_license`, `_get_public_key`, `_read_grace_start`, `enforce_license`); `cryptography`
(Ed25519); for the CLI, `start_orchestration.py` (typer), `runtime_reconcile.py`,
`runtime_storage.py`, `credential_handoff.py` and `billing_provisioning.py`, with Docker and Compose

**Storage**: files only: the license file and the grace marker under `~/.pdavid/`, and the runtime
directory's `.env`, compose files and credential files

**Testing**: pytest (`tests/invariants/test_distribution.py`) with an isolated home directory and
keys generated at test time, unit tests in the platform package
(`packages/platform/tests/test_license_validator.py`), the required kill list
(`python mutation/run_kill_list.py --context distribution`)

**Target Platform**: operator machines running the platform CLI

**Project Type**: CLI library

**Performance Goals**: the context's tests in seconds and its 21 mutants in under a minute

**Constraints**: offline; no real license key

**Scale/Scope**: 1 value object and the runtime directory, 5 invariants, 4 registered gaps (closed); of
its convergence tasks one is open (T019, the owner's decision)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v8.3.0 (2026-12-30).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Not applicable | the CLI holds no tenant data (the published ports of the stacks it runs are 001's T205 and T206) |
| II Erasure fenced and durable | Not applicable | no tenant data |
| III Aggregates own their invariants | Passes | validity is decided in one validator |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Passes | GAP-08 (medium) closed 2026-12-12: the trust anchor is a constant of the release and a marker that cannot be read or is dated ahead gives no grace; `.env` is written for its owner alone and no secret is printed (INV-DST-03, GAP-217 closed 2026-12-26) |
| VI Outbound access policy-gated | Not applicable | validation is offline |
| VII One published language | Passes | no finding in this context |
| VIII Invariants are executable | Passes | 5 of 5 invariants proved, 21 required mutants |
| IX to XII | Not applicable | the CLI runs no tenant's code, no agent and no request; what its compose files bound of a host is 001's and 013's |

The baseline failed principle V here because it described existing behaviour; the failure was
GAP-08, closed with the task in [tasks.md](tasks.md). The development workflow's rule for controls
in deployment configuration applies to the compose files this context ships (001: T205 to T208).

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
packages/platform/projectdavid_platform/license_validator.py   # validate_license, _get_public_key, _read_grace_start (GAP-08)
packages/platform/projectdavid_platform/start_orchestration.py # the pdavid CLI
packages/platform/projectdavid_platform/{runtime_reconcile,runtime_storage,credential_handoff,billing_provisioning}.py
packages/platform/{,projectdavid_platform/}docker-compose*.yml  # the stacks it runs (the copy is held equal by a test)
packages/platform/standalone/pdavid_entry.py                    # the frozen executable without a license check
packages/platform/tests/test_license_validator.py   # unit tests of the pinned key and the grace marker
tests/invariants/test_distribution.py    # the proofs
tests/invariants/mutation/kill_list.yaml # M-DST-01 to M-DST-13
```

**Structure Decision**: production code is edited only to close a gap (GAP-08, in
`license_validator.py`); the context's tests and mutants live in the shared suite under
`tests/invariants/`, with unit tests in the platform package.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
