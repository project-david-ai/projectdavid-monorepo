# Data model: Coding agent

A design, and since phases 1 to 3 a description of code for what they built: the route (phase
1, merged 2026-12-18), the workspace, the session, the coding calls, their frames and their ledger
events (phase 2a, 2026-12-19), the session's network (phase 2b, 2026-12-19), pushes through the
git proxy (phase 2c, 2026-12-19) and the condensation of a coding Run's context (phase 3,
2026-12-19). The ids of phases 1 to 3 are catalogued (`tests/invariants/invariants.yaml`, rendered in
[contracts/invariants.md](contracts/invariants.md)); the others are the proposals of
[contracts/proposed-invariants.md](contracts/proposed-invariants.md). **Phases 1 to 2b declare no
table and no column; phase 2c adds two** (section "Tables of phase 2c"); the network credentials of
T047 and the cache of T083 add none. A workspace is a
directory tree of the sandbox service, a session is sandbox state whose lease is the Run's attempt
([014](../014-agent-harness/data-model.md)), every coding call is an Action of the Run
([005](../005-run-execution/data-model.md)), the record is execution ledger events
([006](../006-execution-ledger/data-model.md)), a summary is a message of the thread
([003](../003-conversation/data-model.md)), and the route writes the inference usage attempts that
exist ([007](../007-inference-accounting/data-model.md)). What is new in a table is a vocabulary:
event types, reason codes and allow-listed detail keys of the ledger.

## Where the coding agent sits

```text
Phase 1 (no Run, no thread)
  OpenAI client ──Bearer key──> POST /v1/chat/completions ──one accounted attempt──> managed transport ──> provider
                                 (validate, limit, translate)   claim, admit, finalize, settle
                                 self-hosted, `local` on: the deployment's own open models (no billing)

Phases 2 and 3 (an Agent Mode Run whose snapshot declares {"type": "coding", "mode": ...})
  client (SDK, CLI, UI) ──workspace routes, Run, its stream──> Core
     the stream carries coding_call, coding_output, coding_edit, coding_result (never stored)
  OrchestratorCore.process_conversation (the one loop, inside the harness of spec 014)
     │ context building: condensation for coding Runs (phase 3); legacy truncation for the others
     │ tool call terminal / file_editor ──> Action (harness records it)
     ▼
  coding mixin ──token: run, attempt, action──> sandbox service ──admission──> Core (Run row lock:
     ▲                                              │                      attempt current? owner
     │ result text (capped)                         ▼                      not erased? action open?)
     └──────────────────────────────── WorkspaceSession (gVisor, loopback only)
                                          guest helper: PTY shell, file editor, search
                                          mounts: environment root (ro), workspace tree (rw or ro), /tmp
                                          phase 2b, network on: its own socket ──> egress proxy
                                            (list, principle VI, downloads only) ──> allow-listed HTTPS hosts
                                          phase 2c, git on: its own git socket ──> git proxy
                                            (one repository, its own branch, the token added) ──> github.com
  Core ──control socket (grant and token; never through the sandbox service)──> git proxy
  Core ──control socket (the admission's host list; never through the sandbox service)──> egress proxy
```

A Run without the coding declaration never reaches the lower half: no tool is offered, no session
starts and its context is built as today (INV-COD-01).

## Aggregates

### CodingWorkspace

The files of one thread's coding work.

| Field | Meaning |
|---|---|
| owner | the thread's owner, fixed when the workspace is created; its directory is named by the SHA-256 of the owner's id, as the sandbox's per-account directories are today, so that the sandbox's account drain can remove it |
| thread | the thread it belongs to (one workspace per thread) |
| tree | the working files; mounted at the environment's workspace path, read-write in build mode and read-only in plan mode |
| baseline | the tree as imported; never changed after the import; mounted read-only, for an export and, since tasks T118, beside the tree in a session that can change it |
| state that a Run found (tasks T118) | for each Run that can change the tree: which files differed from the baseline when it began, as digests of their paths and contents, the oldest dropped at 1 MiB; and for the eight newest of these Runs what those files held, up to 2 MiB each. It tells the look before a Run ends what that Run changed itself, what is open since the last Run that completed, and what the change is compared with |
| undo | the previous content of each file the editor changed, for `undo_edit`, bounded per file and over all files; never mounted |
| source digest | SHA-256 of the archive it was imported from, or none for an empty workspace |
| bytes, files | sizes, bounded by the workspace limit |
| created, last used, expires | times; `expires` is `last used` plus the retention |
| repository (phase 2c) | for a workspace cloned from a repository: the repository's id and full name, the session's branch (the operator's prefix and the owner's name for it) and the commit it started from; held by Core (table `coding_workspace_repositories`), never by the sandbox service |

Host layout, outside every guest except as stated:

```text
<CODING_WORKSPACE_ROOT>/<owner-hash>/thread-<thread-hash>/
├── tree/        # the only directory a session mounts
├── baseline/    # mounted read-only, by the export sandbox and by sessions that can change the tree
├── undo/        # host-side only
├── run.json     # host-side only: the state in which each Run found the tree, digests only
├── held-*.json  # host-side only: what the changed files held then, for the eight newest Runs
└── meta.json    # host-side only: the fields above and the index of undo/, no content
```

States: `absent`, `importing`, `ready`, `in use` (a session is live or is being opened on it),
`deleting`. Import, export and delete are refused (409) while it is `in use`. It is deleted when it
expires, when its owner deletes it, when its thread is deleted and by the owner's erasure (principle
II's later deletion step), and never because its record cannot be read.

Rules: INV-COD-03 (the guest does every path operation; the baseline and the undo history are out
of the guest's reach), INV-COD-04 (owner, thread, routes, erasure); in phase 2c, INV-COD-22 (only
the owner binds a repository, through Core, and the binding goes with the workspace).

### WorkspaceSession

One gVisor sandbox with one persistent shell, and since T126 one more for each command that runs in the
background, attached to one workspace for one attempt of one Run.

