# Implementation Plan: Platform domain invariant baseline

**Branch**: `001-platform-baseline` | **Date**: 2026-12-10, updated 2026-12-31 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/001-platform-baseline/spec.md`

## Summary

Reverse-engineer the brownfield monorepo into SpecKit artifacts: a constitution, a DDD domain
model with aggregate and process invariants, an executable invariant suite in which every
invariant has at least one test, a required mutation kill list that the suite must kill, and a
gap report. The baseline did not change production code: the suite imports it read-only, gaps
were encoded as strict expected failures, and remediation was planned as tasks for the legacy
repositories (AGENTS.md forbade edits under `packages/` and `apps/` until the cutover). The
cutover is done and the legacy repositories are archived, so every gap was closed here, as the
next paragraph tells.

Convergence (2026-12-11): core and services now release from this monorepo, so remediation
lands here. With the maintainer's approval the two critical gaps were closed in `apps/core`:
GAP-01 by spec 003 (task T025, context task 003: T008) and GAP-04 by spec 009 (task T026,
context task 009: T007). Their invariants are enforced, the gaps are recorded as closed in the
catalogue with their regression tests, and nine new required mutants guard the fixes. On
2026-12-12 the conversation gaps (spec 003) and the files gaps (spec 008, with GAP-16 of this
spec) followed, 20 more mutants guard the files fixes, and the scan that closed GAP-16 registered
GAP-18. The remaining gaps were closed the same day, GAP-18 last (a scan of every handler that
does not know what failed, 63 statements, fixed words and a log line instead of the text of the
exception): no gap was open.

New context (2026-12-14): the draft story for a hardened Code Interpreter sandbox added a context
that the baseline did not have, `specs/013-execution-sandbox` (10 invariants, 6 gaps, 98 mutants;
principle IX of the constitution, which that change amends to v1.1.0 and then to v1.2.0). Two of
its gaps were closed with it (GAP-20, GAP-25) and four (GAP-21 to GAP-24) were first left open by
decision, because closing them changes the default behaviour of the platform, which the story
forbade before acceptance. The maintainer then decided that this made no sense, and the four were
closed in the same pull request by making gVisor the default runtime (T054): the catalogue is
free of open gaps again, and what a deployer does about the change of default is in the
[013 migration plan](../013-execution-sandbox/migration-plan.md).

A second change of the same day, in a commit of its own, closed GAP-26 (T057): the Playground
assistant was created with the 2048-token default that a plain `None` becomes in the ORM
column, and a model that thinks spends such a cap on its reasoning before it says a word.
The Core log of three failed runs showed it; the fix creates the row on Auto (INV-AGT-05,
[004](../004-agent-configuration/spec.md)).

New context (2026-12-15): the request "Project David Agent Harness" (the loop that executes a Run
as an agent, made first-class) added `specs/014-agent-harness` (11 invariants, 4 gaps, 103
mutants; principle X of the constitution, which that change adds as v1.3.0). Its investigation
found that the Run and Action lifecycle, the provider-independent loop, delegation, execution
epochs and actors, the event ledger and the hash chain already existed, and that a lease, a
fence, a durable record of the steps, checkpoints, an explicit end and a turn budget that belongs
to the Run did not; the four gaps (GAP-27 to GAP-30) were registered and closed in the same pull
request (T059 to T064) with no table, column, status, process or dependency added. What is left
is for the maintainer, in [014 research](../014-agent-harness/research.md) (M1 to M10) and
[014 tasks](../014-agent-harness/tasks.md) (T017 to T024).

New context (2026-12-16): the request "Agent Execution Security and Authorisation" (independent
authorisation controls across the sensitive execution boundaries, without coupling them to one
execution implementation) added `specs/015-execution-authority` (22 invariants, 14 gaps, 107
mutants; principle XI of the constitution, which that change adds as v1.4.0 and extends in
v1.5.0). Its investigation (26 rows in [015 research](../015-execution-authority/research.md),
each with a source reference and a command) found that authentication, the privilege levels, the
owner scoping of every service, the platform gate for seven tools, MCP registration and its
outbound policy, the sandbox's admission and delegation's owner checks already existed and were
proved, and that five of them had no proof until now (the open routes, the route walk of the
tenant rule, the gate for consumer and MCP functions, the standalone sandbox token and the
webhook fields). It found six genuine gaps, registered and closed in the same pull
request (T065 to T072) with no table, column, status, process or dependency added: the gate
covered seven of the twelve names that the dispatcher routes (GAP-31); the user a worker acted as
and the model it delegated to were read from the metadata of a Run, which a client writes
(GAP-32); the destination of a vLLM or Ollama request could be chosen by a field of the Run
(GAP-33, critical by the constitution's scale); an Assistant update read a vector store by id
alone (GAP-34); one signer had a default secret (GAP-35); and file search described a failing
store (GAP-36). The maintainer then asked why the findings that the investigation had left for
later were not fixed in the same pull request, and they were (T073 to T082): a database
connection URL with a literal password in the source (GAP-37, high), a message that named an
Assistant nobody checked (GAP-38), the turn counter that a client could write (GAP-39), a web
cache that two tenants shared (GAP-40), orchestration tool names that a tenant could declare
(GAP-41), a tool routed to a handler that does not exist (GAP-42) and two unguarded methods that
attached a vector store (GAP-43), all low, and a training application that skipped the erasure
fence and the kind of a key (GAP-44, medium). Three product decisions were built in the safest
form that keeps existing behaviour (a read-only kind of key, the standalone sandbox token kept
and bounded, a share that carries the use and never the credential), and the maintainer accepted
them as built on 2026-12-17. What is left is for the maintainer, in
[015 research](../015-execution-authority/research.md) (M5, M11 to M15; M1 to M3 were accepted and
M10 was decided and done) and [015 tasks](../015-execution-authority/tasks.md) (T039 to T044; T035
to T038 are done).

On 2026-12-17 the first phase of the coding agent ([016 plan](../016-coding-agent/plan.md)) added
the OpenAI-compatible route, off by default, and with it eight invariants in three existing
contexts: INV-IAM-10 (the bearer key of the route), INV-INF-08 to INV-INF-13 (what the route
serves, how it spends and what it never does) and INV-TRN-03 (a fine-tuned model is resolved only
for its owner). The last closes GAP-45 (medium), which the design had found: the resolver that
every inference path shares served a fine-tuned model to any owner who had its id (T083 to T085).
On 2026-12-18 the same pull request added INV-INF-14 in `accounting`: a managed call runs to its
end whoever stops reading it (a stopped Run, a closed stream, a client that leaves the route), so
its hold settles instead of staying on the owner's credit; INV-INF-09 says the same for the route
(T091).

On 2026-12-18 the same pull request grew twice. Checking the route's local source found that a
prompt Core writes as text itself lost a run's tool exchanges (GAP-46) and that two calls written
back to back were lost (GAP-47); both were closed with a new process invariant of the runs
context, PI-17 (T086). The maintainer then asked for the two exposures that the sandbox context had
left outside its seam to be closed in the same pull request: the computer shell now runs in the
runtime of generated code with no network and no elevated mode (INV-SBX-10, GAP-48, critical,
T087), and the sandbox container holds only what its service reads and shares a network only with
the API (INV-SBX-11, GAP-49, high, T088). Principle IX says both since v1.6.0 of the constitution;
what a deployment with a compose file of its own must do is in the
[013 migration plan](../013-execution-sandbox/migration-plan.md), section 9. Since v1.7.0 the
development workflow also says that a control living in deployment configuration reaches every
compose file of the repository, found by a search rather than a list (INV-SBX-11 searches the tree,
T090), and that a deployment with a compose file of its own has it only once the checks of that
section pass there. The review of that pull request then asked whether account erasure still sees a
managed call that runs on after its request has ended. It did not: erasure could delete the call's
usage record and refused the call's own end (GAP-50, medium). Erasure now waits for every unfinished
attempt of the account, a managed call counts as its owner's activity until it ends, the end of
admitted work is recorded while erasure is pending, and an operator closes the attempt of a call
that died, with proof (PI-18, T092); principle II says so since v1.8.0.

On 2026-12-19 phase 2a of the coding agent ([016](../016-coding-agent/spec.md)) added the sixteenth
context, `coding`. An Agent Mode Run whose snapshot declares the coding tool gets two functions,
`terminal` and `file_editor`, that work in its thread's workspace through one session of the
sandbox: gVisor only, no network, opened by the attempt's first coding call, admitting a call only
while that attempt is the Run's current one, and closed when the attempt ends, is superseded or is
cancelled, when its owner is erased, or when it has been idle or alive too long (INV-COD-01 to
INV-COD-11, INV-COD-18 and PI-16, T093). Principle IX names that session and principle X says that
it lives inside one attempt since v2.0.0, a MAJOR version, because a sandbox that lives for an
attempt is a weaker guarantee than one that lives for one execution. No gap was registered. Phase
2b, in the same pull request, gave such a session a network of its own kind: when the Run's
snapshot turns the allow-list on, the operator's switch is on and the owner is permitted, the
session reaches HTTPS downloads from listed host names through the platform's egress proxy only,
by a socket made for it, each request passing principle VI, with no credential and within bounds,
and the proxy runs Core's code with no privilege on a network of its own (INV-COD-14 to INV-COD-17,
T098). Principles VI and IX say so since v3.0.0, a MAJOR version, because network for code that a
model wrote is a weaker guarantee than none. No gap was registered. Phase 2c, the next pull request,
lets such a session fetch from and push to the one repository that its owner bound its workspace
to, through the platform's git proxy only, by a socket that Core opened for that session: the
proxy, never the session, holds a token that Core minted for that session, narrowed to that
repository's contents for at most an hour, and forwards only fetches and pushes that create or
fast-forward the session's own branch (INV-COD-19 to INV-COD-24, T100). Principles VI and IX say so
since v4.0.0, a MAJOR version, because writes to a repository outside the platform, with a
credential that the platform holds, are a weaker guarantee than downloads. No gap was registered.
Phase 3, which joined that pull request, condenses a coding Run's context instead of cutting it:
every context keeps the system message, the task, the request and whole tool exchanges within the
model's window, old outputs are masked before the middle is summarised by one accounted call, and
a summary counts only while the ledger records it (INV-COD-12, INV-COD-13, T102). It needs no
amendment. It catalogued the legacy truncation that every other Run keeps as GAP-53 (medium, runs,
under the new process invariant PI-19), open by decision until the maintainer decides whether
ordinary Runs adopt the condensation, and closed GAP-54 (high, accounting), found on the way: the
usage ledger refused every managed call of an Agent Mode Run, because only a supervisor had ever
been bound to a Run's accounting (INV-INF-02 restated). The operator's private origins, the last
follow-up of phase 2b, let the egress proxy also forward downloads from an origin that the operator
listed with its own private networks, from addresses inside those networks only, with the
operator's CA for those hosts alone and a rule for exactly those networks ahead of the proxy's
refusing rules (INV-COD-14 and INV-COD-15 restated, T108). Principles VI and IX say so since
v5.0.0, a MAJOR version, because a proxy that reaches private addresses at all is a weaker
guarantee than one that reaches public ones only. No gap was registered. Pull requests from a
session's branch, after phase 2c, let an owner ask Core to open one on GitHub: Core runs the
binding's checks and the linked account's write access again, mints a token for that request
alone, narrowed to the repository and to pull requests, and revokes it before the answer, and the
session still reaches no API of GitHub's (INV-COD-25, T110). They need no amendment, and no gap
was registered. The operator's git host, after them, lets a deployment serve its sessions' git on
a GHE.com subdomain or a GitHub Enterprise Server: Core and the git proxy reach that host at its
own addresses only, a server on the operator's network only inside the networks that the
operator listed for its exact origin and with the operator's CA for it alone, and links and
bindings of another host count for nothing (INV-COD-26, T112). It needs no amendment, and no gap
was registered. OpenAI's Responses API, after it, lets the route serve Codex, which speaks nothing
else: the same completion in a second dialect, with the same key, checks, slot, admission and
settlement, no stored response and no tool run (INV-INF-15, T114). It needs no amendment, and no
gap was registered. Anthropic's Messages API, after it, lets the route serve Claude Code, which
speaks nothing else: the same completion in a third dialect, under a prefix and a switch of its
own, with the same key, checks, slot, admission and settlement, no stored message and no tool run
(INV-INF-16, T116). It needs no amendment, and no gap was registered. Approve mode, after it, lets
the owner of a coding Run say yes to each command and change before it runs: the call waits,
bounded by the operator's setting, while its Run waits for its client, Core's admission refuses
it until the owner's yes, and a call that is declined or that nobody decided in time never
reaches the sandbox (INV-COD-27, T120). It needs no amendment, and no gap was registered.
Steering, after it, lets the owner of a coding Run send it messages while it works: they wait,
bounded, under the owner's key, and enter the thread only at a turn boundary, with the ledger's
record, written by the attempt that holds the Run, and the owner's stream names those that the
Run did not take in (PI-20, T122). It needs no amendment, and no gap was registered.
Checking, after it, that every coding call that reaches outside the sandbox is safe to repeat
after a crash or a retry found two gaps, closed in the same change: the git proxy, and then git's
own HTTP client, sent a push again when the host's answer was lost, so a push that had landed was
reported and recorded as rejected (GAP-57), and the pull request route answered a request that a
race or a lost answer had left with an open pull request with an error instead of that pull
request (GAP-58); INV-COD-21, INV-COD-24 and INV-COD-25 are restated (T124). It needs no
amendment. Coding Runs that keep running when their stream closes, after it, let the owner of a
coding Run ask, when they stream it, that it go on without its stream: its attempt runs in a task
of the API's process, counted as the owner's activity, its frames go to a bounded buffer under
the owner's key that expires, and only the owner follows it again, told what is gone; every other
Run is still cancelled when its stream closes (PI-21, with INV-HRN-06 and INV-COD-18 restated,
T126). It needs no amendment, and no gap was registered. Explorer sub-runs, after it, let a coding
Run that declares them send read-only explorers to search its workspace in parallel: each is a Run
of the same owner in plan mode with no network and no git, bound to the Run by the engine's own
metadata and run through Core's route, which Core admits only on that Run's workspace, read-only,
while the call is open, and the Run is told their reports (INV-COD-28, with INV-COD-01,
INV-COD-05, INV-COD-10 and INV-AUT-03 restated, T128). It needs no amendment, and no gap was
registered. Network credentials, after it, let an owner store a credential for one exact host (a
bearer token, a username with a secret, or one header) and let the egress proxy add it to the
downloads of their sessions from that host, for the Runs whose snapshot names the host: the
credential is encrypted at rest, write-only and never returned, logged or put in a refusal, Core
reads it after the admission's transaction and hands it to the proxy alone, and the proxy adds one
header to the tunnel's own host after every check and to no redirect, while the session itself
still holds no credential (INV-COD-29 and INV-COD-30, with INV-COD-01, INV-COD-14 and INV-COD-16
restated, T130). Principles V and IX say so since v6.0.0, a MAJOR version, because a proxy that
holds and adds a secret is a weaker guarantee than one that adds none. No gap was registered.
The cache of anonymous downloads, after it, lets the egress proxy keep in its memory what a session
downloaded anonymously and its host made fit to keep, and give it again to the same owner's later
sessions for as long as the host said, after every check of the request and within the session's
bounds: it is off unless the operator sets a size, it keeps nothing for a host whose credential
the session carries, no owner is given what another downloaded, nothing is written to a file, and
an owner's erasure drops what was kept for them (INV-COD-31, with INV-COD-16, INV-COD-17 and
INV-COD-30 restated, T132). It needs no amendment, and no gap was registered.

On 2026-12-20 the maintainer asked whether the platform's outbound paths should become one
gateway, like the cloud agent gateways. The answer ([017](../017-outbound-gateway/spec.md)) kept
the planes apart, each with its own credentials and clients, gave them one shared core of rules,
and added the seventeenth context, `gateway`, for a new plane: the agent egress plane, through
which every connection that Core opens for a model or a tenant outside coding sessions (an MCP
call or discovery, a web read and its page's requests, a favicon) leaves as a tunnel to the
address that Core's policy pinned, checked again behind network rules of the plane's own, bounded
per owner and per Run and recorded with no content; the browser and SearxNG each share an
internal network with Core's API alone, and SearxNG reaches its engines only through the plane
(INV-GWY-01 to INV-GWY-06, T134). The planes share the core and import nothing of one another
(INV-ARC-04). Its design found six gaps, closed in the same change: Core's outbound connections
with one wall (GAP-59), the browser (GAP-60) and SearxNG (GAP-61) on the platform's network with
a way out, no bound or record per owner (GAP-62), the git proxy importing the coding egress
proxy's modules (GAP-63) and SearxNG's fixed secret key (GAP-64); PI-06, INV-TOL-04, INV-TOL-05
and INV-AUT-18 are restated. Principle VI says so since v6.1.0, a MINOR version that adds a
requirement and weakens none.

From 2026-12-21 to 2026-12-25 the merged coding agent was read again by independent readers, run
beside another harness, on five tasks of a public benchmark and against a MySQL server. Each fault
became a gap with its task (GAP-65 to GAP-142; phases 42 to 64 of [tasks.md](tasks.md)). The
constitution followed where a rule changed: v6.2.0 for prompt caching, v6.3.0 for the check of a
coding Run's work, v7.0.0 and v7.1.0 for long work, and v8.0.0, a MAJOR version, when the maintainer
decided that the platform runs no tests of a project itself (GAP-97, open as accepted).

On 2026-12-26 every spec was rebuilt from the code on `dev`, much of which had been written without
one. That pass registered GAP-150 to GAP-237 and closed all of them but GAP-223 within two days. The
constitution's v8.1.0 added principle XII (what a caller sizes has a bound that the platform sets), and
this spec got the rules for what the repository ships: published services, image logins, container
privileges and image inputs (INV-ARC-05 to INV-ARC-08, T205 to T209). Two contexts joined: `workload`
([019](../019-workload-identity/spec.md), T204), which gives each workload of a cloud deployment
short-lived credentials of its own and closes the metadata service to every container, and, on
2026-12-29, `memory` ([020](../020-agent-memory/spec.md)), which holds what an agent keeps about a user
for later conversations. Durable object storage ([018](../018-durable-object-storage/spec.md)) has a
spec and no context of its own: the rules for files stand in [008](../008-knowledge/spec.md).

Runs of the whole stack, with billing and with real models, registered and closed GAP-238 to GAP-245
between 2026-12-27 and 2026-12-29. On the last of those days a coding session's time could be billed
(INV-COD-56 to INV-COD-58, v8.2.0), a deployment began to remove the images of earlier releases (T210),
the images moved to current releases of their web framework (T211, INV-ARC-09) and every answer of
Core got the browser's security headers (T212, INV-ARC-10).

On 2026-12-30 the specs were held against the code once more (T214 to T223). Nine faults came out of
it and are closed in the same change: access that was taken away stayed with a proxy that had missed
the message, and its record was kept for ever (GAP-246, GAP-247, INV-COD-59); the setting for the level
of the API's log did nothing (GAP-248, INV-ARC-12); an image needed a database's address to name its
own migrations (GAP-249, INV-ARC-11); Core's package named a web framework that its images no longer
had (GAP-250); the sandbox's log named a file (GAP-251); what a shell left when its server ended
stayed on the host (GAP-252); a value that its column could not hold was answered as a failure of
Core's own (GAP-253, INV-ARC-13); and a null in the place of a Run's metadata cleared the engine's keys
(GAP-254, INV-AUT-03). Replacing the key that encrypts stored secrets, which nothing had
proved, has a rule of its own (INV-INF-31). The constitution's v8.3.0 says what of this is a principle.

The same day two protections that an operator had to ask for became defaults (T224, T225): the sandbox
service is capped in memory and CPU by the machine that it runs on, and Core asks browsers for HTTPS, for
five minutes at first (INV-SBX-20, INV-ARC-10). Trying the memory cap on the sandbox's own image showed that
the kernel could end the service instead of the run that had taken too much, which is closed in the same
change (GAP-255). The suite now checks that the constitution names every catalogued rule and that the
overview's context table and map name each context's rules and aggregates (T226).

And the same day agents got GitHub's and AWS's MCP servers for good: an owner can open their own AWS account, to
read, to the one that AWS runs (T227; INV-TOL-18, INV-TOL-19), and a trial with GitHub's own server showed that it
refused every call of Core's, which left out the headers that the newest version of the protocol asks for (T228;
GAP-256, INV-TOL-20).

The small repairs that the comparison had left followed on the same day. A call of the client's own function keeps
the answer that it got first, and the SDK, which sent a second one where a reply was lost, sends the same one again
(T229; GAP-257, INV-RUN-23, INV-SDK-04); two older helpers of the SDK that never handed an answer in do so now
(T232; GAP-259). The SDK leaves its log to the program that uses it: it had printed into that
program and written whole conversations at INFO (T231; GAP-258, INV-SDK-05, INV-ARC-12). A deployment looks at the
security headers of the API that it has started before it calls the release done (T213). Five modules and two
image files that nothing used are gone (T230). And calls to both Kimi models settled a question that the reading of
2026-12-26 had left: a Run's requests had their host keep the instructions alone, so each call paid in full for the
whole history. They name no cache point now (T233; GAP-175, INV-RUN-08).

On 2026-12-31, before any of the day before was released, another model read it with a fresh context, as
[016](../016-coding-agent/plan.md) had been read, and then the repairs too. It found two defects that the released Core
has as well: an MCP server that failed in the middle of a call cancelled the whole Run (GAP-270, high, INV-TOL-07; 009:
T051), and one that never answered the goodbye held up whoever left it (GAP-271, medium, INV-TOL-07; 009: T054). What else
it found lay in the new parts, and each is repaired where it is planned: an owner's AWS account and the look-up of a tool
(009: T052, T053, T055), the calls that wait for their client (005: T121), and the SDK's helpers and its log (012: T041 to
T044). The constitution stays as it is; the rules concerned say more than they did.

On the same day the code was read for how long it keeps information, what a deletion reaches and how the access of one
account is stopped (T234 to T238).
Evidence goes a year after it was made, unless a person holds it for a case, and what proves it is kept as long
(GAP-261, INV-LED-09, INV-LED-05). A deleted conversation is gone from the records of its Runs too (GAP-260,
INV-RUN-24). What was deleted stays deleted when a backup is restored, because each deletion is noted outside the
database and one command repeats them (GAP-262, INV-ARC-14). An administrator can stop the access of one account and
give it back (GAP-263, INV-IAM-18). And a log lasts 30 days on a host that the release workflow deploys to, a trace
three days in every shipped stack (GAP-264, INV-ARC-15). No table and no route of a customer's changed.

The same day the maintainer asked what somebody gets who installs the SDK. It was 31 packages, five of them the server's:
one function of the shared package looked up an administrator in the database. Core asks by its own code now, the function
and its requirements are gone, and a rule keeps it so (T241; GAP-265, INV-SDK-06; 012: T045).

Then the maintainer asked for the open work that could be finished in one change (T242 to T259). A coding session's proxy
says itself what a host is told of a download (GAP-266, INV-COD-60; 016: T255). The whole repository is held to one lint
rule. And the images of Core contain this repository's packages at the versions of their release (GAP-267, INV-ARC-16):
one program fills and checks every image, a candidate moves the versions, and a release publishes the packages, builds the
images from them and starts each before it gets its version. A compose file of one's own needs no change for it. Core reads
a tool call in the form of its model's own family on every worker that reads a text (GAP-268, INV-RUN-25; 005: T122),
and serves DeepSeek's own API on its caller's key, by a worker of the engine (INV-RUN-26, GAP-269; 005: T123).
Core lists for an owner the repositories and branches that a coding workspace can start from (INV-COD-61; 016: T256), and
the command-line client keeps one Assistant for each declaration in its user's account (INV-SDK-07, GAP-272; 012: T046).
An owner's second protected assistant serves the Playground's coding tasks (INV-AGT-02; 004: T014). And searches that meet
at the encoder take turns, where one of two was refused (INV-KNW-23, GAP-273; 008: T044).
Core serves the reference of its API as a page of its own (INV-ARC-17, T256). Three documents beside the code hold its
words, `describe.py` puts them into FastAPI's description, and the page is drawn from that; it is one answer without a
build step or a package of its own, so no new dependency came. Swagger's page stays for trying a call.
An owner signs in to an MCP server that acts for a person, such as Google's for Gmail, Drive and Calendar, and Core keeps
that sign-in alive without them (INV-TOL-21 to INV-TOL-23; 009: T056 to T060). An administrator can end the protected key
that a Portal holds for an account, so that a Portal can replace it (INV-IAM-03; 002: T046). And one reference says how
inference runs, held to the code like the READMEs (INV-INF-32; 007: T045); writing it showed that a managed reply at its
limit ended its Run as an internal error (GAP-274, INV-RUN-17; 005: T124).

Another model read all of this before its release, then the repairs, and then the largest of them once more (T257, T258).
Each point that it proved is repaired where its part is planned. One defect the released Core has as well: a cancelled
reply of seven workers ended with an error (GAP-275, INV-RUN-21; 005: T128). The kill list has outgrown six jobs of an
hour, and seven, and runs in eight (T259).

On 2027-01-02 the allowance of requests followed (T261, GAP-276). The proxy of the shipped stack counted requests by
address, which is one address for everybody behind a proxy that ends TLS, and one for an application that calls for many
people. It counts them for each key now, and for each visitor where there is none (INV-ARC-18). What that lets through
met the next limit: each request computed the slow hash of its key, so a process remembers the keys that it has checked,
by a fingerprint (INV-IAM-12; 002: T048). Without the hash one program alone reached its allowance, so ten requests may
wait for their turn. The decisions are D14 and D15 of [research.md](research.md).

The same day came three stories of the board about the host that serves the platform (T263 to T267). An administrator reads
how full it is and what is asked of the sandbox, before something fails (INV-ARC-19, INV-COD-62; 016: T260). No container's
log and memory go on without an end (GAP-277, INV-ARC-20). And a release reaches its host by itself, with a migration and
with the definitions that it needs, proves itself there as a customer would, and comes back by itself (INV-ARC-21; decision
D16). Playing an upgrade with the files of an earlier release showed that it stopped the sandbox of an older installation
(GAP-278, INV-SBX-09; 013: T062).

Each bounded context also has its own spec, `specs/002-identity-access` to
`specs/020-agent-memory`, that narrows this baseline to one context with its own plan and
tasks. This plan covers the shared method, the cross-cutting rules and the suite itself.

## Technical Context

**Language/Version**: Python 3.12 for the suite locally and 3.11 in CI (`_invariants.yml`;
Core's images use 3.11 and 3.12; the packages require Python 3.10 or later, the platform CLI 3.9
or later)

**Primary Dependencies**: FastAPI, SQLAlchemy 2, Pydantic 2, passlib/bcrypt, cryptography
(Fernet, Ed25519), httpx; the suite adds pytest 8 and PyYAML only

**Storage**: MySQL in production (with Redis, Qdrant and the storage backends of 018: local, S3 or
Samba); the suite uses one SQLite
database per test bound to Core's own `SessionLocal`, with two DDL adaptations (BIGINT keys as
rowid aliases, `messages.sequence_no` assigned on insert) that emulate MySQL behaviour the code
relies on; the tests with the marker `mysql` use a MySQL server (research.md, D11)

**Testing**: pytest with `--import-mode=importlib`, strict xfail for gaps, a fragment-based
mutation runner (`tests/invariants/mutation/run_kill_list.py`)

**Target Platform**: Linux containers (Core API, workers, the training worker), the platform CLI
on operator machines, the SDK on client machines

**Project Type**: multi-package monorepo: a web service (Core) plus libraries (ORM, common,
services, SDK) and a CLI (platform)

**Performance Goals**: a change waits about a quarter of an hour for the suite, and the kill list ends
within the night. In CI the tests run in three parts of 11 to 15 minutes each beside 9 minutes for
those on MySQL (2027-01-01), and the kill list, some 3600 mutants, ran in five parts of 29 to 53 minutes
each beside 3 to 7 minutes for the 47 on MySQL (2026-12-26 to 29). In six parts (T220) 4176 took 30 to 44 minutes each (2027-01-01), in seven 4693 took 31 to 47 (the same day), and it runs in eight since (T259). How it grew: the baseline aimed at the tests in
about 2 to 3 minutes and the whole suite, kill list included, in
under 20 minutes on 4 cores (measured 2026-12-16, as an unprivileged user as in CI: 124, 126 and 141
and 133 seconds for the 971 and then 972 tests that run on every change and 165 to 188 seconds for
the 1031 of the final tree, and 878 seconds for the kill list of 647 mutants; on 2026-12-17, 166
seconds as root and 177 seconds as an unprivileged user for the 1090 tests and 696 seconds as root
for the 672 mutants; on 2026-12-18, as an unprivileged user, 166 seconds for the 1092 tests and 653
seconds for the 676 mutants, and after the computer shell and tool history work of the same day
173 seconds for the 1123 tests and 812 seconds for the 706 mutants, and after constitution v1.7.0
216 seconds for the 1124 tests and 79 seconds for the 125 mutants of the sandbox context, the only
context it touched, and after INV-INF-14 209 seconds for the 1129 tests and 239 seconds for the
42 mutants of the accounting context and the 2 identity mutants on the route's files, and after
PI-18 252 seconds for the 1137 tests and 1040 seconds for the whole kill list of 719 mutants while
other suites shared the machine; on 2026-12-19, after phase 2a of the coding agent, 208 seconds for
the 1235 tests and 932 seconds for the whole kill list of 772 mutants, which found the one mutant
that the image's new stage had hidden from its proof (M-SBX10-13); with the proof reading every
stage, it and the two other mutants of that proof were killed in a run of their own, and after the
workspaces' volume 205 seconds for the 1236 tests and 4 seconds for its three mutants, and after
the route's fixes for OpenHands 313 seconds for the 1246 tests while a model server shared the
machine and 365 seconds for the 124 mutants of the runs and accounting contexts, the only ones
they touched, and after phase 2b's network 240 seconds for the 1337 tests and 1221 seconds for the
whole kill list of 828 mutants, and after the fix of 016 E47 231 seconds for the 1338 tests and
1206 seconds for the whole kill list of 832 mutants, and after phase 2c's git 364 seconds for the
1452 tests and 1672 seconds for the whole kill list of 904 mutants while other checks shared the
machine for part of the run, and after phase 3's condensation 434 seconds for the 1487 tests and
1680 seconds for the whole kill list of 927 mutants, and after the follow-ups of phase 2a
398 seconds for the 1503 tests and 1604 seconds for the whole kill list of 940
mutants, and after the egress sockets that Core opens 402 seconds for the 1508 tests and 1623
seconds for the whole kill list of 952 mutants while Core's unit tests shared the machine for part
of the run, and after the operator's private origins 351 seconds for the 1522 tests and 1455
seconds for the whole kill list of 976 mutants while Core's unit tests shared the machine for part
of the run, and after pull requests from a session's branch 354 seconds for the 1528 tests and
1455 seconds for the whole kill list of 993 mutants, and after the operator's git host 350
seconds for the 1547 tests and 1472 seconds for the whole kill list of 1038 mutants, and after
the Responses API 437 seconds for the 1581 tests and 1582 seconds for the whole kill
list of 1060 mutants, and after the Anthropic Messages API 487 seconds for the 1628 tests
and 1860 seconds for the whole kill list of 1099 mutants while Core's unit tests shared the
machine for part of the run, and after coding calls on every worker 497 seconds for the 1629
tests while the kill list ran beside them and 1996 seconds for the whole kill list of 1101
mutants, and after approve mode for coding Runs 495 seconds for the 1646 tests and 1858
seconds for the whole kill list of 1133 mutants, and after steering of coding Runs 471 seconds
for the 1660 tests while the kill list ran beside them and 1960 seconds for the whole kill
list of 1159 mutants, and after the safe repeats of the coding agent's outside calls 553
seconds for the 1665 tests while the kill list ran beside them and 2224 seconds for the
whole kill list of 1167 mutants while Core's and the SDK's unit tests shared the machine for
part of the run, and after coding Runs that keep running when their stream closes 472
seconds for the 1678 tests and 1958 seconds for the whole kill list of 1209 mutants while
the suite, then Core's unit tests, shared the machine for part of the run, and after explorer
sub-runs 472 seconds for the 1713 tests and 2189 seconds for the whole kill list of 1314
mutants, and after network credentials 540 seconds for the 1877 tests and 2386 seconds
for the whole kill list of 1411 mutants, run beside each other while Core's and the SDK's unit
tests shared the machine for part of it (one mutant timed out under that load and was killed on
its own in 6 seconds), and after the cache of anonymous downloads 557 seconds for the 2033
tests and 2220 seconds for the whole kill list of 1521 mutants, run beside each other while
Core's unit tests and the platform's shared the machine for part of it, and after the outbound
gateway 519 seconds for the 2110 tests and 2679 seconds for the whole kill list of 1600
mutants, run beside each other while Core's unit tests and the platform's shared the machine for
part of it (one mutant of the explorers, M-COD28-53, survived once under that load because its
test raced, and was killed in each of three runs of its own; the test now checks where the
explorers' cleanup runs, and the mutant is killed on every run under the same load; see the gap
report), and after what a deployment offers and bounds for coding 572 seconds for the 2167
tests and 2442 seconds for the whole kill list of 1670 mutants, and after the eight minor
points of an independent review 698 seconds for the 2210 tests and 3232 seconds for the whole
kill list of 1719 mutants, run beside each other while Core's unit tests and repeat runs of the
new tests shared the machine for part of it, all with three jobs, and after the second reading of
the merged coding agent 663 seconds for the 2273 tests, and after the writers of one Run on a
MySQL server 688 seconds for the 2335 tests, while 242 mutants ran beside them for most of it, and
the 156 tests that need that server 805 seconds in one process
(M-SBX07-02
survives as root, as
the quickstart warns, and is killed as an unprivileged user; 11 minutes 25 seconds for 579 before the extension, 8 minutes 11 seconds for
539 on 2026-12-15 and 7 minutes 22 seconds for 436 on 2026-12-14), then about 18 minutes for the whole
suite; both vary with the load of the machine, the 5 minutes that the baseline fitted into ended
with the mutants that the fixes added, the 15 minutes that followed ended with the extension of the
execution authority change, the 20 minutes ended with phase 2b's network of the coding agent, and
the kill list runs every night, not on every change)

**Constraints**: offline (no network, no real infrastructure but the MySQL server of the tests that
need one, no secrets in the source); no
edit under `packages/` or `apps/` for the baseline itself (convergence tasks edit `apps/core`,
`packages/services`, `packages/sdk` and `packages/platform` with the maintainer's approval); no
change to the CI workflows without the maintainer's decision (they would run every package's CI;
T042 added the job `invariants` to `ci.yml` and the nightly workflow on 2026-12-12)

**Scale/Scope**: 19 contexts, 353 invariants, 5215 invariant test cases (11619 with the registry, harness and kill-list cases), 4828 mutants, 250 gaps (3 open, 247 closed)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v8.8.0.*

The table speaks of registered gaps. Three are open: GAP-53 under principle III, by the maintainer's
decision; GAP-97 under principle X, accepted by the maintainer; and GAP-223 under principle II, where a
versioned bucket keeps old bytes of a file that was deleted before the erasure.

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | GAP-01 (critical) closed 2026-12-11, GAP-02, GAP-03 and GAP-06 (high) and GAP-10 (medium) closed 2026-12-12; GAP-22 and GAP-23 (high, the `none` and Firejail runtimes of the Code Interpreter did not separate tenants) closed 2026-12-14: they run generated code only behind an acknowledgement and gVisor is the default; GAP-32 (high, the user a worker acted as was read from a field that a client writes) and GAP-34 (low, an Assistant update read a foreign vector store back) closed 2026-12-16, and INV-IAM-08 is now proved over every route of the table (INV-AUT-04, INV-AUT-06); GAP-38 (a message named an Assistant nobody checked), GAP-40 (a web cache that two tenants shared) and GAP-43 (two unguarded vector-store methods), all low, closed 2026-12-16 (INV-AUT-15, INV-AUT-16, INV-AUT-06); GAP-45 (medium, a fine-tuned model resolved for any owner who had its id) closed 2026-12-17 (INV-TRN-03); since v4.0.0 a coding session's account link and repository binding answer another owner like missing ones (INV-COD-22); GAP-54 (high, the usage ledger, which verifies a call's lineage against its owner's live rows, refused every managed call of an Agent Mode Run) closed 2026-12-19 (INV-INF-02 restated); since v6.0.0 an owner's network credential answers another owner like a missing one, whatever the host (INV-COD-29); since 016 T083 an answer that the egress proxy's cache kept is given only to the owner whose session downloaded it, whatever the host (INV-COD-31); GAP-88 (medium, a managed model's host could serve one owner's request from another owner's in the prompt cache that all owners share) closed 2026-12-23 (INV-INF-18); GAP-210 (critical, a dataset could name another tenant's file), GAP-151 (high, a resource without an owner belonged to everyone it was shared with), GAP-154 (high, naming a user in a thread told their email address and name), GAP-185 (high, administrators read and changed any owner's vector store) and GAP-188 (low, a chosen id said whether another tenant had it) closed 2026-12-26 and 27 (INV-TRN-04, INV-CNV-01, INV-AGT-01, INV-IAM-14, INV-KNW-03, INV-KNW-15); since 2026-12-29 what an agent keeps about a user is kept for one end user of one tenant (INV-MEM-01, INV-MEM-02, INV-MEM-04) |
| II Erasure fenced and durable | Passes with a gap | PI-01, PI-02, PI-03, INV-LED-08 enforced; GAP-03 (erasure reaching a forged sender) closed 2026-12-12; GAP-44 (medium, the training application skipped the erasure fence) closed 2026-12-16 (INV-AUT-21); PI-18 enforced and GAP-50 (medium, erasure could delete the usage record of a call that had not ended) closed 2026-12-18; since v6.0.0 an owner's erasure has the egress proxy forget their network credentials at once and deletes their rows with their other credentials (INV-COD-29), and the same forget drops the answers that the proxy's cache kept for the owner (INV-COD-31); GAP-72 (medium, an erasure was reported as done while the owner's coding workspaces stayed, once the coding tool was switched off or one of its settings was not valid) closed 2026-12-22 (INV-COD-04); GAP-150, GAP-180, GAP-200 and GAP-213 (high, another account's work, a dead process, a stranger's open socket or a trained model held an erasure open for good), GAP-159 and GAP-182 (high, what the erased account wrote or its files' bytes stayed) and GAP-157 (medium, writes that took no fence) closed 2026-12-26 (INV-IAM-04, INV-IAM-13, INV-IAM-16, INV-KNW-06, INV-KNW-07, INV-SBX-12, INV-TRN-07); an erasure removes every stored copy of the files that the account still has, their versions included (INV-IAM-17), and GAP-223 (medium) is open: on a versioned bucket without a rule for old versions, a file deleted before the erasure keeps them; GAP-246 and GAP-247 (medium, access taken away stayed with a proxy that missed the message, and the record of it stayed for ever) closed 2026-12-30: an erasure ends only once every proxy has confirmed (INV-COD-59); GAP-260 (medium, a deleted conversation stayed in the records of its Runs) and GAP-262 (medium, a restored backup brought back what had been deleted) closed 2026-12-31 (INV-RUN-24, INV-ARC-14) |
| III Aggregates own their invariants | Passes with a gap | INV-RUN-04 and INV-IAM-09 enforced; GAP-05, GAP-13, GAP-11 (medium) and GAP-12 (low) closed 2026-12-12 and GAP-76 (low, a cancelled run could carry the text of a failure) closed 2026-12-22; GAP-79 (medium, no pull request could be opened in a private repository) closed 2026-12-22 (INV-COD-25 restated); GAP-80 (medium, what a coding Run's model wrote beside its calls was not given back to it) and GAP-82 (low, the model was told a folder that its environment does not have) closed 2026-12-23 (INV-COD-35, INV-COD-01 restated); GAP-86 (medium, no archive could be imported into a workspace) closed 2026-12-23 (INV-COD-04 restated); GAP-89 (medium, the copy of a thread that a model is sent began anew with the first message after a pause) closed the same day (INV-CNV-10); PI-13 enforced and GAP-19 (medium, a model turn with no reply and no tool call completed its run) closed 2026-12-13; INV-RUN-09 enforced and GAP-91 (medium, a Run on Ergo could be completed with nothing done, because its model was asked to write its calls where its worker reads none) closed 2026-12-23; INV-RUN-10 enforced and GAP-93 (medium, a call to the model that failed could end a Run as completed) closed 2026-12-23, with PI-13 on every worker of the engine; GAP-96 (high, the results of calls that a worker keeps as text never reached the model of a coding Run) closed the same day (INV-COD-12 restated); INV-AGT-05 enforced and GAP-26 (medium, the Playground assistant was created with a 2048-token cap that its owner never chose) closed 2026-12-14; INV-AUT-03 enforced and GAP-32 closed 2026-12-16 (the engine's bookkeeping keys in a Run's metadata cannot be written by a client); INV-AUT-14 enforced and GAP-39 (low) closed 2026-12-16 (nor can the turn counter); PI-17 enforced and GAP-46 and GAP-47 (medium, a prompt that Core writes itself lost a run's tool exchanges, and back-to-back calls were lost) closed 2026-12-18; PI-19 partial since 2026-12-19: a coding Run's context keeps its task, its request and whole tool exchanges (INV-COD-12), and an ordinary Run's, cut by the legacy truncation, does not yet: GAP-53 (medium) open by decision until the maintainer decides 016 research M11, encoded as a strict expected failure; GAP-152, GAP-153, GAP-160, GAP-162, GAP-212 and GAP-219 (high), GAP-156, GAP-163, GAP-164, GAP-166 and GAP-167 (medium) and GAP-169 (low) closed 2026-12-26 and 27: a field that a request accepts is applied or refused, a deleted message leaves the history, and a Run or a training job whose process died ends (INV-AGT-06, INV-AGT-07, INV-CNV-10, INV-CNV-13, INV-RUN-10, INV-RUN-14, INV-RUN-16, INV-RUN-17, INV-TRN-02, INV-TRN-06); GAP-238 and GAP-240 (a cancel broke a reply's stream off), GAP-243 (a Run recorded settings that it never sent) and GAP-244 (a reply that was a JSON object was lost) closed 2026-12-27 to 29 (INV-RUN-21, INV-RUN-14, INV-RUN-22); GAP-257 (medium, a second answer to one call of the client's own function was taken, and an answered call could be run again) closed 2026-12-30 (INV-RUN-23, INV-SDK-04); GAP-270 (high) and GAP-271 (medium, one MCP server that failed or said no goodbye held up or ended a whole Run) closed 2026-12-31 (INV-TOL-07), and GAP-272 (low, the command-line client made Assistants that it did not find again) closed 2027-01-01 (INV-SDK-07) |
| IV Evidence append-only and verifiable | Passes | GAP-17 (medium, no anchor or verifier for the hash chain) closed 2026-12-12; INV-HRN-03 and INV-HRN-04 enforced and GAP-27 (high, an agent run left no durable, ordered, verifiable record of its steps) closed 2026-12-15; GAP-181, GAP-190 and GAP-191 (high) and GAP-173 and GAP-196 (medium) closed 2026-12-26: work that holds money ends its hold whatever ends the work, and a later pass finishes what a dead process left (INV-TOL-08, INV-TOL-09, INV-INF-09, INV-INF-26); since v8.2.0 a coding session whose time is billed is held for before it starts and never billed beyond its hold (INV-COD-56 to INV-COD-58); GAP-261 (medium, no evidence ever went and nobody could hold any) closed 2026-12-31: it goes as a whole after a year, and its anchors last as long (INV-LED-09, INV-LED-05) |
| V Secrets never leave, errors say nothing | Passes | GAP-07, GAP-08, GAP-14, GAP-16 and GAP-18 (medium) closed 2026-12-12; GAP-21 (critical, the configuration the platform generated ran generated code with no isolation) closed 2026-12-14; GAP-35 (low, a signer fell back to a default secret) and GAP-36 (low, file search described a failing store) closed 2026-12-16 (INV-AUT-07, INV-ARC-03); GAP-37 (high, a database connection URL with a literal password in the source of a public repository) closed 2026-12-16 (INV-AUT-18); since v4.0.0 the credential of a coding session's pushes is minted for that session, held by the git proxy alone and never stored or logged (INV-COD-23); since v6.0.0 a network credential that an owner stores for a host is encrypted, write-only, never returned, logged or put in a refusal, and released only to the egress proxy of the owner's session (INV-COD-29, INV-COD-30); GAP-64 (low, SearxNG's secret key fixed in the shipped settings) closed 2026-12-20 (INV-AUT-18 restated); GAP-118 and GAP-122 (medium, Core's log held what Runs searched for and what was said in them) closed 2026-12-23 (INV-TOL-06, INV-RUN-11); GAP-214 (critical, the shipped stacks let anyone on the network use their data stores and run code on Ray) and GAP-215 (high, every inference image let one fixed key log in as root), GAP-170 (high, a caller's provider key stayed in a client for the life of the process) and GAP-174, GAP-183, GAP-184, GAP-217 and GAP-236 (medium: a refusal that repeated the request, files that ran on the API's origin, download links in logs and traces, an `.env` that others could read, an administrator's key in the sandbox's container) closed 2026-12-26 and 27 (INV-ARC-05, INV-ARC-06, INV-INF-07, INV-INF-19, INV-KNW-08, INV-KNW-09, INV-DST-03, INV-SBX-17); since 2026-12-26 a workload of a cloud deployment gets short-lived credentials of its own from a broker on its host, and no container reaches the metadata service (INV-WLD-01 to INV-WLD-07); GAP-251 (low, the sandbox's log named a file whose upload failed) closed 2026-12-30, no level that `LOG_LEVEL` can name writes what a Run said (INV-ARC-12), the keys that protect stored secrets are replaced without losing one (INV-INF-31), and GAP-258 (medium, the SDK wrote its log, conversations included, into the program that used it) closed the same day (INV-SDK-05); GAP-263 (medium, nothing stopped the access of one account but its erasure) and GAP-264 (medium, logs and traces had no end) closed 2026-12-31 (INV-IAM-18, INV-ARC-15); since v8.7.0 an owner lets agents into their account at a service by signing in there, and the sign-in ends here and there (INV-TOL-21 to INV-TOL-23); GAP-274 (medium, a managed reply at its limit was told as an internal error) closed 2027-01-01 (INV-RUN-17) |
| VI Outbound access policy-gated | Passes | PI-06 enforced; GAP-04 (critical) closed 2026-12-11; GAP-33 (critical, the destination of a vLLM or Ollama request could be set by a field of the Run) closed 2026-12-16 (INV-AUT-05); since v3.0.0 a coding session's requests through the egress proxy pass this policy and its allow-list (INV-COD-15), and since v4.0.0 the git proxy's requests for a session go only to the git host, over HTTPS, and pass it too (INV-COD-20); since v5.0.0 an origin that the operator listed with its own private networks is reached through the egress proxy only at addresses inside those networks, never because an owner named it (INV-COD-15); since 016 T072 a GitHub Enterprise Server that the operator listed with its own networks is reached by the git proxy only at addresses inside them (INV-COD-26); since 016 T083 an answer that the egress proxy's cache gives was fetched under this policy for the same owner and host and is given only after the same checks (INV-COD-31); since v6.1.0 the connections that Core opens for a model or a tenant leave only through the agent egress plane, which checks each pinned address again, the browser and SearxNG reach no network but Core's API's, and the outbound planes share one core and import nothing of one another (INV-GWY-01 to INV-GWY-06, INV-ARC-04): GAP-59 to GAP-61 (medium) and GAP-62 and GAP-63 (low) closed 2026-12-20; GAP-197 and GAP-199 closed 2026-12-26 and 27: a bound of the plane is told as a bound, and a redirect hands the operator's contact to no other host (INV-GWY-04, INV-TOL-13); GAP-266 (medium, what a host of a coding session's list may learn was left to the list alone) closed 2026-12-31 (INV-COD-60) |
| VII One published language | Passes | GAP-09 (high) and GAP-15 (medium) closed 2026-12-12; GAP-218 (high, the SDK asked for a release of the shared package that lacked a name it imports) closed 2026-12-26 (INV-SDK-02); GAP-250 (low, Core's package named a web framework that its images no longer had) closed 2026-12-30 (INV-ARC-09); GAP-265 (low, an installation of the SDK brought a part of the server) closed 2026-12-31 (INV-SDK-06); since v8.7.0 the documents on inference and the reference of the API are held to the code (INV-INF-32, INV-ARC-17) |
| VIII Invariants are executable | Passes | every invariant has a test; 4828 required mutants; registry checks green |
| IX Untrusted code in a disposable least-privilege sandbox | Passes | INV-SBX-01 to INV-SBX-11 and PI-14: GAP-20 to GAP-25 closed 2026-12-14; GAP-48 (critical, the computer shell ran outside the sandbox) and GAP-49 (high, the sandbox container held the whole configuration and the stack's network) closed 2026-12-18 (see [013 plan](../013-execution-sandbox/plan.md)); INV-COD-02, INV-COD-05 and PI-16 enforced 2026-12-19: a coding session is created for one attempt, under gVisor only, and its workspace is never mounted for another owner; INV-COD-14, INV-COD-16 and INV-COD-17 enforced the same day: a session's network, when its Run turns it on, is downloads through the egress proxy only, and the sandbox's container reaches nothing but the proxy's sockets; INV-COD-19, INV-COD-21 and INV-COD-24 enforced the same day: a session's pushes go through the git proxy only, to its own branch of its workspace's repository, created or fast-forwarded, with a credential that it never sees; since v5.0.0 the egress proxy's sockets may also reach the operator's private origins, at addresses inside the networks listed for them only, and the proxy's rules let through exactly those networks (INV-COD-15); since v6.0.0 the proxy may also add the one credential that the session's owner stored for the exact host of a tunnel, after every check, while the session never holds it and nothing it sends can carry its own (INV-COD-30; see [016 plan](../016-coding-agent/plan.md)); GAP-201 (high, the Code Interpreter rewrote a program before it ran it) and GAP-202 to GAP-207 and GAP-236 (medium: limits that did not hold for the shell, for a reader that stopped or for one account, files that vanished without a word, a setuid program in the image) closed 2026-12-26 and 27 (INV-SBX-10, INV-SBX-13 to INV-SBX-17); since v8.2.0 a billed session ends with the time that its hold covers (INV-COD-57); GAP-252 (medium, the files of a shell that ended with its server stayed on the host) and GAP-255 (medium, where memory ran out the sandbox service could end instead of a run) closed 2026-12-30 (INV-SBX-07, INV-SBX-20); GAP-278 (medium, an upgrade stopped the sandbox of an older installation) closed 2027-01-02 (INV-SBX-09) |
| X Agent execution explicit, bounded and durable | Passes | INV-HRN-01 to INV-HRN-10 and PI-15: GAP-27 and GAP-28 (high), GAP-29 and GAP-30 (medium) closed 2026-12-15 (see [014 plan](../014-agent-harness/plan.md)); GAP-65 (high, the engine never opened the attempt of a Run that was asked for at the route) and GAP-71 (medium, a worker that had lost its Run could still write into its thread) closed 2026-12-21 (INV-HRN-01 and INV-HRN-08 restated); PI-22 enforced and GAP-73 and GAP-74 (high, on MySQL a cancel failed beside a write of the Run's worker, and a writer that had waited decided from an old read) and GAP-75 (medium, the first writes of different Runs refused each other) closed 2026-12-22; GAP-81 (medium, one model answer that broke off ended a coding Run) closed 2026-12-23 (INV-COD-36: a coding Run asks again a bounded number of times, inside its budget); GAP-92 (medium, a reply that was cut off or broke off could end a coding Run as completed) closed the same day (INV-COD-39: the Run goes on, and the model is told why, as often as after a failed call); GAP-83 (medium, a coding Run lost a second of the platform's own at every call), GAP-84 (medium, the model was told neither its budget nor how a task ends, and the owner's number of turns bound no coding Run) and GAP-85 (medium, no prompt cache could serve a coding Run) closed the same day (INV-COD-37, INV-COD-38, INV-IAM-12); since v6.2.0 what any Run sends its model grows at its end, and GAP-87 (medium, a prompt cache could serve no Run but the first half of a coding Run) and GAP-90 (low, no caller was shown what a host had stored) closed the same day (INV-RUN-08, INV-INF-18), and GAP-175 (medium, a Run on Kimi paid in full for its history at every call) on 2026-12-30; since v6.3.0 no coding Run is completed on its model's word, and GAP-97 (medium, whether its work passes a test was looked at by nobody) and GAP-98 (low, calls that only read ran one after another) closed the same day (INV-COD-41 to INV-COD-44); PI-16 enforced 2026-12-19: a coding session lives inside one attempt and is closed with it; since v7.1.0 a Run that goes in circles ends as failed, its change may be read once, and its context is kept to a working size (INV-COD-54, INV-COD-55, INV-COD-12); since v8.0.0 the platform runs no test of a project before a Run ends, and GAP-97 is open again, accepted by the maintainer on 2026-12-26; GAP-161 (high, two requests for one Run both executed it) and GAP-208 and GAP-209 (medium, what a takeover and the recovery of lost workers missed) closed the same day (INV-RUN-13, INV-HRN-05, INV-HRN-09); GAP-269 (low, the call of a cancelled Run went on until its model's server said its next word) and GAP-275 (medium, a cancelled reply of seven workers ended with an error) closed 2027-01-01 (INV-RUN-26, INV-RUN-21) |
| XI Authority decided by the platform | Passes | INV-AUT-01 to INV-AUT-25: GAP-33 (critical), GAP-32 and GAP-37 (high), GAP-31 and GAP-44 (medium), GAP-34, GAP-35, GAP-36 and GAP-38 to GAP-43 (low) closed 2026-12-16 (see [015 plan](../015-execution-authority/plan.md)); GAP-211 (high, anyone could replace what the deployment served through the legacy model routes), GAP-158 (medium, provisioning gave an administrator's key to whoever named the address) and GAP-198 (medium, three names that the dispatcher routed and the registry did not know) closed 2026-12-26 (INV-TRN-05, INV-IAM-15, INV-AUT-02); what an agent may keep about a user is its Assistant's declaration and its Thread's, never the model's (INV-MEM-03); GAP-268 (medium, a tool call in the form of its model's own family was shown to its reader or lost) closed 2027-01-01 (INV-RUN-25) |
| XII What a caller sizes has a bound | Passes | added 2026-12-26 (v8.1.0) with the gaps that it judges: GAP-155, GAP-192 and GAP-193 (high, one account's history, one page or one tenant's server could stall the service) and GAP-179, GAP-186, GAP-187, GAP-194, GAP-206 and GAP-221 (what one owner keeps, asks for or runs at once) closed 2026-12-26 and 27 (INV-CNV-12, INV-INF-12, INV-INF-19, INV-INF-24, INV-KNW-11 to INV-KNW-13, INV-KNW-22, INV-TOL-10, INV-TOL-11, INV-SBX-14, INV-SBX-16, INV-MEM-05, PI-21); since 2026-12-30 the sandbox service as a whole has a memory and a CPU cap without a word from the operator (INV-SBX-20); GAP-273 (medium, one of two searches at the same moment was refused) closed 2027-01-01 (INV-KNW-23); GAP-276 (high, callers behind one proxy shared one allowance of requests) and GAP-277 (medium, a container's log and memory had no end but the host's) closed 2027-01-02 (INV-ARC-18, INV-ARC-20); since the same day an administrator sees how much of the bounds is in use (INV-ARC-19, INV-COD-62) |

The baseline is allowed to fail principles I, III, V, VI and VII because it describes existing
behaviour; each failure is a registered gap with a remediation task in [tasks.md](tasks.md)
(Convergence phase). New work must not add gaps. Principle VI passes since GAP-04 closed and
principle III since GAP-05 and GAP-13 closed, principle VII since GAP-09 and GAP-15 closed,
principle IV since GAP-17 closed, principle I since GAP-10 closed and principle V since GAP-18
closed: every principle passed on 2026-12-13. Principle IX, added on 2026-12-14 with the
execution sandbox, was partial while the gaps behind principles I and V that it registered (GAP-21
to GAP-24) were open by decision; the maintainer decided what the legacy runtimes become, and
every principle passes again. Principle X, added on 2026-12-15 with the agent harness, passes: its
four gaps were registered and closed in the change that added the principle. Principle XI, added on
2026-12-16 with the execution authority context, passes the same way: its six gaps were registered
and closed in the change that added it. Principle IX was extended on 2026-12-18 (v1.6.0) and
passes the same way: GAP-48 and GAP-49 were registered and closed in the change that extended it.
Version 1.7.0 (the same day) changes no principle: it adds a rule to the development workflow for
controls that live in deployment configuration, which the sandbox's compose files meet (T090).
Version 1.8.0 (the same day) extends principle II, which passes the same way: GAP-50 was registered
and closed in the change that extended it (T092). Version 2.0.0 (2026-12-19) changes principles IX
and X for the coding session of spec 016, which pass: the session's rules are enforced and proved in
the change that made them (INV-COD-02, INV-COD-05, PI-16), and no gap was registered (T093).
Version 3.0.0 (the same day) changes principles VI and IX for that session's network, which pass the
same way (INV-COD-14 to INV-COD-17), with no gap registered (T098). Version 4.0.0 (the same day)
changes principles VI and IX for that session's pushes, and names two of their rules in the
invariants lines of I and V, which pass the same way (INV-COD-19 to INV-COD-24), with no gap
registered (T100). Phase 3 of the coding agent (the same day) needs no amendment: its rules pass
v4.0.0 as it stands (INV-COD-12, INV-COD-13), GAP-54 was closed in the same change, and GAP-53 is
open under III by decision (T102). Version 5.0.0 (the same day) changes principles VI and IX for the
operator's private origins of the egress proxy, which pass the same way (INV-COD-14 and INV-COD-15
restated), with no gap registered (T108). Pull requests from a session's branch (the same day) need
no amendment: INV-COD-25 passes v5.0.0 as it stands, with no gap registered (T110). Nor does the
operator's git host (the same day): INV-COD-26 passes v5.0.0 as it stands, with no gap registered
(T112), nor the Responses API on the route (the same day): INV-INF-15 passes v5.0.0 as it stands,
with no gap registered (T114), nor the Anthropic Messages API on the route (2026-12-20):
INV-INF-16 passes v5.0.0 as it stands, with no gap registered (T116), nor approve mode for coding
Runs (the same day): INV-COD-27 passes v5.0.0 as it stands, with no gap registered (T120), nor
steering of coding Runs (the same day): PI-20 passes v5.0.0 as it stands, with no gap registered
(T122), the safe repeats of the coding agent's outside calls (the same day) close GAP-57 and
GAP-58 under v5.0.0 as it stands, with INV-COD-21, INV-COD-24 and INV-COD-25 restated (T124),
coding Runs that keep running when their stream closes (the same day) need no amendment
either: PI-21 passes v5.0.0 as it stands, with INV-HRN-06 and INV-COD-18 restated and no gap
registered (T126), and nor do explorer sub-runs (the same day): INV-COD-28 passes v5.0.0 as it
stands, with INV-COD-01, INV-COD-05, INV-COD-10 and INV-AUT-03 restated and no gap registered
(T128). Version 6.0.0 (the same day) changes principles V and IX for the owner's network
credentials that the egress proxy adds, which pass the same way (INV-COD-29 and INV-COD-30, with
INV-COD-01, INV-COD-14 and INV-COD-16 restated), with no gap registered (T130). The cache of
anonymous downloads (the same day) needs no further amendment: INV-COD-31 passes v6.0.0 as it
stands, with INV-COD-16, INV-COD-17 and INV-COD-30 restated and no gap registered (T132).
Version 6.1.0 (the same day) adds to principle VI for the outbound gateway, which passes the same
way (INV-GWY-01 to INV-GWY-06, INV-ARC-04), with GAP-59 to GAP-64 registered and closed in the
change that made it (T134). The second reading of the merged coding agent (2026-12-21) needs no
amendment: v6.1.0 passes as it stands, with GAP-65 to GAP-72 registered and closed (T140). Nor does
what a MySQL server showed the day after: PI-22 passes v6.1.0 as it stands and says how principle X's
one worker, final cancel and fenced writes hold between processes, with GAP-73 to GAP-75 registered
and closed (T142), and GAP-76, which the same runs showed, with INV-RUN-04 restated (T144). Nor do
the check of a key beside the event loop and the MySQL server in CI (2026-12-22): INV-IAM-11 is new
and passes v6.1.0 as it stands, with GAP-77 and GAP-78 registered and closed (T145, T043). Nor does
the token that opens a pull request in a private repository (the same day): it may read the contents
of the one repository whose pull requests it writes, for one request, and never reaches a session, so
principle IX passes as it stands, with INV-COD-25 restated and GAP-79 registered and closed (T148).
Nor do the rules that the coding agent's first trials beside another harness led to (2026-12-23): what a
model writes beside its calls stays in the thread of the owner whose Run it is, and a further call after
a fault that passes is a turn of the Run's budget and, on a managed model, an attempt with its own
admission, so principles III and X pass as they stand, with INV-COD-35 and INV-COD-36 new, INV-COD-01
restated and GAP-80 to GAP-82 registered and closed (T149). Nor do the platform's own time for a step
and the steps of a task (the same day): the budget of a coding Run is its owner's within the
platform's, which bounds principle X more tightly than before, and of a key that is presented a process
remembers only that the service's own, which it holds in the clear anyway, matched its hash, so
principles I and V pass as they stand, with INV-COD-37, INV-COD-38 and INV-IAM-12 new, INV-COD-36
restated and GAP-83 to GAP-85 registered and closed (T150). Nor does the import of an archive after
the Files service's new storage (the same day): the archive is read after the same checks of its
owner as before, from where its own record says that it lies, so principles I and III pass as they
stand, with INV-COD-04 restated and GAP-86 registered and closed (T151). Version 6.2.0 (the same day)
adds to principles I and X for prompt caching, which pass the same way (INV-INF-18, INV-RUN-08 and
INV-CNV-10, with INV-COD-35, INV-COD-37 and INV-COD-38 restated), with GAP-87 to GAP-90 registered and
closed in the change that made it (T152). Nor does the form in which a model is asked for its calls (the
same day): no Run is completed because its model wrote a call where its worker reads none, so principle
III passes as it stands, with INV-RUN-09 new, PI-13 restated and GAP-91 registered and closed (T153).
Nor does what the end of a model's reply means (the same day): a reply that was cut off, broke off or never
came is no end of a task any more, and each further call is a turn of the Run's budget as before, so
principles III and X pass as they stand, with INV-COD-39 and INV-RUN-10 new, PI-13, INV-COD-11, INV-COD-12,
INV-COD-13, INV-COD-28, INV-COD-36 to INV-COD-38 and INV-HRN-05 restated and GAP-92, GAP-93 and GAP-96
registered and closed (T154).
Nor does what an answer of the coding agent's terminal tells (the same day): the shell runs the same
commands behind the same walls, and what is told of their ends is true now, so principles III and X pass as
they stand, with INV-COD-40 new and GAP-94 and GAP-95 registered and closed (T155). Nor does what the
egress proxy asks of a coding session's request (the same day): it forwards less than before and nothing
new, so principles V and IX pass as they stand, with INV-COD-16, INV-COD-30 and INV-COD-31 restated and
GAP-107 registered and closed (T162). Nor do the settings of the command-line client (the same day): it
takes its key and its address from its user alone, so principle V passes as it stands, with INV-SDK-01 new
and GAP-108 registered and closed (T163). Nor does what the calls to a model promise at their edges (the
same day): a reply that was paid for reaches its caller, no credit is held for a call that was not served, a
cancel ends what it cancels, a call is read in the form in which its tool was offered and whoever meets a
bound of Core's own is told which, so principles III, V, VII and X pass as they stand, with INV-COD-12,
INV-COD-13, INV-COD-28, INV-INF-09, INV-INF-11, INV-INF-12 and INV-RUN-09 restated and GAP-109 to GAP-117
registered and closed (T164). Nor does the end of a Run whose client went away (the same day): the steps that
belong to it are done, so principles III and X pass as they stand, with INV-HRN-08 restated and GAP-121
registered and closed (T164).
Nor do the four steps of the coding agent's tools (the same day): kept outputs and commands in the
background live and end inside the session's sandbox, what a call is for is shown and recorded nowhere, and
the repository's file for agents is told to the model as data, while what a Run may do is decided where no
context is read; so principles IV, IX, X and XI pass as they stand, with INV-COD-45 to INV-COD-48 new,
INV-COD-03, INV-COD-10, INV-COD-12, INV-COD-27 and INV-COD-40 restated and GAP-102 registered and closed
(T160).
Version 6.3.0 (the same day) adds to principle X that a coding Run is never completed on its model's word,
which passes the same way (INV-COD-41 to INV-COD-43), with GAP-97 registered and closed in the change that
made it (T156). Nor does what a coding Run is told when many steps have changed nothing, with INV-COD-38
restated (T157), nor which calls of one reply run at the same time: Core proves from the calls that they
only read, nobody can claim it, and each keeps its admission, its record and its place, so principles III, X
and XI pass as they stand, with INV-COD-44 new and GAP-98 registered and closed (T158). Two repairs of what a Run tells
its model and its reader change no principle (GAP-99 and GAP-100, T159).
Nor does what a coding Run asks outside its session (the same day): a search, a page and a call to an MCP
server go the way of its commands, what others wrote reaches the model as others' words while what a Run may
do is decided where no text is read, no log line holds what was asked, and a session with an MCP server ends
with its Run; so principles II to VI, X and XI pass as they stand, with INV-COD-49 to INV-COD-51, INV-TOL-06
and INV-TOL-07 new, INV-COD-10 and INV-COD-27 restated and GAP-118 to GAP-120 registered and closed (T165,
T166). Nor does what Core's log may hold of a Run: no line of it says what is said in one, on whatever
worker, so principle V passes as it stands, with INV-RUN-11 new and GAP-122 registered and closed (T169).
Nor does how often a coding Run asks its model again: who pays for its calls pays for one further reply in a
row and no more, whatever was wrong with the last one, so principle X passes as it stands, with INV-COD-11,
INV-COD-36, INV-COD-39, PI-13 and INV-HRN-05 restated (T170). Nor does a call that nobody can read: it ends no
task and is told to its model, and the further call is a turn of the Run's budget under the same limit, so
principle X passes as it stands, with INV-COD-39 restated and GAP-123 registered and closed (T171). Nor does
what a call is sent of one reply's results: they are data that a model is shown shorter and the thread keeps
whole, so principles III and X pass as they stand, with INV-COD-12, INV-COD-13 and INV-COD-49 restated and
GAP-124 registered and closed (T175). Nor does how often a sandbox's memory is looked at: the code does now what the
documents said, so principle IX passes as it stands, with INV-SBX-06 and INV-COD-03 restated and GAP-131 registered
and closed (T180). Nor does what a stop of Core leaves: a Run that the process was serving ends as after its owner's
cancel, so principles III and X pass as they stand, with INV-RUN-12 new and GAP-132 registered and closed (T181).
Nor does when a summary of a thread is paid for: fewer are, a useless one counts as the one further call that may be
paid for in a row, and none of a Run's bounds is wider, so principle X passes as it stands, with INV-COD-12, INV-COD-13
and INV-COD-36 restated and GAP-126 registered and closed (T184).
Nor does what a second independent reading of the coding agent found (the same day): an owner's yes covers what
they were shown, in the shell for which it was written, and nothing else, so principle X passes as it stands, with
INV-COD-27 restated and GAP-127 and GAP-128 registered and closed (T176, T177).
Version 7.0.0 (2026-12-24) let the platform's own run of a project's tests be repeated, the one exception to
"never run again"; version 8.0.0 took that run away and the exception with it. Version 7.1.0 (2026-12-25) added to
principle X for long work: a Run that goes in circles is told and then stopped, its change may be read once
before it ends, and its context is kept to a working size (INV-COD-54, INV-COD-55, INV-COD-12, INV-COD-13). Version 8.0.0 (2026-12-26)
weakened principle X by the maintainer's decision: the platform holds no coding Run to its tests, and GAP-97 is
open as accepted. Version 8.1.0 (the same day) added principle XII and requirements to I to V and X, the severity scale
and the rule for deployment configuration, with the gaps of that day's convergence registered and closed.
Version 8.2.0 (2026-12-29) added the billed time of a coding session to principles IV and IX (INV-COD-56 to
INV-COD-58), with no gap registered. Version 8.3.0 (2026-12-30) adds to principles II and V what the code
already did or does since that day: an erasure waits until every place that holds the account's access has
dropped it, access taken away is on record until every such place has confirmed, the keys that protect stored
secrets can be replaced, and no level of the log writes what a Run says; the invariants lines name what they
had left out, and the deployment rule says that an image names its own migrations (T214 to T220). Version 8.4.0
(the same day) adds to principle V how an owner lets the platform into their own account of a cloud, with the
AWS account behind AWS's MCP server as its first case (INV-TOL-18, INV-TOL-19; T227), and to principle VII that
Core does what the version of an outside server's protocol asks (INV-TOL-20; T228). Version 8.5.0 (the same day)
adds to principle III that a call of a client's own function keeps the answer that it got first (INV-RUN-23,
INV-SDK-04; T229), to principle V that the SDK leaves its log to the program that uses it (INV-SDK-05; T231), and to
the workflow section that a release stands only where the API that it started sends its security headers
(INV-ARC-10; T213). Version 8.6.0 (2026-12-31) adds to principle II that a deletion reaches every record of what was
said, and holds when a backup is restored (INV-RUN-24, INV-ARC-14; T235, T236), to principle IV that evidence goes as a
whole once its period is over and never while a person holds it (INV-LED-09; T234), to principle V that all access of one
account can be stopped and given back (INV-IAM-18; T237), to principle VII that a client installs no part of the server
(INV-SDK-06; T241), and to the workflow section that a release limits how long the logs of its host last (INV-ARC-15;
T238). Version 8.7.0 (the same day) adds to principle V how an owner lets agents into their account at a service, by
signing in there (INV-TOL-21 to INV-TOL-23; T252), to principle VI that a host of a coding session's list learns which
download the session asks for, and nothing beside it (INV-COD-60; T242), to principle VII that the documents on inference
and the reference of the API say what the code does (INV-INF-32, INV-ARC-17; T254, T256), and to the workflow section that
an image contains this repository's packages at the versions of its release and gets its own version only once it was
started (INV-ARC-16; T244). Version 8.8.0 (2027-01-02) adds to principle V that what a process remembers of a key that it
checked says nothing of the key and never outlives its row (INV-IAM-12; 002: T048), and to principle XII that an
allowance of requests belongs to the key that makes them, and that whoever is refused learns when to ask again
(INV-ARC-18; T261), that an operator can see how much of the bounds is in use, in numbers that name nobody (INV-ARC-19,
INV-COD-62; T263), and that no container of a shipped stack goes on without an end (INV-ARC-20; T264); and to the workflow
section that an upgrade takes a control as a whole or not at all (INV-SBX-09; 013: T062), and that a release reaches its
host, proves itself there and comes back by itself (INV-ARC-21; T265).

## Migration plan (a deployment that runs a compose file of its own)

A release does not change a compose file that a deployment keeps. Its operator makes these changes;
the shipped `packages/platform/docker-compose.yml` of that release shows each one. For that
deployment a control is in place only once the checks below pass where it serves.

### Data stores (T205, INV-ARC-05)

1. **The change.**
   - Publish every data store on the loopback interface or not at all: `127.0.0.1:3307:3306` for
     MySQL, `127.0.0.1:6379:6379` for Redis, `127.0.0.1:6333:6333` and `127.0.0.1:6334:6334` for a
     published Qdrant, `127.0.0.1:...` for Samba's ports. Another host reaches them through an SSH
     tunnel or a private network, never through the host's public address.
   - Put two new values in `.env`, each from `openssl rand -hex 32`: `REDIS_PASSWORD` (it goes into
     an address: letters, digits and `. _ ~ -` only) and `QDRANT_API_KEY`.
   - Redis: `command: ["redis-server", "--requirepass", "${REDIS_PASSWORD:?set it in .env}"]`.
     Every client (API, training API, training worker) gets
     `REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379/0`.
   - Qdrant: `QDRANT__SERVICE__API_KEY: ${QDRANT_API_KEY:?set it in .env}`, and
     `QDRANT_API_KEY` for the API and the ingestion worker. Move both to the images of this release
     first or in the same change: an earlier image sends no key and is refused.
   - Remove every `:-default` after a password, and every password written into the file.
2. **Read-only checks, where the stack serves.**
   - `docker compose config | grep -B3 'published:'`: each data store's port has
     `host_ip: 127.0.0.1`.
   - `ss -ltn | grep -E ':(3307|3308|6379|6333|6334|139|445|1139|1445) '` on the host: only
     `127.0.0.1` addresses.
   - `docker exec redis redis-cli ping` answers `NOAUTH`.
   - `docker exec <api container> python -c "import os,httpx;print(httpx.get(os.environ['QDRANT_URL']+'/collections').status_code)"`
     prints `401`, and a file search through the API answers.
3. **Rollback.** Restore the saved compose file and `.env` and recreate the changed services. No data
   changes, so nothing else to undo.
4. **Credentials to rotate.** Where Redis was reachable from beyond the host, treat what it held as
   read: it holds recent thread messages, run streams and the training queue, and no credential.
   Where MySQL was reachable from beyond the host and ran with the password `default` (or any guessed
   one), change `MYSQL_ROOT_PASSWORD` and `MYSQL_PASSWORD` in MySQL (`ALTER USER`) and in `.env`,
   `DATABASE_URL` and `SPECIAL_DB_URL`, and treat the database as read: it holds every tenant's
   data. A development stack whose Samba share ran with the password `default` and was reachable
   from others: change `SMBCLIENT_PASSWORD` and treat the shared files as read and possibly altered.

### Compute interfaces (T206, INV-ARC-05)

1. **The change.**
   - Publish Ray, Ray Serve, vLLM, Ollama, the Jaeger UI and the OTLP collector on the loopback
     interface or not at all: `127.0.0.1:8002:8000`, `127.0.0.1:8265:8265`,
     `127.0.0.1:10001:10001`, `127.0.0.1:11434:11434`, `127.0.0.1:8001:8000`. A driver on another
     host of a private network reaches the Ray client port through the address that the operator
     names: `${RAY_BIND_ADDRESS:-127.0.0.1}:10001:10001`. Ray asks for no credential, so name no
     address that others can reach.
   - Remove the `/serve/`, `/ray/` and `/jaeger/` locations from `nginx.conf` (the commented ones
     too), then recreate the proxy: `docker compose up -d --force-recreate nginx`. From another
     host, reach the dashboard with `ssh -L 8265:127.0.0.1:8265 <host>` (Jaeger: 16686).
   - A node joins the cluster over a private overlay (`TAILSCALE_AUTH_KEY`), as before; one that
     `pdavid worker --join` started publishes Ray Serve on its own loopback unless `--bind-address`
     names a private address. Join nodes again with the new release.
   - An Ollama container that `platform-api docker-manager` started before keeps its old
     publication: remove it (`docker rm -f ollama`) and start it again.
   - Ask for a fine-tuned model by its own id (`ftm_...`) or its deployment's: the base model's
     name now gets the base model. A direct caller that sends no model name gets the base model.
2. **Read-only checks, where the stack serves.**
   - `ss -ltn | grep -E ':(8001|8002|8265|10001|11434|16686|4317|4318) '`: only `127.0.0.1`
     addresses (and the named private one for 10001).
   - `curl -s -o /dev/null -w '%{http_code}' http://<host>/ray/` from another host prints `404`, and
     so do `/serve/` and `/jaeger/`.
