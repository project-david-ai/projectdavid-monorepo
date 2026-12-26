# Implementation Plan: Knowledge (files, vector stores, ingestion)

**Branch**: `008-knowledge` | **Date**: 2026-12-10 | **Updated**: 2026-12-26 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/008-knowledge/spec.md`

## Summary

Specify the Knowledge bounded context as it exists on `dev` and make its rules executable: 5
aggregate invariants on File and VectorStore and the process invariants PI-08 (fenced
ingestion) and PI-10 (signed download links), proved by 14 test functions (the file holds a
15th, which proves INV-ARC-03 for the file service's messages, GAP-16 of 001) and guarded by 29
required mutants. Two rules were only partly kept; their 3 gaps (GAP-06, GAP-07, GAP-14) are
closed by convergence tasks in Core and the services package, so all 7 invariants are enforced.
The shared method is recorded in [001 research](../001-platform-baseline/research.md).

On 2026-12-26 the context was reverse-engineered again from `dev` at e0e16e4: a shadow inventory
of vector content, metered vector storage, the billing of `file_search`, the text search path and
the file storage backends had been built without a change here. They are described by FR-008 to
FR-019. Ten shortfalls (GAP-180 to GAP-189, not yet catalogued) and the missing proofs are the
tasks of Phase 6 in [tasks.md](tasks.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12; the services
package requires Python 3.10 or later

**Primary Dependencies**: Core's `files_router.py` and `vectors_router.py`, the ingestion modules
under `services/ingestion/`, `clients/vector_storage_bridge.py`,
`clients/platform_tool_billing_bridge.py`, `services/tool_invocation_service.py`,
`orchestration/mixins/file_search_mixin.py`, the services package's `FileService` and `storage`
package; `hmac` for link signatures; schemas `files_schema.py` and `vectors_schema.py`

**Storage**: MySQL (tables `files`, `file_storage`, `vector_stores`, `vector_store_files`,
`ingestion_activities`, `tool_invocation_attempts`, the `pd_*` inventory and storage billing
tables); the configured file backend (local by default, S3 or Samba,
[018](../018-durable-object-storage/spec.md)); Qdrant for vectors. The suite uses one SQLite
database per test bound to Core's `SessionLocal` and in-process stand-ins for Samba and Qdrant.
The inventory accounting uses SQL that only MySQL runs

**Testing**: pytest: the proofs in `tests/invariants/test_knowledge.py`, unit tests of the fixes
in the services package (`tests/test_file_read_paths.py`) and in Core
(`tests/unit/test_files_router_deleted_and_lifetime.py`, the `test_native_ingestion_*.py`
files, `test_vector_data_plane.py`, `test_platform_tool_billing.py`), and the required kill list
(`python mutation/run_kill_list.py --context knowledge`). The inventory and storage billing have
no test in CI: their proofs are the operator scripts in `tools/vector_billing/`, which start MySQL
in a local Docker

**Target Platform**: the Core API container (with its purge daemons and the storage billing
daemon), the ingestion worker and the query encoder (private port 9011)

**Project Type**: web service plus a library (the services package)

**Performance Goals**: the context's tests in a few seconds; its 29 mutants in about a minute
on 4 cores

**Constraints**: the baseline made no edit under `apps/` or `packages/`; the convergence tasks
change `apps/core` and `packages/services` on the maintainer's request to close every gap
(2026-12-12); offline; signing secrets generated at test time. Platform-tool billing
(`PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED`), the shadow inventory (`VECTOR_INVENTORY_SHADOW`) and
storage billing (`VECTOR_STORAGE_BILLING_TRANSPORT`) are off by default

**Scale/Scope**: 2 aggregates (File, VectorStore with VectorStoreFile), 1 value object (signed
link), 7 invariants (5 aggregate, 2 process), 3 closed gaps and 10 proposed ones. Ingestion is one
process that takes one document at a time for all owners; the query encoder runs one encoding at a
time

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v8.0.0 (2026-12-26).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | **Fails** | a foreign file id answers like a missing one on every read path (GAP-10 of [002](../002-identity-access/spec.md) and GAP-06, closed 2026-12-12). But an administrator may read, search, change and delete any owner's vector store (GAP-185), and a chosen store or raw-record id says that another tenant uses it (GAP-188) |
| II Erasure fenced and durable | **Fails** | store use and ingestion take the erasure fence, and erasure waits for ingestion to drain; but a failed source read, a user's own action during it or a dead worker leaves evidence that blocks erasure for good (GAP-180), and the purge daemon can drop a file's row and keep its bytes (GAP-182) |
| III Aggregates own their invariants | Passes | admission, visibility and publication are decided inside the store's ingestion services; a tool attempt's terminal state is final |
| IV Evidence append-only and verifiable | Passes, not proved in CI | inventory events and tool invocation attempts are written once and replayed; no test in CI replays the inventory |
| V Secrets never leave, errors say nothing | **Fails** | GAP-07, GAP-14, GAP-16 and GAP-18 closed 2026-12-12; a download link's signature is written to the traces (GAP-184) |
| VI Outbound access policy-gated | Not applicable | storage, vector database, encoder and billing bridges are operator-configured; no tenant or model chooses a destination |
| VII One published language | Passes | GAP-14 closed: the services signer signs the payload Core verifies |
| VIII Invariants are executable | **Fails** for FR-008 to FR-019 | the 7 catalogued invariants are proved and 29 of 29 mutants killed; the new requirements have no invariant yet |
| IX to XI (sandbox, agent execution, authority) | Passes | `file_search` searches only stores of the Run's owner that the Assistant names; a model supplies the query and its options (`top_k`, filters), never a store |

No principle names two rules that this context needs: that money held for work is always settled
or released (GAP-181), and that a download does not run a tenant's content on the platform's
origin (GAP-183). See the 2026-12-26 report.

## Project Structure

### Documentation (this feature)

```text
specs/008-knowledge/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # File, signed links, VectorStore, ingestion, billing records
├── contracts/
│   └── invariants.md        # generated: this context's invariants, gaps and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks + Convergence tasks
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/). The design notes of the storage pilot are in
`tools/vector_billing/`.