| Field | Meaning |
|---|---|
| workspace | the CodingWorkspace it mounts (at most one live session of the workspace's own Runs; since T081 an explorer of the Run has one of its own beside it, read-only) |
| explorer | (T081) for an explorer's session: the Run that it explores for, under which it counts in its owner's limit; its key is its own Run's beside the workspace's |
| run, attempt | the Agent Mode Run and its attempt (the ledger epoch that is its lease) |
| mode | `plan` or `build`, from the Run's snapshot (an `approve` Run works in a `build` session, T045) |
| environment | the name of the operator's environment image whose root it mounts read-only |
| network | (phase 2b) `none`, `allowlist` (its own socket of the egress proxy) or `unavailable` (asked for and not given), with the EgressPolicy (below) that it opened with |
| opened, last call | times for the idle and lifetime limits |
| calls | the number of calls it served |
| commands in the background | (T126) at most four that run, each with the Action that started it, its number, its state (`running`, `ended` or `stopped`), its exit code and its time; they are the guest's processes and end with the session |
| kept outputs | (T125) the whole output of a command that was longer than an answer or that outlived its call, a numbered file in the session's own `/tmp`, within its bounds; never on the host and never in the workspace |
| repository's file | (T128) `AGENTS.md`, else `CLAUDE.md`, read once when the session opens and returned with its first call; an explorer's session reads none |
| repository's skills | (T215) the names and what each is for, read once when the session opens from `.claude/skills` and `.agents/skills` and returned with its first call; a skill's text is read at each call of `invoke_skill`; an explorer's session reads none |
| CPU seconds | the CPU time its processes used, measured on the host, against its budget |
| egress | requests forwarded and refused, bytes each way (phase 2b) |
| git | (phase 2c) `none`, `fetch`, `push` or `unavailable` (asked for and not given), with the GitPolicy that it opened with; its git socket's name; requests, refusals, pushes and bytes each way |

States and transitions:

```text
 (none) ──first coding call of an admitted attempt──> starting
 starting ──sandbox and shell up──> ready
 starting ──cannot start──> closed(sandbox_error)            the call is refused; no other runtime
 ready ──call admitted──> busy ──result returned──> ready
 busy ──timeout reached, command still running──> ready      the command keeps running; the result says so, and the first
                                                            call after its end tells the end (INV-COD-40); when
                                                            another command comes first, it goes on in the
                                                            background (INV-COD-46)
 ready | busy ──attempt ends, is superseded or cancelled──> closed(run_ended | attempt_superseded | cancelled)
 ready | busy ──owner under erasure at admission──> closed(erasure)
 ready ──idle limit──> closed(idle)
 ready | busy ──lifetime limit──> closed(lifetime)
 ready | busy ──memory, process, disk or CPU-time limit──> closed(limit)
 ready ──a call's EgressPolicy differs──> closed(network_changed)  the call opens a new session
ready ──a call's GitPolicy differs──> closed(git_changed)          (phase 2c) the same
```

`closed` is final. A newer attempt of the same Run gets a new session; its first call closes the
older one first. Closing kills every process of the sandbox; the workspace stays.

Rules: INV-COD-02 (gVisor only, no network of its own, no credential), INV-COD-05 (one live
session, bound to the attempt), INV-COD-06 (bounded), INV-COD-07 (no replay, atomic and undoable
edits), INV-COD-08 (edit semantics), INV-COD-09 (modes), INV-COD-10 (record), INV-COD-11 (cut-off
calls), PI-16; since T117, INV-COD-40 (an answer's end is its own command's); since T125 to T128,
INV-COD-45 (a long output is kept whole in the session), INV-COD-46 (commands in the background),
INV-COD-47 (what a call is for) and INV-COD-48 (what the repository tells agents); since T260, INV-COD-62 (what is asked
of the service, counted in numbers that name nobody); in phase 2b, INV-COD-14 to INV-COD-17 (the only path out, its destinations, downloads
only with no credential from the guest, bounds and record); since T047, INV-COD-30 (the proxy adds
only Core's credential, for the tunnel's own host, after every check); since T083, INV-COD-31 (the
proxy gives an owner's sessions what they downloaded anonymously and its host made fit to keep, from
memory, after every check); in phase 2c, INV-COD-19 to 21, 23 and 24 (the git path,
what it forwards, the session's branch, the token, bounds and record); since T045, INV-COD-27 (in
approve mode each call but a view waits for its owner's yes); since T081, INV-COD-28 (an explorer
reads its Run's workspace in a read-only session of its own, with no network and no git).

### BilledSession (T242)

The record of one coding session whose time the platform bills: one row of `sandbox_billing_sessions`,
written before the billing service is asked to hold the session's time and read by that service as its
evidence.

| Field | Meaning |
|---|---|
| `session_id` | 32 hex characters that the sandbox service makes; the hold, the reports and the record name the session by it |
| `owner_user_id`, `run_id`, `attempt_id` | whose session, taken from the Run by Core, never from the report |
| `max_seconds` | the time that the hold covers: at most the sandbox's lifetime, 24 hours, or one hour for an explorer |
| `price_version` | the billing service's tariff at the hold; absent until it answered |
| `seen_ms`, `billed_ms` | the time last seen while it ran, and the time billed at its end |
| `terminal_status`, `billing_outcome` | `pending` and `pending`; then `completed` and `billable`, or `failed` and `non_billable_failure` |
| `started_at_us`, `finished_at_us` | when Core recorded it and when its outcome was |
| `confirmed_at_us`, `asked_at_us`, `confirm_asks` | the billing service's yes to settle or release it, and the asking (Core's bookkeeping, no part of the record that is read) |

Lifecycle: `pending` → `completed` (billed for its time) or `failed` (not billed), once. The billed time is
at most `max_seconds`, and at most the time since `started_at_us` (INV-COD-57). A row is never deleted: it is
the evidence of a charge and stays after its owner's account is erased.

### GitAccountLink (phase 2c)

An owner's link to one account on the git host, proved by the host's own sign-in. The git host is
the deployment's one GitHub host: github.com unless the operator names a GHE.com subdomain or a
GitHub Enterprise Server (tasks T072, research D81).

| Field | Meaning |
|---|---|
| owner | the owner who completed the sign-in, fixed by Core from the key that completed it |
| host | the deployment's git host when the link was made (`github.com` in phase 2c; another GitHub host since tasks T072) |
| account id, login | the account's numeric id and its login, as GitHub's `GET /user` gave them |
| linked at | when it was made |

One link per owner and host; a new link replaces the old one. It holds no token: the user token of
the sign-in is revoked as soon as the account is read. Replacing or deleting it, or the owner's
erasure, makes Core close the git sockets of the owner's sessions, which revokes their tokens, and a
CredentialRevocation keeps that closing on record until the git proxy confirms it. Rules: INV-COD-22,
INV-COD-59.
A link and a workspace's binding count only while their host is the deployment's: after the
operator changes the host, the earlier ones stay unused, and the owner's delete removes their links
on every host (INV-COD-26).

A pull request that Core opens from a workspace's branch at the owner's request (tasks T074) needs
the link, the binding and the account's write access, and leaves no row: GitHub keeps it, and its
token lives for the request alone (INV-COD-25; contracts/git-push.md, section 10).

### ContextCondensation

One recorded change to what a coding Run's model calls see (built in phase 3). The thread itself
never changes; a summary is added to it as a message, and every change is an event of the Run's
attempt, so it needs no table of its own
([contracts/context-condensation.md](contracts/context-condensation.md)).

| Field | Meaning |
|---|---|
| kind | `mask` (old tool outputs replaced by placeholders up to a boundary), `summary` (the middle of the history replaced by one summary message) or `truncation` (old whole exchanges left out when no summary was made, or the context is still over its budget after it) |
| run, attempt, turn | where it was made |
| boundary | the id of the last message that it covers |
| summary message | for `summary`: the id of the thread message that holds the summary, behind whose words the platform names the files that the editor was asked to change (tasks T224) |
| digest | for `summary`: SHA-256 of the summary's content, in the event's evidence digest |
| tokens before, tokens after | the measured or estimated prompt size before and after |
| usage attempt | for `summary`: the accounted inference attempt that produced it |

Beside it, the message that holds a turn's calls keeps in its metadata what the model wrote beside
them and which step of the Run the turn was (`coding_note`, `{"text": <the words>, "step": <a whole
number above 0>}`, each of the two only when there is one; tasks T108 and T114): both are the
turn's, no change to what a call sees, and have no event. Beside the step, `"went_on"` lists the replies
right before the turn of which nothing was kept and that did not end the Run, each as its step and the reason
(`[[4, "cut_off"]]`; tasks T116, and since T150 `unread_call` too), when there were any. The line with the steps that are left (tasks
T112) is stored nowhere, nor is the message that says why such a reply did not end the Run. Every context
makes them again from the turn that follows, so they stand in the Run's later calls where they first
stood (tasks T114). The budget that the line counts
against is the `turn_budget` of the attempt's session event ([014](../014-agent-harness/data-model.md)).

The tool message whose call opened a session keeps what the repository tells agents, when the thread was
not told that text before (`coding_guide`, `{"file": "AGENTS.md", "text": <what the model is sent>,
"truncated": <whether the file goes on>, "sha256": <the text's digest>}`; tasks T128). The key is the
engine's: a client's message that carries it is refused with 422, and a row with a sender brings none.
It goes with its message, so it is deleted with the thread and with the owner's erasure.

What a coding Run asked outside its session stands in the thread as its model reads it: between two tags,
with the words that others wrote it (tasks T142). Beside such a tool message the engine keeps
`coding_outside`, which holds none of those words, and of the call only an address:

| Field | Meaning |
|---|---|
| `operation` | `web_search`, `web_read`, `web_scroll`, `web_find` or `mcp_call` |
| `server`, `name` | for `mcp_call`: the server and its tool as the owner and the server call them |
| `start`, `chars` | where in the message the text of others begins and how long it is, in characters, so that a person can be shown it alone; missing when nothing came back |
| `url` | when a call about a page brought something: the address at which the page was opened, spelled as it was found |
| `found` | when a web tool brought something: from where on the text can name an address for a later page. That is behind the words that the model asked with, where the answer repeats them |

The key is the engine's like `coding_guide`: a client's message that carries it is refused with 422, and a
row with a sender brings none.

Two further keys of a tool message are the engine's in the same way, and go with their message. `coding_skills`
(T216) is the list of the repository's skills that came with the result, when the thread was not told that list
before: `{"skills": [{"name": ..., "description": ...}], "sha256": <the list's digest>}`. `coding_tasks` (T217)
is the task list that the call wrote: `[{"title": ..., "status": "todo"|"in_progress"|"done", "notes": ...}]`,
the notes only where there are any.

Rules: INV-COD-12 (the system message, the thread's first user message, the Run's own request and
whole tool exchanges always stay; nothing stored is edited), INV-COD-35 (the words beside a call go
back to the model with it), INV-COD-38 (the newest result ends with the steps that are left, from the
middle of the budget on, and goes on to say so in the Run's later calls), INV-COD-39 (a reply that was
cut off or whose call could not be read does not end the Run, and the model is told why), INV-COD-37 and INV-RUN-08
(between two condensations a context only grows at its end, so a prompt cache can serve each call from
the one before), INV-COD-13 (a summary is trusted only
when an event of this kind records it with a matching digest; it is accounted; exhaustion ends the
Run with `context_exhausted`).

### NetworkCredential (T047)

An owner's secret for one exact host name, which the egress proxy adds to the requests that a
session of the owner's Run makes to that host ([contracts/network-credentials.md](contracts/network-credentials.md)).
It is a row of the platform's credentials table, which holds the owner's provider keys and git links
too, so the aggregate adds no table and no column.

| Field | Meaning |
|---|---|
| owner | the owner who stored it, with their own key; no other owner reads, replaces or deletes it |
| id | `ncr_` and 40 hexadecimal digits of the SHA-256 of the owner and the host, so that there is at most one for the pair |
| kind | the table's kind, `network` |
| payload | encrypted with the platform's credential key, never returned: the host, the credential's kind (`bearer`, `basic` or `header`), the user name (`basic`) or the header name (`header`) and the secret |
| created, updated | when it was stored and last replaced; what an owner is shown beside the host, the kind and the user name or header name |

At most `CODING_EGRESS_CREDENTIALS` of the kind `network` for an owner (0 switches the feature
off); a replacement is not counted again. A credential is read only by Core, for the hosts that a
Run's snapshot names, and handed only to the egress proxy, which keeps it in memory for the
session's life; the sandbox service, the guest and the model never hold it. Replacing or deleting
it, or erasing the owner, makes the proxy forget it at once, a CredentialRevocation keeps that on
record until the proxy confirms it, and the erasure's later step deletes the rows. Rules: INV-COD-29;
the proxy's side is INV-COD-30.

### CredentialRevocation (T253)

What a proxy still has to be told of access that its owner took away: the egress proxy that it drops a
network credential, or the git proxy that it closes an owner's sockets, which revokes their tokens.
Core writes it in the transaction of the change itself, so there is no change without it.

| Field | Meaning |
|---|---|
| id | `crev_` and 32 hexadecimal digits; the only name that a log line gives it |
| kind | `egress_credential` (one host of the owner), `egress_owner` (every host, at an erasure) or `git_owner` (every git socket of the owner) |
| owner hash | the SHA-256 of the owner's id, the name under which the proxies know an owner; never the id |
| host | the host of an `egress_credential`; empty for the other two |
| state | `pending`, then `confirmed`; it never goes back |
| attempts, last error | how often the proxy was asked, and the reason that the last try gave: `proxy_missing` (no control socket while the feature is on), `proxy_unreachable`, `proxy_refused` or `unexpected_error` |
| times | created, updated, when it is due next, and when it was confirmed |

It is asked for at once, three times at most, and then by the program
`daemons/reconcile_coding_revocations.py`, which the API's container runs beside the API: a pass every
15 seconds, at most a hundred due records in each, the next try after 15 seconds and then after twice as
long each time, at most 15 minutes. A confirmed record is deleted a day later, and an account's records
with its erasure, which waits until none of them is pending. A pending record is never deleted. It holds
no credential, no token and no header. Rules: INV-COD-59.

## Value objects

- **PermissionMode**: `plan` (the workspace is mounted read-only and `file_editor` offers `view`
  only), `build` (everything) or, since T045, `approve` (build mode's tools in a build session,
  each call but a `view` waiting for its owner's yes while the Run is `action_required`;
  contracts/coding-tools.md, section 7). The mode is part of the Run's snapshot and never widened
  by a request.
- **Approval** (T045): the state of an approve-mode call, kept as `approval` in its Action's result
  beside the facts: `required` while it waits, then `approved`, `declined` or `expired`. A declined
  call's Action ends `cancelled` and an undecided one's `expired`, each with the outcome of the same
  name; neither reaches the sandbox.
- **SteeringMessage** (T079): the owner's message to a working coding Run (`steer_` and 24
  hexadecimal digits, the text, when it was sent). At most eight wait for a Run, each of at most
  8,192 characters, in a Redis list under the owner's id and the Run's
  (`coding:steering:{owner}:{run}`) that expires an hour after its last message and that the
  owner's erasure removes. A turn boundary turns each into a `user` message of the Run's thread
  with the Run's id and `meta_data.coding_steering.id`; one that no boundary took in before the Run
  ended is dropped (contracts/coding-tools.md, section 8). Only the engine writes a `user` message
  with a Run's id, so no client's message looks like one.