3. **Rollback.** Restore the saved compose file and `nginx.conf` and recreate the changed services.
4. **Credentials to rotate.** The shipped `/ray/`, `/serve/` and `/jaeger/` rules passed every path
   on as `/`, so through port 80 a caller saw only those front pages, not Ray's job interface; a
   proxy configuration that you changed may pass more. Where Ray's dashboard or client port was
   reachable from others, assume code ran in the inference worker: rotate what that container held
   (`DATABASE_URL`'s password, `HF_TOKEN`, the Tailscale auth key and node key), check the database
   for changes you did not make, and replace the containers. Where the Ray head ran in the training
   worker (`docker-compose.training.yml`), it held the whole `.env` and the Docker socket: treat the
   host as compromised and rotate everything in `.env`. Where Ray Serve or Ollama was reachable,
   their models, a tenant's fine-tune included, answered anyone.

### Inference image (T207, INV-ARC-06)

1. **The change.** Move the inference worker (and every node that joined with `pdavid worker
   --join`) to the image of Core 1.93 or later (`projectdavid-platform` 1.60.0 or later) and replace
   the containers. That image runs no SSH server; a node joins over a private overlay, and an operator
   reaches a container with `docker exec`.
2. **Read-only checks.** `docker exec inference_worker sh -c 'command -v sshd; cat
   /root/.ssh/authorized_keys'` prints nothing.
3. **Rollback.** The earlier image restores the earlier login: do not.
4. **Credentials to rotate.** Every inference image before Core 1.93 accepted a root login with one
   fixed key of the repository's. Where port 22 of such a container was reachable by anyone who may hold
   that key (another container of the stack's network, a tailnet the container joined, or a
   published port), rotate what it held (`DATABASE_URL`'s password, `HF_TOKEN`, the Tailscale auth
   key and node key) and look for logins in the container's logs before removing it.

### Container privileges and settings (T208, INV-ARC-07)

1. **The change.** In each compose file: delete the `/var/run/docker.sock` volume of
   `training-worker`; delete `cap_add` (`NET_ADMIN`, `SYS_MODULE`) and `devices`
   (`/dev/net/tun`) of `inference-worker`, whose Tailscale runs in userspace, and its
   `REDIS_URL`; replace `env_file: .env` of `training-api` and `training-worker` with the settings
   the shipped file names (database, Redis, storage, Hugging Face and job settings). Run the
   training services of `docker-compose.training.yml` on the same images as the base file, which
   run no Ray and no Docker client.
2. **Read-only checks.** `docker inspect training_worker --format '{{json .Mounts}}'` names no
   socket; `docker inspect inference_worker --format '{{.HostConfig.CapAdd}} {{.HostConfig.Devices}}'`
   is empty; `docker exec training_api env` shows no `SECRET_KEY`, `SANDBOX_AUTH_SECRET` or
   `ADMIN_API_KEY`.
3. **Rollback.** Restore the entries; nothing on disk changes.
4. **Credentials to rotate.** None for the privileges themselves. Every training container held the
   whole `.env` and a root-equivalent socket: where one of them ran code that the operator does not
   trust (a training job of another party), rotate the `.env`'s secrets.

A variable of the operator's own that a training or inference service needs (a proxy, static
object storage keys) goes into an override file of the runtime; the shipped files no longer pass
the whole `.env`.

