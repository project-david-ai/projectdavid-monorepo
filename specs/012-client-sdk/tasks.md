# Tasks: Client SDK (published language consumer)

**Input**: Design documents from `/specs/012-client-sdk/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds the task for this context's gap. The fix landed in this monorepo (the cutover
is done and the legacy repositories are archived), with regression tests in
`tests/invariants/test_sdk.py` and the SDK package, required mutants in
`mutation/kill_list.yaml` and a closed entry for its gap in `tests/invariants/invariants.yaml`; the
bracketed legacy repository name records where the code lived when the task was written. The same
work is ordered across contexts in [001 tasks](../001-platform-baseline/tasks.md) under the id
given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1)

## Phase 1: Baseline (done)

- [X] T001 Catalogue PI-11 under context `sdk` in `tests/invariants/invariants.yaml`
- [X] T002 [US1] Encode GAP-09 as a strict expected failure (PI-11) against a stand-in run API in `tests/invariants/test_sdk.py`
- [X] T003 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 1 invariant proved by 1 test function, 1 gap encoded; no mutant was required
until code enforced the rule.

## Phase 2: Convergence (remediation of registered gaps)

- [X] T004 [US1] GAP-09 (high): compare against the published status strings in `HttpRunMonitor` (`action_required` and the terminal set as plain strings), then add required mutants for the comparison [legacy: projectdavid (SDK)] (001: T030)

**Checkpoint**: PI-11 enforced: 3 test functions (20 cases) in `test_sdk.py`, 24 unit tests in the
SDK package, M-PI11-01 to M-PI11-10 killed, GAP-09 closed.

## Dependencies and execution order

- Phase 1 is complete; T004 is independent and landed (2026-12-12).

## Phase 3: Convergence

- [X] T005 Add a third PI-11 proof to `tests/invariants/test_sdk.py`, `test_the_sdk_monitor_keeps_watching_through_every_status_that_is_not_final`, that drives every published run status that is neither terminal nor `action_required` (`queued`, `in_progress`, `pending`, `processing` and `retrying`, taken from `RunStatus` so that a new status joins the proof), each as a string and as an enum value and followed by `completed`, and asserts that no action callback fires, that completion fires once with `completed` and that no error is reported; add required mutant M-PI11-10 (`retrying`, a status that is not final, listed with the terminal ones) mapped to it in `tests/invariants/mutation/kill_list.yaml` and re-render the contracts per FR-001 and Constitution VIII (partial)
- [X] T006 Make the stand-ins of `tests/invariants/test_sdk.py` and of `packages/sdk/tests/unit/test_run_monitor.py` return pending actions in the shape Core returns (`action_id`, `tool_call_id`, `tool_name`, `function_arguments`, `action_status`) instead of `{"id": ...}` per plan: Technical Context, Testing (partial)
- [X] T007 Add a unit test to `packages/sdk/tests/unit/test_run_monitor.py` that an exception raised by the action callback is reported through `on_error` as `Error fetching actions: ...` and that polling goes on, and update the `on_error` row of data-model.md to say that the fetch of the actions and the callback share one error path per spec: Edge Cases (partial)
- [X] T008 Update spec.md, plan.md, data-model.md and the Phase 2 checkpoint of tasks.md so that they count 3 test functions (20 cases), 10 required mutants (M-PI11-01 to M-PI11-10) and 24 unit tests in the SDK package, and so that AC2 and the data model say that a status that is not final never ends the monitor per SC-001 and SC-002 (partial)

## Phase 4: The coding agent's SDK surface (spec 016)

- [X] T009 Record the coding agent's SDK surface: the workspaces client and the coding events (016 phase 2a, INV-COD-18), `refused_hosts` (phase 2b) and the git client, `workspaces.create_from_repository` and `CodingResultEvent.pushes` (phase 2c, 016 T070), with no status added, so PI-11 is unchanged [done 2026-12-19]
- [X] T010 Record the coding agent's CLI and its ACP mode (016 T044 and T046): the console script `projectdavid-code` (`projectdavid.cli`), the `acp` extra, `workspaces.download_diff_bytes`, a stream refusal that carries Core's text, and the deletion of the files that `upload_directory` and `download_diff` make for their own use (016 E54); no status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_code_cli.py`, `tests/unit/test_code_acp.py`) [done 2026-12-19]
- [X] T011 Record the coding agent's pull requests from a session's branch (016 T074): `workspaces.open_pull_request` and the CLI's `--pull-request`, with no status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_workspaces_client.py`, `tests/unit/test_code_cli.py`, `tests/unit/test_code_acp.py`) [done 2026-12-19]
- [X] T012 Record the coding agent's other git hosts (016 T072): repositories on the deployment's git host (`<host>/<owner>/<name>`), the link's `host`, and the CLI's `--push` with a remote on that host, with no status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_code_cli.py`, over `tests/unit/scripted_deployment.py`) [done 2026-12-19]
- [X] T013 Record the coding agent's approve mode (016 T045): `CodingApprovalEvent` for the `coding_approval` frame, `actions.decide_coding_call` for Core's decision route, the outcomes `declined` and `expired` in `CodingResultEvent`, the CLI's `--approve` and the ACP mode's `approve` session mode; no status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_coding_events.py`, `tests/unit/test_coding_decision.py`, `tests/unit/test_code_cli.py`, `tests/unit/test_code_acp.py`, over `tests/unit/scripted_deployment.py`, which now waits for decisions as Core does) [done 2026-12-20]
- [X] T014 Record the coding agent's steering (016 T079): `runs.steer` for Core's steering route, `CodingSteeringEvent` for the `coding_steering` frame, and the CLI's lines typed while the agent works, with what the Run did not read offered as the next request; no status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_coding_steering.py`, `tests/unit/test_code_cli.py`, over `tests/unit/scripted_deployment.py`, which now queues and takes in messages as Core does) [done 2026-12-20]
- [X] T015 Record the coding agent's safe repeats in the CLI (016 T082): the CLI and its ACP mode apply a diff to the user's checkout through a journal beside their record (the diff to apply written first, the earlier record set aside once its diff is taken back, the journal made the record in one rename) and, before their next apply, settle one that a crash cut short from what the checkout holds, saying what they settled (`projectdavid.cli.code`: `apply_diff` with its record and `settle_apply`); the CLI's approve-mode answer that goes to the Run as a message is sent before the call is declined; no SDK method, event or status changes, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_code_cli.py`, which stops an apply at each of its steps) [done 2026-12-20]
- [X] T016 Record the coding agent's Runs that keep running when their stream closes (016 T080): `keep_running` on `stream_inference_response`, `stream_chunks` and `stream_events`, which follow a lost connection again from the last frame read, waiting longer between tries and raising at once what was never sent, a refusal or a Run with nothing to follow; `follow_run_stream`, `follow_chunks` and `follow_events` for Core's `GET /v1/runs/{run_id}/stream`; `CodingStreamEvent` for the `coding_stream` frame; the CLI and its ACP mode keep their Runs running, follow them again, show what they could not show and cancel the Run when the user stops it; no status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_kept_runs.py` over scripted transports, `tests/unit/test_code_cli.py` and `tests/unit/test_code_acp.py` over `tests/unit/scripted_deployment.py`, which now keeps Runs running, cuts connections and follows as Core does) [done 2026-12-20]
- [X] T017 Record the coding agent's explorer sub-runs (016 T081): `CodingExploreEvent` for the `coding_explore` frame, which keeps only well-typed fields; the CLI's `--explore`, which declares explorers and shows one line for each step of an explorer; the ACP mode's `--acp --explore`, one `search` tool call for each explore call; no status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_coding_events.py`, `tests/unit/test_code_cli.py` and `tests/unit/test_code_acp.py`, with scripted explore frames) [done 2026-12-20]
- [X] T018 Record the coding agent's network credentials (016 T047): `client.network_credentials` (`NetworkCredentialsClient`: `put_credential`, `retrieve_credential`, `list_credentials` and `delete_credential`, which never read a value back), the CLI's `--allow-host` and `--credential` (and their ACP counterparts), with the value of a credential never on a command line; no status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_network_credentials_client.py`, `tests/unit/test_code_cli.py` and `tests/unit/test_code_acp.py`) [done 2026-12-20]

## Phase 5: Convergence (2026-12-23)

- [X] T019 HIGH [US2] Take the command's settings from its user alone (GAP-108, INV-SDK-01, a new invariant; 016: T132): `projectdavid-code` starts in `projectdavid_code`, a package beside the SDK's, which turns off the reading of a `.env` file before it imports the SDK; `python -m projectdavid.cli.code` says how the command is started and does nothing; what importing the SDK does for a library's users is unchanged. Tests: `tests/invariants/test_coding_cli.py` (4 functions, 5 cases) and 2 functions of 3 cases in the package's own `tests/unit/test_code_cli.py`, and every test that starts the command starts it as pip installs it; M-SDK01-01 to -05 [done 2026-12-23]

**Checkpoint**: INV-SDK-01 enforced, GAP-108 closed. The change reaches users with the next release of
the `projectdavid` package.

## Phase 6: what a long coding task needs of its tools (2026-12-23)

- [X] T020 Record what a long coding task needs of its tools, and close GAP-102 (016 T129): `note`, `background` and `background_id` on `CodingCallEvent`, `CodingApprovalEvent` and `CodingExploreEvent`, and `background`, `new_session` and `guide` on `CodingResultEvent`; the CLI's and the ACP mode's words for them; the CLI's `--approve` shows the command that comes with a new start of the shell, which its question had left out, and asks what a yes does; no method or status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_coding_events.py`, `tests/unit/test_code_cli.py` and `tests/unit/test_code_acp.py`) [done 2026-12-23]

