# Contract: billed sandbox time (tasks T242 to T250)

Where an operator bills the time of coding sessions, a session's time is held before anything runs
and settled for what was used. Rules: INV-COD-56 to INV-COD-58 ([invariants.md](invariants.md)).
The record: **BilledSession** in [data-model.md](../data-model.md). Sessions themselves:
[workspace-session.md](workspace-session.md).

Core states no price and holds no balance. The operator's **billing service** does both, and Core
speaks to it over the same kind of bridge as for the platform's metered tools.

## 1. Settings

| Setting | Meaning |
|---|---|
| `SANDBOX_BILLING_TRANSPORT_ENABLED` | `true` bills session time; anything else bills none |
| `SANDBOX_BILLING_BRIDGE_URL` | the billing service's HTTPS origin, with no path (plain HTTP only with `SANDBOX_BILLING_ALLOW_DEV_HTTP=true`) |
| `SANDBOX_BILLING_BRIDGE_SECRET_FILE` | a file of 64 hex characters, used as the bearer token, that no other bridge secret repeats |

Only the API reads them. The sandbox service needs none: it asks Core for every session and Core
answers whether the session is billed.

## 2. The sandbox service and Core

Both routes take the sandbox service's own key, as every `/v1/internal/sandbox/` route does.

**Before a session starts** (`POST /v1/internal/sandbox/coding-billing/open`), with the session's
id (32 hex characters that the service makes and lists before it asks), the Run, the attempt and
`max_seconds`, the sandbox's lifetime for a session:

| Core answers | Meaning |
|---|---|
| `200 {"billed": false}` | sandbox time is not billed: start the session and keep nothing |
| `200 {"billed": true, "max_seconds": N}` | held: start it, and close it within N seconds |
| `402` | the owner's credit does not cover the hold: start nothing |
| `409` | the attempt is not the Run's current one, or its owner is being erased: start nothing |
| `503` | the billing service did not answer: start nothing (whatever it held is released later) |

Core takes the owner from the Run, bounds `max_seconds` at 86,400 (3,600 for an explorer), records
the session and only then asks the billing service. A `404` can only be an older Core without the
route, which bills nothing.

**When it ends** (`POST .../coding-billing/close`), once, whatever ends it, also where closing the
session fails: `session_id`,
`elapsed_ms` since the session started and `opened`, false where it never came up. Core keeps the
first report. A report that Core did not take stays in the service's list and is sent again with
each sweep, for a day.

**What the service lists** (`GET /ws/internal/coding/billing`, with Core's key for the sandbox):
`{"sessions": [{"session_id", "elapsed_ms", "closed", "opened"}]}`, the billed sessions whose end
Core has not recorded: the ones being opened, the live ones and the closed ones still unreported.

**The admission.** A coding call's admission (workspace-session.md, section 4) carries
`"holds_session_time": true` from this service. While sandbox billing is on, Core admits no coding
call without it, so that an older sandbox image cannot run sessions that nothing bills.

## 3. Core and the billing service

`POST {bridge}/internal/sandbox-billing/v1/{admit,settle,reject}` with the bearer secret. Money is
a decimal string of nanodollars. Core takes only these exact answers and never retries a request
by itself: an unknown answer is finished from the record.

| Request | Body | Answer |
|---|---|---|
| `admit` | `core_user_id`, `session_id`, `run_id`, `max_seconds` | `200 {"session_id", "price_version": "sandbox-v1-<sha256>", "reserved_nanos", "max_seconds"}`, at most the seconds asked; `402` where the credit does not cover it |
| `settle` | `core_user_id`, `session_id` | `200 {"session_id", "charged_nanos"}` |
| `reject` | `core_user_id`, `session_id` | `200 {"session_id", "state": "released"}`, also for a session that it holds nothing for |

The billing service charges and releases only on Core's record of the session, which it reads with
the administrator's key: `GET /v1/sandbox-billing/{session_id}` answers `session_id`,
`owner_user_id`, `run_id`, `attempt_id`, `price_version`, `max_seconds`, `billed_ms`,
`terminal_status`, `billing_outcome`, `started_at_us` and `finished_at_us`. A charge is for
`billed_ms`, at the tariff of the hold, and never more than the hold.

## 4. What is left open

A pass of Core's (`daemons/reconcile_sandbox_billing.py`, every 30 seconds) reads the pending rows,
then the sandbox service's list:

- listed as ended: the outcome is recorded with the time the list says;
- listed as live: the time seen is kept;
- not listed: the session is gone (the service restarted); the outcome is recorded with the time last
  seen;
- the service cannot be asked, or does not answer the agreed shape: nothing is closed.

No session is ever closed because of its age. Then the pass asks again for every settlement or
release that the billing service has not confirmed: after a minute, then twice as long each time,
up to every six hours.

**By hand.** Where the sandbox service cannot be asked any more, a session stays pending and its
hold stays held. An operator who knows that its sandbox stopped closes it in Core's container:
`python -m src.api.entities_api.daemons.reconcile_sandbox_billing --close SESSION_ID` shows it and
writes nothing; `--confirmed-stopped` records the outcome. It refuses a session that is not pending
or whose held time has not passed. The time billed is the time last seen (none seen: not billed),
and the next pass asks the billing service to settle or release it.
