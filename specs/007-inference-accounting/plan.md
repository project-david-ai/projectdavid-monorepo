# Implementation Plan: Inference accounting and credentials

**Branch**: `007-inference-accounting` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/007-inference-accounting/spec.md`

## Summary

Specify the Inference accounting and credentials bounded context as it exists on `dev` and make
its rules executable: 7 aggregate invariants on InferenceUsageAttempt, ProviderKey and
Credential and the process invariants PI-03 (dispatch once), PI-04 (honest recovery) and PI-09
(secret release), proved by 14 test functions and guarded by 16 required mutants. The code keeps
every rule today, so the context has no remediation tasks. The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: SQLAlchemy 2 services `inference_usage_service.py`,
`inference_usage_query_service.py`, `provider_key_service.py`, `credential_service.py`;
`cryptography` (Fernet) and `hmac`; routers `usage_router.py` and `provider_keys_router.py`;
schemas `usage_schema.py` and `provider_keys_schemas.py` from `projectdavid_common`

**Storage**: MySQL tables `inference_usage_attempts` (with check constraints for the usage
arithmetic, transport status and authority), `provider_keys`, `credentials`; the suite uses one
SQLite database per test bound to Core's `SessionLocal`

**Testing**: pytest (`tests/invariants/test_inference_accounting.py`,
`tests/invariants/test_credentials.py`), the required kill list
(`python mutation/run_kill_list.py --context accounting`)

**Target Platform**: the Core API container and the run worker that dispatches inference

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in a few seconds; its 16 mutants in well under a
minute on 4 cores

**Constraints**: no edit under `apps/` or `packages/`; offline; encryption and fingerprint keys
generated at test time (gitleaks runs on every commit)

**Scale/Scope**: 3 aggregates, 10 invariants (7 aggregate, 3 process), no open gap

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-INF-02, INV-INF-03, INV-INF-05, INV-INF-06 enforced; foreign provider keys are not found |
| II Erasure fenced and durable | Passes | PI-03 enforced: accounting admission takes the quarantine fence |
| III Aggregates own their invariants | Passes | usage arithmetic held in the service and the database (INV-INF-01) |
| IV Evidence append-only and verifiable | Passes | attempt identity is immutable; observations are written once (INV-INF-02, PI-03, PI-04) |
| V Secrets never leave, errors say nothing | Passes | INV-INF-04, INV-INF-06, INV-INF-07, PI-09 enforced; keyed operations fail closed |
| VI Outbound access policy-gated | Not applicable | provider calls are made by the run worker, outside this context |
| VII One published language | Passes | no finding in this context |
| VIII Invariants are executable | Passes | 10 of 10 invariants proved, 16 of 16 mutants killed |

## Project Structure

### Documentation (this feature)

```text
specs/007-inference-accounting/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # attempts, provider keys, credentials, their lifecycles
├── contracts/
│   └── invariants.md        # generated: this context's invariants and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Source Code (repository root)

```text
apps/core/src/api/entities_api/
├── services/inference_usage_service.py        # reserve_attempt, _validate_lineage, claim_attempt,
│                                              # finalize_attempt, recover_abandoned_attempt
├── services/inference_usage_query_service.py  # run usage summaries
├── services/provider_key_service.py           # _fingerprint, resolve_for_inference, revoke
├── services/credential_service.py             # Fernet encryption, owner and kind checks
├── routers/usage_router.py
└── routers/provider_keys_router.py
packages/orm/src/projectdavid_orm/projectdavid_orm/inference_usage.py   # InferenceUsageAttempt
packages/orm/src/projectdavid_orm/projectdavid_orm/provider_keys.py     # ProviderKey
packages/common/src/projectdavid_common/schemas/provider_keys_schemas.py  # write-only secret
tests/invariants/test_inference_accounting.py  # the proofs (new)
tests/invariants/test_credentials.py           # the proofs (new)
tests/invariants/mutation/kill_list.yaml       # M-INF-01 to M-INF-12, M-PI03-01, M-PI03-02, M-PI04-01, M-PI09-01 (new)
```

**Structure Decision**: production code is read, never edited; the context's tests and mutants
live in the shared suite under `tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
