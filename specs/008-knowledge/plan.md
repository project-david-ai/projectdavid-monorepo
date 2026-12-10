# Implementation Plan: Knowledge (files, vector stores, ingestion)

**Branch**: `008-knowledge` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/008-knowledge/spec.md`

## Summary

Specify the Knowledge bounded context as it exists on `dev` and make its rules executable: 5
aggregate invariants on File and VectorStore and the process invariants PI-08 (fenced
ingestion) and PI-10 (signed download links), proved by 12 test functions and guarded by 14
required mutants. Two rules are only partly kept; their 3 gaps (GAP-06, GAP-07, GAP-14) become
remediation tasks for the legacy `projectdavid-core` and `projectdavid-services` repositories.
The shared method is recorded in [001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12; the services
package requires Python 3.10 or later

**Primary Dependencies**: Core's `files_router.py` and `vectors_router.py`, the ingestion modules
under `services/ingestion/` (`lifecycle.py`, `visibility.py`, `association_reconciliation.py`,
`source_deletion.py`), the services package's `FileService` and `SambaClient`; `hmac` for link
signatures; schemas `files_schema.py` and `vectors_schema.py`

**Storage**: MySQL tables `files`, `file_storage`, `vector_stores`, `vector_store_files`; Samba
for file bytes; Qdrant for vectors. The suite uses one SQLite database per test bound to Core's
`SessionLocal` and in-process stand-ins for Samba and Qdrant

**Testing**: pytest (`tests/invariants/test_knowledge.py`), strict xfail for the 3 gaps, the
required kill list (`python mutation/run_kill_list.py --context knowledge`)

**Target Platform**: the Core API container and its ingestion workers

**Project Type**: web service plus a library (the services package)

**Performance Goals**: the context's tests in a few seconds; its 14 mutants in well under a
minute on 4 cores

**Constraints**: no edit under `apps/` or `packages/`; offline; signing secrets generated at test
time

**Scale/Scope**: 2 aggregates (File, VectorStore with VectorStoreFile), 1 value object (signed
link), 7 invariants (5 aggregate, 2 process), 3 gaps

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Fails | GAP-06 (high): soft-deleted files stay readable; foreign file ids answer 403 (GAP-10, owned by [002](../002-identity-access/spec.md)) |
| II Erasure fenced and durable | Passes | store use and ingestion take the erasure fence; erasure waits for ingestion to drain |
| III Aggregates own their invariants | Passes | admission, visibility and publication are decided inside the store's ingestion services |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Fails partly | GAP-07 (unbounded link lifetime), GAP-14 (fallback signing secret), both medium; storage errors in the services package are GAP-16 in [001](../001-platform-baseline/spec.md) |
| VI Outbound access policy-gated | Not applicable | storage and vector database are internal infrastructure |
| VII One published language | Fails partly | GAP-14: the services package signs a payload Core rejects |
| VIII Invariants are executable | Passes | 7 of 7 invariants proved, 14 of 14 mutants killed |

The baseline may fail principles I, V and VII here because it describes existing behaviour;
each failure is a gap with a task in [tasks.md](tasks.md).

## Project Structure

### Documentation (this feature)

```text
specs/008-knowledge/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # File, signed links, VectorStore, ingestion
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
├── routers/files_router.py              # metadata, base64, soft delete, generate_signed_url,
│                                        # _verify_sig, download (GAP-06, GAP-07)
├── routers/vectors_router.py
└── services/ingestion/
    ├── lifecycle.py                     # admit, claim, publish, retry with backoff (PI-08)
    ├── visibility.py                    # query_visible_store (INV-KNW-04)
    ├── association_reconciliation.py    # lock_active_store (INV-KNW-03)
    └── source_deletion.py               # soft_delete_source (INV-KNW-02)
packages/services/src/projectdavid_services/
├── services/file_service.py             # _assert_owner, get_file_as_signed_url (GAP-14)
└── utilities/samba_client.py            # get_file_as_signed_url (GAP-14)
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py   # File, VectorStore, VectorStoreFile
tests/invariants/test_knowledge.py       # the proofs (new)
tests/invariants/mutation/kill_list.yaml # M-KNW-01 to M-KNW-07, M-PI08-01 to 03, M-PI10-01 to 04 (new)
```

**Structure Decision**: production code is read, never edited; the context's tests and mutants
live in the shared suite under `tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
