# Research: Platform domain invariant baseline

## Method

1. **Scaffold**: SpecKit 1.5.0 (`specify-cli`, the latest release on 2026-12-10) initialised in
   place with the Claude integration and POSIX scripts (`.specify/`, `.claude/skills/speckit-*`).
   No existing file was touched.
2. **Read the code** context by context: ORM models and constraints (`packages/orm`), the
   validation language (`packages/common`), Core services, routers and daemons (`apps/core`), the
   services package, the SDK and the platform CLI. Each guard that rejects, scopes or fences
   something became a candidate invariant; each place where a sibling path skips that guard
   became a candidate gap.
3. **Classify** candidates as aggregate invariants (one consistency boundary), process
   invariants (several contexts over a workflow) or architecture invariants, and group them by
   bounded context ([data-model.md](data-model.md)).
4. **Prove** each invariant with tests that drive the production code, and each gap with a
   strict expected failure. A gap test asserts the requirement, so it fails today and passes
   when the code is fixed.
5. **Kill** each enforced invariant's guards with at least one required mutant, run against a
   copy of the code. Survivors were treated as evidence of a weak test (six tests were
   tightened) or of a layered guard (six mutants remove both layers).

**The pass of 2026-12-26** read the code of `dev` at e0e16e4 again, much of it written without the
specs: each context's documents were brought up to date from the code, analysed, and converged, so
that every gap found became a task in the context's `tasks.md`. Findings were checked by reading
the whole path or by a throwaway probe against the code on SQLite; they are not registered in the
catalogue until a fix or a decision registers them.

**The pass of 2026-12-30** went the other way: every change that `dev` had taken since then, up to
4607329, was held against the specs, plans, data models, contracts and tasks of the contexts that it
touched, and each number and name in them was compared with the code or counted again. What had been
built outside Spec Kit got its rule, proof and mutants (the replacement of the keys that protect what
is stored, the record of access that is taken away), and what the comparison showed to be wrong in the
code was repaired in the same change, each with a test that fails on the code before it (GAP-246 to
GAP-254, and two that no invariant covers: [018](../018-durable-object-storage/tasks.md) T010 and the
nightly kill list, which had come within minutes of its limit).

## Decisions

### D1. Test harness: real code, in-process infrastructure

- **Decision**: import production code read-only from a configurable code root; give every test
  its own SQLite database bound to Core's `SessionLocal`; replace Redis, Samba, DNS and the
  browser with in-process stand-ins.
- **Rationale**: the invariants live in service code and database constraints; both run
  unchanged on SQLite. Two DDL-only adaptations emulate MySQL behaviour the code relies on
  (BIGINT auto-increment keys, `messages.sequence_no` assigned on insert), and SQLite foreign
  keys are switched on.
- **Alternatives**: MySQL for every test (needs a server, and a database built anew for each of
  some 5,300 tests); mocking services (would test the mocks). What only MySQL shows, its row locks,
  has tests of its own since 2026-12-22 (D11).

### D2. Gaps as strict expected failures

- **Decision**: `invariant_support.gap()` marks a test `xfail(strict=True, raises=AssertionError)`
  and links the gap id.
- **Rationale**: the requirement is executable today, the suite stays green, an unrelated crash
  is not mistaken for the gap (`raises=AssertionError`), and a fix fails the suite until the
  catalogue changes the invariant's status.

### D3. A fragment-based, invariant-targeted mutation runner

- **Decision**: `mutation/run_kill_list.py` applies exact find-and-replace edits (with declared
  occurrence counts, optionally across two files) to a temporary copy of the production trees,
  runs only the mapped tests with `INVARIANTS_CODE_ROOT` pointing at the copy, and requires
  pytest exit code 1. A pre-flight first proves that the mapped tests pass on an unmutated copy
  and that the suite imports the copy (`test_harness.py`); it runs them once, in parts of whole
  test modules spread over the jobs' copies, each part with a limit of its own (30 minutes,
  where one mutant's run has 5), because all the mapped tests in one process outgrew 5 minutes.