### Requests a minute (T261, INV-ARC-18)

1. **The change.** Keep a copy of the deployment's `nginx.conf` and put the shipped one in its place
   (`packages/platform/docker/nginx/nginx.conf`). Where the file has lines of the operator's own, take over instead: the
   maps, the `geo` block and the three `limit_req_zone` lines, `limit_req_status` and `limit_req_log_level`, in
   `location /` the three `limit_req` lines and `error_page`, and the location `@too_many`. A proxy in front, as one that
   ends TLS, has to add the visitor's address to `X-Forwarded-For`. Try the file before the proxy uses it:
   `docker run --rm -v "$PWD/nginx.conf:/etc/nginx/nginx.conf:ro" <the stack's nginx image> nginx -t`. Then
   `docker compose up -d --no-deps --force-recreate nginx`, which takes a second or two in which nothing answers: a
   file that was replaced is another one than the running container has mounted, so a reload is not enough.
2. **Read-only checks, where the stack serves.**
   - `docker exec <nginx container> nginx -T 2>/dev/null | grep -c 'zone=visitor'` prints 2.
   - 100 requests at once without a key to `/v1/health` from one machine: 60 or a few more answer 200, the last ten of
     them within two seconds, and the others 429 with `Retry-After: 2`. Another machine gets its answers meanwhile.
