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
   versions and changelogs that release-please computes (`tools/release/prepare_release.cjs`), what
   a release of one of our packages brings about ([Our own packages](#our-own-packages)) and,
   when Core is released, the platform's Compose files pinned to the new Core minor
   (`tools/release/reconcile_platform.py`), which releases the platform too. The job pushes it as
   `release-candidate/<dev commit>`, opens the pull request into `main`, requests a review from the
   maintainer named by `PROMOTION_REVIEWER` in the workflow and closes the older candidates that the
   new one contains, so one stays open.
2. The maintainer reviews the engineering changes and the release metadata together and merges the
   pull request with a merge commit.
3. The push to `main` runs `release.yml`. `plan` reads which versions the approved commit raises
   (`tools/release/approved_release.py`), and `release` creates tags and GitHub releases for those
   versions only. Then each step takes what the one before it published:
   1. `publish-libraries` uploads orm, common, services and sdk to PyPI, as far as they are released:
      `tools/ci/build_check.py` builds the tag, a package waits for the siblings that it asks for,
      and PyPI has to serve the file that was built;
   2. `core-packages` looks up the wheels that the images contain, compares each with the source of
      this commit and writes the lists with their hashes (`tools/release/siblings.py`);
   3. `core-images` rebuilds the images that changed since the previous Core release and pushes them
      under the commit's tag alone (`sha-<7 chars>`);
   4. `core-started` pulls each of them by its digest, compares its packages with the list and starts
      its service, the API with an empty database that it migrates (`tools/release/start_image.py`);
   5. `core-retag` gives the images that started, and the unchanged ones of the previous release, the
      tags of the version, and `core-verified` checks that each of the seven repositories has the
      same digest under the exact and the minor tag, that a changed image is the one that started,
      and keeps that record (`core-deploy-manifest`);
   6. `publish-platform` uploads the platform, whose Compose files name those images;
   7. `sync-dev` merges `main` back into `dev`, and `release-gate` fails the run if anything that was
      planned did not happen.

   A person approves the environments in that order: first PyPI's for the libraries, then Docker
   Hub's for the images, once more for their tags, and last PyPI's for the platform.

### Release pull requests (`AUTONOMOUS_RELEASES_ENABLED` is not `true`)

1. After a push to `dev`, the `create-pr` job of `promote.yml` opens (or keeps) a
   "Promote dev to main" pull request; a maintainer reviews and merges it.
2. On every push to `main`, release-please looks at the commits since each package's last release
   and opens or updates **one release pull request per package that has releasable changes**
   (`chore(main): release orm 1.21.1`). It holds the version bump in `pyproject.toml` and the
   changelog entry.
3. A person merges the release pull request. That push to `main` makes the `release` job create the
   package's tag and GitHub release, and the jobs that follow publish, in the order above;
   `core-retag` takes the unchanged images from `:latest`, and `pin-platform` opens a pull request
   into `dev` that points the platform's Compose files at the new minor tag. This flow knows nothing
   of [our own packages](#our-own-packages): release a library first, and Core after it.
4. `sync-dev` merges `main` back into `dev`, because release commits only land on `main`.

Which package a commit belongs to is decided by the files it touches, not by its scope. A commit
that touches `packages/orm` and `packages/services` releases both.

## Our own packages

Core's images contain orm, common, services and sdk, and these ask for each other. A release
candidate carries a new version of one of them everywhere it belongs
(`tools/release/propagate_internal.py`), so nobody edits one by hand:

- a package that an image contains and whose code moved since its last release is released as well,
  whatever its commits were called: an image can only contain what was published;
- a library that is released asks for its siblings at the versions of the same candidate, with which
  CI tested it. Another library is not released for that: its older release allows the newer sibling;
- Core is released with the packages that its images contain, and its changelog names them. Its
  lists (`apps/core/docker/siblings/*.txt`) and the lowest versions in its metadata follow. It is also
  released when one of the platform's files moved that its API's image brings to a deployment
  (`carries` in `tools/ci/core_components.json`): production gets those from Core ([Deployment](#deployment)).

The same commit always gives the same plan, and a plan that is completed twice stays as it is. It
stops on what it cannot carry on: a requirement on one of ours without a lowest version, or a release
without its tag. A release stops on a wheel on PyPI that is not the source of its commit. Which images
are rebuilt follows from what they contain (`siblings` in `tools/ci/core_components.json`): a release
of the SDK rebuilds the API's and the sandbox's, not the router's.

A list that lags behind the manifest is no fault: CI and a release write their own. To bring the
committed ones up to date by hand, run `python tools/release/siblings.py pins --write`.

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
([Deployment](#deployment)). So is `CORE_ALERT_TOPIC_ARN`, which names an SNS topic that hears of a
deployment that failed; without it only the run on GitHub says so.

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
| `pypi-orm`, `pypi-common`, `pypi-services`, `pypi-sdk`, `pypi-platform` | optionally secret `PYPI_API_TOKEN` scoped to that project | `publish-libraries`, `publish-platform` |
| `dockerhub-production` | variable `DOCKERHUB_USERNAME`, secret `DOCKERHUB_TOKEN` | `core-images`, `core-retag` |

`core-started`, `core-verified` and Core's image builds in CI also read `DOCKERHUB_CI_USERNAME` and
`DOCKERHUB_CI_TOKEN`, a pull-only account.

Environments should allow deployments from `main` only and, for the `pypi-*` and `dockerhub-*`
ones, require a reviewer (`.github/settings/`). PyPI trusted publishing is preferred over tokens:
on each project's PyPI page add a publisher for this repository, workflow `release.yml` and the
matching environment name; both publishing jobs already request `id-token: write`. If
`PYPI_API_TOKEN` is set it is used instead.

## Core images

Image repositories and tags: `X.Y.Z`, `X.Y`, `X`, `latest` and `sha-<7 chars>` for
`projectdavid-core-api`, `-sandbox`, `-training-api`, `-training-worker`, `-inference-worker`,
`-router` and `-ingestion-worker` under `thanosprime/`. Which images are rebuilt comes from
`tools/ci/core_components.json` applied to the diff between the previous `core-v*` tag and the new
one, and to the packages that an image contains; the rest are re-tagged (`docker buildx imagetools
create`). An image that was pushed but did not start has its `sha-` tag and no other. The platform pin
rules are in
`tools/release/pin_core_images.py` (unit tested): the Compose files follow the rolling minor tag, a
patch release changes nothing, and nothing moves until the base Compose files provision the
`ingestion-worker` service.

## Deployment

`deploy-core.yml` runs after a Release run on `main`, or by hand for one, when
`CORE_DEPLOY_ENABLED` is `true`, in the `core-production` environment. It deploys a Core release by
the image digests that `core-verified` recorded, so only a release of the candidate flow can be
deployed this way. On the host it runs the installed copy of `tools/deploy/core-production.py` through
Systems Manager. The summary of the run says what was deployed: the version and its commit, each image by
its digest, the services that were started again, the migration, and why it failed if it did.

A deployment goes this way:

1. **It looks ahead** and changes nothing: the configuration, the running images, the free space, the new
   images, the migrations, the definitions of other services. What it is not allowed to do it refuses here.
   It also reports what the sandbox's container boundary lacks on the host (`Sandbox boundary: …` in the
   log) and goes on either way.
2. **It asks as a customer**, with the new release's own check, of the release that still runs. When the
   answer is wrong already, the deployment would prove nothing, so it ends here.
3. **It waits for work in flight**: Runs, requests and documents that somebody waits for now.
4. **It changes the host**: the database first, then each service, the proxy last.
5. **It proves the release**: the containers are ready and stay up, the API reaches its stores, the security
   headers are there, and the public address answers what a customer asks (a Run whose model works with the
   code interpreter and makes a file).
6. **It goes back** when one of these fails, or when it is told to stop: the files, the images and the
   containers of before. The run fails and says why.

Steps 2 and 3, migrations, and the definitions of other services are for a host that allows them, in a
file of its own. A host without that file exchanges the images of Core's services and checks that they
are ready, and refuses a release with a migration.

### What a host allows

`/etc/projectdavid/core-deployment.json` belongs to the user that deploys (root), and nobody else may
write to it:

```json
{
  "migrate": true,
  "platform_services": ["nginx", "otel-collector"],
  "quiet_seconds": 600,
  "acceptance": {
    "address": "https://api.example.com",
    "key_file": "/etc/projectdavid/acceptance-key",
    "model": "projectdavid/kimi-k3.1"
  }
}
```

| Setting | Without it | Meaning |
|---|---|---|
| `migrate` | `false` | Bring the database to the release's head. |
| `platform_services` | none | The services for which the host takes what the release's platform package says and the host's own compose file does not: a limit, a label, a setting, and the files that they mount, where the host has a shipped one. They go into `.projectdavid-reconciled.yml`, as `pdavid` writes it. What the operator wrote stays. `db`, `qdrant` and `redis` cannot be named. |
| `quiet_seconds` | `600` | How long to wait for work in flight. What is still there then is cut off, as by any restart. |
| `acceptance` | not asked | The public address, the file with an API key, and the model of the customer's question. |

The key is that of an ordinary account that is made for this, with a small balance: each deployment asks
twice, and the account pays as any other does. The file belongs to root with the mode `0600`. The key is
never an argument of a command and never in a log.

### A migration

A release with a migration is tried on a copy of the database first, in a container of its own. The
deployment goes on only if the release before could work with the result: tables, columns and indexes may
be added, nothing else may change, and no released migration may differ from the one that ran. Then it
stops what writes to the database, copies all of it to the record of the deployment, closed to everybody
else, and migrates.

Any other migration needs a person who has read it and chosen the time:

```text
sudo python3 /usr/local/lib/projectdavid/core-production.py --version X.Y.Z \
    --api sha256:… --router sha256:… --sandbox sha256:… --ingestion-worker sha256:… --apply --one-way
```

The digests stand in the log of the release's job "Verify Core images before dependent publication". A
deployment that fails behind such a migration does not go back by itself. It stops, says so, and waits for
[a person](#when-a-deployment-needs-a-person).

A released migration is never edited, not even its imports: Ruff leaves unused ones alone there, and
`tools/tests/test_core_deployment.py` fails as soon as one of the files has changed.

### Setting a host up

1. Install the script, and again whenever it has changed:
   `sudo install -D -m 0644 tools/deploy/core-production.py /usr/local/lib/projectdavid/core-production.py`.
2. Make the account for the acceptance, give it a balance, and write its key to the key's file.
3. Write the settings above.
4. Run the command above without `--apply` and without `--one-way`, with the version that runs now. It
   changes nothing and prints which definitions it would take and which it leaves to you, asks as a customer,
   and says `Preflight passed`.
5. Let the workflow's role read `ssm:DescribeInstanceInformation`, and send to the topic for failures if there
   is one (`tools/deploy/core-iam-policy.json`).

Services that the host does not take definitions for stay as their operator left them. To bring `db`, `qdrant`
and `redis` up to date, recreate them by hand in a quiet moment.

### When a deployment needs a person

Each deployment leaves a record on the host, `/var/lib/projectdavid-core-deploy/deployment-…`: the files of
before, what it did and why it ended in `state.json`, the last lines of the services that it took back, and the copy
of the database. The records of the last ten deployments stay, a copy of the database for 30 days at the most.

- **`rolled back`**: the release before runs again. Nothing is left to do on the host. After a migration its
  tables and columns stay, and the release before works with them.
- **`needs a person`**, or **`applying`** when the deployment was killed: the next one refuses to begin. Go
  back to before it with the script itself:

  ```text
  sudo python3 /usr/local/lib/projectdavid/core-production.py --recover latest
  ```

  It checks everything that it needs before it changes anything. Where the release before cannot work with the
  database it says so. Then either repair the release and go on, or go back with the database too:

  ```text
  sudo python3 /usr/local/lib/projectdavid/core-production.py --recover latest --restore-database
  ```

  What was written since the migration is lost to the service and kept in a file of the record. What people
  deleted since is deleted again ([Restoring a backup](apps/core/docs/restoring-a-backup.md)).
- **You brought the host in order by other means**: rename the record's folder, for example to
  `settled-…`, and the next deployment begins.
- **The release that runs does not answer the customer's question**, so that no repair of it can be deployed:
  take `acceptance` out of the settings for that deployment, and put it back afterwards.

## If something goes wrong

- **A publish job failed**: re-run it from the Actions tab. The tag exists, the build is
  rebuilt from the tag (the same commit gives the same wheel), and PyPI uploads skip files that are
  already there. In the release candidate flow the publishing jobs refuse to run once `main` has
  moved past the release's commit.
- **A library waits for another one** and gives up after half an hour: approve the other one's
  environment and re-run the job.
- **`core-packages` says that a wheel is not the source of this commit**: a change of that package
  was merged without a release of it. Production keeps its images. Merge a `fix:` commit that touches
  the package, and go on as below.
- **`core-started` failed**: nobody got that image, because its version has no tag yet. The job shows
  the log of the service. Repair it on `dev`, and go on as below.
- **Running the jobs again does not help**, because the fault is in the released commit: no candidate
  is prepared while the last Release run of `main` has failed.
  1. Merge the repair into `dev`.
  2. Open one pull request into `main` by hand, from a branch of `dev` with `main` merged into it, and
     without edits of versions or changelogs. Its `Repository checks` stay red, because it is no
     candidate, and the ruleset of `main` demands them. The owner of the repository decides on that
     exception: switch the ruleset off in the settings, merge with a merge commit, and switch it on
     again at once.
  3. Its Release run publishes nothing and succeeds, and `sync-dev` makes `dev` equal to `main`. No
     candidate is prepared before `dev` is ahead again, so merge one more change into `dev`. It holds a
     `fix:` commit for each package whose version in `.release-please-manifest.json` is not on PyPI,
     with a change in that package's folder: a version that never went out is passed over, and nothing
     else gives the package a new one.
     - After a stop at the images that is the platform. Without it, whoever installs it keeps the
       images of the release before.
     - After a stop at a library it is also every package that waited for that one. Without them
       `core-packages` stops the next release as well.
  4. The next candidate carries the repair and these packages in new versions.
     `tools/release/tagged_images.py` finds the last release whose images have their version, and every
     image that changed since then is built.
- **A release candidate is wrong**: close it and fix `dev`; the next successful CI run on `dev`
  prepares a new one. A candidate branch is never rewritten.
- **A release pull request is wrong**: close it, fix the commit history or add a `Release-As:`
  footer to a commit, and release-please rebuilds it on the next push to `main`.
- **Two release pull requests conflict on the manifest**: merge them one at a time; release-please
  updates the other on its next run.
