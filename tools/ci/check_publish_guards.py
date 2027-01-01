#!/usr/bin/env python3
"""Fail if any workflow can publish, tag or push without the release switches.

Until Shin has validated the monorepo and cut over, nothing here may reach PyPI, Docker Hub or
the legacy repositories. That is guaranteed by layers; this check is the one that cannot be
forgotten, because it runs on every pull request. Three repository variables are the switches:

  PROMOTIONS_ENABLED the promotion workflow may open a dev to main PR independently of releases.
  RELEASES_ENABLED   release PRs, tags, GitHub releases, platform pins and main to dev sync.
                     Setting only this one cannot touch any registry.
  PUBLISH_ENABLED    jobs may upload to PyPI or push images to Docker Hub (and must also have
                     RELEASES_ENABLED, because they run after a release).

The rules:

  1. a job that writes to the repository needs  vars.RELEASES_ENABLED == 'true'  in its job-level
     `if:`; the narrowly scoped promotion job instead needs vars.PROMOTIONS_ENABLED == 'true';
     a job that uploads to a registry needs RELEASES_ENABLED and PUBLISH_ENABLED;
  2. such a job must name an `environment:`, so credentials live in a protected environment and
     never in repository-wide secrets;
  3. a workflow that runs on pull_request or pull_request_target must contain no such job.

What counts as writing is listed in REPO_USES / REPO_RUN and REGISTRY_USES / REGISTRY_RUN below.
A dry run of release-please (`--dry-run`) is allowed everywhere because it only reads.
The three explicitly named pull-only Docker Hub login steps use a separate read-only token;
all other registry logins still count as publishing authority.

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
PROMOTIONS = "vars.PROMOTIONS_ENABLED == 'true'"
RELEASES = "vars.RELEASES_ENABLED == 'true'"
PUBLISH = "vars.PUBLISH_ENABLED == 'true'"
CORE_DEPLOY = "vars.CORE_DEPLOY_ENABLED == 'true'"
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


def pull_only_login(name: str, job_id: str, step: dict) -> bool:
    """Exempt only the dedicated pull credential in the three known read-only jobs."""
    if (name, job_id) not in {("_core.yml", "images"), ("release.yml", "core-started"), ("release.yml", "core-verified")}:
        return False
    expected = {
        "name": "Authenticate Docker Hub for pulls only",
        "uses": "docker/login-action@c94ce9fb468520275223c153574b00df6fe4bcc9",
        "with": {
            "username": "${{ vars.DOCKERHUB_CI_USERNAME }}",
            "password": "${{ secrets.DOCKERHUB_CI_TOKEN }}",
        },
    }
    if name == "_core.yml":
        expected["if"] = (
            "github.event_name == 'push' || github.event_name == 'workflow_dispatch' || "
            "(github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository "
            "&& github.actor != 'dependabot[bot]')"
        )
    return step == expected


def job_level(job: dict, name: str = "", job_id: str = "") -> tuple[str, str] | None:
    """The strictest level any step of the job needs, with the reason."""
    found = [lvl for step in (job.get("steps") or [])
             if not pull_only_login(name, job_id, step) and (lvl := step_level(step))]
    if not found:
        return None
    return next((f for f in found if f[0] == "registry"), found[0])


def promotion_only(name: str, job_id: str, job: dict, workflow: dict) -> bool:
    """Allow the promotion switch only for the existing PR-only automation job."""
    if (name, job_id, job.get("environment")) != ("promote.yml", "create-pr", "automation"):
        return False
    if events(workflow) != {"workflow_run"}:
        return False
    for step in job.get("steps") or []:
        level = step_level(step)
        if not level:
            continue
        if str(step.get("uses", "")).startswith("actions/create-github-app-token@"):
            permissions = {k: v for k, v in (step.get("with") or {}).items() if k.startswith("permission-")}
            if permissions != {"permission-contents": "read", "permission-pull-requests": "write"}:
                return False
        elif level != ("repo", "run: gh pr create"):
            return False
        # Check every detected shell write, not just the first match returned by step_level.
        run = str(step.get("run", "")).replace("\\\n", " ")
        for pattern in REPO_RUN:
            for match in re.finditer(pattern, run):
                if not re.fullmatch(r"gh\s+pr\s+create", match.group(0)):
                    return False
    return True


def check_workflow(name: str, workflow: dict) -> list[str]:
    problems: list[str] = []
    on_pr = bool(events(workflow) & {"pull_request", "pull_request_target"})
    for job_id, job in (workflow.get("jobs") or {}).items():
        # Production authority is separate from publication authority.
        deploy = any(re.search(r"\baws\s+ssm\s+send-command\b", str(step.get("run", "")))
                     for step in job.get("steps") or [])
        if deploy or (name == "deploy-core.yml" and job_id == "deploy"):
            condition = str(job.get("if", ""))
            if (name != "deploy-core.yml" or job_id != "deploy" or on_pr
                    or job.get("environment") != "core-production"
                    or CORE_DEPLOY not in condition or "github.ref == 'refs/heads/main'" not in condition
                    or (job.get("permissions") or {}).get("id-token") != "write"):
                problems.append(f"{name}: job {job_id!r} lacks Core production deployment guards")
        level = job_level(job, name, job_id)
        if not level:
            continue
        kind, why = level
        where = f"{name}: job {job_id!r}"
        if on_pr:
            problems.append(f"{where} writes ({why}) in a workflow that runs on pull requests")
        condition = str(job.get("if", ""))
        required = REQUIRED[kind]
        if kind == "repo" and promotion_only(name, job_id, job, workflow):
            required = [PROMOTIONS]
        for guard in required:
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