3. **Rollback.** Put the copy back and recreate `nginx`. A refusal is a 503 again, and callers behind one address share
   one allowance.
4. **Credentials to rotate.** None.

### Logs and memory of the containers (T264, INV-ARC-20)

1. **The change.** Give each service the `logging` and the `mem_limit` that it has in the shipped
   `packages/platform/docker-compose.yml`, and put the shipped `docker/otel/otel-config.yaml` in the place of the
   deployment's, or take the exporter `debug` out of its own. First look at what each service uses:
   `docker stats --no-stream` now, and `docker exec <container> cat /sys/fs/cgroup/memory.peak` for the most since its start. A
   ceiling below that ends the service, so set its `<SERVICE>_MEMORY_LIMIT` in `.env` above it, or to `0` for none.
   Docker takes both only when it creates a container: `docker compose up -d` recreates each service whose lines changed. Do
   that for `db`, `qdrant` and `redis` in a quiet moment; nothing answers until they are back.
2. **Read-only checks.** `docker inspect --format '{{.Name}} {{.HostConfig.LogConfig.Config}} {{.HostConfig.Memory}}' $(docker ps -q)`
   names `max-size` in every line, and a ceiling other than 0 for each service that the shipped file gives one.
   `docker logs --since 1m <collector>` holds no trace.
