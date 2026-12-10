# Implementation Plan: Identity and access

**Branch**: `002-identity-access` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/002-identity-access/spec.md`

## Summary

Specify the Identity and access bounded context as it exists on `dev` and make its rules
executable: 9 aggregate invariants on User, ApiKey and AccountErasure and the erasure process
invariant PI-02, proved by 13 test functions and guarded by 18 required mutants. Two invariants
are not kept today (GAP-05, GAP-10); they become remediation tasks for the legacy
`projectdavid-core` and `projectdavid-services` repositories. The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: FastAPI dependencies (`dependencies.py::get_api_key`), passlib/bcrypt
for key hashes, SQLAlchemy 2; Core's own `serializers.py` (`UserUpdate`) and
`projectdavid_common` (`users_schema.py`, `api_key_schemas.py`)

**Storage**: MySQL tables `users`, `api_keys`, `account_erasures` (`projectdavid_orm`); the suite
uses one SQLite database per test bound to Core's `SessionLocal`

**Testing**: pytest (`tests/invariants/test_iam.py`), strict xfail for gaps, the required kill
list (`python mutation/run_kill_list.py --context identity`)

**Target Platform**: the Core API container

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in a few seconds (bcrypt dominates); its 18 mutants in
well under a minute on 4 cores

**Constraints**: no edit under `apps/` or `packages/`; offline; key secrets are generated at run
time, never committed

**Scale/Scope**: 3 aggregates, 10 invariants (9 aggregate, 1 process), 2 gaps; upstream of
every other context

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Fails partly | GAP-10 (medium): foreign ids answer 403 in runs, threads, messages, assistants and files; authentication itself is enforced (INV-IAM-02) |
| II Erasure fenced and durable | Passes | PI-02, INV-IAM-04, INV-IAM-05 enforced; the other contexts' fences are PI-01, PI-03 and INV-LED-08 |
| III Aggregates own their invariants | Fails partly | GAP-05 (medium): profile updates acknowledged and dropped |
| IV Evidence append-only and verifiable | Not applicable | the receipt is state, not evidence |
| V Secrets never leave, errors say nothing | Passes | hash-only key storage (INV-IAM-01); protected keys never revealed (INV-IAM-03) |
| VI Outbound access policy-gated | Not applicable | no outbound access |
| VII One published language | Passes | no finding in this context |
| VIII Invariants are executable | Passes | 10 of 10 invariants proved, 18 of 18 mutants killed |

The baseline may fail principles I and III here because it describes existing behaviour; each
failure is a gap with a task in [tasks.md](tasks.md).

## Project Structure

### Documentation (this feature)

```text
specs/002-identity-access/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # User, ApiKey, AccountErasure, the quarantine flow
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
├── dependencies.py                      # get_api_key: admission (INV-IAM-02, PI-02)
├── serializers.py                       # UserUpdate (INV-IAM-07, GAP-05)
├── routers/users_router.py              # update_user, delete_user (erasure)
├── routers/api_key_router.py            # self-service keys
└── services/
    ├── api_key_service.py               # create_key, protected-key guards
    ├── erasure_state.py                 # subject_hash, require_mutable_user
    ├── account_erasure.py               # begin_erasure (quarantine), erase_user
    ├── user_service.py                  # update_user (GAP-05)
    └── runs_service.py                  # _assert_owner (403 today: GAP-10)
packages/services/src/projectdavid_services/services/file_service.py   # _assert_owner (GAP-10)
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py           # User, ApiKey, AccountErasure
tests/invariants/test_iam.py             # the proofs (new)
tests/invariants/mutation/kill_list.yaml # M-IAM-01 to M-IAM-16, M-PI02-01, M-PI02-02 (new)
```

**Structure Decision**: production code is read, never edited; the context's tests and mutants
live in the shared suite under `tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