- **Rationale**: the kill list is a contract ("this fault in this guard must be caught by these
  tests"), so each mutant must be deliberate, reviewable and stable. Exact counts make a
  refactor that moves the code fail the registry check instead of silently mutating nothing.
- **Alternatives**: mutmut and cosmic-ray generate operator mutants across whole modules
  (thousands, mostly unrelated to an invariant), rewrite or instrument the source tree, and
  cannot express "remove both layers of this guard". They remain useful for exploratory
  hunting; no exploratory run was made for this baseline.

### D4. Single source of truth for the catalogue

- **Decision**: `tests/invariants/invariants.yaml` holds ids, rules, status and code locations,
  and `gaps.yaml` beside it the gaps; `contracts/invariants.md` and `contracts/mutation-kill-list.md` are generated; the
  registry test fails when they are stale, when a status disagrees with the tests, when a code
  location no longer exists, or when an enforced invariant lacks a mutant.
- **Rationale**: documents and tests drift apart unless one is generated from the other.

### D5. 404 for foreign ids is the contract

- **Decision**: INV-IAM-08 requires foreign ids to answer like missing ones: the same status and
  the same words, on every read, change and use. A caller who can already see the resource (a
  thread participant, a user an assistant is shared with) is told 403 when it is not theirs to
  change, because a 404 would deny what they see; a caller without a valid key learns nothing
  about an id (the inference route authenticates before it looks a run up).
- **Rationale**: the services package's `FileService._assert_owner` docstring stated the intent
  ("we never confirm the file exists to a caller who doesn't own it"), the training context and
  several newer Core paths (lineage reads, usage summaries) already answer 404, and 403 turns
  every id into an existence oracle. The older 403 paths were GAP-10, closed on 2026-12-12.
- **Left as 403 on purpose**: answers that say nothing about an id (another user's id on the
  users routes and the API key routes, which is refused before the user is looked up, the
  administrator routes, the signature checks, the key-type check). Whether naming a user id as a
  participant or a share target may tell the owner that the user exists is accepted: that is the
  operation itself.

### D6. Layered guards

Several guards exist twice (query filter and post-check, service check and unique constraint,
two owner checks, ownership before and after root resolution, revocation flag and destroyed
payload). A mutant of one layer is invisible, which is the point of the second layer. The kill
list mutates both layers together (M-IAM-07, M-IAM-08, M-IAM-09, M-CNV-11, M-LED-02, M-PI07-01),
and one test was tightened so that the revocation flag is observable on its own (M-PI09-01 is
killed through the error type).

### D7. One spec per bounded context, one catalogue

- **Decision**: every bounded context has its own Spec Kit feature directory (`specs/002` to
  `specs/012`) with its spec, plan, data model, tasks and a generated slice of the catalogue;
  `001-platform-baseline` stays the overview and owns the cross-cutting architecture rules, the
  gap report and the kill list. The catalogue, the suite and the kill list stay single.
- **Rationale**: a context's maintainers plan and remediate inside their own boundary, and Spec
  Kit commands work on one feature at a time; one catalogue keeps ids, statuses and mutants
  consistent across contexts, and the registry fails when a context spec stops naming its
  invariants, gaps or aggregates.

### D8. A closed gap stays registered (2026-12-11)

- **Decision**: when a fix lands, the gap keeps its catalogue entry with `status: closed`, a
  `resolution`, its `regression_tests` (the former strict expected failures, now without the
  marker) and an empty `encoded_by`; the invariant drops the gap from its `gaps` list. The
  registry requires at least one required mutant that maps to those tests and reopens the gap;
  the gap report and the contracts list closed gaps separately.
- **Rationale**: the finding, its fix and its guard stay traceable, and a regression fails the
  suite through a killed mutant's tests rather than through a reopened xfail.
- **Alternatives**: deleting the gap (loses the history and the link to the guard); keeping the
  xfail with `strict=False` (a regression would pass silently).

### D9. Web reads are fetched by Core, not by the browser (GAP-04)

- **Decision**: Core fetches every request of a read itself (`services/web_egress.py`) and the
  browser only renders: `context.route` fulfils each request from Core's pinned egress, the
  context's proxy is a dead loopback address, service workers are blocked and WebSockets are
  closed. WebRTC's UDP goes around both the proxy and the routes (measured on the browserless
  image, where no Chrome flag or CSP directive stopped it), so an init script removes the
  WebRTC and WebTransport constructors from every document and refuses `window.open`, and
  every request of a page other than the reader's own is aborted, so a popup loads nothing.
