"""Exercise promotion eligibility against simulated GitHub API responses."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
MAIN = "a" * 40
DEV = "b" * 40


# `gh pr list --json F --jq E` keeps only the fields F of each pull request and applies E,
# so the fake does the same with jq and the workflow's own expression is exercised.
FAKE_GH = """#!/bin/bash
set -eu
echo "$*" >> "$TEST_GH_LOG"
if [[ "$1" == api && "$2" == */dev ]]; then echo "$TEST_DEV";
elif [[ "$1" == api && "$2" == */main ]]; then echo "$TEST_MAIN";
elif [[ "$1 $2" == "auth setup-git" ]]; then :;
elif [[ "$1 $2" == "pr list" && " $* " == *" --head "* ]]; then echo "$TEST_OPEN_PR";
elif [[ "$1 $2" == "pr list" ]]; then
  fields=""; expression="."
  while (( $# )); do
    case "$1" in --json) fields="$2"; shift ;; --jq) expression="$2"; shift ;; esac
    shift
  done
  jq --arg fields "$fields" '[.[] | with_entries(select(.key as $k | $fields | split(",") | index($k)))]' \\
    <<< "$TEST_CANDIDATES" | jq -r "$expression"
elif [[ "$1 $2" == "pr create" ]]; then echo "https://github.com/test/repo/pull/56";
elif [[ "$1 $2 $3" == "api --method POST" && "$4" == */requested_reviewers ]]; then exit "$TEST_REQUEST_STATUS";
elif [[ "$1 $2 $3" == "api --method POST" && "$4" == */comments ]]; then :;
elif [[ "$1 $2 $3" == "api --method PATCH" ]]; then exit "$TEST_CLOSE_STATUS";
else exit 99; fi
"""

FAKE_GIT = """#!/bin/bash
set -eu
case "$1 ${2:-}" in
  "ls-remote --heads") [[ "$TEST_REMOTE" == yes ]] && echo "$TEST_DEV $4" || true ;;
  "fetch origin" | "push origin") ;;
  "rev-parse FETCH_HEAD^{tree}" | "rev-parse HEAD^{tree}") echo tree ;;
  "rev-parse FETCH_HEAD") echo "$TEST_DEV" ;;
  "merge-base --is-ancestor") [[ "$4" == "$TEST_DEV" && ( "$3" == "$4" || " $TEST_ANCESTORS " == *" $3 "* ) ]] ;;
  *) exit 99 ;;
esac
"""


class CandidateLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load((ROOT / ".github/workflows/promote.yml").read_text(encoding="utf-8"))
        self.job = self.workflow["jobs"]["prepare-candidate"]

    def test_both_completion_events_can_prepare(self):
        triggers = self.workflow.get("on", self.workflow.get(True))["workflow_run"]
        self.assertEqual(set(triggers["workflows"]), {"CI", "Release"})
        self.assertEqual(set(triggers["branches"]), {"dev", "main"})
        self.assertIn("completed", triggers["types"])
        self.assertIn("workflow_run.name == 'CI'", self.job["if"])
        self.assertIn("workflow_run.name == 'Release'", self.job["if"])

    def test_disabled_publication_cannot_skip_completion_gate(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
        condition = workflow["jobs"]["release-gate"]["if"]
        self.assertIn("always()", condition)
        self.assertNotIn("vars.PUBLISH_ENABLED", condition)
        self.assertNotIn("vars.RELEASES_ENABLED", condition)

    @unittest.skipUnless(os.name == "posix", "Bash workflow simulation runs on Linux CI")
    def test_current_refs_and_both_successful_runs_are_required(self):
        verify = next(step for step in self.job["steps"] if step.get("id") == "verify")["run"]
        cases = [
            ("ready", DEV, MAIN, "success", "success", True),
            ("release publishing", DEV, MAIN, "", "success", False),
            ("CI running", DEV, MAIN, "success", "", False),
            ("release failed", DEV, MAIN, "failure", "success", False),
            ("CI failed", DEV, MAIN, "success", "failure", False),
            ("same ref", MAIN, MAIN, "success", "success", False),
            ("stale trusted ref", DEV, "c" * 40, "success", "success", False),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            gh = path / "gh"
            gh.write_text("""#!/bin/bash
