# Data model: Client SDK (published language consumer)

Reverse-engineered from `packages/sdk` (`utils/run_monitor.py`) and `packages/common`
(`enums.py`). Invariant ids refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### RunMonitor (`HttpRunMonitor`)

| Part | Meaning | Rule |
|---|---|---|
| `run_id`, polling interval | what to watch | |
| `on_status_change` | called on every status change | |
| `on_action_required` | called when the run waits for tool output | must fire on `action_required` (PI-11) |
| `on_complete` | called once when the run ends | must fire on `completed`, `failed`, `cancelled`, `expired` (PI-11) |
| `on_error` | called on polling or action errors | |
| `TERMINAL_STATUSES`, `ACTION_REQUIRED_STATUS` | the comparison constants | today a tuple wrapping a set and the tuple `("pending_action",)`, so no status string matches (GAP-09) |

## Published statuses

The server publishes `StatusEnum` values as strings. For runs: `queued`, `in_progress`,
`action_required` (member name `pending_action`), `cancelling`, `completed`, `failed`,
`cancelled`, `expired`. The terminal set `{completed, failed, cancelled, expired}` is the same in
runs, the ledger, the reconciler and erasure (INV-ARC-02 in
[001](../001-platform-baseline/spec.md)).

## Relationships to other contexts

Conformist downstream of Run execution ([005](../005-run-execution/spec.md)): it adopts the
published language as is and must follow any change to it.
