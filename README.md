# Project David monorepo

The public Project David code in one repository: the Python libraries and the core application
that used to live in six separate repositories, with their full history, their tags and a CI and
release setup that understands how they depend on each other.

This repository is the source of truth. It releases the libraries to PyPI and Core's images to
Docker Hub, and the six repositories the code came from are archived.
[MIGRATION.md](MIGRATION.md) records the move.

## What is in it

| Directory | Distribution | Came from (archived) | Released as |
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

Each package keeps its own README, licence and `pyproject.toml`. The `.github/` folders and
`.releaserc*` files that came in with the import are still in the package directories and do
nothing: GitHub only reads the root `.github/`, and release-please plans the releases.

## Where things are

```
packages/…, apps/core     the code
specs/                    the specifications, one folder per context (requirements, plan, tasks)
tests/invariants/         the domain invariant suite and its mutation kill list
.github/workflows/        ci.yml (calls _core.yml and _invariants.yml), release.yml, promote.yml,
                          invariants-nightly.yml, sandbox-isolation.yml, deploy-core.yml
.github/actions/          free-disk-space (room for the huge inference image build)
.github/settings/         the repository settings as files; tools/github/ applies them
tools/ci/                 which packages a change touches, per-package lint/test/build, checks
tools/release/            release candidates, the tags to publish, core image pins
tools/deploy/             deployment of a released Core (used by deploy-core.yml)
tools/migration/          history import, catch-up sync, tag push, verification
tools/eval/, tools/sandbox-bench/
                          evaluation and the sandbox benchmark
tools/tests/              tests for the tooling (standard library, no pytest needed)
release-please-config.json, .release-please-manifest.json
AGENTS.md  ARCHITECTURE.md  RELEASING.md  MIGRATION.md  LOCAL_DEV_SETUP.md
```

## Try it

```bash
# What would CI run for my change? (packages touched plus everything that depends on them)
python tools/ci/changes.py --base origin/dev

# Lint or test one package exactly as CI does. Needs uv (pip install uv).
python tools/ci/run_package.py orm test
python tools/ci/run_package.py sdk lint --python 3.12

# Build the sdist and wheel and run twine check (nothing is uploaded)
python tools/ci/build_check.py sdk

# Repository checks that CI runs on every pull request (needs pyyaml; the importer round trip also
# needs git-filter-repo)
python tools/ci/check_registry.py
python tools/ci/check_publish_guards.py
python -m unittest discover -s tools/tests -t tools/tests
```

The domain invariant suite runs in CI on every change (setup:
[`specs/001-platform-baseline/quickstart.md`](specs/001-platform-baseline/quickstart.md)).

## Branches and pull requests

There are two long-lived branches, `main` and `dev`, and no others: no feature, per-package or
baseline branches live here. Work lands on `dev` through pull requests. `main` follows `dev` only
through a "Promote dev to main" pull request that a maintainer reviews and merges, and releases are
cut from `main`. A pull request needs a head branch while it is open (yours, or one a release job
creates); `.github/settings/repository.json` has the repository delete it when the pull request is
merged. `ci-gate` is the one status check that the rulesets in `.github/settings/` require; it
passes when every job that had to run passed and fails when any failed or was cancelled. Commit
messages are conventional commits, which release-please reads (see [RELEASING.md](RELEASING.md)).

## More

- [ARCHITECTURE.md](ARCHITECTURE.md): why it is built this way, how CI decides what to run
- [RELEASING.md](RELEASING.md): how a release happens and which switches allow it
- [MIGRATION.md](MIGRATION.md): the record of the move from the six repositories
- [apps/core/docs/inference.md](apps/core/docs/inference.md): how Core runs inference, for callers and operators: models,
  keys, costs and failures
- [apps/core/src/api/entities_api/reference](apps/core/src/api/entities_api/reference): the words of the API reference
  that Core serves at `/mydocs`; a new operation or field needs an entry there
- [AGENTS.md](AGENTS.md): short rules for coding agents working in this repository