3. **Rollback.** Take the lines out and recreate the services.
4. **Credentials to rotate.** None. The log of a container goes with the container, and with it what traces had written there.

What an installation of `pdavid` gets by itself is in `packages/platform/docs/UPDATING.md`. Where a host deploys Core with
`tools/deploy/core-production.py`, its operator can let each release bring these lines for the services that they name
([RELEASING.md](../../RELEASING.md), "What a host allows").

A platform runtime that `pdavid` manages (`--managed-runtime`) copies the shipped files at every
start and gets all of it. Any other `pdavid` runtime keeps its own files and gets, in its generated
overlay, the new `.env` values, the Redis password, the loopback ports (where its Docker Compose is
2.24.4 or newer; where it is older, `pdavid` names the ports to change) and, once its images are
this release's own, the Qdrant key. It changes only values that are still exactly what an earlier
release shipped; a value of the operator's own stays and is named in a warning. For compute, such a
runtime gets the loopback ports and, where its `nginx.conf` is a shipped one, a generated
`.projectdavid-reconciled.nginx.conf` mounted in its place; an `nginx.conf` of the operator's own
that serves those routes is named in a warning. It removes nothing from the operator's files: the
socket, the capabilities, the device and the whole `.env` of T208 stay until the operator deletes
them.

The development stack (the `docker-compose.yml` that `platform-api docker-manager` generated) is
never rewritten: move it away to have it generated anew, or make the change above in it.

