import json
import re
import unittest

import yaml

import _paths  # noqa: F401
import registry as reg

import sys
sys.path.insert(0, str(_paths.ROOT / "tools" / "github"))
import apply_settings as aps  # noqa: E402


class PlanTests(unittest.TestCase):
    def test_creates_every_ruleset_when_none_exist(self):
        calls = aps.plan("o/r", {}, None, [])
        rulesets = [c for c in calls if c["path"].endswith("/rulesets")]
        self.assertEqual(sorted(c["body"]["name"] for c in rulesets), ["Dev", "Main", "Release tags"])
        self.assertTrue(all(c["method"] == "POST" for c in rulesets))

    def test_updates_a_ruleset_that_exists_by_name(self):
        calls = aps.plan("o/r", {"Main": 42}, None, [])
        updates = [c for c in calls if c["method"] == "PUT" and "/rulesets/" in c["path"]]
        self.assertEqual([c["path"] for c in updates], ["repos/o/r/rulesets/42"])

    @staticmethod
    def ruleset(name):
        return next(c["body"] for c in aps.plan("o/r", {}, None, [])
                    if c["path"].endswith("/rulesets") and c["body"]["name"] == name)

    def test_main_requires_only_ci_gate_from_github_actions_and_merge_commits(self):
        rules = {r["type"]: r.get("parameters", {}) for r in self.ruleset("Main")["rules"]}
        self.assertEqual(rules["required_status_checks"]["required_status_checks"],
                         [{"context": "ci-gate", "integration_id": 15368}])
        self.assertEqual(rules["pull_request"]["allowed_merge_methods"], ["merge"])
        self.assertEqual(rules["pull_request"]["required_approving_review_count"], 1)
        self.assertIn("non_fast_forward", rules)
        self.assertIn("deletion", rules)

    def test_dev_takes_direct_pushes_but_cannot_be_rewritten_or_deleted(self):
        # Day-to-day work happens on dev. Required status checks and pull requests would refuse a
        # direct push, so only main carries them.
        self.assertEqual({r["type"] for r in self.ruleset("Dev")["rules"]}, {"deletion", "non_fast_forward"})

    def test_repository_settings_make_main_the_default_and_delete_merged_branches(self):
        patches = [c for c in aps.plan("o/r", {}, None, []) if c["method"] == "PATCH"]
        self.assertEqual([c["path"] for c in patches], ["repos/o/r"])
        body = patches[0]["body"]
        self.assertEqual(body["default_branch"], "main")
        self.assertTrue(body["delete_branch_on_merge"])
        self.assertEqual((body["allow_merge_commit"], body["allow_squash_merge"], body["allow_rebase_merge"]),
                         (True, False, False))
        self.assertEqual([k for k in body if k.startswith("$")], [], "comment keys must not reach the API")

    def test_rulesets_come_before_merged_branches_start_being_deleted(self):
        # "Promote dev to main" has dev as its head branch. With "delete merged branches" on, the
        # deletion rule of the dev ruleset is what keeps dev alive, so it has to exist first.
        calls = aps.plan("o/r", {}, None, [])
        patch_at = next(i for i, c in enumerate(calls) if c["method"] == "PATCH")
        ruleset_at = [i for i, c in enumerate(calls) if c["path"].endswith("/rulesets")]
        self.assertTrue(ruleset_at)
        self.assertLess(max(ruleset_at), patch_at)

    def test_release_app_bypasses_dev_and_tags_only(self):
        calls = aps.plan("o/r", {}, 777, [])
        for call in calls:
            if call["path"].endswith("/rulesets"):
                body = call["body"]
                has = any(a["actor_id"] == 777 for a in body["bypass_actors"])
                self.assertEqual(has, body["name"] in {"Dev", "Release tags"}, body["name"])

    def test_reviewers_only_where_the_file_asks_for_them(self):
        calls = aps.plan("o/r", {}, None, [5])
        by_env = {c["path"].rsplit("/", 1)[1]: c["body"] for c in calls
                  if c["method"] == "PUT" and "/environments/" in c["path"]}
        self.assertIn("reviewers", by_env["pypi-sdk"])
        self.assertIn("reviewers", by_env["dockerhub-production"])
        self.assertNotIn("reviewers", by_env["release"])

    def test_every_environment_a_workflow_uses_is_defined(self):
        defined = set(json.loads((aps.SETTINGS / "environments.json").read_text())["environments"])
        registry = reg.load_registry()
        libraries = [k for k, p in registry["packages"].items() if p["kind"] == "library"]
        used = set()
        for path in (_paths.ROOT / ".github" / "workflows").glob("*.y*ml"):
            workflow = yaml.safe_load(path.read_text())
            for job in (workflow.get("jobs") or {}).values():
                env = job.get("environment")
                if not env:
                    continue
                name = env if isinstance(env, str) else env.get("name", "")
                if "${{" in name:
                    used |= {re.sub(r"\$\{\{.*?\}\}", lib, name) for lib in libraries}
                else:
                    used.add(name)
        self.assertEqual(used - defined, set(), "environments used by workflows but missing from environments.json")
        self.assertEqual(defined - used, set(), "environments defined but never used by a workflow")


if __name__ == "__main__":
    unittest.main()
