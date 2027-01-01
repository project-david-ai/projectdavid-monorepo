# Implementation Plan: Client SDK (published language consumer)

**Branch**: `012-client-sdk` | **Date**: 2026-12-10, updated 2026-12-31 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/012-client-sdk/spec.md`

## Summary

Specify the SDK's side of the published run language and make it executable: the process
invariant PI-11, proved by 3 test functions (20 cases) and guarded by 10 required mutants. The
monitor did not recognise the published statuses until GAP-09 (high) was closed by a convergence
task in `packages/sdk` (2026-12-12), so PI-11 is enforced. The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

Five aggregate invariants followed: the settings of the command-line client (INV-SDK-01, 2026-12-23), what a
published package asks for (INV-SDK-02, 2026-12-26), that a reply's words are never an event (INV-SDK-03,
2026-12-29), that a call has one answer (INV-SDK-04, 2026-12-30, with GAP-257 of
[005](../005-run-execution/spec.md)) and that the log belongs to the program that uses the package (INV-SDK-05,
2026-12-30, GAP-258). A sixth says what an application gets with the package (INV-SDK-06, 2026-12-31, GAP-265), and a
seventh which Assistants of an account are the command's (INV-SDK-07, 2027-01-01, GAP-272). The context
has 8 invariants, 40 test functions (155 cases) and 104 required mutants.

INV-SDK-04 and INV-SDK-05 were read twice more on 2026-12-31, by another model and with a fresh context (T041 to T044). The four helpers
of `clients/runs.py` that run a function for a call had each said by itself what becomes of a claim or an answer that Core
refuses, or to which no reply comes. They go one way now: claim, run, hand in. A call that is not brought to its end stays
in the memory of the client, with the answer once there is one, because Core names a claimed call to nobody and cannot tell
the program what the function returned, and to run it again is what the rule forbids. It is not written to a file: it is the
application's data. For the log, the lines about a value that does not fit had been left as they were, since they are no
ordinary ones; Python shows them on standard error by default, so they name the place and the fault now and never the value.
An error whose kind is not known goes through one function (`clients/base_client.py::loggable`), and a proof reads every
line of the SDK for one that does not.

INV-SDK-07 came from a user's question: why does my account hold two agents of the same name? What the command remembers is
in a file on one machine, so another machine, or a file that was gone, made another Assistant with the same name and the same
tool (T046). The account itself is the place that every machine shares, so the command looks there first. It needs a sign of
its own for that: a name is for people, who change it, and an application that lists agents wants to tell the command's from
its user's too. The sign is in the metadata, which Core keeps and never reads. To recognise what earlier versions made there
was only their text, which no version has changed. Not built: a lock across machines, since two first starts in the same
second make at most one more Assistant, which serves as well.

The shared package holds what a client and the server have to agree on: schemas, constants and identifiers. One function
in it was the server's alone, the look-up of an administrator, and it alone asked for the database (T045). It is short, so
each of the server's two applications has its own instead of a further package that both would have to ask for: the image of
the training application ships without the API's code, as its checks of keys do already.

## Technical Context

**Language/Version**: Python 3.12 for the suite; the SDK requires Python 3.10 or later

**Primary Dependencies**: `packages/sdk/src/projectdavid/utils/run_monitor.py` (`HttpRunMonitor`);
the status vocabulary from `projectdavid_common` (`enums.py::StatusEnum`); the package requires
`projectdavid_common>=0.85.0`, the release that added `ReasoningEffort` (INV-SDK-02; `tools/ci/floors.py`
proves every library's floors, T024)

**Storage**: none (client side)

**Testing**: pytest: the proofs in `tests/invariants/test_package_floors.py` for INV-SDK-02 and INV-SDK-06, and in
`tests/invariants/test_sdk.py` against an in-process stand-in
for the run API, 24 unit tests of the monitor in the SDK package
(`packages/sdk/tests/unit/test_run_monitor.py`), and the required kill list
(`python mutation/run_kill_list.py --context sdk`); no gap of this context is open, so it has no
strict expected failure

**Target Platform**: client machines and services that embed the SDK

**Project Type**: client library

**Performance Goals**: the context's tests in seconds; its then 10 mutants in about 10 seconds
(2026-12-12)

**Constraints**: the baseline made no edit under `apps/` or `packages/`; the convergence task
changes `packages/sdk` on the maintainer's request to close every gap (2026-12-12); offline

**Scale/Scope**: 5 aggregates (RunMonitor, CommandLineClient, PublishedPackage, EventStream, RunsClient), 1
process and 6 aggregate invariants, 7 gaps (closed; one of them shared with 005, one with 001)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v8.0.0, v8.3.0 on 2026-12-30, and v8.6.0 on 2026-12-31, which says what a client installs (principle VII).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Not applicable | the SDK authenticates as the tenant; isolation is the server's |
| II Erasure fenced and durable | Not applicable | |
| III Aggregates own their invariants | Passes | the command changes only the Assistants that it made, and nothing in them that their owner chose (INV-SDK-07, GAP-272 closed on 2027-01-01) |
| IV Evidence append-only and verifiable | Not applicable | |
| V Secrets never leave, errors say nothing | Passes | the command sends its user's key to the platform that its user named (INV-SDK-01, GAP-108 closed on 2026-12-23); no line of the package's log above DEBUG quotes a conversation, and it prints nothing (INV-SDK-05, GAP-258 closed on 2026-12-30) |
| VI Outbound access policy-gated | Not applicable | |
| VII One published language | Passes | the monitor compares the strings the server publishes, taken from the values of `StatusEnum` (GAP-09 closed); what a client installs with that language holds nothing of the server (INV-SDK-06, GAP-265 closed on 2026-12-31) |
| VIII Invariants are executable | Passes | 8 of 8 invariants proved, 104 required mutants |

The baseline failed principle VII here because it described existing behaviour (the monitor
compared against tuples instead of the published strings); the failure was GAP-09, closed by task
T004 in [tasks.md](tasks.md).

## Project Structure

### Documentation (this feature)

```text
specs/012-client-sdk/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # RunMonitor and the published statuses
├── contracts/
│   └── invariants.md        # generated: this context's invariant and gap
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks + Convergence tasks
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Source Code (repository root)

