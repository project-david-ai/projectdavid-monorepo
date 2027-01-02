<!--
Sync Impact Report (8.8.0)
- Version change: 8.7.0 -> 8.8.0 (MINOR: principles V and XII and the workflow section gain requirements; nothing is
  weakened or removed). It takes effect when the pull request that carries it merges.
- Why: on 2027-01-01 a few people of one application who worked at the same moment were refused, because the proxy
  of a shipped stack counted all of them as one caller (GAP-276). No principle said whose an allowance is. On
  2027-01-02 the maintainer decided that a process may remember a key that it checked, which research D12 of 001 had
  left open. The same day the maintainer asked for three stories of the board: nobody could tell how full the platform is
  before something failed, a container's log and memory ended only with its host (GAP-277), and a release that changed
  the database, or another service than Core's, needed a person for every step.
- Principles modified: V (what a process remembers of a key says nothing of it, and never lets a key in that its row
  no longer allows), XII (an allowance of requests belongs to the key that makes them, and whoever is refused learns
  when to ask again; an operator can see how much of the bounds is in use, in numbers that name nobody; no container
  fills its host or takes the memory of the others).
- Section modified: Development workflow and repository boundaries (a release goes to its host by itself, proves itself
  there as a customer would and comes back by itself; an upgrade takes what a release shipped as a whole, or not at all).
- Invariants: INV-ARC-18 to INV-ARC-21 and INV-COD-62 are new; INV-IAM-12 and INV-SBX-09 are restated.
- Sections unchanged: the other principles; Domain model and invariant catalogue; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads
  this file).
- Dependent documents: the spec, plan, data model, research, quickstart, tasks and gap report of 001, the spec, plan,
  data model and tasks of 002, the spec, data model, plan, a contract and tasks of 016, the spec and tasks of 013, a line
  in 012, and the guides for operators (`RELEASING.md`, `apps/core/SECURITY.md`,
  `packages/platform/SECURITY.md`, `packages/platform/docs/UPDATING.md`).
-->

<!--
Sync Impact Report (8.7.0)
- Version change: 8.6.0 -> 8.7.0 (MINOR: principles V, VI and VII and the workflow section gain a requirement each;
  nothing is weakened or removed). It takes effect when the pull request that carries it merges.
- Why: on 2026-12-31 the maintainer asked for the open work that could be finished in one change. Five parts of it had
  no rule that judged them: what a host learns of a download (GAP-266), which of this repository's packages an
  image contains (GAP-267), how an owner's account at a service such as Google's is opened to agents, and whether what
  the documents say of inference, and the reference of the API says of its calls, is so.
- Principles modified: V (an owner lets agents into their account at a service by signing in there, and what the service
  gives ends here and there), VI (a host of a coding session's list learns which download the session asks for, and
  nothing beside it), VII (the documents for callers and operators of inference, and the reference of the API, tell
  what the code does).
- Section modified: Development workflow and repository boundaries (an image contains this repository's packages at the
  versions of the release that it belongs to, and gets its version only once it was started).
- Invariants: INV-COD-60, INV-COD-61, INV-ARC-16, INV-ARC-17, INV-RUN-25, INV-RUN-26, INV-SDK-07, INV-KNW-23,
  INV-INF-32 and INV-TOL-21 to INV-TOL-23 are new; INV-COD-11, INV-COD-16, INV-COD-23, INV-TOL-16, INV-RUN-21, INV-RUN-22, INV-COD-39,
  PI-13, INV-RUN-17, INV-INF-22, INV-AGT-02 and INV-IAM-03 are restated. That a call in the form of its model's own family
  is one (GAP-268) follows from principle XI as it stands, what a Run on DeepSeek's own API owes its caller (GAP-269) from
  principles II, V and X, what an owner is shown of other accounts' repositories from I and V, that a client changes
  only the Assistants that it made (GAP-272) from III, that an administrator can end a Portal's key from V, that a
  managed reply at its limit is no internal error (GAP-274) from V, that a cancelled reply ends as one (GAP-275) from X,
  and that one search does not fail for another (GAP-273) from XII.
- Sections unchanged: the other principles; Domain model and invariant catalogue; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads
  this file).
- Dependent documents: the spec, plan, data model, research, contracts and tasks of 016, the spec, plan, data model and
  tasks of 005, of 008 and of 012, the spec, plan, data model and tasks of 002, the spec, data model and tasks of 004,
  the spec, data model and a contract of 007, a line each in 014, the spec, plan, data model, tasks and gap report of 001, and `ARCHITECTURE.md`, `RELEASING.md` and
  `MIGRATION.md`.
-->

<!--
Sync Impact Report (8.6.0)
- Version change: 8.5.0 -> 8.6.0 (MINOR: principles II, IV, V and VII and the workflow section gain a requirement each;
  nothing is weakened or removed). It takes effect when the pull request that carries it merges.
- Why: on 2026-12-30 the maintainer asked for rules on how long information is kept, on what a deletion reaches and on
  how the access of one account is stopped. No principle judged any of it, and reading the code for it found five gaps
  (GAP-260 to GAP-264). On 2026-12-31 the maintainer asked what an installation of the SDK brings with it: a part of
  the server (GAP-265).
- Principles modified: II (a deletion reaches every record of what was deleted, and holds when a backup is restored),
  IV (evidence goes by itself and as a whole once its period is over, never while a person holds it, and what proves it
  lasts as long), V (all access of one account can be stopped and given back without a loss), VII (a client installs no
  part of the server).
- Section modified: Development workflow and repository boundaries (a release limits how long the logs of its host last,
  and a shipped stack how long it keeps a trace).
- Invariants: INV-RUN-24, INV-LED-09, INV-IAM-18, INV-ARC-14, INV-ARC-15 and INV-SDK-06 are new; INV-RUN-19, INV-LED-05
  and INV-LED-06 are restated.
- Sections unchanged: the other principles; Domain model and invariant catalogue; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads
  this file).
- Dependent documents: the specs, plans, data models, contracts and tasks of 002, 005, 006 and 012, a line each in 003, 008
  and 015, the spec, plan, data model, quickstart, tasks and gap report of 001, and two guides for operators in
  `apps/core/docs` (`restoring-a-backup.md`, `execution-ledger-anchors.md`).
-->

<!--
Sync Impact Report (8.5.0)
- Version change: 8.4.0 -> 8.5.0 (MINOR: principles III and V and the workflow section gain a requirement each;
  nothing is weakened or removed). It takes effect when the pull request that carries it merges.
- Why: on 2026-12-30 the maintainer asked for the small repairs that holding the specs against the code had left.
  Two of them were faults that no principle judged: Core took a second answer to one call of a client's own
  function, and the SDK sent one by itself (GAP-257); and the SDK wrote its log, conversations included, into the
  program that used it (GAP-258). And a release was called done without a look at the headers that the running API
  sends (001 T213). Principle X judged a third already: a Run on Kimi paid in full for its history at every call
  (GAP-175), which a measurement confirmed.
- Principles modified: III (a call of a client's own function keeps the answer that it got first, and whoever gives
  another one is told so), V (the SDK leaves its log to the program that uses it, and its ordinary lines quote
  nobody).
- Section modified: Development workflow and repository boundaries (a release stands only where the API that it
  started sends its security headers).
- Invariants: INV-RUN-23, INV-SDK-04 and INV-SDK-05 are new; INV-ARC-12 and INV-RUN-08 are restated.
- Sections unchanged: the other principles; Domain model and invariant catalogue; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads
  this file).
- Dependent documents: the specs, plans, data models, contracts and tasks of 005 and 012, the spec, plan, contract
  on prompt caching, checklist and tasks of 007, the data model of 003, the research of 016, a line each in 009 and
  017, and the spec, plan, data model, quickstart, tasks and gap report of 001.
-->

<!--
Sync Impact Report (8.4.0)
- Version change: 8.3.0 -> 8.4.0 (MINOR: principles V and VII gain a requirement each; nothing is weakened or
  removed). It takes effect when the pull request that carries it merges.
- Why: on 2026-12-30 the maintainer asked that agents can use GitHub's and AWS's MCP servers. AWS's tools act in
  an AWS account (spec 009, User Story 7): the platform had held no right in an account of an owner's at a cloud,
  and no principle said how it may. Trying GitHub's server showed that it refused every call, because Core left
  out what the newest version of the protocol asks (GAP-256).
- Principles modified: V (an owner lets the platform into their own account of a cloud with a role that is given
  for that owner alone, only reads, lasts minutes and can be taken back; no key of the account is kept), VII (Core
  keeps to the version of the protocol that it has agreed on with an outside server).
- Invariants: INV-TOL-18, INV-TOL-19 and INV-TOL-20 are new; INV-TOL-16 and INV-WLD-02 are restated.
- Sections unchanged: the other principles; Domain model and invariant catalogue; Development workflow and
  repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads
  this file).
- Dependent documents: the spec, plan, data model, contract, checklist and tasks of 009, the spec, plan,
  contract and tasks of 019, a line each in 016 and 017, and the counts of 001.
-->

<!--
Sync Impact Report (8.3.0)
- Version change: 8.2.0 -> 8.3.0 (MINOR: principles I, II, V and XI and the workflow section gain
  requirements; nothing is weakened or removed). It takes effect when the pull request that carries it
  merges.
- Why: on 2026-12-30 the maintainer asked for every SpecKit artifact to follow the code. Memory across
  sessions, workload identities, the record of access that is taken away, the replacement of the keys that
  protect what is stored and the upgrade of the web framework had reached `dev` without a principle that
  judges them, and many rules that were catalogued since 2026-12-26 were named by no principle.
- Principles modified: I (what an agent remembers is kept apart for each person that a tenant's app names),
  II (an erasure waits until every place outside the database has confirmed), V (access that is taken away
  is told again until it is confirmed; the keys that protect what is stored can be replaced; what a Run says
  is in no log line; a container gets the rights of its own work alone), XI (what others wrote reaches a
  model as data).
- Section modified: Development workflow and repository boundaries (an image names the migration that it
  expects; an upgrade of the web framework keeps what Core does for its callers; a release is held to the
  host's own checks where a deployment uses workload identities; what the platform package generates works
  without a change).
- Invariants: INV-COD-59, INV-INF-31, INV-ARC-11, INV-ARC-12 and INV-ARC-13 are new; INV-COD-23, INV-COD-29,
  INV-SBX-07, INV-SBX-20, INV-RUN-11, INV-ARC-09, INV-ARC-10 and INV-AUT-03 are restated. Every catalogued rule is
  named under a principle that it proves, or in the workflow section, and `test_registry.py` checks it: principle
  XII had named none, and 72 rules were named nowhere.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads
  this file).
- Dependent documents: the specs, plans, data models, contracts, quickstarts, checklists and tasks of 001 to
  020 follow in the same pull request, and the plan and the gap report of 001 name the version.
-->

<!--
Sync Impact Report (8.2.0)
- Version change: 8.1.0 -> 8.2.0 (MINOR: principles IV and IX gain requirements; nothing is weakened or
  removed). It takes effect when the pull request that carries it merges.
- Why: on 2026-12-29 the maintainer asked for sandbox time to be billed where an operator switches it on
  (spec 016, tasks T242 to T250). Time that runs on the operator's machine is work that holds money, so
  the rules that the platform already keeps for a metered call apply to a coding session.
- Principles modified: IV (a coding session whose time is billed is metered work: held before it starts,
  one recorded outcome, never billed beyond its hold, finished from the record by a later pass), IX (a
  billed session is disposed of when the time that its hold covers ends).
