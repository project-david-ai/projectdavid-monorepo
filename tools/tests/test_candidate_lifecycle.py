"""Exercise promotion eligibility against simulated GitHub API responses."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
MAIN = "a" * 40
DEV = "b" * 40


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
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "candidate").mkdir()
            gh = path / "gh"
            gh.write_text("""#!/bin/bash
set -eu
echo "$*" >> "$TEST_GH_LOG"
if [[ "$1" == api && "$2" == */dev ]]; then echo "$TEST_DEV";
elif [[ "$1" == api && "$2" == */main ]]; then echo "$TEST_MAIN";
elif [[ "$1 $2" == "auth setup-git" ]]; then :;
elif [[ "$1 $2" == "pr list" ]]; then echo "$TEST_OPEN_PR";
elif [[ "$1 $2" == "pr create" ]]; then echo "https://github.com/test/repo/pull/56";
elif [[ "$1 $2 $3" == "api --method POST" ]]; then exit "$TEST_REQUEST_STATUS";
else exit 99; fi
""", encoding="utf-8")
            git = path / "git"
            git.write_text("""#!/bin/bash
set -eu
case "$1 ${2:-}" in
  "ls-remote --heads") [[ "$TEST_REMOTE" == yes ]] && echo "$TEST_DEV $4" || true ;;
  "fetch origin" | "push origin") ;;
  "rev-parse FETCH_HEAD^{tree}" | "rev-parse HEAD^{tree}") echo tree ;;
  "rev-parse FETCH_HEAD") echo "$TEST_DEV" ;;
  *) exit 99 ;;
esac
""", encoding="utf-8")
            for tool in (gh, git):
                tool.chmod(0o755)
            for name, remote, open_pr, status, created, requested, warned in cases:
                with self.subTest(name=name):
                    log = path / "gh.log"
                    log.write_text("", encoding="utf-8")
                    env = {**os.environ, "PATH": f"{path}{os.pathsep}{os.environ['PATH']}",
                           "GH_REPO": "test/repo", "MAIN_SHA": MAIN, "DEV_SHA": DEV,
                           "PROMOTION_REVIEWER": reviewer, "TEST_MAIN": MAIN, "TEST_DEV": DEV,
                           "TEST_REMOTE": "yes" if remote else "no", "TEST_OPEN_PR": open_pr,
                           "TEST_REQUEST_STATUS": str(status), "TEST_GH_LOG": str(log)}
                    result = subprocess.run(["bash", "-c", step["run"]], cwd=path, env=env,
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    calls = log.read_text(encoding="utf-8").splitlines()
                    self.assertEqual(any(call.startswith("pr create ") for call in calls), created)
                    self.assertEqual(calls.count(request), int(requested))
                    self.assertEqual(sum(call.startswith("api --method POST") for call in calls), int(requested))
                    self.assertEqual("::warning title=Review not requested::" in result.stdout, warned)


if __name__ == "__main__":
    unittest.main()
