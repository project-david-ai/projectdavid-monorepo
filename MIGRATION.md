# Migration from the legacy repositories

This is the record of moving the public Project David code from six repositories into this one:
the plan, the evidence, the runbook and the audits.

**The cutover is done.** This repository is the source of truth, it releases and publishes, and the
six legacy repositories are archived. What follows was written before and during the move and is
kept as the record: it describes the state of its own date, not of today. How the repository works
now is in [README.md](README.md), [RELEASING.md](RELEASING.md) and [AGENTS.md](AGENTS.md).

Left over from the move, as the tree shows it: the nested `.github/` folders and `.releaserc*`
files are still in the package directories, and the project URLs of several packages still point to
the legacy repositories.

## State before the cutover (2026-12-09)

| Area | State |
|---|---|
| History | Imported, with every commit, tag and file. Verified from git objects (below). |
| Package contents | Byte-identical to the legacy repositories as of the import: legacy `main` everywhere except `services`, which carries its unreleased legacy `dev` work (three commits, five files). |
| CI | Path-aware, one required check (`ci-gate`). Running in Actions. |
| Releases | release-please configured and planning in dry-run mode. Every writing job is switched off. |
| Registries | Nothing publishes: `RELEASES_ENABLED` and `PUBLISH_ENABLED` are unset, no secrets exist, no PyPI trusted publisher points here. |
| Settings (rulesets, environments, Apps) | Written down as files in `.github/settings/`, **not applied**. An admin has to apply them. |
| Tags | Created locally by the import, **not pushed** (see Cutover, step 4). |
| Branches | Only `main` and `dev`. They held identical content (`dev` was the source of truth and `main` was fast-forwarded to it); `main` was then to stay frozen until the cutover, with all work on `dev`. No legacy feature branch was imported and none was needed ([Branches](#branches)). |
| Private monorepo (portal) | Not started: the two portal repositories were not reachable. |

## What the import did

For each legacy repository (`main` and `dev`, plus every tag):

- the history was rewritten into its directory (`git filter-repo --to-subdirectory-filter`);
- every commit got a trailer `Imported-From: project-david-ai/<repo>@<original commit id>`;
- tags were prefixed with the source name (`v1.2.3` became `orm-v1.2.3`), because 142 tag names
  occur in two or more legacy repositories;
- the six histories were joined under one empty root commit with one merge each. The import built
  `main` from the legacy `main` of every repository and `dev` as `main` plus a merge of the legacy
  `dev` tips that are ahead (only `services` is, by 3 unreleased commits). Afterwards `main` was
  fast-forwarded to `dev` (no new commit, no rewrite), so both branches hold exactly the same content.

| Source | Directory | Commits | Tags |
|---|---|---|---|
| projectdavid-orm | packages/orm | 146 | 39 |
| entities-common | packages/common | 568 | 162 |
| projectdavid-services | packages/services | 60 | 18 |
| projectdavid | packages/sdk | 3,229 | 468 |
| projectdavid-platform | packages/platform | 465 | 90 |
| projectdavid-core | apps/core | 1,753 | 164 |

The import is deterministic: the same legacy commits always give the same ids here. That is what
makes a catch-up after the import an ordinary merge (and would let an unmerged legacy branch be
ported with its history, though none is needed). **Never squash or rebase a pull request that carries
imported commits**; use a merge commit (the rulesets allow nothing else), or the commits stop being
the legacy commits.

## Branches

This repository keeps two long-lived branches, `main` and `dev`, and nothing else. The import took
only those two from each legacy repository, plus the tags; no legacy feature branch was copied, and
they were left untouched in the legacy repositories. The other branches that ever exist are
short-lived pull request branches, which the repository deletes on merge (release candidates,
release-please branches, platform pins and the ones people open).
`.github/settings/repository.json` sets `main` as the default branch and turns the deletion on.

At the import, `main` and `dev` held identical content (the same commit). `dev` was the source of
truth because it contained everything `main` had plus the three unreleased `services` commits of
the legacy `dev` (the merge of `feat/durable-generated-artifacts`, a file-upload change, and a CI
alignment commit), so making `main` match it lost nothing and rewrote nothing. With no tags on the
remote at that time, the release plan fell back to the baseline commit and listed nothing (the plan
run on the identical commit opened 0 pull requests); release-please finds each package's last
release by tag once the tags are there (see the audits below). `main` was to stay frozen until the
cutover, with coding, testing and the pipelines on `dev`, and the cutover was to promote `dev` to
`main` (step 0 of the runbook).

## What was to be validated before the cutover

Kept as written.

1. **The import.** In a clone of this repository:
   `python tools/migration/verify_import.py --workdir /tmp/verify` (it checks `main`; `--branch dev`
   checks `dev`, which gives the same result while the two are identical).
   It clones the legacy repositories read-only and proves, from git objects alone, that each
   directory has the same tree id as the legacy tip, that every legacy commit appears exactly once
   (found by its trailer), that every tag is present on the identical content, and whether legacy
   has moved on since. Expected last line: `PASSED: every legacy commit, tag and file is present and identical`.
   (Since the tag sanitisation recorded at the end of this document, 72 Core tags differ from their
   legacy originals on purpose, so its tag check no longer passes for them.)
2. **The packages.** `python tools/ci/build_check.py <package> --compare-with <legacy clone>` builds
   the wheel here and there and compares every file by SHA-256. Done for the five libraries (below).
3. **CI behaviour.** Open a throwaway pull request that touches one file in `packages/orm` and see
   that common, services, sdk and core run too and platform does not; open one that touches only
   `packages/platform`; open one that only edits a README and see `ci-gate` pass with nothing else
   run. The logic is `tools/ci/changes.py`, covered by `tools/tests`.
4. **The release plan.** Actions, Release, Run workflow (use `main`, set `target_branch`). On a
   branch with a `fix(orm): ...` and a `feat(sdk): ...` commit it plans orm 1.21.1 and sdk 1.125.0.
5. **The rehearsal.** After creating the release App and `release` environment
   ([RELEASING.md](RELEASING.md)), set only `RELEASES_ENABLED=true` and watch release pull requests,
   tags, the platform pin pull request and the sync into `dev` happen, with no way to reach a registry.
6. **Settings.** Review `.github/settings/` and run `python tools/github/apply_settings.py --help`.

## Verified so far (2026-12-09)

- **Import**: `verify_import.py` passes on `main` and on `dev`: all six trees equal, 6,221 legacy
  commits all present exactly once, 941 tags present and identical. Both branches differ from the
  legacy `main` only under `packages/services` (the three unreleased legacy `dev` commits, five files);
  the report says which legacy branch each directory equals as imported (`services` equals legacy `dev`).
- **Packages**: the wheel built from each directory is file-for-file identical to the legacy build
  (orm 16 files, common 47, sdk 39, platform 20, services 11 against legacy `dev`).
- **Tooling**: the tests in `tools/tests` pass, including a round trip of the importer on throw-away
  repositories (first import, verification, catch-up sync, porting an open branch, tag push).
- **CI in Actions**: a full run (workflow dispatch, which builds all six core images) is green: 37 of
  37 jobs in 43 minutes, on a commit whose pipeline files are identical to today's `dev`. The image
  checks took ingestion 2.5 min, router 6.1, api 8.5, sandbox 10.4, training 22.9 and inference 40.4.
  The push runs on `dev` since then are green too. An earlier full run failed only on the inference
  image, which ran out of disk. Two things changed before the green run: the `free-disk-space` action
  went in, and the repository became public (its runners have a 145 GB disk and no separate `/mnt`,
  against 72 GB plus `/mnt` before). Which of the two fixed it is not known, so if the repository ever
  goes private again, look at that job first.
- **Release plan in Actions**: runs with the baseline and no tags. With synthetic commits it planned
  orm 1.21.1, common 1.0.0 (`feat!`), services 1.2.3 (a commit touching two packages), sdk 1.125.0,
  platform 1.49.3 and core 1.71.0 including the second version in `src/api/sandbox/pyproject.toml`.

**Not verified, and why.** The publishing paths (PyPI upload, image push, `sync-dev`, the platform
pin pull request, promotion) have never run: they are switched off, and the credentials, Apps and
trusted publishers they need do not exist. The pin tool and the released-package detection are
unit tested; the workflow steps around them are exercised by the first rehearsal. Repository
settings could not be written from the environment this was built in, so nothing in
`.github/settings/` had been applied or tested against the live API. Tags could not be pushed. That
was the state on that date: the tags were published afterwards (audit below) and the repository has
released from `main` since.

## Cutover runbook (kept for the record)

This is the plan as written before the cutover, not a list to run now. The rollback it describes
would need the archived legacy repositories to be brought back, which only a maintainer can decide.

**Before the day (any time)**

- A. Apply the settings: `python tools/github/apply_settings.py --repo <org>/projectdavid-monorepo`
  (dry run), then with `--apply`, as an organisation admin.
- B. Create the Apps, environments, variables and secrets listed in [RELEASING.md](RELEASING.md).
- C. On PyPI, add a trusted publisher to each of the five projects: this repository, workflow
  `release.yml`, environment `pypi-<package>`. Keep the legacy token publishing path alone.
- D. Rehearse (validation step 5).
- E. Merge the legacy feature branches you want to keep into the legacy `dev` (or drop them). Only
  `main` and `dev` are carried over: what reached the legacy `dev` before the freeze arrives with
  step 2, and unmerged work is reopened from `dev` here.

**On the day**

0. **Promote `dev` to `main`.** `main` has been frozen, so this is the first change to it. Open the pull
   request by hand (`gh pr create --base main --head dev --title "Promote dev to main"`; the automatic
   one stays off until `RELEASES_ENABLED` is set), review what it carries (everything done on `dev`
   since the import) and merge it with a **merge commit**.
1. **Freeze the legacy repositories**: stop merging into their `main` and `dev`. (A freeze is only
   needed for the minutes between steps 2 and 5; anything merged later is caught up again.)
2. **Catch up**, in a clone of this repository, on a branch so it goes through a pull request that
   is merged with a **merge commit**:
   ```bash
   git checkout -b cutover/catch-up main
   python tools/migration/import_history.py sync --workdir /tmp/cutover        # legacy main into main
   python tools/release/sync_manifest.py --write --bootstrap HEAD              # versions and baseline
   git add -A && git commit -m "chore: reset the release baseline after the catch-up import"
   ```
   then the same on `dev` (`import_history.py sync` merges legacy `dev` there). Without the
   `sync_manifest.py` step, legacy releases made since the first import would be released again.
   `main` here already carries the unreleased legacy `dev` commits of `services` (the same commit
   ids), so when legacy promotes them they merge as no-ops.
3. **Verify**: `python tools/migration/verify_import.py --workdir /tmp/cutover --require-current` on
   `main` and `dev`. It must pass and report that legacy has nothing newer.
4. **Push the tags**: `python tools/migration/import_history.py tags --workdir /tmp/cutover --push`
   (dry run without `--push`). It recreates the prefixed tags on the identical commits and pushes
   only those the remote lacks. The tag ruleset must allow the pushing account.
5. **Open legacy branches: normally nothing to do** (see E above). Only if a branch must keep its
   exact history,
   `python tools/migration/import_history.py port --branch core:feat/some-branch --into port/core-some-branch`
   makes one temporary branch to open a pull request into `dev` from; it is deleted when the pull
   request merges. Pull request numbers (`#123`) in imported commit messages and changelogs still
   refer to the legacy repository's numbering.
6. **Switch on**: set `RELEASES_ENABLED=true`; check that nothing unexpected is opened (the plan
   should match what you expect from the unreleased commits); then set `PUBLISH_ENABLED=true`.
7. **First release**: merge one release pull request (pick a package with a small change), watch
   its publishing job, and confirm the file on PyPI. Do core last: its release rebuilds images.
8. **Retire the legacy pipelines**: disable (do not delete) their release workflows, and add a
   notice to each legacy README that development moved. Update the `Homepage`, `Documentation` and
   `Changelog` URLs in the package metadata with the next ordinary release of each package. Remove
   the inert nested `.github/` folders and `.releaserc*` files from the package directories in the
   same change.

**Rollback.** Until step 6 nothing public changed: stop and the legacy repositories carry on.
After step 6, roll *forward* if you can. If you must go back, set both variables to `false`,
resume the legacy pipelines, and first align the legacy version with the highest version released
from here (PyPI never accepts a version twice). Never run both pipelines for one package.

## Decisions that were open when this was written

1. **`feat!` and `BREAKING CHANGE` release a major version here.** The legacy analyzers ignored `!`
   (so a `feat!:` released a minor). Keep (my recommendation), or add a rule to downgrade it.
   *Today: kept.*
2. **Platform pins as a `fix(platform):` pull request** so the platform releases itself after a core
   minor release. The legacy `chore(deps) [skip ci]` commit never triggered a platform release, so
   pins shipped 14 hours to 3.3 days late. Alternative: keep `chore(deps)` and release by hand.
   *Today: kept; the release candidate flow puts the pins into the candidate itself.*
3. **SDK TestPyPI prereleases and `dev-<sha8>` staging images** are not ported, so nothing publishes
   from `dev`. Nothing uses them any more: the step that pinned the images into the staging compose
   repository was removed from core's CI on 2026-12-04, no workflow I could read (core, SDK, the
   libraries, platform, the two portal repositories and web-infrastructure) deploys to a development
   server (the only server any of them deploys to is the portal's production VM), and outside the
   workflows the only traces of TestPyPI are an optional extra index in the `requirements.txt` of the
   SDK and of common. Say if you want them back (two jobs in `ci.yml`, a version helper and a `staging`
   environment), or tell me where a real development environment runs and I will add a deploy job
   for it.
4. **The documentation site** is not imported (phase 3). It is a Node app deployed through the web
   infrastructure repository.
5. **Who may bypass the rulesets** (the release App for `dev` and the tags is assumed) and whether to
   add `CODEOWNERS` and a security policy at the root.
6. **Root licence.** The six package licences are identical (PolyForm Noncommercial 1.0.0); the root
   `LICENSE` is a copy of that file. Remove or change it if that is not what you want.
7. **Core images from workspace sources.** Core's images still install the siblings from PyPI. Building
   them from this checkout would let a library change reach an image before the library is
   released. Not part of the move. *Today: CI tries the images with the packages of the checkout; a
   release publishes the packages first and installs what it published (RELEASING.md).*

## Not ported yet, and follow-ups

- Publishing from `dev` (SDK TestPyPI prereleases, `dev-<sha8>` images) and a development server (decision 3).
- The private portal monorepo (below).
- Dependabot for the pinned actions and the release-please lock file.
- Floors: CI now checks the libraries at the floors they declare for their sibling packages
  (`tools/ci/floors.py`), and `services` at the lowest versions of everything that it asks for. Many
  third-party dependencies of the other libraries (`pydantic`, `httpx`, `python-dotenv` and others)
  declare no lower bound at all, so no job resolves those at their lowest declared versions.
- *Done since:* Ruff's findings in Core (60 at the time of writing) are fixed. Ruff now reads every
  package, the tooling and the invariant suite whole, on a pull request and on a push alike, and a
  finding fails the job (`tools/tests/test_lint_baseline.py`).

## Findings along the way

As found on 2026-12-09; where one has changed since, it says so.

- **Builds will break on 2027-02-18.** Every package declares `license = { text = ... }` and, for sdk and
  platform, a `License ::` classifier; current setuptools warns that both stop working then.
- **Core's ingestion image pins old siblings**: its hashed requirement file had `projectdavid-orm==1.19.0`,
  `projectdavid-common==0.81.0` and `projectdavid-services==1.2.2` while the libraries were at 1.21.0,
  0.82.0 and 1.2.2. Changed since: no file of Core names a sibling's version by hand (RELEASING.md).
- **Services declares `projectdavid-common` and `fastapi` only in its unreleased legacy `dev` work**
  (on both branches here at the time). The registry carries the edge; where a branch lacks the
  declaration the registry check notes it and does not fail. That work has been released since.
- **Stale version constants**: sdk `_version.py` says 0.3.0, platform `__init__.py` said 1.3.0. The
  platform's has followed its releases since; the SDK's has not changed.
- The legacy platform repository has a committed `projectdavid_platform.egg-info`.

## The private monorepo

Same design for the private repositories: `projectdavid-portal` with `apps/backend` and
`apps/frontend`, imported with the same tool (`tools/migration/sources.json` is the only file that
differs), the same CI shape and release-please. It is not built because the two portal
repositories could not be read from the environment this was built in (the Claude GitHub App is
not installed on the organisation). The backend and frontend change together (18 of 20 feature or
fix commits within an hour of each other), which is the strongest case for merging them. Once access
is granted this is a few hours of work, not a redesign.


## Independent migration audit — 2026-12-09

The founder independently reproduced and verified the migration
using the existing migration tooling on Windows PowerShell 5.1.

### Verification results

| Component | Verified commits | Verified tags |
|---|---:|---:|
| ORM | 146 | 39 |
| Common | 568 | 162 |
| Services | 60 | 18 |
| SDK | 3229 | 468 |
| Platform | 465 | 90 |
| Core | 1753 | 164 |
| Total | 6221 | 941 |

- All six imported source trees passed integrity verification.
- No missing, duplicate or extraneous commits in the verified histories.
- All 941 historical tags were reconstructed and independently verified.
- No existing branch history was rewritten.
- No modifications to the migration tooling were required.

### Historical tag publication

Publication uses atomic batches of 50 tags without force pushing.

- Verified local tags: 941.
- Published remote tags: 200.
- Outstanding tags: 741.

GitHub push protection intercepted a historical Hugging Face
credential inherited from the legacy Core repository.

### Security remediation

- Four historical commits contained one unique credential.
- 72 historical tags contain the identified affected ancestry.
- Hugging Face credential revocation API returned HTTP 202.
- No credential values were printed or recorded in the audit.
- Repository-wide push protection was not disabled.

HTTP 202 confirms acceptance of the revocation request.

### Outstanding acceptance criteria

- Resolve the specific GitHub push-protection finding.
- Establish revocation status of the historical migration database credential.
- Complete publication of the remaining historical tags.
- Verify exact local and remote tag reference equality.
- Verify release automation remained inactive during restoration.

The historical migration integrity audit has passed.
Remote tag publication remains partially complete.


### Historical release restoration — final outcome

Completed 9 December 2026.

- All 941 historical release tags successfully published.
- 72 unpublished Core tags surgically sanitised to remove the
  historical integration test environment file.
- All 72 release snapshots verified against their originals,
  excluding the deliberately removed credential-bearing file.
- All 890 non-target references preserved.
- Existing published branches and tags left unchanged.
- Historical Hugging Face token rejected with HTTP 401.
- Historical database credential rejected by current production MySQL.
- Gitleaks findings reduced from 14 to zero.
- Remote tag object identities verified against the sanitised repository.
- No force pushes or push protection exemptions.

#### Audit limitations

- Sanitised commits and affected tag object identities necessarily changed.
- Gitleaks reported 347 scanned commits against 366 unpublished commits.
- Intermediate commit topology verification was not independently confirmed.
- Other historical external provider credential revocations remain unverified.
- Previously published database credential history remains unchanged.