- **Rationale**: Playwright does not route redirected requests (it continues them itself), and
  the browser resolves names on its own, so checking URLs before the browser fetches them
  leaves redirects, DNS rebinding and unrouted requests open. Fetching in Core lets one checked
  address per origin serve the whole read, and a dead proxy makes anything the routes miss fail
  instead of reaching the network.
- **Alternatives**: checking `page.goto` and each routed URL, then continuing the request in the
  browser (redirects and rebinding escape the check); a filtering HTTP proxy in front of the
  browser (another service to run, and it still needs the same pinning logic).
- **Evidence**: the suite proves it offline with a stand-in browser that follows Playwright's
  routing rules and sends WebRTC's UDP around them; one-off checks with a real Chromium and with
  the pinned browserless image over CDP on 2026-12-11 showed the old code returning internal
  content and the new code reaching only public addresses, over TCP, HTTP and UDP.

### D10. Unplanned failures say fixed words, planned ones keep theirs (GAP-18)

- **Decision**: a failure that nobody planned (a database error, a provider error, a bug)
  reaches a client, a stream frame, a tool result or a stored public field as a fixed text
  (`utilities/safe_errors.py`), and the exception goes to the server log with its traceback and
  the id of the run or the name of the operation. A failure that the code raises on purpose, with
  words written for the person who reads them, is a `SafeError` (or an `HTTPException` with a
  text) and passes through `public_text` with its own words. The run engine fails a run in
  three places (the handler of a failed provider stream, the guard around the conversation and
  the turn limit), each through `fail_run`: it stores a fixed text in `Run.last_error` (or the
  words of a failure raised for the caller, cut to the 256 characters of the column) and moves
  the run to `failed` in a second write that does not depend on the first. The training
  application ships alone in its image, so it keeps its own copy of the helper, and a proof pins
  that it imports nothing from the API package.
- **Rationale**: Principle V forbids raw exception text, hosts, credentials and other tenants'
  identifiers in anything that leaves the server. A fixed text everywhere would also throw away
  the words that tell a caller what to change (which line of a dataset is invalid, why a
  research run could not finish, which tool request was refused), and those are the product's
  own. Splitting by who wrote the words keeps them, and a scan of every handler that does not
  know what failed (`except Exception`, or one for a class like `RuntimeError` or `OSError` that
  carries whatever was wrapped in it) finds the places where the split is missing.
- **Alternatives**: one fixed text for every failure (the owner of a dataset could not learn
  what is wrong with it); masking hosts and credentials in the exception text (cannot be proved
  complete); a correlation id in every message (the log already finds the exception by the run
  id or the operation, and the id would need a new field in every response).
- **Evidence**: the scan of the source found 63 statements in 36 files before the fix and none
  after it; eighteen proofs drive the engine (through each of the three places where it fails a run),
  the routes, the training services, the search tool and the MCP executor with an exception
  whose text holds a database URL, a host and a credential; 40 mutants put the text back on
  each path or break what keeps a run's failure honest.

### D11. What two requests do to each other is proved on MySQL, against the code's own turns (T043)

- **Decision**: `test_mysql_meetings.py` runs Core's own services on the MySQL image that the
  platform ships, in a database that Core's migrations build, and lets two parties meet. The first
  stops at one of its points (behind each statement, and where each transaction begins), the second
  runs until it has ended or waits for a lock, and then the first goes on; then every other point,
  and the other way round. A meeting is right when both answers and all rows are what they are when
  the second party's work comes before one of the first one's transactions or after the last, and
  when MySQL ended neither. The tests that need the server carry the marker `mysql`, are skipped
  without the address in `INVARIANTS_MYSQL_URL`, and run in a CI job that always has one.