### Inference image inputs (T209, INV-ARC-08)

The inference image is built from stated inputs: the base `vllm/vllm-openai:kimi-k3` and the
official `tailscale/tailscale` image (whose static binaries replace the install script, at
v1.106.6) by digest, and the Python packages at exact versions, the shared ones at the API image's
(`projectdavid-orm` 1.29.0 today, not the newest on the index). Nothing changes in a configuration;
`docker exec inference_worker tailscale version` shows 1.106.6 once the new image runs, and the
previous image is the rollback.

### The ledger's anchors and the traces (T234, T238; INV-LED-05, INV-ARC-15)

1. **The change.** Give the `api` service the volume `ledger_anchors:/app/ledger_anchors`, and name
   `ledger_anchors` under the file's `volumes`. No setting is needed: an API of a release after Core 1.97.1 keeps
   the anchors there where it is mounted, and an earlier one goes on writing them into its log. Where the stack
   runs Jaeger, give it `SPAN_STORAGE_TYPE=badger` and `BADGER_SPAN_STORE_TTL=72h`. Recreate the two.
2. **Read-only checks.** `docker exec <api> ls /app/ledger_anchors` names this month's file within five minutes of
   an agent's Run, and `docker logs <api> 2>&1 | grep 'Older than 365 days'` shows the hourly pass.
   `docker exec <api> python -m src.api.entities_api.daemons.verify_execution_ledger --anchors /app/ledger_anchors`
   ends with status 0. To see what the pass would delete, run it with `DRY_RUN=true` and `--once`.