set -eu
if [[ "$1" == api && "$2" == */dev ]]; then echo "$TEST_DEV";
elif [[ "$1" == api && "$2" == */main ]]; then echo "$TEST_MAIN";
elif [[ "$1 $2 $3 $4" == "run list --workflow release.yml" ]]; then echo "$TEST_RELEASE";
elif [[ "$1 $2 $3 $4" == "run list --workflow ci.yml" ]]; then echo "$TEST_CI";
else exit 99; fi
""", encoding="utf-8")
            gh.chmod(0o755)
            for name, dev, trusted, release, ci, expected in cases:
                with self.subTest(name=name):
                    output = path / "output"
                    output.write_text("", encoding="utf-8")
                    env = {**os.environ, "PATH": f"{path}{os.pathsep}{os.environ['PATH']}",
                           "GH_REPO": "test/repo", "TRUSTED_SHA": trusted, "TEST_MAIN": MAIN,
                           "TEST_DEV": dev, "TEST_RELEASE": release, "TEST_CI": ci,
                           "GITHUB_OUTPUT": str(output)}
                    result = subprocess.run(["bash", "-c", verify], env=env, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    lines = output.read_text(encoding="utf-8").splitlines()
                    self.assertEqual("eligible=true" in lines, expected)
                    if expected:
                        self.assertIn(f"dev={dev}", lines)
                        self.assertIn(f"main={MAIN}", lines)

    def propose(self, env: dict[str, str]) -> tuple[subprocess.CompletedProcess, list[str]]:
        """Run the proposal step's script against a fake gh and git; return the result and gh calls."""
        step = next(step for step in self.job["steps"]
                    if str(step.get("name", "")).startswith("Propose the fixed candidate"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "candidate").mkdir()
            for name, text in (("gh", FAKE_GH), ("git", FAKE_GIT)):
                tool = path / name
                tool.write_text(text, encoding="utf-8")
                tool.chmod(0o755)
            log = path / "gh.log"
            log.write_text("", encoding="utf-8")
            defaults = {"TEST_REMOTE": "no", "TEST_OPEN_PR": "", "TEST_REQUEST_STATUS": "0",
                        "TEST_CANDIDATES": "[]", "TEST_ANCESTORS": "", "TEST_CLOSE_STATUS": "0"}
            full = {**os.environ, **defaults, **env,
                    "PATH": f"{path}{os.pathsep}{os.environ['PATH']}", "GH_REPO": "test/repo",
                    "MAIN_SHA": MAIN, "DEV_SHA": DEV, "PROMOTION_REVIEWER": step["env"]["PROMOTION_REVIEWER"],
                    "TEST_MAIN": MAIN, "TEST_DEV": DEV, "TEST_GH_LOG": str(log)}
            result = subprocess.run(["bash", "-c", step["run"]], cwd=path, env=full,
                                    capture_output=True, text=True)
            return result, log.read_text(encoding="utf-8").splitlines()

    @unittest.skipUnless(os.name == "posix", "Bash workflow simulation runs on Linux CI")
    def test_review_is_requested_once_on_each_new_candidate(self):
        step = next(step for step in self.job["steps"]
                    if str(step.get("name", "")).startswith("Propose the fixed candidate"))
        reviewer = step["env"]["PROMOTION_REVIEWER"]
        self.assertRegex(reviewer, r"^[A-Za-z0-9-]+$")
        request = f"api --method POST repos/test/repo/pulls/56/requested_reviewers -f reviewers[]={reviewer} --silent"
        cases = [
            # name, remote branch exists, open pull request, request exit status, created, requested, warned
            ("new candidate", False, "", 0, True, True, False),
            ("refused request keeps the candidate", False, "", 1, True, True, True),
            ("retry of an open candidate", True, "56", 0, False, False, False),
        ]
        for name, remote, open_pr, status, created, requested, warned in cases:
            with self.subTest(name=name):
                result, calls = self.propose({"TEST_REMOTE": "yes" if remote else "no",
                                              "TEST_OPEN_PR": open_pr, "TEST_REQUEST_STATUS": str(status)})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(any(call.startswith("pr create ") for call in calls), created)
                self.assertEqual(calls.count(request), int(requested))
                self.assertEqual(sum("/requested_reviewers " in call for call in calls), int(requested))
                self.assertEqual("::warning title=Review not requested::" in result.stdout, warned)

    @unittest.skipUnless(os.name == "posix" and shutil.which("jq"),
                         "Bash workflow simulation with jq runs on Linux CI")
    def test_a_new_candidate_closes_only_the_candidates_it_contains(self):
        older, diverged = "c" * 40, "d" * 40
        candidates = json.dumps([
            {"number": number, "headRefName": ref, "title": "Promote dev to main"}
            for number, ref in [
                (56, "release-candidate/" + DEV),       # the new one: never closed
                (40, "release-candidate/" + older),     # its source is an ancestor of DEV: superseded
                (41, "release-candidate/" + diverged),  # not an ancestor: left open
                (42, "fix/pypi-distribution-verification"),  # not a candidate: left open
                (43, "dev"),                            # the legacy dev to main pull request: left open
            ]
        ])
        closed = "api --method PATCH repos/test/repo/pulls/40 -f state=closed --silent"
        cases = [
            # name, open pull request, close exit status, closes #40, warned
            ("new candidate", "", 0, True, False),
            ("refused close keeps the new candidate", "", 1, True, True),
            ("retry of an open candidate closes nothing", "56", 0, False, False),
        ]
        for name, open_pr, status, closes, warned in cases:
            with self.subTest(name=name):
                # A real git resolves `dev` too, and every commit is its own ancestor.
                result, calls = self.propose({"TEST_OPEN_PR": open_pr, "TEST_CANDIDATES": candidates,
                                              "TEST_ANCESTORS": f"{older} dev", "TEST_CLOSE_STATUS": str(status)})
                self.assertEqual(result.returncode, 0, result.stderr)
                comments = [call for call in calls if "/comments " in call]
                self.assertEqual(len(comments), int(closes))
                if closes:
                    self.assertIn("repos/test/repo/issues/40/comments", comments[0])
                    self.assertIn("Superseded by #56", comments[0])
                self.assertEqual(calls.count(closed), int(closes))
                self.assertFalse(any(f"/pulls/{n} " in call or f"/issues/{n}/" in call
                                     for call in calls for n in (41, 42, 43, 56)))
                self.assertEqual("::warning title=Candidate not closed::" in result.stdout, warned)


if __name__ == "__main__":
    unittest.main()
