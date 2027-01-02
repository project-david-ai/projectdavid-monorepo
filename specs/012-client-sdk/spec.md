# Feature Specification: Client SDK (published language consumer)

**Feature Branch**: `012-client-sdk`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Client SDK bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

**Updated**: 2026-12-26, reverse engineered again from `dev` at e0e16e4: reasoning effort,
instructions sent only when given, the training clients and the package's requirements (FR-003).

**Updated**: 2026-12-29: the typed events take a reply's words as words (User Story 3, FR-004).

**Updated**: 2026-12-30, compared with `dev` at 4607329a: what the package gained since 2026-12-28 (shared
threads, an agent's memory, links that save a file) is under Assumptions. The helpers that run an application's
functions give a call one answer (User Story 4, FR-005). The SDK leaves the log to the program that uses it
(User Story 5, FR-006).

**Updated**: 2026-12-31: whoever installs the SDK installs no part of the server (User Story 6, FR-007).

**Updated**: 2027-01-01: the command-line client keeps one Assistant for each declaration in its user's account and says
which are its own (User Story 2, FR-008).

The `projectdavid` SDK is the main client of the platform. It conforms to the run status language
that Run execution ([005](../005-run-execution/spec.md)) publishes; its `HttpRunMonitor` polls a
run and calls back when the status changes, when a tool call is required and when the run ends.
Its rule is the process invariant `PI-11` in [contracts/invariants.md](contracts/invariants.md),
proved by `tests/invariants/test_sdk.py`. The code did not keep the rule until GAP-09 was closed
on 2026-12-12. The package also ships the coding agent's command-line client
([016](../016-coding-agent/contracts/clients-and-self-hosting.md), section 5), whose settings are
its user's alone (INV-SDK-01, proved by `test_coding_cli.py`, since 2026-12-23), and which finds its own
Assistants again (INV-SDK-07, since 2027-01-01).
A developer can also read a run's stream as typed events (`stream_events`, `follow_events`); what
a model writes in its reply is never one of the other events (INV-SDK-03). The package's helpers run
the application's function for a call and hand its result in, once (INV-SDK-04). What the package logs goes
where the application sends its log (INV-SDK-05).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - My client sees tool calls and completion (Priority: P1)

A developer starts a run with the SDK and uses the run monitor to react: run their tool when the
run asks for one, and handle the result when the run finishes.

**Why this priority**: while the mismatch lasted (GAP-09, high, closed on 2026-12-12), clients
that used the monitor never ran their tools and never saw completion, so their runs stalled until
they expired.

**Independent Test**: `cd tests/invariants && python -m pytest test_sdk.py -k sdk_monitor`.

**Acceptance Scenarios**:

1. **Given** a run that moves `queued`, `in_progress`, `action_required`, `completed`, **When**
   the monitor polls it, **Then** the action-required callback fires once with the pending
   actions, the completion callback fires once with `completed`, and no error is reported,
   whether the statuses arrive as strings or as enum values (PI-11).
2. **Given** a run that ends `completed`, `failed`, `cancelled` or `expired`, **When** the monitor
   polls it, **Then** the completion callback fires once with that status and the monitor stops
   polling (PI-11; the test drives each of the four, as strings and as enum values).
3. **Given** a run in any other published status (`queued`, `in_progress`, `pending`,
   `processing` or `retrying`), **When** the monitor polls it, **Then** it keeps watching: no
   completion and no action callback fire until the run ends (PI-11; the test takes these
   statuses from `RunStatus`, so a newly published status joins the proof).

### User Story 2 - The command works with my settings (Priority: P1)

A developer starts `projectdavid-code` in a repository, their own or somebody else's. It speaks to
the platform that they named, with their key and their model.

**Why this priority**: the command holds the developer's key, and a repository is written by many
people.

**Independent Test**: `cd tests/invariants && python -m pytest test_coding_cli.py`.

**Acceptance Scenarios**:

1. **Given** the SDK in a virtual environment inside a checkout that has a `.env` file, **When** the
   developer starts the command with the address and the key in the environment, **Then** it speaks
   to that address with that key and opens no `.env` file (INV-SDK-01).
2. **Given** the same checkout and no key, or no model, in the environment, **When** the command
   starts, **Then** it says which setting is missing and sends nothing (INV-SDK-01).
3. **Given** a developer who used the command on one machine, **When** they start it on another, or after its file of
   what it remembers is gone, **Then** it works with the Assistant that it made before, and their account holds no second
   one of the same name; every Assistant that they made themselves is as it was (INV-SDK-07).

### User Story 3 - My application acts only on the platform's events (Priority: P1)

A developer reads a run as typed events: shows the reply, offers the files that the run made and
runs the tools that it asks for.

**Why this priority**: a model writes its reply from whatever it has read, and an application acts
on an event.

**Independent Test**: `cd tests/invariants && python -m pytest test_sdk.py -k "reply_text or cores_own"`.

**Acceptance Scenarios**:

1. **Given** a reply whose words are a JSON object shaped like a tool call, a file or a status,
   **When** the application reads the run's events, **Then** it gets one content event that holds
   those words exactly (INV-SDK-03).
2. **Given** a frame of Core's own for a tool call, a file or a failed run, **When** it arrives,
   **Then** the application gets that event (INV-SDK-03).

### User Story 4 - My function answers a call once (Priority: P2)

A developer hands the SDK a function (`event.execute(handler)`, `execute_pending_action`,
`execute_delegated_action`, `watch_run_events` or `poll_and_execute_action`). The SDK claims the call, runs the
function and hands in what it returned; all but the last record how it ended as well.

**Why this priority**: a network loses replies. A helper that takes a lost reply for a failed function
tells the model that work failed which was done, and a function may be one that must not run twice.

**Independent Test**: `cd tests/invariants && python -m pytest test_sdk.py -k "answer or its_error or
confirmed or a_run_that_is_over"`.

**Acceptance Scenarios**:

1. **Given** a function that returned, **When** Core's reply to its answer is lost, **Then** the SDK sends
   the same answer once more, and the thread holds it once (INV-SDK-04; Core's side is INV-RUN-23 of
   [005](../005-run-execution/spec.md)).
2. **Given** an answer that Core has, **When** the write of the call's end fails, **Then** the call counts as
   handled and the run goes on; the failure is a warning in the application's log (INV-SDK-04).
3. **Given** a function that raises, **Then** its error is the answer, and the call is recorded as failed
   (INV-SDK-04).
4. **Given** a call that another program has answered, **When** an application would run it, **Then** its
   function is not run and the helper raises Core's 409. A helper that looks for calls by itself goes on to the
   next one of the Run (INV-SDK-04).
5. **Given** a function that returned, **When** Core does not confirm the answer the second time either, **Then**
   the helper raises an error of the network that names the call, and hands in nothing else: the model is not
   told that work failed which was done. Where Core takes no answer now, because the key is no longer valid or too many
   requests came, the helper raises that. **When** the program tries again, **Then** the same answer is handed in, and
   the function does not run a second time (INV-SDK-04).
6. **Given** a program that runs its function by itself, **When** it hands in the answer through the entity's
   `submit_function_call_output`, **Then** the thread holds that answer under the call that it names
   (INV-SDK-04).
7. **Given** a call that Core does not let the program claim, or whose claim it did not confirm, **Then** the function is
   not run, nothing is handed in for the call, and the program is told. **When** the program tries again after a claim
   that was not confirmed, **Then** the function runs, unless the Run is over by then (INV-SDK-04).

### User Story 5 - My program's log is mine (Priority: P2)

A developer builds the SDK into a program: a service that keeps a log, or a tool whose output another
program reads.

**Why this priority**: until 2026-12-30 the SDK wrote every step to the program's standard error and each error
to its standard output as well, whole conversations among them, and an error whose text held a percent sign
reached the program as a `TypeError` (GAP-258).

**Independent Test**: `cd tests/invariants && python -m pytest test_sdk.py -k "leaves_the_log or sdks_warnings
or line_of_the_sdk or line_about"`.

**Acceptance Scenarios**:

1. **Given** a program that sets up no logging, **When** it uses the SDK and a request fails, **Then** its
   standard output holds nothing of the SDK's, its standard error shows the warnings and errors alone, and the
   error that it gets is the request's own (INV-SDK-05).
2. **Given** a program that keeps its log at INFO, **When** it reads a conversation, answers a call, watches a run
   or searches the web through the SDK, **Then** the lines say what was done and for which id, and none quotes a
   message, a system message, a call's arguments, a page or a search (INV-SDK-05).
3. **Given** the command-line client, **When** it runs, **Then** it shows the SDK's warnings, and with `--verbose`
   every line, on standard error (INV-SDK-05).
4. **Given** a value that does not fit its schema, one that the program hands in or one of Core's reply, **Then** the
   line about it names its place and what is wrong with it, and does not quote it (INV-SDK-05).

### User Story 6 - I install a client, not a server (Priority: P2)

A developer adds `projectdavid` to an application. What comes with it has to be downloaded, fits beside the
application's own packages or does not, and is searched for known flaws from then on.

**Why this priority**: until 2026-12-31 the shared package held one function that looks up in the server's database
whether a user is an administrator. For it an installation of the SDK brought the definitions of the server's tables, a
database toolkit, its driver and two packages that hash passwords (GAP-265). None of them is of use to an application.

**Independent Test**: `cd tests/invariants && python -m pytest test_package_floors.py -k "server or administrators"`.

**Acceptance Scenarios**:

1. **Given** an empty environment, **When** the SDK is installed from the package index, **Then** neither it nor the
   shared package has asked for the server's tables, database toolkit, driver, password hashing or storage
   (INV-SDK-06).
2. **Given** an environment without these packages, **When** any module of the SDK or of the shared package is imported,
   **Then** it loads; the editor's mode of the command-line client needs its own extra, `acp`, as before (INV-SDK-06).
3. **Given** a route of Core's API or of its training application that only an administrator may use, **When** another key
   calls it, **Then** it is refused, by the application's own look at who owns the key (INV-SDK-06).

### Edge Cases

- The server's enum member is `pending_action` but its published value is `action_required`; a
  client must compare against the published string.
- Before GAP-09 was closed, `HttpRunMonitor.TERMINAL_STATUSES` was a tuple that wrapped a set, so
  a status string was never a member, and `ACTION_REQUIRED_STATUS` was the tuple
  `("pending_action",)`, which no status string equals. They are now a frozenset of the four
  published terminal strings and the string `"action_required"`, both taken from the values of
  `StatusEnum`, and the monitor reduces each poll's status, a string or an enum member, to its
  published string before it compares. The callbacks still receive the status as the run
  carried it.
- While a run stays in `action_required`, the action callback is called again on every poll that
  finds it waiting, with the actions still pending (the monitor is level-triggered, and the
  callback runs on the monitor's own thread). A client that hands the work to another thread
  should mark the action `processing` first, as `RunsClient.poll_and_execute_action` does, or
  the next poll can hand it the same action again.
- The terminal vocabulary of runs, the ledger, the reconciler and erasure is one set, checked by
  INV-ARC-02 in [001](../001-platform-baseline/spec.md); this spec covers the SDK's side.
- Importing the SDK reads the nearest `.env` file above the SDK's own folder, for the programs that
  use it as a library: eight of its modules, and one of `projectdavid_common`, do so when they are
  imported. That is unchanged. The command turns it off for its own process before it imports the
  SDK (INV-SDK-01).
- A release of the SDK up to 1.134 asks `projectdavid_common` for the helper that wrote its log, and installs with
  the newest release of that package. The helper is still there, as the standard logger and no more, so such an SDK
  stops printing once `projectdavid_common` is upgraded; its lines still quote conversations at INFO.
- No release of the SDK imports the function that left the shared package on 2026-12-31, so each of them gets the smaller
  installation with a new `projectdavid_common`. An environment that exists keeps the five packages after an upgrade:
  pip removes nothing that is no longer asked for.
- Core up to 1.97 imports that function from the shared package. Its images name the exact release of the shared package
  that they hold, so they keep it. A Core of that age that somebody installs from its source beside a newer shared package
  does not start.
- The image of the sandbox installs the SDK, and the programs that agents run there could import the five packages for that
  reason alone. The image names SQLAlchemy itself now, which a program that works with data may need. The other four leave
  it with its next build.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (published language): The SDK run monitor MUST recognise every status the server
  publishes, including `action_required` and each terminal status. Invariant: PI-11 (enforced;
  GAP-09 closed on 2026-12-12).
- **FR-002** (the command's settings): The command-line client MUST take its settings from its
  options, from the environment that it was started with and from what it remembers itself, and MUST
  open no `.env` file. Invariant: INV-SDK-01 (enforced; GAP-108 closed on 2026-12-23).
- **FR-003** (requirements): The package's requirements MUST name releases of the shared packages
  that hold every name it imports. The same holds for every library of the repository, and CI
  installs each at its floors and imports all of it (`tools/ci/floors.py`). Invariant: INV-SDK-02
  (enforced; GAP-218 closed on 2026-12-26, [tasks.md](tasks.md) T024).
- **FR-004** (reply text): The typed events MUST make a status, a file or a tool call only of a
  frame that is one itself. A frame of reply text MUST become a content event that holds the words
  exactly, whatever shape they take. Invariant: INV-SDK-03 (enforced).
- **FR-005** (one answer to a call): A helper that runs an application's function for a call MUST hand in
  one answer: what the function returned, its error where it failed, or the reason where what it returned was
  refused. Where Core did not confirm a claim or an answer (no reply, or a status of 5xx), it
  MUST send the same one once more, never another, and where it is not confirmed again it MUST tell the program and hand
  in nothing else. It MUST keep a call whose claim or answer was not confirmed, or that Core does not take now (401, 429),
  and go on with it when the program comes back to the call, or looks for calls of that Run, without running a function
  that has run; where it has not, it MUST NOT run it for a Run that is over. Where the call's end could not be recorded, it
  MUST leave the answer as it is and report the call as handled. It MUST NOT run or answer a call that it could not
  claim, as one that has its answer: it MUST tell the program or, where it looks for calls by itself, go on to the
  next. Invariant: INV-SDK-04 (enforced; GAP-257 and GAP-259 closed on 2026-12-30, [tasks.md](tasks.md) T027, T029,
  T041 and T043).
- **FR-006** (the log): The SDK MUST log through Python's `logging`, under its modules' names, and MUST NOT print
  or give a logger a handler or a level. No line above DEBUG MUST quote what people, models or pages say: one about a
  value that does not fit, in a request or in a reply, names its place and what was wrong with it. Logging an error MUST
  NOT replace it by another. The command-line client MUST show the SDK's warnings, and every line with `--verbose`, on
  standard error. Invariant: INV-SDK-05 (enforced; GAP-258 closed on 2026-12-30, [tasks.md](tasks.md) T028, T042 and
  T044).
- **FR-007** (what comes with it): Neither the SDK nor the shared package MUST ask for a part of the server: its tables,
  its database's toolkit and driver, its hashing of passwords or its storage. Every module of both MUST load without
  them. A question that only the server can answer, as whether the owner of a key is an administrator, MUST be asked by
  the server's own code. Invariant: INV-SDK-06 (enforced; GAP-265 closed on 2026-12-31, [tasks.md](tasks.md) T045).
- **FR-008** (the command's own Assistants): The command-line client MUST work with one Assistant of its user's account for
  each coding declaration, and MUST mark it in its metadata as its own. Before it makes one it MUST look for its own among
  the user's Assistants: by the mark, or, for one that an earlier version made, by its fixed instructions and its only tool,
  never by a name. It MUST take the newest of several that are alike. It MUST NOT use or change any other Assistant, nor a
  name that the user gave to one of its own. What it cannot bring up to date or cannot read MUST NOT stop it. Invariant:
  INV-SDK-07 (enforced; GAP-272 closed on 2027-01-01, [tasks.md](tasks.md) T046).
- **FR-009** (a request that came too soon): The clients of Assistants, of tools and of the computer repeat a request that
  the server failed, twice and with a growing wait. They MUST do so after a 429 as well: nothing was done with that request.
  Every other client hands the refusal to the program, which reads in `Retry-After` when to ask again. Invariant:
  INV-ARC-18 of [001](../001-platform-baseline/spec.md) (GAP-276, [tasks.md](tasks.md) T048).

### Key Entities *(include if feature involves data)*

- **RunMonitor** (`HttpRunMonitor`): run id, polling interval, callbacks for status change,
  action required, completion and error.
- **EventStream** (`SynchronousInferenceStream`): a run's stream as typed events.
- **RunsClient**: a run's routes, and the helpers that run an application's function for a call.
- **CommandLineClient** (`projectdavid-code`): its options, its environment, its own record of
  the model, the Assistants and the threads per deployment, and the Assistants that it made in its user's account.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: PI-11 is proved by at least one test (3 test functions, 20 cases: the action and
  completion path, each terminal status and each status that is not final, each as strings and
  as enum values); checked by `test_registry.py`.
- **SC-002**: GAP-09 (high) is closed (2026-12-12), detected by its strict expected failure
  turning into an unexpected pass, and the monitor's status comparison has 10 required mutants
  (M-PI11-01 to M-PI11-10), all killed, beside 24 unit tests in the SDK package.
- **SC-003**: INV-SDK-01 is proved by 4 test functions (5 cases) that start the command as pip
  installs it, in a process of its own, from an environment inside a checkout, and by 3 cases of the
  SDK package's own tests, one of them for the editor's mode; 5 required mutants (M-SDK01-01 to -05)
  are killed.
- **SC-004**: An installation that satisfies the package's requirements imports it: INV-SDK-02 is
  proved by 5 test functions (6 cases), 4 required mutants (M-SDK02-01 to -04) are killed, and the
  `floors` job of CI installs each library at its floors. GAP-218 (high) is closed (2026-12-26).
- **SC-005**: INV-SDK-03 is proved by 2 test functions (8 cases) that read the events through
  `stream_events`, one of them also framing each event as Core's inference route does; 3 required
  mutants (M-SDK03-01 to -03) are killed.
- **SC-006**: INV-SDK-04 is proved by 10 test functions (78 cases) that run the helpers against Core's own
  routes and lose claims, answers and replies on the way; 23 required mutants (M-SDK04-01 to -23) are killed.
  GAP-259 (low) is closed (2026-12-30).
- **SC-007**: INV-SDK-05 is proved by 6 test functions (23 cases): two start a program of their own and read its
  output, one keeps the log of a conversation, a call, a watched run, a new user and the web's tools, two give the SDK
  requests and replies that do not fit and look for them in the log, and one reads every line of the SDK that can write an
  error of a kind that is not known; 31 required mutants (M-SDK05-01 to -31) are killed. GAP-258
  (medium) is closed (2026-12-30).
- **SC-008**: An installation of the SDK holds 26 packages (31 before) and takes 16 MB of disk (38 MB before), measured in
  empty environments on 2026-12-31. INV-SDK-06 is proved by 4 test functions (5 cases); 7 required mutants (M-SDK06-01 to
  -07) are killed. GAP-265 (low) is closed (2026-12-31).
- **SC-009**: INV-SDK-07 is proved by 6 test functions (10 cases), five of which start the command's own code on several
  machines of one user against Core's own routes; 21 required mutants (M-SDK07-01 to -21) are killed, and 11 more test
  functions of the package drive the whole command. GAP-272 (low) is closed (2027-01-01).

## Assumptions

- The code on `dev` at 25af2f7 was the behaviour specified; GAP-09 was remediated in this
  monorepo after the cutover (2026-12-12), and the fix reaches users with the next release of the
  `projectdavid` package.
- The suite drives the monitor against an in-process stand-in for the run API; no network.
- Core sends every frame of its own as a chunk of the stream itself, never as the text of a
  reply, in every Core image that the project has published (1.25.0 to 1.95 were read).
- Other SDK clients (threads, files, vector stores, MCP) carry no catalogued invariant; they
  inherit the server's rules.
- The agent harness ([014](../014-agent-harness/spec.md)) adds no status, so PI-11 is unchanged,
  and the SDK has no method for its progress route (`GET /v1/runs/{run_id}/harness`); adding one
  releases the package (014 tasks, T021).
- A client that writes one of the engine's reserved Run metadata keys now gets a 422 and nothing
  changes ([015](../015-execution-authority/spec.md), INV-AUT-03); so does a field patch that names
  `current_turn` (INV-AUT-14), an Assistant with a function named like a scratchpad or delegation
  tool (INV-AUT-13), and a message that names an Assistant its writer may not use (404,
  INV-AUT-15). The SDK sends none of them. Key creation takes one optional query parameter,
  `read_only`, which makes a key that may only read (INV-AUT-11); the SDK does not send it yet
  (adding it releases the package, 015 research, M12). No status and no route is added, and PI-11
  is unchanged.
- The coding agent ([016](../016-coding-agent/contracts/clients-and-self-hosting.md)) adds no
  status either. Its SDK surface is the workspaces client and the typed events of a Run's coding
  frames (phase 2a; the mapping is INV-COD-18, in the context `coding`), `refused_hosts` in
  `CodingResultEvent` (phase 2b) and, since phase 2c (2026-12-19), `client.git` for the owner's
  linked GitHub account (`start_github_link`, `complete_github_link`, `retrieve_github_link`,
  `delete_github_link`), `workspaces.create_from_repository` and `pushes` in `CodingResultEvent`
  (each push's branch, outcome and commit ids). Like the workspaces client, the git client is
  synchronous; it never sees a token, since the sign-in's code goes to Core, which keeps none.
  They reach users with the next release of the `projectdavid` package; an older SDK keeps
  working, since Core's answers and frames only gain fields.
- The package also ships the coding agent's command-line client (016 T044 and T046, 2026-12-19):
  the console script `projectdavid-code` (`projectdavid.cli.code`) and its Agent Client Protocol
  mode for editors (`projectdavid.cli.acp_agent`, behind the optional `acp` extra, which also
  joins the `dev` extra so that CI tests it). With them come `workspaces.download_diff_bytes` (a
  diff as it is, for binary patches) and a change to `stream_inference_response`: a stream that
  Core refuses now raises with Core's text in its response, where the response had no body before.
  `workspaces.upload_directory` and `workspaces.download_diff` now delete the file that each made
  for its own use (the uploaded archive, the exported diff) once Core has answered; before, every
  call left one in the owner's Files (016 research E54). No status and no route is added, and PI-11
  is unchanged.
- Pull requests from a coding session's branch (016 T074, 2026-12-19): `workspaces.open_pull_request`
  asks Core to open one on GitHub from the workspace's branch (Core's route
  `POST /v1/threads/{thread_id}/workspace/pull-request`, INV-COD-25 in the context `coding`) and
  answers its number, address, branches and whether it was opened or found open; the CLI's
  `--pull-request` uses it after a Run with `--push`. The SDK never sees a token for it. No status
  is added, and PI-11 is unchanged.
- The operator's git host (016 T072, 2026-12-19): a repository is named `<host>/<owner>/<name>` on
  the deployment's git host, which `git.retrieve_github_link()` answers as the link's `host`
  (github.com unless the operator serves a GHE.com subdomain or a GitHub Enterprise Server); the
  CLI's `--push` takes a remote on that host (`https://`, `ssh://` or the `user@host:` form) and
  refuses a remote on a host other than github.com that the owner's link is not on. No method, no
  status and no route is added, and PI-11 is unchanged.
- Approve mode (016 T045, 2026-12-20): a coding call of an approve-mode Run that waits for its
  owner's decision arrives as `CodingApprovalEvent` (the `coding_approval` frame: the call's id,
  tool and operation, how long it waits, and the command or the change it would make), and
  `actions.decide_coding_call(action_id, approve)` answers it through Core's
  `POST /v1/actions/{action_id}/decision` (INV-COD-27 in the context `coding`); a call that did not
  run ends with the outcome `declined` or `expired` in `CodingResultEvent`. The CLI's `--approve`
  and the ACP mode's `approve` session mode ask the user before each such call. No status is
  added, and PI-11 is unchanged; an older SDK skips the new frame, so a Run in approve mode needs
  this release to be answered.
- Steering (016 T079, 2026-12-20): `runs.steer(run_id, content)` sends the owner's message to a
  coding Run that works through Core's `POST /v1/runs/{run_id}/steering` (PI-20 in the context
  `coding`), refusing an id that is not a Run's and blank content before any request, and the
  `coding_steering` frame arrives as `CodingSteeringEvent` (`taken` with the ids of the messages
  that a turn boundary took in, `left` with those that the Run did not take in before it
  completed). The CLI sends the lines typed while the agent works, sends an answer other than yes
  or no to an approve-mode question with the decline, and offers what the Run did not read as the
  next request; the ACP mode sends none. No status is added, and PI-11 is unchanged; an older SDK
  skips the new frame.
- Runs that keep running when their stream closes (016 T080, 2026-12-20): `keep_running=True` on
  `stream_inference_response`, `stream_chunks` and `stream_events` (a streamed coding Run only;
  `ValueError` without a stream) asks Core that the Run go on when its stream closes, and the SDK
  then follows the Run's stream again after a lost connection, from the last frame read
  (`Last-Event-ID`), waiting 1, 2, 4, 8 and 16 seconds between tries and starting again after each
  frame; a request that never left, a refusal and a Run with nothing to follow are raised at once.
  `follow_run_stream(run_id, after=None)`, `follow_chunks` and `follow_events` follow such a Run
  from any process of its owner, and the `coding_stream` frame arrives as `CodingStreamEvent`
  (`lost` with how many frames, `omitted` with a frame's size, `worker_lost`, `ended`, `gone`). The
  CLI and its ACP mode stream their Runs this way, follow them again and say what they could not
  show, and cancel the Run themselves when the user stops it. No status is added, and PI-11 is
  unchanged; without `keep_running` a request is sent as before.
- Explorer sub-runs (016 T081, 2026-12-20): an Assistant declares explorers with `"explore": true`
  in its coding tool, and the `coding_explore` frame of a Run's stream arrives as
  `CodingExploreEvent` (`event`: `started`, `refused`, `explorer_started`, `explorer_call`,
  `explorer_finished` or `finished`, with the fields of each: how many tasks, the explorer's number
  and Run id, its command or path, its outcome and the length of its report, never a task or a
  report); a field of the wrong type is left out. The CLI's `--explore` declares explorers and
  shows one line for each step of an explorer, and the ACP mode's `--acp --explore` shows each
  explore call as one tool call of kind `search`. No status is added, and PI-11 is unchanged; an
  older SDK skips the new frame.
- Network credentials (016 T047, 2026-12-20): `client.network_credentials` (the client
  `NetworkCredentialsClient`, synchronous like the workspaces and git clients) stores, reads,
  lists and deletes an owner's credentials for hosts (`put_credential(host, kind=..., value=...)`,
  `retrieve_credential`, `list_credentials`, `delete_credential`); it never reads a value back,
  since Core never returns one, and it checks only what it can without a Core (a host name, a
  known kind, a value). An Assistant's coding tool names the hosts that carry a credential with
  `"credentials"`. The CLI's `--allow-host HOST` adds a host to the session's list and
  `--credential HOST` names a host whose stored credential the session's requests carry, each
  implying the network level; the value of a credential is never on a command line. No status is
  added, and PI-11 is unchanged.
- What a long coding task needs of its tools (016 T129, 2026-12-23): `CodingCallEvent`,
  `CodingApprovalEvent` and `CodingExploreEvent` carry `note` (what the model says that the call is
  for, or `None`), `background` (whether its command starts in the background) and `background_id`
  (the number of the command there that the call is about); `CodingResultEvent` carries `background`
  (the ends that the answer told and the commands that still run, each by the call that started it),
  `new_session` (whether this session took another one's place, so that nothing of the last one
  runs) and `guide` (the repository's file for agents that the model was given with the answer, by
  its name and its size); a field of the wrong type is left out, and one that Core did not send is
  `None`. The CLI and the ACP mode say all of it in words. They also show all that a waiting call
  would run: the CLI's `--approve` showed a call that starts the shell again and brings a command
  with it without that command, and its question now says what a yes does. No method and no status is
  added, and PI-11 is unchanged; an older SDK leaves the new fields out.
- What a coding Run asks outside its session (016 T144, 2026-12-23): `CodingCallEvent` and
  `CodingApprovalEvent` carry `query` (the words of a web search, or what is looked for on a page), `url`
  and `page` (a page that is read), and `server`, `name` and `arguments` (a tool of an MCP server, and all
  that it is given, as JSON text), each `None` where a call has none. The CLI and the ACP mode say them in
  the line of the call and ask about them before they are sent, in approve mode and, for a server's tool,
  in plan mode; what does not fit into the line stands above the question in full. Neither declares web
  access or an MCP server for the Assistants that it makes: they show such calls of an Assistant whose owner
  did. No method and no status is added, and PI-11 is unchanged. An older SDK shows such a call by its
  function's name alone and asks its old question, so a deployment whose owners use these tools updates
  its clients with Core.
- All of a call that waits (016 T157, 2026-12-23): the texts of a `CodingApprovalEvent` are whole. The CLI and
  the ACP mode show every line of them before they ask, where the CLI had shown 40 of each text; the CLI says in
  its question how many there are, writes out what nobody would see in them, and writes the call beside its
  question where the transcript goes to a file or a program. No method, field or status is added, and PI-11 is
  unchanged.
- Skills and a task list (016 T218, 2026-12-25): the `coding_tasks` frame arrives as `CodingTasksEvent` (`tasks`:
  the whole list, each with its `title`, `status` and, when it has them, `notes`; an entry of another shape is left
  out), `CodingResultEvent` carries `skills` (`count` and `names` of the repository's skills that the model was
  told of), and a call of `invoke_skill` names the skill in `CodingCallEvent.name`. The CLI prints the list when it
  changes and says at the end which tasks are done and which are not, and the ACP mode sends it as the agent's
  plan. No method and no status is added, and PI-11 is unchanged; an older SDK skips the new frame.
- Reasoning effort (since 2026-12-24): `assistants.create_assistant` and `update_assistant`,
  `runs.create_run` and the inference stream methods take `reasoning_effort` (`none`, `low`,
  `medium`, `high`, `xhigh` or `max`, `projectdavid_common`'s `ReasoningEffort`); the server
  decides what a model supports. `runs.create_run` sends `instructions` only when the caller gives
  them. No status is added, and PI-11 is unchanged.
- Shared threads (003 T041, 2026-12-28): `threads.list_threads` and `threads.list_thread_records` list the
  threads that the user owns, as Core does since then (INV-CNV-14), and `include_shared=True` adds those that
  others share with the user. The parameter is sent only when it is asked for, so nothing changes against an
  older Core, whose list held both.
- An agent's memory ([020](../020-agent-memory/spec.md), 2026-12-28): `threads.create_thread(end_user=...)` names
  the end user whom a thread serves, in the thread's metadata, and refuses a name that differs from one in
  `meta_data`. `client.memories` (`MemoriesClient`: `list_memories`, `delete_memory`, `delete_memories`) lets the
  owner read and delete what agents saved; it writes nothing, and deleting everything has to be asked for by name
  (`delete_all=True`). The `memory_status` frame arrives as `MemoryStatusEvent` (`state` is `saved`, `deleted` or
  `off`, with the note or the reason). No status is added, and PI-11 is unchanged; an older SDK skips the frame.
- Links that save a file (008 FR-021, 2026-12-29): `files.get_signed_url(as_attachment=True)` asks for a link that
  saves the file whatever its type. The parameter is sent only when it is given, and a Core that does not know it
  answers a link as before.
- `client.datasets`, `client.training`, `client.registry`, `client.deployments` and the legacy
  `client.models` call the training application ([010](../010-training/spec.md)); no invariant of
  this context covers them.
