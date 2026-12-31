# Implementation Plan: Agent configuration

**Branch**: `004-agent-configuration` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/004-agent-configuration/spec.md`

## Summary

Specify the Agent configuration bounded context as it exists on `dev` and make its rules
executable: 7 aggregate invariants on Assistant, proved by 19 test functions and guarded by 17
required mutants (M-IAM-34 to M-IAM-39 of the identity context guard the
non-disclosure of assistants). The baseline registered no gap
for this context; one was registered and closed afterwards (GAP-26, 2026-12-14: the
Playground assistant was created with the 2048-token default of the ORM column, task T008), and
the Playground assistants stored with 2048 before it keep that value (T009, decided
2026-12-27). The plan is to keep the rules held as the code changes. The shared method is
recorded in [001 research](../001-platform-baseline/research.md).

On 2026-12-26 a brownfield pass read the code again (`dev` at e0e16e4) and described what the
artifacts had left out: public model ids for managed models, reasoning effort, the summaries
route, permanent deletion, the configuration cache and how a Run takes the instructions. It
found three shortfalls, proposed as GAP-151 (INV-AGT-01), GAP-152 (INV-AGT-06) and GAP-156
(INV-AGT-07); the work is Phase 3 of [tasks.md](tasks.md). All three were closed the same day,
which makes 7 invariants.

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: FastAPI router `assistants_router.py`, SQLAlchemy 2 service
`assistants_service.py`, `mcp_tool_config.py`; Pydantic 2 schemas from `projectdavid_common`
(`assistants_schema.py`)

**Storage**: MySQL tables `assistants`, `user_assistants` (shares), `assistant_mcp_tools`
(`projectdavid_orm`); the suite uses one SQLite database per test bound to Core's `SessionLocal`

**Testing**: pytest (`tests/invariants/test_assistants.py`, `test_erasure_content.py` for what an erasure
leaves of a shared assistant, and `test_mysql_meetings.py` for two creations that meet), the required
kill list (`python mutation/run_kill_list.py --context agent`, and with `--mysql` for M-AGT03-01 and
M-AGT03-02)

**Target Platform**: the Core API container

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in a few seconds; its 17 mutants in about a minute on 4
cores (two need a MySQL server)

**Constraints**: no edit under `apps/` or `packages/` for the baseline itself (T008 edited
`apps/core` with the maintainer's approval); offline

**Scale/Scope**: 1 aggregate, 7 invariants, 4 gaps (all closed)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v8.3.0, from dev at 4607329 (2026-12-30).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-AGT-02 and INV-AGT-03 hold; a stranger's id answers like a missing one and a user the assistant is shared with is told 403 on a change (GAP-10, owned by [002](../002-identity-access/spec.md), closed 2026-12-12); an assistant without an owner is managed by nobody (GAP-151, closed) |
| II Erasure fenced and durable | Passes | every assistant write takes the fence (GAP-157, in 002, closed 2026-12-26) |
| III Aggregates own their invariants | Passes | id uniqueness (also between requests that arrive together), the reserved namespace, managed tools, the token cap, a readable state after a change and fields that are stored or refused hold (INV-AGT-03 to INV-AGT-07; GAP-26, GAP-152 and GAP-156 closed) |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Passes | no webhook secret is accepted any more (GAP-156); no finding |
| VI Outbound access policy-gated | Not applicable | MCP connections belong to [009](../009-tool-integration/spec.md) |
| VII One published language | Passes | managed models are published by their public ids; fields that nothing keeps are refused (INV-AGT-07, GAP-156 closed) |
| VIII Invariants are executable | Passes | 7 of 7 catalogued invariants proved, 17 required mutants |
| IX to XI | Not applicable | the declaration of tools that 015 decides on is stored here and judged there |
| XII What a caller sizes is bounded | Passes | an Assistant names at most the vector stores that one search may take (INV-KNW-11, in [008](../008-knowledge/spec.md)); its texts have the lengths of their columns, and the database refuses a longer one |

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
└── tasks.md                 # done baseline tasks + Convergence tasks
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Source Code (repository root)

```text
apps/core/src/api/entities_api/
├── routers/assistants_router.py       # CRUD, summaries, sharing, playground bootstrap
├── cache/assistant_cache.py           # the configuration that workers read, in Redis
├── clients/bedrock_models.py          # public and internal model ids, reasoning effort
└── services/
    ├── assistant_access.py            # assert_assistant_access: who may use an Assistant
    ├── assistants_service.py          # _assert_owner, playground_assistant_id, create_assistant,
    │                                  # bootstrap_playground_assistant, summary_query
    └── mcp_tool_config.py             # merge_user_tools_preserving_managed
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py   # Assistant, AssistantMcpTool
tests/invariants/test_assistants.py    # the proofs (new)
tests/invariants/mutation/kill_list.yaml   # M-AGT-01 to M-AGT-07 (new)
```

**Structure Decision**: production code is read, never edited; the context's tests and mutants
live in the shared suite under `tests/invariants/`.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
