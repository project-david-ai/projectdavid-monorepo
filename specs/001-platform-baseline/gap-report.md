# Gap report: constitution and spec versus the existing code

**Baseline**: `dev` at 25af2f7 (2026-12-10) | **Convergence**: 2026-12-11 (GAP-01 and GAP-04
closed), 2026-12-12 (GAP-02, GAP-03, GAP-11 and GAP-12 closed, four conversation side findings fixed; GAP-06,
GAP-07, GAP-14 and GAP-16 closed, GAP-18 registered; GAP-09 closed; GAP-05 and GAP-13 closed;
GAP-08 closed; GAP-15 closed; GAP-17 closed; GAP-10 closed; GAP-18 closed), 2026-12-13 (GAP-19
registered and closed with PI-13), 2026-12-14 (the sandbox context: GAP-20 to GAP-25 registered and
closed, GAP-21 to GAP-24 after the maintainer decided that gVisor becomes the default; GAP-26
registered and closed with INV-AGT-05), 2026-12-15 (the agent harness context: GAP-27 to GAP-30
registered and closed), 2026-12-16 (the execution authority context: GAP-31 to GAP-36 registered
and closed; the same day GAP-37 to GAP-44, the findings that its investigation had left for the
maintainer, registered and closed in the same pull request), 2026-12-17 (the first phase of the
coding agent: GAP-45 registered and closed with INV-TRN-03), 2026-12-18 (the coding agent's local
source: GAP-46 and GAP-47 registered and closed with PI-17; the computer shell and the sandbox
container: GAP-48 and GAP-49 registered and closed with INV-SBX-10 and INV-SBX-11; constitution
v1.7.0, no gap registered; a managed call runs to its end when its reader leaves: INV-INF-14,
no gap registered; erasure waits for such a call, raised in the review of that pull request:
GAP-50 registered and closed with PI-18, constitution v1.8.0), 2026-12-19 (phase 2a of the coding
agent: the context `coding` with INV-COD-01 to 11, INV-COD-18 and PI-16, constitution v2.0.0, no gap
registered; the workspaces' volume in the shipped compose files, under INV-COD-04; OpenHands
run against phase 1: GAP-51 registered and closed with PI-17 and GAP-52 with INV-INF-11; phase 2b
of the coding agent: INV-COD-14 to 17, constitution v3.0.0, no gap registered; phase 2c of the
coding agent: INV-COD-19 to 24, constitution v4.0.0, no gap registered; phase 3 of the coding
agent: INV-COD-12, INV-COD-13 and PI-19, GAP-53 registered open by decision, GAP-54 registered and
closed with INV-INF-02 restated, no amendment; the phase 2a follow-ups of the coding agent: GAP-55
registered and closed with INV-COD-11 restated, INV-COD-04 and INV-SBX-07 restated; the egress
sockets that Core opens: INV-COD-14 restated, no gap registered; the operator's private origins of
the coding agent: INV-COD-14 and INV-COD-15 restated, constitution v5.0.0, no gap registered;
pull requests from a coding session's branch: INV-COD-25, no amendment, no gap registered; the
operator's git host of the coding agent: INV-COD-26, no amendment, no gap registered; OpenAI's
Responses API on the coding agent's route: INV-INF-15, no amendment, no gap registered),
2026-12-20 (Anthropic's Messages API on the coding agent's route: INV-INF-16, no amendment, no gap
registered; coding calls on every worker: GAP-56 registered and closed with INV-COD-05 restated,
no amendment; approve mode for coding Runs: INV-COD-27, no amendment, no gap registered;
steering of coding Runs: PI-20, no amendment, no gap registered; safe repeats of the coding
agent's outside calls: GAP-57 and GAP-58 registered and closed with INV-COD-21, INV-COD-24 and
INV-COD-25 restated, no amendment; coding Runs that keep running when their stream closes: PI-21,
INV-HRN-06 and INV-COD-18 restated, no amendment, no gap registered; explorer sub-runs of coding
Runs: INV-COD-28, INV-COD-01, INV-COD-05, INV-COD-10 and INV-AUT-03 restated, no amendment, no gap
registered; the owner's network credentials of the coding agent: INV-COD-29 and INV-COD-30,
INV-COD-01, INV-COD-14 and INV-COD-16 restated, constitution v6.0.0, no gap registered; the
egress proxy's cache of anonymous downloads of the coding agent: INV-COD-31, INV-COD-16,
INV-COD-17 and INV-COD-30 restated, no amendment, no gap registered; the outbound gateway: the
context `gateway` with INV-GWY-01 to 06 and INV-ARC-04, GAP-59 to GAP-64 registered and closed
with PI-06, INV-TOL-04, INV-TOL-05 and INV-AUT-18 restated, constitution v6.1.0), 2026-12-21 (what
a deployment offers and bounds for coding: INV-COD-32 to 34 and INV-INF-17, no amendment, no gap
registered; the eight minor points of an independent review of the pull request: INV-COD-23,
INV-COD-29, INV-INF-14, INV-GWY-01, INV-COD-03, INV-COD-05 and PI-20 restated, no amendment, no
gap registered; a second reading of the merged code: GAP-65 to GAP-72 registered and closed with
INV-HRN-01, INV-HRN-08, INV-COD-01, INV-COD-04 to INV-COD-07, INV-COD-12, INV-COD-16, INV-COD-21,
INV-COD-28, INV-COD-31, PI-21 and INV-INF-11 restated, no amendment), 2026-12-22 (the writers of one
Run on a MySQL server: PI-22, GAP-73 to GAP-75 registered and closed, no amendment; a cancel that
the engine meets at its own write: GAP-76 registered and closed with INV-RUN-04 restated, no
amendment; the check of an API key beside the event loop: INV-IAM-11, GAP-77 registered and closed,
no amendment; a MySQL server in CI: GAP-78 registered and closed, no amendment; pull requests in
private repositories: GAP-79 registered and closed with INV-COD-25 restated, no amendment),
2026-12-23 (the coding agent's first trials beside another harness: INV-COD-35 and INV-COD-36, GAP-80
to GAP-82 registered and closed with INV-COD-01 restated, no amendment; the records of those trials,
read again: INV-COD-37, INV-COD-38 and INV-IAM-12, GAP-83 to GAP-85 registered and closed with
INV-COD-36 restated, no amendment; the import of an archive after the Files service's new storage:
GAP-86 registered and closed with INV-COD-04 restated, no amendment; prompt caching: INV-RUN-08,
INV-CNV-10 and INV-INF-18, GAP-87 to GAP-90 registered and closed with INV-COD-35, INV-COD-37 and
INV-COD-38 restated, constitution v6.2.0; five tasks of a public benchmark on Ergo: INV-RUN-09, GAP-91
registered and closed with PI-13 restated, no amendment; what the terminal answered in those tasks:
INV-COD-40, GAP-94 and GAP-95 registered and closed, no amendment; what the egress proxy asks of a
request: GAP-107 registered and closed with INV-COD-16, INV-COD-30 and INV-COD-31 restated, no
amendment; every end that a model's reply can have, on every kind of worker: INV-COD-39 and INV-RUN-10,
GAP-92, GAP-93 and GAP-96 registered and closed with PI-13, INV-COD-11 to INV-COD-13, INV-COD-28,
INV-COD-36 to INV-COD-38 and INV-HRN-05 restated, no amendment; an independent reading of the released
code: INV-SDK-01, GAP-108 to GAP-116 registered and closed with INV-COD-12, INV-COD-13, INV-COD-28,
INV-INF-09, INV-INF-11 and INV-INF-12 restated, no amendment; one coding task on every kind of model on the
whole stack: GAP-117 registered and closed with INV-RUN-09 restated, no amendment; the four steps
of the coding agent's tools: INV-COD-45 to INV-COD-48, INV-COD-03, INV-COD-10, INV-COD-12, INV-COD-27 and
INV-COD-40 restated, GAP-102 registered and closed, no amendment; the end of a Run whose client went
away: GAP-121 registered and closed with INV-HRN-08 restated, no amendment; what a coding Run's word was
worth: INV-COD-41 to INV-COD-43, GAP-97 registered and closed with INV-COD-38 restated, constitution v6.3.0;
reads of one reply that run together: INV-COD-44, GAP-98 registered and closed, GAP-99 and GAP-100 registered
and closed with INV-COD-07 and INV-COD-41 restated, no amendment;
what a coding Run asks outside its session, what the log says of it, and sessions that end: INV-COD-49
to INV-COD-51, INV-TOL-06 and INV-TOL-07, GAP-118 to GAP-120 registered and closed with INV-COD-10 and
INV-COD-27 restated, no amendment; what Core's log holds of a Run: INV-RUN-11, GAP-122 registered and
closed, no amendment; a call that nobody can read: GAP-123 registered and closed with INV-COD-39 restated,
no amendment; what a sandbox is charged for: GAP-101 registered and closed with INV-SBX-06 restated, no
amendment; the name of a session's own machine: GAP-125 registered and closed with INV-COD-02 restated, no
amendment; what one reply may take of a coding Run's context: GAP-124 registered and closed with INV-COD-12,
INV-COD-13 and INV-COD-49 restated, no amendment; how often a sandbox's memory is looked at: GAP-131
registered and closed with INV-SBX-06 and INV-COD-03 restated, no amendment; what a stop of Core leaves: INV-RUN-12,
GAP-132 registered and closed, no amendment; when a coding Run pays for a summary: GAP-126 registered and
closed with INV-COD-12, INV-COD-13 and INV-COD-36 restated, no amendment; a second independent reading of the coding agent: GAP-127 registered and closed with INV-COD-27
restated, no amendment), 2026-12-23 (what a failure costs: GAP-133 and GAP-134 registered and closed with
INV-INF-09, INV-INF-14, INV-INF-15, INV-INF-16 and INV-COD-36 restated, no amendment), 2026-12-24 (the same
reading: GAP-128 registered and closed with INV-COD-27 restated, no amendment; what a download of the changes holds:
GAP-135 registered and closed with INV-COD-03 restated, no amendment; what a passed check says, and a check that the
platform could not make: INV-COD-41 restated, amendment 7.0.0; what the default list of hosts holds and what may
stand beside the coding tool: GAP-136 and GAP-137 registered and closed with INV-COD-15 and INV-COD-01 restated;
what a yes is for within a session: GAP-140 registered and closed with INV-COD-27 restated, INV-COD-46 restated, no
amendment), 2026-12-25 (what a run of real tasks found in the check of a coding Run's work: GAP-141
and GAP-142 registered and closed with INV-COD-42 and INV-COD-41 restated, no amendment; a coding Run over long
work: INV-COD-55 new, INV-COD-12, INV-COD-13 and INV-COD-41 restated, amendment 7.1.0; a check that informs and
decides nothing: INV-COD-41, INV-COD-42, INV-COD-43 and INV-COD-55 restated, amendment 8.0.0), 2026-12-26 (the
platform runs no test before a coding Run ends: INV-COD-27, INV-COD-41, INV-COD-42, INV-COD-43, INV-COD-46 and
INV-COD-55 restated, GAP-97 open again as accepted, amendment 8.0.0 amended before its release), 2026-12-26 and
2026-12-27 (every spec rebuilt from the code on `dev`: GAP-150 to GAP-237 registered and all but GAP-223 closed, with
the context `workload`, INV-ARC-05 to INV-ARC-08 and new rules in every other context, amendment 8.1.0; a run of the whole
stack: GAP-238 to GAP-240 registered and closed), 2026-12-28 (a new local install with billing: GAP-241 and GAP-242
registered and closed, no amendment), 2026-12-29 (an end-to-end run of local DEV and a real model's replies: GAP-243 to
GAP-245 registered and closed, no amendment; billed
sandbox time: INV-COD-56, INV-COD-57 and INV-COD-58 new, amendment 8.2.0; memory across sessions: the context `memory`
with INV-MEM-01 to INV-MEM-05, no amendment, no gap registered; current libraries and browser security headers:
INV-ARC-09 and INV-ARC-10, no gap registered), 2026-12-30 (the specs held against the code once more: INV-COD-59,
INV-INF-31, INV-ARC-11, INV-ARC-12 and INV-ARC-13 new, INV-COD-23, INV-COD-29, INV-SBX-07, INV-RUN-11, INV-ARC-09 and
INV-AUT-03 restated, GAP-246 to GAP-254 registered and closed; the sandbox service capped and HTTPS asked for by
default: INV-SBX-20 and INV-ARC-10 restated, GAP-255 registered and closed; amendment 8.3.0; an owner's own AWS
account behind AWS's MCP server: INV-TOL-18 and INV-TOL-19 new, INV-TOL-16 and INV-WLD-02 restated, no gap
registered; what the protocol asks of a call: INV-TOL-20 new, GAP-256 registered and closed; amendment 8.4.0; one
answer to a call of the client's own function: INV-RUN-23 and INV-SDK-04 new, GAP-257 registered and closed; whose
the SDK's log is: INV-SDK-05 new, INV-ARC-12 restated, GAP-258 registered and closed; two older ways of the SDK to
answer a call: GAP-259 registered and closed; what Kimi's host is asked to keep: INV-RUN-08 restated, GAP-175 registered
and closed after a measurement; amendment 8.5.0), 2026-12-31 (those parts read with a fresh context: what a failing MCP
server costs: GAP-270 and GAP-271 registered and closed with INV-TOL-07 restated; INV-TOL-18, INV-TOL-19, INV-TOL-20,
INV-RUN-23, INV-SDK-04 and INV-SDK-05 restated, no amendment; and how long information is kept, what a deletion reaches
and how an account is stopped: INV-RUN-24, INV-LED-09, INV-IAM-18, INV-ARC-14 and INV-ARC-15 new, INV-RUN-19, INV-LED-05
and INV-LED-06 restated, GAP-260 to GAP-264 registered and closed; and what comes with an installation of the SDK:
INV-SDK-06 new, GAP-265 registered and closed; amendment 8.6.0; and open work finished in one change: INV-COD-60 and
INV-ARC-16 new, INV-COD-16 restated, GAP-266 and GAP-267 registered and closed; amendment 8.7.0; a call in the form of its
model's family: INV-RUN-25 new, INV-RUN-22 and INV-COD-39 restated, GAP-268 registered and closed; DeepSeek's own API:
INV-RUN-26 new, PI-13, INV-RUN-17 and INV-INF-22 restated, GAP-269 registered and closed; lists of repositories and
branches: INV-COD-61 new, INV-COD-23 restated, no gap registered; whose an Assistant is: INV-SDK-07 new, GAP-272
registered and closed; an Assistant for the Playground's coding tasks: INV-AGT-02 restated, no gap registered; searches
at the same moment: INV-KNW-23 new, GAP-273 registered and closed; what the documents say of inference: INV-INF-32 new,
INV-RUN-17 and INV-COD-11 restated, GAP-274 registered and closed; what the reference of the API says: INV-ARC-17 new, no
gap registered; how a cancelled reply ends: INV-RUN-21 restated, GAP-275 registered and closed), 2027-01-02 (whose an
allowance of requests is, and what a process remembers of a key: INV-ARC-18 new, INV-IAM-12 restated, GAP-276 registered
and closed; how full the platform is, what a container may take and how a release reaches its host: INV-ARC-19 to
INV-ARC-21 and INV-COD-62 new, INV-SBX-09 restated, GAP-277 and GAP-278 registered and closed; amendment 8.8.0) |
**Constitution**: v8.8.0 |
**Catalogue**: `tests/invariants/invariants.yaml` with `gaps.yaml` (353 invariants, 250 gaps: 3 open, 247 closed)

## Summary

The platform's deepest guarantees hold. Erasure quarantine, the execution ledger, usage
accounting, provider secrets, MCP outbound safety, run lifecycle rules and training ownership are
enforced in code, and each of its 4828 required mutants is killed by the suite. The
gaps sit at the edges, where a route or a sibling component skips the rule its neighbours follow
(and, for the code interpreter, where the platform's default configuration does):

- **7 critical, all closed** (two on 2026-12-11, one on 2026-12-14, one on 2026-12-16, one on
  2026-12-18, two on 2026-12-26: the shipped stacks published their data stores and Ray to the
  network (GAP-214), and a tenant could register and delete another's file as a dataset
  (GAP-210)): any tenant could read any thread by id (GAP-01), a model could make the web reader
  fetch internal and cloud metadata addresses (GAP-04), the configuration that the platform
  generated ran the code a model wrote with no isolation (GAP-21, sandbox context), the endpoint
  that two inference workers send a prompt to could be chosen by a field of the Run, outside the
  outbound policy (GAP-33, execution authority context), and the computer shell ran the commands a
  model chose outside the sandbox, with the sandbox service's whole environment (GAP-48, sandbox
  context).
- **60 high, all closed**. 29 of them were found
  by the brownfield reading of `dev` on 2026-12-26 and 27 (the tables below); the others were
  (four on 2026-12-12, two on 2026-12-14, two on 2026-12-15, two on
  2026-12-16, one on 2026-12-18, two on 2026-12-19, one on 2026-12-20, three on 2026-12-21, two on
  2026-12-22, nine on 2026-12-23): thread
  enumeration of any user (GAP-02), forgeable message senders that also corrupt erasure (GAP-03),
  soft-deleted files that stayed readable (GAP-06), an SDK run monitor that never saw tool calls
  or completion (GAP-09), the two runtimes that an operator could select besides gVisor, which did
  not separate tenants (GAP-22) and showed the host to the code (GAP-23), for a Run that
  executes as an agent, no durable record of its steps (GAP-27) and nothing that owned the Run
  while it executed, so two workers could run it and a lost one was never noticed (GAP-28), and
  the identity that every worker acts under, which was read from a field of the Run that a client
  writes (GAP-32), a database connection URL with a literal password in the source of a public
  repository (GAP-37), a sandbox container that held the platform's whole configuration and
  shared the stack's network with every other service (GAP-49), an OpenAI-compatible route that
  refused every request of OpenHands, the client its spec names first, over a prompt cache hint
  (GAP-52), a usage ledger that refused every managed call of a Run in Agent Mode, a coding
  Run's among them, because only a supervisor had ever been bound to a Run's accounting (GAP-54),
  an admission that refused every command and edit of a coding Run on every worker, because
  each worker leaves a turn with calls waiting for their answers (GAP-56), an engine that read
  its Assistant's settings before it knew its Assistant, so that no Run which a client asked for
  at the route got its Agent Mode attempt or its coding tool (GAP-65), a coding Run's context
  that sent a call without its answer to the provider, which refused every later Run of the
  thread (GAP-66), a sandbox that took a workspace whose record it could not read back for
  one that does not exist, and emptied it (GAP-67), a worker whose writes took their rows against
  the order of the owner's cancel, so that on MySQL the cancel failed (GAP-73), writers that had
  waited for a Run and went on with what they had read before, so that two workers could execute one
  Run (GAP-74), a coding session's terminal whose answers could give the exit code of the command
  before, so that a test run that had failed was told as one that had passed (GAP-95), an egress
  proxy that asked less of a coding session's request than its rule says (GAP-107), four kinds of worker
  on which a coding Run's model never saw what its commands had answered (GAP-96), a command-line
  client whose settings were not held to its user's (GAP-108), a sandbox's memory limit that was held to a
  wrong count (GAP-101) and in coding sessions looked at too seldom (GAP-131), the results of one reply, which could be more than a coding Run's model can be
  sent at once and then ended the Run and every later one of its thread (GAP-124), a stop of Core, which left
  every reply that was being written in progress and its thread without a next Run (GAP-132), and the Llama models'
  worker, which lost the calls that came as data and completed the Run (GAP-117). One came on 2026-12-31: an MCP
  server that failed in the middle of a call, which cancelled the whole Run (GAP-270), and one on 2027-01-02: one
  allowance of requests for all callers behind a proxy (GAP-276).
- **141 medium** and **42 low**, all closed but three medium: GAP-223, on a versioned bucket a file
  deleted before an erasure keeps its old versions until the bucket removes them, GAP-53, open by decision since 2026-12-19
  (the legacy truncation of every Run that is not a coding Run leaves out the task first and may cut
  through a tool exchange), and GAP-97, open again and accepted on 2026-12-26 (a coding Run ends as
  completed on its model's word). The others were closed (GAP-268, GAP-269 and GAP-272 to GAP-275 on 2027-01-01, GAP-260 to GAP-267 and GAP-271 on 2026-12-31, GAP-175 and GAP-246 to GAP-259 on 2026-12-30, GAP-243 and GAP-244 on
  2026-12-29, GAP-241 and GAP-242 on 2026-12-28, those of GAP-150 to GAP-240 on 2026-12-26 and 27, GAP-126 on 2026-12-24, GAP-80 to GAP-94,
  GAP-98 to GAP-100, GAP-102, GAP-109 to GAP-116 and GAP-118 to GAP-123, GAP-125 and GAP-127 on
  2026-12-23, GAP-128 and GAP-140 on 2026-12-24, GAP-72 and GAP-75 to GAP-79 on 2026-12-22, GAP-68 to
  GAP-71 on 2026-12-21, GAP-57 to GAP-64 on 2026-12-20, GAP-51 and GAP-55 on 2026-12-19, GAP-46, GAP-47
  and GAP-50 on 2026-12-18, GAP-45 on 2026-12-17,
  GAP-31, GAP-34 to GAP-36 and
  GAP-38 to GAP-44 on 2026-12-16, GAP-29 and GAP-30 on 2026-12-15, GAP-20, GAP-24,
  GAP-25 and GAP-26 on 2026-12-14, GAP-19 on 2026-12-13, the others on 2026-12-12): an
  existence oracle (403 instead of 404), dropped updates, unbounded or forgeable download links,
  a replaceable license trust anchor, raw error text, duplicate module imports, an unanchored
  hash chain, a run that completed although its model had said nothing, a default token
  cap that a thinking model spent before its first word, prompts that hid a run's tool calls
  and results from the model, a history that Ollama refused after every tool call, an erasure
  that could delete the usage record of a call that had not ended, a coding Run's rule for a
  reply cut off by its budget that never fired on half the workers, a push whose answer was lost
  that was sent to the host again and recorded as rejected although it had landed, a pull
  request that a race or a lost answer left open answered as a failure, connections that a model
  or a tenant chooses that left Core's API container with Core's own policy as their only wall,
  a browser and a search engine that shared the platform's network with its stores and reached
  the internet directly, no bound or record per owner of what a tenant's tools fetched, two
  outbound planes that imported each other's modules, a search engine's secret key fixed in
  the shipped settings, a request or a push of one guest that could hold up every session of a
  shared proxy, a cache that could keep an answer to a credential, and a body with an unexpected
  JSON value that answered a plain 500. The dropped
  thread metadata updates (GAP-11), the owner missing from the detailed thread read (GAP-12,
  the low one), the unbounded and forgeable download links (GAP-07, GAP-14), the raw error text
  of the services file service (GAP-16), the profile updates that were acknowledged and dropped
  (GAP-05), the terminal timestamps that a field patch could write (GAP-13), the replaceable
  license trust anchor and grace marker (GAP-08), the second import spelling of Core (GAP-15),
  the unanchored hash chain (GAP-17), the existence oracle (GAP-10) and the same raw error text
  in Core's own routers, tools, workers and run engine (GAP-18, found while closing GAP-16 and
  while converging the run context) were closed on 2026-12-12. The run that completed with an
  empty `<think></think>` as the agent's message when its model had streamed only reasoning
  (GAP-19, found while reading such a run) was closed on 2026-12-13 together with the rule that
  it broke, PI-13. A Firejail command line that Firejail rejects, so that the legacy path could not
  start any code (GAP-20), a workspace that code made impossible to remove (GAP-25) and the
  legacy runtimes that started with no limits (GAP-24) were closed on 2026-12-14 with the new
  context. The Playground assistant that was created with a 2048-token cap (GAP-26),
  which a model that thinks spends on its reasoning before it says a word, was closed on
  2026-12-14 in a commit of its own; the Core log of three failed runs showed it, and PI-13 had
  already turned the empty turns it caused into failed runs. The Actions and the ledger attempt
  that a failed or cancelled Agent Mode Run left open (GAP-29) and the turn budget that every
  call of such a Run started again (GAP-30) were closed on 2026-12-15 with the agent harness
  context; the request asked for the investigation first, and found that the lifecycle, the loop,
  the delegation, the epochs and the hash chain already existed and that these four things did not.
  The execution authority context (2026-12-16) did the same for authorisation: authentication, the
  privilege levels, the owner scoping of every service, the platform gate, MCP registration and
  the sandbox's admission were sound, and six edges were not. The gate that refuses a tool the
  Assistant did not declare covered seven of the twelve names that the dispatcher routes (GAP-31,
  medium), a Run's metadata that a client writes held the engine's own bookkeeping (GAP-32, high)
  and the destination of two workers' requests (GAP-33, critical), an Assistant update read a
  vector store by id alone (GAP-34), one signer had a default secret (GAP-35) and file search
  described a failing store (GAP-36), the last three low. The same pull request then closed what
  that investigation had listed for the maintainer: a database connection URL with a literal
  password in two constants and a comment (GAP-37, high), a message that named an Assistant that
  nobody checked (GAP-38), a turn counter that a client could write (GAP-39), a web cache that two
  tenants shared (GAP-40), orchestration tool names that a tenant could declare for its own
  functions (GAP-41), a dispatcher that routed a tool to a handler that does not exist (GAP-42) and
  two methods that attached a vector store with no owner check (GAP-43), all low, and a training
  application that skipped the erasure fence and the kind of a key (GAP-44, medium). It also built,
  in the safest form that keeps existing behaviour, the three decisions that the investigation
  could not make alone: a read-only kind of key, the standalone sandbox token kept and bounded, and
  a share that carries the use of an Assistant and never the credential behind its tools. The
  first phase of the coding agent (2026-12-17) closed the gap that its design had found: the
  resolver that every inference path shares served a fine-tuned model to any owner who had its id,
  and a request that named the base model could reach the deployment that serves another owner's
  adapter (GAP-45, medium). Checking its local source (2026-12-18) found that the prompts Core
  writes as text itself, for the models that vLLM serves, showed a tool call as an empty turn and,
  in six of the eight family templates, dropped the result (GAP-46), and that two calls written back
  to back were lost (GAP-47), both medium, of the runs context. The maintainer then asked, the same
  day, for the two exposures that the sandbox context had left outside its seam to be closed in the
  same pull request: the computer shell, which ran a model's commands outside the sandbox with the
  service's whole environment (GAP-48, critical), and the sandbox container, which held the
  platform's whole configuration and shared the stack's network (GAP-49, high). What a deployment
  with a compose file of its own must do is in
  [../013-execution-sandbox/migration-plan.md](../013-execution-sandbox/migration-plan.md),
  section 9. The review of that pull request asked, the same day, whether account erasure saw a
  managed call that runs on after its request has ended: it did not, so erasure could delete the
  usage record of a call that had not ended, and the call's own end was refused while the erasure
  was pending (GAP-50, medium, identity context). Running OpenHands against the route on
  2026-12-19, with a stand-in for the managed endpoint and a model that Ollama serves, found that the
  route refused the `prompt_cache_key` that OpenHands sends with every request, so no task could
  start on any model (GAP-52, high, accounting context), and that Ollama's chat API refused every
  history that carried a tool call, because its arguments came as a string (GAP-51, medium, runs
  context). Phase 3 of the coding agent (2026-12-19), which condenses a coding Run's context
  instead of cutting it, found while it proved its summary call accounted that the usage ledger
  refused every managed call of an Agent Mode Run (GAP-54, high, accounting context, closed in the
  same change), and catalogued the faults of the legacy truncation, which every other Run keeps,
  as GAP-53 (medium, runs context), open until the maintainer decides whether ordinary Runs adopt
  the condensation (016 research M11). The follow-ups of phase 2a (2026-12-19) found, while they
  gave a coding Run's cut-off reply its fixed text on the streams that require native tool calls,
  that the engine learned a turn's finish reason only on the managed transport's own path, so on
  the workers that read the stream normaliser themselves (vLLM, Ollama, Together's default and
  four model families) a cut-off reply's calls ran and the model was never told to work in
  smaller steps (GAP-55, medium, coding context, closed in the same change). Designing approve
  mode for the coding agent (2026-12-20) found that Core's admission refused every coding call on
  every worker: each worker ends a turn with tool calls by leaving the Run waiting for their
  answers, the engine ran the calls without writing the Run's status again, and the admission says
  yes only to a Run in progress, so no coding Run could run a command or make an edit; the proofs'
  stand-in for the worker never wrote the Run's status (GAP-56, high, coding context, closed in the
  same change). Checking, at the maintainer's request the same day, that every coding call that
  reaches outside the sandbox is safe to repeat after a crash or a retry found that the git proxy
  sent a push again when the connection that carried it dropped before the host's answer, and
  that git's own HTTP client did the same when the proxy closed a push without an answer, so a
  push that had landed was reported and recorded as rejected (GAP-57, medium, coding context),
  and that the pull request route answered a request that another one beat to the opening with
  409, and one whose opening's answer was lost with 503, for a pull request that was open
  (GAP-58, low, coding context); both were closed in the same change. The maintainer's question
  of the same day, whether the platform's outbound paths should become one gateway, was answered
  with one shared core of rules and separate planes ([017](../017-outbound-gateway/spec.md)), and
  its design found six gaps: the connections that a model or a tenant chooses outside coding
  sessions (an MCP call, a web read and its page's requests, a favicon) left Core's API container,
  which holds Core's credentials, with Core's own policy as their only wall (GAP-59, medium,
  gateway context); the web reader's browser (GAP-60, medium, gateway and tooling contexts) and
  SearxNG (GAP-61, medium, gateway context) shared the platform's network with its stores and
  reached the internet directly, SearxNG with its state in the platform's Redis; nothing bounded
  per owner or per Run, or recorded, what a tenant's tools fetched (GAP-62, low, gateway
  context); the git proxy imported the coding egress proxy's modules for its wall and
  destinations (GAP-63, low, platform architecture); and SearxNG's secret key was fixed in the
  shipped settings while the generated key reached it under a name that it does not read
  (GAP-64, low, authority context). All six were closed in the same change: a new agent egress
  plane checks every such connection again behind network rules of its own, the browser and
  SearxNG each share an internal network with Core's API alone, and SearxNG's engines reach only
  their listed hosts through the plane. The maintainer asked on 2026-12-21, after the coding agent
  and the gateway had been merged, for the merged code to be evaluated once more. Started as a
  deployment starts it and asked at its routes, with a scripted model behind it, the application
  never opened an attempt for an Agent Mode Run and never offered a coding Run its tool: the
  engine read its Assistant's settings before it took its Assistant from the call, and the
  arbiter gives it none, which every proof had done in its place (GAP-65, high, agent harness and
  coding contexts). With that fixed, the same application showed that a call which nothing had
  answered made every later coding Run of its thread fail (GAP-66, high, coding context), and
  the second reading found that a workspace could be emptied or removed while it was in use
  (GAP-67, high), that one request of a guest could hold up a proxy that every session shares
  (GAP-68, medium), that the egress proxy's cache could keep an answer to a credential or an
  erased owner's download (GAP-69, low), that a JSON value of an unexpected kind answered a
  plain 500 on the compatible routes and the network credentials' (GAP-70, low, accounting and
  coding contexts), that a worker which had lost its Run could still write what it was working
  on into the Run's thread (GAP-71, medium, agent harness context), and that once an operator had
  switched the coding tool off nothing deleted the workspaces that were kept, not even an erasure
  that was reported as done (GAP-72, medium, coding context). All eight were closed in the same
  change. Because the first of them had kept every Run that a deployment executed out of the
  harness, the harness was then run on a MySQL server, which no proof had done: the suite's SQLite
  has no row locks. There the owner's cancel failed when it met a write of the Run's worker (GAP-73,
  high), writers that had waited for each other decided from what they had read before, so that two
  workers could execute one Run (GAP-74, high), and the first writes of different Runs refused each
  other (GAP-75, medium; ledger, harness and accounting contexts). They were closed in the same pull
  request, with a rule of their own (PI-22) whose proof reads the locks off the statements that Core
  sends. The same runs showed that a cancel which the engine met at its own write left the text of a
  failure in the cancelled Run (GAP-76, low, run execution context), on every database, and that was
  closed with them.
- **3 found after them, all closed** (2026-12-22): Core computed the hash of an API key on its event
  loop, so one check held up every other request and every stream of the process for a quarter of a
  second (GAP-77, medium, identity context). And when the meetings that had been run by hand became
  tests on a MySQL server in CI, with requests that write to no Run's record among them, seven more
  places showed in which two requests that met ended with an error for one of them, or in one place
  with a wrong record (GAP-78, medium; identity, conversation, ledger and accounting contexts). And
  the first pull request that Core was asked for in a private repository on GitHub itself was
  refused, because its token could not read the branches that it named (GAP-79, medium, coding
  context).
- **3 found in the coding agent's first trials beside another harness, all closed** (2026-12-23): what
  the model wrote beside a call was streamed to the client and never given back to the model (GAP-80,
  medium), one model answer that broke off ended a Run of many calls (GAP-81, medium), and the model
  was sent to `/workspace` in an environment whose workspace is elsewhere (GAP-82, low; coding
  context).
- **3 found when the records of those trials were read again, all closed** (2026-12-23): a coding Run
  lost a second of the platform's own at every call (GAP-83, medium; coding and identity contexts), its
  model was told neither how many steps it has nor how a task ends, and the number of turns that its
  owner had set bound nothing (GAP-84, medium), and the time of the call at the head of every context
  kept every prompt cache from serving it (GAP-85, medium; coding context).
- **1 found when the Files service's new storage was read against what the coding agent keeps there,
  closed** (2026-12-23): the import of an archive still asked the service for its connection to the
  Samba share, which the service no longer holds, so no task could start from an archive (GAP-86,
  medium, coding context).
- **4 found when prompt caching was asked for, all closed** (2026-12-23): a chat's calls, and those of a
  coding Run's second half, began or went on in ways that no prompt cache can serve (GAP-87, medium; run
  execution and coding contexts); in such a cache, which all owners of a deployment share, one owner's
  request could be served from another's, and say so in its usage (GAP-88, medium, accounting context); a
  chat that went on after an hour's pause was answered as if nothing had been said before (GAP-89,
  medium, conversation context); and the callers of the compatible routes were not told what the host had
  stored of their input, which costs more than the rest (GAP-90, low, accounting context).
- **1 found when five tasks of a public benchmark were run on Ergo, closed** (2026-12-23): Ergo's model was
  told to write its calls as text, where its worker reads none, and a turn of its reasoning alone completed
  a Run, so a Run could be completed with nothing done (GAP-91, medium, run execution context).
- **2 found when the calls of the terminal in those Runs were read one by one, both closed** (2026-12-23):
  a command that had been silent for 30 seconds held up the terminal of its session, also when it had
  long ended (GAP-94, medium), and after such a command an answer could give the exit code of the command
  before it, so that a test run that had failed was told as one that had passed (GAP-95, high; coding
  context).
- **1 found when the egress proxy's code was read against its rule again, closed** (2026-12-23): the rule
  that a coding session's requests are downloads was checked in part (GAP-107, high, coding context).
- **3 found when every kind of worker was driven through every end that a reply can have, all closed**
  (2026-12-23): a reply that was cut off or broke off could end a coding Run as completed (GAP-92, medium,
  coding context), on the workers that read their model's calls from its text a call to the model that
  failed could end any Run as completed (GAP-93, medium, run execution context), and on four kinds of worker
  a coding Run's model never saw what its commands had answered (GAP-96, high, coding context).
- **9 found when the released code was read by readers who had not written it, all closed** (2026-12-23): the
  settings of the command-line client were not held to its user's (GAP-108, high, client SDK context); a
  GPT-OSS reply that ended inside of its reasoning was charged and answered with an error (GAP-109); on Ergo
  no summary could be made of a long coding task (GAP-110), and one that could not be made was asked for, and
  paid, at every later step (GAP-111); credit stayed held for calls that the provider had turned away or never
  received (GAP-112); a Run that its owner cancelled while it explored went on until its explorers had ended
  (GAP-113); a completion of the compatible routes was paid for and then answered with a plain 500 (GAP-114);
  Chat Completions refused its own reply when a client sent it back with its reasoning (GAP-115); and what
  Core itself does not send a vision model ended as an internal error or a failure of its provider (GAP-116),
  the last eight all medium (accounting and coding contexts).
- **1 found when the whole stack ran one coding task on every kind of model, closed** (2026-12-23): on the
  Llama models that Together and Hyperbolic serve a call that came as data was lost, and the Run was completed
  after its first reply (GAP-117, high, run execution context).
- **1 found when the command-line client learned the words for commands in the background, closed**
  (2026-12-23): it asked for a yes to a call that restarts the shell without showing the command which that
  yes would run (GAP-102, medium, coding context).
- **1 found in Core's log after the whole stack had run, closed** (2026-12-23): when the client of a coding
  Run went away, the engine's last steps were cut short, so that the Run's lease was renewed until the
  process ended (GAP-121, medium, agent harness and coding contexts).
- **2 found when the longest of those Runs were read for where their time went and what their end rested on,
  both closed** (2026-12-23): a coding Run was completed on its model's word, and nobody looked whether its work
  passed a test (GAP-97, medium), and the calls of one reply ran one after another, also when they only read
  (GAP-98, low; coding context).
- **1 found by the first test that joins Core's engine with the sandbox's own route and service, closed**
  (2026-12-23): the model that looked at an empty file or folder was told that its session is not available
  (GAP-99, low, coding context).
- **1 found when the command-line client ran a task that ends as not verified on the complete stack, closed**
  (2026-12-23): the SDK's event for a failed Run said "None" where Core had said why (GAP-100, low, coding
  context).
- **1 found when the check of a coding Run's work ran the whole suite of a large project in a session, closed**
  (2026-12-23): the memory limit of a gVisor sandbox was held to a wrong count, so it did not hold for every
  program and stopped some that were within it (GAP-101, high, sandbox context).
- **3 found when web searches, pages and MCP servers joined what a coding Run shows and asks, all closed**
  (2026-12-23): such a call was neither shown nor asked about (GAP-119, medium, coding context); Core's
  log held what Runs searched for and opened, what research workers handed back, and the whole address of
  MCP servers (GAP-118, medium); and a Run's session with an MCP server outlived the Run, which showed
  when the connections were counted that a run of the whole stack had left (GAP-120, medium; tooling
  context).
- **1 found when Core's log was then read for every kind of model, closed** (2026-12-23): two workers wrote
  every conversation into it, and a call that could not be read, the computer's commands and what the
  interpreter's code printed as an error stood there too (GAP-122, medium, run execution context).
- **1 found when it was asked what becomes of a call that Core cannot read, closed** (2026-12-23): it was lost
  without a word, and could end a coding Run as completed (GAP-123, medium, coding context).
- **1 found when the same check ran the whole suite of another large project in a session, closed** (2026-12-23):
  `localhost` had no address in a coding session, so no program there reached by that name what it served itself
  (GAP-125, medium, coding context).
- **1 found by a second independent check of the coding agent's spec, closed** (2026-12-23): the newest results
  were sent whole however large they were, so one reply could end a Run and its thread (GAP-124, high, coding
  context).
- **1 found by the same check in the sandbox, closed** (2026-12-23): a coding session's memory was looked at every
  five seconds instead of every half second, and that of its imports, clones and exports not at all (GAP-131, high,
  sandbox context).
- **1 found when the same check asked what a stop of Core leaves, closed** (2026-12-23): every reply that was being
  written stayed `in_progress`, and its thread took no further Run (GAP-132, high, run execution context).
- **1 more found by that check, closed** (2026-12-24): a summary was paid for whenever a context was full, so beside
  a long task text at nearly every step (GAP-126, medium, coding context).
- **2 found by a second independent reading of the coding agent, closed** (2026-12-23 and 2026-12-24): an owner was
  asked for a yes to a long call and was not shown all of it (GAP-127, medium, coding context), and a yes that came
  late ran a command in another folder than its owner had seen (GAP-128, medium, coding context).
- **2 found by a second independent check of the whole change, both closed** (2026-12-23): credit stayed held
  for calls that their provider had failed before it began a reply (GAP-133, medium), and a whole reply was thrown
  away, and a coding Run paid for it again, when the billing service did not acknowledge its settlement (GAP-134,
  medium; accounting and coding contexts).
- **1 found in use, closed** (2026-12-24): a download of the changes carried every file that git ignores, such as
  installed packages (GAP-135, medium, coding context).
- **2 found by the second independent check of the whole change, both closed** (2026-12-24): the default list of hosts
  held two that do not only serve what was published to them (GAP-136, medium), and an Assistant could have the coding
  tool and deep research together (GAP-137, medium; coding context).
- **1 found by a third independent check of the change, closed** (2026-12-24): a command that was approved behind one
  that had ended the shell ran in the new shell, in another folder than it was written for (GAP-140, medium, coding
  context).
- **2 found by a run of real tasks with a real model, both closed** (2026-12-25): a check without pytest passed
  although none of the project's tests had run (GAP-141, medium), and a model wrote the platform's check again as
  a call of its own and ran all tests instead of ending (GAP-142, medium; coding context).
- **74 found when every spec was rebuilt from the code on `dev`, all closed but one** (2026-12-26 and 27): the
  code had moved for two weeks with few of its specs, and the reading went through every context. The tables below
  name them; GAP-223 (medium, identity context) is the one that stays open.
- **3 found when the whole stack was run, all closed** (2026-12-27; GAP-238 to GAP-240), **2 by a new local install
  with billing** (2026-12-28; GAP-241, GAP-242), **2 by an end-to-end run of local DEV** and **1 in a real model's
  replies** (2026-12-29; GAP-243 to GAP-245), all closed.
- **9 found when the specs were held against the code once more, all closed** (2026-12-30): access that was taken
  away stayed with a proxy that missed the message (GAP-246, medium) and the record of it stayed for ever
  (GAP-247, medium; coding context); the API's log knew no level (GAP-248, low), an image could not name its own
  migrations (GAP-249, medium) and Core's package asked for another web framework than its images have (GAP-250,
  low; platform); the sandbox's log named a file (GAP-251, low, run execution context); a shell that ended with
  its server left its files on the host (GAP-252, medium, sandbox context); a value that its column could not hold
  was answered as Core's own failure (GAP-253, medium, platform); and a null in the place of a Run's metadata
  cleared the engine's keys (GAP-254, medium, execution authority context).
- **1 found when a memory cap was tried on the sandbox's own image, closed** (2026-12-30): at the cap the kernel could
  end the service and with it the runs of every account, and after a few quick ends nothing started it again
  (GAP-255, medium, sandbox context).
- **1 found when GitHub's own MCP server was tried, closed** (2026-12-30): it refused every call of a tool that names a
  repository, because Core left out headers that MCP asks for since its version of 2026-07-28 (GAP-256, medium, tool
  integration context).
- **3 found while the small repairs that this comparison had left were made, all closed** (2026-12-30): Core took a
  second answer to one call of the client's own function, and the SDK sent one by itself where a reply was lost
  (GAP-257, medium, run execution and SDK contexts); the SDK wrote its log, conversations included, into the
  program that used it (GAP-258, medium, SDK context and platform); and two of the SDK's ways to answer a call never
  did (GAP-259, low, SDK context).
- **1 that the reading of 2026-12-26 had left for a measurement, closed** (2026-12-30): a Run's requests had Kimi's host
  keep the instructions alone, so each call paid in full for all that had been said and done before it (GAP-175, medium,
  run execution context).
- **2 found when the work of 2026-12-30, and then its repairs, were read with a fresh context before their release, both
  closed** (2026-12-31), both in the released Core too: a server that failed during a call of a Run cancelled the whole Run
  (GAP-270, high, tool integration context), and one that never answered the goodbye held up whoever left it (GAP-271,
  medium, tool integration context).

- **5 found when the code was read for how long it keeps information and what a deletion reaches, all closed**
  (2026-12-31): a deleted conversation left its content in the records of its Runs (GAP-260, medium, run execution
  context); no evidence ever went, and nobody could hold any (GAP-261, medium, execution ledger context); a restored
  backup brought back what had been deleted, and nothing said what that was
  (GAP-262, medium, platform); nothing stopped the access of one account but its erasure (GAP-263, medium, identity
  context); and logs and traces had no end (GAP-264, medium, platform).
- **1 found when an installation of the SDK was looked at package by package, closed** (2026-12-31): it brought the server's
  database packages with it (GAP-265, low, client SDK context).
- **4 found when open work was finished, all closed** (2026-12-31 and 2027-01-01): what a host of a coding session's list
  may learn was left to the list alone (GAP-266, medium, coding context), an image of Core could hold two versions of one
  package, and older ones of ours than its release (GAP-267, medium, platform), a tool call that a model wrote in the
  form of its own family was shown to its reader or lost (GAP-268, medium, run execution context), and the call of a
  cancelled Run went on until its model's server said its next word (GAP-269, low, run execution context).
- **1 found when a user asked why two of their agents had the same name, closed** (2027-01-01): a machine that remembered
  nothing made another Assistant of the command's (GAP-272, low, client SDK context).
- **1 found when two searches were made at the same moment, closed** (2027-01-01): one of them was refused, because the
  other was at the encoder (GAP-273, medium, knowledge context).
- **1 found when what the documents say of inference was held against the code, closed** (2027-01-01): a reply of some
  managed models that reached its limit was called an internal error, and the thread lost it (GAP-274, medium, run
  execution context).
- **1 found when another model read the day's work, closed** (2027-01-01): a reply that a cancel cut ended with an error
  on the workers that keep its words (GAP-275, medium, run execution context).
- **1 found when a few people of one application worked at the same moment, closed** (2027-01-02): the proxy counted them
  as one caller and refused them (GAP-276, high, platform).
- **2 found while the host that serves the platform was looked at, closed** (2027-01-02): a container's log and memory had no
  end but the host's (GAP-277, medium, platform), and an upgrade stopped the sandbox of an older installation (GAP-278,
  medium, sandbox context).

All 250 gaps are registered: 247 are closed, GAP-53 is open by decision and GAP-223 is open, both encoded as strict
expected failures, and GAP-97 is open and accepted, described in `gaps.yaml`. GAP-21 to GAP-24, all of the sandbox context,
were first left open on purpose (the story that asked for the work forbade replacing production
before acceptance, and each of them changes what operators run today); on 2026-12-14 the
maintainer decided that open gaps of that severity made no sense and asked for gVisor to become
the default, and they were closed in the same pull request. The change of behaviour is real, and
what a deployer must do about it is in
[../013-execution-sandbox/migration-plan.md](../013-execution-sandbox/migration-plan.md). A gap
that is registered and not yet fixed is encoded as a strict expected failure
(`xfail(strict=True)`), so a fix makes its test pass unexpectedly and the suite fails until the
catalogue is updated. The 247 closed ones keep their entries
(`status: closed`, resolution, regression tests), and required mutants that reopen them are
killed. The baseline changed nothing in `packages/` or `apps/`. Core, services and the SDK now
release from this monorepo, so the maintainer had the two critical fixes made in `apps/core`
here, then the four conversation fixes, the four files fixes (also in `packages/services`), the
run monitor fix (in `packages/sdk`), the profile update and run field patch, import root, ledger
anchor, non-disclosure and error text fixes (in `apps/core`, the last two also in
`packages/services`) and the license fixes (in `packages/platform`) of 2026-12-12;
[tasks.md](tasks.md) records each of them.

| Gap | Severity | Status | Principle | Invariant | Finding |
|---|---|---|---|---|---|
| GAP-01 | critical | closed 2026-12-11 | I | INV-CNV-02 | `GET /v1/threads/{id}` returned any tenant's thread with its participants |
| GAP-04 | critical | closed 2026-12-11 | VI | PI-06 | Model-directed web reads reached loopback, private and metadata addresses |
| GAP-21 | critical | closed 2026-12-14 | IX | INV-SBX-09 | The configuration the platform generated ran generated code with no isolation |
| GAP-33 | critical | closed 2026-12-16 | VI, XI | INV-AUT-05 | The metadata of a Run chose where the vLLM and Ollama workers sent the prompt, outside the outbound policy |
| GAP-48 | critical | closed 2026-12-18 | IX | INV-SBX-10 | The computer shell ran outside the sandbox with the service's environment |
| GAP-214 | critical | closed 2026-12-26 | I, V | INV-ARC-05 | The shipped stacks let anyone on the network use their data stores and run code on Ray |
| GAP-210 | critical | closed 2026-12-26 | I | INV-TRN-04 | A tenant could register another tenant's file as a dataset, train on it and delete it |
| GAP-215 | high | closed 2026-12-26 | V | INV-ARC-06 | Every inference image let one fixed key of the repository's log in as root |
| GAP-216 | high | closed 2026-12-26 | III | INV-DST-04 | A new installation was given an address of its API that no client could parse |
| GAP-218 | high | closed 2026-12-26 | VII, VIII | INV-SDK-02 | The SDK asked for a release of the shared package that lacked a name it imports |
| GAP-219 | high | closed 2026-12-26 | III | INV-TRN-06 | A training job or preparation whose process died stayed unfinished for ever |
| GAP-212 | high | closed 2026-12-26 | III | INV-TRN-02 | A cancelled training job could complete with a model, and a finished one stay cancelling |
| GAP-213 | high | closed 2026-12-26 | III | INV-TRN-07 | An account that had ever trained could not be erased, and training copies of its data stayed |
| GAP-211 | high | closed 2026-12-26 | I, XI | INV-TRN-05 | Anyone could take down or replace what was served through the legacy model routes |
| GAP-150 | high | closed 2026-12-26 | II | INV-IAM-13 | Another account's Run held an erasure open for good |
| GAP-151 | high | closed 2026-12-26 | I | INV-CNV-01, INV-AGT-01 | A thread or assistant without an owner belonged to everyone it was shared with |
| GAP-152 | high | closed 2026-12-26 | III | INV-AGT-06 | An explicit null in an update left an assistant unreadable |
| GAP-153 | high | closed 2026-12-26 | II | INV-CNV-10 | A deleted message stayed in the history that a model is sent |
| GAP-154 | high | closed 2026-12-26 | I | INV-IAM-14 | Naming a user in a thread told their email address and full name |
| GAP-155 | high | closed 2026-12-26 | I | INV-CNV-12 | A thread's history was read and deleted by scanning every account's messages |
| GAP-159 | high | closed 2026-12-26 | II | INV-IAM-16 | Erasure left what only the erased account wrote in what it had shared |
| GAP-156 | medium | closed 2026-12-26 | VII | INV-CNV-13, INV-AGT-07 | Assistant and message routes accepted fields that they dropped |
| GAP-157 | medium | closed 2026-12-26 | II | INV-IAM-04 | Assistant, thread, message and scratchpad writes took no erasure fence |
| GAP-158 | medium | closed 2026-12-26 | V | INV-IAM-15 | Provisioning with an administrator's email address returned an administrator's key |
| GAP-161 | high | closed 2026-12-26 | III, X | INV-RUN-13 | Two inference requests for one Run both executed it |
| GAP-160 | high | closed 2026-12-26 | III | INV-RUN-10 | A Run of DeepSeek Flash could never be served and blocked its thread |
| GAP-162 | high | closed 2026-12-26 | III | PI-19 | A call without a result stayed alone in every later context of its thread |
| GAP-170 | high | closed 2026-12-26 | V, XII | INV-INF-19 | Every provider key that callers sent stayed in a client for the life of the process |
| GAP-174 | medium | closed 2026-12-26 | V | INV-INF-07 | A 422 reply repeated the request, the provider secret in it |
| GAP-173 | medium | closed 2026-12-26 | X | INV-INF-09 | A call that the provider would not serve kept its owner's hold |
| GAP-164 | medium | closed 2026-12-26 | VII, X | INV-RUN-10 | A buffered reply lost why its Run failed |
| GAP-166 | medium | closed 2026-12-26 | III | PI-22 | The owner's metadata write of a Run could lose what the engine wrote |
| GAP-171 | medium | closed 2026-12-26 | VII, X | INV-INF-11 | Ergo and GPT-OSS were sent reasoning efforts that they do not take |
| GAP-167 | medium | closed 2026-12-26 | X, XII | INV-RUN-16 | The events stream of an ended Run never ended and read on the event loop |
| GAP-180 | high | closed 2026-12-26 | II | INV-KNW-06 | A failed source read or a dead process kept an erasure waiting for good |
| GAP-181 | high | closed 2026-12-26 | IV | INV-TOL-08, INV-TOL-09 | An interrupted `file_search` left its billing attempt open |
| GAP-190 | high | closed 2026-12-26 | IV | INV-TOL-08 | A cancelled or closed metered call asked for no release |
| GAP-191 | high | closed 2026-12-26 | IV | INV-TOL-09 | Nothing finished a metered call that did not finish itself |
| GAP-182 | high | closed 2026-12-26 | II | INV-KNW-07 | The purge dropped a file's row and kept its bytes |
| GAP-185 | high | closed 2026-12-26 | I | INV-KNW-03 | An administrator read, changed and deleted any owner's vector store |
| GAP-192 | high | closed 2026-12-26 | XII | INV-TOL-10 | A page that a Run opened could hold every tenant's requests, or take the process's memory |
| GAP-193 | high | closed 2026-12-26 | XII | INV-TOL-11 | A tenant's MCP server could send results and tool lists of any size into the process that serves every tenant |
| GAP-221 | low | closed 2026-12-26 | X | PI-21 | Nothing bounded how many coding Runs one owner kept running |
| GAP-222 | low | closed 2026-12-26 | III | INV-COD-04 | A thread deleted while its workspace was made left the workspace behind |
| GAP-165 | medium | closed 2026-12-27 | X | INV-RUN-15 | A research deadline that passed while the client was slow cancelled the Run |
| GAP-168 | medium | closed 2026-12-27 | X | INV-RUN-15 | A research report was not checked on seven workers: an uncited answer completed the Run |
| GAP-163 | medium | closed 2026-12-27 | X, XII | INV-RUN-14 | A run's settings were accepted and had no effect |
| GAP-169 | low | closed 2026-12-27 | VII | INV-RUN-17 | A failure's code was guessed from the words of an exception, and three of the four codes had no raiser |
| GAP-176 | low | closed 2026-12-27 | VII | INV-INF-16 | Kimi was sent high where a caller of Anthropic's dialect asked for xhigh or max |
| GAP-179 | low | closed 2026-12-27 | XII | INV-INF-24 | A vision request's images were decoded on the event loop, holding up every other request |
| GAP-178 | low | closed 2026-12-27 | X | INV-INF-20 | Managed calls were charged and recorded, but the usage routes answered 503 unless the operator set a second switch |
| GAP-02 | high | closed 2026-12-12 | I | INV-CNV-03 | `GET /v1/threads/user/{user_id}[/records]` lists any user's threads |
| GAP-03 | high | closed 2026-12-12 | I, II | INV-CNV-07 | A message's `sender_id` comes from the request body |
| GAP-06 | high | closed 2026-12-12 | I | INV-KNW-02 | Soft-deleted files stay readable by id, as base64 and through earlier links |
| GAP-09 | high | closed 2026-12-12 | VII | PI-11 | The SDK `HttpRunMonitor` never recognised `action_required` or a terminal status |
| GAP-22 | high | closed 2026-12-14 | IX | INV-SBX-04 | The runtimes an operator could select besides gVisor did not separate tenants |
| GAP-23 | high | closed 2026-12-14 | IX | INV-SBX-04 | The legacy runtimes showed the host to the code |
| GAP-27 | high | closed 2026-12-15 | IV, X | INV-HRN-03, INV-HRN-04 | An agent run left no durable, ordered, verifiable record of its steps |
| GAP-28 | high | closed 2026-12-15 | X | INV-HRN-08, INV-HRN-09 | Nothing owned a Run that was executing, so two workers could execute it and a lost one was never noticed |
| GAP-32 | high | closed 2026-12-16 | I, III, XI | INV-AUT-03, INV-AUT-04 | A client could write the engine's own bookkeeping into a Run's metadata, and every worker took the user it acts as from it |
| GAP-37 | high | closed 2026-12-16 | V, XI | INV-AUT-18 | The source of a public repository carried a database connection URL with a literal password |
| GAP-49 | high | closed 2026-12-18 | IX | INV-SBX-11, INV-SBX-09 | The sandbox container shared the stack's network and the whole configuration file |
| GAP-52 | high | closed 2026-12-19 | VII | INV-INF-11 | The route refused the prompt cache key that OpenHands sends with every request |
| GAP-54 | high | closed 2026-12-19 | I | INV-INF-02 | Every managed call of an Agent Mode Run was refused by the usage ledger |
| GAP-56 | high | closed 2026-12-20 | IX, X | INV-COD-05 | Every coding call of a Run on a real worker was refused by Core's admission |
| GAP-65 | high | closed 2026-12-21 | IX, X | INV-HRN-01, INV-COD-01 | No Run that was asked for at the completions route got its Agent Mode attempt or its coding tool |
| GAP-66 | high | closed 2026-12-21 | III | INV-COD-12 | A call that was never answered made every later coding Run of its thread fail |
| GAP-67 | high | closed 2026-12-21 | III, IX | INV-COD-04, INV-COD-05, INV-COD-06, INV-COD-07 | A workspace could be emptied or removed while it was in use |
| GAP-73 | high | closed 2026-12-22 | X | PI-22, INV-HRN-06 | On MySQL a cancel failed when it met a write of the Run's worker |
| GAP-74 | high | closed 2026-12-22 | III, X | PI-22, INV-HRN-03, INV-HRN-06, INV-HRN-08, PI-15 | On MySQL a writer that had waited for a Run decided from what it had read before |
| GAP-95 | high | closed 2026-12-23 | III, IV | INV-COD-40 | The terminal could answer with the exit code of the command before |
| GAP-96 | high | closed 2026-12-23 | III, X | INV-COD-12 | On four kinds of worker a coding Run's model never saw what its commands had answered |
| GAP-101 | high | closed 2026-12-23 | IX | INV-SBX-06 | The memory limit of a gVisor sandbox was held to a wrong count |
| GAP-107 | high | closed 2026-12-23 | V, IX | INV-COD-16 | The egress proxy asked less of a request than its rule says |
| GAP-108 | high | closed 2026-12-23 | V | INV-SDK-01 | The settings of the command-line client were not held to its user's |
| GAP-200 | high | closed 2026-12-26 | II | INV-SBX-12 | Any tenant's open socket made every account's erasure drain wait without bound |
| GAP-201 | high | closed 2026-12-26 | IX | INV-SBX-13 | The Code Interpreter rewrote the program before it ran it |
| GAP-202 | medium | closed 2026-12-26 | IX, XII | INV-SBX-14 | The limits of the computer shell did not hold for its commands and their output |
| GAP-203 | medium | closed 2026-12-26 | IX, XII | INV-SBX-14 | A client that stopped reading outlasted the wall-time limit |
| GAP-204 | medium | closed 2026-12-26 | IX | INV-SBX-14 | An execution failed on a long line and after 30 silent seconds |
| GAP-205 | medium | closed 2026-12-26 | XII | INV-SBX-15 | Files that were not returned vanished without a word, and uploads had no bound |
| GAP-206 | medium | closed 2026-12-26 | XII | INV-SBX-16 | Nothing bounded how much of the sandbox one account could hold |
| GAP-207 | medium | closed 2026-12-26 | IX | INV-SBX-10 | The sandbox image held a setuid Firejail and network tools that nothing used |
| GAP-208 | medium | closed 2026-12-26 | X | INV-HRN-09 | A takeover left calls of the lost worker without an answer |
| GAP-209 | medium | closed 2026-12-26 | X | INV-HRN-05 | The recovery program could miss every lost worker behind Runs that wait for their clients |
| GAP-236 | medium | closed 2026-12-27 | IX | INV-SBX-17 | The sandbox container held the platform's administrator key |
| GAP-237 | low | closed 2026-12-27 | IX | INV-SBX-18 | A browser could not watch a computer shell |
| GAP-217 | medium | closed 2026-12-26 | V | INV-DST-03 | The generated `.env` was readable by other users of the host and its secrets were printed |
| GAP-196 | medium | closed 2026-12-26 | II | INV-TOL-08 | A billing hold was asked for an account that was being erased |
| GAP-183 | medium | closed 2026-12-26 | V | INV-KNW-08 | A download link showed HTML, SVG and script files in the browser, on the API's origin |
| GAP-184 | medium | closed 2026-12-26 | V | INV-KNW-09 | The signature of a download link was written to traces and to the shipped proxy's access log |
| GAP-194 | medium | closed 2026-12-26 | XII | INV-TOL-10 | One tenant's page search or web reads could hold up every tenant |
| GAP-195 | medium | closed 2026-12-26 | II | INV-TOL-12 | Disabling an MCP registration left the Runs of its Assistants queued, and their owner's erasure waiting |
| GAP-197 | medium | closed 2026-12-26 | VI | INV-GWY-04 | A bound of the egress plane reached the model as a refused address, or as a class name |
| GAP-198 | medium | closed 2026-12-26 | XI | INV-AUT-02 | The dispatcher routed three names that neither the registry nor its proof knew |
| GAP-189 | medium | closed 2026-12-27 | XII | INV-KNW-10 | Some names could not be stored or sent and answered 500 |
| GAP-186 | medium | closed 2026-12-27 | XII | INV-KNW-11, INV-KNW-12, INV-KNW-13 | Nothing bounded what one owner stores, what one search costs or what one document holds |
| GAP-187 | medium | closed 2026-12-27 | XII | INV-KNW-22 | One search and one raw upload read everything a store already held |
| GAP-05 | medium | closed 2026-12-12 | III | INV-IAM-09 | `PUT /v1/users/{id}` answers 200 and persists nothing |
| GAP-07 | medium | closed 2026-12-12 | V | PI-10 | The caller chooses a signed link's lifetime without an upper bound |
| GAP-08 | medium | closed 2026-12-12 | V | INV-DST-02 | `PDAVID_PUBLIC_KEY_B64` and a future-dated grace marker defeat licensing |
| GAP-10 | medium | closed 2026-12-12 | I | INV-IAM-08 | Foreign ids answer 403, confirming they exist |
| GAP-11 | medium | closed 2026-12-12 | III | INV-CNV-01 | `PUT /v1/threads/{id}` drops every metadata change after the first |
| GAP-13 | medium | closed 2026-12-12 | III | INV-RUN-04 | `PATCH /v1/runs/{id}/fields` writes terminal timestamps without a status change |
| GAP-14 | medium | closed 2026-12-12 | V | PI-10 | The services package signs links with a fallback secret and a payload Core rejects |
| GAP-15 | medium | closed 2026-12-12 | VII | INV-ARC-01 | 53 Core modules import `entities_api.*`, the rest `src.api.entities_api.*` |
| GAP-16 | medium | closed 2026-12-12 | V | INV-ARC-03 | HTTP 500 responses of the services file service carry raw internal exception text |
| GAP-17 | medium | closed 2026-12-12 | IV | INV-LED-05 | The event hash chain has no in-product verifier or external anchor |
| GAP-18 | medium | closed 2026-12-12 | V | INV-ARC-03 | Core sent and stored the text of the exception that was caught |
| GAP-19 | medium | closed 2026-12-13 | III | PI-13 | A model turn that streamed only reasoning was saved as an empty wrapper and completed the run |
| GAP-199 | low | closed 2026-12-27 | VI | INV-TOL-13 | A redirect from sec.gov handed the operator's contact to another host |
| GAP-230 | low | closed 2026-12-27 | VI | INV-TOL-14 | A tenant server's malformed tool list answered 500 |
| GAP-231 | low | closed 2026-12-27 | VI | INV-GWY-04 | Refusals over a bound were counted under another owner or lost |
| GAP-188 | low | closed 2026-12-27 | I | INV-KNW-15 | A chosen store or record id said whether another tenant had it |
| GAP-238 | medium | closed 2026-12-27 | X | INV-RUN-21 | A cancelled Run's reply stream broke off instead of ending |
| GAP-239 | high | closed 2026-12-27 | III | INV-KNW-18 | Uploads on local storage could not be indexed |
| GAP-240 | low | closed 2026-12-27 | X | INV-RUN-21 | A cancel left an unhandled error from the provider's stream |
| GAP-241 | medium | closed 2026-12-28 | III | INV-INF-30 | The local billing setup left Core unable to reach the billing service |
| GAP-242 | low | closed 2026-12-28 | III | INV-DST-05 | A runtime brought up as root on Linux refused every file upload |
| GAP-243 | medium | closed 2026-12-29 | III | INV-RUN-14 | A Run on a managed model recorded sampling settings that it never sent |
| GAP-244 | medium | closed 2026-12-29 | III | INV-RUN-22 | A reply that was a JSON object was taken for a tool call and lost, and its Run failed |
| GAP-245 | high | closed 2026-12-29 | III | INV-INF-09 | A GPT-OSS reply showed the model's reasoning as its own text |
| GAP-246 | medium | closed 2026-12-30 | II, V | INV-COD-59, INV-COD-23 | Access that was taken away stayed with a proxy that missed the message |
| GAP-247 | medium | closed 2026-12-30 | II | INV-COD-59 | Records of withdrawn access were kept for ever, those of an erased account too |
| GAP-248 | low | closed 2026-12-30 | V | INV-ARC-12 | `LOG_LEVEL` did nothing to the API's log |
| GAP-249 | medium | closed 2026-12-30 | VIII | INV-ARC-11 | An image could not name its migration head without a database |
| GAP-250 | low | closed 2026-12-30 | VII | INV-ARC-09 | Core's package asked for a web framework that its images no longer had |
| GAP-251 | low | closed 2026-12-30 | V | INV-RUN-11 | The sandbox's log named a file whose upload failed |
| GAP-252 | medium | closed 2026-12-30 | IX | INV-SBX-07 | The files of a shell that ended with its server stayed on the host |
| GAP-253 | medium | closed 2026-12-30 | III | INV-ARC-13 | A value that its column could not hold was answered as Core's own failure |
| GAP-254 | medium | closed 2026-12-30 | III, XI | INV-AUT-03 | A null in the place of a Run's metadata took the engine's keys away |
| GAP-255 | medium | closed 2026-12-30 | IX, XII | INV-SBX-20 | Where memory ran out, the sandbox service could end instead of a run, and stay down |
| GAP-256 | medium | closed 2026-12-30 | VII | INV-TOL-20 | A server that speaks MCP 2026-07-28 refused the calls of its tools |
| GAP-257 | medium | closed 2026-12-30 | III | INV-RUN-23, INV-SDK-04 | A second answer to one tool call was taken, and an answered call could be run again |
| GAP-258 | medium | closed 2026-12-30 | V | INV-SDK-05, INV-ARC-12 | The SDK wrote its log into the program that used it, conversations included |
| GAP-259 | low | closed 2026-12-30 | III | INV-SDK-04 | Two of the SDK's ways to answer a call never did |
| GAP-175 | medium | closed 2026-12-30 | X | INV-RUN-08 | Each call of a Kimi Run paid in full for all that was said and done before it |
| GAP-260 | medium | closed 2026-12-31 | II | INV-RUN-24 | A deleted conversation left its content in the records of its Runs |
| GAP-261 | medium | closed 2026-12-31 | IV | INV-LED-09 | No evidence ever went, and nobody could hold any |
| GAP-262 | medium | closed 2026-12-31 | II | INV-ARC-14 | A restored backup brought back what had been deleted, and nothing said what that was |
| GAP-263 | medium | closed 2026-12-31 | V | INV-IAM-18 | Nothing stopped the access of one account but its erasure |
| GAP-264 | medium | closed 2026-12-31 | V | INV-ARC-15 | Logs and traces had no end |
| GAP-265 | low | closed 2026-12-31 | VII | INV-SDK-06 | Whoever installed the SDK got the server's database packages with it |
| GAP-266 | medium | closed 2026-12-31 | VI | INV-COD-60 | What a host of a coding session's list may learn was left to the list alone |
| GAP-267 | medium | closed 2026-12-31 | workflow | INV-ARC-16 | An image of Core could hold two versions of one package, and older ones of ours than its release |
| GAP-268 | medium | closed 2027-01-01 | XI | INV-RUN-25 | A tool call that a model wrote in the form of its own family was shown to its reader or lost |
| GAP-269 | low | closed 2027-01-01 | X | INV-RUN-26 | The call of a cancelled Run went on until its model's server said its next word |
| GAP-270 | high | closed 2026-12-31 | III | INV-TOL-07 | An MCP server that failed during a call cancelled the whole Run |
| GAP-271 | medium | closed 2026-12-31 | III | INV-TOL-07 | An MCP server that never answered the goodbye held up whoever left it |
| GAP-272 | low | closed 2027-01-01 | III | INV-SDK-07 | A machine that remembered nothing made another Assistant of the command's, with the same name |
| GAP-273 | medium | closed 2027-01-01 | XII | INV-KNW-23 | A search was refused whenever another one was at the encoder |
| GAP-274 | medium | closed 2027-01-01 | V | INV-RUN-17 | A reply of some managed models that reached its limit was an internal error |
| GAP-275 | medium | closed 2027-01-01 | X | INV-RUN-21 | A cancelled reply of seven workers ended with an error |
| GAP-276 | high | closed 2027-01-02 | XII | INV-ARC-18, INV-IAM-12 | Callers behind one proxy shared one allowance of requests |
| GAP-277 | medium | closed 2027-01-02 | XII | INV-ARC-20 | A container's log and memory had no end but the host's |
| GAP-278 | medium | closed 2027-01-02 | IX | INV-SBX-09 | An upgrade stopped the sandbox of an older installation |
| GAP-20 | medium | closed 2026-12-14 | IX | INV-SBX-08 | The Firejail command line of the Code Interpreter could not start any code |
| GAP-24 | medium | closed 2026-12-14 | IX | INV-SBX-05 | The legacy runtimes started with no limits at all |
| GAP-25 | medium | closed 2026-12-14 | IX | INV-SBX-07 | Code could leave a workspace that the request, the sweeper and the erasure drain could not remove |
| GAP-26 | medium | closed 2026-12-14 | III | INV-AGT-05 | The Playground assistant was created with a 2048-token cap that counts a thinking model's hidden reasoning |
| GAP-29 | medium | closed 2026-12-15 | III, X | INV-HRN-05, INV-HRN-06, PI-15 | A Run that failed or was cancelled left its Actions open and its ledger attempt unfinished |
| GAP-30 | medium | closed 2026-12-15 | X | INV-HRN-05 | The turn budget of a Run restarted at every call |
| GAP-31 | medium | closed 2026-12-16 | XI | INV-AUT-01, INV-AUT-02 | The scratchpad and delegation tools ran without the Assistant declaring them: the gate covered seven of the twelve routed names |
| GAP-44 | medium | closed 2026-12-16 | II, XI | INV-AUT-21 | The training application skipped the erasure fence of the main API and had no notion of the kind of a key |
| GAP-45 | medium | closed 2026-12-17 | I | INV-TRN-03 | Core resolved a fine-tuned model for inference by its id alone, for any owner |
| GAP-46 | medium | closed 2026-12-18 | III | PI-17 | A prompt that Core rendered itself hid tool calls and dropped tool results |
| GAP-47 | medium | closed 2026-12-18 | III | PI-17 | Two tool calls written back to back were lost |
| GAP-50 | medium | closed 2026-12-18 | II | PI-18 | Erasure could delete the usage record of a call that had not ended |
| GAP-51 | medium | closed 2026-12-19 | III | PI-17 | An Ollama model failed the turn after every tool call |
| GAP-223 | medium | open (2026-12-26) | II | INV-IAM-17 | A file deleted before an erasure keeps its old versions on a versioned bucket |
| GAP-53 | medium | open (2026-12-19) | III | PI-19 | An ordinary Run's context loses its task first and may cut a tool exchange |
| GAP-55 | medium | closed 2026-12-19 | III, IX | INV-COD-11 | The cut-off rule of coding Runs never fired on the workers that read the stream normaliser themselves |
| GAP-57 | medium | closed 2026-12-20 | III, IV | INV-COD-21, INV-COD-24 | A push whose answer was lost was sent to the host again and recorded as rejected although it had landed |
| GAP-59 | medium | closed 2026-12-20 | VI | INV-GWY-01, INV-GWY-02, INV-GWY-03 | Core's tenant- and model-directed connections had one wall, Core's own in-process policy |
| GAP-60 | medium | closed 2026-12-20 | VI | INV-GWY-06, PI-06 | The web reader's browser shared the platform's network with its stores and had a route to the internet |
| GAP-61 | medium | closed 2026-12-20 | VI | INV-GWY-05, INV-GWY-06 | SearxNG shared the platform's network, reached the internet directly and kept its cache in the platform's Redis |
| GAP-68 | medium | closed 2026-12-21 | I, IX | INV-COD-16, INV-COD-21 | One request of a guest could stop a proxy that every session shares |
| GAP-71 | medium | closed 2026-12-21 | X | INV-HRN-08 | A worker that had lost its Run could still write into its thread |
| GAP-72 | medium | closed 2026-12-22 | II, IX | INV-COD-04 | With the coding tool switched off, nothing deleted the workspaces that were kept |
| GAP-75 | medium | closed 2026-12-22 | X | PI-22 | On MySQL the first writes of different Runs refused each other |
| GAP-77 | medium | closed 2026-12-22 | I | INV-IAM-11 | While Core checked an API key, it answered nobody else |
| GAP-78 | medium | closed 2026-12-22 | I, II, X | PI-22, PI-02, INV-IAM-06, INV-INF-05, INV-CNV-01 | Two requests that met on MySQL could end with an error for one of them |
| GAP-79 | medium | closed 2026-12-22 | III | INV-COD-25 | An owner could open no pull request in a private repository |
| GAP-80 | medium | closed 2026-12-23 | III | INV-COD-35 | A coding Run's model never saw again what it had written beside its calls |
| GAP-81 | medium | closed 2026-12-23 | X | INV-COD-36 | One model answer that broke off ended a coding Run |
| GAP-83 | medium | closed 2026-12-23 | X | INV-COD-37, INV-IAM-12 | A coding Run lost a second of its own at every call |
| GAP-84 | medium | closed 2026-12-23 | X | INV-COD-38 | Nobody told a coding Run's model how many steps it has or how a task ends |
| GAP-85 | medium | closed 2026-12-23 | X | INV-COD-37 | No prompt cache could serve a coding Run |
| GAP-86 | medium | closed 2026-12-23 | III | INV-COD-04 | No archive could be imported into a workspace |
| GAP-87 | medium | closed 2026-12-23 | X | INV-RUN-08, INV-COD-37, INV-COD-38 | A prompt cache could serve no Run but the first half of a coding Run |
| GAP-88 | medium | closed 2026-12-23 | I | INV-INF-18 | One owner's request could be served from another owner's in a managed model's prompt cache |
| GAP-89 | medium | closed 2026-12-23 | III, X | INV-CNV-10 | The first answer after a pause was given without the conversation before it |
| GAP-91 | medium | closed 2026-12-23 | III | INV-RUN-09, PI-13 | A Run on Ergo could be completed with nothing done |
| GAP-92 | medium | closed 2026-12-23 | X | INV-COD-39, INV-COD-36, INV-COD-13 | A reply that was cut off or broke off could end a coding Run as completed |
| GAP-93 | medium | closed 2026-12-23 | III | INV-RUN-10 | A Run whose model call had failed was completed |
| GAP-94 | medium | closed 2026-12-23 | X | INV-COD-40 | A command that was silent for 30 seconds held up the terminal, also when it had ended |
| GAP-97 | medium | open, accepted 2026-12-26 | X | INV-COD-41 | A coding Run ends as completed on its model's word |
| GAP-102 | medium | closed 2026-12-23 | V | INV-COD-27 | The command-line client asked for a yes without showing the command that it would run |
| GAP-118 | medium | closed 2026-12-23 | V | INV-TOL-06 | Core's log held what Runs searched for and opened, and the whole address of MCP servers |
| GAP-119 | medium | closed 2026-12-23 | X, XI | INV-COD-49, INV-COD-50, INV-COD-51 | What a coding Run asked outside its session was neither shown nor asked about |
| GAP-120 | medium | closed 2026-12-23 | II, III | INV-TOL-07 | The session that a Run opened with an MCP server outlived the Run |
| GAP-109 | medium | closed 2026-12-23 | III, X | INV-INF-09, INV-COD-39, INV-COD-36 | A GPT-OSS reply that ended inside of its reasoning was charged and answered with an error |
| GAP-110 | medium | closed 2026-12-23 | X | INV-COD-13 | On Ergo no summary could be made of a long coding task |
| GAP-111 | medium | closed 2026-12-23 | III, X | INV-COD-13, INV-COD-37 | A summary that could not be made was asked for, and paid, at every later step |
| GAP-112 | medium | closed 2026-12-23 | III | INV-INF-09 | Credit stayed held for calls that the provider had turned away or never received |
| GAP-113 | medium | closed 2026-12-23 | X | INV-COD-28 | A Run that its owner cancelled while it explored went on until its explorers had ended |
| GAP-114 | medium | closed 2026-12-23 | III | INV-INF-09, INV-INF-11, INV-INF-16 | A completion of the compatible routes was paid for and then answered with a plain 500 |
| GAP-115 | medium | closed 2026-12-23 | VII | INV-INF-11 | Chat Completions refused its own reply when a client sent it back with its reasoning |
| GAP-116 | medium | closed 2026-12-23 | III, V | INV-COD-12, INV-COD-13, INV-INF-12 | What Core itself does not send a vision model ended as an internal error or a failure of its provider |
| GAP-121 | medium | closed 2026-12-23 | III, X | INV-HRN-08, INV-COD-28, PI-20 | When the client of a coding Run went away, the last steps of the Run were cut short |
| GAP-122 | medium | closed 2026-12-23 | V | INV-RUN-11 | Core's log held every conversation with two kinds of model, and what the tools for code ran |
| GAP-123 | medium | closed 2026-12-23 | X | INV-COD-39 | A tool call that could not be read was lost without a word, and could end a coding Run as completed |
| GAP-125 | medium | closed 2026-12-23 | IX | INV-COD-02 | `localhost` had no address in a coding session |
| GAP-124 | high | closed 2026-12-23 | X | INV-COD-12, INV-COD-13 | The results of one reply could end a coding Run and every later Run of its thread |
| GAP-131 | high | closed 2026-12-23 | IX | INV-SBX-06, INV-COD-03 | The memory limit was looked at too seldom in a coding session, and not at all while a workspace was filled |
| GAP-132 | high | closed 2026-12-23 | III, X | INV-RUN-12 | A stop of Core left every reply that was being written in progress, and its thread took no further Run |
| GAP-126 | medium | closed 2026-12-24 | X | INV-COD-13, INV-COD-36 | Beside a long task text a coding Run paid for a summary at nearly every step |
| GAP-127 | medium | closed 2026-12-23 | X | INV-COD-27 | An owner was asked for a yes to a long call and was not shown all of it |
| GAP-128 | medium | closed 2026-12-24 | X | INV-COD-27 | A yes that came late ran a command in another folder than its owner had seen |
| GAP-133 | medium | closed 2026-12-23 | III | INV-INF-09 | Credit stayed held for calls that the provider failed before it began a reply |
| GAP-134 | medium | closed 2026-12-23 | III | INV-INF-09, INV-COD-36 | A whole reply was thrown away, and bought again, when its settlement was not acknowledged |
| GAP-135 | medium | closed 2026-12-24 | III | INV-COD-03 | A download of the changes carried every file that git ignores, such as installed packages |
| GAP-136 | medium | closed 2026-12-24 | VI | INV-COD-15 | The default list of hosts held two that do not only serve what was published to them |
| GAP-137 | medium | closed 2026-12-24 | XI | INV-COD-01 | An Assistant could have the coding tool and deep research together |
| GAP-140 | medium | closed 2026-12-24 | X | INV-COD-27 | A command approved behind one that ended the shell ran in the new shell |
| GAP-141 | medium | closed 2026-12-25 | X | INV-COD-42 | A check without pytest passed although none of the project's tests had run |
| GAP-142 | medium | closed 2026-12-25 | X | INV-COD-41 | A model wrote the platform's check again and ran all tests instead of ending |
| GAP-117 | high | closed 2026-12-23 | III | INV-RUN-09 | On Llama models a call that came as data was lost, and the Run was completed after its first reply |
| GAP-12 | low | closed 2026-12-12 | III | INV-CNV-01 | The detailed thread read never reports the owner |
| GAP-34 | low | closed 2026-12-16 | I | INV-AUT-06 | Updating an Assistant read back another tenant's vector store |
| GAP-35 | low | closed 2026-12-16 | V | INV-AUT-07 | The sandbox ticket signer had a default secret |
| GAP-36 | low | closed 2026-12-16 | V | INV-ARC-03 | File search described a failing vector store to the model |
| GAP-38 | low | closed 2026-12-16 | I, XI | INV-AUT-15 | A message named an Assistant that nobody checked its writer could use |
| GAP-39 | low | closed 2026-12-16 | III, XI | INV-AUT-14 | A Run's owner could write the counter that its turn budget is counted against |
| GAP-40 | low | closed 2026-12-16 | I | INV-AUT-16 | The web reader's cache was keyed by URL, so two tenants shared a cached page |
| GAP-41 | low | closed 2026-12-16 | XI | INV-AUT-13 | A tenant could declare a function with the name of a scratchpad or delegation tool |
| GAP-42 | low | closed 2026-12-16 | XI | INV-AUT-22 | The dispatcher routed `delegate_engineer_task` to a handler that does not exist |
| GAP-43 | low | closed 2026-12-16 | I, III | INV-AUT-06 | Two methods attached or detached a vector store with no owner check and no caller |
| GAP-58 | low | closed 2026-12-20 | III | INV-COD-25 | A pull request opened by a concurrent request, or whose opening's answer was lost, was answered as a failure |
| GAP-62 | low | closed 2026-12-20 | VI, X | INV-GWY-04 | Outside coding sessions no bound per owner or per Run limited what a tenant's tools fetched, and no record named the connections |
| GAP-63 | low | closed 2026-12-20 | VI | INV-ARC-04 | The git proxy imported the coding egress proxy's modules for its wall, privileges, destinations and private networks |
| GAP-64 | low | closed 2026-12-20 | V | INV-AUT-18 | SearxNG's secret key was fixed in the shipped settings, and the generated key was passed under a name that SearxNG does not read |
| GAP-69 | low | closed 2026-12-21 | I, II | INV-COD-31 | The egress proxy's cache could keep an answer to a credential, and an erased owner's download |
| GAP-70 | low | closed 2026-12-21 | V, VII | INV-INF-11, INV-INF-15, INV-INF-16, INV-COD-29 | A body with an unexpected JSON value answered a plain 500 instead of the route's refusal |
| GAP-76 | low | closed 2026-12-22 | III | INV-RUN-04 | A cancelled run could carry the text of a failure |
| GAP-82 | low | closed 2026-12-23 | III | INV-COD-01 | The model was told `/workspace` in an environment whose workspace is elsewhere |
| GAP-90 | low | closed 2026-12-23 | X | INV-INF-18 | A caller was not told what the model's host had stored in its prompt cache |
| GAP-98 | low | closed 2026-12-23 | X | INV-COD-44 | The calls of one reply ran one after another, also when they only read |
| GAP-99 | low | closed 2026-12-23 | III | INV-COD-07 | A look at an empty file or folder told the model that its session was not available |
| GAP-100 | low | closed 2026-12-23 | III | INV-COD-41 | The SDK said "None" where Core had said why a Run failed |

## Critical gaps (both closed on 2026-12-11)

### GAP-01: any tenant could read any thread (closed)

- **Where it was**: `apps/core/src/api/entities_api/routers/threads_router.py::get_thread`
  called `ThreadService.get_thread(thread_id)` with no caller; neither checked ownership or
  participation. Writes on the same aggregate did check (`ThreadService._assert_owner`).
- **Impact**: with a thread id (ids appear in URLs, logs, shared links and the SDK), any
  authenticated user read the thread's metadata and the ids and details of its participants.
- **Resolution**: `ThreadService.get_thread(thread_id, *, user_id)` now requires the caller and
  calls `_assert_reader`: the owner and the participants read the thread; anyone else gets the
  same 404 `Thread not found` as for an id that does not exist, so the answer confirms nothing.
  A thread with no recorded owner is readable by its participants only. The router passes the
  API key's user; nothing else in Core reads threads through the service or over HTTP.
- **Regression tests**: `test_conversation.py::test_a_stranger_cannot_read_a_thread` (the former
  strict expected failure), run for a thread with and without a recorded owner.
- **Guard**: M-CNV-12 (drop the check), M-CNV-13 (answer 403, an existence oracle) and M-CNV-14
  (let anyone read a thread without a recorded owner) reopen it; all are killed.
- **Effect on clients**: a caller who is neither owner nor participant now gets 404 where it got
  200. The SDK's `retrieve_thread` raises `httpx.HTTPStatusError` (404) for such ids, as it
  does for a thread that does not exist.

### GAP-04: server-side request forgery through the web reader (closed)

- **Where it was**: `apps/core/src/api/entities_api/services/web_reader.py::UniversalWebReader`
  drove a headless browser to model-chosen URLs without the outbound network policy. The
  favicon resolver and the MCP transport already used `outbound_network_policy`; the reader did
  not.
- **Impact**: a prompt (or a page the model read) could make the platform fetch
  `http://169.254.169.254/...` (cloud instance metadata), `http://127.0.0.1:6333/...` (the vector
  database) or any private address and return the content into the conversation.
- **Resolution**: Core now fetches every request of a read itself, in the new
  `services/web_egress.py`, and the browser only renders. Each origin is resolved once per read
  with `resolve_public_destination` (every DNS answer must be public), and every connection to
  it goes to that one checked address, with the original host name in `Host` and TLS SNI, so a
  rebinding DNS answer cannot move it. Redirects are followed by Core hop by hop, each new origin
  checked the same way (at most 10 hops). The browser context fulfils every request from that
  egress (`context.route`); its proxy is a dead loopback address, so anything the routes miss
  fails instead of reaching the network; service workers are blocked and WebSockets are closed.
  WebRTC is the one thing neither layer stops, because Chrome sends its UDP from the browser
  itself. The browserless smoke test below measured STUN, TURN and ICE packets from a page
  reaching loopback, private, metadata and public addresses, and neither Chrome's
  `--force-webrtc-ip-handling-policy=disable_non_proxied_udp` flag (confirmed on the browser's
  command line) nor a `webrtc 'block'` Content-Security-Policy directive changed that. So the
  context also gets an init script (`BROWSER_HARDENING_SCRIPT`) that runs in every document and
  frame before the page's own scripts: it removes `RTCPeerConnection`,
  `webkitRTCPeerConnection` and `WebTransport` and refuses `window.open`, because a window the
  page opens hands its opener a first document that still has the native constructors. A
  window that a link or a form opens has no such handle, but on Playwright 1.48.0 (the floor)
  its own script ran before the init script reached it, so every request of a page other than
  the reader's own is aborted and such a window stays blank.
  A read is bounded (400 requests, 10 MiB a response, 50 MiB in all, 20 s a request) and keeps
  its cookies in memory for that read only. Refused URLs return a fixed message to the model.
- **Regression tests**: `test_tooling.py::test_a_model_directed_web_read_passes_the_outbound_policy`
  (seven URLs: metadata, loopback, private, an internal name, a name with mixed public and
  private answers, a public redirect to metadata, `file://`),
  `test_a_web_read_reaches_public_pages_over_pinned_connections_only` (a redirect, then a DNS
  answer that rebinds to a private address before the page's own request) and
  `test_no_request_of_a_public_page_reaches_an_internal_address` (requests, a frame, a script, a
  redirect, a WebSocket and an unrouted request from a public page) and
  `test_a_page_cannot_send_udp_from_the_browser` (WebRTC, its prefixed alias, a window the page
  opens and a window a link opens, each aimed at an internal address; the stand-in browser sends
  UDP around the proxy and the routes and runs a link's window before the init script, as
  Chrome and Playwright 1.48.0 do). Core's own unit tests run the init script under Node.
- **Guard**: M-TOL-11 to M-TOL-22 reopen it (accept a partly private DNS answer, connect by host
  name instead of the pinned address, let the HTTP client follow redirects, drop the dead proxy,
  continue requests in the browser, resolve on every request, drop the init script, leave either
  WebRTC constructor to the page, let the page open a window, serve other pages' requests); all
  are killed, and Core's own unit tests kill all twelve as well.
- **Real browser checks (twice, not part of the suite)**: against a real Chromium over CDP with a
  local public and internal test server, the old code returned internal content from a page's
  request and from a redirect, the internal server also received a frame and a WebSocket, and
  the page registered a service worker. The new code read the public page, its redirect and its
  data, refused loopback, internal-name and `file://` URLs with the fixed message, and the
  internal server received nothing. With every request after the first document forced onto the
  browser's own network, none reached either server, which shows the dead proxy holds.
  On 2026-12-11 the production reader then ran against the pinned `ghcr.io/browserless/chromium`
  image (HeadlessChrome 147.0.7727.15) in 37 scenarios, the old reader (dev c75459f) and the
  new one. The old reader read or touched loopback, private, metadata and internal-name
  addresses, redirects and a meta refresh to them, a page's own XHR and fetch (the answer was
  posted back to the public site), WebSockets to a raw TCP service and to browserless's own CDP
  port, browserless's `/config` and `/sessions`, a service worker's fetch and a rebinding name.
  The new reader at its first head (60303b4) reached none of them over TCP or HTTP and read 11
  public pages with output identical to the old reader's, plus HTTPS checked against the pinned
  address and eight reads at once, on Playwright 1.66.0; nine of the scenarios also ran on the
  1.48.0 floor with the same outputs. It did let WebRTC through: three STUN datagrams reached a
  UDP sink. After the init script, 24 WebRTC,
  WebTransport and popup vectors (iframes of every kind, windows opened by script, by a link and
  by a form, workers), each aimed at loopback, private, metadata and public addresses, ran
  through the production reader: the first head put 472 UDP datagrams on the wire, to all four
  addresses, for 17 of them; the fixed reader put none (no UDP, no TCP) on the wire for any, with
  the same page text. The other 7 never leaked: TCP and QUIC stop at the dead proxy, workers have
  no `RTCPeerConnection`, and Document Picture-in-Picture needs a user gesture. The 37 scenarios
  on the fixed reader give the same results as before, except that the escape page's WebRTC
  vector now throws instead of sending. On Playwright 1.48.0 the init script alone left one
  vector open: a window opened by a link sent 4 to 8 datagrams to one or two of the four test
  addresses in each of six runs, where 1.66.0 never leaked in six. Refusing every request of
  other pages closed it on both versions: the 24 vectors give no datagram on 1.48.0 and on 1.66.0,
  and the nine floor scenarios, HTTPS included, read as before.
- **Limits that remain**: the UDP fix removes WebRTC and WebTransport from the page instead of
  blocking packets, so it holds only while the init script reaches every document and window the
  page can make. The check covered iframes (synchronous, `srcdoc`, `data:`, sandboxed,
  cross-origin and `<object>`), windows opened by script, by a link and by a form, and workers;
  a Chrome that exposes UDP through another API would reopen it. The robust remedy is on the
  network: give the browser container no route to internal networks and no UDP egress. The
  compose file sets no token on browserless; the new reader closes the page's path to its port,
  but a token is cheap defence in depth. Sites that fingerprint TLS clients may answer Core's
  HTTP client differently from a browser. A page that navigates itself to a refused address gets
  Chrome's error page text instead of the fixed message; no connection is made. The page cache
  key moved to `web_session:v3:`, so no page read before the fix is served again.

## Conversation gaps (all closed on 2026-12-12)

### GAP-02: any user could enumerate any other user's threads (closed)

- **Where it was**: `routers/threads_router.py::list_user_threads` and `list_user_thread_records`
  passed the user id from the path to the service and never compared it with the key.
- **Impact**: with another user's id, any authenticated user listed that user's thread ids and
  records.
- **Resolution**: both routes go through `_own_user_id`: the key decides whose threads are
  listed, and a path user id that is not the key's answers `404 User not found`, whether that
  user exists or not, so the answer confirms nothing about other tenants.
- **Regression tests**: `test_conversation.py::test_a_user_cannot_enumerate_another_users_threads`
  (an existing user's id and a missing id give the same answer, on both routes) and
  `test_a_user_lists_their_own_threads` (owned and shared threads, both routes).
- **Guard**: M-CNV-15 and M-CNV-16 make a route follow the path again, M-CNV-17 drops the
  refusal; all are killed.
- **Effect on clients**: a call that names another user's id gets 404 where it got that user's
  threads. The SDK's `list_threads` and `list_thread_records` raise `httpx.HTTPStatusError` for
  it; calls for the caller's own id are unchanged.

### GAP-03: a message's sender came from the request body (closed)

- **Where it was**: `MessageService.create_message` and the HTTP path of
  `save_assistant_message_chunk` (`POST /v1/messages/assistant`) copied `sender_id` from the
  body.
- **Impact**: users could attribute messages to other users. Account erasure deletes messages
  by `sender_id` (`account_erasure.py`), so erasing a user also deleted messages another tenant
  forged in that user's name in the other tenant's own thread, and missed messages the erased
  user forged under someone else's id.
- **Resolution**: both HTTP paths record the authenticated caller as the sender and ignore the
  body's `sender_id`. Only the run engine, which has no caller, records an assistant as the
  sender of its replies (`sender_id=assistant_id`). The trusted internal creators are unchanged.
  Erasure itself needed no change: it deletes by `sender_id == user_id`, which now reaches
  exactly the messages the erased user posted.
- **Regression tests**:
  `test_conversation.py::test_a_user_message_is_attributed_to_the_authenticated_principal` (both
  routes, user and assistant roles, a forged sender) and
  `test_the_run_engine_still_records_the_assistant_as_the_sender_of_its_replies`.
- **Guard**: M-CNV-18 (`create_message` copies the body again) and M-CNV-19 (the assistant
  route keeps the body's sender); both are killed.
- **Effect on clients**: `sender_id` of a message created over HTTP is the caller's user id,
  also when the body sent none (the SDK's `create_message` sends none, so those messages had no
  sender before). Messages stored before this change keep the sender they were stored with.

### GAP-11 and GAP-12: thread metadata and the owner on reads (closed)

- **GAP-11** (`ThreadService.update_thread`) merged new metadata into the stored dict in place,
  so the ORM saw no change after the first update and later changes were acknowledged and lost.
  It now assigns a new merged dict. Guard: M-CNV-20 (in-place update again). `PUT
  /v1/threads/{id}/metadata` already did this.
- **GAP-12** (`_create_thread_read_detailed`) never set `owner_id`. Every detailed read (create,
  get, update, update metadata) now carries it. Guard: M-CNV-21.
- **Side finding closed with them**: `ThreadService.create_thread` crashed on `in_(None)` when
  called without participants; it now creates a thread that holds its creator alone (M-CNV-22).
- **Regression tests**: `test_every_accepted_thread_update_is_persisted` (both update paths),
  `test_the_detailed_thread_read_reports_the_owner` (five reads, one of them by a participant),
  and `test_thread_ownership_is_fixed_at_creation_and_includes_the_creator`.

## Files gaps (all closed on 2026-12-12)

### GAP-06: a soft-deleted file stayed readable (closed)

- **Where it was**: `FileService.get_file_by_id` and `get_file_as_base64` (behind
  `retrieve_file_metadata` and `get_file_as_base64` in Core) and Core's `download_file` never
  looked at `deleted_at`, so soft deletion only stopped new links.
- **Impact**: after the owner deleted a file, its metadata, content and every link minted
  earlier kept working, contrary to what the delete button promises and to erasure.
- **Resolution**: every read of the services file service (metadata, content as a stream,
  base64, content with metadata, a new signed link and the trusted attachment hydration) goes
  through `FileService._live_file`, which selects live rows only. Core's signed download route
  filters `deleted_at` in its own query, so a release of the services package is not needed for
  it. A soft-deleted file answers 404, to its owner and to a stranger alike, and so does a link
  minted before the deletion. Hard deletion still reaches the row, which is how its bytes are
  finally purged.
- **Regression tests**: `test_knowledge.py::test_a_soft_deleted_file_is_unreadable_on_every_path`
  (owner and stranger, every path) and `test_a_signed_download_never_opens_storage_for_a_soft_deleted_file`,
  with 29 unit tests of the services file service and 14 of Core's files router.
- **Guard**: M-KNW-08 to M-KNW-14 (one per read path of a soft-deleted file; M-KNW-15 guards the
  owner check of the services soft delete since GAP-10); all are killed.
- **Effect on clients**: a soft-deleted file answers 404 on `GET /v1/files/{id}`,
  `GET /v1/files/{id}/base64` and its download links, also those minted before the deletion.
  The SDK handles the 404 as it does for a missing file. Core's images pick up the services
  part of the fix with the next release of `projectdavid-services`.

### GAP-07 and GAP-14: signed links without a bound and a signer without a secret (closed)

- **GAP-07** (`generate_signed_url`) accepted any `expires_in`; the suite minted a 32-year link.
  Core's route and the services signer now answer 422 outside 1 to 86,400 seconds (a day, not
  the 3,600 this report first suggested, so that no plausible client breaks). The bound is the
  constant `MAX_SIGNED_URL_LIFETIME_SECONDS` in each package. Guard: M-PI10-05 to M-PI10-07.
- **GAP-14** (`FileService.get_file_as_signed_url` and both copies of
  `SambaClient.get_file_as_signed_url`) signed with `"default_secret_key"` when
  `SIGNED_URL_SECRET` was unset, in a payload format Core's `_verify_sig` rejects, so its links
  never worked. The services signer now reads `SIGNED_URL_SECRET` and `DOWNLOAD_BASE_URL` like
  Core (500 when either is missing: no fallback key), signs Core's payload including the
  filename flag (a new keyword `use_real_filename`) and returns links that Core verifies and
  streams. The two `SambaClient` signers could never run (a storage client has no database) and
  are deleted. Core and the services package still hold one signer each, because Core must not
  import a new symbol from a package that releases separately. Guard: M-PI10-08 to M-PI10-11.
- **Regression tests**: `test_knowledge.py::test_a_signed_link_has_a_bounded_lifetime` (both
  signers: 0, -5, 86,401 and 10**9 refused, 86,400 honoured) and
  `test_every_link_signer_fails_closed_and_speaks_cores_format` (no secret and no base URL
  refused; the services link verifies in Core and downloads through Core's route).
- **Effect on clients**: a request with `expires_in` above 86,400 or below 1 answers 422 where
  it minted a link (the SDK's `get_signed_url` logs the error and returns `None`); the default
  of 600 seconds is unchanged. A caller of the services signer that relied on the fallback
  secret must configure the two variables; the links it produced could not be verified by Core.

### GAP-16: raw exception text in the services file service (closed)

- **Where it was**: five 500 responses of `FileService` (metadata, content stream, base64,
  hard delete and soft delete) carried `str(exc)`, which disclosed storage hosts, share names
  and account names.
- **Resolution**: they carry fixed messages (`"Failed to retrieve file."`,
  `"Failed to delete file."` and `"Failed to soft-delete file."`); the exception text stays in
  the server log and on the exception chain.
- **Regression test**: `test_knowledge.py::test_a_storage_failure_reaches_the_client_as_a_fixed_message`
  (storage failures and database failures on every path).
- **Guard**: M-ARC03-03 to M-ARC03-07 (one per site); all are killed.
- **What remains**: the same pattern in Core was GAP-18, below (closed).

## Client SDK gap (closed on 2026-12-12)

### GAP-09: the SDK run monitor never saw tool calls or completion (closed)

- **Where it was**: `packages/sdk/src/projectdavid/utils/run_monitor.py::HttpRunMonitor`
  compared a run's status with `TERMINAL_STATUSES`, a one-element tuple that wrapped the set of
  terminal strings, and with `ACTION_REQUIRED_STATUS`, the tuple `("pending_action",)`, which is
  the name of the `StatusEnum` member; the server publishes its value, `action_required`.
- **Impact**: a client that used the monitor was never told that a run waited for its tool output
  and never saw the run end, so its runs stalled until they expired and its monitor kept polling
  until it was stopped.
- **Resolution**: both constants are built from the values of `StatusEnum` (`TERMINAL_STATUSES`
  is a frozenset of `completed`, `failed`, `cancelled` and `expired`, `ACTION_REQUIRED_STATUS` is
  `"action_required"`), and the monitor reduces each poll's status, a string or an enum member,
  to its published string before it compares. The callbacks still receive the status as the run
  carried it.
- **Regression tests**: `test_sdk.py::test_the_sdk_monitor_observes_action_required_and_completion`
  (the former strict expected failure, as strings and as enum values),
  `test_the_sdk_monitor_completes_on_every_terminal_status` (each of the four, both forms) and
  `test_the_sdk_monitor_keeps_watching_through_every_status_that_is_not_final` (each of the five
  other published run statuses, both forms, so the monitor cannot end early), with 24 unit tests
  of the monitor in the SDK package (`tests/unit/test_run_monitor.py`).
- **Guard**: M-PI11-01 to M-PI11-10 reopen it (the member name instead of the published value,
  the set wrapped in a tuple again, each of the four terminal statuses dropped, a status compared
  by its repr instead of its value, each of the two comparisons inverted, and a status that is not
  final listed with the terminal ones); all are killed. The tenth was added by the 012
  convergence check, whose first pass found that the two earlier proofs let it survive.
- **Effect on clients**: the monitor now does what its callbacks promise: the action callback
  fires when the run waits, and the completion callback fires once and the monitor stops. The
  two class attributes are now a frozenset and a string where they were tuples; nothing in this
  repository reads them. The action callback is level-triggered: it is called on every poll that
  finds the run waiting, so a client that hands the work to another thread should mark the
  action `processing` first, as `RunsClient.poll_and_execute_action` does. The fix reaches users
  with the next release of `projectdavid`.

## Identity and run gaps (closed on 2026-12-12)

### GAP-05: a profile update was acknowledged and dropped (closed)

- **Where it was**: `apps/core/src/api/entities_api/serializers.py::UserUpdate` had one field,
  `name`, which is not a `User` column. FastAPI ignored every other field of the body, and
  `UserService.update_user` found nothing to set, so every `PUT /v1/users/{id}` answered 200 and
  changed nothing, whatever a client sent (the SDK's `update_user` sends the six profile fields
  the published schema has).
- **Impact**: a user's edit of their own profile was lost without a word. The obvious repair,
  accepting the published fields, would have been worse than the gap: the sign-in flows link an
  external identity to the account that holds its verified email, so a user who could set
  their own address, or its verification flag, could claim an address before its owner signed in
  and receive that owner's identity.
- **Resolution**: Core's `UserUpdate` now has the six profile columns (full name, given name,
  family name, picture url, email and email verified), each as wide as its column, and refuses
  any other field (`name`, `is_admin`, `id`, ...) with 422 instead of dropping it. The address and
  its verification are an administrator's to change: a non-administrator who sends a different
  value for either answers 403 and nothing is stored; repeating the stored value is not a change,
  so a client that sends its whole profile back is not refused. The service writes only the six
  columns (a field that is not one answers 422 even if a schema grows it), answers 409 when
  another account holds a new address (the look-up and the unique constraint both) and leaves a
  new address unverified unless the same update sets its verification, as an address from an
  identity provider is.
- **Regression tests**: `test_iam.py::test_a_permitted_profile_update_is_persisted_or_rejected_never_dropped`
  (the former strict expected failure), `test_every_profile_field_a_user_may_send_is_stored`,
  `test_a_field_the_profile_does_not_have_is_refused_not_dropped`,
  `test_a_value_longer_than_its_column_is_refused_not_cut`,
  `test_the_service_refuses_a_field_that_is_not_a_profile_column` and
  `test_an_administrator_changes_an_email_and_a_new_address_is_unverified`; the INV-IAM-07 proof
  `test_verification_and_privilege_never_change_through_self_service` now covers the address
  too. 27 Core unit tests send real HTTP requests (`tests/unit/test_user_profile_update.py`).
- **Guard**: M-IAM-16 (rewritten) and M-IAM-17 to M-IAM-27: the schema ignoring unknown fields
  again or accepting `is_admin`, the reserved pair shrinking to either field, the self-service
  check removed or refusing repeated values, the service writing any field, both layers of the
  address conflict removed, a new address inheriting verification, the update never committed,
  and the widths of the full name and the address dropped; all are killed.
- **Effect on clients**: `PUT /v1/users/{id}` now stores what it is sent. A body with a field
  outside the six answers 422 (a client that sent `name` used to get 200 and nothing stored); a
  non-administrator who changes their address or its verification answers 403; an administrator
  who gives an address another account holds answers 409, and a new address is unverified unless
  the update says otherwise.

### GAP-13: a field patch could write terminal timestamps (closed)

- **Where it was**: `apps/core/src/api/entities_api/services/runs_service.py::update_run_fields`
  listed `completed_at` and `failed_at` in `MUTABLE_RUN_FIELDS`, so `PATCH /v1/runs/{id}/fields`
  could stamp them on a run whose status had not changed.
- **Impact**: a run in progress could claim to have completed or failed, which breaks the rule that
  status and terminal timestamps move together and that a run carries only its current terminal
  status's timestamp (INV-RUN-04). The engine never wrote them this way.
- **Resolution**: both left `MUTABLE_RUN_FIELDS`, so only a status transition writes them, together
  with the status. A patch that still carries one answers 422, as one that carries `usage` does,
  and is refused whole, because the route used to store them and a client that sent one should be
  told, not ignored. The refusal comes before any session is opened, so it does not reveal whether
  the run exists. The lifecycle fields the engine patches (`started_at`, `current_turn`,
  `last_error`, `incomplete_details`, `meta_data`) are unchanged.
- **Regression tests**: `test_runs.py::test_a_field_patch_cannot_contradict_the_run_status` (the
  former strict expected failure, for each of the two clocks), with 7 Core unit tests
  (`tests/unit/test_run_field_patch_terminal_clocks.py`).
- **Guard**: M-RUN-15 to M-RUN-17 (one clock no longer refused, the other no longer refused, and the
  original defect: both writable and the refusal removed); all are killed.
- **Effect on clients**: a client that patched `completed_at` or `failed_at` now gets 422. Nothing
  in this repository did.

## Licensing gap (closed on 2026-12-12)

### GAP-08: the license trust anchor and the grace marker could be replaced locally (closed)

- **Where it was**: `packages/platform/projectdavid_platform/license_validator.py`.
  `_get_public_key` returned `PDAVID_PUBLIC_KEY_B64` from the environment when it was set, and
  `validate_license` took the age of the grace period from `~/.pdavid/.grace_start` without
  looking at the marker's date.
- **Impact**: anyone who could set the variable could sign a license of their own and have it
  accepted, and a marker dated years ahead gave a negative age, so the unlicensed grace period
  never ended. A marker that was not a date, or held a time without a time zone, crashed the
  validator.
- **Resolution**: the trust anchor is the constant `_PDAVID_PUBLIC_KEY` and nothing at run time
  replaces it, so a key rotation ships as a release. `_read_grace_start` reads the marker and the
  result is `missing` (not a crash) when the file cannot be read, does not hold a date, holds a
  time without a time zone, or is dated more than a day ahead of the clock (`GRACE_CLOCK_SKEW`,
  which covers a clock set to the wrong time zone and corrected later; inside it the age counts as
  zero, never negative). The same change makes a signed license whose expiry has no time zone
  `invalid` instead of a `TypeError` (the side finding of 011 T007).
- **Regression tests**: in `test_distribution.py`
  `test_runtime_configuration_cannot_replace_the_license_trust_anchor` and
  `test_a_grace_marker_dated_in_the_future_is_no_grace` (the two former strict expected failures),
  `test_a_clock_corrected_by_hours_does_not_end_the_grace_period`,
  `test_a_grace_marker_in_the_past_counts_the_period_from_its_date`,
  `test_a_grace_marker_that_cannot_be_read_is_no_grace`,
  `test_a_grace_marker_that_is_not_a_file_is_no_grace` and
  `test_a_license_whose_expiry_has_no_time_zone_is_invalid`, with 9 unit tests in
  `packages/platform/tests/test_license_validator.py`.
- **Guard**: M-DST-04 to M-DST-13: the variable replacing the anchor again, the future check
  removed, the unreadable-marker check removed, a marker that cannot be read starting a new period,
  the operating system's refusal not caught, a marker without a time zone trusted as UTC, a
  tolerance of zero or of ten years, the negative age not clamped, and a naive expiry reaching the
  clock; all are killed.
- **Not closed**: deleting the marker starts the grace period again. The check is offline and
  nothing outside the machine remembers the first run, so a license is the only control against
  that (the remediation's "tie the grace period to signed state" would need the issuer to take
  part). And whoever edits the installed package can remove the check: the validator is a
  compliance control, not a lock.
- **Effect on operators**: a deployment that set `PDAVID_PUBLIC_KEY_B64` to a key other than the
  built-in one has its licenses refused as invalid after the upgrade, because the variable is no
  longer read, until a platform release carries that key. A grace marker that cannot be trusted
  ends the grace period at once; the message of the result says why.

## Architecture gap (closed on 2026-12-12)

### GAP-15: Core imported itself under two package names (closed)

- **Where it was**: 53 modules of `apps/core/src/api/entities_api` (107 imports: the engine and
  its workers, the inference clients, the platform tools, the assistant utilities,
  `dependencies.py`, two routers, two purge daemons and the wheel's entry points) imported
  `entities_api.*`, while 127 modules, the application and most routers among them, imported
  `src.api.entities_api.*`, the name the API image runs
  (`uvicorn --app-dir /app src.api.entities_api.app:app`). Some of the 53 did both.
- **Impact**: Python keys a module by the name it was imported under, so each spelling loaded its
  own copy, with its own singletons, caches, locks and engines. One process that held the
  application, the engine and the daemons' modules loaded 64 modules under the second name, 26 of
  them also under the first. A fix to a rule in one copy did not reach the other, and a test that
  patched one copy proved nothing about the other. A Core unit test
  (`test_legacy_and_src_import_paths_share_accounting_context`) existed because the inference
  client, imported under the canonical name, had to import its accounting scope under the second
  name, so that both copies of the client saw one scope.
- **Resolution**: 51 modules (104 imports) now spell the package `src.api.entities_api`. Two keep
  the other name on purpose, `__main__.py` and `cli/bootstrap_admin.py`: they are the entry points
  of the installed `entities_api` wheel (`platform-api`, `python -m entities_api`), which contains
  no `src` package, and each runs in a process of its own. The supervisord programs that run daemon
  scripts have `/app` on their `PYTHONPATH` (two daemons were converted and needed it; the file
  purge daemon already imported the canonical name with a path that lacked `/app`, so it could not
  start: `ModuleNotFoundError: No module named 'src'`, unnoticed because it is not started by
  default), and the dev compose example starts the production module. Core's unit tests, its
  integration scripts and the route extractor were converted to match; the suite's harness no
  longer binds a second database session factory.
- **Regression tests**: `test_structure.py::test_core_modules_are_imported_under_one_name_only`
  (the former strict expected failure; it accepts exactly the two entry points and forbids them
  the canonical name) and `test_every_process_core_starts_can_import_the_canonical_root`
  (supervisord and the image's path), with one Core unit test that starts a process, imports the
  application, the engine and three daemons, and finds no module under the second name
  (`tests/unit/test_core_import_root.py`).
- **Guard**: M-ARC01-01 to M-ARC01-08: a runtime module and a daemon importing the second name
  again, a command line module beside the entry points doing it, an entry point importing a
  package the wheel does not have, three supervisord settings (a daemon, the daemon that is not
  started by default, the API process) and the image's path losing `/app`; all are killed. The
  runner now copies `apps/core/docker/api` and mutates files that are not Python.
- **Effect on operators**: none for the images (the same modules run under one name). A daemon
  that ran with `PYTHONPATH=/app/src/api` now runs with `/app`, as its siblings already did.

## Ledger gap (closed on 2026-12-12)

### GAP-17: the event hash chain had no external anchor and no verifier (closed)

- **Where it was**: `ExecutionLedgerService.append_event` links each event of an epoch to the
  digest of its predecessor and says in its docstring that this detects alteration only against
  a trusted anchor. The product kept no anchor and shipped no tool that recomputes a chain.
- **Impact**: whoever could write `execution_events` could rewrite a chain consistently (edit an
  event, recompute every later digest) or cut off its newest events, and nothing inside or outside
  the database would show it.
- **Resolution**: `services/execution_ledger_integrity.py` publishes, for every epoch active in
  a window, the number of events of its chain and the digest of the last one (an anchor: epoch id,
  count, digest and time, nothing about the owner, the run or the work). The anchor daemon is a
  new supervisord program that starts with the API image and every five minutes writes one
  `LEDGER_ANCHOR {json}` line per active epoch to the process's log, or appends it to a file
  (`LEDGER_ANCHOR_SINK=file:<path>`); a cycle that fails leaves its window open, each cycle reads
  back by an overlap (10 minutes) for events whose transaction commits late, and a mistyped
  setting stops the daemon instead of anchoring nowhere. `daemons/verify_execution_ledger.py`
  is a read-only command: it recomputes every chain from the stored rows and names an edited
  event or one removed from the middle, and, given the lines an operator collected, it reports a
  chain that was rewritten consistently, one that lost its newest events (`anchor_ahead`) and an
  anchored epoch that is gone. A chain that merely grew past its anchor still verifies. The
  text that is hashed became one function (`event_record_digest`) pinned by a known-answer
  proof, because anchors outlive releases. The operator guide is
  `apps/core/docs/execution-ledger-anchors.md`.
- **Regression tests**: ten functions in `test_execution_ledger.py`: the pinned digest text, the
  verifier accepting what the service writes, naming an edited or removed event, exposing a
  rewritten or truncated chain only against an anchor, anchoring (window, batches, no payload),
  the window after a failed publication, the line format and its damage, the sinks and a mistyped
  setting, the verify command's output and exit status, and the daemon's configuration.
- **Guard**: M-LED-14 to M-LED-36 (the digest text, the verifier's three checks, the anchor
  comparison, the window and its boundary, the batching, the sinks, the line parser, the
  daemon's loop, settings and supervisord program, and the verify command); all are killed.
- **What it does not do**: it cannot keep the anchors out of an administrator's reach. The sink
  must be a log pipeline or a volume the database's administrators cannot rewrite, and an
  alteration made before the next cycle (or to an event whose transaction stays open for longer
  than the overlap) is not covered yet. An erased account removes its epochs, so its anchors
  show as `epoch_missing`; compare with the erasure receipts. Nothing prunes the anchor
  stream, so its volume grows with activity (one line of about 200 bytes per active epoch per
  cycle; raise the interval to lower it).

## Isolation gap (closed on 2026-12-12)

### GAP-10: a foreign id answered 403 and confirmed that it exists (closed)

- **Where it was**: the ownership checks of runs (`RunService._assert_owner`, its assistant
  check at admission and `NativeExecutionService.assert_assistant_access`), threads
  (`ThreadService._assert_owner`), messages (`MessageService._assert_thread_owner` and
  `_assert_message_owner`), assistants (`AssistantService._assert_owner`, which also guards
  sharing, and the MCP registration check) and files (`FileService._assert_owner` in the
  services package and the signing route `generate_signed_url`) answered 403 for another
  tenant's id and 404 for a missing one. The inference route looked a run up before it looked at
  the caller's key, so a caller with no key at all could tell a run that exists (401) from one
  that does not (404). Training jobs, lineage reads and usage summaries already answered 404, and
  the docstring of the services `FileService._assert_owner` promised it.
- **Impact**: with an id (ids appear in URLs, logs, shared links and the SDK) anyone could tell
  another tenant's real resource from an id that was never issued, which makes the other gaps
  cheaper to aim. No content was exposed.
- **Resolution**: someone who cannot see a resource gets the answer for a missing one, the same
  status and the same words, on every read, change and use of a run, a thread, a message, an
  assistant (also to share it, unshare it and configure its MCP tools) and a file (also to mint
  a link): `Run not found`, `Thread not found`, `Message not found`, `Assistant not found`,
  `File not found`. Someone who can already see the resource is told the truth: a participant
  of a thread who changes or deletes it, reads or writes its messages or asks for a run in it,
  and a user an assistant is shared with who changes, deletes, shares or configures it, get 403,
  and nobody else does. The services file service reads every file through one helper
  (`_owned_by`) that returns nothing for a missing and for a foreign record alike, so each method
  answers its own "missing" way, and Core's signing route does the same. The inference route
  authenticates first and then answers `Run not found` for any run that is not the caller's; its
  other 403s (a thread or an assistant that does not match the run) stay, because the caller
  owns the run. Sharing and unsharing check the assistant and the caller's ownership before they
  look up the user to share with, so only an owner learns whether that user exists. The owner's
  path no longer reads the association table.
- **Regression tests**: eleven test functions (13 cases) in `test_iam.py`, `test_runs.py`,
  `test_conversation.py`, `test_assistants.py` and `test_knowledge.py`, built on `answer()` in
  `invariant_support.py`, which returns the status and the words of a call with the ids that
  were asked about blanked, so a stranger's answer and a missing id's are compared whole: every
  service, every run route, the signing route, the sharing calls and the inference route (also
  with no key and with a malformed one). Each of them fails on the code before the fix.
- **Guard**: M-IAM-28 to M-IAM-43 (a 403 for a stranger in each family of checks, a participant
  or a shared user told 404, the target user looked up before the owner check, the file helper
  and the signing route raising 403, the inference route answering 403 and looking the run up
  before it authenticates); all are killed. Twelve older mutants whose lines moved were
  rewritten (M-CNV-01, M-CNV-04, M-CNV-05, M-CNV-14, M-AGT-01, M-KNW-01, M-KNW-10 to M-KNW-12,
  M-KNW-14, M-KNW-15 and M-PI10-01); M-KNW-15 now guards the owner check of the services soft
  delete, because the order of the two checks that it used to guard cannot differ any more.
- **What it does not do**: some answers stay 403 on purpose because they say nothing about an
  id: a non-administrator who names another user's id (refused before the user is looked up),
  the administrator-only routes, the signature check of a signed link or a sandbox token, the
  key-type check on a caller's own registrations, and the inference route's thread and
  assistant checks against a run the caller owns. Naming a user as a participant of a thread,
  or as the one to share an assistant with, still tells the owner whether that user id exists,
  because that is the operation itself; user ids are random and only an owner can reach it. The
  manual scripts under `apps/core/tests/integration` still accept 403 or 404 and need a live
  stack, so they were not run; only their labels changed.
- **Effect on clients**: a call that names another tenant's run, thread, message, assistant or
  file fails with 404, the status the SDK already handles for a missing resource, instead of
  403. A thread participant and a user an assistant is shared with are still told 403 when they
  try to change what they can see. A caller without a valid key gets 401 from the inference
  route for any run id. Core's images pick up the file part of the fix (the services package)
  with the next release of `projectdavid-services`; until then their file routes keep answering
  403 for another tenant's file, except the signing route, which Core decides itself.

## Error text gap (closed on 2026-12-12)

### GAP-18: Core sent and stored the text of the exceptions it caught (closed)

- **Where it was**: a scan of the source (`tests/invariants/error_text_scan.py`, which reads every
  handler that does not know what failed) found 63 statements in 36 files that put the text of
  the exception they caught where a caller reads it. The 20 sites first registered built an
  `HTTPException` detail: `api_key_router` (4), `inference_router` (3), `runs_router` (1),
  `tools_router` (7), `actions_service` (1) and the training `dataset_service` (4). The run
  engine stored `str(exception)` in `Run.last_error`, which every reader of the run sees, at the
  stream failure and at its outer exception guard (2 sites), and streamed the text in error
  frames (`Stream failure: ...` in the orchestrator, `Stream error: ...` in eight of its
  workers, `DeepSeek SDK error: ...` in the DeepSeek inference worker and `[vLLM stream error:
  ...]` in the vLLM raw stream client). The mixins of the engine (code interpreter, shell, web
  search, scratchpad, device inventory, file search, platform and consumer tool handlers,
  delegation: 15 statements), the shell command client, the unreferenced `PlatformToolService`,
  the sandbox's code execution service, the lifecycle reconciler, both Samba clients and the
  training worker and job service returned the text as the result of a tool, a frame, a finding
  or a stored field. `McpToolExecutor.failure_result` did the same in a helper that the scan
  does not follow; it was found by reading. The scan first read only the handlers of
  `Exception`; the convergence pass over the fix showed that a handler of `RuntimeError` or
  `OSError` is as blind, because those classes carry whatever was wrapped in them, and widened it
  to every handler that is not one of the validation classes. That found three more statements:
  the search tool (and the unreferenced `SearxNGService`) told its caller the internal address of
  the search service and the transport's own error, and the training disk check reported the
  system error as its reason.
- **Impact**: database errors, hosts, credentials and other callers' identifiers reached the
  client, its stream, the run record and the model that read a tool's result. Besides the leak,
  `Run.last_error` is `VARCHAR(256)` in the ORM and in the baseline migration: on MySQL in strict
  mode (the default of the `mysql:8.0` image) a longer exception text failed the
  `update_run_fields` write, and the `update_run_status(failed)` call that followed it in the
  same block was never made, so the run stayed `in_progress` and its thread kept answering 409.
  The suite's SQLite does not enforce the width, so no test saw it.
- **Resolution**: each of the 63 statements says fixed words, and the exception goes to the
  server log with its traceback and the id of the run or the name of the operation. The words
  and the helpers are in `utilities/safe_errors.py`: `internal_error` logs and returns the
  `HTTPException`, and `RUN_FAILED`, `STREAM_FAILED`, `TOOL_FAILED` and `JOB_FAILED` are the
  texts of the engine, the streams, the tools and the training jobs; every route also says what
  failed (`Failed to create API key.`, `Web browsing failed.`, `Provider setup failed.`).
  Words that the product wrote for the caller are kept: a `SafeError`, or an `HTTPException`
  with a text, passes through `public_text`, which returns its words and replaces the text of
  every other exception, so a research failure (no citations, a missed synthesis deadline), a
  delegation abort, a refused tool request and a dataset validation message still tell the
  caller what to change. The engine stores `RUN_FAILED` (or the authored reason, cut to the 256
  characters of the column) in `last_error` and streams `STREAM_FAILED` (or the authored
  reason: after `Stream failure: ` when the provider's stream failed, alone from the guard
  around the conversation). It fails a run in three places, the handler of a failed provider
  stream, that guard (where most research failures arrive) and the turn limit (which writes
  `Maximum conversation turns exceeded` and, in `incomplete_details`, the limit), and always
  through `fail_run`, which writes the reason and then moves the run to `failed` in a second,
  independent step and never raises, so a reason that cannot be stored no longer leaves a run
  `in_progress` and a transition that is refused still lets the stream tell that the run
  stopped. An MCP tool that fails tells the model its exception class and nothing else, both
  Samba clients list the class of a failed connection attempt, and the search tool says
  `Could not reach the search service`. The training application ships alone in its image
  (`apps/core/docker/training` copies `src/api/training` only), so it has its own copy of the
  helper, and a proof pins that it imports nothing from the API package. Training jobs and
  datasets store `JOB_FAILED` or a validation message written for the owner (a dataset file that
  is not UTF-8 now says so).
- **Regression tests**: `test_structure.py::test_no_catch_all_handler_sends_the_text_of_the_exception_it_caught`
  (the scan: 63 statements before, none now; `test_harness.py` pins what it finds, 19 shapes of
  statement and 6 classes of handler, and what it leaves alone, 15 shapes and 10 classes),
  `test_the_training_application_imports_nothing_from_the_api_package`, and eighteen functions in
  `test_error_text.py` that drive the real code with an exception
  whose text holds a database URL, a host and a credential, and compare the answers to two
  different exceptions so a fixed answer is told from a leaked one: the engine's failed provider
  stream, an unexpected failure of the engine, its turn limit, a reason that cannot be stored
  (the run still fails) and a transition that is refused (the stream still tells it), each
  through the three places where the engine fails a run, the words planned for a caller (kept
  at the stream handler and at the guard around the conversation, and cut to the column) and
  what `public_text` lets through, the log (text, traceback and run id), the API key routes
  (4), the tool routes (7), the run list, the action creation, the inference route (stateless
  and provider setup), the training services (dataset delete, job enqueue), dataset
  preparation (its owner reads only words written for them), the MCP failure result, the
  search tool and the disk check. The scan and seventeen of the eighteen proofs fail on the
  code before the fix; the image boundary test and the turn-limit proof pass on both, the
  first because it guards the design of the fix and the second because it pins what the fix
  kept.
- **Guard**: M-ARC03-08 to M-ARC03-47 (40 mutants: a fixed text turned back into the text of
  the exception on each path above, the log dropped (at the stream handler and at the guard
  around the conversation), the `failed` transition made to depend on the reason's write or to
  escape the engine when it is refused, the turn limit that never fails the run or loses its
  details, the guard around the conversation that tells the fixed text where the product wrote
  words, the cut to 256 characters removed, `public_text` returning every text or
  dropping the authored ones, and the training image importing from the API package); all are
  killed.
- **What it does not do**: the scan accepts a handler that catches only classes whose text the
  code writes for the caller, or that describes the caller's own input (`ValueError`,
  `KeyError`, `SyntaxError`, `JSONDecodeError`, `ValidationError`, `UsageValidationError`,
  `SafeError`, `HTTPException`; every other class is scanned, a new one needs a review of what
  raises it before it joins the list), and does not follow an exception that is handed to a
  helper other than `public_text`, `internal_error` and `fail_run`; the MCP failure result is
  such a helper and has its own proof, and a new one would need one. An exception that a handler
  wraps in an error of a class that is not public (`raise RuntimeError(f"...{e}")`) passes the
  scan, because whichever handler finally answers is scanned in turn, unless that handler is one
  of the accepted classes. Error text that is not an exception's, such as a string a provider
  returns in its reply, is out of its reach.
- **Effect on clients**: the text of a provider or SDK error (a rejected key, an unknown model,
  a quota) no longer reaches the caller of an inference stream. The frame says `Stream error:
  the run was stopped by an internal error. The details are in the server log.`, the run's
  `last_error` says `The run failed because of an internal error. The details are in the server
  log.`, and an operator finds the cause in the log by the run id. A caller who brought their
  own provider key sees only that frame when the provider refuses the key; letting such messages
  through is the maintainer's choice (the texts are `STREAM_FAILED` and `RUN_FAILED`, and the
  workers' frames use them). A tool that fails unexpectedly tells the model and the user `The
  tool failed because of an internal error.` The Samba client part of the fix (the services
  package) reaches Core's images with the next release of `projectdavid-services`.

## Run completion gap (closed on 2026-12-13)

### GAP-19: a model turn that said nothing completed the run (closed)

- **Where it was**: the engine keeps a turn in two parts. `OrchestratorCore._update_stream_state`
  sends the reasoning text to a buffer of its own and puts only a `<think>` tag into the text
  that is saved. The DeepSeek and default workers saved that text, the Qwen worker saved the
  visible reply alone, and all three completed the run whatever the turn held. The finish reason
  is checked only for research roles, and the engine's loop completes any turn without tool
  calls. Found while reading a run that completed in nine seconds with `<think></think>` as the
  agent's message.
- **Impact**: a turn that streamed reasoning and then stopped (or reached its token limit) was
  saved as `<think></think>`, which the next prompt carries in the thread's history, and the run
  was set to `completed` and sent its `complete` frame. The status and `last_error` said
  nothing was wrong; the client was left with an empty reply. A stream with nothing in it
  completed the run the same way, and a reply of white space was saved as a blank message. The
  Qwen worker, which saves only the visible reply, saved nothing and completed the run all the
  same.
- **Resolution**: the three workers that save what a model said ask `_flag_empty_turn` when
  their stream has ended, with the text that a reader can read (the `content` of the turn, not
  its reasoning or its plan) and the tool calls they parsed. A turn with neither saves nothing,
  writes no status and sends no `complete` frame, so nothing reaches the thread or its
  history. The engine asks the model once more (`LOST_REPLY_RETRIES = 1`: a turn of the same
  run, in the same context, and it counts against the turn limit) and, when that turn is empty
  too, raises `SafeError(EMPTY_REPLY)`: the guard around the conversation (GAP-18) stores the
  words in `last_error`, moves the run to `failed` and streams them in the error frame. A turn
  that gave something earns the next empty one its own second try. A turn with a reply or a
  tool call is saved and ends as it did, and a research role stays with the research branch of
  the engine. The log line `EMPTY_TURN` names the run, the model and why the provider stopped
  (`length` is a model that ran out of tokens while it was thinking).
- **Regression tests**: eight functions in `test_run_completion.py` (24 cases): the three real
  workers over a turn of reasoning only, one with nothing in it, one of white space and one of
  a plan (nothing saved, no status written, no `complete` frame), over a turn with a reply and
  over a turn with only a tool call (both end as before), the research role left to the engine,
  and the engine over the real database (asked once more and then failed in fixed words,
  completed by a second try that answers, a second try for each turn, the second empty turn
  after a tool round). Eighteen of the 24 cases fail on the code before the fix; the six that
  pin what a turn with a reply or a tool call did before pass on both.
- **Guard**: M-PI13-01 to M-PI13-21 (21 mutants: white space taken for a reply, a tool call
  taken for an empty turn, the research exemption dropped, a flag that the engine never gets,
  no second try or two, the second empty turn completing the run, a second try spent once per
  run, a flag that outlives its turn, and in each of the three workers the save, the status
  write and the `complete` frame of an empty turn and the wrapper taken for a reply); all are
  killed.
- **What it did not do**: the Llama, Hermes, GPT-OSS, Ollama and vLLM workers save only the
  visible reply, so they never saved the wrapper, but a turn with nothing in it still completed
  the run there, and the NVIDIA and ServiceNow workers were unchanged. All of them flag such a turn
  since 2026-12-23 (GAP-93). A model that stops after reasoning on every turn costs two
  provider calls before its run fails. Whether the consumer shows the fixed words of the error
  frame or its own text is the consumer's choice.

## Execution sandbox gaps (GAP-20 to GAP-25 closed on 2026-12-14)

The context `sandbox` (specs/013-execution-sandbox) came from a story, not from the baseline: it
asked for a hardened, multi-tenant sandbox for the Code Interpreter and forbade replacing
production before acceptance. The first version of the work therefore kept the default and left
GAP-21 to GAP-24 open by decision; the maintainer then decided that this made no sense and asked
for the optimal gVisor sandbox as the default, so all six are closed. Every number below was
measured on one scratch virtual machine (a Firecracker guest with 4 vCPU and no `/dev/kvm`) with
Firejail 0.9.72 and gVisor release 20261207.4, and on a GitHub-hosted runner where it says so;
what production runs was not checked. The exploit-level detail of the probes is not kept here.

### GAP-20: the Firejail command line could not start any code (closed)

- **Where it was**: `isolation/legacy.py::firejail_options` (until 2026-12-14 the list lived in
  the handler) put a bare `--net` and a bare `--env=PYTHONPATH` on the command line.
- **Impact**: Firejail 0.9.72 rejects both ("invalid --net command line option", "invalid --env
  setting") and starts nothing, so an installation that turned Firejail on could not run an
  execution. Installations that ran code were the ones that turned it off, which is what the
  generated configuration did (GAP-21, closed below): there the code ran with no sandbox.
- **Resolution**: the options are `--net=none` and no `--env`; `FirejailRuntime.preflight` runs the
  real argument list once when the service starts, and a Firejail that rejects it (or is missing)
  records the sandbox as failed, which refuses every execution in fixed words and never falls
  back to a weaker runtime (INV-SBX-02).
- **Regression tests**: three functions in `test_sandbox.py` (the option forms, the start-up
  check, the checked list on the real launch), plus the Firejail probes of
  `apps/core/tests/sandbox_isolation`, which run the real binary.
- **Guard**: M-SBX08-01 to M-SBX08-06 (the bare option back, the capabilities kept, no seccomp
  filter, a rejecting Firejail passing the check, a check that does not run the real options, the
  code started without Firejail); all are killed.
- **What it does not do**: it makes Firejail start; it does not make it a tenant boundary, which
  is why Firejail now runs only behind the acknowledgement (GAP-22).

### GAP-25: code could leave a workspace that nothing could remove (closed)

- **Where it was**: `shutil.rmtree` in the handler, in both sweepers and in the erasure drain.
- **Impact**: code controls the tree it leaves: a directory with no permission bits, a tree deeper
  than the interpreter's recursion limit. `rmtree` fails on both; the handler swallowed that and
  left the files, the idle sweeper raised and stopped sweeping, and the erasure drain, which must
  prove that an account's files are gone, depended on the same call.
- **Resolution**: `workspace.remove_tree` works on file descriptors without recursion, makes an
  unreadable directory accessible before it descends, unlinks a link without following it and
  returns whether the tree is gone; the handler logs a removal that fails, the sweepers count
  only removals that succeeded, and erasure is refused (`DrainBlocked`) while a workspace of the
  account is still there.
- **Regression tests**: six functions in `test_sandbox.py` (a hostile tree, a link in place of a
  workspace, a removal that fails, the sweepers, the drain, a whole execution).
- **Guard**: M-SBX07-01 to M-SBX07-08; all are killed.

### GAP-21 to GAP-24: the legacy runtimes and the generated configuration (closed)

- **Where they were**: the `.env` examples, the CLI defaults and the orchestration tooling
  generated `DISABLE_FIREJAIL=true`, which the sandbox read as the runtime `none` (GAP-21); with
  the variable unset the runtime was Firejail, as used here (GAP-22, GAP-23); and neither had a
  limit (GAP-24).
- **Impact**: under `none` the code ran as the sandbox service, with no filesystem, process or
  credential boundary between it, the service and the other tenants that share the container.
  `none` and Firejail, as it is used here, ran the code of every tenant as the same user over the
  same filesystem view and the same scratch directories: one tenant's code reached another
  tenant's workspace (measured with the Firejail arguments repaired), and saw the container's
  files and processes. Neither started with a limit, so one tenant's loop could starve the
  others. Whether production set that variable was not verified.
- **Resolution** (2026-12-14, on the maintainer's decision that gVisor becomes the default):
  - gVisor is the default runtime: with `SANDBOX_RUNTIME` unset or blank the sandbox selects it,
    whatever `DISABLE_FIREJAIL` or the operating system say. All three `.env` examples, the CLI
    defaults and the orchestration defaults name `SANDBOX_RUNTIME=gvisor`, and the sandbox image
    installs the pinned, digest-checked `runsc` by default (`INSTALL_GVISOR=true`).
  - `none` and Firejail do not separate tenants or hide the host, so they are refused (the
    service records a failed start-up and every execution is refused in fixed words) unless
    `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` holds its full sentence, which no generated file
    contains; they log `UNSAFE SANDBOX` at start-up and for every execution. `DISABLE_FIREJAIL`
    chooses nothing for the Code Interpreter any more, and the start-up log says so.
  - Every runtime starts from the hardened limits (wall 300 s, CPU 300 s, memory 1 GiB, 256
    processes, 256 MiB per file, 1024 open files, 256 MiB of `/tmp`, 1 GiB of workspace, 16 MiB
    of output; `LEGACY_LIMITS` no longer exists), all of them settable; the limits that a runtime
    cannot enforce itself are named at start-up.
  - A host that cannot run gVisor refuses executions and the doctor says why; there is no
    fallback. The deployer's steps and the rollback are in
    [../013-execution-sandbox/migration-plan.md](../013-execution-sandbox/migration-plan.md).
  - The default was run in the real image, which found two things that the code alone did not:
    Docker's default AppArmor profile (`deny mount`) and its seccomp filter each stop runsc inside
    the sandbox container, and a host that restricts user namespaces (Ubuntu 24.04's default)
    refuses them to an unconfined container. The compose files therefore also set
    `apparmor:unconfined`, the repository ships an AppArmor profile that allows runsc, and
    nothing else, to create user namespaces (installing it is the narrow alternative to switching
    the restriction off for the host), and the doctor names whichever of the three applies. The
    image job of the workflow `sandbox-isolation` runs the start-up check and the gVisor probes
    in the image under those settings, and checks that without the profile it refuses.
- **Regression tests**: seven functions in `test_sandbox.py` for GAP-21 (the selection table,
  the default, the retired switch, the generated configuration, the image, the compose
  privileges, the AppArmor profile), three each for GAP-22 and GAP-23 (the declared guarantees of every selectable
  runtime, the acknowledgement, the log lines, the refusal of every execution) and three for
  GAP-24 (the limits of every runtime, the operator's override, the report of what is not
  enforced), plus the real-runtime probes, including the one that shows that the default limits
  reach Firejail and gVisor.
- **Guard**: M-SBX02-01 to M-SBX02-03 and M-SBX02-10 to M-SBX02-13 (the choice, the default, the
  acknowledgement, the handler without a runtime), M-SBX04-06 to M-SBX04-09 (the list of unsafe
  runtimes, the unsafe flag, the two log lines), M-SBX05-09 and M-SBX05-10 (limits per runtime) and
  M-SBX09-01 to M-SBX09-11 (the generated configuration, the acknowledgement never generated, the
  image, the digest check, the compose privileges, the AppArmor profile); all are killed.
- **What it does not do**: it does not make `none` or Firejail safe, only unreachable without a
  sentence that says so. It does not touch the computer shell (`shell_session.py`), which runs its
  commands behind its own Firejail call and still reads `DISABLE_FIREJAIL`; that surface is not
  behind the seam (follow-up T019 in the sandbox tasks), and its network filter was read from
  configuration only and not tested; it is the subject of a separate note to the maintainer. It
  does not say what production runs or whether the production host can run rootless gVisor as the
  image is composed (T021): the real-image run covers an x86_64 Ubuntu 24.04 runner, not aarch64,
  SELinux hosts, rootless Docker or Docker Desktop (T023), and the container is still wider than
  gVisor needs because the computer shell shares it (T024).

## Agent configuration gap (closed on 2026-12-14)

### GAP-26: the Playground assistant started with a token cap that a thinking model spends (closed)

- **Where it was**: `assistants_service.py::bootstrap_playground_assistant` created the protected
  Playground row with `max_tokens=None`. SQLAlchemy replaces a plain `None` with the column's
  default on INSERT (`models.py`: `default=2048, server_default="2048"`), so the stored value was
  2048 and not NULL. `create_assistant` already stored an explicit Auto as SQL NULL (`null()`),
  which is how the trap was known; the bootstrap path had not been given the same treatment.
- **Impact**: the DeepSeek and Qwen workers send the stored cap as `max_tokens` and send none when
  the value is NULL. The cap counts the hidden reasoning of a thinking model, so a prompt that
  made the model think for long ended its turn with the finish reason `length` and nothing to
  read. Core's log of 2026-12-14 (seven runs, eleven model calls) shows `max_tokens=2048` on all
  eleven, `length` on nine, and no visible text on seven of those nine: the engine asked once
  more (PI-13), the second turn was empty too, and three runs failed; two answers that the cap
  had cut off were saved and completed. That the tokens went on hidden reasoning is inferred:
  Core logs no token counts, so the stored value, the finish reasons and the request parameter
  are what the log shows. An assistant created before the fix keeps its stored 2048.
- **Resolution**: the bootstrap creates the row with `max_tokens=null()`, so a new Playground
  assistant starts on Auto: no cap is sent and the provider's own limit applies. The owner can
  still set a cap and clear it through the protected key. It changes new rows only; no data
  migration was made, and whether to move the stored rows is a decision for the maintainer
  ([004 tasks](../004-agent-configuration/tasks.md), T009).
- **Regression tests**: two functions in `test_assistants.py`: a bootstrapped assistant is stored
  as NULL and read back as Auto, and a second bootstrap changes nothing (it fails on the code from
  before the fix, where the stored value is 2048); an explicit Auto is stored as NULL, a cap that
  the owner sets is kept, and the protected key can set a cap and go back to Auto (passes on both).
- **Guard**: M-AGT-06 (the bootstrap passes a plain `None` again) and M-AGT-07 (`create_assistant`
  stops guarding an explicit Auto); both are killed.
- **What it does not do**: it does not rescue a run whose owner chose a cap that is too small for
  the model's reasoning: that run still ends in the failed run of PI-13, and the log line
  `EMPTY_TURN` says why. The Bedrock managed Qwen worker keeps its own default for an assistant on
  Auto (`min(2048, the model's completion cap)`). Two changes that were proposed with this one
  are not part of it, because the maintainer has not approved them: no second identical request
  when the finish reason is `length`, and an error text that names the cap.

## Agent harness gaps (closed on 2026-12-15)

The request "Project David Agent Harness" asked first for an investigation: which of twelve
capabilities the loop already has, and which are absent. The classification, with the source and a
command for each, is in [../014-agent-harness/research.md](../014-agent-harness/research.md);
these are the four things it found missing, all for a Run whose Assistant has Agent Mode on
(`Assistant.agent_mode`, copied onto the Run). Ordinary chat is unchanged on purpose. None of the
four is a leak between tenants: they are the evidence, ownership and ending of the one kind of Run
that loops longest and calls tools with side effects.

### GAP-27: an agent run left no record of its steps (closed)

- **Where it was**: `OrchestratorCore.process_conversation`, `ActionService` and
  `NativeExecutionService` wrote the Run and its Actions, and the execution ledger got events for
  research delegation only. `Action.turn_index` existed and was never written (every Action said
  turn 0).
- **Impact**: after a crash, a cancellation or a dispute, what an agent run did could be read only
  from its Action rows and its thread. Nothing committed to the state of the thread at a turn
  boundary, so nothing could show that a row had been removed or reordered, and the hash chain
  that exists to make evidence verifiable was empty for the Runs that run longest.
- **Resolution**: a session opens an attempt (a ledger epoch) and one actor for the Run; hooks in
  the Action service write an event when an Action begins and when it reaches a terminal status,
  in the Action's own transaction (an Action that a client completes is recorded like one that a
  handler completes, once); the engine records the start of each turn and each turn boundary, and
  a boundary is a checkpoint event with an identifier and a SHA-256 over the identities, roles and
  order of the thread's rows since the previous checkpoint and over the turn's Actions. Every
  Action carries the turn that asked for it. No table or column was added, and no event holds a
  prompt, a tool argument, a tool output or the text of an error (INV-HRN-10).
- **Regression tests**: five functions in `test_agent_harness.py` (the record is in order, the
  events form a verifiable chain, an Action and its event are one transaction, a checkpoint
  recomputes true, and stops verifying when a row it covers is removed or changed); a known-answer
  test pins the canonical form.
- **Guard**: M-HRN03-01 to M-HRN03-10 and M-HRN04-01 to M-HRN04-12.
- **What it does not do**: a checkpoint commits to identities and order, not to content, so it
  shows a removed, added, reordered or renamed row and not a message whose text was edited in
  place (the thread's own rules govern that, INV-CNV-04); nothing is restored from it; and ordinary
  chat records nothing more than it did.

### GAP-28: nothing owned a Run that was executing (closed)

- **Where it was**: the engine set `in_progress` and went on; it took no lease, kept no
  heartbeat and carried no generation. The lifecycle reconciler repairs only what is already
  terminal (inactivity is not proof of abandonment, PI-05) and the purge daemon never touches an
  `in_progress` Run.
- **Impact**: an owner could start the stream of a Run again while it was still executing and two
  streams would execute it, each calling the model and the tools, so a tool with a side effect
  ran twice. A
  worker that died left its Run `in_progress` and its Actions open for ever. A worker that was
  slow, not dead, could write to a Run that another worker had taken over.
- **Resolution**: the newest attempt of an Agent Mode Run is its lease and its number is the
  generation. A worker renews `last_seen_at` on it while it works; a second call is refused in
  fixed words while it is held; a Run that was handed to a client is continued in the same attempt;
  a lease that nobody renewed for the stall window is taken over by a new attempt. Every write of
  the engine to the Run or to an Action carries its attempt and is refused, under the attempt's row
  lock, once a newer attempt exists. What a lost worker left open is closed as an unknown outcome,
  the model is told once, and no tool runs again. A Run that nobody continues is failed with the
  reason code `worker_lost` by the recovery program (a dry run unless `--apply`).
- **Regression tests**: six functions in `test_agent_harness.py` (the lease keeps the Run to one
  worker, goes stale and is taken over, an old generation can no longer write the Run, every engine
  write carries its attempt, an engine that was taken over stops without touching the Run, and what
  a lost worker left open is closed unknown and never run again).
- **Guard**: M-HRN08-01 to M-HRN08-28 and M-HRN09-01 to M-HRN09-11.
- **What it does not do**: recovery is at most once. Exactly-once for a tool with an external
  effect needs an idempotency key that the tool honours, and MCP defines none. The refusal of an
  old generation and the order of the writes are proved on SQLite; that they are linearisable on
  MySQL (row locks) was read, not run, until 2026-12-22, when a MySQL server showed that they were
  not (GAP-73, GAP-74); since then the suite runs it on one (T043). The stall window (120 s) and the heartbeat (15 s) were not
  measured against production latencies. Nothing schedules the recovery program.

### GAP-29: a failed or cancelled Run left its Actions and its attempt open (closed)

- **Where it was**: `RunService._transition_with_artifact_recovery`, the one function that applies
  every status change, wrote the Run's status and clocks and nothing else.
- **Impact**: an Action whose tool had begun when the Run failed or was cancelled kept its
  `pending` or `processing` status for ever, so a client that lists the Run's Actions waited for a
  result that nobody would write, and the ledger did not say how the Run ended. Where a Run had an
  attempt, the engine that owned it ended the attempt in a later transaction, which is lost when
  the process dies in between.
- **Resolution**: the function calls the harness inside the caller's transaction: it locks the
  Run's open Actions, closes them (cancelled for a cancelled Run, failed with the reason code
  `outcome_unknown` otherwise), writes the outcome event with its reason code, retires the actor
  and completes the attempt, so whichever process ends the Run (the engine, the owner's cancel from
  another process, the recovery program) ends all of it together (PI-15). A failure of the ledger
  leaves the Run in its old status. An Action that still waits for its client is kept by a
  `completed` Run, as the lifecycle always did.
- **Regression tests**: four functions in `test_agent_harness.py`.
- **Guard**: M-HRN05-01 to M-HRN05-04, M-HRN05-07 to M-HRN05-11, M-HRN06-01 to M-HRN06-05 and
  M-PI15-01 to M-PI15-06.
- **What it does not do**: it applies to Agent Mode Runs. An ordinary Run that fails still leaves
  its Actions as they were.

### GAP-30: the turn budget restarted at every call (closed)

- **Where it was**: the engine writes the turn it reached to the Run (`current_turn`) and reads it
  back at the start of the next call through the read model of `projectdavid_common`
  (`schemas/runs_schema.Run`), which does not declare the field, so the value that came back was
  always 0.
- **Impact**: every call of the same Run counted from zero and got the whole budget. A Run that
  hands a tool to its client after every turn, which is the usual loop of an agent whose tools run
  in the client, never reached its limit however many calls it made. The Assistant's own
  `max_turns` is read by the research workers only, so the engine's 200 is the one budget.
- **Resolution**: for an Agent Mode Run the session reads `current_turn` from the Run row and the
  engine starts its counter from it, so the turns of every call count against the budget.
- **Regression tests**: `test_the_turn_budget_belongs_to_the_run_and_not_to_the_call`.
- **Guard**: M-HRN05-05 and M-HRN05-06.
- **What it does not do**: ordinary chat kept its counting until 2026-12-27, when `current_turn`
  was put on the Run read models (INV-RUN-20, T018 of
  [014 tasks](../014-agent-harness/tasks.md)); `Assistant.max_turns` stays advisory (T017).

## Execution authority gaps (closed on 2026-12-16)

The request "Agent Execution Security and Authorisation" asked first for an investigation: which
authentication and authorisation controls exist, where the sensitive execution and trust
boundaries are, and which controls are genuinely absent, "distinguishing existing verified
functionality from genuine architectural gaps before proposing implementation". The classification
of twenty-six controls and boundaries, with the source and a command for each, is in
[../015-execution-authority/research.md](../015-execution-authority/research.md). Most were
sound. Five had no proof until now (the closed list of open routes, the walk of the tenant rule
over every route, the gate for consumer and MCP functions, the contents and reach of the
standalone sandbox token, and the webhook fields that nothing reads) and have INV-AUT-08, the walk
of INV-IAM-08, INV-AUT-09, INV-AUT-12 and INV-AUT-19. What follows are the fourteen edges where a
control failed: six found by the investigation and eight that it had listed for the maintainer
and that were then fixed in the same pull request. None of them needs a table, a column, a status,
a process or a dependency, and a plain chat turn issues the same number of SQL statements before
and after (measured). Three product decisions with no single right answer were built in the
safest form that keeps existing behaviour and named for the maintainer, whose review of 2026-12-17
accepted them as built (a read-only kind of key, the standalone sandbox token kept and bounded, a
share that carries the use and never the credential); the stale instruction files for agents,
first left alone, were corrected on the maintainer's decision (M10).

### GAP-31: the scratchpad and delegation tools ran without the Assistant declaring them (closed)

- **Where it was**: `ToolRoutingMixin.process_tool_calls` refuses a platform tool that the
  Assistant did not declare, and `_resolve_allowed_platform_tool_names` fails closed when the
  configuration cannot be read. The set it compared (`_PLATFORM_TOOL_NAMES`) held seven names and
  the dispatcher routes twelve: the three scratchpad tools and the two delegation tools reached
  their handlers with no declaration at all.
- **Impact**: a model could call them on an Assistant that had declared neither, and they ran even
  when the Assistant's configuration could not be loaded, the one case in which the gate exists to
  refuse everything. The dispatcher's own description said that a model cannot get a platform tool
  its Assistant did not declare. What the delegation tools spend is the caller's own account.
- **Resolution**: `services/tool_authority.py` holds the one registry (`ROUTED_TOOL_NAMES`, derived
  from the platform's tool definitions plus the five orchestration names) and the one decision
  (`authorised_tool_names`). The dispatcher's gate and the MCP alias check read them, and the
  dispatcher's own branches are proved equal to the registry, so a handler cannot be added without
  being gated. A platform tool type authorises the functions it provides, a function definition
  authorises only the scratchpad and delegation tools (the platform's own ephemeral Assistants
  declare them that way), and an Assistant whose declaration cannot be read authorises nothing.
- **Regression tests**: four functions in `test_execution_authority.py` (a model cannot run a
  platform tool its Assistant did not declare, a declared type authorises exactly the functions it
  provides, a function declaration authorises only the orchestration tools, and the dispatcher,
  the gate and the tool lists agree on one set of names).
- **Guard**: M-AUT01-01 to M-AUT01-07 and M-AUT02-01 to M-AUT02-03.
- **What it does not do**: it does not reserve the five orchestration names for tenants: a function
  with one of those names that a tenant declares is authorised and routed to the platform's
  handler instead of to the client (M4). `delegate_engineer_task`, which an Assistant can declare,
  is still routed to a handler that was backed out in February 2026 (M6).

### GAP-32: a client could write the engine's own bookkeeping into a Run (closed)

- **Where it was**: a Run's metadata is a field that the client fills when it creates or changes a
  Run (`POST /v1/runs`, `PUT /v1/runs/{run_id}/metadata`, `PATCH /v1/runs/{run_id}/fields`, all
  through `RunService`). The engine keeps its own bookkeeping in the same field and read it back as
  fact: the user a delegation acts for, the scratchpad shared with the parent Run, the place of a
  Run in a delegation tree and the model a delegation uses. Every worker took the user it acts as
  from that field before the Run's own owner. The flag that tells the engine's writes from a
  client's (`trusted_metadata` of `NativeExecutionService.create_run`) existed and was never passed
  on.
- **Impact**: the one place where an identity was taken from a field that the caller writes: a
  client that wrote the key could make the engine create Assistants, threads, messages and Runs in
  another account's name. The lineage that a delegation records was a field that a client could
  set as well.
- **Resolution**: `services/run_metadata_policy.py` lists the six engine-owned keys. The Run
  service refuses a create, a metadata replacement or a field patch that carries a caller and names
  one (422, naming the key) before anything changes, unless the engine marks its own write as
  trusted, which the native execution service now does; every worker takes the acting user from
  the owner of the Run and no code reads the owner out of the metadata.
- **Regression tests**: three functions in `test_execution_authority.py` (a client cannot write the
  engine's bookkeeping into a Run, the three Run routes refuse a reserved key before anything
  changes, and the engine takes the owner of a Run from the Run row only).
- **Guard**: M-AUT03-01 to M-AUT03-11 and M-AUT04-01 to M-AUT04-03.
- **What it does not do**: a Run written before the change keeps its metadata. The engine no longer
  reads an owner out of it, but it still reads `scratch_pad_thread` (bounded by the scratchpad's
  owner check, INV-CNV-09) and `delegated_model` (a model name for the owner's own child Run);
  whether to look for rows that carry a reserved key is the maintainer's (M5). `current_turn` stays
  among the fields that a Run's owner may patch (M9).

### GAP-33: the metadata of a Run chose where the server sent the prompt (closed)

- **Where it was**: `VLLMDefaultBaseWorker` and `OllamaDefaultBaseWorker` took the inference
  endpoint from a name in the request's metadata, then in the Run's metadata, before they consulted
  the registry of active deployments (`InferenceResolver.resolve_vllm_route`) or the configured
  server. The inference route never forwarded the request's copy; the Run's was written by the
  caller (GAP-32).
- **Impact**: these two workers use a plain HTTP client, outside the outbound network policy that
  guards every other destination a tenant can influence (principle VI), so a tenant that named a
  model with the prefix `vllm/` or `ollama/` (the prefix selects the worker, and a Run's model is
  any non-blank string) could point the server's request at a host of its choosing: a server-side
  request forgery reachable by any tenant, which the constitution's scale rates critical. What
  stands in front of Core and what Core's network can reach in a given deployment were not
  examined, and the gap was not exercised against a real server.
- **Resolution**: both workers ignore the request's and the Run's metadata for the endpoint. The
  vLLM worker resolves the registered route first, then the configured server, and refuses a model
  that needs a registered route and has none before any request is made
  (`MODEL_ROUTE_UNAVAILABLE`). An operator who relied on the override sets `VLLM_BASE_URL` or
  `OLLAMA_BASE_URL`, or registers the route; nothing in this repository used it (three integration
  scripts passed the key in a request, which the inference route never forwarded, and they no
  longer do).
- **Regression tests**: two functions in `test_execution_authority.py` (a Run's metadata cannot
  choose where the server sends the prompt, for both workers, and a scan finds no production code
  that reads an endpoint from metadata).
- **Guard**: M-AUT05-01 to M-AUT05-03.
- **What it does not do**: it does not put the registry's or the configuration's endpoint through
  the outbound policy. Both are the operator's: the registry rows are written by the platform's
  own deployment service, from a route that it computes, as the MCP allow-list is trusted
  configuration.

### GAP-34: updating an Assistant read back another tenant's vector store (closed)

- **Where it was**: `AssistantService.update_assistant` looked the stores that an update names up
  by id alone.
- **Impact**: the answer carried the store's record (owner, name, collection, configuration)
  whoever owned it. Nothing was persisted and file search checks the store's owner when it runs,
  so what leaked was the metadata of a store whose id the caller already knew.
- **Resolution**: the lookup filters on the caller's ownership, so a foreign id answers like a
  missing one.
- **Regression tests**: `test_an_assistant_update_never_reads_back_another_tenants_vector_store`.
- **Guard**: M-AUT06-01.
- **What it does not do**: an Assistant's tool configuration can still name a store that its owner
  does not own; file search checks the owner when it runs (INV-KNW-03, INV-KNW-04), so nothing of
  it is read. `VectorStoreDBService.attach_vector_store_to_assistant` has no owner check and no
  caller in Core (M6).

### GAP-35: the sandbox ticket signer had a default secret (closed)

- **Where it was**: `utilities/mint_computer_ticket.py` read `SANDBOX_AUTH_SECRET` when the module
  was imported and fell back to a default that the source published.
- **Impact**: a deployment that forgot the variable signed tickets that anyone could forge. Every
  other signer of the platform refuses to sign without its key (principle V).
- **Resolution**: the signer reads its secret when it mints and raises `TicketSigningUnavailable`
  when it is missing; `sandbox_auth_router.py` answers 500 in a fixed message and logs why. A scan
  proves that no production code reads a secret from the environment with a literal default.
- **Regression tests**: two functions in `test_execution_authority.py` (the signer refuses without
  its secret, and no production secret has a default value).
- **Guard**: M-AUT07-01 to M-AUT07-03.
- **What it does not do**: it inspects and rotates no deployed secret. The platform's generated
  configuration sets the variable (`__GENERATED__` in the `.env` examples), so a deployment made
  that way is unaffected.

### GAP-36: file search described a failing vector store to the model (closed)

- **Where it was**: `FileSearchMixin` collected one line per failing store, with the text of the
  exception, into the output that the model and the caller read.
- **Impact**: the text of a vector database failure can name the host or the port of the database:
  the leak that GAP-18 closed elsewhere, in one more place. It is a low gap because it needs a store
  that fails.
- **Resolution**: the line passes through the fixed-words filter (`public_text`), and the exception
  stays in the log.
- **Regression tests**: `test_a_vector_store_that_fails_is_not_described_in_what_file_search_returns`.
- **Guard**: M-ARC03-48.
- **What it does not do**: it does not change what a store that returns nothing says. The static
  scan of INV-ARC-03 reads `except` handlers; here the handler returns the exception whole and the
  text was formed later, outside any handler, so the scan cannot see this place and the behavioural
  proof and its mutant are its guard.

### GAP-37: the source carried a database connection URL with a literal password (closed)

- **Where it was**: two constants files (`apps/core/src/api/entities_api/constants/platform.py` and
  `packages/common/src/projectdavid_common/constants/platform.py`) defined `DIRECT_DATABASE_URL`
  with a literal password, and two commented lines of `apps/core/alembic.ini` carried another URL.
  No code read the constants.
- **Impact**: the repository is public, so anyone could read the values, and the common package is
  published with the constant. A value that was ever used for a real database has to be treated as
  published: removing a line does not remove it from the history or from the published releases.
  The constitution keeps secrets out of source (V). It is rated high because of what a credential
  in a public source tree is, whether or not the value is still live; nothing here says whether it
  is.
- **Resolution**: the common package's constant reads `DIRECT_DATABASE_URL` from the environment and
  is empty when it is unset, Core's constants file no longer defines it, the comment in the
  migration tool's configuration shows a placeholder, and a scan of every file of `apps` and
  `packages` (tests, dependencies and build output skipped) fails on a literal password inside a
  connection URL: a placeholder, a value read from the environment and a name that says it is an
  example pass, and the scan names the file and the line and never the password. The commit that
  changes the common package is non-releasing.
- **Regression tests**: `test_no_file_of_a_package_or_an_application_carries_a_password_in_a_url`,
  `test_the_constants_of_the_platform_hold_no_database_credential` and the matcher's own proof.
- **Guard**: M-AUT18-01, M-AUT18-02.
- **What it does not do**: it rotates nothing. A value that was ever real stays in this
  repository's history and in the published releases of the common package; only the owner of the
  database can rotate it (M11 of the research). The scan covers connection URLs; it is not a
  general secret scanner (the repository's own hook, gitleaks, is).

### GAP-38: a message named an Assistant that nobody checked its writer could use (closed)

- **Where it was**: `MessageService` stored the Assistant id that a message carried when it was
  created, answered with a tool output or saved as an assistant message over HTTP. Run admission
  applied a rule to the same id (the caller owns the Assistant or it was shared with them; any
  other answer is the one for an id that does not exist).
- **Impact**: the id of another tenant's Assistant, or of none, could be stored as the Assistant a
  message is for or the one that said it. The same rule was written once, for Runs, and not
  shared.
- **Resolution**: the rule moved to `services/assistant_access.py` (a leaf), and the message
  service calls it for every write that names an Assistant over HTTP; the routes hand it the kind
  of key, so a protected service key keeps reaching its own Assistants. An id that is not the
  caller's to use answers 404 and nothing is stored. The engine writes with no caller and is
  unchanged. The owner is let through before the share list is read.
- **Regression tests**: `test_a_message_names_only_an_assistant_its_writer_may_use`,
  `test_the_message_routes_hand_the_key_kind_to_the_service` and
  `test_the_engine_still_records_the_assistant_it_runs_for`.
- **Guard**: M-AUT15-01 to M-AUT15-09 (and M-RUN-03 and M-IAM-37, which follow the moved rule).
- **What it does not do**: messages that were stored before the change keep the id they carry. A
  client write now costs one read of the Assistant (measured: 3 statements before, 4 after).

### GAP-39: a Run's owner could write the counter its turn budget is counted against (closed)

- **Where it was**: `current_turn` was among the fields that `PATCH /v1/runs/{run_id}/fields`
  accepts (`MUTABLE_RUN_FIELDS`).
- **Impact**: GAP-30 made the column the Run's durable turn counter; a client could set it back, so
  that a Run it owns ran past the budget, or forward, to fail its own Run. It is the owner's own
  Run, so what moved was the limit and not another tenant's data.
- **Resolution**: a field patch that names the counter is refused whole (422, naming the field)
  and changes nothing, as a client write of the engine's metadata keys is; the engine writes the
  counter through its own entry point, which carries no caller, and is unchanged.
- **Regression tests**: `test_a_client_cannot_write_the_turn_counter_but_the_engine_can`.
- **Guard**: M-AUT14-01 to M-AUT14-03.
- **What it does not do**: a client can still start a new Run, which starts a new count.

### GAP-40: the web reader's cache was keyed by URL, so two tenants shared a cached page (closed)

- **Where it was**: `WebSessionCache` built its keys from the URL alone (`web_session:v3:<hash>`,
  `web_favicon:<hash>`).
- **Impact**: a page that one tenant's Run read, and the icon of the page, was what another
  tenant's scroll, search or read of the same URL returned until the entry expired: a copy of what
  the server had fetched for someone else, and a hit that told the second tenant that someone had
  read the page. The outbound policy admits public addresses only, so the content is what any
  caller of the same URL gets.
- **Resolution**: every key carries a digest of the tenant (`web_session:v4:<tenant>:<hash>`,
  `web_favicon:v2:<tenant>:<hash>`). The engine takes the tenant from the owner of the Run (one
  read per Run, never a tool argument), the HTTP web tools from the owner of the key, and the
  reader is reached only through a view of one tenant. A scan reads every call site. The entries of
  the earlier key versions are never read again and expire within the hour.
- **Regression tests**: four functions in `test_execution_authority_boundaries.py` (what one tenant
  loaded is not what another scrolls, searches or sees; the engine's tools; the HTTP tools; the
  reader is reached only through a view of one tenant).
- **Guard**: M-AUT16-01 to M-AUT16-09.
- **What it does not do**: it does not make the cache a security boundary against a Redis that is
  shared with something else; a tenant's digest is not a secret.

### GAP-41: a tenant could declare a function with the name of a scratchpad or delegation tool (closed)

- **Where it was**: a function definition authorises the scratchpad and delegation tools
  (INV-AUT-01), which is right for the platform's own ephemeral Assistants and which the Assistant
  routes did not refuse for a tenant: the common schema reserves nine names and not these five.
- **Impact**: a tenant that named its own function `update_scratchpad` or `delegate_research_task`
  had the platform's handler answer the call instead of its client.
- **Resolution**: creating or changing an Assistant through the API answers 422, naming the name,
  before anything is stored. The platform's own ephemeral Assistants are built inside Core, do not
  pass through the routes and still authorise their tools. The common schema is not changed (no
  release).
- **Regression tests**: `test_a_tenant_cannot_name_its_own_function_like_an_orchestration_tool` and
  `test_a_reserved_name_declared_inside_the_platform_still_authorises_its_tool`.
- **Guard**: M-AUT13-01 to M-AUT13-04.
- **What it does not do**: an Assistant that already carries such a function keeps working and is
  refused only when an update names its tools again.

### GAP-42: the dispatcher routed `delegate_engineer_task` to a handler that does not exist (closed)

- **Where it was**: `ToolRoutingMixin.process_tool_calls` routed the name to
  `handle_delegate_engineer_task`, which no class defined (the Network Engineer feature was backed
  out in February 2026).
- **Impact**: a call from a model whose Assistant still declared the function raised an
  `AttributeError` inside the dispatcher instead of being answered.
- **Resolution**: the delegation mixin defines the handler; it records a failed Action in fixed
  words that name only the tool and tells the model not to call it again. Nothing is delegated, no
  Run is created and the Run goes on.
- **Regression tests**: `test_a_call_to_the_removed_engineer_delegation_is_answered_in_fixed_words`.
- **Guard**: M-AUT22-01 to M-AUT22-03.
- **What it does not do**: it does not restore the feature; whether it returns is the maintainer's.

### GAP-43: two methods attached a vector store to an Assistant with no owner check (closed)

- **Where it was**: `VectorStoreDBService.attach_vector_store_to_assistant` and
  `detach_vector_store_from_assistant` looked the store and the Assistant up by id alone and wrote
  the link. No route and no service called them.
- **Impact**: nothing reached them, but they were the shortest way for a later change to skip the
  ownership check that the Assistant service applies (GAP-34).
- **Resolution**: the two methods are removed, and the second, unused `PLATFORM_TOOLS` list of
  `constants/assistant.py` with them. A proof reads the sources and fails if a method with such a
  name returns or any module other than the Assistant service writes an Assistant's vector stores.
- **Regression tests**: `test_nothing_attaches_a_vector_store_to_an_assistant_without_the_owners_check`.
- **Guard**: M-AUT06-02.
- **What it does not do**: nothing else changes in how a store is attached.

### GAP-44: the training application skipped the erasure fence and the kind of a key (closed)

- **Where it was**: `api/training/dependencies.py` authenticates a key by reading the shared
  database itself (it ships alone and imports nothing from the main API). It looked the key up,
  verified the hash and stopped.
- **Impact**: the main API refuses a key whose owner has an erasure receipt (constitution II); the
  training application did not, so a key of an account that was being erased still used it. It also
  had no notion of a read-only key, which the main API refuses for every method that changes
  anything.
- **Resolution**: `api/training/services/key_policy.py` repeats the two rules, the dependency calls
  them after it has validated the key, and the proofs compare the copies, drive the training
  dependency itself and fail if the application imports the main API or takes anything but the key
  model from the ORM. The last part was learned from the build of the training image in CI: the
  first version read the receipts through the ORM's model and raised the requirement file's floor to
  match, and the build failed, because the image pins `bcrypt==3.2.0` and every release of the ORM
  from 1.18.0 requires `bcrypt==4.0.1`; the image resolves an older release (1.13.0 in a resolver
  run on 2026-12-16) that has no such model. The receipts are now read through a description of
  their table, which a proof checks against the model.
- **Regression tests**: `test_the_training_application_refuses_what_the_main_api_refuses`,
  `test_the_training_copy_of_the_rules_agrees_with_the_main_one` and
  `test_the_training_application_depends_on_nothing_its_image_may_lack`.
- **Guard**: M-AUT21-01 to M-AUT21-06.
- **What it does not do**: the training application keeps its own authentication; the two copies of
  the rules are kept equal by a proof, not by sharing code.

## Training gap (closed on 2026-12-17)

### GAP-45: Core resolved a fine-tuned model for inference by its id alone (closed)

- **Where it was**: `services/inference_resolver.py`. The resolver maps a model name to an active
  vLLM deployment by the fine-tuned model's id, the deployment's own id, the base model's id or the
  base model's path. It never read the fine-tuned model's owner; Core's API names the fine-tuned
  models only in account erasure, and the owner checks were in the training service's routes. Found
  by the design of the coding agent ([016 research](../016-coding-agent/research.md), E34, proposed
  there as PG-02).
- **Impact**: where owners share a deployment with training, a Run, or a call of the stateless
  mode of the inference route, of one owner could use another owner's fine-tuned model whose id it
  had, and a request that named the base model could reach the deployment that serves another
  owner's adapter.
- **Resolution**: every lookup of the resolver names the owner it resolves for (the Run's owner on
  the Run path, the key's owner in the stateless mode and on the OpenAI-compatible route), and a
  deployment that serves a fine-tuned model is used only for that model's owner, whichever
  identifier matched it; with no owner, no fine-tuned deployment is used. The stateless mode now
  refuses an opaque id (`vllm/` and a name with no slash, such as `vllm/ftm_...`) that resolves
  nowhere, as the Run path already did, instead of sending it to the configured server.
- **Regression test**: `test_a_fine_tuned_model_is_resolved_only_for_its_owner_on_every_path`
  (the route, the Run path and the stateless mode, for the owner and for a stranger).
- **Guard**: M-TRN03-01 (the resolver matches a fine-tuned deployment for any owner) and
  M-TRN03-02 (the stateless mode sends an unresolved id to the configured server).
- **What it does not do**: the training service's routes keep their own checks; whether an owner
  may share a fine-tuned model with another is not modelled.

## Run tool history gaps (closed on 2026-12-18)

### GAP-46: a prompt that Core rendered itself hid tool calls and dropped tool results (closed)

- **Where it was**: `clients/vllm_raw_stream.py` (`render_prompt`) and the family templates of
  `clients/renderers/`, which the vLLM worker of the Run path, the Sovereign Forge deployments and
  the `local` source of the OpenAI-compatible route use. Found while that source was checked
  ([016 research](../016-coding-agent/research.md), E37).
- **Impact**: the templates print a message's role and text. A call turn has no text of its own, so
  the model saw an empty assistant turn (or `null`, for a client's call turn on the route), and six
  of the eight templates print no `tool` message, so in those families the model never saw a
  result. It called again, or answered without the result, and nothing reported an error.
- **Resolution**: the shared entry point rewrites every exchange before any template runs
  (`text_protocol_history` in `clients/renderers/tool_history.py`): each call becomes the `<fc>`
  block of Core's tool protocol in its assistant turn, and each run of results one user turn that
  names its tool. PI-17 states the rule.
- **Regression tests**: `test_every_family_sees_each_call_and_each_result_of_the_run_path` and
  `test_the_route_sends_a_clients_tool_exchange_to_a_local_model` (`test_tool_history.py`), and 14
  Core unit tests over the real worker (`tests/unit/test_vllm_tool_history.py`).
- **Guard**: M-PI17-01 to M-PI17-04 (the exchange handed to the templates as stored, the calls left
  out, the results left in the `tool` role, a result that names no tool).
- **What it does not do**: the workers that hand the provider a list of messages are unchanged:
  the provider's own template prints their exchanges.

### GAP-47: two tool calls written back to back were lost (closed)

- **Where it was**: `orchestration/engine/orchestrator_core.py` (`_handle_chunk_accumulation`,
  `_update_stream_state`).
- **Impact**: the stream normaliser reports the text of each call and, at its closing tag, the call
  itself. The engine ignored the second report and collected the text of every call into one block
  until the stream ended, so two calls with nothing between them made one block holding two
  objects, which the parser cannot read: neither ran. The workers that parse calls from text (vLLM,
  Hermes, Ollama, Llama and the default worker) were affected; those that take structured calls
  were not.
- **Resolution**: both accumulations close the block on the normaliser's call report, so each call
  gets a block of its own whatever the size of the deltas.
- **Regression test**: `test_two_calls_written_back_to_back_are_two_calls` (`test_tool_history.py`).
- **Guard**: M-PI17-05 and M-PI17-06 (each accumulation ignores the end of a call again).

## Computer shell and sandbox container gaps (closed on 2026-12-18)

### GAP-48: the computer shell ran outside the sandbox with the service's environment (closed)

- **Where it was**: `sandbox/services/shell_session.py` and the sandbox image
  (`apps/core/docker/sandbox/Dockerfile`). The sandbox context of 2026-12-14 had left the computer
  shell outside its seam (013 T019).
- **Impact**: the shell started `bash` under a Firejail call of its own, or with no isolation at all
  when the retired `DISABLE_FIREJAIL` switch was set, which every generated configuration did; it
  inherited the sandbox service's whole environment, credentials included; an elevated session ran
  `bash` through `sudo`, which the image allowed; and the shell's network filter left the internet
  open. Commands that a model chose could read the service's credentials and the files of other
  sessions, and reach whatever the container's network reached.
- **Resolution**: each session starts `bash` through the configured runtime (gVisor by default: its
  own kernel, no network, a read-only root, the session's workspace as the only writable host path)
  with the allowlisted environment of generated code. An elevated session, a configuration that the
  sandbox refuses and a runtime that failed its start-up check are refused in fixed words, with
  nothing started. The image has no `sudo`, no sudoers rule and no network filter for the shell.
  INV-SBX-10 states the rule, and principle IX of the constitution says it (v1.6.0).
- **Regression tests**: the four INV-SBX-10 proofs of `test_sandbox.py` and the session-end proof
  (`test_a_computer_shell_session_leaves_no_shell_and_no_workspace_behind`), the Core unit tests of
  `tests/unit/test_sandbox_computer_shell.py`, and the shell probes of
  `apps/core/tests/sandbox_isolation/test_computer_shell.py` against the three real runtimes.
- **Guard**: M-SBX10-01 to M-SBX10-13.
- **What it does not do**: the shell has no network until the egress allow-list of the coding agent
  ([013 tasks](../013-execution-sandbox/tasks.md), T028), and no terminal.

### GAP-49: the sandbox container shared the stack's network and the whole configuration file (closed)

- **Where it was**: every compose file that starts the sandbox: `packages/platform/docker-compose.yml`
  and its packaged copy, `apps/core/docker-compose.dev.example.yml` and the generator
  `apps/core/src/api/entities_api/cli/generate_docker_compose.py`.
- **Impact**: the sandbox container sat on the one bridge network of the stack, with the database,
  Redis, Qdrant, Samba and the other services, and received the whole `.env`, which holds the
  database passwords, the signing secrets and the provider keys. A process in the container itself
  (an unsafe runtime, the computer shell before GAP-48 was closed, or code that escaped a sandbox)
  could read every secret of the deployment and reach every internal service directly. The
  container was also granted `SYS_ADMIN` and `/dev/fuse`, which only the shell's Firejail call used.
- **Resolution**: the sandbox joins only `sandbox_network`, which the API alone shares: internal, and
  with Docker's isolated gateway mode, because on a real engine an internal network alone still let
  a container reach the host's own services through its bridge's address (Docker Engine 28.0 or
  later). It publishes no port, receives only the names that the sandbox service reads in place of
  the `.env` file (`ADMIN_API_KEY` the one credential), and gets no added capability or device. The
  orchestration tooling reads a name listed without a value as unset. INV-SBX-11 states the rule,
  and principle IX says it.
- **Regression tests**: `test_the_sandbox_container_gets_only_the_settings_that_the_sandbox_reads`,
  `test_the_sandbox_network_is_shared_only_with_the_api_and_has_no_way_out` and
  `test_every_compose_file_gives_the_sandbox_container_the_privileges_that_were_measured`; on a real
  engine, the boundary check of the CI job `image`
  (`apps/core/tests/sandbox_isolation/container_boundary.py`) for the development compose file and
  the platform's.
- **Guard**: M-SBX09-12, M-SBX09-13 and M-SBX11-01 to M-SBX11-09.
- **What it does not do**: the one credential is the platform's admin key, which is wider than the
  sandbox's calls need (013 T027); a deployment that keeps a compose file of its own makes the change
  itself and rotates what its container held (013 T029, migration plan section 9).

## Erasure gap (closed on 2026-12-18)

### GAP-50: erasure could delete the usage record of a call that had not ended (closed)

- **Where it was**: `services/account_erasure.py` (`erase_user`), `services/inference_usage_service.py`
  (`finalize_attempt`, `recover_abandoned_attempt`) and `clients/unified_async_client.py`
  (`_ManagedCall`). Raised in the review of the pull request that lets a managed call run to its end
  after its reader leaves (INV-INF-14, [016 research](../016-coding-agent/research.md), D38), which
  asked for administrative erasure to be checked in that window, with the accounting evidence kept,
  against the erasure controls that had reached `dev` since the work began.
- **Impact**: erasure waited for the account's requests in progress, its Runs, its ingestion and its
  sandboxes, but not for its inference attempts. A managed call runs on in a task of its own after
  its request ends, and its Run, when it has one, is already cancelled; any call can also run in a
  process other than the one that erases. Erasure then deleted the account, and the user deletion
  took the call's attempt with it. The call's own end was refused as well, because the terminal
  observation took the same fence as new work, so even while the erasure was pending the attempt
  stayed `streaming`: the provider's usage of the call was never recorded, and a billing service had
  nothing to settle the call's hold from. The accounting of the vector inventory that reached `dev`
  meanwhile (`assert_erasure_accounted`) covers vector storage only, so it did not see this either.
- **Resolution**: erasure refuses with 409, keeping the receipt pending and deleting nothing, while an
  attempt of the account is reserved or streaming (`require_inference_drain`, read under the user's
  row lock, so it holds whichever process runs the call); a managed call counts as its owner's
  activity in the request activity registry until its task ends, that is until its end is recorded
  and its request to settle has returned (`RequestActivityRegistry.retain_account`); the terminal
  observation and the recovery with proof take a fence of their own that refuses only an owner that
  is gone (`_admit_end`), since the end of admitted work is not new work; and the operator command
  `python -m src.api.entities_api.daemons.recover_inference_attempts --owner-id ID` lists an
  account's unfinished attempts and, with `--attempt-id ID --confirmed-inactive`, closes one whose
  call cannot run any more (PI-04: `incomplete`, no counts). Age never closes an attempt. A retry of
  the erasure then completes, and the account's attempts go with it. PI-18 states the rule, and
  principle II says it since constitution v1.8.0.
- **Regression tests**: `test_erasure_deletes_nothing_until_every_attempt_has_ended_or_is_closed_with_proof`
  (the service, with two attempts of the owner and one of another tenant),
  `test_erasure_waits_for_a_managed_call_whose_caller_left_and_keeps_its_evidence` and
  `test_erasure_waits_until_a_finished_managed_call_has_settled` (the route, with the provider and
  the settlement held back).
- **Guard**: M-PI18-01 to M-PI18-07.
- **What it does not do**: Core serves the record of an attempt only to a key of its owner, and the
  quarantine revokes every key, so a billing service that holds credit for an account settles or
  releases it before it asks Core to erase the account; an erasure started in Core alone leaves the
  service's holds to its own reconciliation. That the drain and a late end exclude each other under
  MySQL's row locks (both take the user row first) was reviewed, not proved, until 2026-12-22, when
  the suite ran the two on a MySQL server and found it right (T043). A call whose
  process dies leaves its attempt `streaming` until an operator closes it.

## OpenAI-compatible route gaps (closed on 2026-12-19)

Found by running OpenHands 1.57.0 (agent SDK 1.73.1) against phase 1 of the coding agent on a local
Core, with a stand-in for the managed endpoint and Ollama 0.20.2 serving Qwen3 4B Instruct 2507
([016 research](../016-coding-agent/research.md), O23 and D43; spec 016, T016 and T057).

### GAP-51: an Ollama model failed the turn after every tool call (closed)

- **Where it was**: `clients/ollama_client.py` (`stream_ollama_raw`), which the route's local source
  (`services/openai_compat_service.py`, `local_events`) and the Run path's Ollama worker share; the
  Run path's history comes from `orchestration/mixins/context_mixin.py`.
- **Impact**: OpenAI clients, and the history that Core saves, carry a call's arguments as a JSON
  string. Core posted the history to Ollama's chat API as it was; that API types the arguments as an
  object and refused the whole request with 400. Every request that carried a tool exchange failed,
  so the route answered 502 and an agent could not get past its first tool call on a model that
  Ollama serves; the Run path's Ollama worker posts its saved history the same way. No result was
  named after its tool either, which Ollama's own OpenAI-compatible endpoint does.
- **Resolution**: the Ollama client rewrites the history before it posts (`ollama_chat_history`):
  each call keeps its id and name and gets its arguments as the object they encode, and each result
  keeps its `tool_call_id` and gets the `tool_name` of the call it answers, as Ollama's own endpoint
  sends them. Arguments that encode no JSON object raise `OllamaHistoryError` before any request,
  as Ollama's own endpoint refuses them, and the route answers 400 `invalid_value` naming
  `messages`. PI-17 now states the rule for Ollama's chat API beside the prompts that Core writes
  itself.
- **Regression tests**: `test_an_ollama_model_gets_each_call_as_an_object_and_each_result_named`
  (the route's request and the Run path's saved history, through the real client with only its HTTP
  request captured) and `test_arguments_that_ollama_cannot_read_are_never_sent`; the route's answer
  is proved by `test_a_call_an_ollama_model_cannot_read_is_refused_naming_messages` (INV-INF-11).
- **Guard**: M-PI17-07 to M-PI17-10, and M-INF11-08 for the route's answer.
- **What it does not do**: the window that `MODEL_LIMITS` gives an Ollama model is not sent to
  Ollama (`num_ctx`), so the server's own context size applies. The Run path's Ollama worker also
  failed on an Assistant's `top_p`; that is not an invariant violation, and its fix is under
  "Other observations".

### GAP-52: the route refused the prompt cache key that OpenHands sends with every request (closed)

- **Where it was**: `services/openai_compat_service.py` (`parse_request`).
- **Impact**: OpenHands, the client that spec 016 names first, sends its conversation id as
  `prompt_cache_key` with every request to an `openai/` model, because LiteLLM lists it as an
  OpenAI parameter. The route refused it as an unknown parameter, so every request failed with 400
  and OpenHands stopped before its first step, whatever the model. `prompt_cache_retention` and
  `safety_identifier`, the other hints that replace `user` in OpenAI's API, were refused the same
  way.
- **Resolution**: the three hints are accepted, not applied and named in
  `X-ProjectDavid-Ignored-Params`, as `user` is; none reaches the provider.
- **Regression tests**: `test_the_prompt_cache_and_safety_hints_that_clients_send_are_accepted`.
- **Guard**: M-INF11-07.

## Coding agent phase 3 gaps (2026-12-19)

Found while phase 3 of the coding agent was built: the condensation of a coding Run's context
([016](../016-coding-agent/contracts/context-condensation.md), tasks T039 to T041), which replaces
the legacy truncation for coding Runs only.

### GAP-53: an ordinary Run's context loses its task first and may cut a tool exchange (open)

- **Where it is**: `utilities/conversation_truncator.py` (`ConversationTruncator`), which
  `orchestration/mixins/context_mixin.py` (`_set_up_context_window`) calls for every Run that does
  not declare the coding tool, with the settings that `orchestration/workers/base_workers/qwen_base.py`
  and the other workers give it.
- **Impact**: the truncation leaves out the oldest messages other than the system message first,
  so the thread's first user message, the task, goes first; it counts message text only, so tool
  calls and their arguments are not counted; it may cut through a tool exchange, which providers
  refuse; and a worker given no settings truncates at 128,000 tokens times 0.8, counted with the
  tokenizer of another model where one is available locally, whatever the model's window. A long
  Agent Mode Run can lose what it was asked to do, or fail on an exchange that the cut took apart
  (016 research E17, the proposed PG-01). A call that was never answered, or was answered late or
  twice, is put right before the cut since GAP-162 was closed (2026-12-26), as a coding Run's context
  has done since GAP-66.
- **Why it is open**: spec 016 (FR-030) keeps the legacy truncation for ordinary Runs until the
  maintainer decides whether they adopt the condensation (016 research M11); coding Runs keep their
  task, their request and whole exchanges since phase 3 (INV-COD-12). PI-19, the rule for every
  Run, is partial.
- **Encoded by**: `test_coding_condensation.py::test_an_ordinary_runs_context_keeps_its_task_and_whole_exchanges`,
  a strict expected failure: it builds the context of an Agent Mode Run that does not declare the
  coding tool, over sixty tool exchanges, through the real engine's context builder (a Qwen
  worker's settings and a window of 16,384 tokens), and asserts that the context keeps the task
  and whole exchanges; a fix turns it into an unexpected pass, and the suite fails until the
  catalogue closes the gap.
- **Remediation**: let ordinary Runs adopt the condensation of coding Runs, or keep the task, the
  request and whole exchanges in the truncation and measure with the model's own window.

### GAP-54: every managed call of an Agent Mode Run was refused by the usage ledger (closed)

- **Where it was**: `services/inference_usage_service.py` (`resolve_execution_lineage`),
  `clients/inference_accounting_context.py` (`bind_accounting_supervisor`, the only binding) and
  `orchestration/engine/orchestrator_core.py` (`process_conversation`).
- **Impact**: the usage ledger verifies a call of a Run that executes under an attempt of its own
  under the root actor that the Run's accounting is bound to, and only a supervisor that a role
  activates was ever bound. The harness opens such an attempt for every Agent Mode Run, so the
  durable claim of every managed call of an Agent Mode Run failed (`Root execution requires its
  bound actor`) and the call was refused before it reached the provider: the Run failed at its first
  model call, a coding Run on a managed model among them. With durable accounting switched on for
  the other accounted providers, their calls failed the same way (016 research E49).
- **Resolution**: the engine binds the harness's actor (`bind_accounting_harness`) when it opens an
  Agent Mode Run's attempt, before any call; each turn's scope inherits the binding, and a
  supervisor that a role activates in the same attempt replaces it for its turn. The ledger accepts
  the live harness actor of the Run's current attempt (slot `agent`, role `agent_harness`) as a
  root actor, as it accepts a live supervisor; an unbound call, another actor, another Run's
  attempt and a retired actor are still refused (016 research D67). INV-INF-02 is restated.
- **Regression tests**: `test_coding_condensation.py::test_an_agent_mode_runs_managed_call_is_accounted_under_the_harness_actor_of_its_attempt`
  and `test_a_summary_is_one_accounted_call_of_the_runs_own_model_without_tools` (the real engine,
  managed transport, usage ledger and billing client), and
  `test_inference_accounting.py::test_a_root_runs_call_is_verified_under_the_live_root_actor_it_is_bound_to`;
  Core unit tests in `apps/core/tests/unit/test_inference_usage_lineage.py`.
- **Guard**: M-INF02-01 (no binding), M-INF02-02 (only a supervisor accepted) and M-INF02-03 (any
  live actor of the attempt accepted).

## Coding agent phase 2a follow-up gap (closed on 2026-12-19)

Found while the follow-ups that phase 2a left were built (016 tasks T053, T055 and T056): T055 gave
a coding Run's cut-off reply the cut-off rule's fixed text on the streams that require native tool
calls, where it had failed the Run, and the proof of that change showed that the rule depended on
the worker.

### GAP-55: the cut-off rule of coding Runs never fired on the workers that read the stream normaliser themselves (closed)

- **Where it was**: `orchestration/engine/orchestrator_core.py` (`process_conversation`), which
  learned a turn's finish reason only from `orchestration/mixins/streaming_mixin.py`
  (`_provider_deltas`), the path of the managed transport's native-only workers; the workers of
  `vllm_raw_worker.py`, `ollama_default_base.py`, `default_base.py` and the Hermes, Llama, NVIDIA
  and ServiceNow bases read `clients/delta_normalizer.py` themselves and pass its last frame
  (`provider_finish`) on.
- **Impact**: for a coding Run on one of those workers the engine never learned that the
  completion budget had cut a reply off: every call of the reply that the worker could read ran,
  and the model was never told to work in smaller steps (INV-COD-11). The proof of the rule set the
  finish reason itself, as `_provider_deltas` does, and so never saw it (016 research E52).
- **Resolution**: the engine keeps the reason of every `provider_finish` frame that a worker passes
  on (`_note_provider_finish`), as `_provider_deltas` keeps it for the others; the frame still
  reaches the client. In the same change a stream that requires native tool calls hands a coding
  Run's cut-off reply to the engine, each call's arguments kept only when they are a complete JSON
  object, and still refuses the cut-off reply of every other Run (016 research D74). INV-COD-11 is
  restated.
- **Regression tests**: `test_coding_agent.py::test_a_cut_off_reply_executes_none_of_its_calls_whatever_the_worker`
  (the engine with a worker that passes the frame on) and
  `test_a_strict_stream_hands_a_coding_runs_cut_off_reply_to_the_engine` (the managed transport's
  native-only worker and the default worker's Bonsai mode), with
  `test_a_strict_stream_still_refuses_the_cut_off_reply_of_any_other_run`.
- **Guard**: M-COD11-02 to M-COD11-10 (the frame not read, the cut-off option not set on either
  path, every reply treated as cut off, incomplete arguments kept, the refusal loosened for other
  Runs or other finishes).

### GAP-56: every coding call of a Run on a real worker was refused by Core's admission (closed)

- **Where it was**: `routers/sandbox_auth_router.py` (`_admit_coding_call`), which says yes only
  to a Run in progress, and `orchestration/mixins/coding_mixin.py` (`_handle_coding_call`), which
  ran a turn's coding calls with the Run as its worker had left it: every base worker under
  `orchestration/workers/base_workers/` ends a turn with tool calls by writing the Run's status
  `action_required` (its `final_status`), and nothing wrote it again before the calls ran.
- **Impact**: on every worker each `terminal` and `file_editor` call of a coding Run was refused
  before it reached its session, and the model was told that the workspace was unavailable, so a
  coding Run could run no command and make no edit (INV-COD-05). The refusal failed closed:
  nothing ran outside the rule. The proofs played the turns with a stand-in for the worker that
  never wrote the Run's status, and so never saw it (016 research E55).
- **Resolution**: before a coding call gets its Action, the attempt writes its Run's status
  `in_progress` through the canonical writer, which takes the Run's row lock, refuses a superseded
  attempt and never revives a cancelled Run, as a platform tool's own status write comes before
  its Action (016 research D84). The admission is unchanged: a Run that is queued or waits for its
  client still admits nothing. The proofs' stand-in for the worker now leaves the Run waiting
  after a turn with calls, as every worker does. INV-COD-05 is restated.
- **Regression tests**: `test_coding_agent.py::test_a_call_is_admitted_after_its_worker_left_the_run_waiting_for_the_answers`
  (two calls of one turn, each admitted after the worker's write, with the writes in their order)
  and `test_a_takeover_closes_the_lost_attempts_sessions_before_it_runs` (the call of the attempt
  that took over), with every test of the file that plays a call through the engine.
- **Guard**: M-COD05-07 and M-COD05-08 (the write left out, or the Run marked as waiting for its
  client instead).

### GAP-57: a push whose answer was lost was sent to the host again and recorded as rejected although it had landed (closed)

- **Where it was**: `gitproxy/proxy.py`. `_send` sends a request once more when a connection that
  the proxy kept from an earlier request drops before any byte of an answer, which is safe for a
  read; `_receive` forwarded a push through it, on the connection kept from git's discovery; and
  `_serve` closed git's connection without an answer when a request's time ran out.
- **Impact**: when the host took a push and the connection dropped before its answer, the proxy
  sent the same push again. The repeat said that the branch was where it had been before the
  first one landed, so the host refused it as stale, git printed the branch as rejected by the
  host, and Core recorded `rejected` for a push that had landed. When the answer did not come
  within the request's time, git's own HTTP client sent the push again on a new connection, with
  the same result. The host's compare-and-swap kept the repeat from changing anything; what the
  model and the ledger were told was the opposite of what happened (INV-COD-21, INV-COD-24; 016
  research E58).
- **Resolution**: the proxy closes the kept connection before it forwards a push, so the push goes
  on a connection opened for it and is never sent twice. A push that left whole without a whole
  answer back is recorded as `failed` (its result unknown) and, while nothing of an answer has
  gone to git, answered at once as git's own report (`the host's answer was lost, so the push may
  have landed: fetch before pushing again`), which keeps git's HTTP client from sending it again.
  git's next push reads the branch from what the host advertises: a push that landed shows as up
  to date (016 research D87). INV-COD-21 and INV-COD-24 are restated.
- **Regression tests**: `test_coding_git.py::test_a_push_reaches_the_host_once_even_when_its_answer_is_lost`
  (the connection dropped after the host took the push, and an answer that comes after the
  request's time), against the real git proxy, real git and a stand-in host.
- **Guard**: M-COD21-12 (the push on the kept connection), M-COD21-13 (no answer to git),
  M-COD21-14 (a push that left treated as one that did not) and M-COD24-10 (no record).

### GAP-58: a pull request opened by a concurrent request, or whose opening's answer was lost, was answered as a failure (closed)

- **Where it was**: `services/coding_git.py::open_pull_request`, which looked for an open pull
  request from the workspace's branch into the base, opened one when there was none, and turned
  GitHub's every refusal and failure of the opening into the route's error.
- **Impact**: GitHub keeps one pull request open from a branch into a base, so no second one was
  ever opened. But a request that another one beat to the opening got GitHub's refusal as 409,
  and one whose opening's answer was lost (an error, a dropped connection, GitHub gone) got 503,
  for a pull request that was open: a client told the owner of a failure for a request that had
  done what it asked, and only asking again found the pull request (INV-COD-25; 016 research
  E58).
- **Resolution**: after GitHub refuses the opening because one is open, or its answer to the
  opening is lost, Core looks again and answers the open pull request (`created` false); when the
  second look finds none, the refusal or the failure stands, and `created` is true only when GitHub
  answered this request's opening (016 research D87). INV-COD-25 is restated.
- **Regression tests**: `test_coding_git.py::test_a_pull_request_asked_for_again_after_a_race_or_a_lost_answer_is_the_open_one`
  (a race, an error after the opening, a dropped connection, GitHub going away, and a failure
  before the opening that the second look cannot settle), and the request asked again in
  `test_a_pull_request_is_opened_from_the_workspaces_own_branch_only_after_the_checks_in_their_order`,
  which now checks that GitHub is not asked to open another.
- **Guard**: M-COD25-18 to M-COD25-21 (the race refused, the lost answer kept as a failure, a
  second look that finds none answering nothing, and the open pull request answered as created).

## Outbound gateway gaps (closed on 2026-12-20)

Found while the maintainer's question was answered, whether the platform's outbound paths (the
coding egress proxy, the git proxy and Core's own outbound connections) should become one gateway
([017 research](../017-outbound-gateway/research.md), E1 to E12). The answer kept the planes
apart, each with its own credentials and clients, gave them one shared core of rules, and added
a plane for the connections that only Core's own policy had guarded.

### GAP-59: Core's tenant- and model-directed connections had one wall, Core's own in-process policy (closed)

- **Where it was**: `orchestration/mcp_outbound_transport.py` (`McpOutboundTransport`),
  `services/web_egress.py` (`PinnedWebEgress`) and `services/favicon_resolver.py` (`_fetch_icon`),
  which checked and pinned each destination and then connected from Core's API container itself.
- **Impact**: an MCP call or discovery, a web read and its page's requests, and a favicon left the
  container that holds Core's credentials directly, once Core's policy had pinned the address. A
  mistake in that policy, or a new client that skipped it, would reach the platform's own services
  (its database, Redis, the sandbox, the cloud's metadata service) with no second check (INV-GWY-01
  to 03; 017 research E1, E8, E12).
- **Resolution**: the three callers keep their policy, pinning, Host and TLS name, and open every
  connection as a tunnel of the agent egress plane, a network backend of their client's pool over a
  Unix socket that only Core's API mounts. The plane checks the pinned address again for the
  tunnel's purpose and origin, in a container whose routing rules refuse every private, shared,
  link-local, multicast and reserved destination but the operator's listed MCP networks, as an
  unprivileged user with no capability and no credential, and serves only once those rules are in
  place and checked. Without the plane each call fails as an unreachable destination does; only
  `AGENT_EGRESS_UNSAFE_DIRECT=true` connects directly, and Core says so in its log (017 research
  D2 to D7).
- **Regression tests**: `test_outbound_gateway.py::test_mcp_web_and_favicon_connections_are_tunnels_of_the_plane_to_the_pinned_address`,
  `test_without_the_plane_each_call_fails_as_an_unreachable_destination_and_never_connects_directly`,
  `test_the_plane_refuses_every_address_that_is_not_public_for_each_purpose` and
  `test_the_plane_serves_only_after_its_rules_are_in_place_checked_and_root_given_up`.
- **Guard**: M-GWY01-01 to M-GWY01-12 (a caller around the plane, a silent direct mode, a name
  instead of the pinned address), M-GWY02-01 to M-GWY02-13 (a head or a destination that the plane
  should refuse) and M-GWY03-01 to M-GWY03-14 (the plane serving without its rules, as root, on the
  platform's network or with a credential), with M-TOL-23 and M-TOL-24 (a web read or an MCP
  connection leaving Core directly).

### GAP-60: the web reader's browser shared the platform's network with its stores and had a route to the internet (closed)

- **Where it was**: every shipped compose file and Core's compose generator
  (`cli/generate_docker_compose.py`), which put the browser on the platform's shared network.
- **Impact**: the browser that renders a model-chosen page sat beside the database, Redis and the
  sandbox, with that network's way out to the internet. Only the browser's own settings and Core's
  interception of its requests kept a page's requests in Core's hands: a flaw in either would let
  a page reach the platform's stores or the internet without Core's checks (INV-GWY-06, PI-06; 017
  research E3, E8).
- **Resolution**: the browser joins only `web_render_network`, internal and with the isolated
  gateway modes, whose only other member is Core's API, and publishes no port. Its page's requests
  still pass Core's policy, and leave through the agent egress plane (017 research D8).
- **Regression tests**: `test_outbound_gateway.py::test_the_browser_and_searxng_each_share_an_internal_network_with_cores_api_only`,
  with `test_mcp_web_and_favicon_connections_are_tunnels_of_the_plane_to_the_pinned_address` for
  the page's requests. The real-engine probe of CI (`tests/sandbox_isolation/agent_egress_network.py`)
  renders a page through the real browser and checks that its container reaches no public address.
- **Guard**: M-GWY06-01, M-GWY06-02, M-GWY06-06 and M-GWY06-07 (the browser on the platform's
  network, a way out, a generated stack that puts it back, a published port), with M-TOL-23.

### GAP-61: SearxNG shared the platform's network, reached the internet directly and kept its cache in the platform's Redis (closed)

- **Where it was**: every shipped compose file and SearxNG's shipped settings
  (`docker/searxng/settings.yml`).
- **Impact**: SearxNG, whose queries a model writes, sat on the platform's shared network beside
  its stores, connected to any host on the internet itself, and used the platform's Redis, which
  has no password, for its own state: a flaw in SearxNG or one of its engines reached the
  platform's services and the internet with nothing between them (INV-GWY-05, INV-GWY-06; 017
  research E6, E8).
- **Resolution**: SearxNG joins only `search_network` (internal, isolated, Core's API its only
  other member). Its settings send every connection to a relay that runs in SearxNG's own network
  namespace, listens on its loopback only and passes bytes to the plane's search socket, which
  forwards only `CONNECT` to port 443 of a listed host name that the plane resolves itself, every
  answer public. Its settings turn Redis off, and it no longer waits for the platform's (017
  research D9).
- **Regression tests**: `test_outbound_gateway.py::test_searxngs_only_way_out_is_its_relay_and_it_keeps_nothing_in_the_platforms_stores`,
  `test_the_search_socket_forwards_only_connect_to_port_443_of_a_listed_name_it_resolves_itself`
  and `test_the_browser_and_searxng_each_share_an_internal_network_with_cores_api_only`.
- **Guard**: M-GWY05-01 to M-GWY05-08 (the search socket's names, port, method and resolution,
  its bound in all, and the relay's listener, user and use) and M-GWY06-03 to M-GWY06-05,
  M-GWY06-08 and M-GWY06-09 (SearxNG on the platform's network or in its Redis, the relay outside
  its namespace, a gateway on the host, engines around the relay).

### GAP-62: outside coding sessions no bound per owner or per Run limited what a tenant's tools fetched, and no record named the connections (closed)

- **Where it was**: `services/web_egress.py` (`PinnedWebEgress`) and
  `orchestration/mcp_outbound_transport.py` (`McpOutboundTransport`), whose only limits were each
  call's own.
- **Impact**: a Run's tools could open as many connections as their own limits allowed, for any
  number of Runs of one owner at once, and nothing recorded which owner's connection went where:
  one tenant could take the platform's outbound capacity, and an operator could not tell afterwards
  whose tools had reached a host (INV-GWY-04; 017 research E9, E12).
- **Resolution**: the plane checks the bounds per owner, per Run and in all before a tunnel opens,
  and its purpose's bytes, life and idle time while it lasts; it refuses or cuts beyond them with a
  fixed reason that Core reports as today's refusal, and writes one record line per tunnel
  (`agent_egress_tunnel`) with the owner's pseudonym and no path, query, header or body. The
  operator can only set other positive bounds (017 research D11).
- **Regression tests**: `test_outbound_gateway.py::test_tunnels_are_bounded_per_owner_per_run_and_in_all_before_they_open`,
  `test_each_tunnel_is_recorded_once_with_its_fields_and_nothing_it_carried` and
  `test_a_tunnel_past_its_bytes_its_life_or_its_idle_time_is_cut`.
- **Guard**: M-GWY04-01 to M-GWY04-14 (each bound left out or counted wrongly, a bound of 0, a
  tunnel past its bytes or life, a record that shows what a tunnel carried or leaves out its Run,
  and a reached bound reported as an unreachable destination).

### GAP-63: the git proxy imported the coding egress proxy's modules for its wall, privileges, destinations and private networks (closed)

- **Where it was**: `gitproxy/__main__.py`, `gitproxy/host.py` and `gitproxy/proxy.py`, which
  imported `egress/wall.py`, `egress/private.py` and `egress/proxy.py`.
- **Impact**: two planes with different credentials shared code by importing each other's
  modules: a change made for one plane changed the other's wall or destinations, and nothing
  showed which code a plane really ran (INV-ARC-04; 017 research E10).
- **Resolution**: the wall, the private networks, the host names, the destinations and the
  record's helpers live in the shared core package `outbound`, which the three planes import and
  which imports none of them; an import check over the planes, the core and principle VI's rules
  module keeps it so (017 research D1 and D12). The move changed no behaviour: the 16 required
  mutants of the moved code were relocated and killed again.
- **Regression tests**: `test_outbound_gateway.py::test_the_outbound_planes_share_one_core_and_import_nothing_of_one_another`.
- **Guard**: M-ARC04-01 to M-ARC04-04 (a plane importing another, the core importing a plane, a
  plane or the rules module taking in a library that they must not).

### GAP-64: SearxNG's secret key was fixed in the shipped settings, and the generated key was passed under a name that SearxNG does not read (closed)

- **Where it was**: SearxNG's shipped settings (`docker/searxng/settings.yml`), which held a
  `secret_key`, and the shipped compose files, which passed the deployment's generated key as
  `SEARXNG_SECRET_KEY`.
- **Impact**: every deployment ran SearxNG with the same secret key, published with its settings:
  SearxNG reads its key from `SEARXNG_SECRET`, so the key that each deployment generated never
  replaced the fixed one (INV-AUT-18; 017 research E7).
- **Resolution**: the shipped settings hold no secret key; compose passes the deployment's
  generated key (`SEARXNG_SECRET_KEY` in its settings, required) to SearxNG as `SEARXNG_SECRET`,
  and no container receives a variable named `SEARXNG_SECRET_KEY`. Core's setup tool still
  generates the key for a new deployment (017 research D9). INV-AUT-18 is restated.
- **Regression tests**: `test_outbound_gateway.py::test_searxngs_secret_key_comes_from_the_deployments_settings_never_a_shipped_file`.
- **Guard**: M-AUT18-03 to M-AUT18-05 (the key back in the shipped settings, passed under the
  name that SearxNG does not read, or no longer generated).

## Gaps of the second reading of the coding agent (closed on 2026-12-21)

The maintainer asked, after the coding agent (016) and the outbound gateway (017) had been merged, for
the merged code to be evaluated once more. It was read again as it stood, and the real application was
started with a scripted model behind it and asked at its routes. Every new test fails on the code
before its fix; the guards are in `tests/invariants/mutation/kill_list_review.yaml`.

### GAP-65: no Run that was asked for at the completions route got its Agent Mode attempt or its coding tool (closed)

- **Where it was**: `orchestration/engine/orchestrator_core.py` (`process_conversation`), which
  loaded its Assistant's settings before it took its Assistant from the call, and
  `orchestration/engine/inference_arbiter.py`, which builds the worker of every Run that is asked
  for at `POST /v1/completions` and gives it no Assistant.
- **Impact**: the settings were always empty, so an Agent Mode Run ran as ordinary chat, with no
  attempt, lease, checkpoint, turn budget over its calls or record of its actions (INV-HRN-01), and
  a coding Run's model was offered no tool and answered as if it had none (INV-COD-01), on every
  provider. Nothing ran outside a rule: the sandbox admits no call without an attempt. The proofs of
  the harness and of the coding tool gave the worker its Assistant when they built it, which the
  application does not.
- **Resolution**: the engine takes its Assistant from the call before it reads any setting. The
  activation is proved on the worker that Core's own route, arbiter and selector build.
- **What a deployment sees**: from the first Core release that holds this, every Run of an Assistant
  in Agent Mode runs in the harness of spec 014, which none did before, and the coding tool works
  for every owner whose Assistant declares it, within the deployment's limits
  (`CODING_ENVIRONMENTS={}` keeps it off; 016 contracts/workspace-session.md, sections 5 and 6).
- **Regression tests**: `test_agent_harness.py::test_the_worker_core_builds_for_each_provider_runs_an_agent_mode_run_in_the_harness`,
  `test_coding_agent.py::test_a_coding_run_asked_for_at_the_route_reaches_its_model_and_its_sandbox`
  and `test_coding_condensation.py::test_an_agent_mode_run_asked_for_at_the_route_is_accounted_on_every_managed_family`.
- **Guard**: M-HRN01-07.

### GAP-66: a call that was never answered made every later coding Run of its thread fail (closed)

- **Where it was**: `services/coding_condensation.py` (`Conversation`), which builds what each model
  call of a coding Run sees.
- **Impact**: a Run that its owner cancels while a command works leaves the call without an answer,
  the command may still answer behind the owner's next message, and a worker that had lost its Run
  could answer a call that recovery had answered (GAP-71). Providers refuse a call without its
  answer, an answer in another place and a second one, and the context sent such a thread as it was
  stored: every later Run of the thread failed at its first model call, with its workspace out of
  reach (INV-COD-12).
- **Resolution**: the context orders each answer directly behind its call, counts the first one,
  gives a call that has none the words that recovery stores for an unknown outcome (INV-HRN-09) and
  leaves out a tool message that answers nothing, in what is sent, in its measured size and in what
  a summary is written from. The thread keeps what happened. An ordinary Run's context is unchanged
  (GAP-53).
- **Regression tests**: `test_coding_condensation.py::test_each_call_is_sent_with_its_one_answer_right_behind_it_whatever_the_thread_holds`
  and `test_exchanges_without_an_answer_or_with_a_late_one_are_condensed_as_whole_ones`.
- **Guard**: M-COD12-09 to M-COD12-18.

### GAP-67: a workspace could be emptied or removed while it was in use (closed)

- **Where it was**: `sandbox/services/coding/workspaces.py` (the record's reader, `ensure`, `expired`
  and `push_undo`) and `sandbox/services/coding/service.py` (`session_live`, `sweep`).
- **Impact**: at most 64 KiB of a workspace's record were read, and the record holds the undo history
  of every edited file, bounded for each file only, so past some hundreds of edited files it could
  not be read back. The next call then took the workspace for one that does not exist and replaced
  it with an empty one, and the next sweep took it for one that was last used in 1970 and removed
  it: work that no push or export had taken out was lost (INV-COD-04). The sweep, a deletion and an
  import also took a workspace for free while a session was being opened on it, and the sweep while
  a transfer worked on it (INV-COD-05).
- **Resolution**: the undo history holds at most 1,000 changes and 64 MiB over all files, the file
  edited longest ago giving up its oldest change first (INV-COD-06, INV-COD-07); a record of up to
  1 MiB, several times what a full history takes, is read; one that is there and cannot be read
  refuses the call in fixed words and keeps the workspace until its retention has passed since its
  directory last changed; a session that is being opened holds its workspace, and the sweep passes
  over one that is in use in any way.
- **Regression tests**: `test_coding_agent.py::test_a_workspace_reads_its_record_back_however_many_files_a_run_edits`,
  `test_a_workspace_whose_record_cannot_be_read_is_refused_and_never_emptied`,
  `test_a_workspace_without_a_record_that_can_be_read_is_kept_as_long_as_any_other`,
  `test_a_workspace_is_in_use_while_a_session_opens_on_it_or_a_transfer_fills_it` and
  `test_the_undo_history_is_bounded_and_the_file_edited_longest_ago_forgets_first`.
- **Guard**: M-COD04-15 to M-COD04-19, M-COD05-18, M-COD06-06, M-COD06-07, M-COD07-03 and M-COD07-04.

### GAP-68: one request of a guest could stop a proxy that every session shares (closed)

- **Where it was**: `egress/proxy.py` (`_exchange`), `gitproxy/pack.py` (`read_commits`,
  `apply_delta`) and `gitproxy/proxy.py` (`_receive`).
- **Impact**: the egress proxy read the whole head of a request again for each of its headers, on
  the event loop that serves every session, so a head of thousands of headers held all of them for
  seconds (INV-COD-16). The git proxy looked through all the deltas of a pushed pack once for each
  link of a chain, so a small pack whose deltas come backwards held a thread for minutes; it built a
  delta before it asked whether what the delta makes may be kept, so some kilobytes could make it
  build gigabytes; and it walked the pushed history on its event loop (INV-COD-21). One owner's
  guest could so slow or stop the network and the git of every other owner's sessions.
- **Resolution**: what a head's `Connection` names is read once; each delta waits for its base by the
  base's id and is applied once, whatever the order of the pack; the size that a delta states is
  asked of the bytes that may be kept before a byte is built, and a delta that makes more than it
  states is refused at that step; the history is walked on a thread.
- **Regression tests**: `test_coding_egress.py::test_the_work_on_a_requests_headers_grows_with_their_number_and_no_faster`,
  `test_coding_git.py::test_the_pack_readers_work_grows_with_the_pack_in_whatever_order_it_comes`,
  `test_a_delta_is_asked_for_its_size_before_a_byte_of_it_is_built` and
  `test_a_push_is_read_and_proved_beside_the_proxys_other_connections`. They count the work, not the
  time.
- **Guard**: M-COD16-09, M-COD16-10 and M-COD21-15 to M-COD21-19.

### GAP-69: the egress proxy's cache could keep an answer to a credential, and an erased owner's download (closed)

- **Where it was**: `egress/proxy.py` (`_exchange`, `_forward`, `_forget`).
- **Impact**: whether an answer may be kept was decided before the host's name was resolved, and
  Core may hand a session its owner's credential in between: the answer to a request that left with
  the credential was then kept and given to the same owner's sessions that carry none. The `forget`
  of an erased account dropped what was kept, while a download that was arriving, or that an open
  session of the account began afterwards, was kept, for at most an hour. No other owner was ever
  given either (INV-COD-31).
- **Resolution**: an answer is kept only when its request left without a credential, and the sessions
  of an owner whose account is forgotten keep nothing more. The guest is served as before.
- **Regression tests**: `test_coding_egress_cache.py::test_a_download_whose_credential_came_while_it_began_is_not_kept`
  and `test_an_erased_owners_sessions_keep_no_download_that_ends_or_begins_after_the_forget`.
- **Guard**: M-COD31-111 to M-COD31-113.

### GAP-70: a body with an unexpected JSON value answered a plain 500 instead of the route's refusal (closed)

- **Where it was**: `services/openai_compat_service.py`, `services/openai_responses_service.py`,
  `services/anthropic_messages_service.py` and `routers/coding_credentials_router.py`.
- **Impact**: a list or an object where one word belongs was looked up in a set, which Python refuses
  with an error that nothing caught, and a body that nests deeper than JSON can be read raised
  another: the caller got a plain 500 in place of the dialect's error object that names the
  parameter, or of the fixed text (INV-INF-11, INV-INF-15, INV-INF-16, INV-COD-29). Nothing was spent
  and nothing leaked. A model that nested a call's input as deep ended a streamed Messages reply
  without its `error` event.
- **Resolution**: the three dialects read a body and compare a word in one way that takes any JSON,
  and a call's input that cannot be read fails the reply like any input that is not a JSON object.
- **Regression tests**: `test_openai_compat.py::test_a_body_with_any_json_anywhere_gets_the_dialects_refusal_and_never_a_plain_500`
  and `test_the_callers_messages_reach_the_model_in_order_and_its_calls_come_back_whole`, and
  `test_coding_credentials.py::test_a_body_that_is_not_valid_is_refused_in_fixed_words_that_never_repeat_it`.
- **Guard**: M-INF11-10, M-INF11-11, M-INF15-22, M-INF16-38, M-INF16-39 and M-COD29-71.

### GAP-71: a worker that had lost its Run could still write into its thread (closed)

- **Where it was**: `services/message_service.py` (`submit_tool_output_internal` and
  `save_assistant_message_chunk`), which store what the engine adds to a thread, and their callers in
  `services/native_execution_service.py` and `orchestration/mixins/consumer_tool_handlers_mixin.py`.
- **Impact**: the engine's writes to the Run and to its Actions name the attempt that writes and are
  refused once a newer one exists, but its messages named none. A worker that was only slow, and was
  taken over meanwhile, so still stored what it was working on beside what the new attempt wrote
  (INV-HRN-08): its tool's answer to a call that recovery had closed, its model's reply, the text of
  a refused call and the error that it met. Providers refuse the second answer, so the new attempt
  and every later ordinary Run of the thread would fail. No deployment met it, because no Run that
  was asked for at the route had an attempt to lose (GAP-65).
- **Resolution**: a message of the engine names its attempt too, and is checked under the attempt's
  row lock in the transaction that stores it: it lands before the takeover or not at all, and the
  engine that is refused stops with its fixed text. A message that an owner or a client writes names
  no attempt and is never refused.
- **Regression test**: `test_agent_harness.py::test_a_worker_that_was_taken_over_can_no_longer_write_the_thread`.
- **Guard**: M-HRN08-29 to M-HRN08-34.

### GAP-72: with the coding tool switched off, nothing deleted the workspaces that were kept (closed)

- **Where it was**: `from_env` in the sandbox's `services/coding/service.py`, which built a service
  without its settings whenever one of them was not valid, `services/coding/environments.py`, which
  took `CODING_ENVIRONMENTS={}` for such a setting, and the account drain of `routers/v1.py`, which
  looks at the coding workspaces only when it has the settings.
- **Impact**: `CODING_ENVIRONMENTS={}` is how an operator keeps the coding tool off, and it did start
  nothing. But a workspace that an owner had from before was then kept for good (INV-COD-04): the
  sweep at the end of the retention did nothing, the owner's own deletion was answered with a 503, the
  deletion of the thread left it to the retention, and the erasure of the owner's account was
  reported as drained while the owner's files stayed on the volume, against principle II. Any other
  coding setting that is not valid did the same until it was corrected. Found by trying the switch
  that this change documents. A deployment that never had a workspace lost nothing.
- **Resolution**: `{}` is an empty list of environments and no error; a service that starts no
  session keeps its settings as long as the limits can be read, and goes on deleting: at the end of
  the retention, for the owner, with the thread and for an erasure. With a limit that is not valid it
  removes nothing for a retention that it may not know and refuses an owner's deletion in words, but
  the drain still finds the workspaces, because their directory is read apart from the limits. When
  that directory is what is not valid, the erasure stays pending and says so.
- **Regression tests**: `test_coding_agent.py::test_an_erasure_reaches_the_workspaces_whatever_the_coding_settings_say`,
  asked at the sandbox's own route, and
  `test_a_coding_tool_that_is_off_starts_nothing_and_still_deletes_what_it_kept`.
- **Guard**: M-COD04-20 to M-COD04-24.

## Gaps of a Run's writers on MySQL (closed on 2026-12-22)

With GAP-65 closed, every Agent Mode Run of a deployment gets an attempt, which several parties write
to at the same moment: the engine, the owner, a client that answers a tool, another worker, the
recovery program, the sandbox and, in a research tree, its workers. The suite runs on SQLite, which
ignores row locks, and the documents said of their order that it was read and not run (014 research,
M6). So it was run: the services of the real application, then the application itself with a scripted
model, on a MySQL 8.0 server set up as its official image runs it (REPEATABLE READ, row-based binary
log). Each line below is one meeting of two of those parties on one Run, 40 times unless it says
otherwise, on the code before the change and after it.

| Meeting | Before | After |
|---|---|---|
| the owner's cancel and the engine's new Action, the start of its turn or its checkpoint | the cancel failed 40 times of 40, in each of the three | it never failed |
| the owner's cancel and a coding session's report | the cancel failed 39 times | it never failed |
| the owner's cancel and a client's answer | the cancel failed 17 times, and the answer was recorded after the Run's end the other 23 | neither happened |
| the owner's cancel and a worker that begins the Run | an attempt was left running in the cancelled Run, 40 times | none was |
| another worker's takeover of a silent worker's Run, and that worker's late write, or a client's answer | the takeover failed 30 times, and 34 | it never failed; where the write came first, it was told that a worker holds the Run |
| one answer from two callers | it was recorded twice, 40 times | once, each time |
| two workers that ask for one Run that waited for its client (60 times) | both executed it, 60 times | one did, and the other was told so |
| two workers that ask for one new or abandoned Run (60 times each) | the second got an error that nobody had planned, for which its engine fails the Run that the first had begun, 120 times | it was told that a worker holds the Run |
| the cancel of a research tree and a worker's model call (60 times) | the cancel failed 16 times | it never failed |
| eight equal calls of a research tree at one moment, where the budget allows three (10 trees) | all eight were admitted, in each tree | three, in each |
| cancels of 120 Runs whose workers write without a pause | 87 failed | none did |
| cancels of 120 busy Runs through the application's own route, eight at a time | 16 answered a plain 500, and the Run went on | each answered 200 and ended its Run |

### GAP-73: on MySQL a cancel failed when it met a write of the Run's worker (closed)

- **Where it was**: every write of the engine's session (`harness/session.py`) and the hooks of the
  Run and Action services (`harness/hooks.py`), the sandbox's report
  (`routers/sandbox_auth_router.py`), and the retirement of a research worker and the cancel of its
  tree (`services/native_execution_service.py`).
- **Impact**: an event and an Action name their Run by a foreign key, so MySQL locks the Run's row
  for each. These writes took the attempt first and came to the Run's row with their event, while a
  cancel holds the Run's row and waits for the attempt. MySQL ends one of two transactions that wait
  for each other, and it ended the cancel: the owner got a plain 500, and the Run went on
  (INV-HRN-06). A takeover, an owner's decision, a client's answer and the cancel of a research tree
  failed the same way. No Agent Mode Run that was asked for at the route had met it, because none
  had an attempt (GAP-65); a research tree could.
- **Resolution**: every transaction that writes to a Run's record takes the Run's row before the
  attempt's, and the cancel of a research tree takes the workers' Runs before their root's, as a
  worker's own delegation and model calls do (PI-22).
- **Regression tests**: `test_run_record_locks.py::test_every_writer_of_a_run_takes_its_rows_in_the_same_order`
  (36 writers, each read off the statements that it sends) and
  `test_a_session_that_opened_while_its_run_was_cancelled_is_not_recorded`.
- **Guard**: M-PI22-05 to M-PI22-07, M-PI22-21, M-PI22-24 and M-PI22-26.

### GAP-74: on MySQL a writer that had waited for a Run decided from what it had read before (closed)

- **Where it was**: the start of a session (`_open` in `harness/session.py`), a new Action
  (`action_created` in `harness/hooks.py`), an answer (`update_action_status` in
  `services/actions_service.py`) and the budget of a research tree (`research_control` in
  `services/native_execution_service.py`).
- **Impact**: at MySQL's default isolation level a transaction goes on seeing the rows as they were at
  its first plain read, also after it has waited for a lock, and some of these did not look again at
  all. Two workers could execute one Run (INV-HRN-08), a Run that its owner had just cancelled got an
  attempt that nothing ever ended (PI-15), an engine began an Action in a Run that had ended
  (INV-HRN-06), one answer was recorded twice or after the Run's end (INV-HRN-03), and a research tree
  went past its budget.
- **Resolution**: each of these transactions asks for READ COMMITTED before its first statement
  (`db/isolation.py`), takes the Run's row and then looks again. An engine whose new Action waited
  for its Run's end is told so (`HarnessEnded`) and stops as it does at its own check of the status.
  A server whose binary log is set to statements refuses a write at that level; row-based, MySQL's
  default since 5.7, and mixed do not.
- **Regression tests**: eight of `test_run_record_locks.py`, in each of which another writer commits at
  the moment when this one would wait: a worker that waited for a cancel, two workers for one Run, a
  new Action after a cancel, an answer after a cancel, one answer from two callers, a cancel that finds
  what began while it waited (an Action, an attempt), and a write after a takeover.
- **Guard**: M-PI22-01 to M-PI22-04, M-PI22-08 to M-PI22-18, M-PI22-20, M-PI22-23, M-PI22-25,
  M-PI22-27 and M-PI22-29 to M-PI22-32.

### GAP-75: on MySQL the first writes of different Runs refused each other (closed)

- **Where it was**: `reserve_epoch` in `services/execution_ledger_service.py`, `reserve_attempt` in
  `services/inference_usage_service.py`, and `link_research_delegation` and
  `reserve_execution_actor` in `services/native_execution_service.py`.
- **Impact**: each looks for a row with a locking read before it writes it. One that finds nothing
  locks the gap where the row would go, at MySQL's default isolation level, for every other
  transaction whose row would go there too, and two that did so ended one of them, although they
  belonged to different Runs of different owners, whose caller was told that the Run had failed. The
  fewer rows a table holds, the wider the gaps. On new tables 26 of 120 starts of Runs and 30 of 120
  claims of model calls that came six at a time failed, and 27 of 80 supervisors and 14 of 80
  delegations of research trees that came eight at a time; on tables of some thousand rows none of as
  many did. An ordinary Run's model calls are claimed too, so this one did not need Agent Mode.
- **Resolution**: the same request for READ COMMITTED, whose locking reads lock the rows they find and
  no gap. After it none failed, on new tables and on full ones. A scan of Core's code fails when a
  transaction that writes to a Run's record begins without it.
- **Regression tests**: `test_run_record_locks.py::test_a_worker_that_starts_a_run_takes_its_row_first`
  and `test_no_transaction_of_core_writes_to_a_runs_record_without_the_request`.
- **Guard**: M-PI22-01, M-PI22-03, M-PI22-19, M-PI22-22 and M-PI22-28.
- **What these three did not do**: nothing in the repository ran a MySQL server, and the orders that do
  not concern a Run's record (erasure and admission, revocation and resolution) were still only read.
  Both ended the same day with T043, which found GAP-78.

### GAP-76: a cancelled run could carry the text of a failure (closed)

- **Where it was**: `update_run_fields` in `services/runs_service.py`, as `fail_run` in
  `utilities/safe_errors.py` calls it.
- **Impact**: the engine checks that nobody cancelled its run, and then writes the start of a turn, a
  wait or the end. A cancel that came between the two refused that write (409, INV-RUN-05). The
  engine took the refusal for a failure of the run and stored its words, `Cancelled Run cannot
  transition`, as `last_error`, after the cancel had cleared the field. The run stayed cancelled, but
  its owner was shown an error of it, in the run and in the progress of an Agent Mode run. Of the 120
  busy runs in the last line of the table above, 48 ended so after the other three gaps were closed.
  It needs no MySQL server and no Agent Mode: an ordinary run takes the same path.
- **Resolution**: `update_run_fields` takes the run's row for every caller and refuses the engine once
  the run is cancelled, as the status write does; the engine logs what it could not store. None of
  the same 120 runs carried a text. The client that reads the stream of such a run is still told
  `Cancelled Run cannot transition`, which is what happened.
- **Regression tests**:
  `test_agent_harness.py::test_a_cancel_that_the_engine_meets_at_its_own_write_is_no_failure_of_the_run`
  and `test_run_record_locks.py::test_a_failure_that_waited_for_the_cancel_is_not_written`.
- **Guard**: M-RUN-43 and M-RUN-44.

## Key check gap (closed on 2026-12-22)

### GAP-77: while Core checked an API key, it answered nobody else (closed)

- **Where it was**: `get_api_key` in `dependencies.py`, the one check behind every route that takes a
  key.
- **Impact**: the hash of a key is slow on purpose, about 230 milliseconds of a processor. The check is
  a coroutine and computed it there, on the event loop, the one thread that serves every request and
  every stream of the process. For that time no Run streamed a word and no other request was answered,
  and checks that came together stood in a queue. With twelve at once, on two processors, the process
  answered nobody for 3.3 seconds. A coding agent sends its key with every turn, so its turns, which
  are requests of their own and otherwise run side by side, held up each other and everyone else.
- **Resolution**: the check runs in a worker thread, at most one per processor at once and eight in all,
  and the requests beyond that wait without a thread and without a database connection. The same twelve
  checks hold up another request for 35 milliseconds at most and end in 1.9 seconds instead of 3.4,
  since both processors work on them. A missing or malformed key is still refused at once, with the same
  answers.
- **Regression tests**: `test_iam.py::test_another_request_is_answered_while_a_key_is_checked`,
  `test_no_part_of_a_key_check_runs_on_the_event_loop`,
  `test_a_burst_of_key_checks_takes_no_thread_and_no_connection_from_the_rest`, and
  `test_no_coroutine_of_core_computes_the_hash_of_a_key`, which reads Core's code for the next place.
- **Guard**: M-IAM11-01 to M-IAM11-06.
- **What it does not do**: a check costs a processor what it did before. A deployment that has to check
  more keys in a second than its processors can, about four for each, needs what research D12 leaves
  open.

## Gaps of requests that meet on MySQL (closed on 2026-12-22)

### GAP-78: two requests that met on MySQL could end with an error for one of them (closed)

T043 made the meetings of GAP-73 to GAP-75 into tests that run on a MySQL server with every change
([research D11](research.md)), and let the requests that write to no Run's record meet too. On the code
that had passed the review and the runs by hand, seven places were still wrong. All need two requests
within a few milliseconds, so one of them in production would have looked like chance; MySQL's error
reached the caller as a plain 500, and the work of that caller was undone.

| Where | What met | What happened |
|---|---|---|
| `ensure_user_api_key` in `services/admin_provisioning_service.py` | an application asks for two new accounts with a key, or twice for one | each search for an account that does not exist locked the gap where the other wrote its own; one of the two requests failed |
| `begin_erasure` in `services/account_erasure.py` | the deletions of two accounts begin | the same, at the erasure's receipt; one deletion failed |
| `revoke` in `services/provider_key_service.py` | an owner revokes a provider key, and a model call that uses it begins | the change of the fingerprint made MySQL check the key's reference to its owner, whose row the call held; the revocation failed and the key stayed in use |
| `revoke_key` in `services/api_key_service.py` | an owner revokes an API key, and the deletion of the account begins | the same, at the key's state; one of the two failed |
| `assert_current` in `harness/hooks.py` | a tool's answer is stored, and another worker takes the Run over | the write took the attempt by its id and the takeover by its number, so the two came to one row from two sides; one of them failed |
| `link_research_delegation` in `services/native_execution_service.py` | a research worker is handed out, and another worker takes the supervisor's Run over | the attempt was read before the wait for the Run; the worker was recorded under the attempt that had just ended, without an error |
| `delete_thread` in `services/threads_service.py` | a thread is deleted twice | the second found the thread, waited, and deleted what was gone; it answered 500 instead of 404 |

- **Resolution**: the owner's row comes before a key's, and the Run's before the attempt's, also where
  no line of Core reads the first one; the search for a row that may not exist yet begins with READ
  COMMITTED, which locks no gap (`db/isolation.py`), in a transaction of its own; and what a write
  depends on is read, or read again, under the lock.
- **Regression tests**: `test_mysql_meetings.py`, 156 cases: each of the 36 writers of a Run beside the
  owner's cancel, another worker and itself, and 48 meetings of the first writes of different Runs and
  of the requests that start work on a thread, delete one, ask for an account, issue, register and
  revoke keys, record a model call and delete an account.
- **Guard**: M-PI22-33 to M-PI22-37, M-RUN-45, M-CNV-30, M-IAM-44, M-IAM-45, M-PI02-03, M-PI02-04,
  M-PI18-08, M-INF02-04 and M-INF-13, which put back these seven faults, those of GAP-73 to GAP-75 and
  four that the code never had (a finished Run that goes back to work beside an admission on its thread,
  a key issued while the deletion of its account begins, a call's end that takes its record before its
  owner, and a repair that overwrites an end).
- **What it does not do**: more than two requests at once are not run, and the limits of research D11
  apply. Two faults were left: `UserService.find_or_create_oauth_user` has the one of the first line and
  no caller in Core, and of two requests that create an account with the same email at the same moment
  (`UserService.create_user`) the second is answered 500 instead of 409, on any database, while the
  first one's account stands.

## Pull requests in private repositories (closed on 2026-12-22)

### GAP-79: an owner could open no pull request in a private repository (closed)

- **Where it was**: `services/coding_git.py::open_pull_request`, which minted a token with
  `pull_requests` (write) and nothing else.
- **Impact**: GitHub opens a pull request only for a token that can read the two branches it names
  ([016 research](../016-coding-agent/research.md), O40). Anyone can read those of a public
  repository. In a private one GitHub refused every request (422), and the owner was answered
  `GitHub refused the pull request.` for a branch that the session had pushed and a base that was
  there. The clone, the pushes and the pull request that the owner opens on GitHub by hand were not
  touched. The scripted GitHub of the suite took any token that could write pull requests, so the
  proofs passed, and the first request for a private repository on GitHub itself showed it.
- **Resolution**: the token also carries `contents` (read), which the operator's app has in any case.
  It still cannot write the contents, is narrowed to the binding's repository, serves one request and
  is revoked before the answer. INV-COD-25 is restated. The scripted GitHub refuses in a private
  repository a token that cannot read its contents, with GitHub's own words.
- **Regression tests**: `test_coding_git.py::test_a_pull_request_opens_in_a_private_repository_as_in_a_public_one`
  (what GitHub answers the old token, and Core's request, in both kinds of repository) and
  `test_a_pull_request_is_opened_from_the_workspaces_own_branch_only_after_the_checks_in_their_order`,
  which checks every token that Core asks for.
- **Guard**: M-COD25-22 (a token without `contents`) and M-COD25-04 (one that may also write them).
- **What it does not do**: GitHub itself is not in CI. That the refusal had this cause is concluded
  from its status, the private repository and what other projects saw of GitHub's words, which Core
  does not log; a pull request opened in a private repository with this change is the last proof.

## What the coding agent's first trials beside another harness showed (closed on 2026-12-23)

The coding agent worked on a task of SWE-bench Verified beside OpenHands, on the same hosted model
([016 research](../016-coding-agent/research.md), E65). These are faults of Core's own, not of the
task's setup, and the trials say nothing about which of the two is better.

### GAP-80: a coding Run's model never saw again what it had written beside its calls (closed)

- **Where it was**: the base workers under `orchestration/workers/base_workers`, which saved a turn with
  native calls as `json.dumps(tool_calls_structure)` and dropped its text, and
  `services/message_service.py::get_identified_messages_internal`, whose message had no text to give.
- **Impact**: a model says what it found and what it tries next in the turn that calls the tool, and it
  met its own steps later without that. In the trial 16 of 46 turns had such words and none came back;
  the model made the same searches again and changed no file. The words had been streamed to the
  client, so nobody who watched the Run could see that they were gone.
- **Resolution**: the words are stored in the metadata of the message that holds the calls, and the
  context of a coding Run gives them as that message's text. INV-COD-35 is new. The content of the
  message stays its calls alone.
- **Regression tests**: `test_coding_model_calls.py::test_what_the_model_writes_beside_a_call_goes_back_to_it_with_the_call`
  (what every managed family's provider is sent for the next turn) and, since GAP-96,
  `test_coding_reply_ends.py::test_every_model_is_sent_what_it_did_and_what_came_of_it` (what the model of
  every worker is sent), in place of a test that read the workers' code.
- **Guard**: M-COD35-01 to M-COD35-26.
- **What it does not do**: how much a model gains by it is not measured. An ordinary Run's context
  leaves such words out as before, with the rest of what GAP-53 leaves open.

### GAP-81: one model answer that broke off ended a coding Run (closed)

- **Where it was**: `orchestration/engine/orchestrator_core.py::process_conversation`, which failed the
  Run at the first exception of a turn, and the clients below it, which raised every failure as the
  same kind of exception.
- **Impact**: a coding task is one model call after another, often fifty or more, so a fault that is
  rare for one answer is not rare for a task. One of about 120 calls of the trials broke off, and the
  Run failed with it. The workspace kept its files, but the owner had to notice the failure and ask for
  a new Run.
- **Resolution**: the clients mark a fault that says nothing about the request
  (`clients/call_faults.py`), and the engine asks again: at most three times in a row, after 1, 5 and 20
  seconds (since T149 of 016 only once in a row after an answer that had begun, because it is paid for).
  INV-COD-36 is new. A refusal, a whole answer that cannot be billed and a fault of Core's own
  end the Run at once, as before.
- **Regression tests**: `test_coding_model_calls.py::test_a_coding_run_asks_its_model_again_when_an_answer_breaks_off`,
  `test_a_coding_run_ends_when_asking_again_does_not_help` and `test_a_refusal_is_not_asked_again`.
- **Guard**: M-COD36-01 to M-COD36-23.
- **What it does not do**: Runs without the coding tool end at the first fault as before. A
  billing service that keeps the amount it held for a call that broke off keeps it once for each try.
- **A correction**: this section first said that coding Runs on the workers that report a failure to the
  client themselves (vLLM and Ollama, the Hermes and Llama workers, the text protocols of the default and
  DeepSeek workers) end at the first fault too. They were completed. That was read in the code and not run;
  GAP-93 found it, and since then the rule holds on every worker.

### GAP-82: the model was told `/workspace` in an environment whose workspace is elsewhere (closed)

- **Where it was**: `services/coding_tool.py::instructions`, whose second argument no caller gave.
- **Impact**: the model's first commands failed in an environment with a `workspace_path` of its own.
  The shipped environment has its workspace at `/workspace`.
- **Resolution**: Core reads the folder from the setting that the sandbox reads. INV-COD-01 is restated.
- **Regression test**: `test_coding_agent.py::test_the_model_is_told_the_folder_that_its_runs_environment_has`.
- **Guard**: M-COD01-20 and M-COD01-21.

### GAP-83: a coding Run lost a second of its own at every call (closed)

- **Where it was**: `orchestration/engine/orchestrator_core.py::process_conversation` (a pause of half a
  second at the end of every turn), `dependencies.py::_check_api_key` (the hash of the service's own
  key, a fifth of a second of a processor, each time the sandbox asked Core to admit a command), and
  four clients that were made for one call each and read the certificate authorities again
  (`clients/managed_billing_bridge.py` twice, `services/coding_tool.py`,
  `sandbox/services/core_artifacts.py`).
- **Impact**: with a model that answers at once and a command that does nothing, a step took 1.16 to
  1.19 seconds: two minutes in a task of a hundred steps. The hash and the certificates also took a
  processor for more than a quarter of that time, the certificates on the event loop that serves every
  other request.
- **Resolution**: a coding Run goes on at once; each process reads the certificate authorities once; the
  hash of the one key that Core's own services present is computed once and again after the key or its
  hash was replaced. The same step takes about 0.3 seconds, most of it the writes of the Run's record. The
  pause stays for every other Run, because nobody wrote down what it is for. INV-COD-37 and INV-IAM-12
  are new.
- **Regression tests**: `test_coding_model_calls.py::test_a_coding_run_goes_from_a_result_to_its_next_call_at_once`,
  `::test_the_clients_that_live_for_one_call_share_the_trust_store_of_their_process` and
  `test_iam.py::test_the_hash_of_the_services_own_key_is_checked_once_and_of_any_other_every_time`.
- **Guard**: M-COD37-01 to M-COD37-12 and M-IAM12-01 to M-IAM12-08.

### GAP-84: nobody told a coding Run's model how many steps it has or how a task ends (closed)

- **Where it was**: `services/coding_tool.py::instructions`, and `max_turns`, which an owner sets on the
  Assistant and which was copied into the Run and never read for it.
- **Impact**: the engine ends a Run after its last turn as failed, and the model did not know that there
  was a last turn, nor that a reply without a tool call is what ends a task. In the trials beside
  another harness no model of either harness ended one of eleven runs by itself; in one of ours the
  change that solved the task was in place at call 50, and the model went on checking it until call 100.
  An owner who allowed fewer turns got 200 all the same.
- **Resolution**: the instructions name the budget and say what ends a task, and from the middle of the
  budget on the newest result ends with the steps that are left (at first for that call alone; the line
  stays where it was since GAP-87). The budget is the
  owner's `max_turns` when it is more than one, and never more than 200. That a model solves more tasks
  or ends sooner with it is not proven here: that takes runs with a real model. INV-COD-38 is new.
- **Regression tests**: `test_coding_model_calls.py::test_the_model_is_told_its_steps_and_how_a_task_ends`,
  `::test_the_owners_budget_ends_a_coding_run` and
  `::test_the_budget_is_the_owners_within_what_the_platform_gives`.
- **Guard**: M-COD38-01 to M-COD38-16.

### GAP-85: no prompt cache could serve a coding Run (closed)

- **Where it was**: `orchestration/mixins/context_mixin.py`, whose six builders of a system message
  began it with the time of the call, to the second.
- **Impact**: a prompt cache serves the part of a context that begins like an earlier one. For a coding
  Run it served nothing: a provider that charges less for what it has cached charged every step in full,
  and a deployment's own model server worked through the whole conversation again at every step. The
  rules of condensation were written to keep that beginning the same. AWS names no such cache for the
  hosted model of the trials.
- **Resolution**: the system message of a coding Run names the time at which the Run began, at every
  call; a model that needs the present time has a terminal. What a cache saves is not measured here.
  INV-COD-37 is new. Every other Run, and the second half of a coding Run's calls, followed the same day
  (GAP-87).
- **Regression test**: `test_coding_model_calls.py::test_each_call_begins_with_all_that_the_call_before_it_was_sent`.
- **Guard**: M-COD37-09 to M-COD37-12.

## An import after the Files service's new storage (closed on 2026-12-23)

### GAP-86: no archive could be imported into a workspace (closed)

- **Where it was**: `routers/workspaces_router.py::put_workspace`, which handed the Files service's
  Samba client to `services/coding_workspaces.py::fetch_archive`.
- **Impact**: since the operator chooses where the Files service keeps its files
  ([018](../018-durable-object-storage/spec.md)), the service makes a client of the share only for a
  file that lies there and keeps none for others. The import got nothing and answered every owner
  `Failed to retrieve file.` (500), with the files on the local disk, in S3 and on the share alike, so
  no task could start from an archive. An empty workspace, a clone and every export worked, and no file
  was lost. The proofs of the import gave the route a stand-in of the Files service that still had a
  client, so they passed, and the inventory of spec 018 took the route for one that reads through the
  service. Core 1.82.0 and 1.83.0 have the fault.
- **Resolution**: `fetch_archive` gets the storage from the file's own record, as the ingestion of a
  knowledge source does, so an archive that was stored before the operator changed the storage is read
  where it lies. INV-COD-04 is restated.
- **Regression tests**: `test_coding_agent.py::test_an_import_reads_the_archive_where_the_files_service_stored_it`
  (the real Files service stores the archive and the route imports it) and, in Core's own tests,
  `test_coding_tool.py::test_an_archive_is_read_from_the_storage_that_its_record_names`, for each
  storage that a record can name.
- **Guard**: M-COD04-25 (the storage of new files instead of the record's) and M-COD04-26 (the share
  alone).
- **What it does not do**: S3 and the share are stand-ins in these tests. The code that speaks to them
  is the services package's and is tested there.

## What prompt caching showed (closed on 2026-12-23)

Some hosts of the managed models keep what they computed for a prompt and charge a small part of its
price when a later prompt begins with it. The maintainer asked why the platform gained nothing by it.
What such a host serves was read in its documentation and measured on one model
([016 research](../016-coding-agent/research.md), E68 and O43); what the platform does for it is in
[prompt-caching.md](../007-inference-accounting/contracts/prompt-caching.md).

### GAP-87: a prompt cache could serve no Run but the first half of a coding Run (closed)

- **Where it was**: `orchestration/mixins/context_mixin.py::_today` (the time of each call, to the
  second, in the first line of every context), `orchestration/mixins/condensation_mixin.py` (the line of
  steps left, taken back at the next call), `utilities/conversation_truncator.py::truncate` (a history
  cut to fit, so it began at another message at every call) and `cache/message_cache.py` (the oldest of
  two hundred messages dropped with each new one).
- **Impact**: no answer was wrong. On a host that charges less for what it serves again every call of a
  chat was charged in full, and on one that also charges for what it stores, a quarter more than that.
  The strictest of these hosts serves a request only when it begins with the whole of an earlier one, so
  the smallest of the four changes cost everything there.
- **Resolution**: what a Run sends its model grows at its end. One clock serves all the calls of a Run, by
  the hour where the host may serve a prompt again; the line of steps left stays where it was; on such a
  host a history is cut by quarters of its budget; and the history in Redis loses fifty messages at a
  time. INV-RUN-08 is new, INV-COD-37 and INV-COD-38 are restated.
- **Regression tests**: `test_prompt_cache.py::test_each_run_of_a_chat_goes_on_from_all_that_the_one_before_was_sent`,
  `::test_a_run_that_waited_for_its_client_goes_on_from_its_last_call`,
  `::test_a_chat_that_no_longer_fits_is_cut_in_steps_where_a_prompt_is_served_again`,
  `::test_a_long_history_is_the_threads_end_and_begins_at_the_same_message_for_a_while` and
  `test_coding_model_calls.py::test_each_call_begins_with_all_that_the_call_before_it_was_sent`.
- **Guard**: M-RUN08-01 to M-RUN08-20 and M-COD38-17 to M-COD38-22.
- **What it does not do**: it saves nothing where a host has no such cache (GPT-OSS and the Qwen models on
  Bedrock). On a host that has one the model is told the hour and not the minute, and a chat that has
  filled its budget is sent between three quarters of it and all of it. What still begins anew is in the
  contract, section 7; what a real task saves is not measured yet.

### GAP-88: one owner's request could be served from another owner's in a managed model's prompt cache (closed)

- **Where it was**: `clients/unified_async_client.py::_stream_chat_completion`, which sent each request as
  the caller or the Run had written it, with the operator's one key.
- **Impact**: such a cache is kept per account, and all owners of a deployment share the operator's. An
  owner who sent a text of about a thousand tokens or more through a compatible route could see in
  `cached_tokens`, or in the time that the answer took, that another owner had sent the same text shortly
  before. No text of another owner could be read. The Runs' requests were told apart by chance, by the
  second in their first line, which GAP-87 took away.
- **Resolution**: every request to a model whose host may serve a prompt again begins with a mark that is
  its owner's alone, a digest that tells the provider nobody's id, at the head of the system message and
  of the first tool's description. The one transport of the managed models adds it. INV-INF-18 is new.
- **Regression tests**: `test_prompt_cache.py::test_no_two_owners_requests_begin_alike_where_a_prompt_is_served_again`,
  `::test_the_call_that_writes_a_summary_has_its_owners_mark_too` and
  `::test_a_callers_request_begins_with_the_mark_of_its_keys_owner`.
- **Guard**: M-INF18-01 to M-INF18-20 (with GAP-90).
- **What it does not do**: the model servers that an operator runs may reuse the start of a prompt too, and
  all owners of the deployment share them. That was not examined (contract, section 8).

### GAP-89: the first answer after a pause was given without the conversation before it (closed)

- **Where it was**: `cache/message_cache.py::append_message` and
  `routers/messages_router.py::_push_to_redis`, which appended a message to the thread's list in Redis
  whether the list was there or not.
- **Impact**: the list expires an hour after a Run last wrote to it. The first message after that began a
  new list, a Run's first call is made from the list, and so the model was sent that one message as the
  whole conversation. The assistant answered as if nothing had been said before, and went on so until a Run
  of the thread used a tool. The thread itself lost nothing. Coding Runs and the managed vision models read
  the database and were not touched.
- **Resolution**: both writers append only to a list that is there (`RPUSHX`), and the read that finds none
  loads the thread from the database. INV-CNV-10 is new.
- **Regression tests**: `test_prompt_cache.py::test_a_conversation_is_whole_again_after_a_pause` and
  `::test_no_message_begins_a_history_and_every_one_goes_on_with_it`. The pause was also played on a real
  Redis server with the code before and after the change.
- **Guard**: M-CNV10-01 to M-CNV10-06.
- **What it does not do**: a message that is written in the moment between a Run's read of the database
  and its storing of the list is missing from the list until that is loaded again, as it was before.

### GAP-90: a caller was not told what the model's host had stored in its prompt cache (closed)

- **Where it was**: `services/openai_compat_service.py::usage_body`, which
  `services/openai_responses_service.py` follows, and `services/anthropic_messages_service.py::usage_of`.
- **Impact**: the ledger and the settlement had the tokens that a host wrote to its cache, which cost more
  than plain input. The compatible routes did not show them, and the Messages route said `0` where its
  dialect has a field for them, so a caller could not see why a request had cost more than its tokens.
- **Resolution**: each of the three routes shows them where its dialect has a place (INV-INF-18).
- **Regression test**: `test_prompt_cache.py::test_what_a_host_served_and_stored_is_settled_and_shown_apart`.
- **Guard**: among M-INF18-01 to M-INF18-20.

## What five benchmark tasks on Ergo showed (closed on 2026-12-23)

Five tasks of a public benchmark were run on Ergo with this code, to see what its prompt cache saves and
how well it works. One of them was completed after a single call, with no command run and no file changed.

### GAP-91: a Run on Ergo could be completed with nothing done (closed)

- **Where it was**: `orchestration/workers/base_workers/ergo_base.py::ErgoBaseWorker`, which built its
  context without saying that its calls are data, and let every turn without a call complete the Run; and
  the message builders of `orchestration/mixins/context_mixin.py`, which left the text protocol out only
  where a worker said so, and not where an Assistant records decisions or has an engineer's role.
- **Impact**: Core knows two ways to give a model its tools. Ergo gets them as data, its calls come back as
  data, and its worker never reads one from the text (`NATIVE_STREAM_ONLY`). Its model was nevertheless
  told to write a plan and a decision record in tags and to wrap every call in `<fc>` tags as plain text,
  "or they will fail". Mostly it called its tools as data all the same: of 230 answers one obeyed. That one
  was a plan, a record and a command as text, which the Run took for the answer, so it ended as `completed`
  after one step. Chats and research on Ergo were told the same, and there a reader saw the call as text
  and nothing ran. The other managed models were told so only with decision records or an engineer's role.
  And a turn that held Ergo's reasoning alone, which PI-13 forbids to complete a Run, completed it: its
  worker did not flag such a turn, and PI-13, which lists the workers that do not, did not name it.
- **Resolution**: Ergo's worker asks for the message of the other managed models. One method,
  `ContextMixin._operational_protocols`, puts the instructions together for every role and leaves the
  blocks of the text protocol (`TEXT_PROTOCOL_INSTRUCTIONS`) out for a worker that takes calls as data
  alone. Ergo's worker flags an empty turn as Qwen's does. INV-RUN-09 is new and PI-13 is restated. The
  workers that read calls from the text say what they said.
- **Regression tests**: 6 functions of 19 cases in `test_run_completion.py`. The real engine and the real
  worker of each managed family run in every role with a scripted host, which looks at each request; a
  host's model that calls its tools in the way that it is told gets its first command carried out, which
  repeats the benchmark's Run; and every instruction with a tag of the text protocol must be known as one,
  so that a new one can't slip through. 14 of the cases fail on the code before the change.
- **Guard**: M-RUN09-01 to M-RUN09-19 and M-PI13-22 to M-PI13-25.
- **What it does not do**: a model may still write a call as text of its own accord. A managed model's Run
  then ends with that text as its answer, as before, because text that a model writes is never executed
  there.

## How a model's reply ended (closed on 2026-12-23)

In one of the five tasks Ergo reached its limit of output tokens eight times, and each time it was asked the
same question again. The rule for such replies was read once more, and every kind of worker that the engine
has was then driven through every end that a reply can have, with a scripted server behind the real clients.

### GAP-92: a reply that was cut off or broke off could end a coding Run as completed (closed)

- **Where it was**: `orchestration/engine/orchestrator_core.py::process_conversation`, which asked how a reply
  ended only where it held a tool call; `clients/vllm_raw_stream.py`, which gave every stream the finish reason
  `stop` at its end, and `training/inference_worker.py`, which wrote it into every reply; and
  `orchestration/mixins/condensation_mixin.py`, which took any text for a summary.
- **Impact**: a coding Run ends with the first reply that calls no tool. On the workers that read calls from
  the text (a deployment's own models, and those of Together AI and Hyperbolic) a reply that was cut off before
  its call was one, whether it held words or a call cut in the middle, so the Run was completed in the middle
  of its task, with the piece as the agent's message. So it was with an answer of which the provider withheld
  a part, that it gave up or that broke off, and a whole call in such an answer was run. A managed model was
  asked the same again, up to three times, and then its Run failed as an internal error. A summary that was cut
  off stood for everything that it covered in every later call.
- **Resolution**: one method, `_judge_turn`, asks for the finish reason of every reply before anything of it is
  stored. A reply that was cut off before it called a tool is not kept; the model is asked again and told what
  happened, in a message behind everything that it was sent before, which stays there in the Run's later
  calls. When the next reply is cut off too the Run fails in words that name the limit (since T149 of 016;
  first after three further tries). An answer that is only
  a part of one is a call that failed (GAP-81). Every client hands over the server's own reason. INV-COD-39 is
  new; INV-COD-11, INV-COD-13, INV-COD-28 and INV-COD-36 to INV-COD-38 are restated.
- **Regression tests**: 18 functions of 104 cases in `test_coding_reply_ends.py`, with those of GAP-93 and
  GAP-96, over the real engine, workers and clients of eleven kinds and a scripted server. 72 of the cases fail
  on the code before the change. For the summary,
  `test_coding_condensation.py::test_a_summary_that_is_no_whole_reply_is_none`.
- **Guard**: M-COD39-01 to M-COD39-28, M-COD36-24 to M-COD36-31, M-COD13-12, M-COD13-13 and M-COD28-97.
- **What it does not do**: a chat still ends with a reply that was cut off, as before. A Run that another
  worker takes over right after a cut-off reply is asked again without being told. Whether a model solves more
  tasks when it is told is not measured.

### GAP-93: a Run whose model call had failed was completed (closed)

- **Where it was**: `clients/vllm_raw_stream.py`, `clients/ollama_client.py` and the base workers for vLLM,
  Ollama, Hermes and Llama and for the text protocols of DeepSeek and the default worker, which sent the client
  an error frame of their own and returned; and eight workers that did so when a provider's key was missing.
- **Impact**: the engine takes a worker that returns for a model that has answered. So a Run, a chat's too,
  whose model server was away, refused the request, took too long or broke the connection off ended as
  `completed`. A program that reads the status saw a success with nothing done, and a coding Run was not asked
  again. On vLLM the thread kept `[vLLM error 503]` as the model's reply.
- **Resolution**: every worker of the engine raises what fails, and the engine alone decides how the Run ends:
  `failed`, with fixed words, a reason code and one error frame, after a coding Run has asked again where that
  may help. INV-RUN-10 is new, and PI-13 holds on every worker of the engine now.
- **Regression tests**: `test_coding_reply_ends.py::test_a_run_whose_model_call_failed_is_never_completed`,
  `::test_a_refusal_ends_a_coding_run_at_once`, `::test_a_run_without_the_key_of_its_provider_is_never_completed`
  and `::test_every_worker_asks_the_engine_what_its_turn_was_and_raises_what_fails`.
- **Guard**: M-RUN10-01 to M-RUN10-24 and M-PI13-26 to M-PI13-46.
- **What it does not do**: DeepSeek Flash, a model for chats alone, reads its stream beside the engine and is
  not covered. The Runs that were recorded as completed before keep that status.

### GAP-96: on four kinds of worker a coding Run's model never saw what its commands had answered (closed)

- **Where it was**: `services/coding_condensation.py::_answers_at_calls`, which leaves out a tool message that
  answers no call that it knows, and knew calls with ids alone.
- **Impact**: the default worker, the one for Together AI's DeepSeek models and those for NVIDIA and ServiceNow
  store a model's calls as it wrote them, as text without ids. Since GAP-66 was closed, in Core 1.81.1, 1.82.0
  and 1.83.0, a coding Run on them sent its model the calls and none of their results, and no error showed. The
  model could only call again or answer without knowing what its commands had said. On NVIDIA and ServiceNow no
  coding call ran at all, because their workers did not name the Run's owner, and so it was before.
- **Resolution**: the results behind a message with calls in its text are the answers to them. The model gets
  them as text, as the text protocol gives results, and the exchange is kept whole, completed, masked and
  summarised like any other. The two workers name the owner. INV-COD-12 is restated.
- **Regression tests**: `test_coding_reply_ends.py::test_every_model_is_sent_what_it_did_and_what_came_of_it`
  and `::test_calls_that_are_kept_as_text_and_their_results_are_one_exchange`.
- **Guard**: M-COD12-19 to M-COD12-25.
- **What it does not do**: a Run that such a model finished without its results stays as it was recorded.

## What the terminal answered in those tasks (closed on 2026-12-23)

The 430 calls of the terminal in seven of those Runs were read one by one: 110 were lost to a terminal that
said that it was busy or that answered for another command. No test had shown it, because no test let a
command go on after its call had given up and then asked for another one. The calls of two Runs were played
again on the code before the change, and gave the same answers.

### GAP-94: a command that was silent for 30 seconds held up the terminal, also when it had ended (closed)

- **Where it was**: `sandbox/services/coding/helper.py::Shell.run`, which gave up after 30 seconds without
  output whatever time the call had asked for, and looked for a command's end only while a call waited for it.
- **Impact**: a test run that is silent for longer than that is common. Its command went on, and from then
  on every new one was refused with `a command is still running`, also when it had long ended, until the
  model sent an empty command, input or a reset. The refusal did not say that nothing had been run. Three
  more ways led there or lost an end: a command that wrote more than the terminal holds once its call had
  given up never ended, because nobody read the terminal between two calls; `exec 3>&1`, which scripts use,
  took the descriptor on which the shell reported the ends; and a shell that had exited was replaced without
  a word. Every coding Run on every model met it, 66 times in those 430 calls. It cost steps and time, and
  touched no owner's data.
- **Resolution**: the helper reads the terminal between the calls too, and looks for the end before it
  refuses anything. A command that ended meanwhile holds up nothing: the next one runs, and its answer begins
  with how the one before it ended. A call that gives a timeout is given it. The refusal says that the
  command was not run, how long the other one has run and what can be done. The shell reports on a descriptor
  that no script takes, and one that ended is told with its command's exit code. INV-COD-40 is new.
- **Regression tests**: `test_coding_agent.py::test_a_command_that_ended_unnoticed_is_told_and_the_next_one_runs`,
  `::test_a_command_goes_on_and_ends_while_no_call_reads_its_terminal`,
  `::test_a_call_that_gives_a_timeout_is_given_it_however_silent_its_command_is`,
  `::test_a_command_that_takes_the_low_descriptors_still_ends`, `::test_a_command_that_was_not_run_is_told_so`
  and `::test_a_shell_that_ended_unnoticed_is_told_with_its_command`.
- **Guard**: among M-COD40-01 to M-COD40-30, with GAP-95's.
- **What it does not do**: a session has one terminal, so while a command really runs no other does. The
  model has to wait for it, interrupt it or start it in the background itself.

### GAP-95: the terminal could answer with the exit code of the command before (closed)

- **Where it was**: `helper.py::Shell._read_marker`, which took the first end that the shell had reported,
  without knowing whose it was, and `Shell.run`, which typed input into a terminal whose command had ended.
- **Impact**: the shell reports an end for every line that it reads. A line of input that came after the
  command had ended unnoticed (GAP-94), or that a command had left unread, was such a line, and its end stayed
  to be read. From then on each answer gave the end of the command before: its exit code, its folder and,
  with a slow command, its output. A test run that had failed was answered with `[exit code: 0]`, and a model
  could finish its task on that and tell the owner that the tests pass. In those 430 calls 44 answers gave
  another command's end, and two of them were test runs that had failed. The typed line was also run as a
  command that nobody had sent.
- **Resolution**: every command has a number, the shell reports its end under it, and only the end that is
  waited for is taken. What a command left unread is dropped at its end. Input for a command that has ended is
  not sent, and the answer says so.
- **Regression tests**:
  `test_coding_agent.py::test_input_that_comes_after_the_end_is_not_sent_and_later_answers_keep_their_ends`,
  `::test_what_a_command_leaves_unread_is_never_run_as_a_command`,
  `::test_a_line_that_slips_in_after_the_end_reports_no_end` and
  `::test_only_the_end_of_the_command_that_is_waited_for_is_taken`; in real gVisor
  `test_coding_sessions.py::test_every_answer_of_the_terminal_belongs_to_its_own_command_gvisor`.
- **Guard**: M-COD40-01 to M-COD40-30.
- **What it does not do**: the answers that earlier Runs stored stay as they are, so an exit code in the
  record of a Run from before the change may be another command's.

## What the command-line client's question shows (closed on 2026-12-23)

Found while the client was given the words for commands in the background.

### GAP-102: the command-line client asked for a yes without showing the command that it would run (closed)

- **Where it was**: `projectdavid-code` wrote `[terminal reset]` for every call that starts the shell anew. Such
  a call can bring the new shell's first command, and the line left that out.
- **Impact**: with `--approve`, a user who said yes to `[terminal reset]` had also said yes to a command that
  they had not seen, and it ran in the session's sandbox. The transcript of a Run without questions and the
  line of an explorer's call left it out as well. The editor mode showed it, as does any client that shows the
  frame's `command`. The user's own files still changed only after the yes to the diff at the end of the Run.
- **Resolution**: one function writes the line of a call for all three, with the command, and the question says
  what a yes does ("Run it?", "Reset it?", "Type it?", "Stop it?"). INV-COD-27 is restated.
- **Regression tests**: `test_coding_terminal.py::test_the_command_line_client_shows_all_that_a_yes_would_do` on
  the frames of the real engine, and the package's own `test_all_that_a_waiting_call_would_run_stands_above_the_question`.
- **Guard**: M-COD27-32 and M-COD27-33.
- **For a user**: until a version with it is installed, answer n to a question beneath `[terminal reset]`; the
  model is told so and can call again.

## What an owner decides on (closed on 2026-12-23 and 2026-12-24)

Found by a second independent reading of the coding agent's specifications against its code, and played on the
real client and engine.

### GAP-127: an owner was asked for a yes to a long call and was not shown all of it (closed)

- **Where it was**: `projectdavid-code --approve` (`cli/code.py::approval_lines`), which showed 40 lines of a new
  file and of each side of an edit, and Core (`coding_mixin.py::_proposed`), which cut each text of a waiting call at
  30,000 characters, head and tail kept, and sent every client the rest.
- **Impact**: a yes runs the whole call. A user who allowed a file of 61 lines had not seen the last 21, whatever they
  were; the client said how many were missing and had no way to show them. A command could begin with so many blank
  lines that it stood above the screen, or hold characters that are drawn as nothing, and with `> run.log` the question
  stood on the screen without its call. The model that writes such a call can follow what a file or a page says. All
  of it ran in the session's sandbox, and the user's own files changed only after the yes to the diff at the end.
- **Resolution**: what waits for a yes is sent and shown whole, every line of it, and the question says how long it is.
  What nobody would see is written out, a long blank stretch is named, and the call is written beside its question
  where the transcript goes to a file. The editor mode names such characters beside a diff. A call with a text of more
  than 30,000 characters is asked about by nobody and not run, and the model is told to do it in parts; both clients
  show their user why. INV-COD-27 is restated.
- **Regression tests**:
  `test_coding_agent.py::test_an_owner_is_shown_all_of_a_call_or_is_not_asked_and_nothing_runs`,
  `test_coding_outside.py::test_a_call_to_a_server_is_shown_whole_or_nobody_is_asked_and_it_never_leaves`,
  `test_coding_terminal.py::test_the_command_line_client_leaves_nothing_of_a_call_out_and_hides_nothing_in_it`,
  `test_coding_terminal.py::test_the_command_line_client_says_why_nobody_was_asked_about_a_call` and
  `test_coding_check.py::test_the_owner_who_approves_the_tests_is_shown_every_command_of_them`, and eleven in the
  package's own `test_code_cli.py` and `test_code_acp.py`.
- **Guard**: M-COD27-38 to M-COD27-54, M-COD27-74, M-COD50-27.
- **For a user**: until a version with it is installed, answer n to a question beneath `... more lines`; the model is
  told so and can write the file in parts.

### GAP-128: a yes that came late ran a command in another folder than its owner had seen (closed)

- **Where it was**: the sandbox's `services/coding/service.py::CodingService`, which opened a session for whatever
  call it admitted, and Core (`coding_mixin.py::_handle_coding_call`), which did not say for which one it was approved.
- **Impact**: a call that waits for its owner's yes keeps no session open, and a session closes after 600 s without a
  call, which is also how long a yes may take by default. A command that was approved after that ran at once in the
  workspace's top folder, without the variables of the shell for which it had been written, and only its answer said
  that the shell was new. `rm -rf ./*`, written behind `cd build` and approved for that folder, left nothing in the
  workspace. So did a session that ended for another reason while its owner decided. The workspace is the thread's
  own copy of the project: its remote repository and the user's own files were not touched.
- **Resolution**: Core names to the sandbox the last command that ran before, and a session in which that one did not
  run refuses the command, says that the shell is new, and is asked again by a model that knows it. The commands behind
  it in the same reply are refused without a question. The definition of `terminal` says that each task starts in a new
  shell. INV-COD-27 is restated.
- **Regression tests**:
  `test_coding_together.py::test_a_yes_that_comes_after_the_session_has_closed_runs_nothing_in_another_folder`, on
  Core's engine with the sandbox's own route, service and shell, and
  `test_coding_agent.py::test_a_yes_is_for_the_shell_in_which_the_last_command_ran`,
  `test_coding_agent.py::test_which_shell_a_command_was_written_for` and
  `test_coding_agent.py::test_a_call_that_follows_another_runs_in_no_other_session`.
- **Guard**: M-COD27-55 to M-COD27-73.
- **For a user**: until a version with it is installed, answer a question within a few minutes, or answer no; the model
  is told so and can ask again.

## What the egress proxy asks of a request (closed on 2026-12-23)

The code of the coding session's network was read once more against its contract, sentence by sentence, by a
reader who had not written either.

### GAP-107: the egress proxy asked less of a request than its rule says (closed)

- **Where it was**: `egress/rules.py::request_refusal` and `egress/proxy.py::_exchange`.
- **Impact**: INV-COD-16 says that a coding session's requests through the proxy are downloads and that no
  credential of the guest's leaves with them. The proxy held a request against that in part and passed on
  what it did not know, so the rule promised more than was checked. It concerns a deployment only where the
  operator turned network on for coding sessions, the owner is permitted and an Assistant asks for it, which
  are all off by default. The git proxy asked all that its own rule says.
- **Resolution**: the proxy asks what a download is, and no longer only what must not pass. A request with a
  body is git's fetch: to a repository that its host offered to the same session, on a path that every host
  reads alike, under the type of a fetch and with a body that is one. A credential of the guest's is refused
  in a header or in the query, under every name that git hosts and registries use. Of the other headers only
  those that a download uses reach the host, and of `User-Agent` the client's name and version number.
  INV-COD-16 is restated, with INV-COD-30 and INV-COD-31.
- **Regression tests**: `test_coding_egress.py::test_only_downloads_reach_the_host_and_never_a_credential`,
  `::test_a_request_with_a_body_is_a_git_fetch_or_goes_nowhere`,
  `::test_only_a_host_that_offers_a_repository_is_sent_a_fetch`,
  `::test_only_gits_own_question_makes_an_offer_and_only_for_the_session_that_asked`,
  `::test_a_fetch_names_its_repository_as_every_host_reads_it` and
  `::test_of_a_requests_headers_only_what_a_download_uses_reaches_the_host`; that downloads still work is
  `::test_a_real_git_clones_and_fetches_through_the_proxy`, the CI job `image` with the real internet, and
  the package clients that research E81 of 016 names.
- **Completed the same day (016 T160)**: the rules are held against a request's path and query in the one form in which
  the host is sent them (`::test_the_host_is_sent_the_target_that_the_rules_read`).
- **Guard**: M-COD16-11 to M-COD16-56, with the older ones of INV-COD-16.
- **For an operator**: a deployment whose coding sessions have network runs this version, or keeps network
  off for them (`CODING_EGRESS_ENABLED=false`) until it does.

## What an independent reading of the released code found (closed on 2026-12-23)

Readers who had not written the coding agent compared its released code with its specification, ran what
they doubted, and named the sentence of the contract that each finding breaks.

### GAP-108: the settings of the command-line client were not held to its user's (closed)

- **Where it was**: `projectdavid-code` started as any program does that imports the SDK, so what the SDK
  reads for a library's users held for it as well.
- **Impact**: the contract names the command's options, its environment and its own record as the sources of
  its settings, and nothing kept it to them. It concerns an installation inside of the checkout that the
  command works on. One outside of it was not affected, nor was a user who sets both the address and the key.
- **Resolution**: the command starts in a package beside the SDK's, which turns the reading off before it
  imports the SDK. INV-SDK-01 is new. What importing the SDK does for a library's users is unchanged.
- **Regression tests**: the four of `test_coding_cli.py`, which start the command as pip installs it.
- **Guard**: M-SDK01-01 to M-SDK01-05.
- **For a user**: until a version with it is installed, set `ENTITIES_BASE_URL` together with
  `ENTITIES_API_KEY`, or install the command outside of the checkouts it works on.

### GAP-109: a GPT-OSS reply that ended inside of its reasoning was charged and answered with an error (closed)

- **Where it was**: `clients/bedrock_gpt_oss_stream.py::ReasoningPrefix.finish`, which raised for every reply
  that had not closed its reasoning.
- **Impact**: GPT-OSS on Bedrock writes its reasoning into its text, between two tags. When its limit of output
  tokens cut it off before the second one, the compatible routes answered 502 after the call had been settled,
  and a Run ended as an internal error. Nobody was told that the reply had been too long.
- **Resolution**: only a reply that calls itself whole must have closed its reasoning. Any other is handed over
  with the reasoning that came and its own finish reason; a coding Run goes on after it (INV-COD-39).
  INV-INF-09 is restated.
- **Regression tests**: `test_openai_compat.py::test_a_reply_that_ended_inside_of_its_reasoning_is_handed_over`,
  `test_coding_reply_ends.py::test_the_model_is_told_that_its_reply_was_cut_off_and_goes_on_to_see_it` (its case
  of GPT-OSS) and `::test_a_reply_whose_reasoning_never_ended_is_asked_for_again`.
- **Guard**: M-INF09-08 to M-INF09-12, M-COD39-29, M-COD36-32 and M-COD36-33.

### GAP-110: on Ergo no summary could be made of a long coding task (closed)

- **Where it was**: `orchestration/mixins/condensation_mixin.py::_condensation_complete`, which asked with
  the options of each worker, and Ergo's had none.
- **Impact**: the managed transport refused the call before it was made, so the oldest part of a task that
  had outgrown the model's window (from about a million tokens on) was left out and nothing stood for it. On
  GPT-OSS the summary held the model's reasoning, which could also use up the summary's budget.
- **Resolution**: what a managed model is asked for comes from the registry, with 16,384 output tokens beside
  the summary's budget where the model reasons, and its answer is read as its other replies are. INV-COD-13
  is restated.
- **Regression test**:
  `test_coding_model_calls.py::test_each_family_is_asked_for_a_summary_as_for_its_other_replies`.
- **Guard**: M-COD13-07 (restated) and M-COD13-14 to M-COD13-18.

### GAP-111: a summary that could not be made was asked for, and paid, at every later step (closed)

- **Where it was**: `orchestration/mixins/condensation_mixin.py::_condense`, which cut the context to the
  model's budget after a failed summary, or not at all.
- **Impact**: the next call was over the start of condensation again. Where a summary failed for a lasting
  reason, each step asked for one with most of a window's text, and the owner paid for each. Every later call
  also began with another message than the one before it, so a prompt cache could serve none of them.
- **Resolution**: the next step asks again after one failure. After two in a row the oldest exchanges are left
  out down to the target of condensation, or as far as they can be. INV-COD-13 is restated.
- **Regression tests**: `test_coding_model_calls.py::test_a_summary_that_cannot_be_made_is_not_asked_for_at_every_step`,
  `::test_a_summary_that_failed_once_is_asked_for_again_before_anything_is_left_out` and
  `::test_a_run_goes_on_when_its_newest_exchange_alone_is_over_the_target`.
- **Guard**: M-COD13-19 to M-COD13-24.

### GAP-112: credit stayed held for calls that the provider had turned away or never received (closed)

- **Where it was**: `clients/unified_async_client.py::_stream_chat_completion`, which released a hold for a
  request that the provider had called invalid, and for no other.
- **Impact**: the billing service holds what the longest reply may cost before each call to a managed model. A
  provider that was busy (HTTP 429) or could not be reached left that hold in place, and only a review by hand
  gives it back. A coding Run asks again up to three times, so its owner could run out of credit that nobody
  had used.
- **Resolution**: both release the hold as soon as the attempt is recorded. Any other failure may have been
  served, and keeps it. INV-INF-09 is restated, and holds for a Run's calls as for the route's.
- **Regression tests**: `test_openai_compat.py::test_a_call_that_was_not_served_gives_its_hold_back_at_once` and
  `test_coding_model_calls.py::test_a_run_holds_no_credit_for_the_tries_that_were_not_served`.
- **Guard**: M-INF09-13 to M-INF09-18.

### GAP-113: a Run that its owner cancelled while it explored went on until its explorers had ended (closed)

- **Where it was**: `orchestration/mixins/coding_mixin.py::_explore`, which waited for its explorers alone.
- **Impact**: each explorer went on to call its model until it was done or its time was up (ten minutes by
  default). The owner, who had stopped the Run, paid for those calls, and the workspace stayed in use.
- **Resolution**: the call asks every second whether the Run still works. A cancelled one ends there and its
  explorers with it, as when its stream closes. INV-COD-28 is restated.
- **Regression tests**: `test_coding_agent.py::test_the_owners_cancel_stops_a_run_while_it_explores` and
  `::test_explorers_go_on_when_their_runs_state_cannot_be_read`.
- **Guard**: M-COD28-98 to M-COD28-101.

### GAP-114: a completion of the compatible routes was paid for and then answered with a plain 500 (closed)

- **Where it was**: `routers/openai_compat_router.py` and `routers/anthropic_compat_router.py`, which wrote a
  reply that is not streamed as strict UTF-8 and strict JSON, after the settlement; and `_json_object`, which
  took a request that no reply could repeat.
- **Impact**: half of an emoji in the model's text, as a budget may leave it, ended the reply in all three
  dialects. In the Responses API, which repeats its request's metadata, tools and instructions, a number that
  JSON cannot carry (`NaN`, `1e999`) or a value nested nearly as deep as Python can read did the same. The caller
  had paid, had nothing, and paid again for each new try.
- **Resolution**: one reader for the three dialects refuses such a request before anything is spent (more than
  200 levels, or such a number), and one writer escapes what UTF-8 has no bytes for, as the streams did already.
  INV-INF-09 and INV-INF-11 are restated.
- **Regression tests**: `test_what_no_reply_could_repeat_is_refused_before_anything_is_spent`,
  `test_a_reply_that_was_paid_for_is_written_whatever_text_it_holds` and
  `test_an_error_that_names_a_place_is_written_whatever_the_place_is_called` in `test_openai_compat.py`.
- **Guard**: M-INF09-19 to M-INF09-23, M-INF11-12 to M-INF11-19; M-INF11-11 and M-INF16-39 restated.

### GAP-115: Chat Completions refused its own reply when a client sent it back with its reasoning (closed)

- **Where it was**: `services/openai_compat_service.py::_messages`, which knew no `reasoning_content`, the field
  in which the route itself hands the model's reasoning over.
- **Impact**: a client that adds each reply to its messages, as OpenAI's libraries show it, was refused with 400
  at the second request of a conversation with any model that shows its reasoning. Nothing was spent.
- **Resolution**: the field is accepted on an assistant's message, shown to no model and named in
  `X-ProjectDavid-Ignored-Params`, as the two other dialects do with theirs. INV-INF-11 is restated.
- **Regression test**: `test_openai_compat.py::test_a_reply_can_be_sent_back_as_it_was_received`.
- **Guard**: M-INF11-20 to M-INF11-24.

### GAP-116: What Core itself does not send a vision model ended as an internal error or a failure of its provider (closed)

- **Where it was**: `clients/managed_vision.py::prepare_managed_vision_request`, whose refusals were plain errors;
  `condensation_mixin.py::_condensed_coding_context`, which knew a model's window and not that bound; and
  `services/openai_compat_service.py::managed_events`, which answered every error that it did not know as the provider's.
- **Impact**: Core sends its managed vision models at most 131,072 bytes in a request and at most four images, PNG or
  JPEG data, whatever their windows hold. A long coding Run on one of them went on until a request was over the
  bound and then failed as an internal error, as did a long chat. The compatible routes answered 502, which OpenAI's
  client sends again twice, also for an image in another format or at an address. Nothing was sent or held.
- **Resolution**: a coding Run on such a model is measured in the unit of the bound and condensed in time. The refusals
  have fixed words of their own: a Run fails with them, and the routes answer 400 with them. The model list names the
  bound in `max_input_bytes`. It is as high as it was. INV-COD-12 and INV-INF-12 are restated.
- **Regression tests**: `test_a_long_run_on_a_vision_model_stays_within_what_core_sends_it_at_once` and
  `test_a_chat_that_core_does_not_send_whole_to_a_vision_model_ends_with_the_reason` in `test_coding_model_calls.py`;
  `test_what_core_itself_does_not_send_to_a_vision_model_is_refused_with_the_reason` and
  `test_an_image_counts_for_a_fixed_part_of_what_core_sends_a_vision_model` in `test_openai_compat.py`.
- **Guard**: M-COD12-26 to M-COD12-31, M-COD13-25, M-COD13-26, M-INF12-05 to M-INF12-15.

### GAP-117: On Llama models a call that came as data was lost, and the Run was completed after its first reply (closed)

- **Where it was**: `workers/base_workers/DEPRECATED_llama_base.py::LlamaBaseWorker`, the worker of the Llama models that Together
  and Hyperbolic serve.
- **Impact**: the worker takes the tools out of the system message and offers them to the provider as data, as Qwen's,
  Kimi's and GPT-OSS's do, and read its calls from the text of the reply alone. A provider that is offered tools as
  data answers in kind. Each such call was dropped without a word, and a reply with nothing to run is the last one:
  the Run, a coding task or any other, was completed with nothing done.
- **Resolution**: the worker takes the calls that come as data, reads the text where none did, and hands a coding Run's
  cut-off call to the engine, which answers it (INV-COD-11). INV-RUN-09 is restated. It was found when the whole stack
  ran one coding task on every kind of model, with a scripted model behind each protocol. The proofs that had driven
  every worker through every end of a reply had written these workers' calls as text; they play both forms now.
- **Regression tests**: `test_run_completion.py::test_a_worker_that_offers_its_tools_as_data_takes_the_calls_that_come_as_data`,
  and the cases with calls as data of `test_only_a_whole_reply_ends_a_coding_run` and
  `test_every_model_is_sent_what_it_did_and_what_came_of_it` in `test_coding_reply_ends.py`.
- **Guard**: M-RUN09-20 to M-RUN09-24, M-COD11-11.

### GAP-121: When the client of a coding Run went away, the last steps of the Run were cut short (closed)

- **Where it was**: the last `finally` of `orchestration/engine/orchestrator_core.py::OrchestratorCore`, the end of
  `orchestration/mixins/coding_mixin.py::CodingMixin._explore` and `services/coding_explore.py::create_assistant`.
- **Impact**: the request of a client that went away is cancelled again at every wait until it is over, not once. When
  that happened while a coding Run waited for its model, a command or its explorers, each of the engine's last steps
  stopped at its first wait. The Run itself was cancelled, as its cancel runs on in a thread, and its workspace session
  was closed. But the session that renews the Run's lease was not closed: it tried again every 15 seconds until the
  process ended, with a line in the log each time. What still waited for the Run could stay in its queue for up to an
  hour, and the explorers' Assistant stayed with their owner. An explorer that its Run ends early goes the same way, as
  the engine is its client.
- **Resolution**: the cancel of the Run and the steps at its end run to their end whatever happens to the request, and
  so do the end of a call to explore and the removal of an Assistant that is being created then. INV-HRN-08 is
  restated. It was found in Core's log after the whole stack had run. The proofs that closed a stream had cancelled its
  request once, as no server does.
- **Regression tests**: `test_a_client_that_goes_away_cuts_none_of_a_runs_last_steps_short` and
  `test_what_is_being_created_as_the_stream_closes_is_removed_all_the_same` in `test_coding_agent.py`, with the route's
  own response and a client that goes away.
- **Guard**: M-HRN08-35, M-PI20-30, M-COD28-102 to M-COD28-104.

## What a coding Run's word was worth, and what its calls waited for (closed on 2026-12-23)

Found when the longest of those Runs were read for where their time went and for what their last reply rested
on.

### GAP-125: `localhost` had no address in a coding session (closed)

- **Where it was**: the environments of coding sessions. A session has no resolver, so a name has the address that
  `/etc/hosts` gives it. The image builder mounts its own file there while a stage runs, so the environment that
  the sandbox image copies from a stage had none, and an environment that an operator exports from an image has an
  empty one.
- **Impact**: in every coding session a program that serves or asks `localhost` failed (`Temporary failure in name
  resolution`), and with it each test of a project that starts a server of its own under that name. The model could
  not run such tests, and the check of its work, which holds them against the starting state, counted them as tests
  that failed before. 127.0.0.1 worked by its number. No work was judged wrongly and nothing left a session.
- **Resolution**: the image's environment holds a hosts file that names 127.0.0.1 `localhost` and `sandbox`, the
  session's own name. A session mounts the same file, alone and read-only, over the one of an environment that names
  no `localhost`; an environment's own file that does is left as it is. An environment without the file opens
  sessions as before, and the sandbox service's log names it when the service starts. INV-COD-02 is restated.
- **Regression tests**:
  `test_coding_check.py::test_localhost_is_the_session_itself_whoever_made_the_environment`,
  `::test_our_hosts_file_names_the_sessions_own_machine_and_is_in_the_image` and
  `::test_every_mount_of_a_session_goes_to_a_folder_that_its_environment_has`, and in the real gVisor
  `apps/core/tests/sandbox_isolation/test_coding_sessions.py::test_a_program_reaches_its_own_server_by_name_gvisor`.
- **Guard**: M-COD02-05 to M-COD02-17.

### GAP-124: The results of one reply could end a coding Run and every later Run of its thread (closed)

- **Where it was**: `services/coding_condensation.py::Conversation`, which kept a thread's newest exchange as it is
  stored, and `orchestration/mixins/condensation_mixin.py::_condensed_coding_context`, which ends the Run when
  that exchange does not fit beside the system message, the task and the request.
- **Impact**: a session caps an answer at 30,000 characters, and nothing capped a reply. Four files of that length
  viewed in one reply are 41,000 tokens by Core's estimate; a file of 30,000 Cyrillic letters is 60,000 where a
  request is measured in bytes. A deployment's own model whose window nobody named has a budget of 27,648 tokens,
  and a managed vision model, since its contexts are held to what Core sends it at once, one of 42,666. The Run failed
  with the words that the conversation no longer fits the model's context, before its next call, and every later
  Run of the thread failed the same way before its first: the exchange was still the newest. A command of 120,000
  characters that the model wrote, and a long talk without a tool behind the thread's last exchange, led there
  too. The messages and the workspace stayed as they were, and no call was paid for.
- **Resolution**: a call is sent at most half of its budget of any one exchange, a quarter or an eighth where the
  system message and the task leave little. The longest results show their start and their end around a line that
  says how much is missing and where all of it is, the same in every call of the Run, so that a prompt cache goes on
  serving; the thread keeps them whole. The end that always stays begins with the Run's own request until the
  Run has an exchange, so what an earlier Run left is history. A thread that could not go on goes on with its
  owner's next message. INV-COD-12, INV-COD-13 and INV-COD-49 are restated.
- **Regression tests**:
  `test_coding_context_room.py::test_a_reply_with_more_results_than_the_model_can_be_sent_ends_neither_run_nor_thread`,
  `::test_what_was_made_shorter_reads_the_same_until_the_context_is_condensed`,
  `::test_a_call_that_no_context_can_hold_ends_its_own_run_and_not_the_thread` and
  `::test_a_long_talk_after_the_last_exchange_does_not_end_the_thread`.
- **Guard**: M-COD12-32 to M-COD12-49, M-COD13-27, M-COD13-28, M-COD49-22 and M-COD49-23.

### GAP-126: Beside a long task text a coding Run paid for a summary at nearly every step (closed)

- **Where it was**: `orchestration/mixins/condensation_mixin.py::_condense`, which condensed a context whenever it
  was over 80% of its budget, and `services/coding_condensation.py::Conversation.split`, which kept a quarter of the
  budget beside a summary however much the task took.
- **Impact**: a summary cannot shorten the task, which every call is sent whole. With a task of 60,000 characters on
  a Kimi model the context was over 80% again right behind a summary, and 37 of 40 steps paid for another one
  (4 with a task of 2,000 characters); on a deployment's own model of the default window 35 of 40 did with a task of
  36,000. Where the task took nine tenths of the budget no summary was made at all, and each step left one
  exchange out for good. A summary that was cut off or broken did not count as a reply of no use, so whoever paid
  for the Run could pay for four calls in a row of which nothing was kept, where the limit is two. Ergo and Qwen3
  Coder Next have room for such a task. The Runs' results were not wrong, and no owner's data was touched.
- **Resolution**: the next summary is due when as much has come as the last one made room for, 30% of the budget.
  Until then the context grows, then old outputs are masked, those of the last ten steps too, and only where masking
  makes no room may a summary be made after a third of that. Less stays beside a summary where the room is
  needed, what was left out before it stands in it, and its instruction names as many words as the model can
  write. A summary that was paid for and is of no use counts as a reply of no use: the oldest exchanges are left
  out without a call, and a lost reply right behind it ends the Run. INV-COD-12, INV-COD-13 and INV-COD-36 are
  restated.
- **Regression tests**:
  `test_coding_context_room.py::test_a_long_task_text_does_not_buy_a_summary_at_every_step`,
  `::test_room_is_made_without_a_call_until_the_next_summary_is_due`,
  `::test_where_masking_does_not_help_a_third_of_that_is_enough_and_no_step_is_forgotten` and
  `::test_a_lost_summary_and_a_lost_reply_behind_it_are_all_that_is_paid_for_in_a_row`.
- **Guard**: M-COD12-50 to M-COD12-55, M-COD13-29 to M-COD13-50 and M-COD36-45 to M-COD36-51.

### GAP-97: a coding Run ends as completed on its model's word (open, accepted)

- **Where it was**: `engine/orchestrator_core.py::process_conversation`, which ended a Run as completed at the
  first reply without a tool call, whatever that reply said. That tests are run after a change stood in the
  instruction block as one of four habits.
- **Impact**: whether a test had run after the last change, with which command and with which result, was looked
  at by nobody and kept nowhere. A Run that left a failing test behind, ran one that tests nothing or only said
  that the tests pass had the same status as one whose work was proven. Of eight stored Runs that had ended by
  themselves, two had run no test after their last change. Every coding Run on every model ended like this. No
  owner's data was touched: the work stays in the owner's workspace, and its owner decides what becomes of it.
- **Resolution**: before such a Run may end, the platform itself runs all of the project's own tests on the work
  and, for what fails, on the state that the task began with. It wants a test that fails without the change, or a
  reason that the owner reads. Work that does not pass goes back to the model, a bounded number of times, and a
  Run that is never put right ends as failed, with `Not verified` and the reason. What it leaves stays open for
  the next Runs of the thread until a check has passed it. The command is the owner's or
  the project's, never the model's. INV-COD-41 to INV-COD-43 are new, and principle X of the constitution says
  it since v6.3.0.
- **Regression tests**: `test_coding_check.py::test_a_run_that_changed_its_workspace_completes_once_the_projects_tests_have_passed`,
  `::test_work_that_does_not_pass_goes_back_to_the_model_with_what_was_found`,
  `::test_a_run_whose_work_never_passes_ends_as_not_verified_whatever_its_model_says`,
  `::test_a_test_that_passed_before_and_fails_now_is_named_whoever_wrote_it` and
  `::test_a_new_test_that_passes_without_the_change_shows_nothing`.
- **Guard**: M-COD41-01 to M-COD41-67, M-COD42-01 to M-COD42-133 and M-COD43-01 to M-COD43-27.
- **What it does not do**: the project's tests are the measure. They are code of the session, so a program there
  could forge what they say, and what no test looks at is not seen. What else the check cannot see stands in its
  contract (specs/016-coding-agent/contracts/work-check.md, section 7). Runs without the coding tool end as
  before.
- **Open again (2026-12-26, accepted by the maintainer)**: the platform's run of the tests was made to inform only
  (amendment 8.0.0) and then withdrawn (specs/016 task T233), for in the runs that were measured it turned no
  wrong result into a right one. A coding Run ends as completed on its model's word: the model is told to run the
  tests near its change and to say what it ran (INV-COD-43), and its calls show what it ran. The resolution,
  the regression tests and the guard above are of the withdrawn run; `gaps.yaml` holds what stands now.

### GAP-98: the calls of one reply ran one after another, also when they only read (closed)

- **Where it was**: `mixins/tool_routing_mixin.py::process_tool_calls`, which answered the calls of a reply one by
  one in every Run, and the instruction block, which did not say that calls may be sent together.
- **Impact**: time, and nothing else. A coding Run's calls share a shell and a workspace, so their order counts;
  it does not for calls that only read. In seven stored Runs 280 of 411 commands only read, and 105 of 280 replies
  held neighbours among them. Most took a fraction of a second, so running them together would have saved about
  one and a half percent of those Runs' time.
- **Resolution**: Core proves from the calls themselves which of them only read, and neighbours among these run
  at the same time, at most as many as the operator allows (`CODING_CALLS_TOGETHER`, 4 as a default). Answers,
  frames, records and the shell afterwards are those of the same calls one after another. The model is told that
  it may send such calls together. INV-COD-44 is new.
- **Regression tests**: `test_coding_together.py::test_reads_of_a_reply_go_to_the_session_together_and_everything_keeps_its_order`,
  `::test_calls_of_a_group_really_run_at_the_same_time` and
  `::test_the_model_is_told_how_to_get_reads_run_at_the_same_time`.
- **Guard**: M-COD44-01 to M-COD44-127.
- **What it does not do**: a call that Core cannot prove to be a look runs alone and in its place, also when it
  would have been harmless.

### GAP-99: a look at an empty file or folder told the model that its session was not available (closed)

- **Where it was**: `sandbox/services/coding/helper.py::do_view`, whose answer to a look at an empty file, or at a
  folder without an entry to show, had no text, and `mixins/coding_mixin.py`, which gives the model `The coding
  session is not available.` in the place of an answer without a text.
- **Impact**: a wrong fact for the model, in Runs with the coding tool alone. Empty files are common
  (`__init__.py`), and a model that believes its session is gone may give up or start again. Nothing was lost and
  nothing ran twice.
- **Resolution**: the editor says `[the file is empty]` or `[no entries; hidden ones are not listed]`. Core's text
  stays for an answer that really has none. INV-COD-07 is restated: only a call that the sandbox cannot answer is
  told so.
- **Regression tests**: `test_coding_agent.py::test_a_look_at_nothing_says_that_there_is_nothing` and
  `test_coding_together.py::test_a_run_of_core_gets_its_group_from_the_sandbox_itself`, which runs Core's engine and
  client against the sandbox's own route and service and is what found it.
- **Guard**: M-COD07-05 and M-COD07-06.

### GAP-100: the SDK said "None" where Core had said why a Run failed (closed)

- **Where it was**: `packages/sdk/src/projectdavid/clients/synchronous_inference_wrapper.py::_map_chunk_to_event`,
  which looked for the reason of a stream's `error` frame under `error` and `message`. Core's engine, which ends
  the stream of a Run that fails, writes it under `content`.
- **Impact**: the event of a failed Run, of every kind of Run, held the word "None", and `projectdavid-code` and its
  editor mode wrote `error: None`. The command line gave the reason in its last line all the same, which it reads
  from the Run's record; a program that reads only the events did not have it.
- **Resolution**: the SDK reads all three names, and says that the Run failed where a frame has none of them.
  INV-COD-41 is restated: who reads the stream of a Run that is not verified through the SDK is told why.
- **Regression tests**: `test_coding_check.py::test_a_run_whose_work_never_passes_ends_as_not_verified_whatever_its_model_says`,
  which reads the engine's own last frame through the SDK, and the SDK's
  `test_web_status_event.py::test_a_failed_run_says_why_whoever_ended_its_stream`.
- **Guard**: M-COD41-43.

### GAP-101: the memory limit of a gVisor sandbox was held to a wrong count (closed)

- **Where it was**: `sandbox/services/isolation/watchdog.py::tree_charged_bytes`, which added up the proportional
  share of the anonymous and shared pages of every process of a sandbox. gVisor, the default runtime, keeps the
  memory of all programs of a sandbox in one file in memory, and what the host shows of that file in the processes
  is no measure of it: two processes run each address space of the guest and both show all of it, and a page that
  stands in no process at that moment is not shown.
- **Impact**: the limit did not hold for every program of the Code Interpreter, the Computer shell and the coding
  sessions, and what kept such a program from taking the host's memory were the limits of its address space and of
  its processes alone. In the other direction a program that held half of its limit could be stopped, and a coding
  session with all that was installed in it. No sandbox saw another one's data.
- **Resolution**: the watchdog asks the file itself how much it holds, and adds what each process holds for
  itself. Measured against programs that hold a known amount, the charge is right to within 15 MB
  ([../013-execution-sandbox/benchmarks.md](../013-execution-sandbox/benchmarks.md), Memory). A runtime without
  such a file is charged as before. INV-SBX-06 is restated.
- **Regression tests**:
  `test_sandbox.py::test_what_gvisor_keeps_for_its_guest_is_charged_by_the_size_of_its_file`, and in the real
  runtimes `apps/core/tests/sandbox_isolation/test_limits.py::test_memory_that_programs_share_is_held_to_the_limit_too`
  and `::test_a_program_within_its_memory_is_left_alone`.
- **Guard**: M-SBX06-12 to M-SBX06-17.
- **What it does not do**: the limit is polled every half second, as before (a coding session's was not: GAP-131). An operator with a delegated cgroup
  can add a hard one (`SANDBOX_GVISOR_CGROUPS=true`).

### GAP-131: the memory limit was looked at too seldom in a coding session, and not at all while a workspace was filled (closed)

- **Where it was**: `sandbox/services/coding/service.py`, whose watchdog for a session measured the memory and walked
  through the workspace in one step every five seconds, and whose `_transfer`, which starts the sandboxes that
  unpack an archive, clone a repository and pack an export, had none.
- **Impact**: the documents of the sandbox said that memory is looked at every half second. A coding session has no
  limit of its address space either, because Node.js reserves more than a session may hold, so between two looks
  nothing held it: with a limit of 1,024 MiB a command came to 3,247 MiB. A transfer could hold more than its limit
  for as long as it ran. It concerns deployments that switched coding sessions on; they are off by default. No sandbox
  saw another one's data.
- **Resolution**: the watchdog looks at the memory every half second and at a session's workspace every five, and
  neither waits for the other; each transfer has one for its memory. A transfer that passes the limit is refused as
  `too_large` and leaves nothing. The same command now comes to 1,348 MiB before it is stopped. INV-SBX-06 and
  INV-COD-03 are restated.
- **Regression tests**: `test_sandbox.py::test_a_long_walk_through_a_workspace_does_not_hold_up_the_look_at_the_memory`,
  `test_coding_agent.py::test_a_transfer_that_passes_the_memory_limit_is_ended_and_leaves_nothing` and
  `::test_a_sessions_memory_is_looked_at_every_half_second`.
- **Guard**: M-SBX06-18 to M-SBX06-22, M-COD03-07 and M-COD03-08.

## What a coding Run asked outside its session, what the log said of it, and sessions that stayed open (closed on 2026-12-23)

Found when web search and MCP servers were to become tools of the coding agent: the code was read for what
happens when an owner switches them on beside the coding tool today. The whole platform then ran with them, its
log was read and the connections that were left were counted, which showed the second half of GAP-118 and
GAP-120.

### GAP-119: what a coding Run asked outside its session was neither shown nor asked about (closed)

- **Where it was**: `mixins/tool_routing_mixin.py::process_tool_calls`, which sent a coding Run's web searches,
  pages and calls to an MCP server the way of every other Run, and `services/coding_approval.py`, which asked
  about the coding tool's own calls alone.
- **Impact**: only an Assistant that declares the coding tool and whose owner had also switched on web access or
  attached an MCP server. No `coding_call` named such a call, so a client that follows the Run did not show it,
  while it worked or later. Approve mode did not ask, although the tool of a server can merge, comment or send,
  with the credential that the owner gave it. What came back reached a model that reads private code, and may
  push it, without a word on who wrote it. And a page was opened at whatever public address the model wrote, so a
  text that convinced it could have it send a piece of the workspace out inside an address. No such case is
  known.
- **Resolution**: these calls go the way of the Run's commands: shown with all that they ask, asked about where
  the mode asks, recorded by their operation, answered by the engine alone (INV-COD-50). What comes back reaches
  the model between marks, as the words of others who give it no orders (INV-COD-49), and a page opens only at an
  address that the owner, a search or a page that was read named (INV-COD-51). INV-COD-10 and INV-COD-27 are
  restated.
- **Regression tests**: `test_coding_outside.py::test_every_call_outside_is_shown_and_recorded_like_the_runs_commands`,
  `::test_a_call_that_sends_something_out_waits_for_the_owner_where_the_mode_asks`,
  `::test_what_others_wrote_reaches_the_model_between_tags_that_it_cannot_write_itself` and
  `::test_an_address_that_the_model_made_up_is_never_opened`.
- **Guard**: M-COD49-01 to M-COD49-21, M-COD50-01 to M-COD50-26, M-COD51-01 to M-COD51-17, M-COD10-05 to
  M-COD10-10 and M-COD27-34 to M-COD27-37.
- **What it does not do**: the marks stop no text that convinces the model. What an agent can then do that reads
  the web and may push, and what an owner decides who gives it these tools, stands in its contract
  (specs/016-coding-agent/contracts/coding-tools.md, section 13). The web tools and MCP servers stay off until an
  owner switches them on.
- **For an owner**: until a version with it is installed, leave web access and MCP servers off for an Assistant
  that declares the coding tool.

### GAP-118: Core's log held what Runs searched for and opened, and the whole address of MCP servers (closed)

- **Where it was**: `mixins/web_search_mixin.py`, `services/web_reader.py` and `services/native_execution_service.py`,
  whose lines named the words of a search and the address of a page; `mixins/delegation_mixin.py`, which wrote
  each note of a research worker and its whole report, with the pages that they are from; `httpx`, which writes
  a line for each request with its whole address; and `httpx2` and the MCP client, which do the same for each
  request to an MCP server.
- **Impact**: every Run that uses the web tools or an MCP server. Whoever reads the log of a deployment could read
  what its users searched for, which pages they opened and what they looked for there. Some MCP servers take their
  key in the address: it stood in the log with each request, and whoever read it there could use the server as
  its owner. The log is the operator's own; nothing of it went to another owner or left the deployment.
- **Resolution**: the lines name the Run, the tool and numbers, also of what a research worker noted and handed
  back; a failure is named by its class; what the libraries write is held back while a search or a page is
  fetched; and an MCP server is named by its origin. INV-TOL-06 is new, for every Run.
- **Regression tests**: `test_coding_outside.py::test_no_log_line_of_a_run_says_what_it_searched_for_or_which_page_it_opened`,
  `::test_the_log_holds_nothing_that_a_research_worker_looked_up_or_handed_back`
  and `::test_the_log_names_a_server_by_its_origin_and_not_a_key_in_its_address`.
- **Guard**: M-TOL06-01 to M-TOL06-16.
- **For an operator**: lines that an older version wrote stay in the log until it is deleted. An owner whose key
  stood in the address of a server gives the server a new one. A server that takes its key as a bearer token is
  better registered with it as its credential, which the platform keeps encrypted.

### GAP-120: the session that a Run opened with an MCP server outlived the Run (closed)

- **Where it was**: `mcp_run_session_manager.py::McpRunSessionManager` and
  `mixins/consumer_tool_handlers_mixin.py::finalize_conversation`, which closed a Run's session when a call failed
  or was cancelled, and not when the Run completed.
- **Impact**: every completed Run that had called a tool of an MCP server, in a chat as in a coding task. A task and
  a connection stayed open until Core was started again. Except for a coding Run, the account of the Run counted
  as active for as long, and an erasure waits for active work: a request to erase such an account was refused
  with 409 time after time, after its keys had been revoked, and its data stayed until the next start of Core.
  After that the same request went through.
- **Resolution**: the engine ends a Run's sessions once the Run has ended, also when the client has gone; a Run
  that waits for its caller keeps them for an hour without a call; the goodbye takes 30 seconds at most and holds
  up nobody. INV-TOL-07 is new.
- **Regression tests**: `test_coding_outside.py::test_a_session_with_a_server_ends_with_the_run_that_opened_it`,
  `::test_a_server_that_does_not_answer_the_goodbye_holds_up_no_run`,
  `::test_a_run_that_waits_for_its_caller_keeps_its_session_for_a_while` and
  `::test_a_run_ends_well_when_its_state_cannot_be_read_for_its_sessions`.
- **Guard**: M-TOL07-01 to M-TOL07-10. The rule was restated on 2026-12-31 (GAP-270, GAP-271).
- **For an operator**: an erasure that was refused with 409 goes through after Core has been started again, which an
  update does. Ask for it once more then.

## Core's log held what was said in a Run (closed on 2026-12-23)

Found when the log of the whole stack was read after one task on every kind of model, as for GAP-118.

### GAP-122: Core's log held every conversation with two kinds of model, and what the tools for code ran (closed)

- **Where it was**: `workers/base_workers/DEPRECATED_ollama_default_base.py` and `service_now_base.py`, which wrote the whole
  context into the log before each call to their model, a help for debugging that had stayed; the first and
  `vllm_raw_worker.py`, which wrote the start of a decision record that they could not read;
  `clients/delta_normalizer.py`, which wrote a call whose JSON was broken, and `clients/ollama_client.py`, which
  wrote a line that was no JSON; `computer/shell_command_client.py`, which wrote each command and the address of
  the computer's room with its ticket; `shell_execution_mixin.py`, which wrote the names of the files that the
  computer had made; and `code_interpreter_mixin.py` with `code_execution_client.py`, which
  wrote what the code printed as an error and what the sandbox quotes of a code that it refuses.
- **Impact**: every Run, a chat too, on a model behind Ollama and on ServiceNow's models at Together; every Run with
  the computer tool or the code interpreter; and a call that a model wrote wrongly, on each worker that reads its
  calls from the text. Whoever reads the log of a deployment could read what its users say and do. The log is the
  operator's own; nothing of it went to another owner or left the deployment.
- **Resolution**: the lines name the Run, the number of messages and the size of a call, a command or an output. Of
  what the sandbox says of a failure the log keeps its fixed words, up to the colon behind which it quotes the code.
  A file is named by its id, and a connection or a store that failed by the kind of the failure.
  INV-RUN-11 is new, for every Run. What stays is what a model's server says of its own failure, shortened and
  without known secrets, which an operator needs to repair it.
- **Regression tests**: `test_coding_reply_ends.py::test_the_log_holds_nothing_of_what_a_run_says_or_is_told`, on
  16 kinds of worker, `::test_the_log_holds_nothing_of_a_chat`,
  `::test_the_log_holds_nothing_of_what_a_runs_commands_are_and_print`,
  `::test_the_log_holds_nothing_of_what_the_interpreter_says_of_a_failure`, and for the two tools from the engine
  to the socket `test_tooling.py::test_the_log_says_nothing_of_what_a_command_or_a_program_was_or_wrote`: 27 cases,
  of which 22 fail on the lines as they were. Core's own test of the workers' log
  calls had read six workers and reads all of them (`test_inference_log_hardening.py`).
- **Completed the same day (005 T064)**: an independent reading of the change found one place more. When a cloud
  provider refused a request (HTTP 400 and the like), its whole answer stood in the error that Core raised, and the
  engine logs that error; such an answer can repeat what was sent. Every server is quoted by one function now
  (`call_faults.py::server_words`), with at most 300 characters of its answer, without known secrets and without the
  key of the call, and the error holds the status alone.
  `::test_the_log_holds_the_beginning_of_what_a_server_says_of_its_refusal`, on 12 kinds of worker.
- **Guard**: M-RUN11-01 to M-RUN11-27.
- **For an operator**: lines that an older version wrote stay in the log until it is deleted.

## A call that nobody can read (closed on 2026-12-23)

Found when the rule for replies that are of no use was built, and it was asked which other replies there are.

### GAP-123: A tool call that could not be read was lost without a word, and could end a coding Run as completed (closed)

- **Where it was**: `clients/delta_normalizer.py` and `mixins/tool_routing_mixin.py`, which left out a call whose JSON
  they could not read, with a line in the log, as the compiled parser does without one; and
  `engine/orchestrator_core.py`, which could not know of it and took the reply for one that calls no tool.
- **Impact**: coding Runs on a deployment's own models (vLLM, Ollama) and on those of Together AI and Hyperbolic. A
  model that wrote a real line break or a quotation mark into a command, or a brace too few, had its Run completed
  in the middle of the task. Where the reply held another call too, that one was run, and the model was never told
  that the first was not. The same became of a call in a form of the model's own, which its server was to read and
  did not. An answer of a managed model is refused as a whole and was asked for again, without a word on what was
  wrong with it.
- **Resolution**: the reader of the stream counts the calls that a reply began, each once, and the engine compares
  their number with the calls that the worker found. When one is missing, nothing of the reply is kept or run, and the
  model is asked once more and told how to write the call; so is a managed one now. INV-COD-39 is restated.
- **Regression tests**: `test_coding_reply_ends.py::test_only_a_whole_reply_ends_a_coding_run` with three endings more
  on 16 kinds of worker, `::test_a_call_with_a_brace_too_many_is_run_or_asked_for_again`,
  `::test_a_call_in_a_form_that_nobody_reads_is_asked_for_again`,
  `::test_a_model_that_writes_its_call_where_data_is_due_is_asked_once_more` and three more; 50 cases fail without the
  comparison. For the managed models `test_coding_model_calls.py::test_a_managed_model_is_told_of_a_call_that_could_not_be_read`.
- **Completed the same day (016 T156)**: an independent reading of the change found that the calls in the words of a
  managed model were not counted, because its calls come as data alone. Such a Run was still completed with nothing
  done. `::test_a_managed_model_that_writes_its_call_into_its_words_is_asked_once_more`, four families in five forms.
- **Guard**: M-COD39-32 to M-COD39-65.
- **What it does not do**: a chat, and a Run that does not declare the coding tool, still end with such a reply: a
  person reads it and can ask again. Core mends no JSON.

## What a stop of Core left (closed on 2026-12-23)

Found by an independent reading of the whole change that asked what becomes of the work in hand when Core stops.

### GAP-132: a stop of Core left every reply that was being written in progress, and its thread took no further Run (closed)

- **Where it was**: `docker/api/supervisord.conf`, which started the API's server without a limit for a stop in order,
  and `services/coding_frames.py::stop_all`, the application's shutdown handler, which the server runs only when the
  last open request has ended.
- **Impact**: Docker and supervisord kill a process ten seconds after they asked it to stop. Every reply that took
  longer than that was cut in the middle, a chat's as well as a coding task's, at each release and each restart. Its
  Run stayed `in_progress`. A thread has one active Run, so every later message there was refused with 409 until
  somebody cancelled the Run, and nothing else ends such a Run. The messages, the workspace and the bill were as
  they should be.
- **Resolution**: open replies have four seconds to end. Then the server cancels the rest, and Core waits up to four
  seconds more until each has ended its Run as cancelled, one that keeps running without a client too. INV-RUN-12
  is new. On the whole stack a stop took 10.2 seconds before and left the Run; it takes 6.5 seconds now, and a chat, a
  coding Run with and without a client, and one in the middle of a command were all cancelled and their threads
  went on.
- **Regression tests**: `test_coding_agent.py::test_a_stop_of_core_lets_every_open_reply_end_its_run`,
  `::test_a_stop_of_core_does_not_wait_for_ever` and
  `::test_the_api_stops_within_the_time_that_a_container_is_given`.
- **Guard**: M-RUN12-01 to M-RUN12-05, and M-PI21-22 as before.
- **What it does not do**: a process that is killed at once, or lost with its machine, still leaves its Runs. An owner
  frees the thread by cancelling the Run (`POST /v1/runs/{run_id}/cancel`), also one that an older version left.

## Identity, conversation and agent configuration gaps (closed on 2026-12-26)

Found by a reading of the three contexts, each shown by a probe on the production services.

### GAP-150: another account's Run held an erasure open for good (high, closed)

An account shared an assistant, the other user ran it, and the share was taken back. Its erasure then answered 409 for
good although nothing of its own was running. An erasure now depends on its own account alone: the other account's Runs
keep their records, without the tool declarations and resources they had copied from an assistant that goes
(INV-IAM-13). Proof: `test_erasure_content.py`. Guard: M-IAM13-01.

### GAP-151: a resource without an owner belonged to everyone it was shared with (high, closed)

After the owner of a shared thread or assistant was erased, each participant or shared user was treated as its owner:
they could rewrite the assistant's instructions, remove its shares and delete it and the thread. Such a resource is now
managed by nobody (a share still carries the use of an assistant), and migration `5c2e9a1f7b34` names an owner where
there is one participant or user and no account was ever erased (INV-CNV-01, INV-AGT-01). Where an account was erased
before, the only remaining participant or user may be somebody it shared with, so no owner is named: an operator can
name one. Guard: M-AGT-01, M-CNV01-01, M-AGT01-01, M-AGT01-02.

### GAP-152: an explicit null left an assistant unreadable (high, closed)

`PUT {"temperature": null}` was committed and answered 500; the assistant, the owner's list and every Run of it then
failed. A field that must have a value now answers 422 when sent as null, and a row that holds one is read with the
default (INV-AGT-06). Guard: M-AGT06-01, M-AGT06-02.

### GAP-153: a deleted message stayed in the history that a model is sent (high, closed)

Deleting a message left it in the copy of the thread's history that Redis holds, from which the next Run built its
context. The copy is now dropped before the deletion is committed, no history loaded during a deletion is kept, and when
the copy cannot be dropped the request answers 503 and deletes nothing (INV-CNV-10). Guard: M-CNV10-07, M-CNV10-08.

### GAP-154: naming a user in a thread told their profile (high, closed)

A stranger's id as a participant returned that user's email address and full name. A thread read now carries the
caller's own profile and the ids of the others (INV-IAM-14). Guard: M-IAM14-01. Whether a user must consent to being
named at all is open for the owner; since 2026-12-29 naming one puts nothing in that user's thread list (INV-CNV-14).

### GAP-155: a thread's history was read and deleted by a scan of all messages (high, closed)

The messages had no index on their thread, so the cost of one tenant's request grew with the messages of all. Migration
`8d41b6c0f2a9` adds `(thread_id, sequence_no)`, built while writes go on (INV-CNV-12). Guard: M-CNV12-01.

### GAP-159: erasure left what only the erased account wrote in what it had shared (high, closed)

A kept shared thread still held the owner's messages that named no sender, the tool outputs with what its Runs had read
and its metadata; a shared assistant kept its instructions; and the purge, which counted from the thread's creation,
could delete a kept thread, the others' messages with it, at its next pass. Everything the erased account wrote is now
removed, its assistants included; a thread that another account takes part in, wrote in or ran on is kept for that
account, managed by nobody, and purged a stated time after the erasure (INV-IAM-16). Guard: M-IAM16-01 to
M-IAM16-09. Not covered: a reply or tool output from before these records named a Run or an Action, in a thread of
another account.

### GAP-158: provisioning gave an administrator's key to whoever named the email (medium, closed)

The provisioning route looked at no `is_admin`: an external account with an administrator's verified email received a
key with the administrator's rights, and the administrator's name was replaced. It answers 409 now and writes nothing
(INV-IAM-15). Proof: `test_iam.py` and a Core unit test. Guard: M-IAM15-01.

### GAP-157: writes that took no erasure fence (medium, closed)

Creating, changing, deleting and sharing assistants, threads, messages and scratchpads did not call the erasure fence,
so a request admitted before the quarantine could still change the account, and another account could name one under
erasure as a participant or share target. Every request writer takes the fence in its own transaction now; one that
names another user takes it for that user too, after the caller's right is decided (INV-IAM-04). Guard: M-IAM04-01 to
M-IAM04-07.

### GAP-156: accepted fields were dropped without a word (medium, closed)

An assistant took a webhook that no column held, dropped the ids of a users list that named no account and took a list
of vector stores that nothing kept, answering it back as attached; the assistant message route dropped metadata,
attachments and tool ids; a list of content parts answered 500. Each is now stored or refused with 422 (INV-AGT-07,
INV-CNV-13).
## Metered tools, knowledge and the gateway (closed on 2026-12-26)

### GAP-181, GAP-190, GAP-191, GAP-196: a metered `file_search` could be left open (closed)

A cancel or a deadline during the admission, or a client that went away, passed every handler of
`file_search_mixin.py`, so the row stayed pending and no release was asked; a cancel during the
settlement dropped it; a settle or release that failed was only logged, a dead worker's row was
never looked at again, and a quarantined account was still asked for a hold. Now
`services/tool_invocation_lifecycle.py` ends every call once, in tasks of its own, the row
records what the billing service confirmed (migration `7c49b44fd8b6`), and
`daemons/reconcile_tool_invocations.py`, which the API container runs, finishes the rest on proof
that a call cannot continue. INV-TOL-08 and INV-TOL-09.

### GAP-180: an account could be left impossible to erase (closed)

A read of an uploaded source that failed or was refused counted as a write whose outcome was
unknown, so its activity record stayed and the account's erasure answered 409 for good; so did
the record of a killed ingestion worker or query encoder. Now a read keeps no record, each
ingestion process holds a database lock of its own, and the document worker removes the records
whose lock is free (`services/ingestion/activity.py`). INV-KNW-06.

### GAP-182: the purge dropped a file's row and kept its bytes (closed)

`purge_soft_deleted_files.py` and `purge_expired_files.py` forced `SHARED_PATH` on every storage
backend, so a local copy under another `STORAGE_LOCAL_ROOT` looked absent and its rows were deleted
with the bytes in place. The override is now used for legacy samba rows only. INV-KNW-07.

### GAP-185: administrators read and changed any owner's vector store (closed)

`vectors_router.py` let an administrator through on every attachment, raw-vector and search route,
on the reads of a store and on its deletion. Those routes now answer only the owner, and anyone
else, an administrator too, like a missing store (404). INV-KNW-03.

### GAP-192: a page that a Run opened could stall the whole service (closed)

`web_reader.py` converted the whole document that a page's scripts had built on the event loop, and
its output was not bounded. The document is now cut at a stated size before it is converted on
threads of its own, what is written is bounded, and the page's own words are cut. INV-TOL-10.

### GAP-193: a tenant's MCP server could send any amount (closed)

An MCP response was read whole whatever its size, and the result stored. The transport now bounds
each response while it reads it and asks for it uncompressed, a tool list is bounded across its
pages, and a response past the bound is a fixed error to the model. INV-TOL-11.

### GAP-183: a download link ran a file on the API's origin (closed)

The signed download sent every `image/` and `text/` type inline, so an uploaded or model-written
HTML or SVG file ran on the API's origin when its link was opened. It now sends inline only PNG,
JPEG, GIF, WebP, PDF and plain text, with a sandbox policy on all of them but PDF, and everything
else as an attachment. INV-KNW-08.

### GAP-184: download links were written to traces and to the proxy's log (closed)

The span of `GET /v1/files/download` held the whole address with its signature, and so did the
shipped proxy's access log. The route now gets no span, the shipped `nginx.conf` files log none of
its requests, and the route's own lines are gone. INV-KNW-09.

### GAP-194: one tenant's page search or reads could hold up every tenant (closed)

A search of a cached page compiled the model's words into a regular expression and ran it over the
whole page on the event loop, and nothing bounded how many of the browser's sessions one tenant
held. The query is now limited and the scan runs off the loop in segments, and each owner gets a
share of the browser. INV-TOL-10.

### GAP-195: a disabled MCP server stranded Runs (closed)

Disabling a registration made every later Run of an Assistant that used it fail to start, and stay
queued. Its tools are now left out of the Run, which ends as any other. INV-TOL-12.

### GAP-197: a bound of the egress plane was reported as a refused address (closed)

A tunnel refused over a bound told a web read that the address is not public and an MCP call only a
class name. Both now answer one fixed text for a bound. INV-GWY-04.

### GAP-198: Tool names routed outside the registry (closed)

The dispatcher sent invoke_skill, task_tracker and explore to platform handlers on a condition of
the Run. The registry of routed names did not list them and the proof read only comparisons with a
string literal. Each gate held, and nothing would have caught a handler added without one. The
decision now lists each name with its condition, the dispatcher reads it from there, and the proof
reads every branch.

### GAP-189: Names that could not be stored or sent (closed)

The storage key held the client's file name, and the download header held it as it was. A share
refuses some characters and a file system a long name, so an upload answered 500, and a name outside
Latin-1 could not be put in a header. The key is now the file's id with a sanitised end of the name,
a name longer than its column is refused, and a download encodes the real name (RFC 5987).

### GAP-186: Unbounded storage, search and ingestion (closed)

Nothing limited the stores or bytes of an owner, the stores one search call searched or the time and
memory of one document, and a download held the whole object in memory. Each now has a limit with a
default that an operator can set, downloads are read as they are sent, each document is parsed in a
bounded child process and owners with files due take turns.

### GAP-187: A search and an upload read all that a store held (closed)

Each raw search locked every raw point of the store and sent their ids to the vector database, and
each recorded point summed every inventory row of the store under the owner's lock. A search now
checks each hit against its row and asks again past hidden ones, the ledger keeps the store's
total, and an index on files by owner and expiry finds the expired ones. A search still reads one
row for each processed file of the store.

### GAP-199: The operator's contact on a redirect (closed)

The reader chose the User-Agent for the first address and the egress followed a redirect to another
origin with every header but Authorization, so a sec.gov page that redirected elsewhere sent the
operator's e-mail address there. The headers that depend on the host are now chosen again for every
hop.

### GAP-230: A malformed tool list of a server (closed)

A tenant's MCP server that listed duplicate or empty tool names was answered with a 500 on look-up
and on attach, because the list was adapted outside the handler that answers 502. Both paths now
answer 502 with a fixed detail.

### GAP-231: Refusal counts of the agent egress plane (closed)

The plane kept one counter of bound refusals for each socket and wrote it on the next line with that
refusal's owner, so one owner's burst was recorded as another's, and the last refusals of a burst
were written nowhere. The counters are now kept for each socket, owner and Run, and a pending count
is written when its second has passed and when the plane stops.

### GAP-188: A chosen id and another tenant's (closed)

The store route took the client's shared_id as the store's primary key, and the raw file record
routes the client's file_id as the record's, so a name that another tenant had used answered 409 or
500. The ids are now the server's, made of the owner (or the store) and the name sent: two tenants
who send one name get two records, and only one's own repeat is refused (409). The record paths
accept the name that was sent or the server's id.

## Old versions left by erasure (registered open on 2026-12-26)

### GAP-223: a file deleted before the erasure keeps its old versions (medium, open)

An account erasure removes every version of the files the account still has, unless
`STORAGE_S3_HARD_DELETE_VERSIONS` is `false` (INV-IAM-17, 2026-12-27). With bucket versioning on,
the variable unset and no purge service, deleting a file leaves a delete marker over its versions,
and no record names a file that was deleted before the erasure, so those bytes stay until the
bucket's own rules remove them. A lifecycle rule that expires noncurrent versions (the storage
guide's), the variable set to `true`, or workload identities (spec 019) close it in a deployment.
It stays open: purging at every deletion by default would end the protection that versioning gives
against a mistaken deletion.

## What a run of the whole stack showed (closed on 2026-12-27)

The platform's own compose stack was brought up from the branch and driven through nginx with the
SDK: health, a chat, a client's function, a coding Run in the sandbox, an upload indexed and
searched, a cancel and the usage summary. Three faults showed that no test had reached, all also
on `dev` at 751d308.

### GAP-239: uploads on local storage could not be indexed (high, closed)

The local backend left every stored file readable by its writer alone, and the ingestion worker
runs as a user of its own, so with `STORAGE_BACKEND=local`, the default of a new install, every
file that was added to a vector store failed. Stored files are now 0640, the platform compose
files make the worker a member of the API's group, and `UPDATING.md` says how to open the uploads
that an earlier release stored. The same backend's health check raised a `NameError` for a missing
root instead of saying unhealthy; that is fixed too.

### GAP-238: a cancel broke a reply's stream off (medium, closed)

The engine ends a cancelled Run with a cancellation that the completion route did not catch, so a
streamed reply broke off without its end (the SDK raised a transport error) and a buffered one got
no answer. A streamed reply now ends with a `cancelled` status frame and `[DONE]`, a buffered one
with 409 and `run_cancelled`; a request whose client left stays cancelled.

### GAP-240: a cancel left an unhandled error from the provider's stream (low, closed)

The stream that a cancel cuts is left to be collected, which closes it, while the accounting scope
of the turn closes it too. A generator that is being closed cannot be closed again meanwhile, so
Core logged an unretrieved error for each such cancel, and when the collection came first the scope
counted its own cleanup as failed. A tracked stream is now closed by one of the two at a time.

## What a new local install with billing showed (closed on 2026-12-28)

A new install was brought up with billing switched on and run end to end with the billing service,
with a stand-in for the model provider.

### GAP-241: the local billing setup left Core unable to reach the billing service (medium, closed)

Core calls the billing service over HTTPS only, but `provision-billing` pointed it at
`https://platform.local` without the certificate authority of that name, so every managed model call,
stored file and billed tool was refused as unavailable. It also kept the example's admin key path,
which names no file. The overlay now gives Core the authority (`INTERNAL_TLS_CA_FILE`), mounts a
provider key that the operator names and creates the tool bridge's files (INV-INF-30).

### GAP-242: a runtime brought up as root on Linux refused every file upload (low, closed)

The CLI made the file share as the running user, while Samba writes it as `SAMBA_USERID`. An empty
share is now handed to that user when the CLI runs as root, and an unwritable one is named with the
command that fixes it (INV-DST-05).

## Training application gaps (closed on 2026-12-26)

### GAP-210: a dataset could name another tenant's file (critical, closed)

- **Where it was**: `training/services/dataset_service.py` and `training/worker.py`. Registration
  took any `file_id`; preparation and the worker read the storage record of that id, and a hard
  delete marked the file deleted. None of them named the owner.
- **Impact**: a tenant who knew another tenant's file id could train a model on the file and
  delete it.
- **Resolution**: a dataset is registered only over a live file of the caller (404 otherwise), the
  bytes of a dataset are read only through the owner check, and a hard delete marks only the
  owner's own file (spec 010, task T008). A row written before this that names another owner's
  file fails at preparation and training.
- **Regression tests**: `test_training.py::test_a_dataset_is_registered_only_over_a_live_file_of_its_owner`
  and `::test_training_reads_and_deletes_only_a_file_of_the_datasets_owner`.
- **Guard**: M-TRN04-01 to M-TRN04-04.
- **What it does not do**: it does not look for rows written before it; a deployment that ran
  training can list them with a join of `datasets` on `files` where the two owners differ.

### GAP-211: the legacy model routes changed serving without an administrator (high, closed)

- **Where it was**: `training/routers/fine_tuned_models_router.py`. `POST /{model_id}/deactivate`
  and `POST /base/{base_model_id}/deactivate` authenticated nobody; `activate`,
  `base/{id}/activate` and `deactivate-all` took any key, and `deactivate_all_models` deletes every
  deployment, whoever owns it. The shipped gateway forwards these routes.
- **Impact**: one tenant, or anyone who reached the gateway, removed every deployment or replaced
  it.
- **Resolution**: the five routes require an administrator (401 without a key, 403 for a tenant);
  they stay for the SDK's deprecated `client.models` calls. A test walks every route of the
  training application (spec 010, task T009).
- **Regression tests**: `test_training.py::test_every_training_route_authenticates_and_only_an_administrator_changes_serving`
  and `::test_the_legacy_activation_and_teardown_still_serve_an_administrator`.
- **Guard**: M-TRN05-01 to M-TRN05-04.

### GAP-212: a training job's status changes were not conditional (high, closed)

- **Where it was**: `training/worker.py` and `services/training_service.py::cancel_training_job`.
- **Impact**: a cancel that met the worker could end as `completed` with a model; a job that ended
  between the cancel's read and write stayed `cancelling` and held its dataset; a redelivered
  message ran a finished job again; the model's owner came from the queue message.
- **Resolution**: each change of a job's or a preparation's status is one conditional update on the
  status it leaves (`services/job_state.py`); the worker takes the owner from the job row
  (spec 010, task T010).
- **Regression tests**: `test_training.py::test_a_cancel_that_meets_the_worker_answers_with_what_is_stored`,
  `::test_a_job_that_was_cancelled_is_neither_started_nor_completed` and
  `::test_a_message_delivered_again_runs_nothing_and_the_owner_is_the_jobs`.
- **Guard**: M-TRN02-01 to M-TRN02-05, and M-TRN-02 as before.

### GAP-219: a job or preparation whose process died never ended (high, closed)

- **Where it was**: `training/worker.py` and `services/dataset_service.py::prepare`.
- **Impact**: a job left `in_progress` by a dead worker, or a dataset left `processing` by a
  stopped API, stayed so for ever; the dataset could not be deleted; a message popped by a worker
  that died before its claim left the job `queued` for ever.
- **Resolution**: claimed jobs and preparations keep a heartbeat (`services/liveness.py`); the
  training API sweeps every minute, ends what has been silent for five minutes, removes a stopped
  job's partial adapter and queues a lost job again (spec 010, task T011).
- **Regression tests**: `test_training.py::test_a_job_whose_worker_stops_fails_and_leaves_nothing`,
  `::test_a_job_that_is_worked_on_keeps_its_heartbeat`,
  `::test_a_preparation_that_stops_fails_and_can_be_started_again` and
  `::test_a_queued_job_whose_message_was_lost_is_queued_again`.
- **Guard**: M-TRN06-01 to M-TRN06-05.
- **What it does not do**: a worker of an earlier release keeps no heartbeat, so the worker and
  the API are upgraded together.

### GAP-213: a trained account could not be erased (high, closed)

- **Where it was**: `services/account_erasure.py::erase_user` and `training/unsloth_train.py`.
- **Impact**: erasure answered 409 for ever once a dataset, job or fine-tuned model row existed;
  the account's jobs ran on under the quarantine; copies of the dataset stayed in the shared
  Hugging Face cache and `/tmp/outputs`.
- **Resolution**: `services/training_erasure.py` stops jobs and deployments at the quarantine,
  erasure waits for the work to end and removes adapters and rows, and the trainer works in a
  per-run directory that the worker removes (spec 010, task T012).
- **Regression tests**: `test_training.py::test_erasure_removes_every_trace_of_an_accounts_training`,
  `::test_the_quarantine_stops_training_and_erasure_waits_for_its_end`,
  `::test_erasure_refuses_while_the_adapter_directory_cannot_be_reached`,
  `::test_no_training_starts_or_yields_a_model_for_an_account_being_erased`,
  `::test_the_worker_leaves_no_copy_of_a_dataset_behind` and
  `::test_the_trainer_keeps_its_copies_of_the_data_in_the_runs_scratch`.
- **Guard**: M-TRN07-01 to M-TRN07-10.
- **What it does not do**: copies made by earlier releases (the `datasets` directory of the
  Hugging Face cache, `/tmp/outputs` in the worker) are removed by the operator.

## What an end-to-end run of local DEV showed (closed on 2026-12-29)

### GAP-243: a Run on a managed model records sampling settings that it never sends (medium, closed)

The managed transport dropped every `temperature` and refused `top_p`, and the managed workers sent
neither, yet the Run of a managed model recorded the Assistant's two values, and a request that set one
was refused: an owner who tuned them saw no effect and no refusal (INV-RUN-14, FR-020 of spec 005).

- **Fix**: the values are sent to the managed models that take them. GPT-OSS and the Qwen models take
  both, from 0 to 1, the range that Amazon Bedrock documents (`clients/bedrock_models.py::sampling`);
  Kimi fixes its own and Ergo is reported to accept its defaults only, so a request that names either
  is still refused and their Runs record none. An Assistant's untouched 1 leaves a managed model its
  own default. The read model writes 1 where a Run records none.
- **Proof**: `test_run_execution.py::test_a_run_on_a_managed_model_records_no_sampling_that_no_call_sends`
  and `::test_a_managed_model_that_takes_sampling_records_the_runs`,
  `test_inference_accounting.py::test_a_managed_call_carries_the_runs_sampling_where_its_model_takes_it`,
  `test_managed_hold.py::test_the_managed_transport_sends_only_sampling_that_its_model_takes`.
- **Guard**: M-RUN14-12 to M-RUN14-21.
- **What it does not do**: no live provider call was made, so that GPT-OSS and Qwen take the values
  rests on Amazon Bedrock's documentation. The compatible routes of spec 016 still send none (D7).

### GAP-244: a reply that was a JSON object was taken for a tool call and lost (medium, closed)

A reply that began with a brace before any other words was handed on as the arguments of a call, on
every model whose calls are read from the text of its reply. No call was found in it, so nothing
reached the client or the thread and the Run failed as one whose model had said nothing; prose that
began with a brace lost the part in braces (INV-RUN-22, FR-028 of spec 005).

- **Fix**: the block that opens a reply is held until its closing brace
  (`clients/delta_normalizer.py::_OpeningBlock`). It is a call only by the call parser's rule, an
  object with a name and arguments, or where it has both keys and cannot be read; anything else is
  the reply. A long block goes on before it is whole once it shows what it is.
- **Proof**: `test_run_completion.py::test_a_reply_that_opens_with_a_brace_is_saved_as_written_and_completes_its_run`
  and the tests beside it, on every worker that reads calls from text, and
  `apps/core/tests/unit/test_opening_brace_normalizer.py` on the Python and the Rust normaliser.
- **Guard**: M-RUN22-01 to M-RUN22-10.
- **What it does not do**: no live model was asked. A reply of less than 2,000 characters that opens
  with a brace now arrives in one piece, and a reply that is an object with a `name` and `arguments`
  is still taken for a call.

## What a real model's replies showed (closed on 2026-12-29)

### GAP-245: a GPT-OSS reply showed the model's reasoning as its own text (high, closed)

GPT-OSS on Bedrock writes its reasoning into its text and may wrap each piece of it in an envelope
of its own, one after another. Core read the first envelope alone and took everything behind it for
the answer, so the reasoning reached the reader as part of the reply, was saved into the thread with
it and was sent to the model again on later turns (INV-INF-09, `clients/bedrock_gpt_oss_stream.py`).

- **Fix**: every envelope that stands before the answer is read as reasoning; a tag quoted in the
  answer stays as written. White space between two envelopes is dropped, and a stream that ends on a
  half-written envelope is still a broken one.
- **Proof**: `test_openai_compat.py::test_reasoning_that_came_in_many_envelopes_is_no_part_of_the_reply`
  and `test_coding_reply_ends.py::test_reasoning_in_many_envelopes_is_not_the_reply_of_a_run`, both of
  which fail on the code before the change, and `apps/core/tests/unit/test_bedrock_gpt_oss_stream.py`.
- **Guard**: M-INF09-61 and M-INF09-62.
- **What it does not do**: replies that were saved with their reasoning stay as they are. No live
  model was asked after the change.

## What holding the specs against the code showed (closed on 2026-12-30)

Every change that was merged after the specs of 2026-12-26 was read against them, and what the text
promised was looked up in the code. Four changes had come without a word in any spec: the record of
withdrawn access, the replacement of the keys that protect stored secrets, the sweep of what shells
leave behind, and the migration head that a release asks an image for. They have rules, proofs and
mutants now. The reading found seven faults, and the replacement of keys had none, only no proof
(INV-INF-31, M-INF31-01 to M-INF31-08).

### GAP-246: access that was taken away stayed with a proxy that missed the message (medium, closed)

The egress proxy and the git proxy hold the credentials and the GitHub tokens that running coding
sessions use. When an owner replaced or deleted one, Core told the proxy, three times at most, and only
its log knew when that failed. A proxy that was restarting kept the old value until the session ended
or the lease ran out, and an erasure counted as done meanwhile (INV-COD-59, INV-COD-23).

- **Fix**: the withdrawal is recorded in the transaction of the change
  (`services/coding_revocations.py::enqueue`), and a program in the API's container repeats it until the
  proxy confirms (`daemons/reconcile_coding_revocations.py`): after 15 seconds, then after twice as long
  each time, at most 15 minutes. An erasure deletes nothing before both proxies have confirmed. Most of
  this was built on 2026-12-29; a link that a new one replaces was left out then, and is in it now.
- **Proof**: `test_coding_revocations.py`, nine tests over the real services, record and program, with
  proxies that fail, are away or answer.
- **Guard**: M-COD59-01 to M-COD59-16.
- **What it does not do**: while its feature is switched on, a proxy that stays away holds up every
  erasure, which answers 409 meanwhile and can be asked for again; with the feature off a missing proxy counts as
  confirmed.

### GAP-247: records of withdrawn access were kept for ever (medium, closed)

A record holds a hash of its owner and the host of the credential, and none was ever deleted: the table
grew with every change of a credential, and the hosts that a person had chosen stayed after the account
was erased, under a hash that anyone who knows the account's id can compute (INV-COD-59).

- **Fix**: a record goes a day after its confirmation (`purge_confirmed`), and an erased account's with
  the erasure (`erase_owner`). A record that still waits is never deleted.
- **Proof**: `test_coding_revocations.py::test_a_confirmed_revocation_goes_after_a_day_and_a_waiting_one_never`
  and `::test_an_erased_account_leaves_no_revocation_record`.
- **Guard**: M-COD59-06 to M-COD59-09 and M-COD59-17 to M-COD59-20.

### GAP-248: `LOG_LEVEL` did nothing to the API's log (low, closed)

A module of the computer shell set up the log while the API imported it. The first set-up wins, so the
API's own changed nothing: an operator who asked for warnings only still got every line, and the lines
had no time (INV-ARC-12).

- **Fix**: the API alone sets up its log, with time, level and name on every line. `LOG_LEVEL` takes INFO,
  WARNING, ERROR or CRITICAL; a lower, an empty or an unknown one is INFO, because below it libraries
  write what they send and receive, which is what Runs say (INV-RUN-11).
- **Proof**: `test_process_start.py::test_the_api_alone_sets_up_its_log_as_the_operator_asks`, in a process
  of its own, and `::test_a_level_that_is_none_or_too_low_is_info`.
- **Guard**: M-ARC12-01 to M-ARC12-04.

### GAP-249: an image could not name its migration head without a database (medium, closed)

A release asks the new image for its migration head before it gives it any setting. A migration takes
its table from the service that uses it, and that service opened the database while it was imported, so
the question failed and the release stopped. It happened twice, with two services, because nothing asked
an image this question before a release did (INV-ARC-11).

- **Fix**: both services import the database where they use it (`services/agent_memory.py`,
  `services/coding_revocations.py`).
- **Proof**: `test_process_start.py::test_an_image_names_its_one_migration_head_without_any_setting` asks
  for the head with an empty environment, which also shows two heads.
- **Guard**: M-ARC11-01 to M-ARC11-03.

### GAP-250: Core's package asked for a web framework that its images no longer had (low, closed)

The images install from the pinned list, and `pip install apps/core` from the package's own
dependencies. The list had moved to a newer FastAPI and the package had not, so an install for
development got versions that Core is not built for (INV-ARC-09).

- **Fix**: the package asks for the image's FastAPI (`apps/core/pyproject.toml`).
- **Proof**: `test_request_handling.py::test_cores_package_asks_for_versions_that_its_image_installs`
  compares every dependency of the package that the image's list pins.
- **Guard**: M-ARC09-03.

### GAP-251: the sandbox's log named a file whose upload failed (low, closed)

What a file of a Run is called comes from the user or the model. When its upload failed, the sandbox's
log named it and gave the failure's own words, which can quote what was sent (INV-RUN-11).

- **Fix**: the line has the session and the class of the failure
  (`sandbox/services/shell_session.py`). The reader of the stream still learns which file is missing.
- **Proof**: `test_sandbox.py::test_a_shell_names_every_file_that_it_does_not_return`.
- **Guard**: M-RUN11-28.

### GAP-252: the files of a shell that ended with its server stayed on the host (medium, closed)

A shell removes its directory when it ends. One that ended with its server, by a crash or a restart,
left the directory behind, and nothing looked for it: a user's files stayed on the host's disk until the
account was erased (INV-SBX-07).

- **Fix**: the sandbox server removes a shell's directory that nothing has changed for ten minutes, twice
  the time after which an idle shell ends, at its start and then every minute, and only while no shell and
  no code run is there (`sandbox/services/run_workspaces.py::sweep_shell_workspaces`, built on 2026-12-29;
  the proof is new).
- **Proof**: `test_sandbox.py::test_a_shells_leftover_directory_goes_once_no_shell_can_still_use_it` and
  `test_coding_agent.py::test_the_code_interpreters_sweeps_run_beside_live_coding_sessions_only`.
- **Guard**: M-SBX07-12 to M-SBX07-16.

### GAP-253: a value that its column could not hold was answered as Core's own failure (medium, closed)

MySQL refuses a whole row for one text that is longer than its column, one that is no UTF-8 or one number
that is out of range. The routes that write an Assistant, a Run, a message, an Action or an upload met
that refusal as an unplanned failure, so a caller whose instructions had more than 64 KB, whose name had
more than 128 characters or whose text had been cut inside an emoji read a bare 500, which named neither
the field nor its limit. A message with half an emoji for a coding Run at work was taken in, and failed
only when the engine wrote it into the thread (INV-ARC-13). The suite had not shown it, because SQLite
stores anything.

- **Fix**: one check, asked before each of these writes, reads the limits from the models and answers 422
  with the field and what it may hold (`services/storable_values.py::refuse_unstorable`). Nothing that was
  stored before is refused now.
- **Proof**: `test_storable_values.py` sends one value too much for every field of every such request, and
  what just fits; `test_mysql_storable_values.py` holds the check's limits against the columns that the
  migrations build on a MySQL server, and stores what just fits there.
- **Guard**: M-ARC13-01 to M-ARC13-23.

### GAP-254: a null in the place of a Run's metadata took the engine's keys away (medium, closed)

A patch of a Run's fields refuses a key of the engine's by its name (GAP-32). A null in the place of the
whole object named none, and was stored: the engine's keys were gone, the claim of the request that
executes the Run among them, which a second request of the same owner could then take (INV-AUT-03,
INV-RUN-13). It concerned the owner's own Run only.

- **Fix**: the patch takes an object, which it merges, and answers 422 to anything else
  (`run_metadata_policy.py::reject_cleared_metadata`).
- **Proof**: `test_execution_authority.py::test_a_client_cannot_clear_the_engines_bookkeeping_with_a_null`.
- **Guard**: M-AUT03-13 and M-AUT03-14.

### GAP-255: where memory ran out, the sandbox service could end instead of a run (medium, closed)

The sandbox container gives its processes one place in the order in which the kernel ends processes when
memory runs out, so the service had no better place than the code that it runs. At the memory cap that an
operator had set, or on a host without memory, the kernel could take the service, and every run of every
account went with it. supervisord started it again at once, but gave it up after four starts in a row that
ended within a second, in a container that Docker still saw running. And no compose file set a cap by
itself: without a word from the operator the sandbox could take the whole memory and every CPU of the
host (INV-SBX-20).

- **Fix**: the processes that hold a run's memory start ahead of the service in the kernel's order, and the
  watchdog moves them up by the share of its limit that the run holds, so the run that is nearest to its own
  limit goes first and the service last (`isolation/gvisor.py`, `isolation/watchdog.py`); supervisord starts
  the service again without end (`docker/sandbox/supervisord.conf`); and the compose files cap the container
  at 8 GB and 2 CPUs, which `pdavid` replaces by half of the machine's memory and three quarters of its CPUs
  where the operator set nothing (`start_orchestration.py::_cap_sandbox_service`).
- **Proof**: `test_sandbox.py::test_every_run_goes_before_the_service_where_memory_runs_out`,
  `test_sandbox.py::test_the_run_that_holds_the_most_of_its_limit_goes_first`,
  `test_sandbox.py::test_the_service_is_started_again_however_often_it_ends` and
  `test_sandbox.py::test_the_platform_caps_the_sandbox_service_by_the_machine`; on the real runtime,
  `sandbox_isolation/test_limits.py::test_what_a_run_holds_decides_when_the_kernel_ends_it`. The sandbox's image
  was also filled past a cap by hand ([../013-execution-sandbox/research.md](../013-execution-sandbox/research.md), D18).
- **Guard**: M-SBX20-01 to M-SBX20-13.

### GAP-256: a server that speaks MCP 2026-07-28 refused the calls of its tools (medium, closed)

Since its version of 2026-07-28 MCP has a call repeat in headers the arguments that the tool's schema marks, so
that a proxy in front of a server can read them, and a server refuses a call without them with 400. The MCP SDK that
Core uses does this by itself, with the marks of a listing on the same connection. A Run never listed: Core reads a
server's tools when their owner attaches them, on another connection. So each call of such a tool was refused, and
the model read only that it had failed (INV-TOL-20). GitHub's own server marks the repository's owner and name in
44 of the 59 tools that only read. Looking its tools up and attaching them worked, so nothing pointed to it, and no
test had a server of that version whose tools mark anything.

- **Fix**: where the server speaks such a version, the client reads its list until it has the tool, once and
  before the first call (`orchestration/mcp_remote_client.py::_look_up`), within the bounds of a discovery and the
  time of one request. An older server is asked for nothing before the call.
- **Proof**: `test_tooling.py::test_a_call_repeats_in_headers_what_the_schema_of_its_tool_marks`, against the SDK's
  own server, which refuses such a call like GitHub's,
  `test_tooling.py::test_the_look_up_of_a_tool_is_bounded_and_the_call_is_made_anyway` and
  `test_tooling.py::test_a_server_of_an_older_protocol_is_asked_for_nothing_before_the_call`. With GitHub's server,
  version 2.4.2 and built from its source, an agent read an issue and the log of a CI job.
- **Guard**: M-TOL20-01 to M-TOL20-07.

### GAP-257: a second answer to one tool call was taken, and an answered call could be run again (medium, closed)

A call of the client's own function is handed to the client, which answers it with a message in the thread and
records on the call how it ended. Core stored every answer that came. The model is sent the first one (PI-19), but
whoever sent a second was told that it was taken, and went on with it: two programs of one customer, or one
program that asked again. A second program could also set a call that had its answer back to `processing`, run the
function once more, and replace the result on the record. The SDK did half of it by itself: where the reply to an
answer got lost on the way, or the write that says how the call ended failed, it took this for a failure of the
function and handed in an error as a second answer. Two smaller faults hid behind it. An answer that named its call
only as the model had was not found again under the call's record, and an answer that named the record alone reached
the model without the call's own id. And no completed call said when it was completed, because its state was
compared with a text that an enum member never has.

- **Fix**: `services/message_service.py::submit_tool_output` finds the call that an answer names, keeps its first
  answer with both names of the call, gives the stored message to whoever sends the same again and refuses another
  one with 409; `services/actions_service.py::_repeats_the_end` holds an owner's writes of an answered or completed
  call to one end. A call that was given up without an answer can be taken again, as before. The SDK's helpers
  (`clients/runs.py`) send the same answer once more where Core did not confirm it, hand in nothing else where it is not
  confirmed again, and go on where only the end could not be recorded (INV-RUN-23, INV-SDK-04).
- **Proof**: the tests of both rules in `test_run_execution.py` and `test_sdk.py`, the latter with the SDK's helpers
  against Core's own routes and a reply that gets lost, and in `test_mysql_meetings.py` two answers, and an end and a
  claim, at the same moment on a MySQL server.
- **Read twice more** (2026-12-31), before its release: a call whose client had handed in the answer and recorded no end
  still counted as waiting, so a program that asked for the waiting calls was given it again and again and never came to
  the next one; and a program that had lost the reply to its answer twice could not finish the call without running the
  function a second time. `services/actions_service.py::get_pending_actions` leaves an answered call out, and the SDK keeps
  an answer that nobody confirmed and hands it in again (005: T121, 012: T041). The second time: a call whose claim got no
  reply was named to nobody any more, and an answer that Core did not take for a moment (an error of its own, a key that was
  no longer valid, too many requests) was followed by an error for the model. The SDK keeps the whole call until it is
  brought to its end (012: T043).
- **Guard**: M-RUN23-01 to M-RUN23-22, M-SDK04-01 to M-SDK04-11 and M-SDK04-15 to M-SDK04-23.

### GAP-258: the SDK wrote its log into the program that used it, conversations included (medium, closed)

A library's log belongs to the program that uses the library. The SDK and the file service logged through a helper of the
shared package (`LoggingUtility`) that had a handler and the level DEBUG of its own, so every line of the SDK went to the
standard error of the program that used it, whatever that program had set up, and each error went to its standard output
as well. A program that asked for the messages of a thread in the form that a model reads found the whole conversation and
the system message in its log at INFO; the lines about web pages and searches quoted the address and the words. The helper
also formatted the finished text of an error once more to print it: where the text held a percent sign, as an encoded
address does, `%20b` was read as a placeholder, and the caller got `TypeError: not enough arguments for format string` in
place of the error that it could have handled. In Core's API, which uses the SDK, the lines stood in the log twice, and
`LOG_LEVEL` did not decide them: INV-ARC-12 had asked who configures logging, not whether a logger keeps a handler of its
own. That the helper prints was known ([016 research](../016-coding-agent/research.md), E53), and the command-line client
had been shielded from it; the rest was found when the helper was to be taken out.

- **Fix**: each module of the SDK and the file service has Python's own logger of its name, with no handler and no level;
  the helper stays in the shared package for the releases of the SDK that import it, as that logger and no more. The lines
  at INFO name what was done and the id, and quote nothing. The command-line client is a program that uses the SDK, so it
  sets up its own log: the SDK's warnings on standard error, and every line with `--verbose` (INV-SDK-05).
- **Proof**: `test_sdk.py` runs a program of its own that uses the SDK and reads what it prints, with an error whose text
  holds a percent sign among it; runs the command with and without `--verbose`; and reads the lines that the calls which
  handle messages, tools and searches write. `test_process_start.py` looks for a handler or a level on every logger that
  Core's API has when it starts.
- **Read twice more** (2026-12-31), before its release: the lines at INFO quoted nobody, and those about a value that was
  refused still did: a tool's message without its call, arguments that were no JSON, an entry that a schema refused, a page
  in place of a reply. They name the place and the fault now (012: T042). The second time it was the replies of Core that
  did not fit what the SDK expects: the error quotes the value, and 21 lines wrote the error. One function says what such a
  line may hold, and a proof reads every line of the SDK for one that does without it (012: T044).
- **Guard**: M-SDK05-01 to M-SDK05-31, M-ARC12-05 and M-ARC12-06.

### GAP-259: two of the SDK's ways to answer a call never did (low, closed)

`RunsClient.watch_run_events` waits at a Run's event stream for a call of the application's function. It gave its parser the
stream line by line, without the line ends by which the parser knows that an event is over, so it never saw a call: the
function was not run, and nothing said so. It also ran in a thread of its own, where an error would have been lost.
`Entity.submit_function_call_output`, the short way to hand in an answer, asked for a client that is only made when the
program uses the messages: it failed with an `AttributeError`. After that it passed its arguments in the wrong order, so the
Assistant's id was the answer and the answer was the call's id. Both had been so since before this repository. They were
found when the repairs of GAP-257 were read once more.

- **Fix**: the first reads the stream as it comes and executes the call that it names as `execute_delegated_action` does,
  in the caller's thread; the second names its arguments and makes the client that it needs (INV-SDK-04).
- **Proof**: the tests of INV-SDK-04 in `test_sdk.py` run the listening helper beside the others, against Core's own
  route, and hand in an answer by the short way.
- **Guard**: M-SDK04-12 to M-SDK04-14.

### GAP-175: each call of a Kimi Run paid in full for all that was said and done before it (medium, closed)

A host with a prompt cache charges the start of a prompt that it has kept at a small part of the price (contract
[prompt caching](../007-inference-accounting/contracts/prompt-caching.md)). A Run's request to Kimi named a cache point behind
the instructions, by default since 2026-12-26 (007: T028). That asks for the explicit mode, in which AWS keeps what stands
before a point and no more. The reading of the same day saw what follows from it: the instructions are served, and the whole
history is charged as new input at every call, so the longer a Run lasts, the more of its cost is paid again. Nothing said
so to anybody, since every answer was right. Whether the host does as its documentation says was left to a measurement.
On 2026-12-30 20 small calls to Kimi K3.1 and K3 showed it to the token ([016 research](../016-coding-agent/research.md),
O52): the fifth call of such a Run was charged 6,268 of its 8,052 tokens in full, and 7 of 7,973 where nothing was named.

- **Fix**: `orchestration/workers/bedrock/bedrock_kimi.py` names no cache point, as for every other host that keeps prompts,
  and tells the model the hour in place of the second at which its Run began, so that a chat's next Run goes on from the one
  before. A deployment that wants the instructions alone kept sets `BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE=true` (INV-RUN-08).
- **Proof**: `test_prompt_cache.py` holds a chat's Runs and the calls of one Run on Kimi to what it holds the other hosts to,
  and with the setting on it looks for anything that changes before the point.
- **Guard**: M-RUN08-21 to M-RUN08-23.

### GAP-270: an MCP server that failed during a call cancelled the whole Run (high, closed)

A Run holds one session with each MCP server that it calls, and the model is to read of a call that failed what went wrong,
as of any tool. Where the connection itself broke during a call (the server refused it, went away in the middle or did not
answer in time) the MCP SDK does not raise what happened: it cancels the task that waits for the answer, and says what broke
only when the connection is left. Core took each such cancellation for the Run's own, so the whole Run ended as cancelled:
a chat without its reply, a coding task with its work half done. One server of one tool decided over the Run, and every owner
can attach any. The second half was quieter. A server that has been started again answers 404 to a session that it no longer
knows, by which MCP means that the client opens a new one. Core kept the session, so each later call of that server failed,
for as long as the Run lasted. Nothing pointed to either: every test had a server that answered, or one that could not be
reached at all when the session was opened. They were found on 2026-12-31, when another model read the work of the day
before with a fresh context and played it against servers that fail, and were shown on the released Core as well.

- **Fix**: `orchestration/mcp_run_session_manager.py` keeps what ended a session and answers the calls that were waiting for
  it with that, and passes a cancellation on only where the Run was cancelled; a session whose server no longer knows it is
  recognised where its requests are sent (`orchestration/mcp_outbound_transport.py`) and ends the same way. The next call
  opens a new session. The call that failed is not made again, because nobody knows whether the server carried it out: the
  model decides (INV-TOL-07).
- **Proof**: `test_tooling.py::test_a_server_that_fails_fails_its_calls_and_not_the_next`, over the MCP SDK's own client, with
  a server that refuses, one that does not answer in time and one that was started again, each with three calls at once, and
  `test_coding_outside.py::test_a_server_that_fails_during_a_call_does_not_end_the_run`, with a whole Run, a coding one and an
  ordinary one, that reads of the failure and calls the same server again.
- **Guard**: M-TOL07-11 to M-TOL07-15.

### GAP-271: an MCP server that never answered the goodbye held up whoever left it (medium, closed)

When the client leaves an MCP server it asks the server to end the session, and the MCP SDK waits for the answer as for any
other: up to five minutes, and longer where a part of it comes now and then. A Run that ends by itself does not wait for
its goodbyes (GAP-120). A Run that its owner cancels ends with them, so it stayed cancelling for minutes where one server
accepted the request and said nothing, and its thread took no other Run for as long. The look at a server's tools when its
owner registers or refreshes it was held up in the same way after it had read them. The repair of GAP-270 then gave the same
wait to a call that found its session gone. It was found on the same day, when another model read that repair, and shown
on the released Core as well.

- **Fix**: `orchestration/mcp_outbound_transport.py` gives the request that ends a session five seconds, and does not read
  what the server says to it; a session that ends by itself is out of the Run's way at once, so that a call which comes
  during the goodbye opens a new one (`orchestration/mcp_run_session_manager.py`). The whole end of a session is still cut
  off after 30 seconds (INV-TOL-07).
- **Proof**: `test_tooling.py::test_a_goodbye_that_nobody_answers_is_waited_for_a_moment`, over the MCP SDK's own client, with a
  server that starts its answer and never ends it: a Run whose server was started again, a Run that is cancelled, and the look
  at a server's tools.
- **Guard**: M-TOL07-16 to M-TOL07-18.

## How long information is kept, and what a deletion reaches (closed on 2026-12-31)

The maintainer asked how long the platform keeps what it records, what a deletion reaches, and how the access of one
account can be stopped. Reading the code for the answers found five gaps.

### GAP-260: a deleted conversation left its content in the records of its Runs (medium, closed)

The deletion of a thread took its messages, its workspace, its git link and its copy in Redis. Its Runs stayed, which is
right, because the ledger and billing point at them. They stayed with everything in them: the instructions and the metadata
that the owner had given them, the definitions of their tools, and in their Actions what each tool was asked and what it
answered. That is often the most private part of a conversation: a page, a file, a result of the client's own function. The
Runs of research workers and explorers, which work in threads of their own, kept the same, and where an engine had been
killed the worker's whole thread stayed. The owner was told that the conversation was deleted, and `GET /v1/runs/{run_id}`
still answered with parts of it.

- **Fix**: `services/conversation_cleanup.py` empties the Runs of a thread when its owner deletes it, with those that worked
  for them. An hourly pass finds the Runs of every conversation that is gone: those that were still at work then, and those
  that were left before this release. What a Run was stays: ids, model, status, times, counts and the names of its tools. A
  Run's metadata says when it was emptied, and no client writes that (INV-RUN-24).
- **Proof**: `test_evidence_retention.py` deletes conversations through Core's own route and reads what is left; two test
  functions of `test_mysql_meetings.py` let a deletion meet what works on the same rows on a MySQL server.
- **Guard**: M-RUN24-01 to M-RUN24-35.

### GAP-261: no evidence ever went, and nobody could hold any (medium, closed)

Every event of the ledger carries the date from which its class lets it go, at most a year after it was made. No program
looked at that date. Ledgers and the Runs of deleted conversations stayed until their account was erased, and audit records
for good. Evidence holds, which should keep what an investigation needs, had a table, and the purge of old
Runs honoured them, but nothing placed or released one. And the anchors, which prove that nobody changed a ledger, stood by
default in the container's log, which goes with the container: long before the evidence that they prove. A stack that was
installed before got no volume for them either, because the platform package adds no mount to a compose file that it finds.

- **Fix**: `daemons/purge_expired_evidence.py`, an hourly program of the API image, deletes the ledger of a root Run with that
  of everything it delegated once nothing in it is younger than 365 days, then the Runs that only the ledger still held,
  audit records and the months of anchors that prove nothing any more. `DRY_RUN` says what would go. `daemons/evidence_holds.py`
  places, lists and releases holds. `LEDGER_ANCHOR_SINK=dir:<path>` keeps a file a month, every shipped stack sets it to a volume
  of its own, and `pdavid` mounts a volume that a release brings in a stack that is already there. The verifier counts an epoch
  that went after its period as expired and still reports one that went before (INV-LED-09, INV-LED-05).
- **Proof**: `test_evidence_retention.py`, two test functions of `test_mysql_meetings.py`, and `test_log_retention.py` for the
  shipped stacks.
- **Guard**: M-LED-37 to M-LED-77.

### GAP-262: a restored backup brought back what had been deleted, and nothing said what that was (medium, closed)

The receipt of an erasure stands in the database that the erasure changed, and of any other deletion there was no record. A
database that is restored from a backup therefore held again every account, conversation, file and note that had been deleted
since the backup was made, with keys that worked, and the receipts that would have said so were gone with the rest.

- **Fix**: `services/deletion_journal.py` notes each deletion in the file storage before it is answered: the time, a hash of the
  account and the request, never the account's id and never content. An entry goes when no kept backup needs it. After a
  restore `daemons/replay_deletions.py` repeats what was deleted since: the accounts first, then every other deletion as the
  account that asked for it, through Core's own routes. It says what waits, and says so too where the backup is older than the
  journal (INV-ARC-14). `apps/core/docs/restoring-a-backup.md` tells an operator the order.
- **Proof**: `test_deletion_journal.py` copies the database, deletes, puts the copy back, runs the command, and looks at what
  is there and what is not.
- **Guard**: M-ARC14-01 to M-ARC14-23.

### GAP-263: nothing stopped the access of one account but its erasure (medium, closed)

An account that is misused, or whose key has leaked, has to be stopped at once, and may have to be given back. An administrator
could revoke its keys one after the other, while its owner made new ones and its Runs went on; or erase it, which deletes
everything. No route gave a revoked key back, so a suspension that ended well still cost the owner every key.

- **Fix**: `services/account_access.py` behind three routes of the administrator's: one closes the access, cancels the Runs that
  have not ended and answers which keys it turned off; one opens it with that list; one says how things stand. Nothing that the
  account owns changes, and an administrator's account is refused (INV-IAM-18).
- **Proof**: `test_iam.py`, over the routes: which keys work, what the Runs come to and what stays.
- **Guard**: M-IAM-95 to M-IAM-108.

### GAP-264: logs and traces had no end (medium, closed)

A log may name accounts, Runs and addresses, so it should not stay for good. On a host that the
release workflow deploys to, Docker limited a container's log by its size alone, so on a quiet service it went back to the day
on which the container started; the journal kept what the disk had room for; and the system's own rotation kept five weeks. The
tracing service of the shipped stack kept every trace in its memory until it was restarted.

- **Fix**: the deployment writes three limits on its host after each release that is live, by age: `tools/deploy/core-production.py`
  (`limit_logs`). One that is there already is left alone, and one that cannot be set is said and fails nothing. Every shipped
  stack's tracing service keeps a trace for three days, also a stack that was installed before (INV-ARC-15).
- **Proof**: `test_log_retention.py`, `tools/tests/test_core_deployment.py`, and once by hand on the tracing image that the stack
  names: with a limit of 20 seconds it answered for a trace after two seconds and no longer after 26.
- **Guard**: M-ARC15-01 to M-ARC15-16.

### GAP-265: whoever installed the SDK got the server's database packages with it (low, closed)

`projectdavid_common`, which the SDK and the server share, held one function that looks up in the database whether a user is
an administrator. For its sake the package asked for the ORM package and SQLAlchemy, and with them came PyMySQL, passlib and
bcrypt: 5 of the 31 packages of an installation and more than half of its size. An application can use none of them. Each has
to fit beside the application's own packages and to be kept free of known flaws, and a change of a table made CI check, and the
release flow publish, what clients install.

- **Fix**: the function and both requirements left the shared package. Core's API had the same function already and uses it
  everywhere now; the training application has its own (INV-SDK-06). No release of the SDK ever imported the function.
- **Proof**: `test_package_floors.py`: what the SDK and the shared package ask for, every module of both imported where the
  server's packages are missing, and who counts as an administrator in either application. By hand, in empty environments:
  26 packages and 16 MB instead of 31 and 38 MB.
- **Guard**: M-SDK06-01 to M-SDK06-07.

### GAP-266: what a host of a coding session's list may learn was left to the list alone (medium, closed)

The rules of a coding session's network said which hosts it reaches and that it only downloads. They did not ask what a
host does with a request, so what a host is told beside the address was the client's own text, and two hosts that fetch
for whoever asks them were kept away by the default list alone (GAP-136).

- **Fix**: the proxy writes those parts itself (INV-COD-60; [egress-and-abuse.md](../016-coding-agent/contracts/egress-and-abuse.md),
  section 3, step 4b): the client's name from a fixed list and no version, one plain range or none, one spelling of the
  address where a host publishes records of its downloads, and Go's module mirror and checksum database only for what
  they hold, wherever they are listed. An operator who does not run this version yet can keep network off for coding
  sessions (`CODING_EGRESS_ENABLED=false`, the default).
- **Proof**: `test_coding_egress.py`, nine test functions over the real proxy; 75 of their cases fail on the code before.
  A real `pip`, `git` and `go` still download through it.
- **Guard**: M-COD60-01 to M-COD60-27.

### GAP-267: an image of Core could hold two versions of one package, and older ones of ours than its release (medium, closed)

Two images installed their lists of packages apart and copied the results together. Where both lists brought a package,
its files lay over each other in two versions: an API image once held two releases of its web framework and did not start.
The versions of this repository's own packages stood in the files of each image, which somebody edited after a release of
theirs: twice the ORM in Core's images had to be corrected after the release, and a repair of the services package
reached no image by itself. The services package named four libraries that it does not use, and no upper version of the
framework that it does. No build or release started an image before it got its version.

- **Fix**: one program fills every image in one order and checks it (`apps/core/docker/siblings/image_packages.py`). The
  release writes which of our packages an image contains and publishes them first; a candidate releases whatever an image
  contains, and Core with it; an image is pulled again and started before it gets its version (INV-ARC-16; FR-035;
  `RELEASING.md`, "Our own packages"). The services package names what it uses.
- **Proof**: `test_image_packages.py` and the tests of the release's programs (`tools/tests/test_siblings.py`,
  `test_propagate_internal.py`, `test_start_image.py`, `test_build_check.py`, `test_floors.py`). By hand: the lists of the
  sandbox (77 packages), the API (127) and the training image (168), each installed once and without a conflict; the API's
  started on an empty database, which had every column of the ORM afterwards.
- **Guard**: M-ARC16-01 to M-ARC16-31.

### GAP-268: a tool call that a model wrote in the form of its own family was shown to its reader or lost (medium, closed)

Every model family writes a tool call in marks of its own, which its server is meant to read and to send as data. Where a
server left them in the reply's text, Core made a call of one of these forms, JSON between the tags that Qwen uses. It knew the
marks of Kimi's and GPT-OSS's calls and handed on their arguments without the function's name, and took what GLM, Qwen's coding
models and older DeepSeek models write for a block that it could not read: those calls were lost. The calls of Llama,
Mistral, Gemma, Kimi K3, Nemotron, Apriel, Phi and newer DeepSeek models reached the client and the thread as words, with
their marks. One worker found a part of DeepSeek's form when the reply was over, after its marks had been shown. Nothing
was done in any of these cases and the run was completed; a coding run asked its model again. A client of the compatible
route took the words before a lost call for the whole answer. Two calls that a server had sent as data without numbers
became one, with both names.

- **Fix**: one reader for the forms of eleven model families (`apps/core/src/api/entities_api/clients/native_tool_calls.py`),
  behind every worker that reads its model's text and behind the compatible route. The name of the model that was asked says
  which forms its reply may hold. A call is handed on once, whole, in Core's own form, with its values in the types that its
  function declares; what is no call stays as it was written; a call that nobody can read is counted, and neither run nor
  shown (INV-RUN-25; FR-031 of [005](../005-run-execution/spec.md)). The way of the one worker is gone.
- **Proof**: `test_native_tool_calls.py` over one transcript for each form, `test_coding_reply_ends.py` with every worker,
  the engine and the sandbox's admission behind it, and `apps/core/tests/unit/test_native_tool_calls.py`, which cuts 26 forms
  at every sign and compares the compiled reader with the one in Python; CI runs it over both now. By hand: 60,000 random
  texts of whole, broken and mixed forms, read by both in three ways, with one result. No live model was asked.
- **Guard**: M-RUN25-01 to M-RUN25-79.

### GAP-269: the call of a cancelled Run went on until its model's server said its next word (low, closed)

A cancelled Run was `cancelled` at once, and its worker looked at the cancel when the next part of the reply came. A server
may say nothing for minutes before a reply begins. For that time the call went on, its connection stayed open, and a client
that read the Run's stream waited for its end.

- **Fix**: the wait for the next part ends half a second after the cancel was seen, on every worker
  (`apps/core/src/api/entities_api/utilities/deadlines.py::before_deadline`). A managed call still runs to its end for its
  bill (INV-INF-14), and nobody waits for it.
- **Proof**: `test_deepseek_provider.py`, where a stand-in for a provider stays silent while the Run is cancelled, and
  `test_coding_reply_ends.py`, where the same happens to every worker.
- **Guard**: M-RUN26-38 to M-RUN26-42 and M-RUN26-50 to M-RUN26-56, one for each worker that reads its model's stream
  itself.

### GAP-272: a machine that remembered nothing made another Assistant of the command's, with the same name (low, closed)

`projectdavid-code` kept the id of its Assistant in a file on one machine and looked nowhere else. On another machine, or once
that file was gone, it made another one with the same name, the same tool and the same instructions. Its user found several
alike in their account, and nothing said which of them were the command's, so an application that offers a user their own
agents offered these as well.

- **Fix**: the command looks for its own among its user's Assistants before it makes one
  (`packages/sdk/src/projectdavid/cli/code.py::CodingAgent`). It tells them by a mark in their metadata, and those that an
  earlier version made by its own instructions and their only tool.
- **Proof**: `test_sdk.py`, where the command's code starts on several machines of one user against Core's own routes.
- **Guard**: M-SDK07-01 to M-SDK07-21.

### GAP-273: a search was refused whenever another one was at the encoder (medium, closed)

One encoder turns the question of every file search into a vector, one question at a time. A question that came while another
was at work was answered with a 503 at once, and nothing asked again: of two searches at the same moment one failed, whoever
made them. An agent that searched twice in one turn read that its file search had failed.

- **Fix**: a question waits for its turn, for less time than its caller waits for the answer
  (`apps/core/src/api/entities_api/services/ingestion/query_runtime.py::QueryEncoder`).
- **Proof**: `test_knowledge_search_turns.py`, where the real client asks the service's real HTTP server many questions at
  once; only the embedding model is a stand-in.
- **Guard**: M-KNW23-01 to M-KNW23-07.

### GAP-274: a reply of some managed models that reached its limit was an internal error (medium, closed)

An ordinary Run on a managed Kimi, Qwen or GPT-OSS model whose reply ended at its limit of output tokens showed the whole
reply and then failed, with the words of an internal error and no code. The reply was not kept in the thread, so the next
question was answered without it. Every other model ended such a Run as completed, with the words that it had. A reply that
the limit cut off in the middle of a call failed with the same words, which said nothing of the limit. It was found when the
inference reference was held against the code (FR-038 of [007](../007-inference-accounting/spec.md)).

- **Fix**: the limit ends a managed reply as every other one
  (`apps/core/src/api/entities_api/orchestration/mixins/streaming_mixin.py::_provider_deltas`). A function call that the limit
  cut off still fails the Run, now with words of its own and the code `output_limit_exceeded`. INV-COD-11, which keeps such a
  call from being run, is restated for the one case that it still speaks of.
- **Proof**: `test_inference_docs.py`, where every managed model answers up to its limit, over the real route and engine.
- **Guard**: M-RUN17-07; M-RUN26-35 is re-anchored.

### GAP-275: a cancelled reply of seven workers ended with an error (medium, closed)

Seven of the engine's workers keep the words of a reply that a cancel cut, and then write that its Run is completed. The
Run refuses that, as it should, and the engine took the refusal for a failure: a streamed reply ended with an error frame
that said that a cancelled Run cannot change, and a buffered one with 500 in the place of 409. The native mode of the
default worker ended the stream without a word of the cancel. The Run itself was cancelled in every case, and its words
were kept. It was found when another model read the closure of GAP-269, and shown on `dev` at b65d199cb as well.

- **Fix**: where a turn or its end fails, the engine looks at the Run (`orchestrator_core.py::_was_cancelled`), and ends the
  reply of a cancelled one as every other cancelled reply. One place does it for all workers. Where the status cannot be
  read, the failure is told as before.
- **Proof**: `test_coding_reply_ends.py::test_a_cancel_ends_the_wait_for_a_server_that_says_nothing_more` reads the end of
  the reply on every worker, over the real route and engine;
  `test_error_text.py::test_a_failure_is_told_where_nobody_can_say_whether_its_run_was_cancelled`.
- **Guard**: M-RUN-52 to M-RUN-55.

### GAP-276: callers behind one proxy shared one allowance of requests (high, closed)

The shipped proxy counted requests by the address that they came from, 300 a minute and 50 at once. A stack behind a proxy
that ends TLS has one address for all its callers, and an application that calls for many people is one address in any
stack. A few people who worked at the same moment were refused, with a 503 that did not say when to ask again. Behind that
limit was the next one: each request computed the slow hash of its key, 0.22 seconds of a processor, so two processors did
nine requests a second and nothing else.

- **Fix**: the three copies of `nginx.conf` count for each key, and for each visitor where there is none (research D15); a
  refusal is a 429 with `Retry-After`. `runtime_exposure.py` takes the file to an installation that has the one of an earlier
  release. A process remembers a fingerprint of each key that it has checked and still reads the key's row at every request
  (`dependencies.py::_is_key_of`; research D14). The SDK asks again after a 429 where it did after the 503. Without the
  hash a program that asks for one thing after the other reached its allowance by itself, as the end-to-end run of an
  application showed: ten requests wait for their turn now, and only what goes beyond them is refused.
- **Proof**: `test_request_allowance.py` reads the configuration as nginx does;
  `packages/platform/tests/test_proxy_allowances.py` asks a real nginx the same. `test_iam.py` for the keys.
- **Guard**: M-ARC18-01 to M-ARC18-19, M-IAM12-01 to M-IAM12-09.
- **Measured** on a local stack, with an application in front: of twelve people who opened a chat at the same moment 49
  requests were refused before and none after. With two processors for Core their pages took 9 to 11 seconds with the
  hashes, and 1.3 to 1.5 without.
- **Left**: a deployment with an `nginx.conf` of its own changes nothing by itself ([plan.md](plan.md), "Requests a
  minute").

### GAP-277: a container's log and memory had no end but the host's (medium, closed)

Docker keeps what a container prints until the container is replaced, and no compose file of the repository said anything
else. The collector of traces had an exporter for finding faults switched on, which prints every trace in full, so the busiest
stack wrote the most. A full disk stops the database first. None of the services but the sandbox had a ceiling of memory
either: one that took all of it let the kernel choose which program ends.

- **Fix**: each service of the shipped files and of the generated one keeps three files of 50 MB. Each whose need does not
  follow the operator's data, their models or a setting of its own has a ceiling; the others say in the file that there is
  none until one is set. Both are settings in the examples. The collector prints no trace. `runtime_exposure.py` takes the
  collector's file to an installation that has the one of an earlier release, and leaves an operator's own `logging` and limits.
- **Proof**: `test_container_limits.py` finds every compose file and generator by itself and plays the upgrade of an older
  stack.
- **Guard**: M-ARC20-01 to M-ARC20-09.
- **Left**: a deployment with a compose file of its own changes nothing by itself ([plan.md](plan.md), "Logs and memory of
  the containers"). What an operator should know before the disk is full is INV-ARC-19's.

### GAP-278: an upgrade stopped the sandbox of an older installation (medium, closed)

The sandbox's container was given `SYS_ADMIN` and `/dev/fuse` until 2026-12-18, for a tool that is gone. Since 2026-12-27 the
shipped stack drops every capability and gives back the four that the supervisor in the image needs. An upgrade adds to an
operator's file what is not there and replaces none of its lists: `cap_drop` was not there and came, `cap_add` was there and
stayed. So the container of an older installation had `SYS_ADMIN` alone, its supervisor could not become the service's user,
and it ended at each start.

- **Fix**: `runtime_exposure.py` takes `cap_add`, `devices` and `security_opt` as one. Where they are what a release shipped,
  all three are replaced and everything else is dropped. Where an operator changed one, or Docker Compose cannot replace a
  list (before 2.24.4), nothing is dropped and the upgrade says so.
- **Proof**: `test_sandbox.py::test_an_upgrade_takes_the_container_of_an_earlier_release_to_these_privileges`, and the
  platform's own tests. The released image of the sandbox ends at once with the mixture, and serves with the new three.
- **Guard**: M-SBX09-34 to M-SBX09-36.
- **Left**: an installation that wrote the three in its own way keeps them, and is told.

## Other observations (not invariant violations)

- `api_key_router` was included twice in `routers/__init__.py`: duplicate routes and OpenAPI
  operations. Fixed 2026-12-26 (T044): it is mounted once, and
  `apps/core/tests/unit/test_router_wiring.py` refuses a route that is mounted twice and a router
  module that is not mounted.
- `routers/samba_router.py` was not mounted anywhere. It was the only caller of
  `FileService.get_file_as_signed_url`, and it called four `FileService` read methods without the
  required `user_id`, and took the owner of an upload from a form field, so mounting it would have
  crossed tenants. Removed 2026-12-26 (T044); the method now has no caller.
- `projectdavid_common.constants.platform` holds a second copy of the run monitor's two
  constants, and its `ACTION_REQUIRED_STATUS` is the member name `"pending_action"` as well (its
  `TERMINAL_STATUSES` is a correct set of strings). Nothing imports either one, so no behaviour
  depends on them, but a client that did would repeat GAP-09. Delete them or build them from
  `StatusEnum` (found while closing GAP-09, 2026-12-12).
- `utils/monitor_launcher.py::MonitorLauncher`, which runs the monitor on a thread, is not
  constructed anywhere in the SDK, and its `events` argument defaults to `None`, so building one
  without an object that carries `HttpRunMonitor` raises `AttributeError`. Its default action
  handler reads `id` and `function_args` from each pending action, while Core's pending-action
  rows carry `action_id` and `function_arguments`, so its log line would show `None` and `{}`.
  `Entity` declares a `_run_monitor` attribute and never sets it. Align the keys or remove the
  launcher (found while closing GAP-09, 2026-12-12).
- Core's `start_cancellation_monitor` (`orchestration/mixins/streaming_mixin.py`) keeps its own
  terminal set, which also holds `deleted`. No run is ever `deleted` (`RunStatus` has no such
  member, the status route accepts only `RunStatus` values and no code assigns it to a run), so
  the extra member is harmless, but it
  is one more copy of the terminal statuses that INV-ARC-02 does not compare and that can drift
  from the four it does (found while closing GAP-09, 2026-12-12).
- `RunCreate` carries `max_completion_tokens` (default 1000), `max_prompt_tokens` (default 500)
  and `tool_choice` (default `none`), and the `runs` table has the three columns, but
  `RunService.create_run` copies none of them into the new run and nothing in Core reads them
  from a run: a caller who sets a cap gets a run whose read model shows `null` (found while
  converging the run context, 2026-12-12). Either store and enforce them or take them off the
  request model; that is a product decision. (Decided and closed 2026-12-27 as GAP-163: a cap on
  completions is stored and applied, the other two are refused unless they are what a released SDK
  sends by itself.)
- The run purge daemon makes three passes, and only the first is about expired runs: `queued`
  runs and `pending_action` runs created more than `STUCK_RUN_MAX_AGE_HOURS` (24 hours by
  default) ago are hard-deleted too, behind the same evidence guard (PI-12), and their actions go
  with them. The age counts from the run's creation, not from the moment it began to wait, so a
  run that is awaiting a tool result when it turns a day old is deleted however recently it
  began to wait. No invariant or test covers the age rule of those two passes; whether a day
  counted from creation is the right limit is a product decision (found while converging the run
  context, 2026-12-12).
- A finished run could be set back to an active status while another run of its thread was
  active: `RunService.update_run_status` accepted any target except away from `cancelled`, so it
  broke INV-RUN-01 on a path that does not go through admission. The engine's own turn start
  cannot take it (`assert_execution_active` refuses a finished run before the turn begins); the
  administrator's status route could, and so could a status write that arrives after its run has
  finished. Found by the fourth converge pass over the run context and fixed on 2026-12-12
  (M-RUN-39 to M-RUN-42): the write takes the thread row, as admission does, and answers 409
  "Thread already has a non-terminal run." A refused write raises into its caller; in the engine
  an exception inside a turn reaches the outer handler, which stores a fixed reason in
  `last_error` and marks the run `failed` (GAP-18). Whether an administrator
  should be able to move a finished run to `cancelled`, which the status write allows today, is
  a product decision.
- `RunService.update_run_fields` still drops any key that is not in `MUTABLE_RUN_FIELDS`
  (`status`, `model`, `assistant_id`, a typo) without a word, as its docstring and INV-RUN-06's
  proof say; only `usage` and the two terminal clocks are refused. A mistyped field of a patch is
  acknowledged and lost, the pattern GAP-05 and GAP-13 closed for the profile and the clocks
  (found while closing GAP-13, 2026-12-12).
- `download_file` prints and logs `Entered /files/download route ...` at error level for every
  request; the line holds a file id and no secret, but it fills the error log.
- Core's and the services package's signers compute the expiry with
  `datetime.utcnow().timestamp()`, which reads the naive UTC time as local time. Signer and
  verifier share the idiom, so links verify and expire on time, but the `expires` value is the
  true epoch only when the server's timezone is UTC.
- `ThreadService.create_thread` crashed (`in_(None)`) when `participant_ids` was omitted at the
  service level; the router always passes a list, so only internal callers could hit it. Fixed
  on 2026-12-12 with the conversation gaps.
- Found by converge passes over the conversation context on 2026-12-12 and fixed the
  same day (M-CNV-23 to M-CNV-29): `create_thread` stored `{}` and acknowledged the metadata a
  client sent (constitution III: every accepted change is persisted); `PUT /v1/threads/{id}`
  acknowledged a `participant_ids` list and dropped it, so an owner could neither share a thread
  later nor revoke a participant (now the owner's list replaces the participants and the owner
  always stays one); `update_thread` wrote any other field it carried straight onto the row, so
  a field added to the update schema would have been able to reassign the owner (now only the
  three schema fields are applied); and a tool output submitted over HTTP had no author (now it
  records the caller like every other message that arrives over HTTP); `POST /v1/threads` turned
  the service's 400 for an unknown participant into a 500 "Failed to create thread" (now the 400
  reaches the client, and any other failure still answers the fixed 500). A repeated participant
  id now counts once at creation instead of answering 400.
- The `entities_api` wheel (`pip install entities_api`) can run only its command line: the server
  modules import `src.api.entities_api`, a package the wheel does not contain (the application
  module and most routers already did before GAP-15). Core releases as images; whether the wheel should keep shipping the
  server modules, or the package should be renamed, is the maintainer's call.
- Users are added to threads as participants without their consent; participants can read the
  thread but cannot change it or its messages (INV-CNV-04 confines messages to the owner).
- `validate_license` subtracted a timezone-aware `now` from the license's `expires_at`, so a
  license signed with a naive timestamp raised `TypeError` instead of returning INVALID. Fixed on
  2026-12-12 with GAP-08 (M-DST-13); the issuer script always signs a time zone.
- An assistant can reference another tenant's vector store id; retrieval is still authorised
  against the run owner (INV-KNW-03, INV-KNW-04), so nothing leaks, but the reference is
  accepted silently. The one path that read such a store's record back, an Assistant update that
  names it, was closed as GAP-34 on 2026-12-16.
- Removed on 2026-12-30 (T230): two Firecrawl clients that nothing called
  (`platform_tools/handlers/web/web_search_handler.py` and `services/search_service.py`), which
  would have sent model-chosen URLs to a crawler without the outbound network policy (found by the
  009 convergence check, 2026-12-11); `services/searxng_service.py`, a client of the search
  service that nothing imported (`web_search_mixin.py` has its own); `PlatformToolService`, which
  nothing constructed and which could not be imported, because the Firecrawl clients took
  `WEB_SEARCH_BASE_URL` from a module that does not define it (found while closing GAP-18,
  2026-12-12); and `utilities/count_tokens.py`, which only one of them used and which could have
  downloaded tokenizer files. `_process_platform_tool_calls` of the platform tool mixin, which expected that service on
  the engine, is still there and nothing calls it.
- Several guards are layered (query filter plus post-check, service check plus unique
  constraint, owner check before and after root resolution). Good practice; the kill list
  removes both layers where removing one is invisible.
- Found by the agent harness investigation (2026-12-15) and left to the maintainer, each with its
  item in [../014-agent-harness/research.md](../014-agent-harness/research.md): `Assistant.max_turns`
  is stored and read by the research workers only, so the engine's default of 200 is the one turn
  budget of every other Run (M1); the model route `deepseek-ai/deepseek-flash` calls
  `stream_flash` outside the loop with tools disabled, so Agent Mode does not apply to it (M2);
  the `Run` read model of `projectdavid_common` had no `current_turn`, so ordinary chat counted its
  turns from zero at every call as well (M4, since 2026-12-27 counted over all calls, INV-RUN-20); `delegate_engineer_task` routes to a handler that
  does not exist (the Network Engineer feature was backed out in February 2026; a call is answered
  in fixed words since GAP-42, 2026-12-16); and the purge
  daemon skips a Run that has ledger events, so an Agent Mode Run, which now has them, is kept for
  the 365 days of its structured events instead of being purged at its expiry (M3).
- Found by the execution authority investigation (2026-12-16), each with its item in
  [../015-execution-authority/research.md](../015-execution-authority/research.md). The first
  version of that work listed them for the maintainer; the pull request then fixed them. **Fixed**:
  the five orchestration tool names are reserved for a tenant's functions (M4, GAP-41); a
  read-only audit lists the Runs written before 2026-12-16 whose metadata a client wrote into (M5,
  INV-AUT-20; running it needs the production database); the unguarded
  `attach_vector_store_to_assistant`, the second `PLATFORM_TOOLS` list and the handler-less
  `delegate_engineer_task` are removed or answered (M6, GAP-42, GAP-43); the web reader's cache is
  keyed by tenant (M7, GAP-40); the Assistant schemas accept `webhook_url` and `webhook_secret` and
  nothing sends to them, which a proof now keeps true (M8, INV-AUT-19); `current_turn` is no longer
  among the fields that a Run's owner may patch (M9, GAP-39). **Built in the safest form that keeps
  existing behaviour, and accepted by the maintainer on 2026-12-17**: an API key could not be made to do less than
  its owner, so a read-only kind of key exists (M1, INV-AUT-11); `POST /v1/tools/sandbox/authorize`
  signs a 60-second execution token for any key holder without naming an Assistant or a Run, and
  nothing in this repository calls it, so it is kept and bounded by proof (M2, INV-AUT-12; the
  maintainer had the route removed on 2026-12-29, 015 T051); a
  sharee's Run uses the MCP tools that the owner attached, with the owner's credential, which the
  sharee never sees, so a share carries the use and never the credential (M3, INV-AUT-17). **Corrected
  on the maintainer's decision**: the root `AGENTS.md` forbade edits under `packages/` and `apps/`
  while `apps/core/AGENTS.md` pointed to documents and a project board in a private repository;
  the instruction files now say how the repository works (M10, D25). **New**: a credential
  that was ever real in the removed database URLs stays in the history and in the published
  releases of the common package, and has to be rotated by whoever owns the database (M11).
  `apps/core/SECURITY.md` said that there is no unauthenticated surface and that keys can be
  scoped; it now lists the eight routes that do not authenticate and says what a key can be made
  to do.
- The Run path's Ollama worker passed an Assistant's `top_p` to the Ollama client, whose method
  took no such parameter, so every Run on a model that Ollama serves failed with the fixed stream
  error before Ollama was called when its Assistant set `top_p`. The Assistant schemas default it
  to 1.0, so that is nearly every Assistant; the `TypeError` reached only the server log. No
  invariant says how an Assistant's sampling settings reach a model, so it is not a gap. Found
  while closing GAP-51 and fixed on 2026-12-19 (005: T048): the client sends `top_p` among
  Ollama's options, and nothing when the Assistant sets none. Core's unit tests
  (`apps/core/tests/unit/test_ollama_run_sampling.py`) run the worker's own stream through the real
  client with only Ollama's answer scripted; against a real Ollama 0.20.2, the worker's Runs with
  `top_p` 1.0 and 0.3 failed before the fix and completed after it. The vLLM worker's client takes
  `top_p` and drops it without a word, so a model that vLLM serves samples with its server's own
  value; that is left as it is.

## What was verified and what was not

- **Verified offline** (2027-01-02): 6791 invariant test cases against the real production code (353
  invariants, 19 contexts), registry checks for catalogue, markers, kill list, closed gaps and rendered
  contracts, and the 4828 required mutants: the whole list on GitHub on 2027-01-01, and the 146 that are new or
  have changed since. 285 of the cases and 61 of the mutants need a MySQL server on the same machine; CI runs
  the cases. On 4 cores the other cases took 14 minutes in three parts beside each other, with other checks beside
  them. Two cases do not pass in the container that this was measured in, with or without the change, and pass
  in CI: that git leaves no lock behind when it is stopped (`test_coding_together.py`), and that a command
  without an address goes to the default one, where a platform answers already (`test_coding_cli.py`). On
  2027-01-01, 6644 cases took 22 minutes, and 4690 of the 4693 mutants of that day were killed at once, the
  other three after two tests had become stronger (M-COD61-16, M-COD61-17, M-SDK07-10). Earlier
  measurements: on 2026-12-31, 5697 cases, of which the 249 on MySQL took 21 minutes in three parts and the
  others 15 in four, and 585 of the 4176 mutants (336 invariants, 19 contexts); on 2026-12-28, 3734 cases and
  3645 mutants (298 invariants, 18 contexts); before that about 13 minutes and 2 minutes for the tests and the mutants
  on MySQL, and about 2 to 13 minutes on 4 cores for the other tests
  (688 seconds as an unprivileged user for the 2335 after the writers of one Run on a MySQL server
  on 2026-12-22, while 242 mutants ran beside it for most of it, 663 seconds for the 2273 after the second reading of the merged coding agent the
  same day, 698 seconds for the 2210 after the eight minor points of an
  independent review on 2026-12-21, while the kill list ran beside it, 572 seconds for the 2167
  after what a deployment offers and bounds for coding the same day, 519 seconds for the 2110 after the outbound gateway on 2026-12-20,
  while the kill list ran beside it, 557 seconds for the 2033 after the cache of anonymous
  downloads the same day, while the kill list ran beside it,
  540 seconds for the 1877 after network credentials the same day, while the
  kill list ran beside them,
  472 seconds for the 1713 after explorer sub-runs the same day,
  472 seconds for the 1678 after coding Runs that keep running
  when their stream closes the same day, 553 seconds for
  the 1665 after the safe repeats of the coding agent's outside calls the same day, while the
  kill list ran beside them, 471 seconds for the 1660 after steering of coding Runs the
  same day, while the kill list ran beside them, 495 seconds for the 1646 after approve mode
  the same day, 497 seconds for the 1629 after coding calls on every worker the same day, while
  the kill list ran beside them, 487 seconds for the 1628 after the Anthropic
  Messages API the same day, 437 seconds for the 1581 after the Responses API on 2026-12-19,
  350 seconds for the 1547 after the operator's git host the same day, 354 seconds for the 1528 after pull requests from a session's branch the same day, 351 seconds for the 1522 after the operator's private origins the same day, 402 seconds for the 1508 after the egress sockets that Core opens the same day, 398 seconds for the 1503 after the phase 2a follow-ups the same day, 434
  seconds for the 1487 after phase 3's condensation the same day, 364
  seconds for the 1452 after phase 2c's git the same day, 231
  seconds for the 1338 after the fix of 016 E47 the same day, 240
  seconds for the 1337 after phase 2b's network the same day, 313
  seconds for the 1246 after the route's fixes for OpenHands the same day,
  while a model server shared the machine, 205 seconds for the 1236 after the workspaces' volume the
  same day, 208
  seconds for the 1235 after phase 2a of the coding agent the same day, 252
  seconds for the 1137 after PI-18 on 2026-12-18, 209 seconds for the 1129
  after INV-INF-14 the same day, 216 seconds for the
  1124 after constitution v1.7.0 the same day, 173 seconds
  for the 1123 after the computer shell and tool history work earlier that day, 166 seconds for the
  1092 before it; 166 seconds as root and 177 seconds as
  an unprivileged user for the 1090 of 2026-12-17; 124, 126, 141 and 133 seconds for 971 and then
  972 tests, and 165 to 188 seconds in four runs for the 1031 of the final tree, on 2026-12-16; 92
  seconds for 931 on 2026-12-15) and the kill list 11 to 54 minutes (3232 seconds for the 1719 mutants after the eight minor
  points of an independent review, all killed, as an unprivileged user with three jobs while the suite ran beside it for its
  first twelve minutes and Core's unit tests and repeat runs of the new tests for part of the run, none timing out; 2442
  seconds for the 1670 mutants after what a deployment
  offers and bounds for coding, all killed, as an unprivileged user with three jobs; 2679 seconds for the 1600
  mutants after the outbound gateway, 1599 of them killed in that run, as an unprivileged user with
  three jobs while the suite ran beside it for its first nine minutes and Core's unit tests and the
  platform's for a minute and a half, and the other one, M-COD28-53 of the explorers, killed in
  each of three runs of its own: its test raced with what that mutant leaves running, so beside
  two busy loops it survived 1 of 10 runs on that head and 2 of 10 on the head before the
  gateway, which made the race the explorers' and not the gateway's; the test now checks in
  which task the explorers' cleanup runs (the one that closes the stream, as the engine's close
  does, and not the collector's or the loop's shutdown, where the mutant leaves it), and the
  mutant was killed in 20 of 20 runs beside the same load, the test passing on the real code in
  20 of 20;
  2220 seconds for the 1521
  mutants after the cache of anonymous downloads, all killed, as an unprivileged user with three
  jobs, while the suite ran beside it for its first nine minutes and Core's unit tests and the
  platform's for part of the run, none timing out; 2386 seconds for the 1411
  mutants after network credentials, all killed, as an unprivileged user with three jobs, while the
  suite, Core's unit tests and the SDK's shared the machine for part of the run, one mutant that
  timed out under that load being killed on its own in 6 seconds; 2189
  seconds for the 1314 mutants after explorer sub-runs, all killed, the same way; 1958
  seconds for the 1209 mutants after coding Runs that keep running when their stream closes, all
  killed, the same way while the suite, then Core's unit tests, shared the machine for part of
  the run; 2224 seconds for the 1167
  mutants after the safe repeats of the coding agent's outside calls, all killed, the same way;
  1960 seconds for the 1159 mutants after steering of coding
  Runs, all killed, the same way; 1858 seconds for the 1133 mutants after approve mode, all killed, the same way; 1996
  seconds for the 1101
  mutants after coding calls on every worker, all killed, as an unprivileged user with three
  jobs while the suite and Core's unit tests shared the machine for part of the run; 1860
  seconds for the 1099 mutants after the Anthropic Messages API, all killed, as an unprivileged
  user with three jobs while Core's unit tests shared the machine for part of the run;
  1582 seconds for the 1060 mutants after the Responses API, all killed, as an unprivileged user
  with three jobs; 1472
  seconds for the 1038 mutants after the operator's git host, all killed, as an unprivileged user
  with three jobs;
  1455 seconds for the 993 mutants after pull requests from a session's branch, all killed, as an
  unprivileged user with three jobs; 1455 seconds for the 976 mutants after the operator's private origins, all killed, as an unprivileged user with three jobs
  while Core's unit tests shared the machine for part of the run; 1623 seconds for
  the 952 mutants after the egress sockets that Core opens, all killed, as an unprivileged user
  with three jobs while Core's unit tests shared the machine for part of the run; 1604 seconds for
  the 940 mutants after the phase 2a follow-ups, all killed, as an unprivileged user with three
  jobs; 1680 seconds for the 927
  mutants after phase 3's condensation, all killed, as an unprivileged user with three jobs, its
  pre-flight in parts across the jobs' copies; 1672 seconds for the 904
  mutants after phase 2c's git, all killed, as an unprivileged user with three jobs while other
  checks shared the machine for part of the run; 1206 seconds for the 832
  mutants after the fix of 016 E47, all killed, as an unprivileged user with three jobs; 1221
  seconds for the 828 mutants after phase 2b's network, all killed, as an unprivileged user with three jobs; 932 seconds for the 772
  mutants after phase 2a, as an unprivileged user, which found that the image's new stage had hidden
  M-SBX10-13 from its proof; with the proof reading every stage, it and the two other mutants of that
  proof, M-SBX10-14 new, were killed in a run of their own, so 773 of 773 were killed; the three of
  the workspaces' volume, M-COD04-07 to 09, were killed in a run of their own too (4 seconds), so
  776 of 776 were killed; the 124 mutants of the runs and accounting contexts after the route's
  fixes for OpenHands, the six new ones among them, were killed in 365 seconds with three jobs, so
  782 of 782 are killed; 1040 seconds for
  the 719 mutants after PI-18, all killed, as an unprivileged user while other test
  suites shared the machine; 79 seconds for the 125 mutants
  of the sandbox context, the only one that constitution v1.7.0 touched; 812 seconds for the 706 mutants
  after the computer shell and tool history work of 2026-12-18 and 653 seconds for the 676 mutants
  earlier that day, as an unprivileged user, all killed; 696 seconds for the 672 mutants on 2026-12-17,
  as root, where M-SBX07-02 survives and is killed as an unprivileged user; as an unprivileged user,
  878 seconds for the 647 mutants of the final tree on 2026-12-16, 685 seconds for the 579 before
  the extension while other commands ran, 8 minutes 11 seconds for the 539 of 2026-12-15 and 7
  minutes 22 seconds for the 436 of 2026-12-14; both vary with the load of the machine), so the
  whole suite takes about 18 to 36 minutes; the kill list runs every night, the tests on every change.
- **Verified by hand on a MySQL 8.0 server (2026-12-22)**: all the writers of one Run at once, on new
  tables and on full ones, cancels of busy Runs through the application's own routes (GAP-73 to
  GAP-75), and the 630 pairs of different writers of one Run at every point (research D11). The meetings
  of two that the suite repeats are in `test_mysql_meetings.py` (GAP-78).
- **Not verified**: three or more transactions that wait for each other in a circle, Redis,
  Samba, Qdrant filters at the server, real HTTP and browser traffic (except the one-off
  Chromium and browserless checks of GAP-04's fix above), GPU training workers,
  Core's Rust extensions (the invariant suite does not run them), and the private portal and
  governance repositories (out of scope by rule; the execution authority work read them on
  2026-12-16 only for the calls into Core that it could break and for the workflow it had to
  follow, and copied nothing). Core's own unit tests were run as a baseline,
  where 11 failed for want of the compiled Rust extension that the environment lacked, not
  because of this work; with the extension built as CI builds it, all of them pass (1697 passed,
  9 skipped on 2026-12-13). On 2026-12-15, in an environment built from the pinned requirements
  with the extension built as CI builds it, the whole `apps/core/tests` directory gave 2179 passed
  and 103 skipped on the base (78a3ad7) and the same with the agent harness change, after four test
  files that copy the engine's loop with a stand-in for `self` were given the attribute that the
  loop now reads (014 tasks, T011). On 2026-12-16 the same directory gave 2179 passed and 103
  skipped on the base (6943406) and on the execution authority change, after one unit test that
  allowed a caller-written endpoint to stand in for a registered route was updated (015 tasks,
  T012). After `dev` moved to 66792b8 (the agent orchestration stability change) and was merged
  into the execution authority branch, the directory gave 2452 passed and 103 skipped on `dev` and
  on the merged branch alike. With the findings that the investigation had left closed in the same
  branch and `dev` at ef5b9ac merged in, it gave 2454 passed and 103 skipped (the two extra tests
  are new cases of the field-patch unit test).
- **Not verified (sandbox, 2026-12-14)**: what the production sandbox container runs
  (`DISABLE_FIREJAIL`, `SANDBOX_RUNTIME`, the Firejail version) and whether its host can run
  rootless gVisor as the image is composed, gVisor on the `kvm` platform,
  Kata Containers and Firecracker (the measuring machine has no `/dev/kvm`), aarch64, the
  cgroup-based limit option of the gVisor runtime in CI, the computer shell's network filter, and
  every cost figure that combines a published price with an assumption (the cost model labels each
  figure as measured, published or estimated). The governance documents that `apps/core/AGENTS.md`
  refers to are in a private repository and were not read.
- **Not verified (agent harness, 2026-12-15)**: that the lease and the fence are linearisable on
  MySQL (the suite proves the refusal of an old generation and the order of the writes on SQLite,
  and the lock order is read; the suite runs it on MySQL since 2026-12-22), the stall window and the
  heartbeat against production latencies, a Run executed by two real Core processes, the recovery
  program under a scheduler, and exactly-once recovery of a tool that has an external effect
  (recovery is at most once by design). The
  private repositories were not read; the governance documents that `apps/core/AGENTS.md` refers
  to are still unreachable.
- **Not verified (execution authority, 2026-12-16)**: any deployment (no network, no cloud
  account and no live system was examined; the proofs run the real application over the suite's
  database with stand-ins for the file store and the model providers), whether anything in front
  of a given deployment refuses a model name that selects the vLLM or Ollama worker and what its
  network lets Core reach (which set the reach of GAP-33), whether any Run in a database carries a
  reserved metadata key that a client wrote (M5), a real MCP server
  and a real vector database behind the gates, and the private portal's own authorisation (its
  calls into Core were read on 2026-12-16 and none of them breaks under this change; the portal is
  a consumer of the contracts that this change keeps). The governance documents and the project
  board that `apps/core/AGENTS.md` refers to are in a private repository; they were read on
  2026-12-16, after the first version of this work, and nothing from them is copied here (the
  instruction files carry a paraphrase, D25).
- **Not verified (outbound gateway, 2026-12-20)**: any deployment (no live system was examined),
  the two checks of the real-engine probe that need public names to resolve (SearxNG's engines
  reaching their hosts through the plane; they run in CI only), the plane's bounds and timings
  under a deployment's real traffic (measured on the build machine only: 017 research, section
  10), and IPv6 destinations through the plane on a real engine (the build machine has no IPv6).
  The private portal was checked for calls into Core that the change could break.
- **Verified in the platform's own stack (2027-01-01)**: the images of the API, the ingestion worker and the
  sandbox, filled by `image_packages.py` from this checkout on the system packages of the released images and with the
  Rust module built here, beside a stand-in for the runtime of Amazon Bedrock and an operator's billing service. All
  67 steps of that service's own scenario passed, from a sign-up to an account's erasure: chats, built-in tools, file
  search, coding Runs from an uploaded archive to the commit, memory, and what each costs. So did 60 of 60 with the
  billing service's release from before this change, and 62 of 62 with its new one beside the Core from before. The
  reference of the API was opened in Chromium from that image, without a request to another host.
- **Not verified (2027-01-01)**: a sign-in at Google's MCP servers with a real account (T060 of
  [009](../009-tool-integration/tasks.md)); DeepSeek's own API, for which a stand-in was written from its published
  documentation; the lists of repositories and branches with a real GitHub App; the images' Dockerfiles from their
  first line, since the hosts of their system packages were out of reach (CI builds them); and any deployment.
- **Reproduce**: see [quickstart.md](quickstart.md).