- **FrameBuffer** (T080): the frames of a coding Run that keeps running when its stream closes, in
  a Redis stream under the owner's id and the Run's (`coding:frames:{owner}:{run}`): a start entry
  whose id names the stream's start in milliseconds, then each frame's text under its number
  (`<start>-<n>`), and an end mark after the Run's last frame. It holds the newest 8 MiB of frames
  (a frame over 1 MiB as a `coding_stream` note of its size), expires an hour after its last frame
  and ten minutes after its end mark, is replaced by a new stream of the Run, and is removed by the
  owner's erasure (contracts/coding-tools.md, section 9). It is not a table, and no log keeps a
  frame.
- **ExplorerBinding** (T081): `coding_explorer` in an explorer Run's metadata, which only the engine
  writes (INV-AUT-03): the Run that it explores for, the explore call's Action and the explorer's
  number. Core's admission reads it to give the explorer's calls a read-only session on that Run's
  workspace while the call is open; an entry that is not valid binds the Run to nothing, so its
  calls are refused (contracts/coding-tools.md, section 10).
- **WorkCheck** (tasks T118, T119, T233): what the sandbox found out about the change before a Run ends, bounded
  and cleaned by the service before Core reads it: whether anything is changed and whether this Run changed it,
  whether only documents, how many files, the new files of code or of test settings that a `.gitignore` leaves out
  (at most fifty) and, for the one reading of the change, the new files, the leftovers among them and the change
  itself (at most 80,000 characters). Core tells the owner the left-out files below the reply and says nothing else
  of it (`services/coding_check.py`). The record keeps that the look was made and that the change was read, never a
  file's name, a command or output (INV-COD-10); a record of an earlier release may also say whether the platform's
  test run passed ([contracts/work-check.md](contracts/work-check.md), section 5).
