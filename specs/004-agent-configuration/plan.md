# Implementation Plan: Agent configuration

**Branch**: `004-agent-configuration` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/004-agent-configuration/spec.md`

## Summary

Specify the Agent configuration bounded context as it exists on `dev` and make its rules
executable: 4 aggregate invariants on Assistant, proved by 8 test functions and guarded by 5
required mutants (M-IAM-34 to M-IAM-39 of the identity context guard the
non-disclosure of assistants). The code keeps every rule today, so the context has no remediation tasks; its
plan is to keep it that way as the code changes. The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: FastAPI router `assistants_router.py`, SQLAlchemy 2 service
`assistants_service.py`, `mcp_tool_config.py`; Pydantic 2 schemas from `projectdavid_common`
(`assistants_schema.py`)

**Storage**: MySQL tables `assistants`, `user_assistants` (shares), `assistant_mcp_tools`
(`projectdavid_orm`); the suite uses one SQLite database per test bound to Core's `SessionLocal`

**Testing**: pytest (`tests/invariants/test_assistants.py`), the required kill list
(`python mutation/run_kill_list.py --context agent`)

**Target Platform**: the Core API container

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in a few seconds; its 5 mutants in well under a
minute on 4 cores

**Constraints**: no edit under `apps/` or `packages/`; offline

**Scale/Scope**: 1 aggregate, 4 invariants, no open gap

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-AGT-01 to INV-AGT-03 enforced; a stranger's id answers like a missing one and a user the assistant is shared with is told 403 on a change (GAP-10, owned by [002](../002-identity-access/spec.md), closed 2026-12-12) |
| II Erasure fenced and durable | Passes | assistant mutations take the erasure fence (`require_mutable_user`) |
| III Aggregates own their invariants | Passes | id uniqueness, the reserved namespace and managed tools are decided inside the aggregate's service |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Passes | no finding in this context |
| VI Outbound access policy-gated | Not applicable | MCP connections belong to [009](../009-tool-integration/spec.md) |
| VII One published language | Passes | no finding in this context |
| VIII Invariants are executable | Passes | 4 of 4 invariants proved, 5 of 5 mutants killed |

## Project Structure

### Documentation (this feature)

```text
specs/004-agent-configuration/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # Assistant, shares, playground, MCP-managed tools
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
├── routers/assistants_router.py       # CRUD, sharing, playground bootstrap
└── services/
    ├── assistants_service.py          # _assert_owner, playground_assistant_id, create_assistant
    └── mcp_tool_config.py             # merge_user_tools_preserving_managed
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py   # Assistant, AssistantMcpTool
tests/invariants/test_assistants.py    # the proofs (new)
tests/invariants/mutation/kill_list.yaml   # M-AGT-01 to M-AGT-05 (new)
```

**Structure Decision**: production code is read, never edited; the context's tests and mutants
live in the shared suite under `tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