- Invariants: INV-COD-56, INV-COD-57 and INV-COD-58 are new.
- Sections unchanged: the other principles; Domain model and invariant catalogue; Development workflow
  and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads
  this file).
- Dependent documents: the spec, plan, data model, tasks, contracts and quickstart of 016 follow, and the
  plan and the gap report of 001 name the version.
-->

<!--
Sync Impact Report (8.1.0)
- Version change: 8.0.0 -> 8.1.0 (MINOR: principle XII is added; principles I to V and X, the severity
  scale and the deployment rule gain requirements; nothing is weakened or removed). It takes effect when
  the pull request that carries it merges.
- Why: on 2026-12-26 the maintainer asked for every specification to be rebuilt from the code on `dev`,
  much of which was written without them, and for every gap to be closed without further questions. The
  pass found behaviour that no principle judged: resources without an owner that users could manage, an
  erasure that another account could hold open, work and storage that a request could size without bound,
  money held by work that had ended, data stores published without a credential.
- Principles modified: I (a resource without a known owner; an administrator and tenant content), II (an
  erasure always completes and keeps nothing only the account wrote), III (a field is applied or
  refused), IV (metered work ends its hold), V (signed links, tenant content on the platform's origin,
  image logins), X (one request executes a Run at a time, outside Agent Mode too).
- Principle added: XII, what a caller sizes has a bound that the platform sets.
- Sections modified: Domain model and invariant catalogue (the severity scale); Development workflow and
  repository boundaries (services without authentication and data stores).
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads
  this file).
- Dependent documents: the specs of 001 to 017 and the catalogue follow in the same pull request.
-->

<!--
Sync Impact Report (8.0.0)
- Version change: 7.1.0 -> 8.0.0 (MAJOR: principle X is weakened, accepted by the maintainer on 2026-12-25 and
  2026-12-26).
  It takes effect when the pull request that carries it merges: the platform runs no test before a coding Run
  ends (spec 016, tasks T228 to T235).
- Principle modified: X no longer holds a coding Run to its tests, and the platform no longer runs them. Before
  a Run that may have changed its workspace ends, the platform looks at what was changed, which runs nothing of
  the project, and may have the change read once. The model is told to test its change, to run the tests near it
  and to say what it ran. The one exception to "never run again", the platform's own run of a project's tests,
  goes with that run. Why: a test sees only what it asks for, and in the runs that were measured the platform's
  run turned no wrong change into a right one and took much of a Run's time.
- Invariants: INV-COD-27, INV-COD-41, INV-COD-42, INV-COD-43, INV-COD-46 and INV-COD-55 are restated.
- Sections unchanged: principles I to IX and XI; Domain model and invariant catalogue; Development workflow
  and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads this
  file).
- Dependent documents: the spec, plan, research, data model, quickstart, tasks and the contracts of 016 follow,
  and the plan and the gap report of 001 name the version.
-->

<!--
Sync Impact Report (7.1.0)
- Version change: 7.0.0 -> 7.1.0 (MINOR: principle X gains requirements; nothing is weakened or removed).
  It takes effect when the pull request that carries it merges: a coding Run over long work (spec 016, tasks
  T222 to T227), which the maintainer asked for on 2026-12-25, after a study of the loops and tools of Claude
  Code and OpenHands.
- Principle modified: X gains three sentences on coding Runs. A Run that goes in circles, its calls only
  repeating what earlier ones gave, is told and then stopped as failed, and no Run is stopped for how long it
  takes or what it costs (tasks T219 to T221, asked for the same day). Before the platform runs a Run's tests
  it may have the change read once by a call of the model that has seen nothing of the Run: the call is
  admitted and recorded like every other, has no tools, proves nothing and takes none of the check's tries.
  And each call stays bounded also on a model whose window holds far more than a Run has use for: the context
  is condensed to a working size well under it. Why: a test sees only what it asks for, and a case that the
  task names, a scratch file or an edit that the task does not need pass every check; and with a window of a
  million tokens a long Run sent up to 700,000 of them with every call before it condensed. The invariants
  line gains INV-COD-12, INV-COD-13, INV-COD-54 and INV-COD-55.
- Invariants: INV-COD-55 (the change is read once before its tests) is new; INV-COD-12, INV-COD-13 and
  INV-COD-41 are restated. 35 new test functions and 92 new required mutants.
- Sections unchanged: principles I to IX and XI; Domain model and invariant catalogue; Development workflow
  and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads this
  file).
- Dependent documents: the spec, plan, research, data model, quickstart, tasks and the contracts coding-tools,
  context-condensation and work-check of 016 follow, and the plan and the gap report of 001 name the version.
-->

<!--
Sync Impact Report (7.0.0)
- Version change: 6.3.1 -> 7.0.0 (MAJOR: principle X gains one exception to "never run again", accepted on
  2026-12-24).
- The platform's own run of a project's tests before a coding Run ends may be repeated, after a lost worker or an
  answer that the platform did not get (spec 016, research D136; INV-COD-41, INV-COD-42). Every other call whose
  outcome a lost worker left unknown is still never run again.
- Sections changed: Core principle X.
- Templates: plan, spec and tasks templates need no change.
- Dependent documents: the work-check contract and the data model of 016, the plan and gap report of 001.
-->

<!--
Sync Impact Report (6.3.1)
- Version change: 6.3.0 -> 6.3.1 (PATCH: a clarification of where the catalogue is kept; no principle,
  invariant or process changes).
- The catalogue's gaps move from tests/invariants/invariants.yaml to tests/invariants/gaps.yaml beside it,
  because with them the first file passed the 500 KB that the repository's pre-commit check allows. The two
  are read as one book, and the rendered contracts are made from both.
- Sections changed: Domain model and invariant catalogue names both files. All principles are unchanged.
- Templates: plan, spec and tasks templates need no change.
- Dependent documents: the suite's README, and the plan, research, quickstart, data model and gap report of
  001 name the second file. The rendered register of closed gaps moves from contracts/invariants.md of 001
  to contracts/closed-gaps.md beside it, for the same size.
-->

<!--
Sync Impact Report (6.3.0)
- Version change: 6.2.0 -> 6.3.0 (MINOR: principle X gains a requirement; nothing is weakened or removed).
  It takes effect when the pull request that carries it merges: the check of a coding Run's work (spec
  016, tasks T118 to T120), which the maintainer made a requirement of the coding agent that is not up for
  negotiation, and of no other Agent Mode Run for now.
- Principle modified: X gains a sentence after the one on coding sessions: a coding Run that may have
  changed its workspace is never completed on its model's word; the platform itself runs the project's own
  tests on the work, held against the state that the task began with, and work that they do not bear out
  ends as failed and says so. Why: the first reply without a tool call ended a Run as completed whatever it
  said, and whether a test had been run, with which command and with which result was nowhere looked at
  (GAP-97). The invariants line gains INV-COD-41 to INV-COD-43.
- Invariants: INV-COD-41, INV-COD-42, INV-COD-43 and INV-COD-44 (calls of one reply that only read run at the
  same time) are new; INV-COD-38 is restated. 97 new test functions and 235 new required mutants (M-COD41-01
  to M-COD41-42, M-COD42-01 to M-COD42-41, M-COD43-01 to M-COD43-18, M-COD44-01 to M-COD44-126, M-COD38-31 to
  M-COD38-38). GAP-97 and GAP-98 are registered and closed.
- Sections unchanged: principles I to IX and XI; Domain model and invariant catalogue; Development workflow
  and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check reads
  this file).
- Dependent documents: the new contract specs/016-coding-agent/contracts/work-check.md says when a Run is
  checked, which command counts, what runs, what follows and what the check cannot see. The spec, plan,
  research, data model, quickstart, tasks, checklist and the other contracts of 016 follow, and the plan and
  the gap report of 001 name the version.
-->

<!--
Sync Impact Report (6.2.0)
- Version change: 6.1.0 -> 6.2.0 (MINOR: principles I and X gain requirements; nothing is weakened or
  removed). It takes effect when the pull request that carries it merges: prompt caching (spec 016,
  tasks T114), which the maintainer asked for.
- Principle modified: I gains a sentence before its rationale: a provider that all owners reach through
  one account of the operator's may keep a prompt cache for that account, and no owner may be served
  from it, or learn from a count, a price or a time, what another owner's request left there. Why: the
  hosts of some managed models keep prompts per account, serve a request that begins like an earlier
  one and say so in its usage; the requests of all owners reached them with nothing that told one owner
  from another (GAP-88). The invariants line gains INV-INF-18.
- Principle modified: X gains three sentences before its rationale, which hold for every Run and not for
  an agent's alone: what a Run sends its model is its thread's own conversation and is built to grow at
  its end; a change that puts something new at the beginning of a context from call to call, or takes
  back what a call was sent, says why and what it costs; and what a provider's prompt cache served and
  stored is recorded and shown. Why: a model remembers nothing between two calls, so a Run of a hundred
  calls sends its first result ninety-nine times. A host that keeps prompts serves only what begins as
  before, and the time of each call, to the second, stood at the head of every context (GAP-87). No
  answer is wrong because of such a change, so only a rule and its tests notice it. The invariants line
  gains INV-RUN-08, INV-CNV-10, INV-INF-18, INV-COD-37 and INV-COD-38.
- Invariants: INV-RUN-08 (runs), INV-CNV-10 (conversation: the copy of a thread in Redis from which a
  Run's first call is made is the thread's own, whole or its end) and INV-INF-18 (accounting) are new;
  INV-COD-35, INV-COD-37 and INV-COD-38 are restated. 18 new test functions and 52 new required mutants
  (M-RUN08-01 to M-RUN08-20, M-CNV10-01 to M-CNV10-06, M-INF18-01 to M-INF18-20, M-COD38-17 to
  M-COD38-22). GAP-87 to GAP-90 are registered and closed (90 gaps, GAP-53 still open).
- Sections unchanged: principles II to IX and XI; Domain model and invariant catalogue; Development
  workflow and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check
  reads this file).
- Dependent documents: the new contract specs/007-inference-accounting/contracts/prompt-caching.md says
  why it matters, what a host reuses, which managed models save money by it and which do not, what the
  platform does, what still begins anew and what is not built. The plans of 001, 005, 007 and 016 and
  the gap report of 001 name the version; the specs, plans, tasks and data models of 003, 005, 007 and
  016 and the contracts of 016 (coding tools, condensation and the three compatible routes) follow.
-->

<!--
Sync Impact Report (6.1.0)
- Version change: 6.0.0 -> 6.1.0 (MINOR: principle VI gains requirements; nothing is weakened or
  removed). It takes effect when the pull request that carries it merges: the outbound gateway
  (spec 017), as its plan proposed, in the words it proposed, adjusted to what was built.
- Principle modified: VI gains a paragraph after its first: the accesses that a tenant or a model
  directs leave the platform only through its agent egress plane, by a Unix socket that only
  Core's API reaches; the plane forwards a connection only to the address that Core pinned, after
  checking it again under this policy for the connection's purpose and origin, adds nothing to it
  and reads nothing inside it, holds no credential, refuses private, shared, link-local, multicast
  and reserved destinations with routing rules of its own (the operator's allow-list for an exact
  origin is the only exception) and works within bounds per owner, per Run and in all; without
  the plane such an access fails as an unreachable destination does, and only a setting whose
  name and value say so, which no shipped configuration contains, connects directly, with a log
  line at start and for each connection; the web reader's browser and the metasearch service share
  a network only with Core's API, the browser has no network beyond it, and the metasearch service
  reaches the internet only through the plane, to the search hosts that the operator listed; the
  platform's outbound planes share one core of rules and import nothing of one another. Its
  invariants line gains INV-GWY-01 to INV-GWY-06 and INV-ARC-04. Why: Core's tenant- and
  model-directed connections had one wall, Core's own in-process policy (GAP-59), and the browser
  and SearxNG shared the platform's network with its stores (GAP-60, GAP-61). A requirement is
  added and none is weakened, so the change is MINOR (spec 017, research D14).