- **OutsideCall** (tasks T141 to T143): what a coding Run asks of the platform's web tools or of an MCP
  server, checked before anybody is shown it or asked about it: the operation, what the call names (`query`,
  at most 400 characters; `url`, at most 2,048, one that the owner, a search or a page named, spelled as it
  stood there; `page`; or `server`, `name` and `arguments`), whose words its answer will hold, and the
  refusal when it is not to be made. It reads nothing from the sandbox and sends it nothing. Its answer is a
  marked text and the place of others' words in it
  ([contracts/coding-tools.md](contracts/coding-tools.md), section 13).
- **EnvironmentImage**: a name, a prepared read-only root filesystem, the guest path where the
  workspace is mounted (default `/workspace`) and what the toolset contains. Only the operator's
  allow-list (`CODING_ENVIRONMENTS`) names them; nothing is pulled at run time.
- **EgressPolicy** (phase 2b): `{"network": "none"}`, or `{"network": "allowlist", "hosts": [...]}`
  with the session's host list: the operator's default list less the operator's deny list, plus the
  hosts of the operator's private origins less the deny list (tasks T058), plus at most
  `CODING_EGRESS_MAX_OWNER_HOSTS` (20) exact names of the owner less the deny list; when the list
  holds private origins, `"private": [...]` names them, and only them. Core builds it at each
  admission from the Run's snapshot and the operator's settings as they are then
  (`egress/policy.py`, `session_policy`), never from a request or the model, and then opens the
  attempt's socket of the egress proxy for exactly that list and those marks
  (`services/coding_egress.py`, tasks T059): the answer to the sandbox service adds the socket's
  name, never the marks, or says `unavailable` when no socket could be opened. When the Run's
  snapshot names hosts for the owner's credentials (T047), the policy also names those that are
  still on the list and not denied, `"credentials": [...]`, and Core hands the proxy their values
  with its open request; the answer to the sandbox service never names them. The bounds (requests per minute, open connections, bytes each way, time
  per request) are the proxy's settings, the same for every session
  ([contracts/egress-and-abuse.md](contracts/egress-and-abuse.md)).
- **GitPolicy** (phase 2c): `{"git": "none"}`, or `{"git": "fetch"}` or `{"git": "push"}` with the
  repository's full name, the session's branch and the git socket's name. Core computes it at each
  admission from the Run's snapshot, the operator's settings, the workspace's binding and the
  owner's link, never from a request or the model, and answers it to the sandbox service without
  any token ([contracts/git-push.md](contracts/git-push.md), section 3).
- **SessionCredential** (T047): the one header that the egress proxy holds for a session's requests
  to one host: the host, the header's lower-case name and its whole value (`Bearer ...`, `Basic ...`
  or the owner's), built by Core from a stored credential and checked again by the proxy. It lives
  in the proxy's memory for the session's life, shows in no representation, log line or error, and
  is forgotten when its owner replaces, deletes or erases it (INV-COD-59).
- **CachedAnswer** (T083): one answer to an anonymous download that the egress proxy keeps in memory
  for one owner's sessions: the owner's hash, the host, the request target and the request's
  `Accept` and `Accept-Encoding` (its key); the headers of the host's answer that are kept (type,
  encoding, language, disposition, `ETag`, `Last-Modified`, `Date`, `Expires`, `Cache-Control` and
  `Vary`, never a cookie); the body; when it was stored, when it expires (the host's lifetime, an
  hour at most) and the `Age` that the host gave it; and its cost, the body and 1 KiB. It is
  never written to a file, and is dropped when it expires, when the cache needs the room, when the
  proxy stops or when its owner is erased.
- **GitGrant** (phase 2c): what Core hands the git proxy for one session or one clone, on the
  proxy's control socket only: the repository's id and full name, the branch, `fetch` or `push`, the
  token and its expiry. Never stored, logged or sent anywhere else (INV-COD-23).
- **ToolCallOutcome**: `ok` (a command's non-zero exit code is still `ok`: it is the command's
  result), `refused` (a fixed text: outside the workspace, plan mode, not unique, a fifth command in
  the background, a page at an address that the model made up, and so on),
  `running` (returned while its command goes on), `failed` (the session failed; fixed text) and
  `unknown` (the worker was lost; closed by the harness, INV-HRN-09).
