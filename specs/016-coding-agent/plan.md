# Implementation Plan: Coding agent

**Branch**: `016-coding-agent` | **Date**: 2026-12-17 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/016-coding-agent/spec.md`

## Summary

Give Project David a coding agent in four phases, each one pull request into `dev` that is useful
on its own. Phase 1 adds an OpenAI-compatible chat completions route to Core for the managed models,
billed through the managed transport that exists, so that external coding agents (and phase 4's
baseline) can use them. Phase 2 adds two coding tools, `terminal` and `file_editor`, that execute in
a gVisor session sandbox bound to one attempt of an Agent Mode Run, on a workspace that belongs to
the thread, in two pull requests: 2a with no network, and 2b with an allow-listed network for
downloads, reached only through an egress proxy of the platform that applies principle VI's policy
(decided on 2026-12-17, research D17); a third pull request, 2c (decided on 2026-12-19, research
D49, and built the same day), lets a session push its own branch of the repository that its
workspace was cloned from, through a git proxy of the platform that holds a credential the session never sees
([contracts/git-push.md](contracts/git-push.md)). Phase 3 replaces the legacy truncation for coding
Runs with condensation: old tool
outputs masked first, the middle summarised only when needed, the task and whole tool exchanges
always kept. Phase 4 compares Core's coding agent with OpenHands on the same model on a fixed list
of SWE-bench Verified tasks. The agent is Core's own loop and harness ([014](../014-agent-harness/plan.md));
OpenHands is used from outside, never embedded. Client apps (a terminal CLI, a UI, an IDE) drive
the coding agent through the SDK, which gains workspace methods and typed events for the coding
frames of a Run's stream (phase 2a); a self-hosted deployment runs the same agent, and its route may
also serve the open models that the deployment runs itself (phase 1); a reference CLI is a later
phase, and editors come after it through an Agent Client Protocol mode of the same CLI
([contracts/clients-and-self-hosting.md](contracts/clients-and-self-hosting.md)). The design was
written on 2026-12-17; what of it is built is in spec.md's Status, and this plan also records what
changed since (the summary of the pull requests and the project structure below as of `dev` at
`e0e16e4`). The facts, decisions and maintainer items are in [research.md](research.md).

## Technical Context

**Language/Version**: Python 3.11, FastAPI and SQLAlchemy 2 (as Core); the guest helper of a coding
session is Python 3.11 from the environment image

**Primary Dependencies**: none new for Core. Phase 1 reuses the managed transport, the inference
accounting services and Redis; phase 2 reuses the sandbox seam, `runsc` and the Files service, and
adds `ripgrep` to the coding environment image; phase 2b's egress proxy reuses Core's outbound
policy module and the `cryptography` package that Core already depends on (for its certificates);
phase 4's tool has its own environment with the `swebench` package and an OpenHands release (both
MIT), outside Core's dependencies; the SDK needs none new (its directory upload packs with the
standard library and, in a git repository, asks `git` for the file list); the later ACP mode of the
CLI uses the protocol's Python SDK (`agent-client-protocol`, Apache 2.0); phase 2c's git proxy
reuses the egress proxy's wall and Core's outbound policy, and reads packs with a bounded reader of
its own, written with the standard library (research D54)

**Storage**: no table and no column in phases 1 to 2b; phase 2c adds two tables of the context
`coding`, `coding_git_links` and `coding_workspace_repositories`, defined in the ORM package
(`projectdavid_orm/coding_git.py`) with Core's migration `b823c6d0a89a` (research D52). Billed sandbox time
adds `sandbox_billing_sessions` (migration `f7b2c4d9e1a3`) and access that is taken away
`coding_credential_revocations` (migration `c4f8a2d19e05`), both defined in Core, so that neither needs a
release of the ORM package. The route writes inference usage attempts that exist. A
workspace is a directory tree of the sandbox service (tree, baseline, undo history, metadata); a
session is sandbox state; their record is execution ledger events; a summary is a thread message.
The proxy's record is log lines and the session's closing event. The managed model registry (code,
not the database) gains a context window per model. The owner's messages waiting for a Run (T079)
and the frames of a Run that keeps running when its stream closes (T080) are Redis keys under the
owner's key that expire, never a table. An explorer of a coding Run (T081) is an ordinary Run of the
same owner, bound to the Run by metadata that only the engine writes, and its Assistant and thread
are ordinary rows that the engine deletes

**Testing**: pytest in `tests/invariants/` (offline: scripted managed provider and billing service
for phase 1, a scripted model for phases 2 and 3), the real-runtime sandbox suite
(`apps/core/tests/sandbox_isolation/`, CI job `image`) for sessions and, from phase 2b, their
network probes and, from phase 2c, their git probes; the proxies' decisions over tables of
requests, offline, and in phase 2c real git clients through the git proxy to a stand-in host over
TLS, offline; the SDK's tests
(`packages/sdk/tests/`) for the workspace methods and the coding events over scripted routes and a
scripted stream; the platform package's tests (`packages/platform/tests/`) for the self-host stack;
the required kill list, and the Core unit tests

**Target Platform**: the Core API container (route, engine, condensation), the sandbox container
(sessions, workspaces), from phase 2b the egress proxy container and, in phase 2c, the git proxy
container, on the hosted platform and in
the self-host stack alike; clients on the user's machine through the SDK; the evaluation runs on a
separate x86_64 machine with Docker

**Project Type**: modules inside the existing web application and sandbox service, and one new
container in phase 2b, the egress proxy, and one in phase 2c, the git proxy

**Performance Goals**: the route adds a key check, a validation pass and two Redis operations to
each completion, and nothing per token; the first token arrives as on the Run path. A coding call
adds one admission round trip to Core; a session starts once per attempt (gVisor's start-up for one
execution measured a p50 of 70.8 ms in [013 benchmarks](../013-execution-sandbox/benchmarks.md); a
session's start-up, memory per live session and density are measured in phase 2). With network on,
a request through the proxy adds one TLS termination and the policy check per connection, and one
name resolution per host per session. With git, a session's first call adds the minting of a token
(two calls to GitHub's API, after the admission's transaction), as does each replacement every 30
minutes, and a push adds the proxy's reading of its pack. Masking costs no model call; a summary
costs one accounted call per condensation

**Constraints**: managed models only on the route, unless a self-hosted operator turns on the open
models that the deployment serves itself (never billed by the platform, never a provider key); no tool executed by the route; no content stored or
logged, the coding frames of a Run's stream included, which only a Run that keeps running when its
stream closes holds, in a bounded buffer under its owner's key that expires an hour after its last
frame (T080); no network in a session unless its Run's
snapshot turns the allow-list on, and then downloads only, through the egress proxy only; no
credential in a session, and a push only through the git proxy, to the session's own branch,
created or fast-forwarded (phase 2c); an explorer's session reads its Run's workspace, with no
network and no git (T081); no fallback to a weaker runtime; nothing replayed after a
lost worker; ordinary chat and every existing
route unchanged

**Scale/Scope** (as designed on 2026-12-17): 2 route groups (3 paths), 2 coding tools, 4 workspace
routes, 7 SDK workspace methods, 4 stream frame types, 1 new container (the egress proxy), 3
aggregates, 26 proposed rules (18 `coding`, 6 `accounting`, 1 `identity`, 1 `training`) plus 1
process invariant, 2 proposed gaps, 1 proposed amendment in two steps; phase 2c adds 1 container
(the git proxy), 4 link routes, 2 tables, 6 rules (`coding`) and a third step of the amendment; a
reference CLI and its ACP mode later. As built: the route has three dialects, the coding tool also
asks explorers, keeps a task list, reads the repository's skills and asks outside its session, the
context `coding` catalogues `INV-COD-01` to `INV-COD-55`, and the pull requests below say what
each step added

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.3.0. The design passes for phases 1, 3 and 4 as the constitution stands; phase 2 needs the
amendment of principles IX and VI below, made in three steps by its pull requests (2a, 2b and 2c).
Re-checked on 2026-12-19 for phase 2a against v2.0.0, which that pull request carries: step 1 of
the amendment is applied, so principle IX passes for 2a. Re-checked on 2026-12-19 for phase 2b
against v3.0.0, which the same pull request carries (2b joined 2a's pull request, still open, under
the rule of one open pull request into `dev`): step 2 is applied, so principles VI and IX pass for
2b. Re-checked on 2026-12-19 for phase 2c against v4.0.0, which its pull request carries: step 3 is
applied, so principles VI and IX pass for 2c; I, II, IV, V and XI pass as they stand, and the
invariants lines of I and V name INV-COD-22 and INV-COD-23. Re-checked on 2026-12-19 for phase 3
against v4.0.0: it passes as the constitution stands, with no amendment; its summary message and
its events record what the platform did, never what was said (IV), its summary call is accounted
like the Run's calls (III), and a Run that cannot continue ends with a fixed text and a reason
code (X). Re-checked on 2026-12-19 for the operator's private origins (tasks T058) against v5.0.0,
which the same pull request carries: step 4 is applied, so principles VI and IX pass for them.
Re-checked on 2026-12-19 for pull requests from a session's branch (tasks T074) against v5.0.0: they
pass as the constitution stands, with no amendment; the route is the owner's own and answers a
foreign thread like a missing one (I), its token is Core's, for one request, and never reaches a
session (IX), and Core calls GitHub as it does for a link or a binding (VI); INV-COD-25 is
catalogued under the aggregate GitAccountLink. Re-checked on 2026-12-19 for the operator's git host
(tasks T072) against v5.0.0: it passes as the constitution stands, with no amendment; a GitHub
Enterprise Server on the operator's network is reached at addresses inside the operator's
allow-list for its exact origin, which principle VI already admits, and only by the git proxy and
Core's API, never by a session (VI, IX); the credential stays an installation token of the
operator's app, narrowed to the repository and its contents for at most an hour (IX); a link and a
binding of another host count for nothing (I); INV-COD-26 is catalogued under the aggregate
GitAccountLink. Re-checked on 2026-12-19 for OpenAI's Responses API on the route (tasks T048)
against v5.0.0: it passes as the constitution stands, with no amendment; the dialect runs the
route's own completion, so each call is one accounted attempt of the key's owner (III), the route
keeps no response and runs no tool (I, IV), and nothing of a request or a reply is logged (IV);
INV-INF-15 is catalogued under the aggregate InferenceUsageAttempt. Re-checked on 2026-12-20 for
Anthropic's Messages API on the route (tasks T076) against v5.0.0: it passes as the constitution
stands, with no amendment; the dialect runs the route's own completion (III), keeps nothing and
runs no tool, loading none on demand (I, IV), and logs nothing of a request or a reply (IV);
INV-INF-16 is catalogued under the aggregate InferenceUsageAttempt. Re-checked on 2026-12-20 for
the fix of coding calls on every worker (tasks T078, GAP-56) against v5.0.0: it passes as the
constitution stands, with no amendment; the attempt writes its Run's status through the canonical
writer, which refuses a superseded attempt (X), and the admission's rule is unchanged (IX).
Re-checked on 2026-12-20 for approve mode (tasks T045) against v5.0.0: it passes as the
constitution stands, with no amendment, since no principle names the coding tool's modes; only the
Run's owner decides a waiting call, another tenant being told what a missing call tells (I), an
owner under erasure decides nothing (II), the decision is written through the coding approval
service under the Run's and the Action's locks and the Action stays the engine's to write (III),
the ledger records the decision with the tool, the outcome and the operation and never the call's
content (IV), the model is told a fixed text (V), and Core's admission refuses a call without the
yes whatever the engine does (IX); INV-COD-27 is catalogued under the aggregate WorkspaceSession.
Re-checked on 2026-12-20 for steering (tasks T079) against v5.0.0: it passes as the constitution
stands, with no amendment; only the Run's owner sends a Run messages, another tenant being told
what a missing Run tells (I), an owner under erasure sends nothing and the erasure removes what
waits (II), a message is queued under the Run's row lock and written into the thread by the
attempt that holds the Run, together with its event (III, X), the ledger records the turn and how
many messages a boundary took in, never their text (IV, X), and the harness still adds no queue:
the waiting messages are the coding tool's own, in Redis, the harness package only writes the
messages and their event, and the engine stays the one loop that executes the Run (X); PI-20 is
catalogued as a process invariant of the context `coding`. Re-checked on 2026-12-20 for safe
repeats of the coding agent's outside calls (tasks T082, GAP-57, GAP-58) against v5.0.0: it passes
as the constitution stands, with no amendment; a push reaches the host once and still only the
session's own branch (IX), the record says failed, never rejected, for a push whose result is
unknown and still holds no name (IV), the pull request route answers only the open pull request
from the binding's branch into the base, with a token for the request alone (IX), and nothing new
is stored (I). Re-checked on 2026-12-20 for coding Runs that keep running when their stream closes
(tasks T080) against v5.0.0: it passes as the constitution stands, with no amendment; only the
Run's owner follows its stream, another tenant being told what a missing Run tells (I), the
attempt's task counts its owner as active, so an erasure does not finish while it runs, and the
erasure removes the owner's buffers (II), the Run's status is still written only by the attempt
that holds the Run, through its service (III), the frames stay in a bounded buffer under the
owner's key that expires, never in a table or a log (IV), and the harness still adds no table, no
status, no queue and no process: the attempt's task is the API process's own, the buffer is the
coding tool's, the harness package is unchanged, the engine stays the one loop that executes the
Run, and a cancel from any process stops the attempt at its next check (X); PI-21 is catalogued as
a process invariant of the context `coding`. Re-checked on 2026-12-20 for explorer sub-runs (tasks
T081) against v5.0.0: it passes as the constitution stands, with no amendment; an explorer is a Run
of the Run's own owner, and Core admits its calls only on the workspace of that owner's Run, which
declares explorers, while the call is open (I); it is admitted, billed and fenced like any Run of
its owner, so an erasure refuses it as it refuses the owner's other Runs (II); its binding is
metadata that only the engine writes (INV-AUT-03), and the Run's and the Action's statuses are still
written through their services (III); the record holds counts, outcomes, durations and Run ids,
never a task or a report (IV); its session reads the Run's workspace in gVisor with no network and
no git, and is refused when it cannot start (IX); its tools are the coding tool's, which its own
Run's snapshot authorises, and its binding is never a client's or the model's (XI); and the harness
still adds no table, no status, no queue and no process: an explorer is an ordinary Run that the
same engine runs through Core's own route, with an attempt and a lease of its own, and a cancel from
any process stops it (X); INV-COD-28 is catalogued as an invariant of the aggregate
WorkspaceSession. Re-checked on 2026-12-20 for network credentials (tasks T047) against v5.0.0: it
does not pass as the constitution stands, since principle IX lets the egress proxy forward
downloads only "with no credential" and the proxy now adds the owner's own; step 5 is applied, so
principles V and IX pass for it against v6.0.0, which the same pull request carries. A credential
is the owner's own, written and read with their key, answered to another owner like a missing one
and added only to the requests of a session of the owner's Run (I); the quarantine tells the proxy
to forget the owner's credentials, the erasure's later step deletes the rows, and a write is refused
for an account that is being erased (II); the rows are written only through the credential service,
with the cap and the write one step under the owner's row (III); the log says that a request
carried a credential and never what it was, and no event, answer or refusal holds a value (IV); the
secret is encrypted at rest, write-only and released only to the egress proxy of the owner's
session, and every refusal is a fixed text that repeats no field (V); every request still passes
the outbound policy and the list before any credential is added, and a credential goes only to the
exact host of its tunnel (VI); the session, the sandbox service and the model never hold it, and
nothing can be uploaded or pushed with it (IX); the declaration names hosts, never secrets, and only
the Run's own snapshot names them (XI); INV-COD-29 and INV-COD-30 are catalogued under the
aggregates NetworkCredential and WorkspaceSession.*

*Re-checked on 2026-12-20 for the cache of anonymous downloads (tasks T083) against v6.0.0: it
passes as the constitution stands, so there is no step 6. The cache is the proxy's memory alone,
one owner's answers for that owner's sessions (I); it adds no table and no event, drops an owner's
answers with the account and holds nothing that a deletion would have to reach on disk (II, III);
its log line holds no path, query or header (IV); it holds no secret, since a host for which the
session carries the owner's credential is never looked up or kept (V, IX); a hit sends nothing to
any address, and what it gives was fetched under the same checks, for the same owner and host
(VI); no Run status or event changes (VII, X); and INV-COD-31 is catalogued under the aggregate
WorkspaceSession, with its tests and required mutants (VIII).*

*Re-checked on 2026-12-23 for prompt caching (tasks T114) against v6.2.0, which the same pull request
carries: principle I gains the cache that a provider keeps for all owners at once and principle X what a
Run sends its model, both met here (INV-INF-18, INV-RUN-08). An owner under erasure still reserves and
claims nothing, and a request without an owner is not sent (II); the counts are the attempt's, written by
the one accounting service (III, IV); the mark is a digest and tells the provider nobody's id (V); the
destination and the credential of a managed call are unchanged (VI, XI); no status, event, table or
setting is added (VII, X).*

*Re-checked on 2026-12-23 for the four steps of the tools (tasks T125 to T129) against v6.2.0: they pass
as the constitution stands, so there is no amendment. The kept outputs and the commands in the background
are the guest's own files and processes, inside the session's sandbox and its bounds, and end with it
(IX, X); the host opens none of them, and nothing of them leaves the session but in an answer (VI, IX); the
repository's file is read in the guest, reaches the owner's own model as data and decides nothing: what a
Run may do is read from its snapshot and Core's admission, never from a context (I, XI); it is appended
behind the result that brought it, so a context still grows at its end (X); it is deleted with its
message (II); no event, log line or Action holds a note, a command or the file's text (IV); the statuses
and events of a Run stay as they are, and the stream's new fields are ones that an older client leaves
out (VII); and INV-COD-45 to INV-COD-48 are catalogued under the aggregates WorkspaceSession and
ContextCondensation, with their tests and required mutants (VIII).*

*Re-checked on 2026-12-23 for the check of a Run's work and for reads that run together (tasks T118 to
T122) against v6.3.0, which the same pull request carries: principle X gains that a coding Run is not
completed on its model's word, met here (INV-COD-41 to INV-COD-43). The project's tests are untrusted code and
run where the model's commands run, with no right, network or credential more, in views of the workspace
that are gone with them, and the host opens nothing of theirs (IX, INV-COD-02, INV-COD-03). What they say comes
back as typed facts with bounds, and the records keep whether the check passed, never a test's name, a
command or output (IV, V, INV-COD-10). No Run status is added: unproven work ends as `failed` with a reason code
of its own (VII, X). The command is the owner's or the project's, never the model's word, and which calls only
read is Core's proof and nobody's claim (XI). Calls of a group keep the admission, the lock order and the
fence of a single call (II, III, X). INV-COD-41 to INV-COD-44 are catalogued with their tests and required
mutants (VIII).*

*Re-checked on 2026-12-23 for what a Run asks outside its session (tasks T141 to T146) against v6.3.0: it
passes as the constitution stands, so there is no amendment. The tools, their gate and who may switch them on
are unchanged: an Assistant has them only when its owner declared them, and the Run's own snapshot says so
(XI, INV-AUT-01, INV-AUT-02). A page and a server are reached under the outbound policy as before (VI), and a
coding Run opens fewer pages than any other (INV-COD-51). The sandbox gets nothing new: these calls are the
platform's, made in Core, and the session that has no network has none (IX). The call is one Action, written
and closed by the engine, and its owner's yes is decided as for a command (III, X). What was asked and told
stands in the thread, which goes with the owner's erasure (II), and in no Action, event or log line; for the
words of a search and the address of a page that now holds for every Run (IV, V, INV-COD-10, INV-TOL-06). A
session with an MCP server ends with its Run, so that none holds up an erasure (II, INV-TOL-07). No
status or event is added, and a client that does not know the new fields leaves them out (VII). INV-COD-49 to
INV-COD-51, INV-TOL-06 and INV-TOL-07 are catalogued with their tests and required mutants (VIII).*

*Re-checked on 2026-12-25 for a coding Run over long work (tasks T222 to T227) against v7.1.0, which the same pull
request carries: principle X gains that a Run's working context is condensed well under its model's window, and
that the platform may have a Run's change read once before it runs the tests. The reading is one more call of the
Run's model, admitted, billed and recorded like every other (III, X); it has no tools and no authority, so nothing
it says can run, change or approve anything (XI); what it is sent is the Run's own thread and workspace, to the
owner's own model (I); what it finds reaches the model as the platform's words and the record keeps only that a
reading was made, never what was read or found (IV, V, INV-COD-10). It decides nothing about whether work holds:
only the project's tests do, and a Run that cannot be read is checked as before (X). No status, event, table or
route is added (VII); the two settings, `CODING_REVIEW` and `CODING_CONDENSE_WINDOW`, have defaults. INV-COD-55
is catalogued with its tests and required mutants, and INV-COD-12, INV-COD-13 and INV-COD-41 are restated
(VIII). (Since T233 the platform runs no test before a Run ends, and since T236 the reading is off unless the
operator switches it on: the entries of 2026-12-26 below.)*

*Re-checked on 2026-12-25 for a check that informs and decides nothing (tasks T228 to T232) against v8.0.0, which
the same pull request carries: principle X no longer holds a coding Run to its tests. The platform still runs them,
only those near the change, before a Run may end, and says below the reply what they showed (X); a test that passed
before and fails now sends the model back once. Nothing is added to what a Run may do (XI), and nothing new is
recorded or shown (IV, V, VII): the line below the reply, the frame's `checked` and the check's records keep their
form. INV-COD-41, INV-COD-42, INV-COD-43 and INV-COD-55 are restated with their tests and required mutants (VIII).
(Replaced by T233: the platform runs no test, and the line below the reply and the frame's `checked` are gone.)*

*Re-checked on 2026-12-26 for a platform that runs no test before a coding Run ends (tasks T233 to T235) against
v8.0.0, amended before its release in the same pull request: principle X no longer says that the platform runs the
tests, and its one exception to "never run again" goes with that run (X). Less runs and less is recorded: the look at
what was changed is a read, its Action keeps the operation and the outcome, and no line below a reply says anything
of tests (IV, V, VII). Nothing is added to what a Run may do (XI). INV-COD-27, INV-COD-41, INV-COD-42, INV-COD-43,
INV-COD-46 and INV-COD-55 are restated with their tests and required mutants, and GAP-97 is open as an accepted gap
(VIII).*

*Re-checked on 2026-12-26 for a change that is read only where the operator switches that on (task T236) against
v8.0.0: principle X says that the platform may have a Run's change read, which holds with the switch on or off, so
there is no amendment. Nothing is added to what a Run may do, is recorded or is shown (IV, V, VII, XI), and without
the switch a coding Run makes one model call less (III, X). `CODING_REVIEW` keeps a default, which is now off.
INV-COD-55 is restated with its test and required mutant (VIII).*

*Re-checked on 2026-12-30 for access that is taken away (tasks T253 and T254) against v8.2.0, and it passes: the
record is written in the transaction of the change that it follows (III); it names an owner by a hash and holds no
credential, no token and no reason in a proxy's own words (V); an erasure waits for it as it waits for the
account's other work, and deletes it (II); and what one pass does is bounded (XII). That an erasure waits for the
proxies' confirmation, and that access which is taken away is told until it is confirmed, were no part of the
constitution: principles II and V say so since v8.3.0, which the same pull request carries. INV-COD-59 is
catalogued under the new aggregate CredentialRevocation (VIII).*

*Re-checked on 2026-12-31 for what a host learns of a download (task T255) against v8.6.0, and it passes: the change
narrows what leaves a session (VI, IX), names nobody (V), keeps at most 1,024 modules for a session in the proxy's
memory (XII) and asks nothing of a client that downloads do not. That a host which hands on what it is asked learns
the download and nothing beside it was no part of the constitution: principle VI says so since v8.7.0, which the same
pull request carries. INV-COD-60 is catalogued under WorkspaceSession (VIII).*

*Re-checked on 2027-01-01 for the lists of repositories and branches (task T256) against v8.7.0, and it passes: a list
holds what the owner's own linked account can use, and nothing tells another account's installation from none (I); its
tokens read no more than it needs, are revoked before the answer and, like its names, are in no log (V); the host is
asked through the client that only ever speaks to the deployment's git host (VI); and its pages, checks, time and number
are bounded (XII). Nothing is stored, so an erasure has nothing more to reach (II). INV-COD-61 is catalogued under
GitAccountLink (VIII); there is no amendment.*

*Re-checked on 2027-01-02 for what the sandbox counts (task T260) against v8.7.0, and it passes: a count names nobody (I, V),
is told to the API alone, holds at most 200 start-up times and the last 1,000 refusals (XII), and is gone with the process, so an
erasure has nothing to reach (II). That an operator can see how much of the bounds is in use was no part of the constitution:
principle XII says so since v8.8.0, which the same pull request carries. INV-COD-62 is catalogued under WorkspaceSession
(VIII).*

| Principle | Status of the design | Evidence |
|---|---|---|
| I Tenant isolation | Passes | the route bills and admits the key's owner only and keeps no state; with the `local` source it serves a fine-tuned model only to its owner, an owner check that the Run path gains too (PG-02, INV-TRN-03); a workspace belongs to its thread's owner and its routes answer a foreign thread like a missing one; a session mounts one workspace and, with network on, one socket of its own; coding frames go only to the stream of the request that drives the Run; in 2c, a link and a binding answer another owner like missing ones, and a binding needs the owner's own linked account to read the repository (INV-IAM-10, INV-INF-08, INV-INF-13, INV-TRN-03, INV-COD-03, INV-COD-04, INV-COD-14, INV-COD-18, INV-COD-22) |
| II Erasure fenced and durable | Passes | the key check and the attempt's reservation and claim refuse an erased owner (research E6); every coding call is admitted through Core, which applies the fence; workspaces join the erasure's later deletion step; in 2c, erasure closes the owner's git sockets, which revokes their tokens, and deletes the link and the bindings in its later step; that step deletes nothing before both proxies have confirmed what was taken away (INV-COD-04, INV-COD-22, INV-COD-23, INV-COD-59, PI-16) |
| III Aggregates own their invariants | Passes | usage only through the inference usage service; Run and Action statuses only through their services; workspaces only through their service; the `condensation` key of a message's metadata is reserved for the engine (INV-INF-09, INV-COD-13) |
| IV Evidence append-only and verifiable | Passes | session and condensation events name identities, sizes and digests and never content; a summary is trusted only when its digest matches its event; the proxy's log lines hold no path, query or body; the coding frames of the stream are never stored, so the record stays what INV-COD-10 allows; in 2c, a push's event holds commit ids and sizes, never a name, a message or a token (INV-COD-10, INV-COD-13, INV-COD-17, INV-COD-18, INV-COD-24) |
| V Secrets never leave, errors say nothing | Passes (the owner's network credentials since v6.0.0, step 5) | fixed OpenAI-shaped texts, no provider text, no content or key in logs; a session gets no platform credential, and the proxy refuses credentials from the guest and adds none of its own; in 2c, the app's key stays in the API and the token minted for a session goes only to the git proxy, is never stored or logged and is revoked at close; since T047 an owner's network credential is encrypted, write-only and released only to the egress proxy of the owner's session, which holds it in memory and adds it to requests for its host; what is taken away is on record until the proxy that holds it confirms (INV-INF-10, INV-INF-11, INV-COD-02, INV-COD-16, INV-COD-23, INV-COD-29, INV-COD-30, INV-COD-59) |
| VI Outbound access policy-gated | Passes (2b since v3.0.0, step 2; 2c since v4.0.0, step 3; private origins since v5.0.0, step 4) | the route's only outbound call is the managed transport to the operator's configured endpoint; in 2a a session has no network (INV-COD-02); in 2b a session's requests go through the egress proxy, which applies this principle's policy to every address and pins it, and refuses every private address but those of the operator's private origins, each inside the networks that the operator listed for that exact origin, never for an owner's name (INV-COD-15, research D17, D79, task T058); in 2c the git proxy's requests go only to the git host, over HTTPS, and each passes the policy too (INV-COD-20) |
| VII One published language | Passes | no Run status is added; the route translates finish reasons at its edge; `context_exhausted` joins the harness's reason codes; the four coding frames are new stream types that the SDK maps to typed events, and an older SDK skips them (INV-COD-13, INV-COD-18) |
| VIII Invariants are executable | Passes as a plan | every proposed rule names its test and its required mutant (contracts/proposed-invariants.md); each is catalogued by the phase that builds it (tasks.md) |
| IX Untrusted code in a disposable, least-privilege sandbox | Passes (2a since v2.0.0, step 1; 2b since v3.0.0, step 2; 2c since v4.0.0, step 3; private origins since v5.0.0, step 4; network credentials since v6.0.0, step 5) | 2a: a coding session keeps one sandbox for one attempt instead of one execution (research D15); 2b: a session may download from allow-listed hosts through the egress proxy, and the sandbox's container reaches nothing but the proxy's sockets (research D17); every other clause holds: gVisor only, no network of its own, no credential, bounded, refused when it cannot start (INV-COD-02, INV-COD-05, INV-COD-06, INV-COD-14, PI-16); 2c: a session may push its own branch of its workspace's repository through the git proxy, which holds the credential (INV-COD-19, INV-COD-21, INV-COD-24); T047: the egress proxy may add the owner's own credential to a download from the exact host of its tunnel after every check, and the session, the sandbox service and the model never hold it (INV-COD-29, INV-COD-30) |
| X Agent execution explicit, bounded and durable | Passes | coding needs Agent Mode and a declared mode in the Run's snapshot; the engine stays the one loop; a session dies with its attempt, which X says since v2.0.0; nothing is replayed (INV-COD-01, INV-COD-05, INV-COD-07, PI-16) |
| XI Authority decided by the platform | Passes | the coding tools are routed names that only a coding Run's snapshot authorises (INV-AUT-01, INV-AUT-02); in 2c, the repository and the branch come from the owner's binding through Core, never from the model or a field that a client writes to a Run, and what the token may do is fixed when Core mints it (INV-COD-21, INV-COD-22, INV-COD-23) |

### The amendment (step 1 applied in v2.0.0 by phase 2a; step 2 in v3.0.0 by phase 2b; step 3 in v4.0.0 by phase 2c; step 4 in v5.0.0 by tasks T058; step 5 in v6.0.0 by tasks T047)

**Step 1, with phase 2a.** Principle IX, first sentence, today: "Code that a model wrote or a tenant supplied (the Code
Interpreter and any runtime of the same kind) MUST run in a sandbox that is created for that one
execution and disposed of when it ends, whichever way it ends."

Proposed: "Code that a model wrote or a tenant supplied (the Code Interpreter, a coding session and
any runtime of the same kind) MUST run in a sandbox that is created for that one execution and
disposed of when it ends, whichever way it ends. For a coding session the execution is one attempt
of one Agent Mode Run (principle X): its sandbox is created at the attempt's first coding call,
admits a call only while that attempt is the Run's current one, and is disposed of when the attempt
ends, is superseded or is cancelled, or when it has been idle or alive longer than its limits,
whichever comes first. Its workspace outlives it, holds only its owner's files and is never mounted
into a sandbox of another owner."

The invariants line of IX gains `INV-COD-02`, `INV-COD-05` and `PI-16`; principle X gains one
sentence: "A coding session (principle IX) lives inside one attempt and is closed with it." Because
the amendment lengthens the life of a sandbox, this plan treats it as a weakening of IX and so as a
MAJOR version, as accepted on 2026-12-17 (research M7). The Sync Impact Report, the catalogue, the
tests and the kill list change in the same pull request, as the governance section requires.
Applied on 2026-12-19 as version 2.0.0 by the phase 2a pull request, in the words above.

**Step 2, with phase 2b.** Principle IX, second sentence, today, begins: "The sandbox MUST give the
code no credential of the platform (it receives an allowlisted environment, never the service's),
no view of another tenant's files and no network, and none of the host's files or processes;".

Proposed: the same sentence with "no network of its own" in place of "no network", and a new
sentence after it: "A coding session whose Run's snapshot turns it on MAY reach the outside through
the platform's egress proxy only, by a socket made for that session: HTTPS downloads from
allow-listed host names, each request passing principle VI, with no credential and within bounds;
when the proxy stops, the session has no network at all."

Principle VI, last sentence, today: "Code that a model wrote is not an outbound fetch of the
platform: it has no network at all (principle IX)."

Proposed: "Code that a model wrote has no network of its own (principle IX). The requests that a
coding session makes through the platform's egress proxy are outbound fetches of the platform: each
passes this policy and the session's allow-list, and an owner can never add a private address."

The invariants line of VI gains `INV-COD-15`; that of IX gains `INV-COD-14`, `INV-COD-16` and
`INV-COD-17`. This step relaxes "no network", so it is a MAJOR version too (research M7,
accepted on 2026-12-17); the Sync Impact Report, the catalogue, the tests and the kill list change
in the same pull request. Applied on 2026-12-19 as version 3.0.0 by the phase 2b pull request, in
the words above, with one more change: the sentence on the sandbox's container, which version 1.6.0
added, names its one way out ("with no way to the platform's other services, the host or the
internet but the sockets of the egress proxy, which forward only HTTPS downloads from public
addresses, within bounds").

**Step 3, with phase 2c (proposed on 2026-12-19; research D49).** Principle IX, after the sentence
that step 2 added ("A coding session whose Run's snapshot turns it on MAY reach the outside through
the platform's egress proxy only, ... when the proxy stops, the session has no network at all."),
gains one sentence:

"A coding session whose Run's snapshot asks for it, and whose workspace its owner bound to a
repository, MAY also fetch from and push to that one repository through the platform's git proxy
only, by a socket that the platform opened for that session: the proxy, never the session, holds
the credential, which the platform mints for that session, narrowed to that repository and to its
contents, for at most an hour; the proxy forwards only fetches, and pushes that create or
fast-forward the one branch that the platform named for the workspace, never a deletion, a tag or
another ref; when the proxy stops, the session cannot push."

The sentence on the sandbox's container names the second way out: "... with no way to the
platform's other services, the host or the internet but the sockets of the egress proxy, which
forward only HTTPS downloads from public addresses, within bounds, and the sockets of the git proxy,
which forward only each session's git traffic with its own repository, within bounds; it is the
second wall, for when the first one fails."

Principle VI's last sentence gains: "The requests that the platform's git proxy makes for a coding
session go only to the operator's git host, over HTTPS, and each passes this policy too."

The invariants line of IX gains `INV-COD-19`, `INV-COD-21` and `INV-COD-24`; that of VI
`INV-COD-20`; that of V `INV-COD-23`; that of I `INV-COD-22`. This step relaxes IX again (a
session's code may cause writes to a repository outside the platform, with a credential that the
platform holds for it), so this plan treats it as a MAJOR version (4.0.0), as steps 1 and 2 were
(research M7); the Sync Impact Report, the catalogue, the tests and the kill list change in the
same pull request. Applied on 2026-12-19 as version 4.0.0 by the phase 2c pull request, in the
words above.

**Step 4, with tasks T058 (the operator's private origins).** Principle IX's sentence on the
sandbox's container, after step 3: "... but the sockets of the egress proxy, which forward only
HTTPS downloads from public addresses, within bounds, and the sockets of the git proxy ...". It
becomes: "... but the sockets of the egress proxy, which forward only HTTPS downloads from public
addresses, or from an origin that the operator listed with its own private networks at addresses
inside those networks only, within bounds, and the sockets of the git proxy ...".

Principle VI's sentence on coding sessions, "... and an owner can never add a private address.",
gains: "only the operator's allow-list for an exact origin opens one to them, for every session
with network." Its first sentence already allowed such a list, so VI is not weakened.

No invariants line changes (INV-COD-15 carries the rule). This step relaxes IX again (the egress
proxy may reach private addresses that the operator chose), so it is a MAJOR version (5.0.0), as
steps 1 to 3 were (research M7, D79). Applied on 2026-12-19 as version 5.0.0 by the pull request of
phases 2c and 3, in the words above.

**Step 5, with tasks T047 (the owner's credentials that the egress proxy adds).** Principle IX's
sentence on the egress proxy, after step 2: "A coding session whose Run's snapshot turns it on MAY
reach the outside through the platform's egress proxy only, by a socket made for that session:
HTTPS downloads from allow-listed host names, each request passing principle VI, with no credential
and within bounds; when the proxy stops, the session has no network at all." It becomes: "... HTTPS
downloads from allow-listed host names, each request passing principle VI, with no credential of
the session's own and within bounds, to which the proxy MAY add, after every check and for the
exact host of the request's tunnel only, the one credential that the session's owner stored for
that host and the Run's snapshot named, which the session never holds; when the proxy stops, the
session has no network at all."

Principle V's first sentence, "... provider secrets and credentials are encrypted at rest,
write-only and released only to the owner's active, matching key; ...", gains after "matching key":
"or, for a network credential that the owner stored for a host, to the egress proxy of the owner's
session (principle IX)". The invariants lines of V and IX gain `INV-COD-29` and `INV-COD-30`.

This step relaxes IX again (the egress proxy holds, for a session's life, a secret of the owner's
that a host can reflect and that a compromised proxy would expose), so this plan treats it as a
MAJOR version (6.0.0), as steps 1 to 4 were (research M7, D90, M21, R22); the Sync Impact Report,
the catalogue, the tests and the kill list change in the same pull request. Applied on 2026-12-20
as version 6.0.0 by the pull request of phases 2c and 3, in the words above.

Since version 1.6.0 (2026-12-18) principle IX also says that the commands a model sends to the
computer tool's shell run in the same sandbox with no network, and that the sandbox's container
holds only what its service reads and shares a network only with its caller. The three steps leave
the first and second sentences quoted above as they were, so the quotes still hold. If the computer
shell is to share a coding session's network (013 T028), step 2 also changes its "no network" in
the same way, and is MAJOR for the same reason.

Since version 1.7.0 (2026-12-18) the development workflow says that a control which lives in
deployment configuration reaches every compose file that the repository ships, with a check that
finds them by itself, and that the migration plan gives a deployment with a compose file of its own
the exact change, read-only checks, the rollback and the credentials to rotate. Phase 2b's egress
proxy and the coding sandbox's network are such controls: their pull request changes every shipped
compose file, extends the search of INV-SBX-11 (or a rule of its own) to them, and carries those
steps for a deployment with its own compose file. Phase 2c's git proxy and its two volumes are
such controls too, delivered the same way; the files of the operator's app are mounted into the API
by the operator, never by a shipped compose file (research D61; contracts
clients-and-self-hosting.md, section 4).

Since version 1.8.0 (2026-12-18) principle II says that erasure deletes nothing until the work
admitted before the quarantine has ended and recorded its evidence, model calls that run on after
their caller has gone included, and that only proof closes such work in its place (PI-18). Every
phase that adds work which can outlive its request (a coding session, a call of the proxy) makes
erasure wait for it the same way, or closes it with the attempt that admitted it.

Since version 8.2.0 (2026-12-29) principle IV counts a coding session whose time the operator bills
as work that holds money, and principle IX makes the time that the hold covers one of the session's
limits. Sandbox time billing (tasks T242 to T250) keeps both: the hold is taken before anything is
launched, the billing service charges only on Core's record, and what is left open is closed from
that record on proof. Decisions: Core states no price and holds no balance (the billing service does
both); the time of a session is metered, not its processor time, because the sandbox is reserved for
the session while it lives; only coding sessions are metered, not the one-off executions of imports,
clones and exports, the code interpreter or the computer shell.

Since version 8.3.0 (2026-12-30) principle II makes the erasure wait until every place outside the database
that holds the account's access has confirmed that it dropped it, and principle V keeps access that is taken
away on record until then. Tasks T253 and T254 are where that holds in this context: the egress proxy for the
owner's network credentials and the git proxy for the tokens of the owner's sessions.

## Phases and pull requests

Each phase is one pull request into `dev` (phase 2 is three: 2a, 2b and 2c), with every check
green, never merged by its author.

| Phase | Pull request | Builds | Catalogues | Depends on |
|---|---|---|---|---|
| 1 | `feat(core)`: OpenAI-compatible chat completions for managed models | the route, the bearer dependency, the in-flight limit, a context window per model; for self-hosted deployments the `local` source (the deployment's own open models), the model limits map and the owner check on fine-tuned models in the shared resolver | INV-IAM-10 (002), INV-INF-08 to 13 (007), INV-TRN-03 (010), closing PG-02 | nothing |
| 2a | `feat(core)`: coding tools in gVisor sessions | the `coding` tool type, `terminal`, `file_editor`, sessions with a CPU-time budget, workspaces and their routes, admission by attempt, the environment image, the coding frames of the stream, the SDK's workspace methods and coding events, the coding settings in the self-host env example | context `coding` (this spec), INV-COD-01 to 11, INV-COD-18, PI-16; step 1 of the amendment | spec 014 (merged); spec 015 if it lands first |
| 2b | `feat(core)`: allow-listed network for coding sessions | the egress proxy container, the per-session socket and the guest relay, the `network` and `allowed_hosts` fields, the default and deny lists, the bounds, the log and the session's totals; the proxy, its network, the socket volume and the CA files in the self-host stack | INV-COD-14 to 17; step 2 of the amendment | phase 2a |
| 2c | `feat(core)`: pushes from coding sessions through a git proxy (designed and built on 2026-12-19) | the git proxy container, Core's client of the operator's GitHub App (links, access checks, tokens), the link routes, a workspace cloned from a repository and its binding, the `git` field, the per-session git socket and relay, the push checks with a bounded pack reader, the bounds, the log, the push events and frames; the proxy, its network and volumes in the self-host stack; the SDK's link and repository methods; two tables | INV-COD-19 to 24; step 3 of the amendment | phases 2a and 2b (the git socket is mounted as the egress socket is, and the proxy reuses the egress proxy's wall) |
| 3 | `feat(core)`: context condensation for coding Runs (built on 2026-12-19, in phase 2c's pull request, which was still open) | masking, summaries, the exchange-preserving fallback, `context_exhausted`, windows from the managed registry, the deployment's record, the model limits map or a default; the harness's actor bound to an Agent Mode Run's accounting, found on the way (GAP-54) | INV-COD-12, INV-COD-13; PI-19 with PG-01 as the open gap GAP-53 of `runs`; INV-INF-02 restated | phase 2a |
| 4 | `chore(tools)`: SWE-bench comparison (tooling built on 2026-12-19, in the same pull request; the runs are the operator's, T043) | `tools/eval/swebench/`: the instance lists, both arms' drivers, the environment roots, the outcomes and the report; tests of the pure parts in `tools/tests/test_swebench_eval.py` | nothing (a measurement) | phases 1, 2a and 3 (both arms run without network) |
| Later | `feat(sdk)`: reference CLI (built on 2026-12-19, in phase 2c's pull request, still open) | `projectdavid-code`: pack, run, stream, confirm, `git apply`; never commits or pushes; `workspaces.download_diff_bytes` | nothing new (it uses the SDK surface of phase 2a; tested in the SDK package) | phase 2a |
| Later | `feat(sdk)`: the CLI's ACP mode for editors (built on 2026-12-19, in the same pull request) | `projectdavid-code --acp`: ACP v1 sessions, the coding events as tool-call updates, plan and build as modes, the diff applied with `git apply` after the editor's permission request; the `acp` extra | nothing new | the CLI |
| Later | `feat(core)`: pull requests from a session's branch (built on 2026-12-19, in the same pull request; tasks T074) | Core's owner-only route that opens a pull request on GitHub from the workspace's branch with a token for that request alone, the check of GitHub's answer, the SDK's `workspaces.open_pull_request` and the CLI's `--pull-request` | INV-COD-25 | phase 2c |
| Later | `feat(core)`: OpenAI's Responses API on the route (built on 2026-12-19, in the same pull request; tasks T048) | `POST /v1/responses`: the request checked into the route's own, namespaces flattened and restored, the Response object and its stream; Chat Completions and it share one beginning (`_begin`). The Anthropic Messages API (T076) and provider keys on the route (T077, M1) follow | INV-INF-15 (007) | phase 1 |
| Later | `feat(core)`: the operator's git host (built on 2026-12-19, in the same pull request; tasks T072) | `CODING_GIT_GITHUB_URL` for a GHE.com subdomain or a GitHub Enterprise Server, with a server's networks and CA file; Core's client and the git proxy at the host's own addresses, links and bindings that count on that host only, the host carried to the session's git configuration and the clone; the CLI's remotes on that host. GitLab and Bitbucket wait for M20 (T075) | INV-COD-26 | phase 2c and T074 |
| Later | `feat(core)`: Anthropic's Messages API on the route (built on 2026-12-20, in the same pull request; tasks T076) | `POST /anthropic/v1/messages` behind `ANTHROPIC_COMPAT_ENABLED`: the request checked into the route's own, deferred tools left out and tool references refused, the Message and its stream through the shared beginning; an effort that is only a hint is accepted and named on a model without one. Provider keys on the route (T077, M1) follow | INV-INF-16 (007) | phase 1 and T048 |
| Later | `fix(core)`: coding calls on every worker (found and fixed on 2026-12-20, in the same pull request; tasks T078) | the attempt puts its Run back in progress before each coding call, since every worker leaves a turn with calls waiting for their answers; the proofs' stand-in for the worker does as every worker does | INV-COD-05 restated, GAP-56 closed (coding) | phase 2a |
| Later | `feat(core)`, `feat(sdk)`: approve mode (built on 2026-12-20, in the same pull request; tasks T045) | the third mode of the declaration: each call but a view waits, bounded, for its owner's decision, the Run waiting for its client and the owner's stream told what the call would do; the decision route, its ledger event and Core's admission refusing a call without the yes; coding calls kept out of the pending list and the owner's Action writes; the SDK's event and method, the CLI's `--approve` and the ACP mode's `approve` session mode. Steering (T079), coding Runs that go on when their stream closes (T080) and explorer sub-runs (T081) follow | INV-COD-27; INV-COD-01, INV-COD-05 and INV-COD-19 restated | phase 2a and T078 |
| Later | `feat(core)`, `feat(sdk)`: steering (built on 2026-12-20, in the same pull request; tasks T079) | the owner's messages to a coding Run that works: an owner-only route with a bounded queue that expires, under the owner's key; the engine taking them in as `user` messages of the thread at a turn boundary, with the ledger's record, by the attempt that holds the Run; the owner's stream told which messages a boundary took in and which the Run did not; the condensation never taking one for the task; the SDK's `runs.steer` and event, and the CLI's lines typed while the agent works. Coding Runs that go on when their stream closes (T080) and explorer sub-runs (T081) follow | PI-20 | phases 2a and 3 |
| Later | `fix(core)`, `fix(sdk)`: safe repeats of the outside calls (found and fixed on 2026-12-20, in the same pull request; tasks T082) | the git proxy sends a push once, on a connection of its own, and tells git at once when the host's answer is lost, recording the push as failed; the pull request route answers the open pull request after a race or a lost answer; the CLI and its ACP mode apply a diff to the user's checkout through a journal and settle one that a crash cut short | INV-COD-21, INV-COD-24 and INV-COD-25 restated, GAP-57 and GAP-58 closed (coding) | phase 2c, T074, T044 and T046 |
| Later | `feat(core)`, `feat(sdk)`: coding Runs that keep running when their stream closes (built on 2026-12-20, in the same pull request; tasks T080) | a streamed coding Run that asks to keep running: its attempt in a task of the API process that counts its owner as active, its frames numbered and kept in a bounded buffer under the owner's key that expires, the response reading that buffer; an owner-only route that follows the Run's stream again after the last frame read, with notes for frames lost, left out or not read, a worker that stopped and the stream's end; ordinary Runs still cancelled when their stream closes; the process's stop cancelling the Runs it keeps; the SDK's `keep_running` and `follow_run_stream`, which follow a lost connection again after the last frame read, and the CLI and its ACP mode, which cancel the Run themselves when the user stops it. Explorer sub-runs (T081) follow | PI-21; INV-HRN-06 and INV-COD-18 restated | phase 2a, T045 and T079 |
| Later | `feat(core)`, `feat(sdk)`: explorer sub-runs (built on 2026-12-20, in the same pull request; tasks T081) | a coding Run that declares explorers sends read-only explorers to search its workspace in parallel: one explore call with one Action and, for each task, a Run of the same owner in plan mode with no network and no git, bound to the Run by metadata that only the engine writes and run through Core's own route; Core's admission giving each a read-only session of its own on the Run's workspace while the call is open, counted under the Run; their reports, cut to a share of the call's output, as the call's answer, with the ledger's record of counts and outcomes; their Runs cancelled when the call ends or the Run's stream closes, and their threads and Assistant deleted once their Runs have ended; the call kept from a client's tool runner and the owner's writes; the SDK's `CodingExploreEvent`, the CLI's `--explore` and the ACP mode's `search` tool call. Every later phase of M13 is built | INV-COD-28; INV-COD-01, INV-COD-05, INV-COD-10 and INV-AUT-03 restated | phase 2a, T045 and T080 |
| Later | `feat(core)`, `feat(sdk)`: network credentials that the egress proxy adds (built on 2026-12-20, in the same pull request; tasks T047) | the owner's secret for one exact host, as a bearer token, basic credentials or one header: owner-only routes under the owner's own key that never return the value, a row of the credentials table of kind `network`, the operator's `CODING_EGRESS_CREDENTIALS` (off by default), the declaration's `credentials`, Core's admission handing the owner's credentials for the Run's hosts to the egress proxy alone in its open request, the proxy adding exactly one header to a request for the tunnel's own host after every check and forgetting a credential when it is replaced, deleted or erased, and the instruction block naming the hosts; the SDK's `network_credentials` client, the CLI's and the ACP mode's `--allow-host` and `--credential`. The cache of anonymous downloads (T083) follows | INV-COD-29 and INV-COD-30; INV-COD-01, INV-COD-14 and INV-COD-16 restated; constitution 6.0.0 | phase 2b |
| Later | `feat(core)`, `feat(platform)`: the cache of anonymous downloads in the egress proxy (built on 2026-12-20, in the same pull request; tasks T083) | the proxy keeping, in memory and for one owner's sessions, the answers of anonymous downloads that their hosts made fit to keep, and giving them again while they are fresh, after the same checks and within the same bounds: the operator's `CODING_EGRESS_CACHE_MB` (off by default, read by the proxy alone, passed on by every compose file), a key that begins with the owner, the rules for what may be asked and what may be kept, an hour at most, the size, the owner's share and the answers still arriving bounded, the outcome `cached` in the log, and the erasure's `forget` dropping the owner's answers | INV-COD-31; INV-COD-16, INV-COD-17 and INV-COD-30 restated; no constitution change | T047 and phase 2b |
| Later | `feat(core)`, `feat(sdk)`, `feat(platform)`: what a client needs before a workbench (built on 2026-12-21, in the same pull request; tasks T084 to T088) | the SDK's frame ids (`with_ids`); `GET /v1/coding/capabilities` and `client.coding_capabilities`; an erasure's quarantine cancelling the account's coding Runs; `CODING_SESSIONS_TOTAL` (8) and `CODING_WORKSPACES_PER_OWNER` (10) with 429 on every workspace route; the guard that the policy shipped to the billing service says Core's caps | INV-COD-32, INV-COD-33, INV-COD-34 (coding) and INV-INF-17 (accounting); no amendment | the pull request itself (a client that builds a workbench needs them) |
| Later | `feat(core)`: proven work, reads that run together (built on 2026-12-23, in the pull request of the platform's own time and prompt caching; tasks T118 to T122) | the platform's run of the project's tests before a coding Run may end, held against the state that the thread began with, with the owner's `test_command`, the reasons that a reply may give and the end as not verified; Node.js and pytest in the `standard` environment; how to work and the word after many steps without a change; neighbouring reads of one reply at the same time, with one admission; two settings with defaults, no table and no status | INV-COD-41, INV-COD-42, INV-COD-43 and INV-COD-44, INV-COD-38 restated, GAP-97 and GAP-98 closed; principle X gains a requirement (v6.3.0) | phase 2a, T112, T117 |
| Later | `feat(core)`: what a Run asks outside its session (built on 2026-12-23; tasks T141 to T146) | the platform's web tools and the tools of an MCP server, where the owner switched them on for a coding Assistant: shown, asked about and recorded like the Run's commands; what comes back marked as others' words; a page opened only at an address that the model did not make up; the SDK's events, the command line client and the editor mode; no word of a search and no address of a page in the log of any Run, and of an MCP server its origin; sessions with MCP servers that end with their Run; no switch, setting, table or status | INV-COD-49, INV-COD-50 and INV-COD-51, INV-TOL-06 and INV-TOL-07 of 009, INV-COD-10 and INV-COD-27 restated, GAP-118 to GAP-120 closed | phase 2a, T045 |
| Later | `feat(core)`, `feat(sdk)`: the repository's skills, a task list and a stop for a task that goes in circles (built on 2026-12-25; tasks T214 to T221) | the skills under `.claude/skills` and `.agents/skills`, read in the guest and offered through `invoke_skill`; Core's own task list, `task_tracker`, shown to the client; a turn that only repeats earlier ones is told so and then ends the Run (`looping`); a coding Run's 500 steps | INV-COD-52, INV-COD-53 and INV-COD-54 | T118 to T120, T128 |
| Later | `feat(core)`: a coding Run over long work (built on 2026-12-25; tasks T222 to T227) | the change read once by a call of the Run's model that saw only the task and the change, with the new files that look like leftovers, before the tests of the check; a working size that the context is condensed to; a summary that keeps each requirement and the failing tests, with the edited files behind it; pytest's progress padding left out of command output; two habits in the instructions; two settings with defaults | INV-COD-55, INV-COD-12, INV-COD-13 and INV-COD-41 restated; principle X gains a requirement (v7.1.0) | phase 3, T118 to T120 |
| Later | `feat(core)`: the check of a coding Run's work informs (built on 2026-12-25; tasks T228 to T232) | only the tests near the change, told below the reply; one return for a test that fails now; no check before a reply says that the Run is done, and no Run fails for one | INV-COD-41, INV-COD-42, INV-COD-43 and INV-COD-55 restated; principle X is weakened (v8.0.0) | T118 to T120, T222 |
| Later | `feat(core)`: the platform runs no test before a coding Run ends (built on 2026-12-26; tasks T233 to T235) | the look at what was changed, which runs nothing of the project; the one reading of the change; the line that names files a download leaves out; the model told to run the tests near its change itself and to say what it ran | INV-COD-27, INV-COD-41, INV-COD-42, INV-COD-43, INV-COD-46 and INV-COD-55 restated; GAP-97 accepted as open; principle X is weakened (v8.0.0) | T228 to T232 |
| Later | `feat(core)`: a coding Run's change is read only where the operator switches that on (built on 2026-12-26; task T236) | `CODING_REVIEW` off by default; without it no reading, and no leftover file named to the model | INV-COD-55 restated; no constitution change | T233 to T235 |
| Later | `feat(core)`, `feat(platform)`: billed sandbox time (built on 2026-12-29; tasks T242 to T250) | a switch, off by default, that holds each coding session's time with the operator's billing service before it starts, closes the session when the held time ends and settles it for what it used: a record of each billed session, the bridge to the billing service, the routes the sandbox service asks, the list it answers, the reconciliation that finishes what was left open, the refusal of a sandbox image from before, and `provision-billing --sandbox-time` for local development | INV-COD-56, INV-COD-57 and INV-COD-58; principles IV and IX gain requirements (v8.2.0) | T017 to T029 |
| Later | `feat(core)`: access that is taken away reaches the proxy that holds it (built on 2026-12-29 outside Spec Kit, completed on 2026-12-30; tasks T253 and T254) | the record that a replaced or deleted credential or link and an erasure leave in their own transaction, the program that repeats it until the proxy confirms, the erasure that waits for it, and the end of a record: a day after its confirmation, and with the account | INV-COD-59, INV-COD-23 and INV-COD-29 restated, GAP-246 and GAP-247 closed; principles II and V gain requirements (v8.3.0) | T047, T061 to T071 |
| Later | `feat(core)`: a host learns which download a session asks for, and nothing beside it (built on 2026-12-31; tasks T255 and T257) | the client by a name of a fixed list, a range in one form, one spelling of the address and no query where records are published, and Go's mirror and checksum database for what they hold | INV-COD-60, INV-COD-16 restated, GAP-266 closed; principle VI gains a requirement (v8.7.0) | T131, T169 |
| Later | `feat(core)`, `feat(sdk)`: an owner chooses a workspace's repository and branch from lists (built on 2027-01-01; tasks T256 and T258) | two routes, `GET /v1/git/repositories` and `GET /v1/git/repositories/{owner}/{name}/branches`, what of an installation an owner may see, the tokens that read it, the bounds, the half of the host's hour that lists leave, and the SDK's two methods | INV-COD-61, INV-COD-23 restated; no constitution change | T072 |
| Later | `feat(core)`: the sandbox counts what is asked of it (built on 2027-01-02; task T260) | sessions at the same time, start-up times, ends, refusals and workspaces in numbers that name nobody, told to the API alone | INV-COD-62; principle XII gains a requirement (v8.8.0) | T017 to T029 |

## Project Structure

### Documentation (this feature)

```text
specs/016-coding-agent/
├── spec.md                        # what the coding agent promises, by phase
├── plan.md                        # this file
├── research.md                    # facts with commands, outside facts, decisions, maintainer items, risks
├── data-model.md                  # the aggregates (workspace, session, condensation, git link, network credential, withdrawn access, billed session), value objects, states, tables
├── quickstart.md                  # how each phase will be used and checked
├── contracts/
│   ├── chat-completions.md        # phase 1: the route
│   ├── responses-api.md           # T048: the route in OpenAI's Responses API
│   ├── anthropic-messages.md      # T076: the route in Anthropic's Messages API
│   ├── coding-tools.md            # phase 2: the declaration and the tools
│   ├── workspace-session.md       # phase 2: workspaces, sessions, admission, limits
│   ├── work-check.md              # the end of a coding Run: the look at what changed and the reading
│   ├── sandbox-billing.md         # T242: billed sandbox time: the hold, the reports, the billing service
│   ├── egress-and-abuse.md        # phase 2b: network levels, the egress proxy, bounds, threats and controls
│   ├── network-credentials.md     # T047: the owner's secrets that the egress proxy adds
│   ├── git-push.md                # phase 2c: the link, the workspace's repository, the git proxy, the branch, the token, threats
│   ├── capabilities.md            # T085: what a deployment offers a caller of the coding agent
│   ├── clients-and-self-hosting.md # SDK methods, coding stream events, self-hosted deployments, the CLI
│   ├── context-condensation.md    # phase 3: masking, summaries, fallback
│   ├── evaluation-protocol.md     # phase 4: the comparison
│   ├── proposed-invariants.md     # the proposed rules and gap; replaced by the generated invariants.md when catalogued
│   ├── invariants.md              # generated: the catalogued rules of the context `coding`
│   ├── mutation-kill-list.md      # generated: the required mutants
│   └── mutation-kill-list-check.md # the mutants of the check of a Run's work
├── checklists/
│   └── requirements.md            # spec quality checklist
└── tasks.md                       # phase 0 (the design), the built phases and the convergences since 2026-12-26
```

### Source Code (repository root; as built, from `dev` at `e0e16e4`, with the files of T242 to T254)

```text
apps/core/src/api/entities_api/
├── routers/openai_compat_router.py          # phase 1: POST /v1/chat/completions, GET /v1/models[/{model}]; T048: POST /v1/responses
├── routers/anthropic_compat_router.py       # T076: POST /anthropic/v1/messages, mounted by app.py when ANTHROPIC_COMPAT_ENABLED is true
├── services/openai_compat_service.py        # phase 1: validation, normalisation, the accounted call, stream translation
├── services/openai_responses_service.py     # T048: the Responses request checked into the route's own, and the Response written back
├── services/anthropic_messages_service.py   # T076: the Messages request checked into the route's own, and the Message written back
├── services/inflight_limit.py               # phase 1: per-owner completions in flight (Redis)
├── dependencies.py                          # phase 1: the key from Authorization: Bearer or X-API-Key, one check
├── clients/bedrock_models.py                # phase 1: context_window per model
├── services/model_limits.py                 # phase 1: MODEL_LIMITS and the `local` source (self-hosted deployments)
├── services/inference_resolver.py           # phase 1: the owner check on fine-tuned models (PG-02, INV-TRN-03)
├── services/coding_tool.py                  # 2a: the declaration, the two definitions, the instruction block, the token of a call, the completion cap
├── orchestration/mixins/coding_mixin.py     # 2a: routes coding calls to the session, cut-off rule, completion budget, the coding frames of the stream
├── orchestration/mixins/coding_check_mixin.py # T119, T233: the end of a coding Run: the look at what changed, which runs nothing, the reading, the line below the reply; the stop of a Run that goes in circles
├── orchestration/mixins/coding_review_mixin.py # T222: the change read once before the Run ends: the call, what it finds as a call of the platform's, back to work
├── services/coding_check.py                 # T119, T233: what Core reads of a Run's Actions for its end, and the line that names files a download leaves out
├── services/coding_review.py                # T222, T236: whether a change is read, what the reading is sent, what of its reply is taken, the switch (off by default)
├── services/coding_progress.py              # T219, T220: the turns that bring nothing new, what the model is told of them and the end as `looping`
├── services/coding_together.py              # T122: the proof that a call only reads, the groups, the answers in their order
├── routers/workspaces_router.py             # 2a: PUT, GET, DELETE /v1/threads/{thread_id}/workspace, POST .../export
├── services/coding_workspaces.py            # 2a: Core's client of the sandbox's workspace routes, fixed texts
├── routers/sandbox_auth_router.py           # 2a: admission by attempt for coding tokens; session events from the sandbox; T081: an explorer's admission
├── services/runs_service.py                 # 2a: closes an attempt's session after the commit that ends it (with harness/hooks.py)
├── daemons/coding_tool_names_audit.py       # 2a: the read-only audit of functions named terminal or file_editor (M3)
├── services/coding_approval.py              # T045: approve mode's wait, the owner's decision, the end of a wait, the admission's check
├── routers/actions_router.py                # T045: POST /v1/actions/{action_id}/decision
├── services/actions_service.py              # T045: coding calls kept out of the pending list and the owner's writes; T081: and explore calls
├── services/coding_steering.py              # T079: the queue of the owner's messages (Redis), the route's checks, taking in, what is left
├── routers/runs_router.py                   # T079: POST /v1/runs/{run_id}/steering; T080: GET /v1/runs/{run_id}/stream
├── services/coding_frames.py                # T080: a coding Run that keeps running: its task, the buffer of its frames (Redis), following, the notes, the process's stop
├── services/coding_explore.py               # T081: explorer sub-runs: the declaration, the tasks, the Assistant, each explorer's Run through Core's route, the reports, the frames, the end
├── services/request_activity.py             # T080: create_account_task, work that outlives its request, counted as its account's activity
├── services/coding_condensation.py          # phase 3: the window, the budget, the settings, the conversation's units, masking, the trusted summary
├── services/coding_guide.py                 # T128: what the repository tells agents: the setting, what is left out of the text, what the thread keeps, what the model is sent
├── services/coding_skills.py                # T215, T216: the repository's skills: the setting, the list that the thread keeps, what the model is sent for it and for a skill
├── services/coding_tasks.py                 # T217: the task list: what a call writes or reads, what the thread keeps, what a summary says of it again
├── services/coding_outside.py               # T141 to T143: a web search, a page or a call to an MCP server of a coding Run: what it needs and shows, the marks around its answer, the addresses that a page may be opened at, the instruction line
├── utilities/content_free_log.py            # T145: work of which the log holds no content: the libraries' lines held back, a failure named by its class
├── orchestration/mixins/condensation_mixin.py # phase 3: measure, mask, summarise, leave out, the summary call and its records, context_exhausted
├── orchestration/mixins/context_mixin.py    # phase 3: hands a coding Run's context to the condensation
├── clients/inference_accounting_context.py  # phase 3: the harness's actor bound to an Agent Mode Run's accounting (GAP-54)
└── harness/session.py                       # phase 3: a summary message and its event in one transaction (record_context); T079: take_in
apps/core/src/api/sandbox/
├── services/isolation/base.py               # 2a: a session launch kind beside the one-script launch; only gVisor has one
├── services/isolation/gvisor.py             # 2a: a long-lived container whose first process is the guest helper; 2b: --host-uds=open for sessions with network
├── services/coding/service.py               # 2a: one live session per workspace, keyed by attempt; sweeps; CPU-time budget; transfers; 2b: the session's socket; T081: an explorer's read-only session beside it, counted under its Run
├── services/coding/session.py               # 2a: a session, its channel to the helper, its guest environment
├── services/coding/workspaces.py            # 2a: tree, baseline, undo, retention, erasure
├── services/coding/environments.py          # 2a: CODING_ENVIRONMENTS and the start-up check of each root
├── services/coding/hosts                    # T151: gives `localhost` its address in a session
├── services/coding/settings.py              # 2a: the CODING_* settings and their bounded defaults
├── services/coding/helper.py                # 2a: runs in the guest: PTY shell, file editor; 2b: loopback relay, proxy and CA variables; T125: the files of long outputs; T126: the shells of commands in the background; T128: reads AGENTS.md or CLAUDE.md
├── services/coding/check_guest.py           # T118, T233: runs in the session: what differs from the starting state and from what the Run found, and the diff; runs nothing of the project
├── services/coding/check.py                 # T118, T233: the look's request and limits, and what of the guest's facts leaves the sandbox
├── services/coding/transfer_guest.py        # 2a: runs in a one-off sandbox: import of an archive, export of a diff or an archive
├── services/coding/installed.py             # 2a: the service that the app built at start-up
└── routers/coding.py                        # 2a: POST /ws/coding/call and Core's internal workspace and close routes; T122: POST /ws/coding/calls
apps/core/src/api/entities_api/egress/      # phase 2b, as built (no image of its own, research D44)
├── (hosts.py, wall.py, private.py)          # moved to `outbound/`, the outbound planes' shared core (spec 017)
├── credentials.py                           # T047: what an owner's credential may hold, the header it becomes, and the proxy's check of each entry that Core hands it
├── policy.py                                # Core's side: switches, owner gates, the declaration's refusals, the session's EgressPolicy; T047: the credentials setting, the declaration's `credentials`, the hosts that carry one
├── rules.py                                 # the pure decision for a tunnel and for each request in it, the fixed texts, the fact line; T255: what a host is told of the client, a range and an address
├── go_modules.py                            # T255: what Go's module mirror and checksum database may be asked
├── settings.py                              # the proxy's bounds, run and control directories (never one in the other) and CA paths
├── ca.py                                    # the deployment's egress CA: created once in the proxy's volume, leaf certificates per name
├── cache.py                                 # T083: the cache of anonymous downloads: a request's key, what an answer may be kept for, the entries and their bounds, the capture of an answer as it passes
├── proxy.py                                 # Core's control socket (opens, T059; T047: and forgets), the sandbox's (reads, closes), per-session sockets, TLS, principle VI's policy and pinning, bounds, forwarding, the log; T047: a session's credentials, the one header added after every check
└── __main__.py                              # `python -m src.api.entities_api.egress`: settings, CA, wall, then serve
apps/core/src/api/sandbox/services/coding/egress.py  # 2b: the sandbox service's client of the proxy (refusals and closing only, T059), the guest's variables, the fact line
apps/core/src/api/entities_api/services/coding_egress.py  # T059: Core opens, keeps and closes an attempt's egress socket on the proxy's control socket for Core; T047: and hands it the credentials, and tells it to forget
apps/core/src/api/entities_api/services/coding_credentials.py  # T047: the owner's network credentials: storage, the routes' service, the entries of a session, forgetting
apps/core/src/api/entities_api/routers/coding_credentials_router.py  # T047: PUT, GET, DELETE /v1/coding/network-credentials[/{host}]
apps/core/src/api/entities_api/services/coding_revocations.py  # T253: the record of access that was taken away, its repeats, its end; coding_credentials.py, coding_git.py and account_erasure.py write it in the transaction of the change
apps/core/src/api/entities_api/daemons/reconcile_coding_revocations.py  # T253: a program of the API's container, a pass every 15 seconds
apps/core/migrations/versions/c4f8a2d19e05_coding_credential_revocations.py  # T253: its table
apps/core/src/api/entities_api/services/sandbox_billing_service.py, sandbox_billing_lifecycle.py  # T242, T244: the record of a billed session, its admission and its one outcome
apps/core/src/api/entities_api/clients/sandbox_billing_bridge.py  # T243: Core's calls to the billing service
apps/core/src/api/entities_api/routers/sandbox_billing_router.py  # T244: open, close and the record for an administrator
apps/core/src/api/entities_api/daemons/reconcile_sandbox_billing.py  # T246, T251: finishes what was left open, and an operator's close by hand
apps/core/src/api/sandbox/services/coding/billing.py  # T245, T252: the hold before anything is launched, the report at the end, the list
apps/core/migrations/versions/f7b2c4d9e1a3_sandbox_billing_sessions.py  # T242: its table
apps/core/src/api/entities_api/services/coding_capabilities.py  # T085: what the caller's owner may declare and the limits, made of the rules that refuse a declaration
apps/core/src/api/entities_api/routers/coding_capabilities_router.py  # T085: GET /v1/coding/capabilities
apps/core/src/api/entities_api/services/account_erasure.py  # T086: the quarantine cancels the account's coding Runs (cancel_coding_runs)
packages/sdk/src/projectdavid/clients/coding_capabilities_client.py  # T085: client.coding_capabilities.retrieve()
apps/core/src/api/entities_api/gitproxy/     # phase 2c, as built: the git proxy (`python -m src.api.entities_api.gitproxy`, no image of its own)
├── rules.py                                 # the repository, the service, the advertisement rewrite, the push's commands, the fixed texts and `ng` reasons
├── pack.py                                  # the bounded pack reader and the fast-forward proof (standard library only)
├── settings.py                              # the proxy's switch, run directory and bounds
├── proxy.py                                 # control socket (Core only), per-session sockets, grants and tokens in memory, upstream with principle VI, bounds, the log
└── __main__.py                              # settings, the shared core's wall (spec 017), then serve
apps/core/src/api/entities_api/services/github_app.py   # phase 2c: the app's JWT, installations, access checks, tokens, revocation, the sign-in
apps/core/src/api/entities_api/services/coding_git.py   # phase 2c: settings and gates, links and bindings, the session's GitPolicy, the proxy's control client, push records
apps/core/src/api/entities_api/routers/git_links_router.py  # phase 2c: the link routes
apps/core/src/api/entities_api/services/coding_repositories.py  # T256: the repositories and branches that an owner can start a workspace from
apps/core/src/api/entities_api/routers/git_repositories_router.py  # T256: their two routes, counted for each owner
apps/core/src/api/sandbox/services/coding/git.py         # phase 2c: the session's git socket, the guest's git variables, the admission's git fields
packages/orm/src/projectdavid_orm/projectdavid_orm/coding_git.py  # phase 2c: coding_git_links, coding_workspace_repositories
apps/core/migrations/versions/b823c6d0a89a_coding_git_links_and_bindings.py  # phase 2c: their migration
tests/invariants/test_coding_git.py          # phase 2c (INV-COD-19 to INV-COD-24 and the restated rules)
apps/core/tests/sandbox_isolation/coding_git_network.py   # phase 2c: the CI job `image`'s check of the git proxy with GitHub
apps/core/docker/sandbox/                    # 2a: the image's `standard` coding environment, built by a stage of its own
packages/sdk/src/projectdavid/
├── clients/workspaces_client.py             # phase 2a: the workspaces client and the directory upload
├── events.py                                # phase 2a: CodingCallEvent, CodingOutputEvent, CodingEditEvent, CodingResultEvent; T045: CodingApprovalEvent; T079: CodingSteeringEvent; T080: CodingStreamEvent; T081: CodingExploreEvent
├── clients/synchronous_inference_wrapper.py # phase 2a: maps the four coding frames to their events; T045: and coding_approval; T079: and coding_steering; T080: and coding_stream, keep_running, follow_chunks and follow_events; T081: and coding_explore
├── clients/inference_client.py              # T080: keep_running, following a lost connection again after the last frame read, follow_run_stream
├── clients/actions_client.py                # T045: decide_coding_call
├── clients/runs.py                          # T079: steer
├── clients/network_credentials_client.py    # T047: put_credential, retrieve_credential, list_credentials, delete_credential
└── cli/                                     # the reference CLI (code.py, projectdavid-code) and its ACP mode (acp_agent.py); T081: `--explore`; T047: `--allow-host`, `--credential`; T129: a call's note, the background, all that a waiting call would run
packages/common/src/projectdavid_common/constants/tools.py  # phase 2a: `coding` joins PLATFORM_TOOLS
packages/platform/
├── docker-compose.yml                       # 2b: the egress proxy's service, its network and volumes (and the packaged copy; also the generated and the development compose files)
└── projectdavid_platform/.env.example       # 2a: the coding settings, network off (the API and the sandbox read .env); 2b: the network's settings, off
tests/invariants/test_openai_compat.py       # phase 1; T048: INV-INF-15, the Responses API; T076: INV-INF-16, the Anthropic Messages API
tests/invariants/test_coding_agent.py        # 2a (INV-COD-01 to 11, INV-COD-18, PI-16); T045: INV-COD-27; T079: PI-20; T080: PI-21; T081: INV-COD-28
tests/invariants/test_coding_check.py        # T118, T119, T233 (INV-COD-41 to INV-COD-43)
tests/invariants/test_coding_together.py     # T122 (INV-COD-44)
tests/invariants/test_coding_terminal.py     # T125 to T127 (INV-COD-45 to INV-COD-47), with a real helper and a real bash
tests/invariants/test_coding_guide.py        # T128 (INV-COD-48)
tests/invariants/test_coding_skills.py       # T215, T216 (INV-COD-52)
tests/invariants/test_coding_tasks.py        # T217, T218 (INV-COD-53)
tests/invariants/test_coding_outside.py      # T141 to T145 (INV-COD-49 to INV-COD-51; INV-TOL-06 and INV-TOL-07 of 009), over the platform's real web tools, page reader and MCP client
tests/invariants/test_coding_condensation.py # phase 3 (INV-COD-12, INV-COD-13, PI-19 with GAP-53, INV-INF-02 with GAP-54)
tests/invariants/test_coding_context_room.py # T154, T155 (INV-COD-12 and INV-COD-13 where room is scarce)
tests/invariants/test_coding_long_runs.py    # T222 to T227 (INV-COD-55; INV-COD-12, INV-COD-13, INV-COD-38 and INV-COD-41 where restated)
tests/invariants/test_coding_capabilities.py # T085, T086 (INV-COD-32, INV-COD-34); INV-COD-33 is in test_coding_agent.py
tests/invariants/test_coding_cli.py          # the command line's own settings (INV-SDK-01)
tests/invariants/test_coding_model_calls.py  # INV-COD-35 to INV-COD-38
tests/invariants/test_coding_reply_ends.py   # INV-COD-39 and the ends of a reply on every worker
tests/invariants/test_coding_progress.py     # T219, T220 (INV-COD-54)
tests/invariants/test_coding_egress.py       # phase 2b, T131, T255, T257 (INV-COD-14 to INV-COD-16, INV-COD-60)
tests/invariants/test_coding_credentials.py  # T047 (INV-COD-29, INV-COD-30 and the restated rules)
tests/invariants/test_coding_egress_cache.py # T083 (INV-COD-31 and the restated rules)
tests/invariants/test_coding_revocations.py  # T253, T254 (INV-COD-59)
tests/invariants/test_coding_repositories.py # T256, T258 (INV-COD-61; INV-COD-22 and INV-COD-23 for the lists)
tests/invariants/test_sandbox_billing.py     # T242 to T252 (INV-COD-56 to INV-COD-58)
tests/invariants/test_capacity.py            # T260 (INV-COD-62; INV-ARC-19 of 001)
apps/core/tests/sandbox_isolation/test_coding_sessions.py  # 2a: hostile probes inside a real coding session; 2b: network probes; 2c: git probes over a stand-in host
apps/core/tests/sandbox_isolation/test_coding_check.py, test_coding_together.py  # T118, T120, T122, T233: the look and the groups inside a real coding session
apps/core/tests/sandbox_isolation/coding_network.py       # 2b: the CI job `image`'s check with the real internet, and the measurement
apps/core/tests/unit/test_coding_tool.py, test_sandbox_coding_route.py  # 2a: unit tests of Core's coding tool and the sandbox's route
tools/eval/swebench/                         # phase 4: instance lists, both arms, environment roots, outcomes, report
```

**Structure Decision**: the route is a router and a service in Core beside the inference router,
because it reuses Core's key check and Core's managed transport and must not become a second
transport. Sessions and workspaces live in the sandbox service, because that is where the isolation
seam and `runsc` are; Core only admits calls and holds the Run, its attempt and its Actions. The
guest helper runs inside the sandbox so that no path the guest controls is opened on the host.
The egress proxy is a container of its own (research D26) that runs Core's code from Core's API
image (research D44): the sandbox image does not hold Core's outbound policy (research E23), and a
proxy with no route to the platform's networks, with rules of its own namespace and no privilege,
is a second wall behind the address check. Condensation sits in the engine's context building, where the
legacy truncation is called for every other Run: a mixin of the engine beside the context mixin,
with its rules and reads in a service module that imports nothing of the engine. The client side is the SDK because it is the platform's published
client (spec 012) and works against the hosted platform and a self-hosted Core alike; the CLI is a
layer over it, so that no client reaches Core in a way the SDK cannot.

## Complexity Tracking

| Departure | Why it is needed |
|---|---|
| A spec folder that the catalogue does not name yet | this change is the design only; the registry checks the specs of catalogued contexts, and the context `coding` is catalogued by phase 2 (tasks.md); phase 1's rules belong to the specs of `identity` and `accounting` |
| Proposed ids written in a spec | the catalogue owns ids; every proposal says that the next free number is taken when it is catalogued |
| A sandbox that lives for one attempt instead of one execution | a persistent shell is what coding needs (research D15); the amendment is proposed above and the alternative is kept as a fallback (research, section 9) |
| A new container, the egress proxy (phase 2b) | a session's only path out must apply principle VI and must itself reach nothing of the platform; neither Core's API container, which is on the platform's networks, nor the sandbox image, which lacks the policy module, fits (research D26). As built it is a new service of Core's API image, not a new image (research D44) |
| A second proxy container, the git proxy (phase 2c) | a push needs a credential, which must not sit in the egress proxy (which holds no write credential and parses every session's traffic), in Core's API (on the platform's networks, and the holder of the app's key) or in the sandbox (beside untrusted code) (research D50, D53) |
| A credential that the platform holds for an owner's repository (phase 2c) | a push needs one; it is the narrowest that GitHub issues (one repository, its contents, one hour, per session), it never reaches a session, and the only long-lived secret is the operator's app key, which stays in the API (research D51, M18) |
| Two tables, where phases 1 to 2b add none (phase 2c) | a link and a binding must be facts that Core holds and that neither the sandbox service nor a client can change (research D52) |
| A pack reader in the git proxy (phase 2c) | refusing forced updates needs the pushed commits' ancestry, which the pack shows, with one question to the host where the pack's chain of parents leaves it; it is bounded, and M19 records the alternative that needs none (research D54) |
| A cache in the egress proxy's memory (T083) | the registries see every session at the platform's shared addresses, and each session of an owner fetches the same files again; the proxy is the one place that sees every download after it left the session and already has the owner gates, the bounds and the log; the cache is one owner's, bounded, off by default, holds no credential and writes nothing (research D91, R23) |
| A secret that the egress proxy holds for an owner's host (T047) | a private registry needs a secret in the request, and the proxy is the one place that sees the request after it has left the session; the secret is the owner's, one header for one exact host, read-only by protocol (nothing is uploaded or pushed with it) and in the proxy's memory for the session's life, where the alternative, a secret in the session, would give it to everything that runs there (research D90, R22) |
| A table and a program for what a proxy still has to be told (T253) | an owner who takes access away has to be able to rely on it, and a proxy can be away at that moment; a line in a log tells nobody, and a request cannot wait for a proxy to come back. The record outlasts a restart of either side, holds no secret, and is gone a day after it served |
| A deployment CA that guests trust | without ending TLS the proxy cannot hold requests to downloads, refuse credentials or check `Host` (research D25); the CA is trusted by guests only and its key stays in the proxy (research R9) |
| A second request header for keys | OpenAI clients send `Authorization: Bearer`; it is accepted on the two route groups only, through the one key check (research D5) |
| OpenAI's vocabulary at the edge of the route | it is the client's protocol; inside, the attempt, its statuses and its accounting are Core's (research D3) |
| Content (command output, diffs) in the coding frames of a Run's stream | a client cannot show the work as it happens without it; the frames go only to the stream of the request that drives the Run, are capped like the model's view and are never stored or logged (research D30, R12) |
| A route source other than managed models (`local`) | self-hosted deployments may have no managed models; the source is off by default, never billed by the platform, never a provider key, and serves a fine-tuned model only to its owner (research D31, D37, R13) |
| A fix to the Run path in a route's pull request (the owner check on fine-tuned models) | the route needs the check for its `local` source; adding it once in the resolver that both paths share closes PG-02 instead of leaving a second, weaker path (research D37) |
| A second change to the Run path in the route's pull request (a managed call runs to its end when its reader leaves) | decided on 2026-12-18 for the route, whose client may leave; the call is read in the managed transport that both paths share, so a Run stopped while the model answers settles the same way instead of keeping a hold that nothing settles (research D38, INV-INF-14) |
| Edits under `apps/` in phases 1 to 3 although the root `AGENTS.md` still says `apps/` is not edited | the same departure as in [014 plan](../014-agent-harness/plan.md#complexity-tracking): the monorepo is the source of truth since the cutover |

Beyond those, the shared decisions in [001 plan](../001-platform-baseline/plan.md#complexity-tracking)
apply.
