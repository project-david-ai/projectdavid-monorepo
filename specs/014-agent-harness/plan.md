# Implementation Plan: Agent harness (Agent Mode execution)

**Branch**: `014-agent-harness` | **Date**: 2026-12-15 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/014-agent-harness/spec.md`

## Summary

Give the Runs of an Assistant that has Agent Mode on a harness: one worker at a time, a record of
every step, a checkpoint at every turn boundary, a stop that works from any process, and an explicit
end, without adding a lifecycle, a table, a service or a dependency. The harness is a package of Core
(`apps/core/src/api/entities_api/harness/`) that hooks the one loop that exists
(`OrchestratorCore.process_conversation`) and the two services that write a Run's and an Action's
status (`RunService`, `ActionService`), and writes to the execution ledger that exists. The attempt
(ledger epoch) of a Run is its lease, its number is the generation, and every write of the engine
carries it and is refused once a newer one exists. Nothing is replayed: what a lost worker left open
is closed as an unknown outcome. Ordinary chat gets no session, attempt, actor, ledger event or turn number. Make the rules executable: 11
invariants (10 on the three aggregates, 1 process), proved by 86 test functions (194 cases) and
guarded by 120 required mutants, with every registered gap of the context closed (GAP-27 to GAP-30,
GAP-65, GAP-71, GAP-73, GAP-74, GAP-121, GAP-208 and GAP-209). The investigation that preceded the design, with the classification of
the twelve capabilities the request asked about, the decisions and what is left to the maintainer,
is [research.md](research.md). The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

## Technical Context

**Language/Version**: Python 3.11, FastAPI and SQLAlchemy 2 (as Core)

**Primary Dependencies**: none new. The harness imports the database session factory, the ORM
models, `ExecutionLedgerService`, the request-activity helper, the logger and `safe_errors`
(INV-HRN-07 pins the list)

**Storage**: the existing tables only: `runs` (`agent_mode`, `current_turn`, `status`, `last_error`),
`actions` (`turn_index`, `status`, `result`), `messages` (read by checkpoints), and the ledger
(`run_execution_epochs`, `execution_actors`, `execution_events`). No migration, no ORM release

**Testing**: pytest `tests/invariants/test_agent_harness.py` (offline; the real engine over a
scripted provider and scripted tools, the real Run, Action and ledger services over the suite's
database), the required kill list (`python mutation/run_kill_list.py --context harness`), and the
existing Core unit tests that exercise `process_conversation`

**Target Platform**: the Core API container (the loop runs inside the API process); the recovery
program runs with the same image

**Project Type**: module inside a web application (no new service)

**Performance Goals**: ordinary chat pays one indexed read of the Run row for each Action that it creates
or ends and nothing else (measured on the suite's database, before and after: creating an Action runs 3 SQL
statements instead of 2 and ending it 4 instead of 3, and the 7 and 5 statements of a Run's two status
changes are the same; the engine reads one value that it already holds);
an Agent Mode turn adds a handful of single-row writes in transactions it already opens (one event
per turn, per Action start, per Action end, per checkpoint) and one heartbeat write every 15 seconds

**Constraints**: reuse the Run and Action lifecycle; no new infrastructure; preserve tenant
isolation and the tool opt-in; no content in the record; no change to the SDK, the status
vocabulary or any route but one added; no edit to `packages/` and no ORM or common release

**Scale/Scope**: 3 aggregates, 14 event types, 9 reason codes of its own and 9 of the coding
agent's, 4 fixed texts, 1 route, 1 recovery program, 11 invariants, 11 gaps (all closed), 120 mutants

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.3.0, which this work amends (see the Sync Impact Report in that file); rechecked against
v2.0.0 (2026-12-19), which adds one sentence to principle X for the coding session of spec 016.
Rechecked on 2026-12-26 against v8.0.0, after reading the code of `dev` at e0e16e4: principle X was
amended by 6.2.0, 6.3.0, 7.0.0, 7.1.0 and 8.0.0; the shortfalls found in the harness are tasks of
[tasks.md](tasks.md), Phase 11, closed since. Rechecked on 2026-12-30 against v8.3.0 at `dev` 4607329:
principle X says since 8.1.0 that one request executes a Run at a time outside Agent Mode too, which is
INV-RUN-13 of [005](../005-run-execution/spec.md).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | the progress route is owner-scoped and answers a foreign Run like a missing one (INV-HRN-07); a takeover and a recovery act on the Run's own owner's rows; the ledger's erasure fence admits the attempt (INV-HRN-08) |
| II Erasure fenced and durable | Passes | an attempt is admitted through the ledger, so an account under erasure gets no session and its Run fails in fixed words (INV-HRN-08); quarantine deletes nothing and the harness adds no new admission path |
| III Aggregates own their invariants | Passes | the Run's status moves only through `RunService`, the Action's through `ActionService`; the harness hooks them and adds no writer; a cancelled Run stays cancelled (INV-HRN-02, INV-HRN-06, PI-15) |
| IV Evidence append-only and verifiable | Passes | the steps are events of the attempt's hash chain; a checkpoint is a recomputable digest (INV-HRN-03, INV-HRN-04); nothing is rewritten |
| V Secrets never leave, errors say nothing | Passes | four fixed texts and nine reason codes; the ledger's allow-list refuses a detail that is content (INV-HRN-05, INV-HRN-10); INV-ARC-03's scan covers the new code |
| VI Outbound access policy-gated | Not applicable here | the harness opens no connection and imports no network client (INV-HRN-07); the tools that do are unchanged |
| VII One published language | Passes | no status is added; the harness reads and writes the existing ones (INV-HRN-02, PI-11) |
| VIII Invariants are executable | Passes | 11 of 11 invariants proved, 120 required mutants (the takeover and recovery ones killed on 2026-12-26) |
| IX Untrusted code in a disposable least-privilege sandbox | Passes, unchanged | a lost worker's code execution is never repeated (INV-HRN-09); the sandbox's own disposal is what ends a process the worker left |
| X Agent execution is explicit, bounded and durable | Passes | INV-HRN-01 to 10 and PI-15 hold as their tests state them and the eleven registered gaps are closed; the API's container runs the recovery program (T020) |
| XI Authority is decided by the platform | Passes | what a call of an agent may do is [015](../015-execution-authority/spec.md)'s decision, read by the same code as a chat's; the harness holds none of it (INV-HRN-07) |
| XII What a caller sizes is bounded | Passes | the turns of a Run are its budget's (INV-HRN-05, INV-RUN-20), and an event holds identities, never what was said (INV-HRN-10) |

Principle X is new with this work and says what none of I to IX said: who may execute a Run, what
happens to the steps of a Run whose process dies, and that a Run which loops for hundreds of turns
must leave a record and a way to stop it. Principle IV gets one cross-reference. The amendment is
justified in the constitution's Sync Impact Report.

Version 2.0.0 adds that a coding session ([016](../016-coding-agent/plan.md)) lives inside one
attempt and is closed with it. The harness gains no table, status or process for it: the Run's end,
its cancel and a takeover ask the sandbox to close the attempt's session once they have committed,
a coding call is admitted only by the Run's current attempt, and a coding call's end is one more
event of the attempt (`coding_call_finished`), written by the hook that records an Action's end
(PI-16, INV-COD-10).

## Project Structure

### Documentation (this feature)

```text
specs/014-agent-harness/
├── spec.md                  # what the harness promises
├── plan.md                  # this file
├── research.md              # the investigation, the classification of the twelve capabilities, decisions, maintainer items
├── data-model.md            # AgentSession, ExecutionLease, AgentCheckpoint, the event vocabulary, the lease states
├── quickstart.md            # how to run it, check it, read the progress and run the recovery program
├── contracts/
│   └── invariants.md        # generated: this context's invariants, gaps and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done tasks + Convergence tasks + follow-ups
```

### Source Code (repository root)

```text
apps/core/src/api/entities_api/harness/                    # the package
├── activation.py     # is the Run in Agent Mode (INV-HRN-01)
├── vocabulary.py     # event names, reason codes, statuses
├── recorder.py       # events, the failure reason code, checkpoints and their digests (INV-HRN-03, 04)
├── lease.py          # the lease state from the attempt's heartbeat (INV-HRN-08)
├── session.py        # what the engine holds: open, heartbeat, turn, checkpoint, release, unresolved Actions (INV-HRN-05, 08, 09)
├── hooks.py          # what the Run and Action services call: record, fence, end the attempt (INV-HRN-03, 06, 08, PI-15)
├── progress.py       # the read model (INV-HRN-10)
└── errors.py         # HarnessBusy, HarnessFenced, HarnessEnded
apps/core/src/api/entities_api/orchestration/engine/orchestrator_core.py   # opens and closes the session, heartbeats, turn counter, checkpoints, the two refusal frames
apps/core/src/api/entities_api/services/{runs_service,actions_service,native_execution_service}.py   # the hooks and the attempt that every engine write carries
apps/core/src/api/entities_api/services/execution_ledger_service.py        # two allow-listed detail keys (turn, turn_budget)
apps/core/src/api/entities_api/routers/runs_router.py                      # GET /v1/runs/{run_id}/harness
apps/core/src/api/entities_api/utilities/safe_errors.py                    # four fixed texts
apps/core/src/api/entities_api/daemons/agent_run_recovery.py               # lists, and with --apply fails, Runs whose worker was lost
tests/invariants/test_agent_harness.py                                      # the proofs
tests/invariants/mutation/kill_list.yaml                                    # M-HRN01-01 to M-HRN10-07 and M-PI15-01 to M-PI15-06
```

**Structure Decision**: the harness is a package beside `orchestration`, not inside it, so that the
services that call its hooks can import it without a cycle with the engine that they are called by;
it knows the database, the ledger service and fixed texts, and nothing above them. The engine holds
the session and the services hold the hooks, because the services are the only writers of a Run's
and an Action's status: recording there covers a client that completes an Action through the API
and a cancel that arrives from another process, which the engine cannot see.

## Complexity Tracking

| Departure | Why it is needed |
|---|---|
| Edits under `apps/core` although the root `AGENTS.md` still says `apps/` and `packages/` are not edited | the legacy repositories are archived and this monorepo is the source of truth since the cutover; earlier convergence work (PR 17, 27, 29, 31) edited `apps/core` the same way. The rule in `AGENTS.md` and the matching line in the constitution's workflow section were stale and were left for the maintainer; the execution-authority change corrected them on 2026-12-16 (research.md, M10; 015 research.md, D25) |
| `apps/core/AGENTS.md` names governance documents and a project board in a private repository | not reachable from this work; the rules of the public `AGENTS.md`, the constitution and the Spec Kit conventions of this repository were followed instead (research.md, M10). The execution-authority change later read them at the maintainer's request and put a paraphrase in the instruction files (015 research.md, D25) |
| A new principle X in the constitution | see the Constitution Check above |
| Hooks in two services that other callers use | recording where the status is written is what makes the record complete and crash-safe; every hook is a no-op for a Run that is not in Agent Mode and never commits |
| The existing `Assistant.agent_mode` toggle changes meaning from "autonomous instructions" to also "harness" | the request asks for explicit activation and the platform has exactly one explicit toggle; a second flag would have two meanings of "agent" (research.md, D2, M3) |

Beyond those, the shared decisions in [001 plan](../001-platform-baseline/plan.md#complexity-tracking)
apply.
