# Project David monorepo

The public Project David code in one repository: the Python libraries and the core application
that today live in six separate repositories, with their full history, their tags and a CI and
release setup that understands how they depend on each other.

> **Status: parallel build, not production.** This repository was built *beside* the existing
> ones. Nothing here publishes to PyPI or Docker Hub, and the legacy repositories and their
> release pipelines stay the source of truth until the cutover described in
> [MIGRATION.md](MIGRATION.md). Do not change anything under `packages/` or `apps/` in the
> meantime: the legacy repositories keep receiving commits, a catch-up import merges them here,
> and edits made here would conflict with it.

## What is in it

| Directory | Distribution | Legacy repository | Released as |
|---|---|---|---|
| `packages/orm` | `projectdavid-orm` | `projectdavid-orm` | PyPI |
| `packages/common` | `projectdavid-common` | `entities-common` | PyPI |
| `packages/services` | `projectdavid-services` | `projectdavid-services` | PyPI |
| `packages/sdk` | `projectdavid` | `projectdavid` | PyPI |
| `packages/platform` | `projectdavid-platform` | `projectdavid-platform` | PyPI |
| `apps/core` | `entities_api` | `projectdavid-core` | seven Docker images |

Not part of it: the documentation site (a later decision), the landing page, the web
infrastructure and the private portal. The portal gets its own private monorepo so the public and
private boundary stays where it is today.

Each package keeps its own README, licence, `pyproject.toml` and `.github/` folder exactly as
imported. The nested `.github/` folders and `.releaserc*` files are inert here (GitHub only reads
the root `.github/`) and are retired at cutover.

## Where things are

```
packages/…, apps/core     the imported code, byte-identical to the legacy repositories
.github/workflows/        ci.yml, _core.yml, release.yml, promote.yml
.github/actions/          free-disk-space (room for the huge inference image build)
tools/ci/                 which packages a change touches, per-package lint/test/build, checks
tools/release/            release helpers (released packages, core image pins, baseline reset)
tools/migration/          history import, catch-up sync, tag push, verification
tools/tests/              tests for all of the above (standard library, no pytest needed)
release-please-config.json, .release-please-manifest.json
MIGRATION.md  RELEASING.md  ARCHITECTURE.md  AGENTS.md
```

## Try it

```bash
# What would CI run for my change? (packages touched plus everything that depends on them)
python tools/ci/changes.py --base origin/dev

# Lint or test one package exactly as CI does. Needs uv (pip install uv).
python tools/ci/run_package.py orm test
python tools/ci/run_package.py sdk lint --python 3.12

# Build the sdist and wheel and run twine check; --compare-with proves a wheel equals a legacy build
python tools/ci/build_check.py sdk --compare-with ../projectdavid

# Repository checks that CI runs on every pull request (needs pyyaml; the round trip also needs git-filter-repo)
python tools/ci/check_registry.py
python tools/ci/check_publish_guards.py
python -m unittest discover -s tools/tests -t tools/tests

# Prove that every legacy commit, tag and file is here, from git objects alone (read-only on the legacy repos)
python tools/migration/verify_import.py --workdir /tmp/verify
```

## Branches and pull requests

There are two long-lived branches, `main` and `dev`, and no others: no feature, per-package or
baseline branches live here. Coding and testing happen on `dev`. A "Promote dev to main" pull request
moves verified work to `main`, and releases are cut from `main`. Until the cutover `main` is frozen:
nothing is promoted, and the cutover is the first promotion. A pull request needs a head branch while
it is open (yours, or one a release job creates); the repository deletes it when the pull request is
merged. `ci-gate` is the only status check a
branch ruleset needs to require; it passes when every job that had to run passed and fails when
any failed or was cancelled. Commit messages are conventional commits, which release-please reads
(see [RELEASING.md](RELEASING.md)).

## More

- [ARCHITECTURE.md](ARCHITECTURE.md): why it is built this way, how CI decides what to run
- [RELEASING.md](RELEASING.md): how a release happens, the two switches, how to rehearse one
- [MIGRATION.md](MIGRATION.md): what was done, what to validate, the cutover runbook and rollback
- [AGENTS.md](AGENTS.md): short rules for coding agents working in this repository
