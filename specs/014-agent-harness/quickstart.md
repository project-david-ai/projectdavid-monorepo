# Quickstart: the agent harness

How to prove it, reproduce the investigation, turn it on, look at a Run and operate it. Setup for
the invariant suite is in [001 quickstart](../001-platform-baseline/quickstart.md).

## 1. The proofs that run everywhere (seconds)

```bash
cd tests/invariants
python -m pytest test_agent_harness.py                 # 90 passed (61 functions), none expected to fail
python -m pytest test_registry.py                      # catalogue, tests, kill list and specs agree
python mutation/run_kill_list.py --context harness     # 119 mutants (110 took about 2.5 min with 3 jobs)
python mutation/run_kill_list.py --check               # fragments still match the code
```

The proofs run the real `OrchestratorCore.process_conversation` over the suite's SQLite database,
with a scripted provider and scripted tools: no model, no network, no credential. Run the kill list
as an unprivileged user, as CI does. One story at a time:

```bash
python -m pytest test_agent_harness.py -k "stored_affirmative or leaves_no_trace or standard_mode"   # US1: ordinary chat is unchanged
python -m pytest test_agent_harness.py -k "recorded_in_order or hash_chain or known_answer"          # US3: record and checkpoints
python -m pytest test_agent_harness.py -k "every_way_an_agent_run_fails or owner_cancel"             # US4: explicit end, cancel
python -m pytest test_agent_harness.py -k "holds_the_lease or taken_over or lost_worker_left_open"   # US5: lease, fence, no replay
python -m pytest test_agent_harness.py -k "progress_of or carry_no_prompt"                           # US6: progress, no content
```

The commands that reproduce each of the twelve classified capabilities are in the last column of
[research.md](research.md) section 2; `git grep -n PATTERN 78a3ad7 -- PATH` shows the code as it
was before this change.

## 2. Turn it on

Agent Mode is the Assistant's own setting; there is no variable and no request flag. A Run copies
the setting when it is created and keeps it:

```python
assistant = client.assistants.create_assistant(name="Operator", model="...", agent_mode=True)
client.assistants.update_assistant(assistant.id, agent_mode=False)   # changes new Runs only
```

An Assistant without `agent_mode` behaves as it always did: no session, no attempt, no event, and
switching the setting on later starts nothing for a Run that was created without it. The engine reads
the Assistant's setting once per call, so switching it off in the middle of a Run opens no session
for the next call of that Run ([research.md](research.md), M3).

## 3. Look at a Run

```bash
curl -s -H "X-API-Key: $API_KEY" "$CORE_URL/v1/runs/$RUN_ID/harness"
```

```json
{
  "object": "agent_run.progress", "run_id": "run_...", "agent_mode": true, "status": "in_progress",
  "turn": 7, "turn_budget": 200, "attempt": 1, "attempts": 1,
  "epoch": {"id": "...", "state": "running", "started_at": 1765771200, "last_seen_at": 1765771440, "ended_at": null},
  "lease": {"state": "held", "seconds_since_seen": 4, "stall_after_seconds": 120},
  "actions": {"total": 6, "by_status": {"completed": 6}},
  "last_checkpoint": {"checkpoint_id": "1.7.42", "turn": 7, "outcome": "continue", "sha256": "...", "verified": true},
  "failure": null, "resumable": false
}
```

Only the owner's key sees it; another tenant's Run id answers `404 Run not found.` like a missing
one. It carries no prompt, tool argument, tool output or error text. The same facts are events
of the Run's attempt in the ledger (`GET /v1/runs/{run_id}/execution-events`), in the hash chain,
with the event types of [data-model.md](data-model.md).

What the states mean:

| `lease.state` | What to do |
|---|---|
| `held` | nothing: a worker is alive. A second stream on the Run is refused for now |
| `released` | the Run waits for its client (a tool it must run); the next call continues the same attempt |
| `stalled` | the worker was lost; continue the Run (the call takes it over) or let the recovery program close it |
| `ended` | the Run is terminal; `failure.reason_code` says why |

## 4. Close the Runs whose worker was lost

A Run that its owner continues is taken over without any program. One that nobody continues stays
`stalled`; this closes it with an explicit failure (reason code `worker_lost`):

```bash
python /app/src/api/entities_api/daemons/agent_run_recovery.py                 # lists, changes nothing
python /app/src/api/entities_api/daemons/agent_run_recovery.py --apply         # fails each stalled Run
python /app/src/api/entities_api/daemons/agent_run_recovery.py --older-than-seconds 7200 --limit 100
```

It never closes a Run that is held, released to a client or younger than `--older-than-seconds`
(default 3600, never below the stall window), and it rereads the lease under the Run's lock, so a
worker that renews between the scan and the repair keeps its Run. The API's container runs it
with `--apply --serve`, a pass every `AGENT_RUN_RECOVERY_INTERVAL_SECONDS` (300; 0 makes none). Closing a Run closes its open Actions as failed with an unknown
outcome: **no tool is run again**, so look at the effect of a call before repeating it.

## 5. Settings

| Variable | Default | |
|---|---|---|
| `AGENT_HARNESS_HEARTBEAT_SECONDS` | 15 | how often a worker renews its lease |
| `AGENT_HARNESS_STALL_SECONDS` | 120 | how long without a renewal presumes a worker lost; never less than three heartbeats |

The heartbeat is a task on the engine's event loop, so it keeps running while the engine waits for
a model or a tool, however long that takes. A handler that blocks the event loop, or a process
that is suspended, for longer than the stall window makes its worker look lost: the next call
takes the Run over, and the old worker's next write is refused and its stream ends with a fixed
text (nothing is repeated). Neither value was measured against production latencies.

## 6. Change the harness

1. A new event type goes in `harness/vocabulary.py`; its details must be on the ledger's
   allow-list (`SAFE_EVENT_DETAIL_KEYS`), which refuses anything else. Never add a key that can
   carry content.
2. Every write of the engine to a Run, an Action or a message of the thread carries the attempt
   (`harness_epoch_id`) and goes through `hooks.assert_current`; a write point that skips it is a
   hole in INV-HRN-08 (the thread's messages were one, GAP-71).
3. Add a test with `@pytest.mark.invariant("INV-HRN-..")` and a mutant for the guard in
   `mutation/kill_list.yaml` (the mutant's tests must carry the mutant's invariant marker).
4. `python render_contracts.py`, then `python -m pytest test_registry.py`.