## Phase 7: what a coding Run asks outside its session (2026-12-23)

- [X] T021 Record what the client shows of a coding Run's web searches, pages and calls to MCP servers (016 T144): `query`, `url`, `page`, `server`, `name` and `arguments` on `CodingCallEvent` and `CodingApprovalEvent`; the CLI's and the ACP mode's line and question for each, with all the arguments of a server's tool above the question where they do not fit into the line, and the question in plan mode too; no method or status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_coding_events.py`, `tests/unit/test_code_cli.py` and `tests/unit/test_code_acp.py`, over `tests/unit/scripted_deployment.py`, which now sends such calls), and one in `tests/invariants/test_coding_outside.py` on the frames of the real engine [done 2026-12-23]

## Phase 8: all of a call that waits (2026-12-23)

- [X] T022 Show all of a call before the question about it, and close GAP-127 on the client's side (016 T157): the CLI's `--approve` shows every line of a command, of a change and of a server's arguments, with the size of a long one in its question, what nobody would see written out, and the call beside its question where the transcript goes to a file; the ACP mode writes such characters out and names them beside a diff; no method, field or status added, so PI-11 is unchanged; their tests are the package's own (`tests/unit/test_code_cli.py` and `tests/unit/test_code_acp.py`), and two in `tests/invariants` on the frames of the real engine [done 2026-12-23]

## Phase 9: skills and a task list (2026-12-25)

- [X] T023 Record what the client shows of a coding Run's skills and task list (016 T218): `CodingTasksEvent` for the
  `coding_tasks` frame, `skills` on `CodingResultEvent`, the CLI's lines for the list and at the end of a Run, and the
  ACP mode's plan; no method or status added, so PI-11 is unchanged; their tests are the package's own
  (`tests/unit/test_coding_events.py`, `tests/unit/test_code_cli.py` and `tests/unit/test_code_acp.py`) [done
  2026-12-25]

## Phase 10: Convergence (2026-12-26)

Found against `dev` at e0e16e4 by the reverse engineering of that day. The gap and invariant ids
are proposals that are not registered yet.

- [X] T024 HIGH [US1] The package asks for `projectdavid_common>=0.84.1` and imports `ReasoningEffort`, which 0.85.0 added, so an installation that keeps an older common (an upgrade of the SDK alone) satisfies pip and fails at `import projectdavid` (`packages/sdk/pyproject.toml:27`, `requirements.txt:16`; `packages/sdk/src/projectdavid/clients/runs.py:11`, `assistants_client.py:143`). Done when: the floor names 0.85.0 and a check of CI installs each package with its declared floors of the shared packages and imports it (FR-003, proposed INV-SDK-02, proposed GAP-218). Verified: probe (with common 0.84.1 on the path, the import raises `AttributeError`). [done 2026-12-26: INV-SDK-02 and GAP-218; the floor names 0.85.0, services names common 0.85.0 and orm 1.27.0, the `floors` job of CI installs each library at its floors; the check also found modules of orm and services that could never be imported, now removed; `tests/invariants/test_package_floors.py`, M-SDK02-01 to -04]

## Phase 11: Reply text is text (2026-12-29)

- [X] T025 HIGH [US3] The typed events take a reply's words as words: `_map_chunk_to_event` no longer decodes the
  text of a content frame, which no published Core needs (every one sends its own frames as themselves); INV-SDK-03,
  FR-004, `tests/invariants/test_sdk.py`, M-SDK03-01 to -03; three tests of the package that expected a status
  decoded from reply text now expect the text [done 2026-12-29]

## Phase 12: What the package gained since 2026-12-28 (2026-12-30)

- [X] T026 LOW Record three calls that reached the package with their features and stood in no document of this
  spec: `include_shared` of the thread lists (003: T041), `end_user`, `client.memories` and `MemoryStatusEvent`
  (020: T006) and `as_attachment` of a signed link (008: FR-021); no status added, so PI-11 is unchanged; their tests
  are the package's own (`tests/unit/test_threads_client.py`, `tests/unit/test_memories_client.py` and
  `tests/unit/test_files_client_signed_url.py`) [done 2026-12-30]

## Phase 13: One answer to a call (2026-12-30)

- [X] T027 MEDIUM [US4] The helpers that run an application's function (`clients/runs.py`) took a lost reply for a
  failed function: where Core's reply to the answer, or to the write of the call's end, did not come, they handed in
  an error as a second answer. They send the same answer once more now, and go on where only the end could not be
  recorded. Where no reply comes the second time either, they tell the program and hand in nothing else, and what a
  proxy says when it got no reply of Core's (502, 503, 504) is taken for just that. A call that has its answer is not
  run (Core refuses the claim, 005: T099). INV-SDK-04, FR-005, GAP-257; `tests/invariants/test_sdk.py`, which runs them
  against Core's own routes, M-SDK04-01 to -11 [done 2026-12-30]

## Phase 14: The log is the program's (2026-12-30)

- [X] T028 MEDIUM [US5] Take the SDK (25 modules) and the file service off the shared package's `LoggingUtility`, which
  wrote every line to the standard error of the program that used the SDK and each error to its standard output as
  well, and which raised a `TypeError` where an error's text held a percent sign. Each module has the standard logger
  of its own name; the INFO lines that quoted a conversation, a system message, a page or a search no longer do, and
  the monitor's line on a waiting call names the call instead of `None`; the helper stays for the releases of the SDK
  that import it, as the standard logger. The command-line client sets up its own log. INV-SDK-05, FR-006, GAP-258
  (001: T231); `tests/invariants/test_sdk.py`, M-SDK05-01 to -17; the package's README says how to see the log [done
  2026-12-30]

## Phase 15: Two older ways to answer that never did (2026-12-30)

- [X] T029 LOW [US4] Found while the repairs of T027 were read once more: `RunsClient.watch_run_events` gave its parser
  the event stream line by line, without the line ends that tell it where an event is over, so it never saw a call and
  never ran the function; `Entity.submit_function_call_output` failed on its first use and later handed in the
  Assistant's id as the answer. The first one executes the call that it hears of as `execute_delegated_action` does, in
  the thread that called it, so that an error reaches the program; the second one names its arguments. INV-SDK-04,
  GAP-259 (001: T232); `tests/invariants/test_sdk.py`, M-SDK04-12 to -14 [done 2026-12-30]

## Phase 16: What an independent reading found of Phases 13 and 14 (2026-12-31)

Another model read both with a fresh context before their release; nothing of what it found was released.

- [X] T041 MEDIUM [US4] The helpers (`clients/runs.py`), per FR-005: after an answer without a reply the program could not
  finish the call, because Core refused its next claim where it had the answer, and the function ran a second time where
  it had none; `poll_and_execute_action` stopped at the first call that another program had answered, and never came to
  the next; and a claim that Core refused, or whose reply was lost, was followed by an error as the call's answer. The
  SDK keeps an answer that nobody confirmed and hands it in again, passes over an answered call, and hands in nothing for
  a call that it did not claim. The four helpers go one way now. INV-SDK-04 restated; 2 new test functions in
  `tests/invariants/test_sdk.py` and 3 extended; 6 required mutants written anew and 4 new (M-SDK04-15 to -18). Core's
  half is 005: T121 [done 2026-12-31]
- [X] T042 LOW [US5] No warning and no error of the SDK's log quotes a message, the arguments or the result of a call, or a
  page, per FR-006: a tool's message without its call, arguments that were no JSON, a value that a schema refused and a page
  in place of a reply stood there in their own words, which Python shows on standard error by default. INV-SDK-05 restated;
  1 new test function of 6 cases; 6 required mutants (M-SDK05-18 to -23) [done 2026-12-31]

These repairs were read in the same way before their release, and the next two tasks are what that found.

- [X] T043 MEDIUM [US4] Finish a call wherever it stopped, per FR-005: a call whose claim got no reply was named to nobody any
  more by Core, so `poll_and_execute_action` and `watch_run_events` never came back to it, and its Run waited until its end;
  and where Core failed once (500), or refused the answer for the key (401) or for too many requests (429), the model was told
  that the result had been refused, though the function had done its work. The SDK keeps the whole call now, with its answer
  or without one, and goes on with it at the program's next try, unless the Run is over; every status of 5xx counts as no
  confirmation. INV-SDK-04 restated; 2 new test functions and 3 extended; 5 required mutants (M-SDK04-19 to -23), 11
  written anew [done 2026-12-31]
- [X] T044 LOW [US5] No line of the log quotes a reply that does not fit its schema, per FR-006: 21 lines wrote an error as
  it says itself, or with the place where it was raised, and the error of a value that does not fit quotes the value, a
  message for one. `clients/base_client.py::loggable` says of it what stood where; the name of a new user went from an
  ordinary line. INV-SDK-05 restated; 2 new test functions and 1 extended, one of which reads the code for a line that
  does without the function; 8 required mutants (M-SDK05-24 to -31) [done 2026-12-31]

## Phase 17: What comes with an installation (2026-12-31)

- [X] T045 LOW [US6] Take the server's part out of what a client installs, per FR-007 (GAP-265; INV-SDK-06, a new
  invariant): `projectdavid_common/utilities/check_admin_status.py` looked up in the server's database who is an
  administrator, and brought the ORM package, SQLAlchemy, PyMySQL, passlib and bcrypt into every installation of the SDK.
  Core's API has the same function already (`entities_api/utilities/check_admin_status.py`), and its tools' routes use it
  now; the training application, whose image ships without that package, has one of its own (`training/utilities/check_admin_status.py`).
  The function and both requirements left the shared package. CI follows the packages' own requirements, so a change of the
  tables starts no checks and no release of the clients any more (`tools/ci/packages.json`). 4 new test functions in
  `tests/invariants/test_package_floors.py`; 7 required mutants (M-SDK06-01 to -07) [done 2026-12-31]

## Phase 18: whose an Assistant is (2027-01-01)

- [X] T046 LOW [US2] Keep one Assistant for each declaration in the user's account, and say which are the command's, per
  FR-008 (GAP-272; INV-SDK-07, a new invariant): a machine that remembered nothing made another Assistant with the same name
  and the same tool. `cli/code.py` looks for the command's own in the account before it makes one, tells them by a mark in
  their metadata, and calls them `Weaver-SDK (<declaration>)`, the name that the maintainer chose; those of earlier versions
  get both, and a name that their owner chose stays. A declaration that names the default environment (`standard`)
  is the same one now: the command compared it with another name. 6 new test functions (10 cases) in
  `tests/invariants/test_sdk.py` and 11 in the package's `test_code_cli.py`; 21 required mutants (M-SDK07-01 to -21) [done
  2027-01-01]

## Phase 19: an SDK beside an older shared package (2027-01-01)

- [X] T047 LOW [US6] Ask for the Playground's chat assistant where only the SDK was updated. Since there are two such
  assistants (004: T014) the SDK named the kind to the schema of `projectdavid_common`, and one of an earlier release,
  which the SDK's requirement allows, refuses a field that it does not know, so that the call failed before it was sent.
  The kind is named now only where it is not the chat's, to the schema as to Core, and only the coding assistant needs
  the newer package. [done 2027-01-01: `clients/assistants_client.py`; the package's own `test_core_contracts.py`]

## Phase 20: a request that came too soon (2027-01-02)

- [X] T048 LOW [US2] Ask again after a 429 where the SDK asks again after an error of the server, per FR-009 (INV-ARC-18 of
  001; 001: T261). The proxy of the stack answered 503 to what came too soon, which the clients of Assistants, of tools and of
  the computer repeat; it answers 429 now. [done 2027-01-02: `_request_with_retries` in `assistants_client.py`, `tools.py` and
  `computer_client.py`; 1 test function of 3 cases in `test_request_allowance.py`, M-ARC18-15 to M-ARC18-17]