- Invariants: the context `gateway` is new (spec 017; aggregates EgressPlane, EgressTunnel and
  NetworkPlacement): INV-GWY-01 to INV-GWY-06. INV-ARC-04 is new. PI-06, INV-TOL-04, INV-TOL-05 and
  INV-AUT-18 are restated. 32 proofs and 79 required mutants (M-GWY01-01 to M-GWY06-09, M-TOL-23,
  M-TOL-24, M-AUT18-03 to M-AUT18-05, M-ARC04-01 to M-ARC04-04). GAP-59 to GAP-64 are registered
  and closed (64 gaps, GAP-53 still open). The plane's rules are also proven on a real kernel, in
  a network namespace (apps/core/tests/sandbox_isolation/test_agent_egress_rules.py), and the
  deployment on a real engine (apps/core/tests/sandbox_isolation/agent_egress_network.py, in the
  image job of the sandbox-isolation workflow).
- Sections unchanged: principles I to V and VII to XI; Domain model and invariant catalogue;
  Development workflow and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check
  reads this file).
- Dependent documents: the plans of 001 and 017 and the gap report of 001 name the version; spec
  009 names the plane as a caller of the outbound policy, spec 011 the self-host stack's new
  services and settings, spec 013 the coding proxies' shared code, spec 015 INV-AUT-18's
  restatement and spec 016 the coding proxies' code locations.
-->

<!--
Sync Impact Report (6.0.0)
- Version change: 5.0.0 -> 6.0.0 (MAJOR: principle IX relaxed in one more point, a credential that
  the egress proxy adds to a download; principle V's release of a credential extended; nothing
  removed). It takes effect when the pull request that carries it merges: tasks T047 of the coding
  agent (spec 016), in the pull request of phases 2c and 3. This is step 5 of the amendment in the
  plan of 016, in the words it gives.
- Principle modified: IX's sentence on the egress proxy: "with no credential" becomes "with no
  credential of the session's own", to which the proxy MAY add, after every check and for the exact
  host of the request's tunnel only, the one credential that the session's owner stored for that
  host and the Run's snapshot named, which the session never holds. Why: a coding session that
  cannot download from its owner's private package registry, or from any host that wants a token,
  cannot build most of its owner's own projects, and a secret placed in the session would belong to
  everything that runs there (spec 016, research D90). A proxy that holds and adds a secret is a
  weaker guarantee than one that adds none: a host can reflect the credential, and a compromised
  proxy would expose the credentials of the sessions that are live in it, so the change is MAJOR,
  as steps 1 to 4 were (spec 016, research M7, M21, R22).
- Principle modified: V's sentence on credentials: "released only to the owner's active, matching
  key" gains, for a network credential that the owner stored for a host, "or to the egress proxy of
  the owner's session (principle IX)". Such a credential is encrypted at rest, write-only and shown
  to its owner by host, kind and times only. The invariants lines of V and IX gain INV-COD-29 and
  INV-COD-30.
- Invariants: INV-COD-29 (a new aggregate, NetworkCredential: an owner's credential for an exact
  host is stored encrypted, never returned by a route, a client, a log line or a refusal, read only
  by Core for the hosts that the Run's snapshot names and handed only to the egress proxy, answered
  to another owner like a missing one, bounded by the operator's number, dropped from live sessions
  at once when it is replaced, deleted or erased, and deleted with the account) and INV-COD-30 (the
  egress proxy adds only Core's credential: one header, for the tunnel's own host, after every
  check, never to a refused request, a redirect's next host or another name, with the session's own
  header of that name removed, its credential headers still refused and nothing uploadable with it;
  the log says that one was carried and never what it was) are catalogued, with 130 proofs in 41
  test functions and 91 required mutants (M-COD29-01 to M-COD29-62 and M-COD30-01 to M-COD30-29).
  INV-COD-01 is restated (the declaration's `credentials` among its refusals, and in the snapshot
  only when it names a host), INV-COD-14 (Core's open request carries the credentials, and a kept
  socket takes those of the call) and INV-COD-16 (no credential from the guest; the proxy's own
  only under INV-COD-30), with 6 more required mutants (M-COD01-15 to M-COD01-19 and M-COD14-30).
  No gap is registered or closed (58 gaps, GAP-53 still open).
- Sections unchanged: principles I to IV, VI to VIII, X and XI; Domain model and invariant
  catalogue; Development workflow and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check
  reads this file).
- Dependent documents: the plans of 001, 013 and 016 and the gap report of 001 name the version;
  spec 016 carries the credentials (tasks T047, contracts/network-credentials.md), spec 009 the
  egress proxy as a caller of the outbound policy that also adds a credential, spec 011 the one
  setting of the self-host stack, spec 012 the client, and spec 013 the container, which does not
  change.
-->

<!--
Sync Impact Report (5.0.0)
- Version change: 4.0.0 -> 5.0.0 (MAJOR: principle IX relaxed in one more point, the egress
  proxy's private origins; principle VI's sentence on coding sessions extended; nothing removed).
  It takes effect when the pull request that carries it merges: tasks T058 of the coding agent
  (spec 016), in the pull request of phases 2c and 3. This is step 4 of the amendment in the plan
  of 016, in the words it gives.
- Principle modified: IX's sentence on the sandbox's container: the sockets of the egress proxy
  forward only HTTPS downloads from public addresses, or from an origin that the operator listed
  with its own private networks, at addresses inside those networks only, within bounds. Why: a
  deployment's own package registry or git mirror often sits on a private network (spec 016,
  research D79), and a coding session in such a deployment could download nothing it needs. A
  proxy that reaches private addresses at all is a weaker guarantee than one that reaches public
  ones only, so the change is MAJOR, as steps 1 to 3 were (spec 016, research M7).
- Principle modified: VI's sentence on coding sessions gains: a private address is opened to them
  only by the operator's allow-list for an exact origin, never by an owner's addition. Its first
  sentence already allowed such a list, so VI is not weakened. Its invariants line does not change
  (INV-COD-15 carries it).
- Invariants: INV-COD-15 is restated (for a host that Core marked as one of the operator's private
  origins and that the proxy's own setting lists too, every address lies inside the networks that
  the operator listed for that exact origin, inside the private and shared ranges; the operator's
  CA, when given, vouches for those hosts only; the proxy's rules let through exactly those
  networks), with 8 more proofs and 21 more required mutants (M-COD15-18 to M-COD15-38). INV-COD-14
  is restated (Core's open request carries its marks, and an attempt keeps its socket only for the
  same list and marks), with 1 more proof and 3 more required mutants (M-COD14-27 to M-COD14-29).
  The proxy's rules with the operator's networks are also proven on a real kernel, in a network
  namespace, by apps/core/tests/sandbox_isolation/test_egress_rules.py. No gap is registered or
  closed (55 gaps, GAP-53 still open).
- Sections unchanged: principles I to V, VII, VIII, X and XI; Domain model and invariant catalogue;
  Development workflow and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check
  reads this file).
- Dependent documents: the plans of 001, 013 and 016 and the gap report of 001 name the version;
  spec 016 carries the private origins (tasks T058, contracts/egress-and-abuse.md), spec 009 the
  egress proxy as a caller of the outbound policy's operator allow-list, spec 011 the two settings
  of the self-host stack, and spec 013 the exceptions of the proxy's rules.
-->

<!--
Sync Impact Report (4.0.0)
- Version change: 3.0.0 -> 4.0.0 (MAJOR: principle IX relaxed in one more point, git pushes from a
  coding session; principle VI's last sentence extended; nothing removed). It takes effect when
  the pull request that carries it merges: phase 2c of the coding agent (spec 016). This is step 3
  of the amendment that the plan of 016 proposed, in the words it proposed.
- Principle modified: IX gains one sentence: a coding session whose Run's snapshot asks for it,
  and whose workspace its owner bound to a repository, MAY also fetch from and push to that one
  repository through the platform's git proxy only, by a socket that the platform opened for that
  session; the proxy, never the session, holds the credential, which the platform mints for that
  session, narrowed to that repository and to its contents, for at most an hour; the proxy
  forwards only fetches, and pushes that create or fast-forward the one branch that the platform
  named for the workspace, never a deletion, a tag or another ref; when the proxy stops, the
  session cannot push. The sentence on the sandbox's container names its second way out, the
  sockets of the git proxy, which forward only each session's git traffic with its own
  repository, within bounds. The invariants line gains INV-COD-19, INV-COD-21 and INV-COD-24.
  Why: a coding agent whose work cannot leave the session as a branch of the owner's repository
  hands every change back as an archive or a diff (spec 016, research D49, which supersedes D18).
  A session whose code can cause writes to a repository outside the platform, with a credential
  that the platform holds for it, is a weaker guarantee than one that can only download, so the
  change is MAJOR, as steps 1 and 2 were (spec 016, research M7).
- Principle modified: VI's last sentence gains: the requests that the platform's git proxy makes
  for a coding session go only to the operator's git host, over HTTPS, and each passes this policy
  too. Its invariants line gains INV-COD-20.
- Principles I and V: their invariants lines gain INV-COD-22 (a link and a binding belong to one
  owner and answer another owner like missing ones) and INV-COD-23 (the credential is minted for
  one session, narrowed, never stored or logged, revoked at close; the app's key stays in the API).
  Their words do not change.
- Invariants: INV-COD-19 to INV-COD-24 (context `coding`; aggregates WorkspaceSession and the new
  GitAccountLink) are catalogued and enforced, with 50 proofs in tests/invariants/test_coding_git.py
  (67 cases) and 66 required mutants (M-COD19-01 to M-COD24-09). INV-COD-01 is restated (a
  declaration with git that the deployment does not allow its owner, or outside build mode, is
  refused), INV-COD-02 (its only ways out are the egress proxy and the git proxy), INV-COD-04 (a
  workspace's binding is deleted with the workspace, in each of its ways), INV-COD-14 (a session's
  only other socket is its git socket) and INV-COD-16 (a push leaves a session only through the git
  proxy), with 6 more required mutants (M-COD01-08, M-COD01-09, M-COD04-10 to M-COD04-13). The git
  proxy's compose rules join the shared search of every compose file that starts the sandbox
  (development workflow, since 1.7.0). No gap is registered or closed (52 closed, none open).
- Erasure (principle II, since 1.8.0): an owner entering erasure has their git sockets closed at
  once, which revokes their tokens, and the erasure's later step deletes their link and bindings;
  a push belongs to a session's socket, which no request of the proxy outlives.
- Sections unchanged: principles II to IV, VII, VIII, X and XI; Domain model and invariant
  catalogue; Development workflow and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check
  reads this file).
- Dependent documents: the plans of 001, 013 and 016 and the gap report of 001 name the version;
  spec 016 carries the git rules (tasks T061 to T071), spec 002 the erasure of links and bindings,
  spec 003 the binding that goes with its thread, spec 006 the push event and its keys, spec 009
  the git proxy as a caller of the outbound policy, spec 011 the git proxy's service, network and
  volumes in the self-host stack, spec 012 the SDK's link and repository methods and the pushes of
  `coding_result`, and spec 013 the session's git socket and the clone in a sandbox of its own.
-->

<!--
Sync Impact Report (3.0.0)
- Version change: 2.0.0 -> 3.0.0 (MAJOR: principle IX relaxed in one point, a coding session's
  network; principle VI's last sentence restated; nothing removed). It takes effect when the pull
  request that carries it merges: phase 2b of the coding agent (spec 016), which shares its pull
  request with phase 2a (2.0.0). This is step 2 of the amendment that the plan of 016 proposed, in
  the words it proposed, with one addition for the sandbox's container.
- Principle modified: IX. "no network" becomes "no network of its own", and a new sentence says
  that a coding session whose Run's snapshot turns network on MAY reach the outside through the
  platform's egress proxy only, by a socket made for that session: HTTPS downloads from
  allow-listed host names, each request passing principle VI, with no credential and within
  bounds; when the proxy stops, the session has no network at all. The sentence on the sandbox's
  container names the one way out that it now has, the sockets of the egress proxy, which forward
  only HTTPS downloads from public addresses, within bounds: a sandbox escape into that container
  gets no more than that, but it could choose the hosts, since the sandbox service opens each
  session's socket (spec 016, egress-and-abuse.md section 6; binding a list to its Run with a grant
  that Core signs is task T059). The computer shell keeps no network. The invariants line gains INV-COD-14, INV-COD-16 and INV-COD-17.
  Why: a coding agent that cannot install a dependency or fetch a repository cannot finish most
  tasks (spec 016, research D17). Network for code that a model wrote is a weaker guarantee than
  none, so the change is MAJOR, as accepted on 2026-12-17 (spec 016, research M7).
- Principle modified: VI's last sentence now says that code that a model wrote has no network of
  its own (principle IX), and that the requests a coding session makes through the platform's
  egress proxy are outbound fetches of the platform: each passes this policy and the session's
  allow-list, and an owner can never add a private address. Its invariants line gains INV-COD-15.
  The proxy uses VI's own function on every address and pins the checked one; the operator's list
  of private origins, which VI allows for MCP servers, is not offered to the proxy yet, so it
  refuses every private address (spec 016, T058).
- Invariants: INV-COD-14 to INV-COD-17 (context `coding`, aggregate WorkspaceSession) are
  catalogued and enforced, with 30 proofs in tests/invariants/test_coding_egress.py (66 cases) and
  INV-COD-17 on the session events proof of test_coding_agent.py, and 50 required mutants
  (M-COD14-01 to M-COD17-11). INV-COD-01 is restated (a declaration with network that the
  deployment does not allow its owner, or with hosts that are not exact names, too many or denied,
  is refused) and INV-COD-02 too (no network of its own; the only way out is that of INV-COD-14).
  The list of shipped compose files and the search that finds every other one are shared by the
  checks of INV-SBX-09, INV-SBX-11, INV-COD-04 and INV-COD-14, so a compose file that starts the
  sandbox is checked for its proxy as well (development workflow, since 1.7.0). No gap is
  registered or closed (50 closed, none open).
- Erasure (principle II, since 1.8.0): a proxied request belongs to a session's socket, and a
  session closes with its attempt and with its owner's erasure; closing it ends its tunnels at
  once, so no request of the proxy outlives erasure's wait.
- Sections unchanged: principles I to V, VII, VIII, X and XI; Domain model and invariant
  catalogue; Development workflow and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check
  reads this file).
