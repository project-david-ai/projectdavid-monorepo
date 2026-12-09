#!/usr/bin/env python3
"""Fail if any workflow can publish, tag or push without the release switches.

Until Shin has validated the monorepo and cut over, nothing here may reach PyPI, Docker Hub or
the legacy repositories. That is guaranteed by layers; this check is the one that cannot be
forgotten, because it runs on every pull request. Two repository variables are the switches,
and both are unset until cutover:

  RELEASES_ENABLED   automation may write to *this* repository: release PRs, tags, GitHub
                     releases, promotion PRs, syncing main into dev. Setting only this one is
                     a full rehearsal of the release flow that cannot touch any registry.
  PUBLISH_ENABLED    jobs may upload to PyPI or push images to Docker Hub (and must also have
                     RELEASES_ENABLED, because they run after a release).

The rules:

  1. a job that writes to the repository needs  vars.RELEASES_ENABLED == 'true'  in its job-level
     `if:`; a job that uploads to a registry needs that and  vars.PUBLISH_ENABLED == 'true';
  2. such a job must name an `environment:`, so credentials live in a protected environment and
     never in repository-wide secrets;
  3. a workflow that runs on pull_request or pull_request_target must contain no such job.

What counts as writing is listed in REPO_USES / REPO_RUN and REGISTRY_USES / REGISTRY_RUN below.
A dry run of release-please (`--dry-run`) is allowed everywhere because it only reads.

Needs PyYAML (`pip install pyyaml`). Usage: python tools/ci/check_publish_guards.py [workflow...]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

ROOT = Path(__file__).resolve().parents[2]
RELEASES = "vars.RELEASES_ENABLED == 'true'"
PUBLISH = "vars.PUBLISH_ENABLED == 'true'"
REQUIRED = {"repo": [RELEASES], "registry": [RELEASES, PUBLISH]}

# `uses:` values (prefixes) and shell fragments that upload to a package registry or image registry.
REGISTRY_USES = ("pypa/gh-action-pypi-publish", "docker/login-action", "actions/attest")
REGISTRY_RUN = (
    r"\btwine\s+upload\b",
    r"\bdocker\s+push\b",
    r"\bdocker\s+buildx\s+imagetools\s+create\b",
    r"\bnpm\s+publish\b",
)
# ... and the ones that write to a GitHub repository or mint a token that can.
REPO_USES = ("actions/create-github-app-token", "googleapis/release-please-action", "softprops/action-gh-release")
REPO_RUN = (
    r"\bgh\s+release\s+(create|upload|edit|delete)\b",
    r"\bgh\s+pr\s+(create|merge|edit|comment)\b",
    r"\bgit\s+push\b",
    r"\bgit\s+tag\b",
    r"(-X|--method)\s+(POST|PUT|PATCH|DELETE)\b",
)


def events(workflow: dict) -> set[str]:
    triggers = workflow.get("on", workflow.get(True, {}))  # PyYAML reads the key `on` as True
    if isinstance(triggers, str):
        return {triggers}
    if isinstance(triggers, list):
        return set(triggers)
    return set(triggers or {})


def step_level(step: dict) -> tuple[str, str] | None:
    """(level, why) when this step writes somewhere: level is 'registry' or 'repo'."""
    uses = str(step.get("uses", ""))
    for prefix in REGISTRY_USES:
        if uses.startswith(prefix):
            return "registry", uses
    if uses.startswith("docker/build-push-action"):
        push = str((step.get("with") or {}).get("push", "false")).strip().lower()
        if push not in {"false", "''", ""}:
            return "registry", f"{uses} with push: {push}"
    for prefix in REPO_USES:
        if uses.startswith(prefix):
            return "repo", uses
    run = str(step.get("run", ""))
    for pattern in REGISTRY_RUN:
        match = re.search(pattern, run)
        if match:
            return "registry", f"run: {match.group(0)}"
    for line in run.replace("\\\n", " ").splitlines():  # join backslash continuations
        if "release-please" in line and "--dry-run" not in line and re.search(r"\b(release-pr|github-release)\b", line):
            return "repo", "release-please without --dry-run"
    for pattern in REPO_RUN:
        match = re.search(pattern, run)
        if match:
            return "repo", f"run: {match.group(0)}"
    return None


def job_level(job: dict) -> tuple[str, str] | None:
    """The strictest level any step of the job needs, with the reason."""
    found = [lvl for step in (job.get("steps") or []) if (lvl := step_level(step))]
    if not found:
        return None
    return next((f for f in found if f[0] == "registry"), found[0])


def check_workflow(name: str, workflow: dict) -> list[str]:
    problems: list[str] = []
    on_pr = bool(events(workflow) & {"pull_request", "pull_request_target"})
    for job_id, job in (workflow.get("jobs") or {}).items():
        level = job_level(job)
        if not level:
            continue
        kind, why = level
        where = f"{name}: job {job_id!r}"
        if on_pr:
            problems.append(f"{where} writes ({why}) in a workflow that runs on pull requests")
        condition = str(job.get("if", ""))
        for guard in REQUIRED[kind]:
            if guard not in condition:
                problems.append(f"{where} writes ({why}) but its `if:` lacks {guard}")
        if not job.get("environment"):
            problems.append(f"{where} writes ({why}) but names no `environment:`")
    return problems


def check(paths: list[Path]) -> list[str]:
    problems: list[str] = []
    for path in paths:
        workflow = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        problems += check_workflow(path.name, workflow)
    return problems


def main() -> None:
    paths = [Path(p) for p in sys.argv[1:]] or sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
    problems = check(paths)
    if problems:
        print("publish guard check failed:")
        for problem in problems:
            print(f"  - {problem}")
        sys.exit(1)
    print(f"publish guard check passed: {len(paths)} workflow files, every writing job is behind its switch")


if __name__ == "__main__":
    main()
