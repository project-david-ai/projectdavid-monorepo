# Domain invariant suite

Executable form of the constitution (`.specify/memory/constitution.md`) and of the domain model
in `specs/` (the overview in `001-platform-baseline/`, one spec per bounded context in `002` to
`017`, `019` and `020`). Every invariant in `invariants.yaml` is proved by at least one
test here; known gaps are strict expected failures; `mutation/kill_list.yaml` lists the faults
the suite is required to catch, with the rest of the same list in `mutation/kill_list_*.yaml`
(`kill_list_identity.yaml` holds identity, conversation and agent configuration, `kill_list_runs.yaml`
run execution, the ledger and accounting, `kill_list_knowledge_tools.yaml` knowledge, tools, authority
and the gateway, `kill_list_training.yaml` the training application's, `kill_list_sandbox.yaml` the
sandbox service's, `kill_list_sandbox_billing.yaml` billed sandbox time, `kill_list_memory.yaml` memory
across sessions, `kill_list_platform.yaml` what the repository ships, `kill_list_integration.yaml` rules
added while the work of 2026-12-26 was put together, `kill_list_upkeep.yaml` withdrawn access, the
replacement of keys and how the API starts, `kill_list_retention.yaml` how long evidence, deleted
conversations and logs last, a restored backup and the access of one account,
`kill_list_coding.yaml` the coding agent's, `kill_list_check.yaml` the look at its change before a Run
ends and what it is told while it works, `kill_list_long_runs.yaml` what holds a long Run to its task,
`kill_list_progress.yaml` a Run that goes in circles, `kill_list_together.yaml` the calls of one reply that
run at the same time, `kill_list_downloads.yaml` what its session may
send while it downloads, `kill_list_gateway.yaml` the outbound gateway's, `kill_list_holds.yaml` what a
managed call is held for before it is sent, `kill_list_workload.yaml` workload identity's, `kill_list_limits.yaml`
what a deployment offers and bounds for coding and the shipped policy's ceilings, `kill_list_model_calls.yaml` the calls that a coding Run makes to its
model, one after another, `kill_list_context.yaml` what its context keeps where room is scarce and
what making room may cost, `kill_list_mysql.yaml` the faults that only a MySQL server shows,
`kill_list_operations.yaml` how full the platform is, what a container may take and how a release reaches its host,
`kill_list_outside.yaml` what a coding Run asks outside its session, what the log says of any Run's
searches and servers, and the sessions with MCP servers,
`kill_list_prompt_cache.yaml` what a provider's prompt cache can serve, whom, and how it is counted,
`kill_list_reply_ends.yaml` how a model's reply ended and what a coding Run does then,
`kill_list_review.yaml` the eight minor points of an independent review and what a second reading
of the merged code found, `kill_list_second_check.yaml` what an independent reading of a whole change
before its merge found, `kill_list_second_reading.yaml` what one of the
released code found, `kill_list_skills_tasks.yaml` the skills of a repository and a coding Run's task
list, `kill_list_terminal.yaml` whose end an answer of the coding agent's terminal
tells, `kill_list_tools.yaml` what a long coding task needs of the tools), so that no file passes the
500 KB that the repository's pre-commit check
allows. For the same reason the rendered list, `mutation-kill-list.md`, leaves the coding agent's
mutants to that context's own lists, `specs/016-coding-agent/contracts/mutation-kill-list.md` and,
for the check before a coding Run ends, `mutation-kill-list-check.md` beside it.

```bash
python -m pytest -m "not mutation"   # invariants, gaps, registry (some 40 minutes; --part K/N splits it)
python -m pytest                     # plus the 4828 required mutants (some hours on 4 cores)
```

The tests with the marker `mysql` let two requests meet, step by step, on a MySQL server
(`test_mysql_*.py`), because SQLite knows no row locks. They and the 61 mutants that need the server
are skipped unless `INVARIANTS_MYSQL_URL` names one; the quickstart says how to start one that lasts
for a run. CI always has one.

Production code is imported read-only (from this checkout, or from `INVARIANTS_CODE_ROOT`);
nothing here edits `packages/` or `apps/`. A fixed gap stays in the catalogue as `status: closed`,
with its regression tests and at least one required mutant that reopens it. Setup, the kill-list workflow and how to change an
invariant: `specs/001-platform-baseline/quickstart.md`.

