# Specification Quality Checklist: Coding agent

**Purpose**: Validate the completeness and quality of this design before any phase of it is built

**Created**: 2026-12-17

**Feature**: [spec.md](../spec.md)

**Note**: Reviewed by the author against the code on `dev` at `cb63f42`. This is a design: nothing
in it is built, and its rules are proposals ([contracts/proposed-invariants.md](../contracts/proposed-invariants.md)).
The items of phase 2c (pushes from sessions, CHK024 to CHK026, and the revisions of CHK006, CHK010,
CHK018 and CHK019) were reviewed against `dev` at `d06c25e` on 2026-12-19, when phases 1 to 2b were
built; CHK027 (pull requests from a session's branch) was added when T074 was built, CHK028
(the operator's git host) when T072 was built, and CHK029 (the Responses API) when T048 was built,
the same day; CHK030 (the Anthropic Messages API) was added when T076 was built, CHK031 (approve
mode) when T045 was built, CHK032 (steering) when T079 was built, CHK033 (safe repeats) when
T082 was built, CHK034 (Runs that keep running) when T080 was built and CHK035 (explorer
sub-runs) when T081 was built, on 2026-12-20.

**Review Ownership**: A maintainer confirms each item when reviewing the pull request.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete. `[ ]` marks what waits for the maintainer
or for a later phase.

## Content quality

- [x] CHK001 Requirements state outcomes for owners, operators and the maintainer (a key that works with the agents owners already use, a session that cannot outlive its attempt, a long Run that keeps its task), not implementation steps
- [x] CHK002 Every user story has a priority, a phase, a planned independent test and acceptance scenarios
- [x] CHK003 Mandatory sections (scenarios, requirements, success criteria) are complete
- [x] CHK004 Assumptions say what was not verified: a session's start-up, memory and density; the provider's handling of `stop` and of an over-long input; the windows of four managed models; SWE-bench instance images as environments; gVisor's access to a mounted host socket and the package tools' use of the proxy and CA variables

## Requirement completeness

- [x] CHK005 Every functional requirement names the proposed rule that makes it testable, or says why none does (FR-009, FR-021, FR-031, FR-033, FR-036, FR-037, FR-038)
- [x] CHK006 No `[NEEDS CLARIFICATION]` markers remain; the review of 2026-12-17 approved the design, decided M2, M3, M4, M7, M10 and M14 (M15 and M16 before it) and gave M8's data to the maintainer; what is open is M1, M5, M6, M9, M11 to M13 and, added since, M17 to M19, each with a proposed answer, none of which blocks phase 1
- [x] CHK007 Each phase is useful on its own, and its dependencies are stated (plan.md, tasks.md)
- [x] CHK008 Every fact about the code has a command that reproduces it on `dev`; every outside fact names its source and the date it was read (research.md, sections 2 and 3)
- [x] CHK009 Licences are checked: the OpenHands SDK, OpenCode and SWE-bench are MIT, the OpenHands application is MIT apart from its `enterprise/` directory (nothing taken from it), and the Claude Agent SDK is under commercial terms, so only its patterns are borrowed
- [x] CHK010 What is out of scope is named (approve mode, sub-runs, steering, unrestricted network, uploads from a session and pushes other than phase 2c's (to another repository or branch, tags, deletions, forced updates), calls to the git host's API from a session, git hosts other than github.com, credentials added by the egress proxy and a caching mirror, other APIs, provider keys on the route, condensation for ordinary Runs, a TypeScript SDK, a VS Code extension and tools that run on the user's own machine); the exclusion of every push was lifted on 2026-12-19 for phase 2c's (research D49)

## Testability and traceability

- [x] CHK011 Every proposed invariant has a planned proof and example required mutants
- [x] CHK012 The proposed ids are marked as proposals; the catalogue, the tests and the kill list are untouched, and the registry test passes unchanged
- [x] CHK013 The amendment of principles IX and VI and its versions are accepted (research M7: accepted on 2026-12-17, two steps, each a MAJOR version)
- [ ] CHK014 The proposed defaults (session limits, network bounds, retention, condensation thresholds, completions in flight) are confirmed by measurement in phases 1 to 3 (phase 3 built the condensation with the proposed thresholds, which the replayed transcripts prove safe but do not tune; phase 4's evaluation reports the condensations of each task)
- [x] CHK015 Ordinary chat and every existing route are unchanged by design (FR-001, FR-010, FR-030), and each phase's success criteria require the existing suites to pass

## Safety of the text

- [x] CHK016 No credential, personal name, production configuration or exploit-level recipe appears in the documents
- [x] CHK017 Nothing from the private portal repositories or the private governance repository is copied here; the billing service is described only by the contract that Core's public code calls
- [x] CHK018 The design adds no Run status, and no table or column before phase 2c, which adds two with their reason (research D52); generated code has no network of its own, a session's downloads go only through the egress proxy, to allow-listed hosts, with no credential, and its pushes only through the git proxy, to its own branch, with a credential that it never holds
- [x] CHK019 Abuse is answered threat by threat (crypto mining, attacks on other hosts, reaching the platform, theft of data, exfiltration of the owner's code, malicious downloads, cost, the proxy as a target), each with what stops it and what remains (contracts/egress-and-abuse.md, section 6), and so are the threats of pushes (theft of the credential, pushes elsewhere, destroyed work, pushed code in the repository's automation, other owners' repositories, link confusion, a sandbox escape, abuse of the host, the git proxy as a target, a hostile repository; contracts/git-push.md, section 7)
- [x] CHK020 The default host list, the owners' additions and the rollout (M4), and the billing of a session's compute and egress (M14), are decided by the maintainer before phase 2b (accepted on 2026-12-17)

## Clients and self-hosted deployments

- [x] CHK021 A client app (a terminal CLI, a UI, an IDE) can drive the coding agent through the SDK on the hosted platform and on a self-hosted Core alike: workspace methods, typed events for the coding frames, the self-host stack and the route's own sources are specified with their rules (US9 to US11, FR-033 to FR-038, INV-COD-18, INV-INF-13, INV-TRN-03, contracts/clients-and-self-hosting.md)
- [x] CHK022 The route's sources on self-hosted deployments (M15: managed models, plus the deployment's own open models when the operator turns them on; provider keys later) and the step after the CLI for editors (M16: an ACP mode of the CLI, left to this design by the maintainer) were decided on 2026-12-17
- [x] CHK023 A gap found while designing is recorded with its fact and command and the phase that closes it (PG-02, research E34, INV-TRN-03 in phase 1), and the models a coding Run may use are stated, with the one route that cannot run coding tools refused (FR-010, research D36)

## Pushes from sessions (phase 2c, designed on 2026-12-19)

- [x] CHK024 Pushes from a session follow Claude Code's design where it is safe for a shared service (a proxy outside the session holds the credential; deletions and refs that are not branches are refused) and are narrower where it is not (one repository that its owner bound, one branch that the platform names, created or fast-forwarded only, a token per session for one repository's contents), with each difference and its reason recorded (research O24, D49 to D59)
- [x] CHK025 The credential is the narrowest that GitHub issues (one repository, its contents, one hour, per session), reaches neither a session, the sandbox service, a table nor a log, and the maintainer's choices are recorded with their alternatives: the kind of credential (M18) and forced updates of the session's own branch (M19)
- [x] CHK026 What a push can still do is named with what bounds it: code that the repository's own automation runs (R17), the git proxy as a holder of live tokens (R18), pushes attributed to the operator's app (R19), an escape into the sandbox's container reaching live sessions' branches (R20) and link confusion (R21)
- [x] CHK027 A pull request from a session's branch is opened by Core at the owner's request and never by the session, which still reaches no API of the host's; its token is minted for that request alone, after the binding's checks and the account's write access, narrowed to the repository and to pull requests and revoked before the answer; the app's Pull requests permission stays optional (FR-048, INV-COD-25, research D80; added with T074 on 2026-12-19)
- [x] CHK028 A deployment's git host is one that the operator alone names, among GitHub's three kinds (github.com, a GHE.com subdomain, a GitHub Enterprise Server), each reached at its own addresses only; a server on the operator's network is reached only inside the networks that the operator listed for its exact origin and only by the git proxy and Core's API, with the operator's CA trusted for it alone; links and bindings of another host count for nothing; GitLab and Bitbucket stay out until the maintainer decides M20, since neither mints a credential that principle IX allows (FR-049, INV-COD-26, research O35, D81; added with T072 on 2026-12-19)
- [x] CHK029 The Responses API is the route's own completion in a second dialect, not a second path: the same key, sources, limits, slot, admission and settlement, its end only after settlement; it keeps nothing, so every field that names stored state is refused by name and `store` is never applied; the caller's items reach the model in their order with each call's id, name and namespace kept; it runs no tool, so hosted tools are refused, except the web search that Codex declares with every request, which is never offered to the model and is named with every other field accepted and not applied (FR-050, INV-INF-15, research O36, D82; added with T048 on 2026-12-19)
- [x] CHK030 The Anthropic Messages API is the route's own completion in a third dialect, not a second path, behind a switch of its own and never at Core's own messages path: the same key, sources, limits, slot, admission and settlement, its end only after settlement; it keeps nothing and runs no tool, so what only Anthropic's service does is refused by name, a tool reference is refused and a deferred tool never offered; the caller's messages reach the model in their order with each call's id kept, and each call comes back whole with the input the model wrote; every field accepted and not applied is named, Claude Code's effort on a model without one among them (FR-051, INV-INF-16, research O37, D83; added with T076 on 2026-12-20)
- [x] CHK031 Approve mode lets nothing but a view reach the sandbox without its owner's yes: the call waits, bounded, with the Run waiting for its client and the owner shown what the call would do (capped, never stored); only the Run's owner decides, once, while the call waits, and the decision is recorded without the call's content; Core's admission refuses a call without the yes whatever the engine does; a cancelled Run stops waiting at once; a declined or undecided call never runs and the model is told so; and no client's tool runner or Action write can act on a coding call (FR-052, INV-COD-27, research D85, E56; added with T045 on 2026-12-20)
- [x] CHK032 Steering reaches only a working coding Run of the sender's own and only at a turn boundary: another tenant is told what a missing Run tells, an owner under erasure sends nothing and the erasure removes what waits; the queue is bounded (8 messages of at most 8,192 characters) and expires within the hour; the messages become the thread's `user` messages after every tool result of the turn and before the next model call, in the order sent, written with the ledger's record (the turn and how many, never the text) by the attempt that holds the Run and never by a superseded one; the owner's stream names the messages taken in and those that the Run did not take in; and a message taken in is never the task or the Run's request to the condensation (FR-053, PI-20, research D86, E57; added with T079 on 2026-12-20)
- [x] CHK033 Every coding call and client step that reaches outside the sandbox is safe to repeat: a push reaches the host once and is never sent again by the git proxy or by git's HTTP client, a push without a whole answer is recorded as failed with its result unknown and git is told that it may have landed, a pull request asked for again after a race or a lost answer is the open one and never a second, and the CLI and its ACP mode settle an apply that a crash cut short before they apply another diff; what was already safe is listed with its reason (FR-054, INV-COD-21, INV-COD-24, INV-COD-25, research D87, E58; added with T082 on 2026-12-20)
- [x] CHK034 A coding Run that keeps running when its stream closes does so only when its streamed request asks for it, and every other Run is still cancelled when its stream closes; its frames reach only its owner, in order and numbered, from a buffer bounded in bytes (a frame too long to keep is a note of its size) that expires within the hour of its last frame and that the owner's erasure removes, never a table or a log; a lost connection is followed again from the last frame read, and what a client cannot be shown is said, never passed over in silence (frames lost, a reader left behind, a worker lost, a stream that ended or is gone); a request to keep running a Run that a worker executes is refused and told to follow its stream, the process's stop cancels the Runs it keeps, and the CLI and its ACP mode cancel the Run when the user stops it (FR-055, PI-21, INV-HRN-06, INV-COD-18, research D88, E59; added with T080 on 2026-12-20)
- [x] CHK035 Explorers search a coding Run's workspace only where the Run's own snapshot declares them and the deployment allows them: each is a Run of the same owner in plan mode with no network and no git, bounded in number (`CODING_EXPLORERS`, at most 8) and in time (`CODING_EXPLORER_SECONDS`), and admitted, billed and recorded like any Run of its owner; Core admits its calls only on that Run's workspace, read-only in a session of its own, while the Run is in progress and the call is open; the Run is told each explorer's report, cut to its share of the call's output, or how the explorer ended, and the record holds counts, outcomes, durations and Run ids, never a task or a report; the call is the engine's alone, never a client's tool runner's nor the owner's to write; and the explorers stop when the call ends or the Run's stream closes, even one that is being created, their threads and Assistant deleted once their Runs have ended (FR-056, INV-COD-28, INV-AUT-03, research D89, E60; added with T081 on 2026-12-20)
