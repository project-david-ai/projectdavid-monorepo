# Releasing

Releases use [release-please](https://github.com/googleapis/release-please) in manifest mode.
Each package has its own version, changelog and tag (`orm-v1.21.1`). Releases are cut from
`main`; nothing publishes from `dev`. Which jobs may run is decided by repository variables
([The switches](#the-switches)), whose values are not recorded in the repository.

## How a release happens

There are two flows, chosen by `AUTONOMOUS_RELEASES_ENABLED`. In both, work lands on `dev` through
pull requests with conventional commit messages, and a person merges the pull request that leads to
a publication: no job merges anything into `main`.

### Release candidates (`AUTONOMOUS_RELEASES_ENABLED` is `true`)

1. After CI passes on `dev` (or after the Release run of the current `main` succeeds), the
   `prepare-candidate` job of `promote.yml` builds one release candidate: the `dev` commit plus the
   versions and changelogs that release-please computes (`tools/release/prepare_release.cjs`) and,
   when Core is released, the platform's Compose files pinned to the new Core minor
   (`tools/release/reconcile_platform.py`), which releases the platform too. The job pushes it as
   `release-candidate/<dev commit>`, opens the pull request into `main`, requests a review from the
   maintainer named by `PROMOTION_REVIEWER` in the workflow and closes the older candidates that the
   new one contains, so one stays open.
2. The maintainer reviews the engineering changes and the release metadata together and merges the
   pull request with a merge commit.
3. The push to `main` runs `release.yml`. `plan` reads which versions the approved commit raises
   (`tools/release/approved_release.py`), and `release` creates tags and GitHub releases for those
   versions only. Then:
   - **core**: `core-images` rebuilds and pushes the images that changed since the previous Core
     release, `core-retag` re-tags the unchanged ones from that release's version, and
     `core-verified` checks that each of the seven repositories has the same digest under the exact
     and the minor tag and keeps that record (`core-deploy-manifest`);
   - **libraries** (orm, common, services, sdk, platform): `publish-python` builds each tag with
     `tools/ci/build_check.py`, uploads it to PyPI and checks that the files are there. When Core is
     released in the same run, it waits for `core-verified`, so the platform is not published before
     the images it pins;
   - `sync-dev` merges `main` back into `dev`, and `release-gate` fails the run if anything that was
     planned did not happen.

### Release pull requests (`AUTONOMOUS_RELEASES_ENABLED` is not `true`)

1. After a push to `dev`, the `create-pr` job of `promote.yml` opens (or keeps) a
   "Promote dev to main" pull request; a maintainer reviews and merges it.
2. On every push to `main`, release-please looks at the commits since each package's last release
   and opens or updates **one release pull request per package that has releasable changes**
   (`chore(main): release orm 1.21.1`). It holds the version bump in `pyproject.toml` and the
   changelog entry.
3. A person merges the release pull request. That push to `main` makes the `release` job create the
   package's tag and GitHub release, and the jobs that follow publish: `publish-python` for a
   library; for core, `core-images`, `core-retag` (which re-tags the unchanged images from
   `:latest`) and `pin-platform`, which opens a pull request into `dev` that points the platform's
   Compose files at the new minor tag.
4. `sync-dev` merges `main` back into `dev`, because release commits only land on `main`.

Which package a commit belongs to is decided by the files it touches, not by its scope. A commit
that touches `packages/orm` and `packages/services` releases both.

## Branches

Only `main` and `dev` are permanent. The release jobs create short-lived branches because a pull
request needs one: `release-candidate/<dev commit>` for a release candidate,
`release-please--branches--main--components--<package>` for each release pull request,
`chore/pin-core-images-<minor>` for the platform pin, and `sync/main-into-dev-<sha>` only if the
`dev` ruleset refuses the direct push of `sync-dev`. `.github/settings/repository.json` has the
repository delete a branch when its pull request is merged.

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
| Trigger | every push to `main` releases | a reviewed pull request releases (a release candidate, or a release pull request) |
| `feat!:` | the `!` is ignored (minor) | major |
| Tags | `v1.2.3` | `orm-v1.2.3` (imported legacy tags were renamed the same way) |
| Release commit | `chore(release): X [skip ci]` pushed by the App | the merge commit of the reviewed pull request |
| Changelog | written by semantic-release | written by release-please into the same `CHANGELOG.md` files |
| Platform pins after a core release | pushed to the platform's `main` with a personal access token, `chore(deps)` | part of the release candidate, or a `fix(platform): pin core images to :X.Y` pull request, so the platform releases itself instead of waiting for someone to write a `fix(platform):` commit |
| PyPI credentials | one token per repository | trusted publishing (or one token per `pypi-<package>` environment) |
| SDK TestPyPI dev prereleases, `dev-<sha>` staging images | built on `dev` | **not ported**: nothing uses them any more, so nothing publishes from `dev` (MIGRATION.md, decision 3) |
| Recovery workflows (re-publish an existing tag) | `workflow_dispatch` with a tag | re-run the failed job ([If something goes wrong](#if-something-goes-wrong)) |

`packages/sdk/src/projectdavid/_version.py` still says `SDK_VERSION = "0.3.0"`; no release
rewrites it. release-please rewrites `__version__` in `__init__.py` files, so the platform's
follows its releases.

## The switches

They are repository variables (Settings, Secrets and variables, Actions, Variables). People who
administer the repository set them; a coding agent never changes one (AGENTS.md).

| Variable | What `true` allows |
|---|---|
| `PROMOTIONS_ENABLED` | `promote.yml` proposes `dev` to `main` |
| `RELEASES_ENABLED` | release pull requests, tags, GitHub releases, platform pin pull requests and the `main` to `dev` sync: writes to this repository |
| `PUBLISH_ENABLED` | uploads to PyPI and image pushes to Docker Hub (the publish jobs also need `RELEASES_ENABLED`) |
| `AUTONOMOUS_RELEASES_ENABLED` | the release candidate flow instead of release pull requests. Preparing a candidate needs all four variables; publishing a merged one needs `RELEASES_ENABLED` and `PUBLISH_ENABLED` |

A fifth variable, `CORE_DEPLOY_ENABLED`, is about deployment, not about releasing
([Deployment](#deployment)).

`tools/ci/check_publish_guards.py` runs on every pull request and fails if a job that writes
(token minting, `git push`, `gh pr create`, PyPI upload, `docker push` and so on) is missing its
switch or a protected `environment:`, or if a workflow that runs on pull requests contains one.

**Without a registry.** In the release pull request flow, with `RELEASES_ENABLED` set and
`PUBLISH_ENABLED` unset, release pull requests, tags, GitHub releases, pin pull requests and the
sync run against this repository and the publish jobs are skipped.

### Dry-run plan

Actions, Release, Run workflow, with `target_branch` set to the branch to plan for (the run itself
must use a branch that contains the workflow). The summary lists the release pull requests that
would be opened, with versions and changelog entries. It reads only.

## What the workflows use

| Environment | Holds | Used by |
|---|---|---|
| `release` | variable `RELEASE_APP_ID`, secret `RELEASE_APP_PRIVATE_KEY`: a GitHub App with contents, issues and pull requests write on this repository, allowed to bypass the `dev` branch ruleset and the tag ruleset | `release`, `pin-platform`, `sync-dev`, `prepare-candidate` |
| `automation` | variable `AUTOMATION_APP_ID`, secret `AUTOMATION_APP_PRIVATE_KEY`: an App with pull requests write | `create-pr` in `promote.yml` |
| `pypi-orm`, `pypi-common`, `pypi-services`, `pypi-sdk`, `pypi-platform` | optionally secret `PYPI_API_TOKEN` scoped to that project | `publish-python` |
| `dockerhub-production` | variable `DOCKERHUB_USERNAME`, secret `DOCKERHUB_TOKEN` | `core-images`, `core-retag` |

`core-verified` and Core's image builds in CI also read `DOCKERHUB_CI_USERNAME` and
`DOCKERHUB_CI_TOKEN`, a pull-only account.

Environments should allow deployments from `main` only and, for the `pypi-*` and `dockerhub-*`
ones, require a reviewer (`.github/settings/`). PyPI trusted publishing is preferred over tokens:
on each project's PyPI page add a publisher for this repository, workflow `release.yml` and the
matching environment name; `publish-python` already requests `id-token: write`. If
`PYPI_API_TOKEN` is set it is used instead.

## Core images

Image repositories and tags: `X.Y.Z`, `X.Y`, `X`, `latest` and `sha-<7 chars>` for
`projectdavid-core-api`, `-sandbox`, `-training-api`, `-training-worker`, `-inference-worker`,
`-router` and `-ingestion-worker` under `thanosprime/`. Which images are rebuilt comes from
`tools/ci/core_components.json` applied to the diff between the previous `core-v*` tag and the new
one; the rest are re-tagged (`docker buildx imagetools create`). The platform pin rules are in
`tools/release/pin_core_images.py` (unit tested): the Compose files follow the rolling minor tag, a
patch release changes nothing, and nothing moves until the base Compose files provision the
`ingestion-worker` service.

## Deployment

`deploy-core.yml` runs after a Release run on `main`, or by hand for one, when
`CORE_DEPLOY_ENABLED` is `true`, in the `core-production` environment. It deploys a Core release by
the image digests that `core-verified` recorded, so only a release of the candidate flow can be
deployed this way. The workflow and `tools/deploy/` say what it does. Before it changes anything, it
reports what the sandbox's container boundary lacks on the host (`Sandbox boundary: …` in the log);
it goes on either way.

## If something goes wrong

- **A publish job failed**: re-run it from the Actions tab. The tag exists, the build is
  rebuilt from the tag, and PyPI uploads skip files that are already there. In the release
  candidate flow the publishing jobs refuse to run once `main` has moved past the release's commit.
- **A release candidate is wrong**: close it and fix `dev`; the next successful CI run on `dev`
  prepares a new one. A candidate branch is never rewritten.
- **A release pull request is wrong**: close it, fix the commit history or add a `Release-As:`
  footer to a commit, and release-please rebuilds it on the next push to `main`.
- **Two release pull requests conflict on the manifest**: merge them one at a time; release-please
  updates the other on its next run.