| File | Purpose |
|---|---|
| `invariants.yaml` | the catalogue: contexts and invariants (single source of truth) |
| `gaps.yaml` | the catalogue's gaps, in a file of their own for its size |
| `test_<context>.py` | the proofs, marked `@pytest.mark.invariant(...)` and `@gap(...)` (`test_error_text.py` proves INV-ARC-03 by behaviour; `test_run_completion.py` proves PI-13 and INV-RUN-09 by running the real workers and the real engine; `test_tool_history.py` proves PI-17 by running the real prompt renderers, the real vLLM worker and the real engine's accumulation; `test_sandbox.py` proves the sandbox context by running the real isolation code and real processes, and its real-runtime counterparts, which need Firejail and gVisor installed, are `apps/core/tests/sandbox_isolation`, run by `.github/workflows/sandbox-isolation.yml`; `test_agent_harness.py` proves the agent harness by running the real `OrchestratorCore.process_conversation`, Run and Action services and execution ledger over the suite's database with a scripted provider and scripted tools; `test_execution_authority.py` proves the execution authority context by running the real dispatcher, the real consumer handover, the real Run and Assistant services, the real signer and the real route table, `test_execution_authority_boundaries.py` proves its second half (the kinds of key, the Assistant a message names, the web cache's tenant, the credentials that no source file may carry, the audit of old Runs and the training application's key check) the same way, `test_openai_compat.py` proves the OpenAI-compatible route of spec 016 by driving the real application over a scripted provider, billing service and local servers, `test_coding_capabilities.py` proves what the capabilities route says against the real rules that refuse a declaration, and the erasure's cancel of coding Runs through the real Run service, `test_managed_bridge_policy.py` proves that the policy the platform ships to the billing service says Core's completion caps, `test_coding_agent.py` proves the coding context of spec 016 by running the real guest helper as an ordinary process (a stand-in for gVisor, whose own probes are `apps/core/tests/sandbox_isolation/test_coding_sessions.py`), the real sandbox service and routes, and the real engine with a scripted provider, `test_coding_terminal.py` proves the kept outputs, the commands in the background and the notes over the same helper, service and engine, `test_coding_guide.py` what the repository tells agents, from the file in the workspace to the context of each call, `test_coding_check.py` what the platform looks at before a coding Run that may have changed its workspace ends, by running the real guest program on small projects and the engine with a scripted model, `test_coding_long_runs.py` the one reading of such a change and the working size of a long Run's context, `test_coding_progress.py` that a Run that goes in circles is stopped, `test_coding_skills.py` and `test_coding_tasks.py` a repository's skills and a Run's task list, `test_coding_outside.py` what a coding Run asks outside its session, `test_coding_revocations.py` that access taken away reaches the proxy that holds it, also when that proxy was away, `test_sandbox_billing.py` the billed time of a session over a recording double of the billing bridge, `test_coding_together.py` which calls of a reply run at the same time and that nothing but the time tells it, over the same helper, service and engine and against what a real shell does with 400 random commands, `test_coding_egress.py` proves the coding session's network by running the real egress proxy on real Unix sockets with a test CA, a local upstream over TLS and scripted resolvers, and reads every compose file that starts the sandbox (its counterpart on a real engine with the real internet is `apps/core/tests/sandbox_isolation/coding_network.py`, run by the same workflow's job `image`), `test_coding_git.py` proves the coding session's git by running the real git proxy on real Unix sockets with real git clients, a stand-in git host over TLS and a scripted GitHub API, the real link and workspace routes and the real sandbox service, and reads every compose file that starts the sandbox (its counterpart on a real engine, with GitHub itself and a value that is not a credential, is `apps/core/tests/sandbox_isolation/coding_git_network.py`, run by the job `image`), `test_coding_condensation.py` proves the condensation of a coding Run's context by replaying long histories through the real engine, with the real managed transport, usage ledger and billing client for the summary call, and holds GAP-53's strict expected failure for ordinary Runs, `test_coding_model_calls.py` proves what a coding Run keeps of its model's answers, when it asks again, that it loses no time between two calls and what it tells the model of its steps, by running the real engine and the real worker of every managed family over scripted providers and a scripted billing service, `test_coding_reply_ends.py` proves that only a whole reply ends a coding Run and that a call to the model that failed completes no Run, by driving the real engine, worker and client of each of the eleven kinds through every end of a reply with a scripted server, `test_prompt_cache.py` proves that each request of a chat or a Run begins with the whole of the one before it, that no two owners' requests begin alike where a host may serve a prompt again, what a caller is shown of a host's cache, and that the history in Redis is the thread's own, by comparing what the real engine, workers, transport and compatible routes send to a scripted host, `test_coding_credentials.py` proves the owner's network credentials by driving the real routes over the suite's database with real encryption, the real declaration and admission, and the real egress proxy on real Unix sockets with a local upstream over TLS, `test_outbound_gateway.py` proves the outbound gateway of spec 017 by running Core's MCP transport, web egress and favicon resolver through a real agent egress plane on scratch Unix sockets to stand-ins on loopback, by writing heads to the plane's sockets by hand, and by reading every compose file, generator and SearxNG settings file that the repository ships (its counterparts on a real engine are `apps/core/tests/sandbox_isolation/test_agent_egress_rules.py` for the plane's rules and `apps/core/tests/sandbox_isolation/agent_egress_network.py` for the whole stack, run by the same workflow), `test_workload_identity.py` proves the workload identity context of spec 019 by running the broker, the preflight and the live permission check of `apps/core/deploy/workload-identity` with stand-ins for the Docker engine, `/proc`, STS, S3 and the purge socket, reads the firewall rules, units and IAM policies, and drives Core's erasure paths, `test_memory.py` proves memory across sessions of spec 020 with the real loader, writer, engine and routes and a scripted model, `test_process_start.py` what a program of Core does before it serves anything, in a process of its own, `test_request_handling.py`, `test_security_headers.py`, `test_platform_exposure.py` and `test_platform_images.py` the platform's own rules (INV-ARC-05 to INV-ARC-10), `test_deployment.py` how a release reaches its host, by playing the deployment script's own scenarios and by asking the release's checks over a scripted model (`test_mysql_deployment.py` beside it holds what the script calls a harmless migration against a real server), `test_capacity.py` what an operator sees of the platform's room, and `test_iam.py` walks every route that names a resource) |
| `test_mysql_*.py` | the proofs on a MySQL server, the knowledge context's, training's and the claim of a Run in files of their own; `test_mysql_meetings.py`: a writer of a Run beside the owner's cancel, another worker and itself, two that start work on a thread, two accounts asked for with a key, a key's revocation or an account's deletion beside whatever its owner does, two that record one model call; what two leave must be what they leave in turns |
| `mysql_server.py` | how two parties meet: a database that Core's migrations build, a stop at every point of the first party's work, and the comparison with the turns |
| `run_writers.py` | one Run and everyone who writes to its record, for `test_run_record_locks.py` (the order of the locks, read off the statements, on SQLite) and `test_mysql_meetings.py` |
| `error_text_scan.py` | the scan behind INV-ARC-03: finds a handler that catches everything and sends the text of the exception it caught (used by `test_structure.py`, pinned by `test_harness.py`) |
| `test_registry.py` | catalogue, markers, kill list, contracts and context specs agree |
| `test_harness.py` | the suite imports the configured code root, and the error text scan finds what it must and leaves alone what it must not |
| `test_kill_list.py` | the required kill list, as part of the suite |
| `mutation/run_kill_list.py` | applies one mutant to a temporary copy and runs its tests (`--context NAME` for one bounded context, `--mysql` for the mutants that need the server) |
| `render_contracts.py` | regenerates `specs/001-platform-baseline/contracts/*.md` and each context spec's `contracts/invariants.md` |

## In CI

- Every pull request and push runs the fast suite, `python -m pytest -m "not mutation"`, as the
  `invariants` job of `ci.yml`: in three parts beside each other what runs on SQLite (`--part K/N`),
  and in a job of its own, with a MySQL server, the image that the platform's compose file runs, what
  needs one. It is not path-filtered and `ci-gate` requires it, so it is a required check wherever
  `ci-gate` is.
- The required kill list runs every night against `dev` and on demand
  (`.github/workflows/invariants-nightly.yml`, "Run workflow"). A surviving mutant fails the run
  and is named in its annotations and summary. The list runs in eight parts beside each other
  (`run_kill_list.py --part K/N`), each at most 60 minutes: in one job it took about 31 minutes for 719
  mutants, 51 minutes for 1314, 68 minutes for 1719 and 56 to 87 minutes for 1826 on a standard
  runner, in three 31 to 45 minutes each for 2238, in five up to 53 minutes each for some 3600, in six
  up to 44 for 4176, and in seven up to 47 for 4693. The mutants that need the MySQL server run in a job of their own, in about 7 minutes.
- `test_harness.py` checks that the parts together are the whole, of the suite as of the list.
- Both call `.github/workflows/_invariants.yml`, which installs Core's locked API requirements the
  way Core's own test job does, on Python 3.11 (the Core API image's version). To reproduce a
  failure, follow `specs/001-platform-baseline/quickstart.md` with that Python.
- Run the suite and the kill list as a normal user, as CI does. Some sandbox proofs (a workspace
  whose permission bits were stripped, a file owned by another user) are meaningless for root,
  which ignores permission bits, so a mutant of the sandbox context can survive there.
- `.github/workflows/sandbox-isolation.yml` runs the probes of `apps/core/tests/sandbox_isolation`
  against the real runtimes (pinned gVisor, Firejail) on every change that touches the sandbox
  code; it fails instead of skipping when a runtime cannot run.
