# Feature Specification: Client SDK (published language consumer)

**Feature Branch**: `012-client-sdk`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Client SDK bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

The `projectdavid` SDK is the main client of the platform. It conforms to the run status language
that Run execution ([005](../005-run-execution/spec.md)) publishes; its `HttpRunMonitor` polls a
run and calls back when the status changes, when a tool call is required and when the run ends.
Its rule is the process invariant `PI-11` in [contracts/invariants.md](contracts/invariants.md),
proved by `tests/invariants/test_sdk.py`. The code does not keep the rule today (GAP-09).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - My client sees tool calls and completion (Priority: P1)

A developer starts a run with the SDK and uses the run monitor to react: run their tool when the
run asks for one, and handle the result when the run finishes.

**Why this priority**: with the mismatch, clients that use the monitor never run their tools and
never see completion, so their runs stall until they expire (GAP-09 is high).

**Independent Test**: `cd tests/invariants && python -m pytest test_sdk.py -k sdk_monitor`.

**Acceptance Scenarios**:

1. **Given** a run that moves `queued`, `in_progress`, `action_required`, `completed`, **When**
   the monitor polls it, **Then** the action-required callback fires once with the pending
   actions, the completion callback fires once with `completed`, and no error is reported,
   whether the statuses arrive as strings or as enum values (PI-11; fails today: GAP-09).
2. **Given** a run that ends `failed`, `cancelled` or `expired`, **When** the monitor polls it,
   **Then** the completion callback fires (PI-11; the test drives `completed`, and the other three
   share its terminal set, INV-ARC-02).

### Edge Cases

- The server's enum member is `pending_action` but its published value is `action_required`; a
  client must compare against the published string.
- `HttpRunMonitor.TERMINAL_STATUSES` is a tuple that wraps a set, so a status string is never a
  member; `ACTION_REQUIRED_STATUS` is the tuple `("pending_action",)`, which no status string
  equals.
- The terminal vocabulary of runs, the ledger, the reconciler and erasure is one set, checked by
  INV-ARC-02 in [001](../001-platform-baseline/spec.md); this spec covers the SDK's side.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (published language): The SDK run monitor MUST recognise every status the server
  publishes, including `action_required` and each terminal status. Invariant: PI-11 (violated:
  GAP-09).

### Key Entities *(include if feature involves data)*

- **RunMonitor** (`HttpRunMonitor`): run id, polling interval, callbacks for status change,
  action required, completion and error.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: PI-11 is proved by at least one test (1 test function); checked by
  `test_registry.py`.
- **SC-002**: After remediation, GAP-09 (high) is closed, detected by its strict expected failure
  turning into an unexpected pass, and the monitor's status comparison gets required mutants.

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified; remediation lands in the legacy
  `projectdavid` SDK repository first (AGENTS.md forbids edits under `packages/`).
- The suite drives the monitor against an in-process stand-in for the run API; no network.
- Other SDK clients (threads, files, vector stores, MCP) carry no catalogued invariant; they
  inherit the server's rules.
