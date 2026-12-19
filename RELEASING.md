# Releasing

Releases use [release-please](https://github.com/googleapis/release-please) in manifest mode.
Each package has its own release pull request, version, changelog and tag. Until cutover the only
thing that runs is a dry-run plan; every job that writes anywhere is switched off (see
[The two switches](#the-two-switches)).

## How a release happens

1. Work lands on `dev` through pull requests, with conventional commit messages.
2. "Promote dev to main" moves verified work to `main`. Each new release candidate requests a
   review from the maintainer named by `PROMOTION_REVIEWER` in `.github/workflows/promote.yml`
   and closes the older candidates whose source dev commit it contains, so one stays open.
3. On every push to `main`, release-please looks at the commits since each package's last release
   and opens or updates **one release pull request per package that has releasable changes**
   (`chore(main): release orm 1.21.1`). It holds the version bump in `pyproject.toml` and the
   changelog entry.
4. A person merges the release pull request. That push to `main` makes the `release` job create the
   package's tag (`orm-v1.21.1`) and its GitHub release, and the jobs that follow publish:
   - **libraries** (orm, common, services, sdk, platform): `publish-python` builds the tag with
     `tools/ci/build_check.py`, checks it, and uploads to PyPI with `skip-existing`;
   - **core**: `core-images` rebuilds and pushes the images that changed since the previous core
     release, `core-retag` re-tags the unchanged ones from `:latest`, and `pin-platform` opens a
     pull request that points the platform's Compose files at the new minor tag;
   - `sync-dev` merges `main` back into `dev`, because release commits only land on `main`.

Which package a commit belongs to is decided by the files it touches, not by its scope. A commit
that touches `packages/orm` and `packages/services` releases both.

## Branches

Only `main` and `dev` are permanent. The release jobs create short-lived branches because a pull
request needs one: `release-please--branches--main--components--<package>` for each release pull
request, `chore/pin-core-images-<minor>` for the platform pin, and `sync/main-into-dev-<sha>` only if
the `dev` ruleset refuses the direct push of `sync-dev`. The repository deletes each one when its pull
request is merged (`.github/settings/repository.json`).

Until the cutover `main` does not move at all. Coding and testing happen on `dev`; the cutover
promotes `dev` to `main`, and from then on `main` is what releases to production.

## Commit messages

| Commit | Effect on the package it touches |
|---|---|
| `fix:`, `perf:`, `revert:` | patch release |
| `feat:` | minor release |
| `feat!:`, `fix!:` (any type with `!`), or a `BREAKING CHANGE:` footer | **major** release |
| `docs:`, `refactor:`, `build:`, `ci:`, `test:`, `chore:` | no release on their own (`docs:` entries do appear in the notes of the next release, the others stay hidden) |

Probed on 2026-12-09 with synthetic commits against this configuration: `perf` and `revert`
released a patch, `refactor`, `build` and `chore` released nothing, `feat!` and `fix!` released a
major.

### What differs from the legacy pipelines

| | Legacy (semantic-release per repository) | Here |
|---|---|---|
| Trigger | every push to `main` releases | a merged release pull request releases |
| `feat!:` | the `!` is ignored (minor) | major |
| Tags | `v1.2.3` | `orm-v1.2.3` (imported legacy tags were renamed the same way) |
| Release commit | `chore(release): X [skip ci]` pushed by the App | the merge commit of the release pull request |
| Changelog | written by semantic-release | written by release-please into the same `CHANGELOG.md` files |
| Platform pins after a core release | pushed to the platform's `main` with a personal access token, `chore(deps)` | pull request `fix(platform): pin core images to :X.Y`, so the platform releases itself instead of waiting for someone to write a `fix(platform):` commit |
| PyPI credentials | one token per repository | trusted publishing (or one token per `pypi-<package>` environment) |
| SDK TestPyPI dev prereleases, `dev-<sha>` staging images | built on `dev` | **not ported**: nothing uses them any more, so nothing publishes from `dev` (MIGRATION.md, decision 3) |
| Recovery workflows (re-publish an existing tag) | `workflow_dispatch` with a tag | re-run the failed job; uploads use `skip-existing`, so it is idempotent |

Two version constants are stale in the legacy code and stay as they are, except where noted:
`packages/sdk/src/projectdavid/_version.py` says `SDK_VERSION = "0.3.0"` and
`packages/platform/projectdavid_platform/__init__.py` says `__version__ = "1.3.0"`. release-please
rewrites `__version__` in `__init__.py` files, so the platform one becomes correct at its first
release here; the SDK constant is untouched.

## The two switches

Both are repository variables (Settings, Secrets and variables, Actions, Variables). Both are
**unset**, so every job below `plan` is skipped.

| Variable | Turns on | Reaches |
|---|---|---|
| `RELEASES_ENABLED = true` | release pull requests, tags, GitHub releases, platform pin pull requests, main to dev sync, the dev to main promotion pull request | this repository only |
| `PUBLISH_ENABLED = true` | uploads to PyPI, image pushes to Docker Hub (also needs `RELEASES_ENABLED`) | package registries |

`tools/ci/check_publish_guards.py` runs on every pull request and fails if a job that writes
(token minting, `git push`, `gh pr create`, PyPI upload, `docker push` and so on) is missing its
switch or a protected `environment:`, or if a workflow that runs on pull requests contains one.

### Rehearse without touching a registry

Set only `RELEASES_ENABLED`. Release pull requests, tags, GitHub releases, pin pull requests and the
sync run against this repository; the publish jobs are skipped because `PUBLISH_ENABLED` is unset.
You need the release App and its environment below, and nothing else.

### Dry-run plan

Actions, Release, Run workflow, with `target_branch` set to the branch to plan for (the run itself
must use a branch that contains the workflow). The summary lists the release pull requests that
would be opened, with versions and changelog entries. It reads only.

## What has to exist before the switches go on

| Environment | Holds | Used by |
|---|---|---|
| `release` | variable `RELEASE_APP_ID`, secret `RELEASE_APP_PRIVATE_KEY`: a GitHub App with contents, issues and pull requests write on this repository, allowed to bypass the `dev` branch ruleset and the tag ruleset | `release`, `pin-platform`, `sync-dev` |
| `automation` | variable `AUTOMATION_APP_ID`, secret `AUTOMATION_APP_PRIVATE_KEY`: an App with pull requests write | `promote.yml` |
| `pypi-orm`, `pypi-common`, `pypi-services`, `pypi-sdk`, `pypi-platform` | optionally secret `PYPI_API_TOKEN` scoped to that project | `publish-python` |
| `dockerhub-production` | variable `DOCKERHUB_USERNAME`, secret `DOCKERHUB_TOKEN` | `core-images`, `core-retag` |

Environments should allow deployments from `main` only and, for the `pypi-*` and `dockerhub-*`
ones, require a reviewer. PyPI trusted publishing is preferred over tokens: on each project's
PyPI page add a publisher for this repository, workflow `release.yml` and the matching environment
name; `publish-python` already requests `id-token: write`. If `PYPI_API_TOKEN` is set it is used
instead.

## Core images

Image repositories and tags are as before: `X.Y.Z`, `X.Y`, `X`, `latest` and `sha-<7 chars>`
for `projectdavid-core-api`, `-sandbox`, `-training-api`, `-training-worker`,
`-inference-worker`, `-router` and `-ingestion-worker` under `thanosprime/`. Which images are
rebuilt comes from `tools/ci/core_components.json` applied to the diff between the previous
`core-v*` tag and the new one; the rest are re-tagged from `:latest` (`docker buildx imagetools
create`), as the legacy workflow did. The platform pin rules are in
`tools/release/pin_core_images.py` (unit tested): the Compose files follow the rolling minor tag, a
patch release changes nothing, and nothing moves until the base Compose files provision the
`ingestion-worker` service.

## If something goes wrong

- **A publish job failed**: re-run it from the Actions tab. The tag exists, the build is
  rebuilt from the tag, and PyPI uploads skip files that are already there.
- **A release pull request is wrong**: close it, fix the commit history or add a `Release-As:`
  footer to a commit, and release-please rebuilds it on the next push to `main`.
- **Two release pull requests conflict on the manifest**: merge them one at a time; release-please
  updates the other on its next run.
- **Legacy released something in the meantime** (before cutover): run the catch-up import, then
  `python tools/release/sync_manifest.py --write --bootstrap HEAD` and commit the result. Skipping
  this releases the same work a second time.