- **CompletionRequest** (in `accounting`): the validated and normalised route request: model,
  messages as text, tools, tool choice, completion budget, stream, include usage, reasoning effort,
  stop sequences, and the names of the parameters accepted and not applied.
- **ManagedModelCard** (in `accounting`): an entry of the managed registry: family, completion cap,
  context window (from the maintainer's data or, until it gives one, the provider's documentation
  or a live check), public, vision, tools, reasoning effort (the default, and since commit 421067f
  `supported_reasoning_efforts`, the values it takes, listed for Kimi K3 and K3.1 alone; spec.md, FR-113)
  and `stop` support.
- **ModelLimits** (in `accounting`): the context window and the completion cap of a model outside the
  managed registry: the window from its deployment's record (`max_model_len`) when it has one, else
  from the operator's map (`MODEL_LIMITS`); the cap from that map, else 4,096. The route lists and
  caps by them, a coding Run asks for the cap when the Assistant leaves the maximum on Auto, and
  condensation takes the window; a model with no window anywhere gets
  `CODING_DEFAULT_CONTEXT_WINDOW` ([contracts/clients-and-self-hosting.md](contracts/clients-and-self-hosting.md), section 4).
- **InFlightSlot** (in `accounting`): one of an owner's completions in flight, a Redis counter with
  an expiry so that a crashed process cannot hold a slot for ever.

## Ledger vocabulary

The coding events are built (phase 2a, `harness/vocabulary.py`; `coding_call_finished` also keeps
the call's `turn`), with their network details since phase 2b and their git details and
`coding_push_finished` since phase 2c, and the context events since phase 3.
Every event is an ordinary event of the Run's attempt (INV-LED-01 to INV-LED-08 and INV-HRN-10
apply), written in the transaction that makes the step, with details from the ledger's allow-list
only. New detail keys: `operation`, `outcome`, `exit_code`, `output_chars`, `truncated`,
`duration_ms`, `mode`, `environment`, `calls`, `cpu_seconds`, `boundary_message_id`,
`summary_message_id`, `tokens_before`, `tokens_after`, `usage_attempt_id`; since phase 2b,
`network`, `egress_requests`, `egress_refused`, `egress_bytes_in` and `egress_bytes_out`; since
phase 2c, `git`, `git_requests`, `git_refused`, `git_pushes`, `git_bytes_in`, `git_bytes_out`,
`refusal_code`, `old_commit`, `new_commit` and `pack_bytes`; since T079, `steering_messages`; since T122,
`together`.

| Event type | Written when | Details |
|---|---|---|
| `coding_session_opened` | a session reaches `ready` | `mode`, `environment`; since phase 2b `network` (`none`, `allowlist` or `unavailable`) |
| `coding_session_closed` | a session closes | `reason_code` (below), `calls`, `duration_ms`, `cpu_seconds`; since phase 2b `network`, and, for a session that had the proxy's socket, `egress_requests`, `egress_refused`, `egress_bytes_in`, `egress_bytes_out` |
| `coding_call_finished` | a coding Action reaches a terminal status | `tool_name`, `operation`, `outcome`, `exit_code`, `output_chars`, `truncated`, `duration_ms`; since T122 `together`, how many calls ran at the same time as one group, for each call of a group |
| `coding_push_finished` (phase 2c) | Core reads, at the end of a coding call, a push that the session made during it; one event per push, with the call's Action | `outcome` (`pushed`, `refused`, `rejected`, `failed`: the host's answer was unreadable or, since T082, lost, so the push's result is unknown), `refusal_code` when refused, `old_commit`, `new_commit` (40 hexadecimal digits each), `pack_bytes`, `duration_ms` |
| `coding_call_decided` (T045) | the owner decides an approve-mode call that waits, in the decision's transaction, with the call's Action | `tool_name`, `outcome` (`approved` or `declined`), `operation` |
| `coding_steering_taken` (T079) | a turn boundary takes in the owner's waiting messages, in the transaction that writes them to the thread | `turn`, `steering_messages` (how many) |
| `coding_explore_finished` (T081) | an explore call's Action reaches a terminal status, written by the engine | `turn`, `outcome` (`ok`, `refused` or `failed`), `explorers` (how many started), `explorers_completed`, `duration_ms` |
| `context_masked` | a mask boundary moves | `boundary_message_id`, `tokens_before`, `tokens_after`, `turn` |
| `context_truncated` | whole old exchanges are left out (no summary was made, or the context is still over its budget after it) | `boundary_message_id`, `tokens_before`, `tokens_after`, `turn` |
| `context_summarised` | a summary is stored, in the same transaction | `summary_message_id`, `boundary_message_id`, `tokens_before`, `tokens_after`, `turn`, and `usage_attempt_id` where the Run's calls are accounted; the digest is the event's evidence digest |

New reason codes: for `coding_session_closed`, `run_ended`, `attempt_superseded`, `cancelled`,
`idle`, `lifetime`, `limit`, `sandbox_error`, `erasure`, since phase 2b `network_changed`, and in phase 2c `git_changed`; for the Run, `context_exhausted` and, since tasks
T116, `reply_cut_off` (each an `agent_run_failed` of spec 014 with that code), and since tasks T119
`unverified`, for a Run whose work the project's own tests did not bear out (INV-COD-42; no Run ends so since
T228), and since tasks T149
`reply_broken`, for a Run whose last reply did not arrive whole (INV-COD-36) or held a call that could not be
read (INV-COD-39), and since tasks T164 `reply_withheld`, `model_away` and `billing_away`, for a Run whose last call
met a provider that held the reply back, a model's service that gave none, or a fault of the platform's own
billing service (INV-COD-36), and since tasks T168 `check_unavailable`, for a Run whose tests the platform itself
could not run (none since T228), and since tasks T219 `looping`, for a Run that went in circles (INV-COD-54). `operation` is one
of `command`, `input`, `reset`,
`view`, `create`, `str_replace`, `insert`, `undo_edit`, and since T119, for the platform's own two calls
before a Run may end, `plan` (the Action `coding.check`: what was changed) and `check` (a `terminal` call of
the platform's: since T222 the one reading of a change, which runs nothing and has no exit code; in records of
releases before T233 also the run of the project's tests, whose exit code is 0 when the check passed and 1 when
it did not), and
since T141, for what a Run asks outside its session, `web_search`, `web_read`, `web_scroll`, `web_find` and
`mcp_call`, which have no exit code; and since T216 and T217 `skill` and `tasks`, for `invoke_skill` and
`task_tracker` (`harness/vocabulary.py`, `CODING_ENGINE_OPERATIONS`), which change nothing in the workspace and
wait for no yes. No event holds a command, a path, file
content, output, a summary's text, an error text, a host name or the name of a repository or a
branch; the proxy's log lines (phase 2b) hold the host but never a path, a query, a header value or
a body, and the git proxy's (phase 2c) the repository's id and the commit ids but never a token, a
path, a name or a body. In phase 2c `coding_session_opened` also holds `git` and
`coding_session_closed` the git totals.