3. **Rollback.** Remove the volume's line and Jaeger's settings and recreate the services; the volume keeps what it holds. What the pass has
   deleted does not come back, so place holds (`evidence_holds`) before the first release that runs it.
4. **Logs.** A host that the release workflow deploys to gets its limits from the deployment's own program once a
   new copy of `tools/deploy/core-production.py` is installed there: `journalctl --disk-usage` and
   `ls -l /etc/logrotate.d/projectdavid-containers /etc/cron.daily/projectdavid-logs` show them. Log files that
   are older by then go with their next rotations. A line of the deployment that begins with `The limits of the
   logs are not all in place` names what a person has to look at. Any other host needs limits of its own.
5. **Credentials to rotate.** None.

## Project Structure

### Documentation (this feature)

```text
specs/001-platform-baseline/
├── spec.md                      # what the platform promises (user stories, FR, SC), index of the context specs
├── plan.md                      # this file
├── research.md                  # method, decisions, coverage limits
├── data-model.md                # DDD model: contexts, aggregates, process invariants
├── quickstart.md                # run the suite, the kill list, the renderer
├── gap-report.md                # the gap summary report
├── contracts/
│   ├── invariants.md            # generated from tests/invariants/invariants.yaml and gaps.yaml
│   ├── closed-gaps.md           # generated from gaps.yaml; a file of its own for the size of the one above
│   └── mutation-kill-list.md    # generated from tests/invariants/mutation/kill_list*.yaml; the coding agent's
│                                # mutants stand in 016's contracts/mutation-kill-list*.md alone (since T156, for the size)
├── checklists/
│   └── requirements.md          # spec quality checklist
└── tasks.md                     # done baseline tasks + Convergence remediation tasks

specs/002-identity-access/ ... specs/017-outbound-gateway/   # one spec per bounded context
specs/019-workload-identity/, specs/020-agent-memory/        # the two contexts that came later
├── spec.md, plan.md, data-model.md, tasks.md
├── checklists/requirements.md
└── contracts/invariants.md      # generated: the context's invariants, gaps and mutants

specs/018-durable-object-storage/ # storage backends: built; the invariants of files stand in 008
```

### Source Code (repository root)