- **Rationale**: transactions that lock what they decide on are as good as transactions one after
  the other, so the code's own result without a race says what its result in one must be. No test
  states what a writer should do, so none can state it wrongly, and a new pair of parties is a line.
  Stopping at every point leaves nothing to luck: each fault that the first run found shows on every
  run, where a load of requests found it once in some hundred. The tables must not remember, though.
  MySQL keeps a deleted row until it purges it, some milliseconds later, and a search that meets one
  locks that row instead of the gap where it was. So a table that a meeting changed is made anew for
  the next one (`TRUNCATE`); while its rows were only deleted, a mutant passed now and then.
- **Alternatives**: a load of random requests (finds a race once in a while and cannot say that
  there is none); assertions on each race by hand (as many judgements as pairs, 630 of a Run's
  writers alone); `SKIP LOCKED` or a retry of what MySQL ended (hides the order instead of keeping
  it; 014 research D12).
- **Evidence**: on the code before GAP-73 to GAP-75 were closed, 13 of the 36 writers of a Run went
  wrong beside the owner's cancel, with every one of the faults that a server run by hand had shown.
  On the code after it the first run found seven more places, outside what had been run by hand
  (GAP-78).
- **Limit**: two parties at a time; three that wait in a circle, and what a long transaction does
  to many, are not run. CI lets each writer of a Run meet the owner's cancel, another worker and
  itself. All 630 pairs of different writers were run once by hand. Two leave what no two turns
  leave, for the same reason: a research worker that is linked while its tree is cancelled is
  stopped by its own check of the root (`assert_execution_active`), not by the cancel. That is also
  what happens when it is linked after the cancel; only the two events stand in the other order.

### D12. A key is checked in a thread, with a limit of its own (GAP-77)

- **Decision**: `get_api_key` stays the one check and a coroutine, refuses a missing or short key
  itself, and hands everything that waits or computes to a worker thread. A limiter that belongs to
  the event loop admits one check per processor, eight at most.
- **Rationale**: bcrypt lets go of Python's lock while it computes, so the loop goes on at once and
  the checks use the processors side by side. In the pool that Starlette shares among all routes a
  burst of checks would take the threads that routes and Runs wait for, and each check a database
  connection; a request that waits at the limiter holds neither.
- **Alternatives**: a plain dependency (FastAPI would run it in the shared pool, 40 at once, each
  with a connection of 60); a cache of keys that were verified (a revoked key would live on for a
  while, or every hit would ask the database again, and a verified secret would stay in memory); a
  cheaper hash (weakens what a stolen table gives away). The first two were open to the maintainer,
  should the cost of a check itself, about 230 milliseconds of a processor, become the bottleneck.
  For one key it did on 2026-12-23 (D13), and for every key on 2027-01-02 (D14).

### D13. The hash of the service's own key is computed once (GAP-83)

Since 2027-01-02 this key is remembered like every other one (D14), and the comparison with the environment is gone.

- **Decision**: a process remembers the stored hash of `ADMIN_API_KEY` and the value that matched it.
  A request that presents that value, while the row still holds that hash, is let past the hash alone;
  the row is read and everything else about the key is decided at every request, as for any key.
- **Rationale**: a coding Run makes the sandbox ask Core once for every command, with this key, so the
  hash was a fifth of a second of a processor in every step of every task. The hash protects the keys
  in a table that somebody stole. This key is in the environment of the same process in the clear, so
  remembering that it matched adds nothing that a thief of the process's memory would not have. What is
  remembered is the pair, so neither a new row nor a new value in the environment passes unchecked.
- **Alternatives**: the same for every key (D12: secrets of others would stay in memory; D14 does it
  without them); a token that Core signs for its own services (a second credential with rules of its
  own, for one caller); a limit on how long the pair counts (nothing changes with time alone: the row
  is read at every request).

### D14. A process remembers a fingerprint of each key that it has checked (GAP-276; the maintainer, 2027-01-02)