## What the client is told

- Through the route: OpenAI objects and error objects with fixed texts (contracts/chat-completions.md),
  and since T048 OpenAI's Response objects and stream events, whose failure after the stream began is
  one `response.failed` event with the same fixed texts (contracts/responses-api.md); no response is
  kept, so nothing is read back later. Since T076 Anthropic's Message objects, stream events and
  error objects, with the same fixed texts, each naming its field, and a failure after the stream
  began as one `error` event (contracts/anthropic-messages.md).
- In a coding Run's stream (phase 2a): for each coding call, `coding_call`, then `coding_output` or
  `coding_edit`, then `coding_result`, with output and diffs capped like the model's view, sent only
  to the stream of the request that drives the Run and never stored or logged; the SDK maps them to
  typed events (INV-COD-18, contracts/clients-and-self-hosting.md, section 3). In approve mode
  (T045) a call that waits sends `coding_approval` after its `coding_call`, with what it would do,
  capped the same way, and how long it waits; a call that did not run ends with a `coding_result`
  whose outcome is `declined` or `expired`. Since T126 to T128 a call and a call that waits say what the
  model says that it is for and which command in the background it is about, and a result says which
  commands run there and how one ended, whether the session is new, and which file of the repository the
  model was given, by its name and size. Since T141 a call that asks outside the session sends the same
  frames, with its words, its address and page, or the server, the tool and all the arguments of a call to
  an MCP server. Since T079 a turn boundary that took in the owner's
  messages sends `coding_steering` with their ids (`status: taken`), and a Run that ended before it
  took some in names them the same way (`status: left`). Closing the stream
  cancels the Run, as for every Run (research E31); a client that comes back reads the tool
  messages and the harness progress, and nothing is replayed. Since T080 a coding Run that its
  owner streams with `keep_running` goes on instead: its frames carry ids, and the owner follows
  them from its buffer after the last one read, told by `coding_stream` notes what is gone and why
  a quiet stream stopped. Since T081 an explore call sends `coding_explore` frames: its start, each
  explorer's start, commands, views and end, and its own end, never a task or a report.
- In a coding Run: each tool result is the text that the model sees (a capped command output, a
  numbered excerpt of a file, or a fixed refusal); a Run that cannot continue ends with a fixed text
  and its reason code, as every Agent Mode Run does (INV-HRN-05). Before a Run that changed its workspace ends,
  the platform may add one line below its last reply, the new files that a download of the work would leave out
  ([contracts/work-check.md](contracts/work-check.md), section 4).
- Through the workspace routes: sizes and times only; the content leaves only as an exported file of
  the owner.

## Settings (names and defaults as built)

