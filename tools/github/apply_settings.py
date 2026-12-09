#!/usr/bin/env python3
"""Apply the repository settings in .github/settings/ with the GitHub CLI.

  python tools/github/apply_settings.py --repo OWNER/NAME                 # dry run: print every call
  python tools/github/apply_settings.py --repo OWNER/NAME --apply \\
      --release-app-id 123456 --reviewer some-login

Needs `gh` signed in as a repository administrator. Rulesets are matched by name and updated if
they exist; then the repository settings (default branch `main`, merge commits only, delete the
branch of a merged pull request) are sent in one PATCH; environments are created or updated (PUT is
idempotent). The rulesets go first on purpose: they are what stops "delete merged branches" from
deleting `dev`, the head branch of "Promote dev to main". Nothing is ever deleted, no variable or
secret is touched, and RELEASES_ENABLED / PUBLISH_ENABLED are left unset.
"""
from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = ROOT / ".github" / "settings"
INTEGRATION = "Integration"  # actor_type of a GitHub App in a ruleset bypass list


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def with_bypass(ruleset: dict, release_app_id: int | None) -> dict:
    """The release App may bypass the dev ruleset (to merge main back) and the tag ruleset (to tag)."""
    result = copy.deepcopy(ruleset)
    if release_app_id and result["name"] in {"Dev", "Release tags"}:
        result["bypass_actors"].append({"actor_id": release_app_id, "actor_type": INTEGRATION, "bypass_mode": "always"})
    return result


def plan(repo: str, existing_rulesets: dict[str, int], release_app_id: int | None,
         reviewer_ids: list[int]) -> list[dict]:
    """The API calls to make, in order: [{"method", "path", "body", "note"}]."""
    calls: list[dict] = []
    for path in sorted((SETTINGS / "rulesets").glob("*.json")):
        ruleset = with_bypass(load(path), release_app_id)
        name = ruleset["name"]
        if name in existing_rulesets:
            calls.append({"method": "PUT", "path": f"repos/{repo}/rulesets/{existing_rulesets[name]}",
                          "body": ruleset, "note": f"update ruleset {name}"})
        else:
            calls.append({"method": "POST", "path": f"repos/{repo}/rulesets", "body": ruleset,
                          "note": f"create ruleset {name}"})
    settings = {k: v for k, v in load(SETTINGS / "repository.json").items() if not k.startswith("$")}
    calls.append({"method": "PATCH", "path": f"repos/{repo}", "body": settings,
                  "note": "repository: default branch main, merge commits only, delete merged pull request branches"})
    for name, spec in load(SETTINGS / "environments.json")["environments"].items():
        body: dict = {"deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True}}
        if spec.get("reviewers") and reviewer_ids:
            body["reviewers"] = [{"type": "User", "id": i} for i in reviewer_ids]
        calls.append({"method": "PUT", "path": f"repos/{repo}/environments/{name}", "body": body,
                      "note": f"create or update environment {name}"})
        for branch in spec["branches"]:
            calls.append({"method": "POST", "path": f"repos/{repo}/environments/{name}/deployment-branch-policies",
                          "body": {"name": branch, "type": "branch"},
                          "note": f"allow {branch} to deploy to {name}", "tolerate": "already exists"})
    return calls


def gh(method: str, path: str, body: dict | None = None) -> subprocess.CompletedProcess:
    cmd = ["gh", "api", "-X", method, path]
    if body is not None:
        cmd += ["--input", "-"]
    return subprocess.run(cmd, input=json.dumps(body) if body is not None else None,
                          capture_output=True, text=True, check=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", required=True, help="OWNER/NAME")
    parser.add_argument("--apply", action="store_true", help="make the calls (default: print them)")
    parser.add_argument("--release-app-id", type=int, help="id of the release App, added as a bypass actor")
    parser.add_argument("--reviewer", action="append", default=[], help="login of a required reviewer (repeatable)")
    args = parser.parse_args()

    existing: dict[str, int] = {}
    reviewer_ids: list[int] = []
    if args.apply or args.reviewer:
        listing = gh("GET", f"repos/{args.repo}/rulesets")
        if listing.returncode == 0:
            existing = {r["name"]: r["id"] for r in json.loads(listing.stdout or "[]")}
        elif args.apply:
            sys.exit(f"cannot list rulesets (is gh signed in as an administrator?):\n{listing.stderr}")
        for login in args.reviewer:
            found = gh("GET", f"users/{login}")
            if found.returncode != 0:
                sys.exit(f"unknown reviewer {login}")
            reviewer_ids.append(json.loads(found.stdout)["id"])

    calls = plan(args.repo, existing, args.release_app_id, reviewer_ids)
    for call in calls:
        print(f"{call['method']:5} {call['path']}   # {call['note']}")
        if not args.apply:
            continue
        result = gh(call["method"], call["path"], call["body"])
        if result.returncode != 0:
            if call.get("tolerate") and call["tolerate"] in (result.stdout + result.stderr):
                print("      already in place")
                continue
            sys.exit(f"failed: {result.stderr or result.stdout}")
    if not args.apply:
        print("\n(dry run: add --apply to make these calls)")


if __name__ == "__main__":
    main()