```text
packages/sdk/src/projectdavid/utils/run_monitor.py   # HttpRunMonitor (the GAP-09 fix)
packages/sdk/tests/unit/test_run_monitor.py          # 24 unit tests of the monitor
packages/sdk/src/projectdavid_code/__init__.py       # the start of projectdavid-code (INV-SDK-01)
packages/sdk/tests/unit/test_code_cli.py             # the command as pip installs it, among its other tests
packages/sdk/src/projectdavid/events.py              # the typed events (INV-SDK-03)
packages/sdk/src/projectdavid/clients/runs.py        # the helpers that run a function for a call (INV-SDK-04)
packages/sdk/src/projectdavid/clients/               # one client for each group of Core's routes, memories_client.py the newest
packages/sdk/src/projectdavid/clients/base_client.py # what they share, and what a line of the log says of an error (INV-SDK-05)
packages/sdk/src/projectdavid/cli/code.py            # the command, which shows the SDK's log (INV-SDK-05) and finds its own Assistants (INV-SDK-07)
packages/common/src/projectdavid_common/schemas/enums.py   # StatusEnum, the published values
packages/common/src/projectdavid_common/utilities/logging_service.py   # the logger that older SDK releases import
packages/sdk/pyproject.toml, packages/common/pyproject.toml   # what an installation brings (INV-SDK-02, INV-SDK-06)
tests/invariants/test_sdk.py             # the proofs
tests/invariants/test_package_floors.py  # the proofs of INV-SDK-02 and INV-SDK-06
tests/invariants/test_coding_cli.py      # the proofs of INV-SDK-01
tests/invariants/mutation/kill_list.yaml # M-PI11-01 to M-PI11-10
tests/invariants/mutation/kill_list_answers.yaml # M-SDK04-01 to M-SDK04-23
tests/invariants/mutation/kill_list_sdk_log.yaml # M-SDK05-01 to M-SDK05-31
tests/invariants/mutation/kill_list_sdk_assistants.yaml # M-SDK07-01 to M-SDK07-21
tests/invariants/mutation/kill_list_platform.yaml # M-SDK02-01 to -04, M-SDK03-01 to -03 and M-SDK06-01 to -07, among others
```

**Structure Decision**: the suite reads production code and never edits it; the context's tests
and mutants live in the shared suite under `tests/invariants/`. The fix is made by a convergence
task in the production code itself, with unit tests next to the code they guard.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
