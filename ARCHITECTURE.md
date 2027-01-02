# Architecture

How the repository is built and why. Operational detail for releases is in
[RELEASING.md](RELEASING.md), the move from the legacy repositories is in
[MIGRATION.md](MIGRATION.md).

## Why one repository, and why only these packages

The analysis that led here (coupling measured from commit times, 10 November to 6 December)
found that the libraries and the core application change together: within an hour of an SDK
feature or fix there was a core one in 9 of 14 cases, within an hour of a core one an ORM one in
20 of 61, and for the portal backend and frontend 18 of 20 (day-shifted controls stayed far lower). One pull request per change in one repository replaces a stack
of dependent pull requests in several, and one CI run can test a library together with everything
that uses it.

What stays outside: the portal (private, so it gets a private monorepo), the landing page, the web
infrastructure and the documentation site (deployed on its own, a later decision).

## Layout

`packages/` holds the libraries that go to PyPI, `apps/` holds things that are deployed.
`apps/core` was `services/core` in the first plan and was renamed so it cannot be confused with
`packages/services`.

| Package | Needs (siblings) |
|---|---|
| orm | none |
| common | orm |
| services | orm, common |
| sdk | common |
| core | orm, common, services, sdk |
| platform | none, but it pins core's image tags (see RELEASING.md) |

Edges are the ones declared in the `pyproject.toml` files and requirement files, and
`tools/ci/check_registry.py` fails when a declared one is missing from the registry.

## The registry

`tools/ci/packages.json` is the one place that lists packages, their directory, kind, sibling
dependencies, Python versions and the lint and test commands. CI, the release helpers and the
checks all read it. `tools/ci/check_registry.py` fails a pull request when the registry, the
`pyproject.toml` files, `release-please-config.json` and the manifest disagree, because a stale
entry would silently skip a job.

## CI: what runs for a change

`ci.yml` starts with `changes`, which diffs the pull request (or the pushed commits) and calls
`tools/ci/changes.py`:

1. A package is *directly* changed when a file under its directory changed.
2. Every package that depends on it, directly or not, is *impacted* too: a change in
   `packages/orm` runs common, services, sdk and core.
3. A change to the CI tooling itself (`ci.yml`, `_core.yml`, `.github/actions/**`, `tools/ci/**`) impacts everything.
4. If the base commit is unknown (first push of a branch, a manual run) everything runs.

Impacted libraries get lint, a test matrix over their Python versions, a build check (sdist and
wheel, `twine check --strict`, nothing uploaded) and a floor check: `tools/ci/floors.py` installs
each shared package at the floor that the library declares and imports every module of the library,
so an upgrade of one package alone cannot pass pip and fail at import. Impacted core gets `_core.yml`: lint, tests on
Python 3.11 and 3.12, and a Docker build per affected image, never pushed. The lint rule is the same for a
pull request and a push: Ruff and Black read whole directories and a finding fails the job. `repo-checks`
runs Ruff over what belongs to no package (`tools/`, `tests/`), with the settings of the root `ruff.toml`.

**The invariant suite is not path-filtered.** `invariants` (`_invariants.yml`, scope `fast`) runs
the domain invariant suite of `tests/invariants` on every change, minus its mutation kill list,
because the suite spans the packages, Core and the specs: a documentation change can break the
registry checks as well as a code change can break an invariant. The kill list (the faults the
suite must catch) runs every night against `dev` in `invariants-nightly.yml`.

**Siblings are installed from the checkout.** A job installs a package's third-party requirements
first and then its siblings from source with `--no-deps` (`tools/ci/deps.py`), so a pull request
that changes a library is tested together with the packages that use it, and the version floors in
`pyproject.toml` (which still name the last release) cannot make the resolver fetch the old
release from PyPI instead.

**`ci-gate`** is the single required check. It runs even when upstream jobs failed, fails when
`changes`, `repo-checks` or `invariants` did not succeed or any job failed or was cancelled, and passes when
jobs were skipped because nothing relevant changed. This is what makes path filtering safe with
required checks: a skipped required job would leave a pull request pending forever, one
always-running gate cannot.

`sandbox-isolation.yml` is a separate workflow, not part of `ci-gate`: it builds the sandbox image
and proves the isolation runtimes when the sandbox or the code around its network changes.

