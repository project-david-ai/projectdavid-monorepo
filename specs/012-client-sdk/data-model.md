# Data model: Client SDK (published language consumer)

Reverse-engineered from `packages/sdk` (`utils/run_monitor.py`) and `packages/common`
(`enums.py`). Invariant ids refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### RunMonitor (`HttpRunMonitor`)

| Part | Meaning | Rule |
|---|---|---|
| `run_id`, polling interval | what to watch | |
| `on_status_change` | called on every status change | |
| `on_action_required` | called when the run waits for tool output | must fire on `action_required` (PI-11), on every poll that finds the run waiting, with the actions still pending |
| `on_complete` | called once when the run ends | must fire on `completed`, `failed`, `cancelled`, `expired` and on no other status (PI-11); the monitor then stops |
| `on_error` | called on polling or action errors | a failed poll ends the monitor; a failed fetch of the actions, or an exception raised by the action callback (they share one error path), is reported as `Error fetching actions: ...` and polling goes on |
| `TERMINAL_STATUSES`, `ACTION_REQUIRED_STATUS` | the comparison constants | a frozenset of the four published terminal strings and the string `action_required`, taken from the values of `StatusEnum`; before GAP-09 was closed they were a tuple wrapping a set and the tuple `("pending_action",)`, so no status string matched |
| `_published` | the status of a poll as the string the server publishes | the value of an enum member, a string as is; the callbacks still receive the status as the run carried it |

### CommandLineClient (`projectdavid-code`)

| Part | Meaning | Rule |
|---|---|---|
| options, environment | the platform's address, the key, the model and what the session may do | the only sources of its settings beside its own record; no `.env` file is opened (INV-SDK-01) |
| its record | the model last used, the Assistants, the thread of each directory and the diffs, per deployment | in a file of the user's own, without a key ([016](../016-coding-agent/contracts/clients-and-self-hosting.md), section 5) |
| its Assistants | `Weaver-SDK (<declaration>)` in the user's account, one for each declaration; the metadata `created_by: projectdavid-code` says whose they are | looked for before one is made; the user's other Assistants, and a name that the user chose, are left as they are (INV-SDK-07) |
| its start | `projectdavid_code.main`, a package beside the SDK's | turns off the SDK's reading of a `.env` file before it imports the SDK; the command's module in the SDK's own package can't be started |

### RunsClient (the helpers that run an application's function)

| Part | Meaning | Rule |
|---|---|---|
| `execute_pending_action`, `execute_delegated_action` | claim the call (`processing`), run the function, hand its result in, record the end | one answer to a call: the result, or the error of a function that failed; a call that is not claimed, as one that has its answer, is neither run nor answered, and Core's 409 is raised (INV-SDK-04) |
| `poll_and_execute_action` | waits for the run's next pending call, claims it, runs the function, hands its result in | the same, but it passes over a call that another program has answered; it records no end, and answers True only where the function returned |
| `watch_run_events` | listens to the run's events for its next call, and executes that one as `execute_delegated_action` does | the same; until GAP-259 was closed on 2026-12-30 it never saw a call |
| `_claim`, `_hand_in` | the claim (`PUT /v1/actions/{id}`) and the answer (`POST /v1/messages/tools`) | sent once more, unchanged, where Core did not confirm it (a transport error, or a status of 5xx); Core keeps an answer once (INV-RUN-23 of [005](../005-run-execution/spec.md)). Where it is not confirmed again the helper raises an `httpx.TransportError` that names the call, and hands in nothing else. Where what the function returned is refused (400, 413 or 422, or by the SDK itself), an error follows that says why; every other refusal is raised |
| `_unfinished` | the calls that Core did not confirm or did not take for now (401, 429), by their Action's id, each with its answer once the function has run | in the memory of the client alone; the program's next try at the call, or its next look for calls of that Run, goes on with it, and the function does not run again; a call without an answer is dropped once its Run is over |
| `_record_end` | the Action's `completed` or `failed` | where it fails, the application's log says so and nothing else is handed in: the run goes on with the answer that Core has |

### PublishedPackage (a library released to the package index)

| Part | Meaning | Rule |
|---|---|---|
| its requirements | the floor of each shared package that it needs (`pyproject.toml`, `requirements.txt`) | every name that it imports is in the release that the floor names (INV-SDK-02); `tools/ci/floors.py` installs those releases, or the checkout's package where the floor is newer than the tree, and imports every module |
| what comes with it | the packages that the SDK and `projectdavid_common` ask for, and what those ask for | nothing of the server: no tables, no database toolkit or driver, no hashing of passwords, no storage; every module of both loads without them (INV-SDK-06) |
| its log | lines of Python's `logging` under `projectdavid.<module>`; the shared package's `LoggingUtility` is the same for older releases of the SDK | the program that uses the package decides which it keeps and where: no print, no handler, no level; no line above DEBUG quotes anybody, and one about a refused value names its place and its fault (INV-SDK-05). At DEBUG a line may hold a request and its answer |

### EventStream (`SynchronousInferenceStream`)

| Part | Meaning | Rule |
|---|---|---|
| a frame | one chunk of the run's stream: reply text, reasoning, or a frame of Core's own (a status, a file, a tool call, or one of these in a `stream_type` envelope) | Core's own frames arrive as themselves |
| a content frame | words of the model's reply | a content event with exactly those words, never decoded into another event (INV-SDK-03) |
| `stream_events`, `follow_events` | the typed events of the frames | an application shows the words and acts on the other events |

## Published statuses

The server publishes `StatusEnum` values as strings. For runs, which the SDK reads as
`RunStatus`: `queued`, `in_progress`, `action_required` (member name `pending_action`),
`completed`, `failed`, `cancelled`, `expired`, and `pending`, `processing` and `retrying`.
`StatusEnum` also has `cancelling`, but cancelling a run moves it straight to `cancelled` and
`RunStatus` has no such member. The terminal set `{completed, failed, cancelled, expired}` is the
same in runs, the ledger, the reconciler and erasure (INV-ARC-02 in
[001](../001-platform-baseline/spec.md)).

## Request values of the published language

`reasoning_effort` on an assistant and on a run is one of `none`, `low`, `medium`, `high`, `xhigh`
or `max` (`projectdavid_common`, `ReasoningEffort`); a client sends it only when its caller gives
it (from `dev` at e0e16e4).

Three more are sent only when a caller gives them, so that an older Core is asked what it always was (from `dev`
at 4607329a): `include_shared` of a user's thread list ([003](../003-conversation/spec.md), INV-CNV-14), `end_user`
in a new thread's metadata ([020](../020-agent-memory/data-model.md)) and `as_attachment` of a signed file link
([008](../008-knowledge/spec.md), INV-KNW-08).

## Relationships to other contexts

Conformist downstream of Run execution ([005](../005-run-execution/spec.md)): it adopts the
published language as is and must follow any change to it.