```text
.specify/                        # SpecKit 1.5.0 scaffold; memory/constitution.md
.claude/skills/speckit-*/        # SpecKit agent skills (Claude integration)
tests/invariants/                # the domain invariant suite (new; imports production code read-only)
├── pytest.ini                   # local configuration, never the packages' own
├── conftest.py                  # SQLite harness, factories, code-root switch, the database of the tests on MySQL
├── mysql_server.py              # two parties that meet on a MySQL server, at every point of each one's work
├── run_writers.py               # one Run and everyone who writes to its record, for the two modules that prove PI-22
├── invariant_support.py         # gap() strict-xfail helper, outcome/http_status helpers
├── invariants.yaml              # the catalogue (single source of truth)
├── gaps.yaml                    # its gaps, in a file of their own for its size
├── catalogue.py                 # reads the catalogue, the kill list and the markers
├── render_contracts.py          # writes contracts/*.md here and each context's contracts/invariants.md
├── error_text_scan.py           # the scan behind INV-ARC-03: handlers that catch everything and send the exception's text
├── test_<context>.py            # 88 modules proving the invariants (test_capacity.py INV-ARC-19 and INV-COD-62, test_container_limits.py INV-ARC-20, test_deployment.py and test_mysql_deployment.py INV-ARC-21, test_request_allowance.py INV-ARC-18, test_evidence_retention.py INV-LED-09 and INV-RUN-24, test_deletion_journal.py INV-ARC-14, test_log_retention.py INV-ARC-15, test_aws_account.py INV-TOL-18 and 19, test_storable_values.py and test_mysql_storable_values.py INV-ARC-13, test_managed_hold.py INV-INF-26, test_workload_identity.py INV-WLD-01 to 07, test_coding_model_calls.py proves INV-COD-35 to 38, test_coding_context_room.py, with test_coding_condensation.py, INV-COD-12 and 13, test_coding_reply_ends.py INV-COD-39, INV-RUN-10 and INV-RUN-11, test_coding_cli.py INV-SDK-01, test_prompt_cache.py INV-RUN-08, INV-CNV-10 and INV-INF-18, test_run_record_locks.py proves PI-22 from the statements that Core sends to a database, test_mysql_meetings.py proves it and the other lock orders on a MySQL server, test_error_text.py proves INV-ARC-03 by behaviour, test_run_completion.py PI-13 and INV-RUN-09, test_sandbox.py INV-SBX-01 to 09 and PI-14, test_agent_harness.py INV-HRN-01 to 10 and PI-15, test_execution_authority.py INV-AUT-01 to 10, test_execution_authority_boundaries.py INV-AUT-11 to 22, test_openai_compat.py INV-IAM-10, INV-INF-08 to 14, INV-TRN-03 and, with test_inference_accounting.py, PI-18, test_coding_agent.py INV-COD-01 to 11, INV-COD-18, INV-COD-40 and PI-16, test_coding_check.py INV-COD-41 to 43, test_coding_together.py INV-COD-44, test_coding_terminal.py INV-COD-45 to 47, test_coding_guide.py INV-COD-48, test_coding_outside.py INV-COD-49 to 51, INV-TOL-06 and 07, test_outbound_gateway.py INV-GWY-01 to 06 and INV-ARC-04, test_coding_skills.py INV-COD-52, test_coding_tasks.py INV-COD-53, test_coding_progress.py INV-COD-54, test_coding_long_runs.py INV-COD-55, test_coding_revocations.py INV-COD-59, test_sandbox_billing.py INV-COD-56 to 58, test_memory.py INV-MEM-01 to 05, test_process_start.py INV-ARC-11 and 12, test_request_handling.py INV-ARC-09, test_security_headers.py INV-ARC-10, test_platform_exposure.py INV-ARC-05 and 07, test_platform_images.py INV-ARC-06 and 08, test_package_floors.py INV-SDK-02, test_image_packages.py INV-ARC-16, test_api_reference.py INV-ARC-17, test_inference_docs.py INV-INF-32, test_native_tool_calls.py INV-RUN-25, test_deepseek_provider.py INV-RUN-26, test_coding_egress.py INV-COD-60 among others, test_coding_repositories.py INV-COD-61, test_mcp_sign_in.py INV-TOL-21 to 23, test_knowledge_search_turns.py INV-KNW-23, and one or more modules for each of the other contexts, by its name)
├── test_registry.py             # traceability checks
├── test_harness.py              # the suite imports the configured code root; the error text scan finds what it should
├── test_kill_list.py            # the required kill list as part of the suite
└── mutation/
    ├── kill_list.yaml           # the required mutants: 4828 with the next forty-six files
    ├── kill_list_answers.yaml   # the one answer to a call of the client's own function, in Core and in the SDK (T229)
    ├── kill_list_api_reference.yaml # the reference of the API and its page (T256)
    ├── kill_list_deepseek.yaml  # DeepSeek's own API (T246)
    ├── kill_list_git_lists.yaml # the lists that a workspace's repository is chosen from (T247)
    ├── kill_list_identity.yaml  # identity, conversation and agent configuration (002 to 004), GAP-150 to GAP-159
    ├── kill_list_image_packages.yaml # this repository's packages in an image (T244)
    ├── kill_list_inference_docs.yaml # what the documents say of inference (T254)
    ├── kill_list_integration.yaml # rules added while the work of 2026-12-26 was put together
    ├── kill_list_knowledge_tools.yaml # knowledge, tools, authority and gateway (008, 009, 015, 017), read after them
    ├── kill_list_platform.yaml  # controls that live in what the repository ships, read after them
    ├── kill_list_runs.yaml      # run execution, ledger and accounting (005 to 007), read after them
    ├── kill_list_sandbox.yaml   # what a second reading of the sandbox service found (013), read after them
    ├── kill_list_sandbox_billing.yaml # the billed time of a coding session (016 phase 39), read after them
    ├── kill_list_memory.yaml    # memory across sessions (020), read after them
    ├── kill_list_upkeep.yaml    # what keeps the platform right between requests: withdrawn access, key rotation, how the API starts (T214 to T219), read after them
    ├── kill_list_training.yaml  # the training application's rules (010), read after them
    ├── kill_list_workload.yaml  # workload identity (019), read after it
    ├── kill_list_check.yaml     # the check of a coding Run's work, and what it is told while it works (016 phase 21), read after it
    ├── kill_list_coding.yaml    # the coding agent's (spec 016), read after it
    ├── kill_list_context.yaml   # what a coding Run's context keeps where room is scarce, and what making room may cost (016 phase 24), read after it
    ├── kill_list_downloads.yaml # what a coding session may send while it downloads (016 phase 17), read after it
    ├── kill_list_second_check.yaml # what an independent reading of the whole change before its merge found (016 phase 24)
    ├── kill_list_second_reading.yaml # what an independent reading of the released code found (from 016 phase 18)
    ├── kill_list_gateway.yaml   # the outbound gateway's (spec 017), read after them
    ├── kill_list_holds.yaml     # what a managed model call is held for before it is sent (007, T041), read after them
    ├── kill_list_limits.yaml    # what a deployment offers and bounds for coding (016 phase 5) and the shipped policy's ceilings, read after them
    ├── kill_list_long_runs.yaml # what keeps a long coding Run on track: the one reading of its change, its working size, summaries (016 phase 34), read after them
    ├── kill_list_mcp_sign_in.yaml # an owner's sign-in to an MCP server (T252)
    ├── kill_list_model_calls.yaml # the calls that a coding Run makes to its model, one after another (016 phases 10 and 11), read after them
    ├── kill_list_mysql.yaml     # the faults that only a MySQL server shows, run by `--mysql`
    ├── kill_list_native_calls.yaml # a tool call in the form of its model's family (T245)
    ├── kill_list_operations.yaml # how full the platform is, what a container may take, how a release reaches its host (T263 to T267)
    ├── kill_list_outside.yaml   # what a coding Run asks outside its session, the log of searches and servers, MCP sessions (016 phase 22), read after them
    ├── kill_list_progress.yaml  # a coding Run that goes in circles (016 phase 33), read after them
    ├── kill_list_prompt_cache.yaml # what a provider's prompt cache can serve, whom, and how it is counted (016 phase 13), read after them
    ├── kill_list_retention.yaml # how long evidence, deleted conversations, logs and anchors last, a restored backup, an account's access (T234 to T238), read after them
    ├── kill_list_reply_ends.yaml # how a model's reply ended, and what a coding Run does then (016 phase 15), read after them
    ├── kill_list_review.yaml    # the eight minor points of the independent review of the pull request (016 phase 6) and what a second reading of the merged code (016 phase 7) and a MySQL server (006 phase 4) showed, read after them
    ├── kill_list_sdk_assistants.yaml # the Assistants that the command-line client makes (T248)
    ├── kill_list_sdk_log.yaml   # the SDK's log, which is its caller's (T231), read after them
    ├── kill_list_search_turns.yaml # searches at the same moment (T250)
    ├── kill_list_service_keys.yaml # the end of the protected key that a Portal holds (T253)
    ├── kill_list_skills_tasks.yaml # a repository's skills and a Run's task list (016 phase 32), read after them
    ├── kill_list_terminal.yaml  # whose end an answer of the coding agent's terminal tells (016 phase 16), read after them
    ├── kill_list_together.yaml  # calls of one reply that run at the same time (016 phase 21), read after them
    ├── kill_list_tools.yaml     # long outputs, commands in the background, a call's note and what the repository tells agents (016 phase 20), read last
    └── run_kill_list.py         # applies one mutant to a temporary copy and runs its tests
apps/core/, packages/*           # production code: unchanged by the baseline; convergence edits apps/core, packages/services, packages/sdk and packages/platform
```

**Structure Decision**: the suite lives outside `packages/` and `apps/` so it neither edits the
mirrored legacy code nor joins any package's CI matrix (`tools/ci/changes.py` maps only package
paths and CI tooling). It runs in CI through its own jobs instead (task T042): the fast suite on every
change (`ci.yml`, job `invariants`, required by `ci-gate`, in three parts since 2026-12-23, T167) and the
kill list every night (`invariants-nightly.yml`, in eight parts, T150, T167, T220 and T259), each beside a job for what
needs a MySQL server (T043).

### Runtime topology and delivery

Reverse engineered from `dev` at e0e16e4 (2026-12-26), read again on 2026-12-30.

**The self-hosted stack** (`packages/platform/docker-compose.yml`, which `pdavid` configures and
runs; `packages/platform/projectdavid_platform/` holds the packaged copy): `db` (MySQL), `redis`,
`qdrant`, `samba`, `api`, `router`, `sandbox`, `ingestion-worker`, `browser`, `searxng` with its
relay, the three outbound planes (`agent-egress`, `coding-egress`, `coding-git`), `otel-collector`,
`jaeger` and `nginx`; the profiles `vllm` and `training` add `inference-worker` (Ray head and Ray
Serve), `training-api` and `training-worker`. It publishes `nginx` (80) and, with the profile `training`,
`training-api` (9001), which asks for a key, on every interface of the host, and `db` (3307, 3308),
`redis` (6379), `jaeger` (16686) and `inference-worker` (8002, 8265, 10001) on the loopback interface
alone; an operator may name another address for 10001 (FR-021, INV-ARC-05).

**The API's container** migrates the database, then `supervisord` starts the API, which sets up its
log once (INV-ARC-12), and beside it eleven programs that work from what the database records: the purges
of deleted files, deleted vector stores, threads that nobody owns, old Runs and evidence whose year is over
(INV-LED-09); the reconcilers of
vector storage billing, of billed sandbox time, of metered tool calls and of withdrawn access that a
proxy has not confirmed (INV-COD-59); the ledger's anchors; and the recovery of lost agent Runs. The
ingestion worker's container runs the indexing of documents and the vector queries.

**Delivery**: every change runs `ci.yml` (with `_core.yml` for Core's own suites and
`_invariants.yml`); `release.yml` versions and publishes each package and image from `main`, behind
the repository's switches; `promote.yml` opens the promotion from `dev` to `main`; `deploy-core.yml`
hands a release's API, router, sandbox and ingestion-worker images, pinned by digest, to a
production host (`tools/deploy/core-production.py`), which refuses a release that the disk has no
room for, asks the new image for its migration head in a container with no network and no setting
(INV-ARC-11) and stops where that head or a migration differs from what runs, since a migration needs
an approval of its own; reads the security headers in an answer of the API that it has started and takes
the release back where one is missing (INV-ARC-10); and which, once a release has passed its checks,
removes the images of earlier releases from those four repositories (kept: what runs, what ran before it
for a rollback, and whatever a container holds; never a volume, never by force) and limits how long the
logs of the host last (INV-ARC-15). Training and local inference are not part of that deployment.

## Complexity Tracking

| Decision | Why needed | Simpler alternative rejected because |
|---|---|---|
| Own mutation runner instead of mutmut or cosmic-ray | Each mutant must target a specific guard of a specific invariant, defeat layered guards together, run against a copy (the checkout is read-only by rule) and fail loudly when the code moves | Generic operators produce thousands of unrelated mutants, cannot express "remove both layers of this guard", and edit or instrument the source tree |
| SQLite for all but the row locks | Offline, per-test isolation in milliseconds; what only MySQL shows has tests of its own on a server since 2026-12-22 (T043) | MySQL for every test needs a server on every machine and builds a database some 2,300 times; SQLite alone let four faults through (GAP-73 to GAP-75 and GAP-78) |
| Strict xfail for gaps | Encodes the requirement now, flips automatically when fixed | Skipping hides the gap; a failing test blocks the suite and gets deleted |