**Floors.** What a library asks for of the others is written by the release that raises it
(`tools/release/propagate_internal.py`), and so is Core's own metadata; nobody edits these by hand,
unless a change needs a newer sibling than the last release's. A library that the registry marks with
`lowest` (today `services`) also proves the lowest versions that it allows of other people's packages.

## Core images

The legacy core pipeline decided which of its seven images to rebuild with `dorny/paths-filter`
rules. They were ported unchanged to `tools/ci/core_components.json` (paths relative to
`apps/core`, same exclusions, a version-only change to a `pyproject.toml` is not a rebuild). The
Docker build context is `apps/core`, which is what the repository root was before the move, so
every `COPY` in the Dockerfiles resolves as it did.

**The siblings in an image** (INV-ARC-16). `siblings` in `core_components.json` names the packages
of this repository that an image contains, and the release manifest their versions. No requirement
file, Dockerfile or person writes such a version:

| Who builds | What the image installs | Written by |
|---|---|---|
| CI (`_core.yml`) | the wheels of this checkout, so a change of a library is tried in the image before anybody releases it | `tools/release/siblings.py lock --from checkout`, into `apps/core/docker/siblings/locked/` (ignored by Git) |
| a release (`release.yml`) | the published wheels, by their hashes, each compared with the source of the released commit | `siblings.py lock --from pypi`, into the same place, after the libraries are on PyPI |
| anybody else (`docker build`) | the last released versions, from PyPI | `apps/core/docker/siblings/<image>.txt`, which each release candidate updates |

Core on `dev` may use what a package of ours has not released yet. Whoever builds such a checkout runs
the first command before `docker build`.

`apps/core/docker/siblings/image_packages.py` fills every image in one order: other people's locked
packages by hash, ours without what they ask for, then the packages that carry no hash, within the
versions that are there. It then checks the environment (each package once, ours at the listed
versions, no file changed by another package) and stays in the image, where
`tools/release/start_image.py` asks it again before a release gives the image its version.

## Releases

release-please in manifest mode: one version, changelog and tag per package (`orm-v1.21.1`),
versions from conventional commits, commits attributed to a package by the files they touch (a
commit that touches two packages releases both). The manifest holds the last released version of
each package and `bootstrap-sha` marks the commit up to which everything counts as released.

With `AUTONOMOUS_RELEASES_ENABLED`, one reviewed release candidate carries the changes and the
release metadata from `dev` to `main`; without it, release-please opens one release pull request
per package. Every job that writes is behind a repository variable: `PROMOTIONS_ENABLED` for the
promotion pull request, `RELEASES_ENABLED` for anything else that writes to this repository,
`PUBLISH_ENABLED` for uploads to PyPI and Docker Hub. `tools/ci/check_publish_guards.py` fails any
pull request that adds a writing job without its switch and a protected `environment:`. Details in
[RELEASING.md](RELEASING.md).

## History

Each legacy repository was rewritten with `git filter-repo` into its directory, every commit got
an `Imported-From: <repository>@<original id>` trailer, tags were prefixed (`v1.2.3` became
`orm-v1.2.3` because 142 tag names occur in two or more of the legacy repositories) and the six
histories were joined under one root commit by one merge each. The rewrite is deterministic, so
running it again over the same legacy commits gives the same commit ids, which is what makes a
catch-up after the import an ordinary merge (and would let an unmerged legacy branch be ported with
its ancestry; none is needed, because only `main` and `dev` live here).
`tools/migration/verify_import.py` proves the import from git objects alone.

## Decisions worth knowing

| Decision | Why |
|---|---|
| Package directories stayed byte-identical to the legacy repositories until the cutover (legacy `main`, except `services`, which was legacy `dev`) | a catch-up import stayed a plain merge, and every wheel could be compared with the legacy build |
| Scaffolding lives at the root and in `tools/` | nothing inside a package has to change to be released from here |
| One required check, `ci-gate` | path-filtered jobs and required checks do not mix otherwise |
| release-please instead of semantic-release | semantic-release is not path-aware; release-please attributes commits by path and keeps one tag per package |
| Component tags, not `v1.2.3` | the same tag name exists in several legacy repositories, and it is release-please's default format |
| Separate switches for writing to the repository and to a registry | the release pull request flow can run with no way to reach a registry |
| One release candidate pull request | the changes and the release metadata are reviewed together, and only the versions that the approved commit raises are tagged |
| Pinned actions (by commit id) and a locked release-please tree | the release path should not change under us |