- Dependent documents: the plans of 001, 013 and 016 and the gap report of 001 name the version;
  spec 016 carries the network's rules (tasks T031 to T038), spec 009 the proxy as a caller of the
  outbound policy, spec 011 the proxy's service, network and volumes in the self-host stack, and
  spec 013 the session's socket and the sandbox container's one way out.
-->

<!--
Sync Impact Report (2.0.0)
- Version change: 1.8.0 -> 2.0.0 (MAJOR: principle IX weakened in one point, the life of a
  sandbox; principle X extended by one sentence; nothing removed). It takes effect when the pull
  request that carries it merges: phase 2a of the coding agent (spec 016). This is step 1 of the
  amendment that the plan of 016 proposed; step 2 (a coding session's network through the egress
  proxy) comes with phase 2b and is not part of this version.
- Principle modified: IX's first sentence names the coding session among the runtimes it governs
  and says what its one execution is: one attempt of one Agent Mode Run. Its sandbox is created at
  the attempt's first coding call, admits a call only while that attempt is the Run's current one,
  and is disposed of when the attempt ends, is superseded or is cancelled, or when it has been idle
  or alive longer than its limits, whichever comes first; its workspace outlives it, holds only its
  owner's files and is never mounted into a sandbox of another owner. Every other clause of IX
  holds for a session unchanged: no credential of the platform, no network, no other tenant's
  files, nothing of the host, bounded, refused rather than bypassed, and only the runtime that
  separates tenants and hides the host. The invariants line gains INV-COD-02, INV-COD-05 and PI-16.
  Why: a coding agent works in a shell whose state (the working directory, a process it started,
  a package it installed) carries from one call to the next, and one sandbox per call would lose it
  (spec 016, research D15). A sandbox that lives longer is a weaker guarantee than one that lives
  for one execution, so the change is MAJOR, as accepted on 2026-12-17 (spec 016, research M7).
- Principle modified: X gains one sentence: a coding session lives inside one attempt and is
  closed with it. Its invariants line gains PI-16, which proves that sentence.
- Invariants: the context `coding` is new (spec 016; aggregates CodingWorkspace,
  WorkspaceSession, ContextCondensation) with INV-COD-01 to INV-COD-11, INV-COD-18 and PI-16
  (process, spanning `coding`, `harness` and `sandbox`), all enforced, with 39 proofs
  (tests/invariants/test_coding_agent.py, 55 cases) and 55 required mutants (M-COD01-01 to
  M-COD18-04, M-PI16-01 to M-PI16-05). They keep the ids that the design allocated in one block
  (spec 016, contracts/proposed-invariants.md); INV-COD-12 to INV-COD-17 stay allocated to phases 3
  and 2b. INV-COD-04 also binds the compose files that the platform ships, as IX's "its workspace
  outlives it" requires: they keep the workspaces on a volume that only the sandbox mounts (spec
  016, T054). INV-AUT-01 and INV-AUT-02 are restated: the coding tool's two functions are authorised by
  no declaration of an Assistant, only by the snapshot of an Agent Mode Run that declares the tool,
  and they belong to the one set of routed names (one more required mutant, M-AUT02-04). INV-SBX-10's
  proof now reads every stage of the sandbox image, which gains the root that coding sessions see
  (one more required mutant, M-SBX10-14). No gap is registered or closed (50 closed, none open).
- Sections unchanged: principles I to VIII and XI; Domain model and invariant catalogue;
  Development workflow and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check
  reads this file).
- Dependent documents: the plans of 001, 013, 014 and 016 and the gap report of 001 name the
  version; spec 016 carries the session's rules (tasks T017 to T030), spec 013 the session beside
  the one-off execution, spec 014 the hook that closes a session with its attempt, spec 015 the
  routed names, and 001 the summary.
-->

<!--
Sync Impact Report (1.8.0)
- Version change: 1.7.0 -> 1.8.0 (MINOR: principle II materially extended; nothing removed or
  weakened). It takes effect when the pull request that carries it merges, which is the pull
  request that carries 1.6.0 and 1.7.0.
- Principle modified: II says, besides what it said, that deletion waits until the work admitted
  before the quarantine has ended and recorded its evidence (requests in progress, detached
  workers, and model calls that run on after their caller has gone, in whichever process they
  run); that recording the end of such work is not new work and stays possible while erasure is
  pending; and that only proof that the work cannot continue, never its age, may close it in its
  place.
  Why: the same pull request lets a managed model call run to its end after its caller leaves, so
  that its final usage is recorded and its hold settles (spec 016, D38). Erasure counted only the
  requests in progress and the Runs, and the end of an attempt took the same fence as new work,
  so a call that outlived its request could lose its usage record to the deletion of the account,
  and its own end was refused while the erasure was pending. On 2026-12-18 the review of the pull
  request asked for administrative erasure to be verified in that window, with the accounting
  evidence preserved, and against the erasure controls that had reached dev since the work began.
- Invariants: PI-18 is new (process, context `identity`, spanning `identity` and `accounting`),
  enforced, with three proofs and seven required mutants (M-PI18-01 to M-PI18-07). INV-IAM-04 is
  restated: the quarantine refuses new work, and the end of work admitted before it is still
  recorded. GAP-50 (medium, erasure could delete the usage record of a call that had not ended)
  is registered and closed with the amendment. The catalogue has no open gap (50 closed).
- Sections unchanged: principles I and III to XI; Domain model and invariant catalogue;
  Development workflow and repository boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check
  reads this file).
- Dependent documents: the plans of 001, 002, 007 and 016 and the gap report of 001 name the
  version; the specs of 002 and 007 carry the rule (002 FR-012, 007 FR-008 and FR-009), with tasks
  001 T092, 002 T015, 007 T010 and 016 T052, and decision D39 of 016.
-->