### Source Code (repository root)

```text
apps/core/src/api/entities_api/
├── routers/files_router.py              # upload, metadata, base64, soft and hard delete,
│                                        # generate_signed_url, _verify_sig, download
├── routers/vectors_router.py            # stores, attachments, raw vectors, search
├── routers/tool_invocations_router.py   # an administrator reads one tool attempt
├── routers/samba_router.py              # not mounted, calls FileService without user_id: cannot run
├── clients/vector_storage_bridge.py     # Core's side of storage billing
├── clients/platform_tool_billing_bridge.py
├── orchestration/mixins/file_search_mixin.py   # the tool, its admission and settlement
├── services/tool_invocation_service.py
├── observability/tracing.py             # instruments every route (GAP-184)
├── daemons/purge_soft_deleted_files.py, purge_soft_deleted_vector_stores.py,
│   purge_expired_files.py, reconcile_vector_storage_billing.py, reconcile_vector_inventory.py
├── utilities/samba_client.py            # storage only: its signer was deleted (GAP-14)
└── services/ingestion/
    ├── lifecycle.py                     # admit, claim, publish, retry with backoff (PI-08)
    ├── worker.py, execution.py, activity.py     # the runner and its drain evidence
    ├── processor.py, embeddings.py, vector_writer.py
    ├── query_runtime.py, query_client.py, text_search.py, native_api.py
    ├── visibility.py                    # query_visible_store (INV-KNW-04)
    ├── association_reconciliation.py    # lock_active_store (INV-KNW-03)
    ├── source_reconciliation.py, source_deletion.py, store_deletion.py   # INV-KNW-02
    ├── inventory.py, inventory_reconciliation.py, physical_reconciliation.py,
    └── erasure_inventory.py, storage_entitlement.py
apps/core/tests/unit/test_files_router_deleted_and_lifetime.py   # the router's guards
packages/services/src/projectdavid_services/
├── services/file_service.py             # _owned_by, _live_file, upload_file, get_file_as_signed_url
├── storage/                             # the backends (018)
└── utilities/samba_client.py            # storage only: its signer was deleted (GAP-14), like Core's
packages/services/tests/test_file_read_paths.py   # read paths, fixed messages, signer
packages/orm/src/projectdavid_orm/projectdavid_orm/   # models.py, vector_inventory.py, ingestion_activity.py
tests/invariants/test_knowledge.py       # the proofs
tests/invariants/mutation/kill_list.yaml # M-KNW-01 to 15, M-PI08-01 to 03, M-PI10-01 to 11 (and
                                         # M-ARC03-03 to 07 for the file service's messages)
tools/vector_billing/                    # operator proofs of the inventory and storage billing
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