- **Decision**: where a presented key matched the hash in its row, the process keeps an HMAC-SHA-256 of it, under a
  secret of 32 random bytes that it draws at its start, for that stored hash. The next request that presents a key for a
  row with that hash computes the fingerprint, in microseconds, and compares it in constant time. Anything else goes
  through bcrypt. 10,000 are kept, 2.4 MB, and the one that was not presented for longest goes first.
- **Rationale**: a page of an application asks Core about ten things, and each request paid 0.22 seconds of a processor
  for the same key: on two processors nine such requests a second are all that there is, whatever they ask for. The hash
  protects the keys in a table that somebody stole, and the table is as it was. The row is still read at every request, and
  a fingerprint counts for the hash that stands in it, so a key that was revoked, replaced or has expired is refused at the
  next request, which D12 had feared for. The secret is in no file and no row: a copy of the process's memory gives no key
  away, and a fingerprint in it is of no use to another process or after a restart.
- **Alternatives**: the keys themselves, or a plain SHA-256 of them (a memory dump would hold the keys, or what a guess can
  be tried on); a shared cache in Redis (the fingerprints would leave the process, and one more service would decide who is
  let in); a time after which a fingerprint ends (nothing changes with time alone); a faster hash in the table for
  generated keys, whose randomness needs no slow one (sound, and the better end, but it changes what is stored for every
  key and needs each of them presented once).
- **Limit**: each process computes a key's hash once, so the first requests after a start pay for it. The training
  application has its own check and computes the hash every time: it is asked seldom.

### D15. The proxy counts requests for each key (GAP-276)

- **Decision**: nginx counts by the whole key, as `X-API-Key` or as a bearer key, and by the visitor's address where there
  is none. A third limit, ten times as wide, holds for a visitor whatever it presents.
- **Rationale**: nginx is where the limit has always been, and it refuses a request before that costs Core anything. It
  does not know whether a key is a real one. So whoever makes up keys has an allowance for each, which the
  third limit ends at 3,000 a minute; an application that serves many people from one address has those 3,000 for all of
  them together, ten times what everybody shared before. The whole key counts, not the eight characters that name it,
  because those are shown in lists and anybody could use up their owner's allowance with them.
- **Who waits and who is refused**: a program that asks for one thing after the other never has more than one request on
  its way, and the slow hash kept it below five a second. Without the hash (D14) the end-to-end run of an application
  made 77 requests with one key in four seconds and was refused. So ten requests beyond the 50 wait for their turn, which
  nginx gives every fifth of a second: such a program is as fast as before, after 50 requests at full speed. More than ten
  would hold an application up that waits for the answers, since one busy person of it would take many of its threads.
- **Who the visitor is**: a caller from a private network is taken for a proxy in front, and the last address of its
  `X-Forwarded-For` for the visitor, since each proxy adds one at the end and everything before it is the visitor's own
  word. A caller from a public address is the visitor itself, whatever it says.
- **The answer**: 429 instead of nginx's 503, which says that the server is broken, with `Retry-After` and a body that an
  application can read. `limit_req_log_level info` keeps a refusal out of the error log, which would write the whole
  address of the request, and with it the signature of a download link (008 FR-011); the access log has the refusal
  without that route.
- **Alternatives**: `real_ip_header` of nginx (the same address for the access log too, but every proxy has to be named,
  and a private network cannot be told from a visitor's word by it alone); a limit in Core for each owner (the better place
  for a fair share of the work, and several things have one there, such as `OPENAI_COMPAT_MAX_IN_FLIGHT`; a request would
  have to pass the key check first); a higher number for everybody (the same fault, later).

### D16. One program on the host, and everything else of a release in its image (INV-ARC-21)

- **Decision**: the host that serves the platform has one program of this repository, `tools/deploy/core-production.py`, which an
  operator installs, and one file that says what a deployment may do there. Everything that belongs to a release comes in its
  API image, which the program pulls by the digest that the release verified: the migrations and their names, three checks
  (`cli/deployment.py`), and the definitions of the platform's other services (`runtime_deployment.py`).
- **Rationale**: what a person has to copy to a host for a release is forgotten once, and then the host runs something
  that no release was tested with. An image is one thing with one digest.
