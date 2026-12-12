# Implementation Plan: Knowledge (files, vector stores, ingestion)

**Branch**: `008-knowledge` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/008-knowledge/spec.md`

## Summary

Specify the Knowledge bounded context as it exists on `dev` and make its rules executable: 5
aggregate invariants on File and VectorStore and the process invariants PI-08 (fenced
ingestion) and PI-10 (signed download links), proved by 14 test functions (the file holds a
15th, which proves INV-ARC-03 for the file service's messages, GAP-16 of 001) and guarded by 29
required mutants. Two rules were only partly kept; their 3 gaps (GAP-06, GAP-07, GAP-14) are
closed by convergence tasks in Core and the services package, so all 7 invariants are enforced.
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

**Testing**: pytest: the proofs in `tests/invariants/test_knowledge.py`, unit tests of the fixes
in the services package (`tests/test_file_read_paths.py`) and in Core
(`tests/unit/test_files_router_deleted_and_lifetime.py`), and the required kill list
(`python mutation/run_kill_list.py --context knowledge`); no gap of this context is open, so it
has no strict xfail

**Target Platform**: the Core API container and its ingestion workers

**Project Type**: web service plus a library (the services package)

**Performance Goals**: the context's tests in a few seconds; its 29 mutants in about a minute
on 4 cores

**Constraints**: the baseline made no edit under `apps/` or `packages/`; the convergence tasks
change `apps/core` and `packages/services` on the maintainer's request to close every gap
(2026-12-12); offline; signing secrets generated at test time

**Scale/Scope**: 2 aggregates (File, VectorStore with VectorStoreFile), 1 value object (signed
link), 7 invariants (5 aggregate, 2 process), 3 gaps (all closed)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | a foreign file id answers like a missing one on every read path, in the signing route and in the services signer (GAP-10, owned by [002](../002-identity-access/spec.md), closed 2026-12-12). Closed: GAP-06 (high, 2026-12-12) every read path of a soft-deleted file, including a link minted before the deletion, answers 404 |
| II Erasure fenced and durable | Passes | store use and ingestion take the erasure fence; erasure waits for ingestion to drain |
| III Aggregates own their invariants | Passes | admission, visibility and publication are decided inside the store's ingestion services |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Passes | GAP-07 (link lifetime bounded to a day), GAP-14 (no fallback signing secret) and GAP-16 (fixed storage-error messages in the services file service) closed 2026-12-12; the same pattern in Core's other routers (GAP-18 in [001](../001-platform-baseline/spec.md)) closed 2026-12-12 |
| VI Outbound access policy-gated | Not applicable | storage and vector database are internal infrastructure |
| VII One published language | Passes | GAP-14 closed: the services signer signs the payload Core verifies |
| VIII Invariants are executable | Passes | 7 of 7 invariants proved, 29 of 29 mutants killed (M-KNW-08 to M-KNW-14 guard GAP-06, M-KNW-15 guards the owner check of the services soft delete, M-PI10-05 to M-PI10-11 guard GAP-07 and GAP-14) |

The baseline failed principles I, V and VII here because it describes existing behaviour; the
gaps are closed (tasks T008 to T010, and GAP-10 of 002), so all three pass.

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
│                                        # _verify_sig, download, MAX_SIGNED_URL_LIFETIME_SECONDS
├── routers/vectors_router.py
├── routers/samba_router.py              # not mounted, calls FileService without user_id: cannot run
├── utilities/samba_client.py            # storage only: its signer was deleted (GAP-14)
└── services/ingestion/
    ├── lifecycle.py                     # admit, claim, publish, retry with backoff (PI-08)
    ├── visibility.py                    # query_visible_store (INV-KNW-04)
    ├── association_reconciliation.py    # lock_active_store (INV-KNW-03)
    └── source_deletion.py               # soft_delete_source (INV-KNW-02)
apps/core/tests/unit/test_files_router_deleted_and_lifetime.py   # the router's guards (new)
packages/services/src/projectdavid_services/
├── services/file_service.py             # _assert_owner, _live_file, get_file_as_signed_url
└── utilities/samba_client.py            # storage only: its signer was deleted (GAP-14), like Core's
packages/services/tests/test_file_read_paths.py   # read paths, fixed messages, signer (new)
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py   # File, VectorStore, VectorStoreFile
tests/invariants/test_knowledge.py       # the proofs
tests/invariants/mutation/kill_list.yaml # M-KNW-01 to 15, M-PI08-01 to 03, M-PI10-01 to 11 (and
                                         # M-ARC03-03 to 07 for the file service's messages)
```

**Structure Decision**: the suite reads production code and never edits it; the context's tests
and mutants live in the shared suite under `tests/invariants/`. The fixes are made by convergence
tasks in the production code itself, with unit tests next to the code they guard.

## Complexity Tracking

One deliberate duplication besides the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking): Core's `_build_signed_url` and
the services `FileService.get_file_as_signed_url` each hold the signer, because Core must not
import a new symbol from a package that releases separately (Core pins the services package by a
floor). `test_every_link_signer_fails_closed_and_speaks_cores_format` keeps the two formats in
step. One signer in the services package, imported by Core after a release raised the floor,
would remove the copy.