<!--
Sync Impact Report (1.7.0)
- Version change: 1.6.0 -> 1.7.0 (MINOR: one rule added to the section "Development workflow and
  repository boundaries"; no principle changed, nothing removed or weakened). It takes effect when
  the pull request that carries it merges, which is the pull request that carries 1.6.0.
- Section modified: Development workflow and repository boundaries gets a third bullet. A control
  that lives in deployment configuration (the networks a container joins, the configuration it is
  handed, its capabilities, devices and published ports) is delivered like code: the pull request
  that adds or tightens one changes every compose file and every generator of one that the
  repository ships, and the invariant suite holds a check that finds those files by itself. A
  release does not reach a deployment that runs a compose file of its own, so the feature's
  migration plan gives such a deployment the exact change, read-only checks, the rollback and the
  credentials to rotate, and the control is in place there only once those checks pass. Facts
  about a particular deployment are not recorded in the repository.
  Why: 1.6.0 moved two controls of principle IX into the compose files (the network the sandbox
  container joins and the configuration it is handed). A release carries the repository's compose
  files, but a deployment that keeps a compose file of its own keeps its old arrangement after the
  upgrade, and the gaps that the control closes stay open there until its operator makes the same
  change. The suite checked a fixed list of compose files, so a compose file added later would not
  have been checked either. On 2026-12-18 the maintainer asked why the rollout steps of the
  migration plan are not part of the compose files, and for the Spec Kit artifacts, the
  constitution included, to say how such a control reaches every deployment.
- Invariants: INV-SBX-11 gets a proof that finds every compose file of the repository by itself (a
  file that defines the sandbox service must be one that the suite checks; any other compose file
  leaves the sandbox service, its image and its network alone), with three required mutants
  (M-SBX11-10 to M-SBX11-12). No invariant is added and no gap is registered; the catalogue has no
  open gap (49 closed).
- Sections unchanged: Core Principles (I to XI); Domain model and invariant catalogue; Governance.
- Templates: plan, spec and tasks templates need no change (the plan template's Constitution Check
  reads this file).
- Dependent documents: the plans of 001, 013 and 016 and the gap report of 001 name the version;
  section 9.2 of the 013 migration plan carries what the rule asks of a migration plan for the
  sandbox's controls, with tasks T029, T031 and T032 of 013.
-->

<!--
Sync Impact Report (1.6.0)
- Version change: 1.5.0 -> 1.6.0 (MINOR: principle IX extended with two rules; nothing removed or
  weakened). It takes effect when the pull request that carries it merges.
- Principle modified: IX says, besides what 1.5.0 said, that the commands that a model sends to a
  shell (the computer tool) are code of the kind it governs and run in the same sandbox, with no
  elevated mode; and that the container which holds the sandbox service holds only the
  configuration that the service reads and shares a network only with the service that calls it,
  with no way to the platform's other services, the host or the internet. Its first sentence is
  unchanged (the coding agent's design quotes it and proposes its own amendment for its phase 2).
  Why: the computer shell still ran outside the runtime seam with the service's environment, and
  the sandbox container shared the stack's one network and its whole configuration file. The
  principle already covered "any runtime of the same kind", but nothing made the shell or the
  container provable, so neither was checked. On 2026-12-18 the maintainer asked for both to be
  fixed and the Spec Kit artifacts updated in one pull request.
- Invariants ratified by IX: INV-SBX-01 to INV-SBX-11 and PI-14 (context `sandbox`, renamed
  "Execution sandbox (Code Interpreter and computer shell isolation)"). INV-SBX-10 (the computer
  shell) and INV-SBX-11 (the container's settings and network) are new and enforced; INV-SBX-09
  was tightened (no added capability and no device) and stays enforced.
- Gaps registered with the amendment: GAP-48 (critical, the computer shell ran outside the
  sandbox) and GAP-49 (high, the sandbox container shared the stack's network and configuration),
  both closed with it, with regression tests and required mutants. The same pull request also
  registers and closes GAP-46 and GAP-47 (medium, context `runs`, PI-17), which need no amendment.
  The catalogue has no open gap (49 closed).
- Sections unchanged: Domain model and invariant catalogue; Development workflow and repository
  boundaries; Governance.
- Templates: plan, spec and tasks templates need no change (the Constitution Check already lists
  IX).
-->

<!--
Sync Impact Report (1.5.0)
- Version change: 1.4.0 -> 1.5.0 (MINOR: principle XI extended with three rules, cross-references
  added to principles I, II, III and V; nothing removed or weakened). It takes effect when the pull
  request that carries it merges, which is the pull request that carries 1.4.0.
- Principle modified: XI says, besides what 1.4.0 said, that what a credential may do is part of
  the credential that the platform issued and never a field that a client sends (a key made to
  read carries a prefix that the server issued, covered by the key's hash, and is refused for
  every method that changes anything wherever a key is resolved: the key dependency, a handler
  that authenticates for itself and an application that ships alone); that every write which names
  an Assistant follows the one rule that decides which Assistant a caller may use, and that a
  share of an Assistant carries its use and never the credential behind its tools; that the
  counter a turn budget is counted against is reserved like the engine's metadata; and that no
  source file carries a credential, with a build that fails on one.
  Why: the maintainer asked why the findings that the investigation had left for later were not
  fixed in the same pull request. Fixing them showed that three of them are not edges of the first
  six but rules of their own that bind every route, every writer and every file: a kind of key
  that no client can claim, a rule that two writers must share, and a public tree that must not
  hold a password. They are part of the principle and not a feature note.
- Principles modified: I gets INV-AUT-15 (a message names only an Assistant its writer may use),
  INV-AUT-16 (the web reader's cache is a tenant's) and INV-AUT-17 (a share carries the use, never
  the credential); II gets INV-AUT-21 (the training application applies the erasure fence); III
  gets INV-AUT-14 (the turn counter is the engine's); V gets INV-AUT-18 (no credential in source).
- Invariants ratified by XI: INV-AUT-01 to INV-AUT-22 (context `authority`), all enforced; none
  carries an open gap.
- Gaps registered with the amendment: GAP-37 (high, a credential in a public source tree), GAP-44
  (medium, the training application skipped the erasure fence), GAP-38 to GAP-43 (low), all closed
  with it, each with regression tests and required mutants. The catalogue has no open gap (44
  closed).
- Section modified: Development workflow and repository boundaries. Its first two bullets still
  said that `packages/` and `apps/` mirror the legacy repositories until the cutover, that a gap is
  remediated in a legacy repository and that `main` is frozen. The cutover is done, so they now say
  how the repository works: it is the source of truth, `main` follows `dev` through the promotion
  pull request, and an agent never starts a release or changes a switch. The maintainer decided to
  correct them in the pull request that carries this amendment (the 1.4.0 report had left them
  for the maintainer). It states the practice of the repository and changes no principle, so it is
  a clarification of the amendment that this pull request already carries and the version stays
  1.5.0. The root `AGENTS.md` and the instruction files of Core, common, the SDK and the platform
  package were corrected with it.
- Sections unchanged: Domain model and invariant catalogue; Governance.
- Templates: .specify/templates/plan-template.md reads these principles and needs no edit.
- Deferred: the confirmations that belong to the maintainer (the read-only kind of key, the
  standalone sandbox token route, what a share carries), the rotation of any credential that was
  ever real, the audit of old Runs and the releases of other packages are listed in
  specs/015-execution-authority/research.md (section 8) and in tasks T035 to T044 of its tasks.md.
-->

<!--
Sync Impact Report (1.4.0)
- Version change: 1.3.0 -> 1.4.0 (MINOR: one principle added, cross-references added to principles
  I, III, V and VI; nothing removed or weakened). It takes effect when the pull request that
  carries it merges.
- Principle added: XI Authority is decided by the platform, never by the model or by a field a
  client can write.
  Why: the rules existed in pieces. III says that server-owned fields and reserved metadata are
  never writable by clients, VI says that a destination a tenant or a model can influence passes
  the outbound policy, and the dispatcher's own description said that a model cannot get a
  platform tool its Assistant did not declare. Nothing said, as a rule that every execution mode
  must keep, that a tool call is authorised by the Assistant's declaration and by nothing else,
  that the identity an execution acts under is the owner of the Run, or that the decision is made
  by one body of code that depends on nothing that executes. The feature request "Agent Execution
  Security & Authorisation" asked for independent authorisation controls across the sensitive
  execution boundaries, cross-cutting to the agent harness, and for the existing controls to be
  told from the genuine gaps first (specs/015-execution-authority/research.md). Six edges where a
  control that exists at the neighbour was missing (GAP-31 to GAP-36) have one shape, and the
  rules that close them bind the dispatcher, the Run service, every worker and every execution
  mode that is added, so they are a principle and not a feature note.
- Principles modified: I gets INV-AUT-04 and INV-AUT-06 in its list (the identity of an execution
  is the Run's owner; an Assistant answers with the caller's own stores) and the route walk of
  INV-IAM-08; III gets INV-AUT-03 (the engine's keys in a Run's metadata are reserved, which is
  the reserved metadata it already named); V gets INV-AUT-07 (no signer has a default secret);
  VI gets INV-AUT-05 (the destination of a model call is the platform's).
- Invariants ratified by XI: INV-AUT-01 to INV-AUT-10 (context `authority`), all enforced; none
  carries an open gap.
- Gaps registered with the amendment: GAP-31 (medium), GAP-32 (high), GAP-33 (critical, by the
  scale of this constitution: a server-side request forgery reachable by any tenant), GAP-34,
  GAP-35 and GAP-36 (low), all closed with it, each with regression tests and required mutants.
  The catalogue has no open gap (36 closed).
- Sections unchanged: Domain model and invariant catalogue; Governance; Development workflow and
  repository boundaries (its first bullet still says that `packages/` and `apps/` are not edited
  until the cutover; the cutover is done and the pull request that carries this amendment edits
  `apps/core` as earlier ones did, so the bullet is stale and is left for the maintainer to
  correct).
- Templates: .specify/templates/plan-template.md reads these principles and needs no edit.
- Deferred: none in this file. The decisions that belong to the maintainer (scopes for API keys,
  the sandbox token route, what a share of an Assistant carries, reserved tool names, Runs written
  before the change, the code that nothing reaches, the web reader's cache key, future senders to
  tenant URLs, the turn field, and the repository rules) were listed in
  specs/015-execution-authority/research.md; the pull request then fixed or decided all but the
  repository rules (see the 1.5.0 report above).
-->

<!--
Sync Impact Report (1.3.0)
- Version change: 1.2.0 -> 1.3.0 (MINOR: one principle added, one cross-reference added to
  principle IV; nothing removed or weakened). It takes effect when the pull request that carries
  it merges.
- Principle added: X Agent execution is explicit, bounded and durable.
  Why: none of I to IX governs a Run that executes as an agent. III says how a Run's status
  moves and IV how evidence is written, but nothing said who may execute a Run, what happens to
  the steps of a Run whose process dies, or that a Run which loops for hundreds of turns, calls
  tools that have side effects and may outlive its process must leave a record and a way to stop
  it. The feature request "Project David Agent Harness" (the short-term deliverable "Agent Mode
  MVP", draft of 2026-12-04) asked for a first-class, provider-independent harness that reuses the
  Run and Action lifecycle. The rules that make it safe bind the engine, the Run and Action
  services, the ledger and every future worker alike, so they are a principle and not a feature
  note (specs/014-agent-harness).
- Principle modified: IV gets one sentence (the steps and checkpoints of an Agent Mode Run are
  evidence of the same standard) and its list names INV-HRN-03 and INV-HRN-04.
- Invariants ratified by X: INV-HRN-01 to INV-HRN-10 and PI-15 (context `harness`), all enforced;
  none carries an open gap.
- Gaps registered with the amendment: GAP-27 (high), GAP-28 (high), GAP-29 (medium) and GAP-30
  (medium), all closed with it, each with regression tests and required mutants. The catalogue
  has no open gap (30 closed).
- Sections unchanged: Domain model and invariant catalogue; Governance; Development workflow and
  repository boundaries (its first bullet still says that `packages/` and `apps/` are not edited
  until the cutover; the cutover is done and the pull request that carries this amendment edits
  `apps/core` as earlier convergence pull requests did, so the bullet is stale and is left for
  the maintainer to correct).
- Templates: .specify/templates/plan-template.md reads these principles and needs no edit.
- Deferred: none in this file. The decisions that belong to the maintainer (the Flash route, the
  advisory `Assistant.max_turns`, the `Run` read model that lacks `current_turn`, a scheduler for
  the recovery program, an SDK method for the progress route) are listed in
  specs/014-agent-harness/research.md and in tasks T017 to T024 of its tasks.md.
-->

<!--
Sync Impact Report (1.2.0)
- Version change: 1.1.0 -> 1.2.0 (MINOR: principle IX materially expanded; nothing removed or
  weakened). Governance names MAJOR (removing or weakening), MINOR (adding a principle or a
  section) and PATCH (clarifications) and does not name strengthening; a PATCH would understate a
  change that adds MUSTs, so it is recorded as MINOR, and the maintainer can reclassify it. It
  takes effect when the pull request that carries it merges.
- Principle modified: IX Untrusted code runs only in a disposable, least-privilege sandbox. It now
  says that the sandbox MUST also hide the host, that the default runtime (and the one that the
  generated configuration selects) MUST be one that separates tenants and hides the host, that a
  runtime which does not MAY run generated code only behind an explicit acknowledgement that no
  generated configuration contains, and which says so in the log when it starts and for every
  execution, and that every runtime MUST be bounded by default, not only the hardened one.
  Why: version 1.1.0 left GAP-21 to GAP-24 open by decision, because the story forbade replacing
  production before acceptance. On 2026-12-14 the maintainer decided that open gaps of that
  severity made no sense and asked for the optimal gVisor sandbox as the default, so the
  principle now states the rule that closes them instead of tolerating them.
- Invariants ratified by IX: unchanged ids (INV-SBX-01 to INV-SBX-09, PI-14). INV-SBX-02,
  INV-SBX-04, INV-SBX-05 and INV-SBX-09 were rewritten and are enforced; they carry no gap.
- Gaps: GAP-21 (critical), GAP-22 (high), GAP-23 (high) and GAP-24 (medium) are closed with
  regression tests and required mutants. The catalogue has no open gap (26 closed).
- Sections unchanged: Domain model and invariant catalogue; Governance; Development workflow and
  repository boundaries (its first bullet still says that `packages/` and `apps/` are not edited
  until the cutover; the cutover is done and the pull request that carries this amendment edits
  `apps/core` and `packages/platform` as earlier convergence pull requests did, so the bullet is
  stale and is left for the maintainer to correct).
- Templates: .specify/templates/plan-template.md reads these principles and needs no edit.
- Deferred: none in this file. The follow-ups (the computer shell, the KVM-based runtimes, what
  production runs, the release ordering of the image pin, a real-image check on other hosts) are
  tasks T019 to T024 in specs/013-execution-sandbox/tasks.md.
-->

<!--
Sync Impact Report (1.1.0)
- Version change: 1.0.0 -> 1.1.0 (MINOR: one principle added, one cross-reference added). It
  takes effect when the pull request that carries it merges.
- Principle added: IX Untrusted code runs only in a disposable, least-privilege sandbox.
  Why: none of I to VIII governs the isolation of code that a model writes. VI covers the
  platform's own outbound fetches; I to V cover what the service layer checks, and none of
  those checks applies to code that acts on the operating system directly. The Code Interpreter
  was the one component whose only boundary against another tenant was its sandbox, and the
  catalogue had no rule for it (specs/013-execution-sandbox).
- Principle modified: VI gets one sentence that points to IX for code that a model wrote.
- Invariants ratified by IX: INV-SBX-01 to INV-SBX-09 and PI-14 (context `sandbox`).
- Gaps registered with the amendment: GAP-20 and GAP-25 (closed with it), GAP-21 to GAP-24 (first
  left open by decision, because closing them changes the default behaviour of the platform,
  which the story forbade before acceptance; closed in 1.2.0, see the report above).
- Sections unchanged: Domain model and invariant catalogue; Development workflow and repository
  boundaries (its first bullet still says that `packages/` and `apps/` are not edited until the
  cutover; the cutover is done and the pull request that carries this amendment edits
  `apps/core`, so the bullet is stale and is left for the maintainer to correct); Governance.
- Templates: .specify/templates/plan-template.md reads these principles and needs no edit.
-->

<!--
Sync Impact Report
- Version change: template (unversioned) -> 1.0.0
- Ratification: first constitution of the Project David monorepo, reverse-engineered from the
  code on dev at 25af2f7 (2026-12-10). It takes effect when the pull request that adds it merges.
- Principles added: I Tenant isolation, II Erasure is fenced and durable, III Aggregates own
  their invariants, IV Evidence is append-only and verifiable, V Secrets never leave,
  VI Outbound access is policy-gated, VII One published language, VIII Invariants are executable
- Sections added: Domain model and invariant catalogue; Development workflow and repository
  boundaries; Governance
- Templates: .specify/templates/plan-template.md (Constitution Check reads these principles; no
  edit needed), spec-template.md and tasks-template.md (unchanged; specs/001-platform-baseline
  and the bounded context specs specs/002 to specs/012 show the expected use)
- Deferred: none. The known violations are not deferred items but registered gaps
  (specs/001-platform-baseline/gap-report.md), each encoded as a strict expected failure.
-->

# Project David Constitution

Project David is a multi-tenant agent platform: tenants hold API keys, threads, assistants,
runs, files, vector stores, MCP registrations, provider keys and training jobs, and the platform
executes model-directed work on their behalf. This constitution states the rules that every
component (Core, the ORM, common, services, the SDK and the platform CLI) must uphold. The rules
are not aspirations: each is backed by catalogued invariants in
`tests/invariants/invariants.yaml`, proved by tests and guarded by a mutation kill list.

## Core Principles

### I. Tenant isolation is absolute

Every resource has exactly one owning user, fixed by the server from the authenticated identity
at creation and never taken from a request body. Reading, changing, listing or deleting a
resource requires ownership (or an explicit, owner-granted share where the aggregate defines
one). A tenant MUST NOT be able to enumerate, read or infer the existence of another tenant's
resources: a foreign id answers exactly like a missing one (404). What tenants share beneath the
platform is held to the same rule: where all of them reach a provider through one account of the
operator's, no tenant MUST ever be served, or learn from a count, a price or a time, what another
tenant's request left in the prompt cache that the provider keeps for that account. A resource whose
owner the server does not know is managed by nobody, and no fallback turns a right to use it into a
right to change, share or delete it. An administrator manages accounts, keys and the platform's
settings; reading or changing what an owner stored takes ownership of an administrator too. What an agent
remembers about the people who use a tenant's app is kept apart for each person that the app names, and
nothing is remembered about one that it does not name. Rationale: the
platform stores conversations, files and credentials of many customers in one database; one missing
check is a cross-tenant breach.
Invariants: INV-IAM-02, INV-IAM-07, INV-IAM-08, INV-IAM-14, INV-IAM-15, INV-CNV-01 to 05, INV-CNV-07,
INV-CNV-09, INV-CNV-14, INV-AGT-01, INV-RUN-02, INV-RUN-06, INV-INF-02, INV-INF-05, INV-INF-06,
INV-INF-08, INV-INF-13, INV-INF-18, INV-INF-20, INV-INF-21, INV-KNW-01 to 05, INV-KNW-15, INV-TOL-03,
INV-TRN-01, INV-TRN-03, INV-TRN-04, INV-TRN-09, INV-AUT-04, INV-AUT-06, INV-AUT-15 to 17, INV-COD-04,
INV-COD-18, INV-COD-22, INV-COD-31, INV-COD-32, INV-COD-61, INV-MEM-01, INV-MEM-02, INV-MEM-04, PI-07, PI-20.

### II. Erasure is fenced and durable

Account erasure begins with a quarantine that is durable (a receipt keyed by a pseudonymous,
domain-separated hash), idempotent and complete (every key, protected ones included, is
revoked). From that commit on, every admission path (authentication, run admission, execution
ledger, inference accounting, credential issuance) MUST refuse new work for the account, in the
same transaction and lock order (user, receipt, resource). Quarantine deletes nothing; deletion
is a later, retryable step, and it MUST wait until the work admitted before the quarantine has
ended and recorded its evidence: requests in progress, detached workers, and model calls that run
on after their caller has gone, in whichever process they run. It also waits until every place outside
the database that holds what the account stored, or the access that it was given, has confirmed that it
dropped it; a place that cannot be asked has confirmed nothing. An erasure that began can always
complete once the account's own work has ended: it never waits for another account's work, and
refusing to erase is no end state. Deletion removes what the account owns and wrote, in every
context; what must be kept (the evidence of billed work, what another owner's work needs) holds
nothing that only the erased account wrote, and nobody can manage it. The same holds for less than an
account: a conversation that its owner deletes is gone from every record of what was said in it, those of
its Runs included. A deletion holds when a backup of the database is restored: it was noted outside the
database, without content, and is repeated before anybody is let in. Ending such work is not new work,
so its end MUST stay recordable while erasure is pending; only proof that the work cannot
continue, never its age, may close it in its place. Rationale: erasure must not race with new
work, a failed erasure must leave enough state to finish it, and the evidence of work already
done (the usage that is billed) must not be lost to the deletion.
Invariants: INV-IAM-04, INV-IAM-05, INV-IAM-13, INV-IAM-16, INV-IAM-17, INV-LED-08, INV-KNW-06,
INV-KNW-07, INV-KNW-14, INV-KNW-17, INV-TRN-07, INV-AUT-21, INV-SBX-12, INV-COD-34, INV-COD-59,
INV-WLD-05, INV-RUN-19, INV-RUN-24, INV-ARC-14, PI-01 to 03, PI-18.

### III. Aggregates own their invariants

State changes go through the aggregate's service, which checks the invariant in the same
transaction that writes it. Status and its timestamps move together; terminal states are final
(a finished run cannot be cancelled, a cancelled run cannot be revived, a terminal epoch is never
reused); server-owned fields (ids, owners, clocks, usage, reserved metadata) are never writable by
clients; every accepted change is persisted, and a change that cannot be persisted is rejected
rather than acknowledged; a field that a request accepts is applied or refused, never silently
dropped; a call of a client's own function keeps the answer that it got first, and whoever gives another
one is told so. Rationale: these rules are what clients, workers and reconcilers rely
on when they act concurrently.
Invariants: INV-RUN-01 to 07, INV-RUN-10, INV-RUN-14, INV-RUN-15, INV-RUN-18, INV-RUN-23, INV-CNV-06, INV-CNV-08,
INV-CNV-11, INV-CNV-13, INV-AGT-02 to 07, INV-IAM-06, INV-IAM-09, INV-TRN-02, INV-TRN-06, INV-TRN-10,
INV-TRN-11, INV-LED-01 to 04, INV-LED-07, INV-AUT-03, INV-AUT-14, INV-ARC-13, INV-COD-08, INV-INF-11,
INV-INF-22, INV-KNW-21, INV-TOL-12, INV-SDK-04, INV-SDK-07, PI-08, PI-13, PI-22.

### IV. Evidence is append-only and verifiable

Execution and usage evidence is written once and never rewritten: an epoch's outcome, an actor's
identity snapshot and an attempt's identity are immutable; events form a per-epoch hash chain;
evidence references are opaque; usage counts are never self-contradictory and never invented;
dispatch happens at most once per attempt; recovery needs explicit proof of inactivity;
reconciliation repairs only what is already terminal; retention purge never deletes a run that
anchors evidence, a hold or a delegation. Evidence goes by itself once its period of 365 days is over: as a
whole, by its age alone, and never while a person holds it for a case. What proves that nobody changed it
lasts as long as it does. Work that holds money, an inference call, a metered tool
call or a coding session whose time is billed, is admitted before it runs and ends with one recorded
outcome, and its hold is settled or released whatever ends the work; what a process that died left
open is finished from the record by a later pass, on proof that the work can no longer continue and
never because of its age. What is billed for such work is never more than its hold covered. The steps and the checkpoints of an Agent Mode Run
(principle X) are evidence of the same standard: written by the transaction that makes the step,
naming identities and never content, and recomputable from the rows. Rationale: billing, audits
and incident reviews depend on this record being both complete and honest.
Invariants: INV-LED-05, INV-LED-06, INV-LED-09, INV-INF-01, INV-INF-03, INV-INF-09, INV-INF-14 to 17, INV-INF-23,
INV-INF-26, INV-INF-28, INV-TOL-08, INV-TOL-09, INV-KNW-16, INV-KNW-19, INV-KNW-20, INV-HRN-03,
INV-HRN-04, INV-COD-56 to 58, PI-04, PI-05, PI-12.

### V. Secrets never leave and errors say nothing

API keys are stored only as salted slow hashes. What a process remembers of a key that it checked says nothing of the
key, and never lets one in that its row no longer allows. Provider secrets and credentials are encrypted at
rest, write-only and released only to the owner's active, matching key (or, for a network
credential that the owner stored for a host, to the egress proxy of the owner's session, principle
IX); keyed fingerprints and signers fail closed when their key is missing or malformed (no fallback
secrets). Signed links are minted by the owner, unalterable and short-lived. Errors that reach a
client or a persisted public field are fixed messages: no raw exception text, hosts, credentials
or other tenants' identifiers. A signed link is a bearer secret, and its signature stays out of
logs and traces. Nothing that a tenant or a model wrote is run by a browser on the platform's
origin. An image that the repository builds accepts no login or key that its operator did not
configure. Access that is taken away is recorded in the transaction that takes it away, and whatever
holds it is told again until it confirms that it dropped it. All access of one account can be stopped in
one act of an administrator's, which ends its work, deletes nothing, and can be undone without a loss. The keys that protect what is stored can be
replaced without losing any of it. What a Run says, runs or searches for is in no log line, at any level
that an operator can choose. The SDK leaves its log to the program that uses it: it prints nothing, chooses
neither the level nor the place of its lines, and quotes nobody in a line of ordinary work. Where a deployment gives its services identities of a cloud, a container gets
the rights of its own work alone, for a short time and from the host, and no container reaches the
cloud's metadata service. An owner lets the platform into their own account of a cloud with a role that
the platform is given for that owner alone, that only reads, for minutes at a time and until they take
it back; no key of that account is kept. An owner lets agents into their own account at a service by signing in there
themselves, for the rights that they allow; what the service gives is kept encrypted, is sent to the one server that it
was made for, and ends here and at the service when the owner takes it back, replaces it or leaves. Rationale: a leak through a log line, an error message or a default
secret is still a leak, and so is a secret that outlives the decision to withdraw it.
Invariants: INV-IAM-01, INV-IAM-03, INV-IAM-10, INV-IAM-12, INV-IAM-18, INV-INF-04, INV-INF-06, INV-INF-07,
INV-INF-10, INV-INF-27, INV-INF-29 to 31, INV-KNW-08 to 10, INV-KNW-18, INV-RUN-11, INV-RUN-17,
INV-TOL-06, INV-TOL-14, INV-TOL-18, INV-TOL-19, INV-TOL-21 to 23, INV-ARC-03, INV-ARC-06, INV-ARC-10, INV-ARC-12,
INV-DST-01 to 03, INV-SDK-01, INV-SDK-05, INV-AUT-07, INV-AUT-18, INV-COD-23, INV-COD-29, INV-COD-30, INV-COD-59,
INV-WLD-01 to 04, PI-09, PI-10.

### VI. Outbound access is policy-gated

Every server-side network access whose destination a tenant or a model can influence (MCP
servers, web reads, favicons, downloads) MUST pass the outbound network policy: an unambiguous
origin, HTTPS for public endpoints, every resolved address public (or inside an operator
allow-list for that exact origin), and a connection pinned to the vetted address. Rationale: the
platform runs inside private networks and cloud hosts with metadata services; an unguarded
fetch is a server-side request forgery.
Those accesses leave the platform only through its agent egress plane, by a Unix socket that only
Core's API reaches. The plane forwards a connection only to the address that Core pinned, after
checking it again under this policy for the connection's purpose and origin; it adds nothing to
the connection and reads nothing inside it, holds no credential, refuses private, shared,
link-local, multicast and reserved destinations with routing rules of its own (the operator's
allow-list for an exact origin is the only exception), and works within bounds per owner, per Run
and in all. Without the plane, such an access fails as an unreachable destination does. A
deployment may connect directly only when the operator states, in a setting whose name and value
say so and which no shipped configuration contains, that these accesses leave without the plane;
Core then says so in its log when it starts and for each connection. The services that render or
parse what such an access brings back (the web reader's browser, the metasearch service) share a
network only with Core's API and reach no other service of the platform; the browser has no
network beyond it, and the metasearch service reaches the internet only through the plane, to the
search hosts that the operator listed. The platform's outbound planes share one core of rules and
import nothing of one another.
Code that a model wrote has no network of its own (principle IX). The requests that a coding
session makes through the platform's egress proxy are outbound fetches of the platform: each
passes this policy and the session's allow-list, and an owner can never add a private address:
only the operator's allow-list for an exact origin opens one to them, for every session with
network. A host of that list that hands on what it is asked learns which download the session
wants, in the platform's own words, and nothing beside it, wherever the host was listed.
The requests that the platform's git proxy makes for a coding session go only to the operator's
git host, over HTTPS, and each passes this policy too.
Invariants: INV-TOL-01 to 05, INV-TOL-07, INV-TOL-13, INV-TOL-15, INV-AUT-05, INV-COD-15, INV-COD-20,
INV-COD-26, INV-COD-51, INV-COD-60, INV-GWY-01 to 06, INV-ARC-04, PI-06.

### VII. One published language

Contexts and clients share one vocabulary for the run lifecycle and one set of terminal
statuses; the SDK recognises every status the server publishes. A client installs that language and
nothing that only the server works with: neither its tables nor what its database and its passwords need.
Core imports its own modules under one canonical package name so each module and singleton exists once
per process.
What the published documents tell callers and operators of inference is what the same version of the code does:
their examples run, and their tables are the code's. So does the reference of the API, which a deployment serves for
itself: it has words for all that is offered, and the answers that it shows are the ones that its calls get.
With a server outside of the platform Core does what the version of the protocol asks that both have agreed on.
Rationale: two spellings of a status or a module silently split behaviour, a server that misses what its
protocol asks refuses the call, whose reason the model never learns, whoever installs a package has to keep
it free of known flaws, of use or not, and a document that says what the code does not do costs its reader a failed
call.
Invariants: INV-ARC-01, INV-ARC-02, INV-ARC-17, INV-SDK-02, INV-SDK-03, INV-SDK-06, INV-INF-25, INV-INF-32, INV-RUN-21,
INV-TOL-20, PI-11.

### VIII. Invariants are executable

Every invariant in the catalogue is proved by at least one test in `tests/invariants/`; a known
violation is registered as a gap and encoded as a strict expected failure, so fixing it forces
the catalogue to be updated; every invariant the code enforces has at least one required mutant,
and the whole kill list MUST be killed. Changing a rule means changing the catalogue, its tests
and the kill list in the same pull request. Rationale: a rule that no test can fail is not a
rule.

### IX. Untrusted code runs only in a disposable, least-privilege sandbox

Code that a model wrote or a tenant supplied (the Code Interpreter, a coding session and any
runtime of the same kind) MUST run in a sandbox that is created for that one execution and
disposed of when it ends, whichever way it ends. For a coding session the execution is one attempt
of one Agent Mode Run (principle X): its sandbox is created at the attempt's first coding call,
admits a call only while that attempt is the Run's current one, and is disposed of when the attempt
ends, is superseded or is cancelled, or when it has been idle or alive longer than its limits,
whichever comes first. Where the operator bills the time of sessions, no session is created before
its time is held, and the time that its hold covers is one of its limits. Its workspace outlives it, holds only its owner's files and is never mounted
into a sandbox of another owner. The sandbox MUST give the code no credential of the platform (it receives
an allowlisted environment, never the service's), no view of another tenant's files and no
network of its own, and none of the host's files or processes; MUST bound what it can use (time, memory,
processes, disk, output) by default, whichever runtime is selected; and MUST be refused, not
bypassed, when it cannot start: there is no fallback to a weaker runtime. A coding session whose
Run's snapshot turns it on MAY reach the outside through the platform's egress proxy only, by a
socket made for that session: HTTPS downloads from allow-listed host names, each request passing
principle VI, with no credential of the session's own and within bounds, to which the proxy MAY
add, after every check and for the exact host of the request's tunnel only, the one credential that
the session's owner stored for that host and the Run's snapshot named, which the session never
holds; when the proxy stops, the session has no network at all. A coding session whose Run's
snapshot asks for it, and whose workspace its owner bound to a repository, MAY also fetch from and
push to that one repository through the platform's git proxy only, by a socket that the platform
opened for that session: the proxy, never the session, holds the credential, which the platform
mints for that session, narrowed to that repository and to its contents, for at most an hour; the
proxy forwards only fetches, and pushes
that create or fast-forward the one branch that the platform named for the workspace, never a
deletion, a tag or another ref; when the proxy stops, the session cannot push. A runtime states
what it guarantees and never claims more. The default runtime, and the one that the configuration that
the platform generates selects, MUST be one that separates tenants from each other and hides the
host. A runtime that does not (it shares tenants or shows the host) MAY run generated code only
when the operator states, in a setting whose name and value say so and which no generated
configuration contains, that generated code may reach the host and the other tenants; it then says
so in the log when the service starts and for every execution. Rationale: the code acts on the
operating system directly, so none of the service-layer checks of the other principles applies to
what it does; the sandbox is the only boundary between it and another tenant, and a boundary that
an operator has to ask for is one that most deployments do not get. The commands that a model sends
to a shell (the computer tool) are code of this kind: they MUST run in the same sandbox, with the
same allowlisted environment and no network, and there is no elevated shell. The container that
holds the sandbox service MUST hold only the configuration that the service reads, never the
platform's whole configuration, and MUST share a network only with the service that calls it, with
no way to the platform's other services, the host or the internet but the sockets of the egress
proxy, which forward only HTTPS downloads from public addresses, or from an origin that the
operator listed with its own private networks at addresses inside those networks only, within
bounds, and the sockets of the git proxy, which forward only each session's git traffic with its
own repository, within bounds; it is the second wall, for when the first one fails.
Invariants: INV-SBX-01 to 20, INV-COD-02, INV-COD-03, INV-COD-05, INV-COD-14, INV-COD-16, INV-COD-17,
INV-COD-19, INV-COD-21, INV-COD-24, INV-COD-29, INV-COD-30, INV-COD-56, INV-COD-57, PI-14, PI-16.

### X. Agent execution is explicit, bounded and durable

A Run executes as an agent only because its Assistant was in Agent Mode when the Run was created:
the Run carries that snapshot, no request and no later change of the Assistant starts the harness
for a Run that was created without it, and ordinary chat gets no session, attempt, actor, event or
turn number. The harness reuses the
lifecycle that exists, the Run and Action statuses and the ledger's epochs, actors and events; it
adds no table, no status, no queue and no process, and the engine stays the one loop that
executes a Run. One worker executes a Run at a time: the newest attempt in the ledger is its
lease and its number is the generation; a worker that stops renewing the lease is presumed lost,
and a worker that was taken over is fenced out, because every write to the Run or to an Action
carries its attempt and is refused, under the attempt's row lock, once a newer one exists. What a
lost worker left open is closed as an unknown outcome and told to the model, and is never run
again: recovery is at most once, because a tool may have taken effect and the platform cannot
know. Every turn, every Action and every turn boundary is recorded by the transaction that makes
it, under one actor, and a turn boundary is a checkpoint that can be recomputed from the rows; the
record states what happened and never what was said (no prompt, tool argument, tool output,
reasoning or error text). An Agent Mode Run never ends silently: it is terminal with a fixed text
and a machine-readable reason code, or it waits for its client; its Actions and its attempt end
in the transaction that ends the Run, whichever process ends it; its turn budget is the Run's and
not the call's; and a cancel is honoured from any process and is final. A coding session
(principle IX) lives inside one attempt and is closed with it. Before a coding Run that may have changed its
workspace ends, the platform looks at what was changed, which runs nothing of the project: no Run is held to its
project's tests, which its model is told to run near its change and to report. A coding Run that goes in circles,
its calls only repeating what earlier ones gave, is told so and then ends as failed: its progress decides this,
and no Run is stopped for how long it takes or what it costs. Once in a Run, before it ends, the platform may have
the change read by a call of the Run's model that has seen nothing of the Run; such a call is admitted and
recorded like every other, has no tools, proves nothing, and what it finds reaches the Run as the platform's
words. A call of a coding Run stays bounded also on a model whose window holds far more than the Run has use
for: its context is condensed to a working size well under that window.
Outside Agent Mode too, one request executes a Run at a time, and none after the Run has ended. What any Run sends its model, an
agent's or a chat's, is its thread's own conversation and is built to grow at its end, so that a
provider's prompt cache can serve one call from the one before it: the model is told one time at all
the calls of a Run, and where its host keeps such a cache a history that no longer fits is cut or
condensed in steps and not at every call. A change that puts something new at the beginning of a
context from call to call, or takes back what a call was sent, MUST say why and what it costs; what
begins anew today is listed in the contract on prompt caching (spec 007). What such a cache served and
stored MUST be recorded with the call and shown to its caller. Rationale: a Run that
loops for hundreds of turns, calls tools with side effects and can outlive the process that began
it is where a lost process, a second worker or a silent stop does the most damage; these rules
make it stoppable, attributable and recoverable without repeating anything. A model remembers nothing
between two calls, so such a Run sends its first result again with every call that follows, and one
word that changes at the beginning is paid for at each of them without an answer ever being wrong.
That work holds is said by the one who did it, a word that costs nothing. For code there is evidence, the
project's own tests, but a test sees only what it asks for, and a run of them by the platform changed nothing of
the outcome in the runs that were measured, at the price of time and of much machinery. So the model is told to
run them and to say what it ran, its calls show what it ran, and a reader that did not write the change may look
at it once. A long Run pays for its whole context again with each call, so its size is the platform's to bound. A
Run that only repeats itself pays at every step and gets nowhere, while a long one that moves on must not be cut
short.
Invariants: INV-HRN-01 to 10, INV-RUN-08, INV-RUN-12, INV-RUN-13, INV-RUN-20, INV-RUN-26, INV-CNV-10, INV-INF-18,
INV-COD-07, INV-COD-10 to 13, INV-COD-28, INV-COD-35 to 44, INV-COD-46 to 48, INV-COD-50,
INV-COD-52 to 55, PI-15 to 17, PI-19, PI-21.

### XI. Authority is decided by the platform, never by the model or by a field a client can write

What an execution may do is decided by the platform, from what the owner of the account
configured, in code that every execution mode shares. A model's output is a request and never a
grant: a tool call runs only if the Assistant's own declaration authorises that exact name,
whatever its arguments or its wording, and a declaration that cannot be read or is malformed
authorises nothing. A function that a consumer or an MCP integration provides is authorised the
same way, and a refused call runs nothing and creates nothing. A field that a client can write is
not a fact that the engine may act on: the keys that the engine keeps in a Run's metadata and the
counter that its turn budget is counted against are reserved, the identity an execution acts under
is the owner on the Run row, the destination of a model call is the operator's registry or
configuration, a signer has no default secret, and an Assistant answers only with resources its
owner owns. Every route authenticates its caller or is on a closed list of open routes, each with
its reason. What a credential may do is part of the credential that the platform issued, never a
field that a client sends: a key made to read is refused for every method that changes anything,
wherever a key is resolved (the key dependency, a handler that authenticates for itself, an
application that ships alone). Every write that names an Assistant follows the one rule that
decides which Assistant a caller may use, and a share of an Assistant carries its use and never
the credential behind its tools. What others wrote, a note that an agent saved or, in a coding Run, a web
page or the answer of a tenant's server, reaches the model as data, marked as such, and gives no orders.
No source file carries a credential, and the build fails on one.
The modules that hold these decisions import nothing that executes, so ordinary chat, an Agent
Mode Run, a research worker and a mode that is added later are authorised by the same code and
none carries a copy of its own.
Rationale: the model is steered by a tenant, or by a prompt injected into what the tenant
reads, and a client can write any field of a Run; both are untrusted inputs to an engine that
spends the owner's account and reaches the sandbox, the network and the owner's files, so the
gates that make that safe must be independent of both and must not depend on which loop is
running. Where a rule needs a new check it extends the existing gate; it does not add a second
authorisation system.
Invariants: INV-AUT-01 to 25, INV-TRN-05, INV-COD-01, INV-COD-09, INV-COD-25, INV-COD-27, INV-COD-49,
INV-MEM-03, INV-RUN-09, INV-RUN-22, INV-RUN-25.

### XII. What a caller sizes has a bound that the platform sets

What a caller's input makes the platform keep or do (memory, connections, rows, processes, files,
decoding, time) has a bound that the platform sets. A body, a page, a tool result, a query, a file or
a dataset that a tenant or a model chose is bounded before it is read whole, processed or kept; work
that grows with it does not run on the loop that serves other tenants; and what one owner holds at
once (sandboxes, running work, uploads, clients, connections) is bounded, so that another owner is
still served. An allowance of requests belongs to the key that makes them, or to the visitor where there is
none, so that nobody uses up what another has, and whoever is refused learns when to ask again. A bound
that an operator may raise has a default, and the operator can see how much of the bounds is in use before they
are met, in numbers that name nobody. What the platform itself writes and holds is bounded too: no container of a
shipped stack has a log without an end, and each whose need does not follow the operator's data or models has a
ceiling of memory. Rationale: one tenant must not be
able to stall or exhaust the service for the others, and a single request that is large enough does
that without any other fault.
Invariants: INV-IAM-11, INV-CNV-12, INV-RUN-16, INV-INF-12, INV-INF-19, INV-INF-24, INV-KNW-11 to 13,
INV-KNW-22, INV-KNW-23, INV-TOL-10, INV-TOL-11, INV-TOL-17, INV-TRN-08, INV-SBX-05, INV-SBX-06, INV-SBX-14,
INV-SBX-16, INV-SBX-19, INV-SBX-20, INV-COD-06, INV-COD-33, INV-COD-45, INV-COD-62, INV-GWY-04, INV-MEM-05,
INV-ARC-18 to INV-ARC-20.

## Domain model and invariant catalogue

- The domain model (bounded contexts, aggregates, value objects, process invariants) is
  `specs/001-platform-baseline/data-model.md` (the context map and the flows between contexts)
  together with the data model in each bounded context's own spec. The catalogue
  `tests/invariants/invariants.yaml`, with its gaps in `gaps.yaml` beside it, is the single source
  of truth for invariant ids, rules, status and gaps; the human-readable contracts (the whole catalogue in
  `specs/001-platform-baseline/contracts/invariants.md`, each context's slice in its spec) are
  generated from it.
- Every bounded context has its own spec under `specs/`, named in the catalogue; a new context
  gets a new spec. The platform's cross-cutting rules live in `specs/001-platform-baseline`.
- Invariant ids are stable. A retired invariant keeps its id with a note; a new one takes the
  next number in its context.
- Severity of a gap: critical (cross-tenant data exposure or server-side request forgery
  reachable by any tenant, or code execution or a data store open to whoever reaches a host's
  ports), high (cross-tenant read of identifiers, integrity loss, money charged wrongly or held for
  good, data that an erasure leaves behind or an erasure that cannot complete, or one tenant
  stalling or exhausting the service for others), medium (misleading or weakened guarantees), low
  (missing information).

## Development workflow and repository boundaries

- Since the cutover this repository is the source of truth: `packages/` and `apps/` are changed
  here, in pull requests into `dev`, like any other code, and the legacy repositories are archived
  and never touched (AGENTS.md). Specs, the constitution and the invariant suite live outside those
  directories.
- Work lands on `dev` through pull requests; `main` follows `dev` only through the promotion pull
  request, which a maintainer merges. Releases and publications run only through the promotion and
  release workflows, behind the repository switches and protected environments; an agent never
  starts one and never changes a switch (AGENTS.md).
- A control that lives in deployment configuration (the networks a container joins, the
  configuration it is handed, its capabilities, devices and published ports) is delivered like
  code. The pull request that adds or tightens one MUST change every compose file and every
  generator of one that the repository ships, and the invariant suite MUST hold a check that finds
  those files by itself and fails when one of them lacks the control, so that a file added later
  cannot escape it. A service of a shipped stack that does not authenticate its callers is published
  on the loopback interface only, and a shipped data store requires a credential. A release does not reach a deployment that runs a compose file of its own: the
  feature's migration plan MUST give such a deployment the exact change, the read-only checks that
  show the control in place where the stack serves, the rollback, and the credentials to rotate
  when the old arrangement exposed them. For that deployment the control is in place only once
  those checks pass there; the catalogue records a gap as closed when the repository's files are
  fixed and says nothing about files that a deployment keeps. Facts about a particular deployment
  (its hosts, its settings, what it exposed) are not recorded in this repository. The checks that find the
  files are those of INV-ARC-05 to INV-ARC-08, INV-ARC-20, INV-SBX-11, INV-SBX-20, INV-GWY-06 and INV-WLD-07.
- An upgrade that adds a control to an operator's file adds it with everything that the service needs beside it, in the
  place of what a release shipped. Where that stands there no more, or cannot be replaced, it adds none of it and says
  so: half of a control stops a service that ran before (INV-SBX-09).
- A release learns from the new image which migration it expects before anything changes, so an image names
  it without a setting, a database or a network (INV-ARC-11). A release stands only where the API that it has
  started sends its security headers (INV-ARC-10). Where a deployment uses workload identities, a
  release stands only when the host's own checks pass (INV-WLD-06). Once it stands, it limits how long the
  logs of its host last, and every stack that the repository ships limits how long it keeps a trace: a log
  names people, so it does not stay for good (INV-ARC-15).
- A release reaches the host of production by itself, and comes back by itself where it does not stand. What a
  deployment may do there is the decision of that host's operator, in a file on the host; anything else is refused
  before a change. A release proves itself with what a customer does, a migration runs behind a copy of the database and,
  without a person, only when the release before can work with the result, and what cannot be taken back waits for
  a person, for whom one command does it. What the workflow prints is public: it names no customer, no work under way and
  no setting of the host (INV-ARC-21).
- An upgrade of the web framework keeps what Core does for its callers, whatever the new version does by
  itself, and Core's package asks for the versions that its images install (INV-ARC-09).
- An image of Core contains this repository's packages at the versions of the release that it belongs to,
  each once. No person writes such a version into a requirement file: a release publishes its packages first,
  installs what it published, and gives an image its version only once the image was started. CI builds the
  images with the packages of the change that it checks (INV-ARC-16).
- What the platform package generates for an operator works without a change: every address in it is one that
  the stack answers, its share can store files, and each example of the settings lists those that turn charging
  for platform tools on (INV-DST-04, INV-DST-05, INV-TOL-16).
- Nothing from the private portal repositories or the private organisation governance
  repository is copied here; a governance rule is paraphrased when it must be stated, never
  quoted.
- A change to production code that touches an invariant runs the invariant suite including the
  kill list (`cd tests/invariants && python -m pytest`) before review.

## Governance

This constitution supersedes conflicting practice in this repository. Amendments are pull
requests to `dev` that update this file, the catalogue, the tests and the kill list together,
with a Sync Impact Report at the top of this file. Versioning is semantic: MAJOR for removing or
weakening a principle, MINOR for adding a principle or a section, PATCH for clarifications.
Reviewers check new work against the principles (the plan template's Constitution Check) and
reject a pull request that makes a catalogued invariant unprovable, deletes a gap test without
fixing the gap, or leaves a required mutant alive. Exceptions are recorded as gaps, never as
silent omissions.

**Version**: 8.8.0 | **Ratified**: 2026-12-10 | **Last Amended**: 2027-01-02
