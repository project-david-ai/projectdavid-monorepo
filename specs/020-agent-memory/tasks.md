# Tasks: Memory across sessions

**Input**: [spec.md](spec.md), [plan.md](plan.md), [data-model.md](data-model.md)

## Phase 1: Core

- [X] T001 [US1] The rules service: declaration, partitions, notes, the block and the two tools (`services/agent_memory.py`) (INV-MEM-02, INV-MEM-03, INV-MEM-05)
- [X] T002 [US1] The table and its migration `e5b9d3a7c1f2`
- [X] T003 [US1] The engine loads it, the context carries it, the dispatcher routes the tools (INV-MEM-01, INV-MEM-02, INV-MEM-03)
- [X] T004 [US3] The owner's routes; account erasure deletes the notes (INV-MEM-04)
- [X] T005 [US4] The Assistant's routes refuse a bad declaration (INV-MEM-03)

## Phase 2: clients and proofs

- [X] T006 [US1] SDK: `client.memories`, `create_thread(end_user=...)`, `MemoryStatusEvent`
- [X] T007 Invariants, tests and required mutants; the catalogue and contracts
- [X] T008 The service opens no database session when it is imported: the migration builds the table from it, and an image must name the migration that it expects without a database ([001](../001-platform-baseline/tasks.md) T217, GAP-249, INV-ARC-11) [done 2026-12-30, public pull request 171]
- [X] T009 The checklist that the other contexts have ([checklists/requirements.md](checklists/requirements.md)), the two tools in the authority's documents ([015](../015-execution-authority/spec.md), FR-025), and the constitution check against v8.3.0 [done 2026-12-30]