| Setting | Default | Contract |
|---|---|---|
| `OPENAI_COMPAT_ENABLED` | `false` | chat-completions |
| `ANTHROPIC_COMPAT_ENABLED` (T076) | `false` | anthropic-messages |
| `OPENAI_COMPAT_MAX_BODY_BYTES` | 4 MiB | chat-completions |
| `OPENAI_COMPAT_MAX_MESSAGES` | 4,096 | chat-completions |
| `OPENAI_COMPAT_MAX_TOOLS` | 128 | chat-completions |
| `OPENAI_COMPAT_MAX_IN_FLIGHT` | 8 per owner | chat-completions |
| `OPENAI_COMPAT_KEEPALIVE_SECONDS` | 15 | chat-completions |
| `OPENAI_COMPAT_SLOT_SECONDS` | 3,600 (how long a slot that was never given back holds) | chat-completions |
| `OPENAI_COMPAT_SOURCES` | `managed` (`local`, the deployment's own open models, is opt-in for self-hosted deployments) | chat-completions, clients-and-self-hosting |
| `MODEL_LIMITS` | empty (a JSON map from a model name to its window and completion cap) | clients-and-self-hosting |
| `CODING_ENVIRONMENTS` | the coding toolset only | workspace-session |
| `CODING_WORKSPACE_ROOT`, `CODING_WORKSPACE_BYTES`, `CODING_WORKSPACE_RETENTION_SECONDS` | `/app/coding_workspaces` (the named volume `coding_workspaces` in the shipped compose files), 1 GiB, 72 hours | workspace-session |
| `CODING_SESSION_IDLE_SECONDS`, `CODING_SESSION_LIFETIME_SECONDS` | 600, 14,400 | workspace-session |
| `CODING_SESSION_MEMORY_BYTES`, `CODING_SESSION_PROCESSES`, `CODING_SESSION_TMP_BYTES` | 2 GiB, 256, 512 MiB | workspace-session |
| `CODING_SESSIONS_PER_OWNER` | 2 | workspace-session |
| `CODING_SESSIONS_TOTAL`, `CODING_WORKSPACES_PER_OWNER` | 8 sessions in all (explorers' and the ones being opened included), 10 workspaces for an owner | workspace-session (T087) |
| `CODING_SESSION_CPUS`, `CODING_SESSION_CPU_SECONDS` | 2, 7,200 | workspace-session |
| `SANDBOX_BILLING_TRANSPORT_ENABLED` (T243) | off; only `true` bills session time; read by the API | sandbox-billing |
| `SANDBOX_BILLING_BRIDGE_URL`, `SANDBOX_BILLING_BRIDGE_SECRET_FILE`, `SANDBOX_BILLING_ALLOW_DEV_HTTP` (T243) | none, none, `false` (an HTTPS origin and a file of 64 hex characters of its own; read by the API) | sandbox-billing |
| `CODING_CALLS_TOGETHER` (T122) | 4 (how many calls of one reply that only read run at the same time, 1 to 8, where 1 runs each alone; read by the API) | coding-tools |
| `CODING_EGRESS_ENABLED`, `CODING_EGRESS_OWNERS`, `CODING_EGRESS_DENIED_OWNERS` | `false`, nobody, nobody | egress-and-abuse |
| `CODING_EGRESS_DEFAULT_HOSTS`, `CODING_EGRESS_DENIED_HOSTS`, `CODING_EGRESS_MAX_OWNER_HOSTS` | registries and git hosts, none, 20 | egress-and-abuse |
| `CODING_EGRESS_REQUESTS_PER_MINUTE`, `CODING_EGRESS_MAX_CONNECTIONS` | 600, 16 | egress-and-abuse |
| `CODING_EGRESS_BYTES_IN`, `CODING_EGRESS_BYTES_OUT`, `CODING_EGRESS_REQUEST_SECONDS` | 2 GiB, 64 MiB, 300 | egress-and-abuse |
| `CODING_EGRESS_CA_CERT_FILE`, `CODING_EGRESS_CA_KEY_FILE` | the proxy's own CA, which it creates in its volume `coding_egress_ca` (an operator's own: both or neither) | egress-and-abuse |
| `CODING_EGRESS_RUN_DIR` | `/run/coding-egress` (the volume `coding_egress`) | egress-and-abuse |
| `CODING_EGRESS_CONTROL_DIR` | `/run/coding-egress-control` (the volume `coding_egress_control`, the API and the proxy only) | egress-and-abuse |
| `CODING_EGRESS_PRIVATE_ORIGINS`, `CODING_EGRESS_PRIVATE_CA_FILE` (T058) | none (a JSON map of exact HTTPS origins to networks inside the private and shared ranges, read by the API and the proxy), none (the operator's CA for those origins only, a PEM file in the proxy's container) | egress-and-abuse |
| `CODING_EGRESS_CREDENTIALS` (T047) | 0 (the most network credentials one owner may store, held between 0, which switches them off, and 50; read by the API) | network-credentials |
| `CODING_EGRESS_CACHE_MB` (T083) | 0 (the size of the proxy's cache of anonymous downloads in whole megabytes, 0 to 4,096, where 0 keeps nothing; read by the proxy only) | egress-and-abuse |
| `CODING_GIT_ENABLED`, `CODING_GIT_OWNERS`, `CODING_GIT_DENIED_OWNERS` (phase 2c) | `false`, nobody, nobody | git-push |
| `CODING_GIT_BRANCH_PREFIX`, `CODING_GIT_AUTHOR_NAME`, `CODING_GIT_AUTHOR_EMAIL` (phase 2c) | `projectdavid/`, none, none (both needed when git is on) | git-push |
| `CODING_GIT_GITHUB_APP_ID`, `CODING_GIT_GITHUB_APP_SLUG`, `CODING_GIT_GITHUB_CLIENT_ID`, `CODING_GIT_GITHUB_PRIVATE_KEY_FILE`, `CODING_GIT_GITHUB_CLIENT_SECRET_FILE` (phase 2c) | none (the operator's app; read by the API only) | git-push |
| `CODING_GIT_REQUESTS_PER_MINUTE`, `CODING_GIT_MAX_CONNECTIONS`, `CODING_GIT_BYTES_IN` (phase 2c) | 120, 4, 2 GiB | git-push |
| `CODING_GIT_PUSH_BYTES`, `CODING_GIT_PUSHES_PER_SESSION`, `CODING_GIT_REQUEST_SECONDS`, `CODING_GIT_CLONE_SECONDS` (phase 2c) | 64 MiB, 60, 300, 300 | git-push |
| `CODING_GIT_LINK_SECONDS`, `CODING_GIT_TOKEN_REFRESH_SECONDS` (phase 2c) | 600, 1,800 | git-push |
| `CODING_GIT_GITHUB_URL`, `CODING_GIT_GITHUB_NETWORKS`, `CODING_GIT_GITHUB_CA_FILE` (T072) | `https://github.com`, none, none (a GHE.com subdomain or a GitHub Enterprise Server as an exact HTTPS origin; a server's networks inside the private and shared ranges and its CA file; read by the API and the git proxy) | git-push |
| `CODING_GIT_CONTROL_DIR`, `CODING_GIT_RUN_DIR` (phase 2c) | `/run/coding-git-control` (the volume `coding_git_control`), `/run/coding-git` (the volume `coding_git`) | git-push |
| `CODING_CALL_TIMEOUT_SECONDS` (default, maximum), `CODING_NO_OUTPUT_SECONDS` | 120 and 600, 30 (the silent time ends only a call that gives no timeout of its own) | coding-tools |
| `CODING_MAX_OUTPUT_CHARS`, `CODING_MAX_EDIT_BYTES`, `CODING_UNDO_DEPTH` | 30,000, 1 MiB, 10 per file (1,000 changes and 64 MiB over all files are fixed) | coding-tools |
| `CODING_APPROVAL_SECONDS` (T045) | 600 (held between 10 and 3,600) | coding-tools |
| `CODING_GUIDE_CHARS` (T128) | 16,000 (0 to 64,000; 0 reads none): how much of the repository's `AGENTS.md` or `CLAUDE.md` the model is told; read by the API | coding-tools |
| `CODING_SKILLS_CHARS` (T216) | 8,000 (0 to 32,000; 0 tells of none and offers no `invoke_skill`): how much of a call's context the list of the repository's skills takes; read by the API | coding-tools |
| `CODING_KEPT_RUNS_PER_OWNER` (T239) | 8 (a value that is no positive integer leaves it): how many Runs of one owner keep running at once after their streams closed; read by the API | coding-tools |
| `CODING_EXPLORERS`, `CODING_EXPLORER_SECONDS` (T081) | 3 (held between 0, which switches explorers off, and 8), 600 (held between 60 and 3,600) | coding-tools |
| `CODING_CONDENSE_AT`, `CODING_CONDENSE_TARGET`, `CODING_KEEP_RECENT_EXCHANGES`, `CODING_SUMMARY_MAX_TOKENS` | 0.8, 0.5, 10, 4,096 | context-condensation |
| `CODING_CONDENSE_WINDOW` (T223) | 400,000 tokens (100,000 to 10,000,000): the most that a context is condensed to, whatever its model's window; read by the API | context-condensation |
| `CODING_REVIEW` (T222, T236) | off; `1`, `true`, `on` or `yes` switches on the one reading of a change before its Run ends; read by the API | work-check |
| `CODING_DEFAULT_CONTEXT_WINDOW` | 32,768 | context-condensation |

## Tables of phase 2c

The first tables of the context `coding`, in the ORM package
(`packages/orm/src/projectdavid_orm/projectdavid_orm/coding_git.py`, the models `CodingGitLink` and
`CodingWorkspaceRepository`) with the migration `b823c6d0a89a`, because a link and a binding must be
facts that Core holds and that neither the sandbox service nor a client can change (research D52).
Each foreign key deletes its rows with the owner or the thread, and Core deletes them itself as
well, in the erasure's transaction and with the thread, so that a database that does not enforce
foreign keys keeps no row either. It does so whether git is on or off, once its image pins an ORM
release with the tables (1.26.0 since 2026-12-22, T073):

| Table | Columns | Keys and deletion |
|---|---|---|
| `coding_git_links` | `id`, `owner_id`, `host`, `account_id`, `login`, `linked_at` | unique (`owner_id`, `host`); deleted with the owner (the erasure's later step) and by the owner |
| `coding_workspace_repositories` | `thread_id`, `owner_id`, `host`, `repository_id`, `full_name`, `branch`, `base_commit`, `created_at` | key `thread_id`; deleted with the thread, with the workspace (expiry, the owner's delete, a replacing `PUT`) and with the owner |

No column holds a token or a secret. A read of either answers another owner like a missing row
(principle I).

## Table of withdrawn access (T253)

`coding_credential_revocations` (migration `c4f8a2d19e05`, table metadata in
`services/coding_revocations.py`, so that it needs no release of the ORM package) holds one row for each
CredentialRevocation: key `id`, with one index for the rows that are due (`status`,
`next_attempt_at_us`, `id`) and one for an owner's (`owner_hash`, `status`). Check constraints keep the
kind, the status and the count of attempts to what the aggregate allows. It has no foreign key to the
account, because it holds only the hash; the erasure deletes the rows itself, in its own transaction.

## Table of sandbox time billing (T242)

`sandbox_billing_sessions` (migration `f7b2c4d9e1a3`, table metadata in
`services/sandbox_billing_service.py`, as `tool_invocation_attempts` is defined) holds one row for each
billed session: key `session_id`, with indexes for the pending rows, the unconfirmed outcomes and an
owner's sessions. Check constraints keep the amounts non-negative and the outcome consistent with the
billed time. The downgrade refuses to drop rows, which are evidence of charges.

## Process invariants

- **PI-16** (spans `coding`, `harness`, `sandbox`): a coding command runs only while its Run's
  attempt is current, inside the sandbox made for that attempt, and has no effect after the attempt
  ends.
- **PI-20** (T079; spans `coding`, `runs`, `harness`, `ledger`, `identity`): only the owner of a
  coding Run that has not ended sends it messages, a bounded number that wait a bounded time and
  that erasure removes; the Run takes them in only at a turn boundary, after every tool result of
  the turn and before its next model call, written with their record by the attempt that holds the
  Run; the owner's stream is told which it took in and which it did not, and none becomes the task
  or the Run's own request to the condensation.
- **PI-21** (T080; spans `coding`, `runs`, `harness`, `identity`): only a coding Run that its owner
  streams may be asked to keep running when its stream closes, and every other Run is cancelled
  when its stream closes; such a Run ends only at its owner's cancel, its own end or a stop of its
  process, and its owner counts as active for erasure until it ends; its frames go to a buffer
  that is bounded, expires, is replaced by a new stream and is removed by the owner's erasure, that
  only the owner follows, and whose follower is told what is gone and why a quiet stream stopped.

## Relationships to other contexts

| Context | Relationship |
|---|---|
| the operator's billing service | where sandbox billing is on (T242): Core holds each session's time before it starts and asks for its settlement or release after, and the service reads Core's record of the session as its evidence; Core states no price and holds no balance |
| identity (002) | the key check (and, on the route, the bearer); the erasure fence at every admission; in phase 2c erasure deletes the owner's git link and revokes their sessions' tokens; since T079 it removes the owner's waiting steering messages, and since T080 the buffers of the owner's coding Runs that keep running, whose tasks hold the owner as active until they end; since T047 its quarantine tells the egress proxy to forget the owner's network credentials and its later step deletes them with the owner's other credentials, since 2026-12-29 only once both proxies have confirmed what was taken away (INV-COD-59); since T083 the same forget drops the owner's kept downloads |
| conversation (003) | a workspace belongs to a thread; a summary is a message of it; the metadata key `condensation` is reserved for the engine; a workspace's repository binding is deleted with its thread (phase 2c); the owner's messages that a coding Run took in are `user` messages of its thread with the Run's id (T079) |
| agent (004) | the Assistant declares `coding` with its mode (`plan`, `build` or, since T045, `approve`) and must be in Agent Mode; since T047 it may name the hosts whose requests carry the owner's credential (`credentials`) |
| runs (005) | the Run's snapshot decides; every coding call is an Action, which only the engine writes and which no client's tool runner is given (T045); the steering route of a coding Run (T079); a coding Run that keeps running when its stream closes and the route that follows its stream (T080, PI-21); an explorer is a Run of the same owner bound by engine-owned metadata, and an explore call is the engine's alone to write (T081); PG-01 lives here as the open GAP-53 (PI-19) |
| ledger (006) | the events above, `coding_push_finished` in phase 2c, `coding_call_decided` since T045, `coding_steering_taken` since T079 and `coding_explore_finished` since T081; their detail keys join the allow-list |
| accounting (007) | the route's attempts, from any of its dialects (Chat Completions, the Responses API since T048, INV-INF-15, and Anthropic's Messages API since T076, INV-INF-16); the summary calls of phase 3, under the Run's attempt and the harness's actor that the engine binds to an Agent Mode Run's accounting (INV-INF-02, GAP-54); the context window of each model; the route's sources and the model limits map (INV-INF-13) |
| tooling (009) | `terminal` and `file_editor` join the platform tool names; the egress proxy applies the outbound network policy of principle VI (phase 2b), and the git proxy applies it to the git host (phase 2c), with the policy for an operator's own destination for a GitHub Enterprise Server on the operator's network (T072); since T047 the egress proxy also adds the owner's credential to the requests for a listed host, after the policy has passed them |
| training (010) | the deployment's own models (base models, fine-tuned models, their deployments) are the route's `local` source; the owner check on fine-tuned models (INV-TRN-03) closes PG-02 |
| distribution (011) | the self-host stack: the coding settings in the env example and the workspaces' volume (phase 2a); the egress proxy's service, its network, the sockets' volume and the CA's volume (phase 2b); the git proxy's service, its network, its two volumes and the API's files of the operator's app (phase 2c); `CODING_EGRESS_CREDENTIALS` in the env example (T047); `CODING_EGRESS_CACHE_MB` in the env example and in the proxy's environment in every compose file (T083) |
| sdk (012) | the workspaces client and the directory upload; the four coding events (INV-COD-18); the link methods, `create_from_repository` and `pushes` (phase 2c); the reference CLI and its ACP mode, with `download_diff_bytes` (T044, T046); `CodingApprovalEvent`, `actions.decide_coding_call` and approve mode in the CLI and its ACP mode (T045); `runs.steer`, `CodingSteeringEvent` and steering in the CLI (T079); `keep_running`, `follow_run_stream` and `CodingStreamEvent`, and the CLI and its ACP mode following a lost stream again and cancelling the Run themselves (T080); `CodingExploreEvent`, and explorers in the CLI and its ACP mode (T081); the `network_credentials` client and `--allow-host` and `--credential` in the CLI and its ACP mode (T047) |
| sandbox (013) | the seam gains a session launch kind, environment images and a CPU-time budget; admission by attempt; the session's egress socket (phase 2b); the session's git socket and the clone of a repository in a one-off sandbox (phase 2c); an explorer's read-only session of its own on its Run's workspace, counted under that Run (T081); nothing for network credentials: the admission's answer never names one (T047), and nothing for the egress proxy's cache, which is in its memory (T083) |
| harness (014) | the attempt is the session's lease; closing the attempt closes the session; no replay; a summary message and its event are written in one transaction of the harness, and `context_exhausted` is one of its reason codes (phase 3); the owner's messages that a boundary took in and their event are written in one transaction of the attempt that holds the Run (T079); a coding Run streamed to keep running is not cancelled when its stream closes, and its attempt runs apart from the request (INV-HRN-06 restated, T080) |
