# AGENTS.md

Rules for coding agents (and people in a hurry) working in this repository. Each package keeps its
own `AGENTS.md` or `CLAUDE.md` (for example `apps/core/AGENTS.md`); those apply inside their
directory and are not repeated here. They summarise the organisation's governance, which is kept
in a private repository and stays authoritative.

## Status

This repository is the source of truth for the Project David packages and for Core since the
cutover: it releases and publishes them, and the six legacy repositories are archived. See
[MIGRATION.md](MIGRATION.md) for how it was built and [RELEASING.md](RELEASING.md) for how it
ships.

## Rules

- Change `packages/` and `apps/` like any other code, in a pull request into `dev`. The legacy
  repositories are archived: do not unarchive them, push to them, open pull requests against them
  or change their settings.
- Never start a release or a publication yourself, and never change the switches
  (`PROMOTIONS_ENABLED`, `RELEASES_ENABLED`, `PUBLISH_ENABLED`, `AUTONOMOUS_RELEASES_ENABLED`) or the
  protected environments. Releases and publications run only through `promote.yml` and
  `release.yml`, and a person merges the pull requests that start them. No workflow may write to a
  registry or to the repository without the switches and a protected `environment:`
  (`tools/ci/check_publish_guards.py` fails the build otherwise), and secrets never go into a
  workflow file.
- Work on `dev`. Do not commit, merge, fast-forward or push to `main`: it follows `dev` only
  through the promotion pull request, which a maintainer merges.
- Never squash or rebase imported history. Pull requests that carry imported commits are merged
  with a merge commit. Do not rewrite `main` or `dev`.
- Keep the public and private boundary: nothing from the private portal repositories or the private
  organisation governance repository is copied here. Paraphrase a governance rule if it must be
  stated, and never quote it.
- Only `main` and `dev` are long-lived. Do not push probe, baseline, scratch or feature branches; a
  pull request gets a short-lived head branch that is deleted when it merges.

## Working on the scaffolding

Scaffolding is everything outside `packages/` and `apps/`: `.github/`, `tools/`, the root documents,
`release-please-config.json` and `.release-please-manifest.json`.

- Use conventional commits with a non-releasing type (`ci:`, `chore:`, `docs:`, `test:`) for
  scaffolding, so release-please plans no package release for it.
- `tools/ci/packages.json` is the single registry. After touching it, a `pyproject.toml`, the
  release config or the manifest, run `python tools/ci/check_registry.py`.
- After touching a workflow run `python tools/ci/check_publish_guards.py`; CI also runs actionlint.
- Run the tests with `python -m unittest discover -s tools/tests -t tools/tests` (needs `pyyaml`;
  the importer round trip needs `git-filter-repo` and is skipped without it).
- Third-party actions are pinned by commit id with the version in a comment. Keep it that way.
- A change to `.github/workflows/ci.yml`, `_core.yml`, `.github/actions/**` or `tools/ci/**` runs every package's CI,
  including all core image builds. Batch such changes.
- The domain invariant suite runs in CI on every change (job `invariants`, required through `ci-gate`;
  its kill list runs nightly). Before pushing a change under `packages/`, `apps/core` or
  `tests/invariants`, run `python -m pytest -m "not mutation"` in `tests/invariants` (setup:
  `specs/001-platform-baseline/quickstart.md`).