- **Which migration runs without a person**: the program runs it on a copy of the database and compares the tables before and
  after, and the contents of those that were there by their sums. It goes on where tables, columns that need no value and
  indexes that refuse nothing have come, and nothing else has changed: the release before works with such a database, so the
  way back needs no copy. A word of the author in the migration would say what it is meant to do, and this is what it does.
  MySQL makes each change of a table final at once, so there is no way back inside the migration itself.
- **Why the question of a customer comes first too**: a service that is broken already, by its model's provider for example,
  would otherwise take back a good release. The way out for a repair of exactly that is to leave the question out of one
  deployment.
- **What is cut off**: a deployment waits for work in flight, ten minutes at most. The alternative without any cut is a second
  machine beside the first and a switch between them, with stores that both can use.
- **Alternatives**: a deployment service of the cloud (an agent, a bucket and hooks whose contents are what this program
  is); the platform's package from PyPI on the host (a second thing to verify, with dependencies of its own); files that the
  host fetches from a branch (it would run what nobody released); the health of the containers as the only proof, as until
  now (an API can be healthy and reach no model).
- **Limit**: one host at a time. The databases are never recreated by a deployment. About a minute passes without an answer
  while the API and the proxy start.

## Coverage limits

| Area | Status | Why |
|---|---|---|
| Row locks and lock order (MySQL `FOR UPDATE`) | Proved for two parties at a time | Every writer of a Run's record, and the requests that admit, issue, register, revoke, record and erase, meet at each step on a MySQL server (D11); on SQLite the suite also reads the order off the statements that Core sends (PI-22). Three parties in a circle and the load of many are not run |
| Redis (request activity, caches), Samba, Qdrant | Stand-ins | Infrastructure behaviour is out of the suite's scope; the domain rules around them are tested |
| A provider's prompt cache | Stand-in | The suite proves that each request begins with the whole of the one before it, which is all that the strictest host asks for, and never that a host then serves it. That was measured on one hosted model, with small calls and with five real coding Runs ([016 research](../016-coding-agent/research.md), O43 and O44) |
| Real HTTP, DNS and browser traffic | Stand-ins | The policy decisions are tested; nothing leaves the machine. The web reader's egress was also checked once against a real Chromium over CDP (not the browserless image) |
| Column widths under MySQL strict mode (`Run.last_error` is `VARCHAR(256)`) | Emulated, and compared with the server | SQLite does not enforce widths; the proofs check the length of what is stored and that a refused write cannot stop the `failed` transition. What a caller sends for an Assistant, a Run, a message, an Action or an upload is held to the widths by Core itself, whose limits a test compares with the columns that the migrations build on a MySQL server (INV-ARC-13, since 2026-12-30: until then the caller read a 500) |
| Core's Rust extensions, the GPU training worker | Not run | Not built in this environment |
| Private portal and governance repositories | Not read | AGENTS.md keeps the public and private boundary |
| Shipped compose files, images and the running stack | Checked as files; the stack was run outside the suite | The suite reads every compose file, generator and image file by itself: published ports, credentials, privileges, logins and the inference image's inputs (INV-ARC-05 to INV-ARC-08). It starts no container. A deployment is played over a stand-in for the host (INV-ARC-21); on 2027-01-02 the same program also took a whole local stack from one release to the next, with a migration, a release that answered wrongly, one that did not start and a deployment that was killed, and back. Core, the sandbox and the billing side were run together in local development from 2026-12-27 on, which found GAP-238 to GAP-245; the training and inference images need a GPU and were not run |

Core's own unit tests were run as a baseline in the same environment: 1404 passed, 11 failed, 9
skipped; the 11 failures are tool-routing tests that need a compiled Rust extension missing
there, unrelated to this work. With the extension built as CI builds it (`maturin build` in
`apps/core/rust/fc_parser`) they pass: 1697 passed and 9 skipped on 2026-12-13, after the empty-turn
fix and its own unit tests; the last run, on 2026-12-30, was 2891 passed, 166 skipped and 11 expected
failures in about 2 minutes.
