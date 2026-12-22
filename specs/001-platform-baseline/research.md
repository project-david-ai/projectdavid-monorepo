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

## Decisions

### D1. Test harness: real code, in-process infrastructure

- **Decision**: import production code read-only from a configurable code root; give every test
  its own SQLite database bound to Core's `SessionLocal`; replace Redis, Samba, DNS and the
  browser with in-process stand-ins.
- **Rationale**: the invariants live in service code and database constraints; both run
  unchanged on SQLite. Two DDL-only adaptations emulate MySQL behaviour the code relies on
  (BIGINT auto-increment keys, `messages.sequence_no` assigned on insert), and SQLite foreign
  keys are switched on.
- **Alternatives**: MySQL in Docker (needs network and Docker, still no concurrency harness);
  mocking services (would test the mocks).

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

- **Decision**: `tests/invariants/invariants.yaml` holds ids, rules, status, code locations and
  gaps; `contracts/invariants.md` and `contracts/mutation-kill-list.md` are generated; the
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

## Coverage limits

| Area | Status | Why |
|---|---|---|
| Row locks and lock order (MySQL `FOR UPDATE`) | Order proved for the writers of a Run's record, the rest reviewed, no lock taken | SQLite ignores row locks. For a Run's writers the suite reads the locks off the statements that Core sends (PI-22), since a MySQL server showed on 2026-12-22 that a review had missed three faults (GAP-73 to GAP-75); a concurrency harness on MySQL in CI is follow-up work (T043) |
| Redis (request activity, caches), Samba, Qdrant | Stand-ins | Infrastructure behaviour is out of the suite's scope; the domain rules around them are tested |
| Real HTTP, DNS and browser traffic | Stand-ins | The policy decisions are tested; nothing leaves the machine. The web reader's egress was also checked once against a real Chromium over CDP (not the browserless image) |
| Column widths under MySQL strict mode (`Run.last_error` is `VARCHAR(256)`) | Emulated | SQLite does not enforce widths; the proofs check the length of what is stored and that a refused write cannot stop the `failed` transition |
| Core's Rust extensions, the GPU training worker | Not run | Not built in this environment |
| Private portal and governance repositories | Not read | AGENTS.md keeps the public and private boundary |

Core's own unit tests were run as a baseline in the same environment: 1404 passed, 11 failed, 9
skipped; the 11 failures are tool-routing tests that need a compiled Rust extension missing
there, unrelated to this work. With the extension built as CI builds it (`maturin build` in
`apps/core/rust/fc_parser`) they pass: the last run, on 2026-12-13 after the empty-turn fix and
its own unit tests, was 1697 passed, 9 skipped.
