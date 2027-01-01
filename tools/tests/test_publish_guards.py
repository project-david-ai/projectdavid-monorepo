import unittest

import yaml

import _paths  # noqa: F401
import check_publish_guards as guards


def problems(text, name="w.yml"):
    return guards.check_workflow(name, yaml.safe_load(text))


GUARDED = """
on: {push: {branches: [main]}}
jobs:
  publish:
    if: vars.RELEASES_ENABLED == 'true' && vars.PUBLISH_ENABLED == 'true' && github.ref == 'refs/heads/main'
    environment: pypi-orm
    runs-on: ubuntu-latest
    steps:
      - uses: pypa/gh-action-pypi-publish@abc
"""

REPO_WRITE = """
on: {push: {branches: [main]}}
jobs:
  release:
    if: vars.RELEASES_ENABLED == 'true'
    environment: release
    runs-on: ubuntu-latest
    steps:
      - uses: actions/create-github-app-token@abc
      - run: git push origin HEAD:dev
"""


PROMOTION = """
on: {workflow_run: {workflows: [CI], types: [requested, completed], branches: [dev]}}
jobs:
  create-pr:
    if: vars.PROMOTIONS_ENABLED == 'true'
    environment: automation
    runs-on: ubuntu-latest
    steps:
      - uses: actions/create-github-app-token@abc
        with:
          permission-contents: read
          permission-pull-requests: write
      - run: gh pr create --base main --head dev
"""


class GuardTests(unittest.TestCase):
    def test_guarded_job_with_environment_passes(self):
        self.assertEqual(problems(GUARDED), [])

    def test_unguarded_publish_fails(self):
        text = GUARDED.replace("vars.RELEASES_ENABLED == 'true' && vars.PUBLISH_ENABLED == 'true' && ", "")
        self.assertEqual(len([p for p in problems(text) if "lacks" in p]), 2)

    def test_registry_upload_needs_both_switches(self):
        only_releases = GUARDED.replace("vars.PUBLISH_ENABLED == 'true' && ", "")
        self.assertTrue(any("PUBLISH_ENABLED" in p for p in problems(only_releases)))

    def test_repository_writes_need_only_the_release_switch(self):
        self.assertEqual(problems(REPO_WRITE), [])
        self.assertTrue(problems(REPO_WRITE.replace("vars.RELEASES_ENABLED == 'true'", "github.ref == 'x'")))

    def test_promotion_uses_its_own_switch(self):
        self.assertEqual(problems(PROMOTION, "promote.yml"), [])
        self.assertTrue(problems(PROMOTION.replace("PROMOTIONS_ENABLED", "RELEASES_ENABLED"), "promote.yml"))
        self.assertTrue(problems(PROMOTION, "other.yml"))

    def test_promotion_cannot_authorize_other_repository_writes(self):
        for command in ("git push origin HEAD:dev", "git tag v1", "gh pr merge 1", "gh release create v1"):
            text = PROMOTION.replace("gh pr create --base main --head dev", f"gh pr create --base main --head dev; {command}")
            self.assertTrue(any("RELEASES_ENABLED" in p for p in problems(text, "promote.yml")), command)
        text = PROMOTION.replace("permission-contents: read", "permission-contents: write")
        self.assertTrue(problems(text, "promote.yml"))
        text = PROMOTION.replace("environment: automation", "environment: release")
        self.assertTrue(problems(text, "promote.yml"))

    def test_promotion_cannot_authorize_registry_writes(self):
        text = PROMOTION.replace("gh pr create --base main --head dev", "docker push x/y:1")
        result = problems(text, "promote.yml")
        self.assertTrue(any("RELEASES_ENABLED" in p for p in result))
        self.assertTrue(any("PUBLISH_ENABLED" in p for p in result))

    def test_promotion_cannot_run_on_pull_request(self):
        text = PROMOTION.replace("on: {workflow_run: {workflows: [CI], types: [requested, completed], branches: [dev]}}", "on: pull_request")
        self.assertTrue(any("pull requests" in p for p in problems(text, "promote.yml")))

    def test_missing_environment_fails(self):
        text = GUARDED.replace("    environment: pypi-orm\n", "")
        self.assertTrue(any("environment" in p for p in problems(text)))

    def test_publish_on_pull_request_fails_even_if_guarded(self):
        text = GUARDED.replace("on: {push: {branches: [main]}}", "on: [push, pull_request]")
        self.assertTrue(any("pull requests" in p for p in problems(text)))

    def test_shell_publish_commands_are_detected(self):
        for command in ("twine upload dist/*", "docker push x/y:1", "git push origin HEAD:dev",
                        "docker buildx imagetools create --tag a b", "gh pr create --fill",
                        "gh api -X POST repos/o/r/git/refs -f ref=x", "npm publish"):
            text = f"on: push\njobs:\n  j:\n    runs-on: x\n    steps:\n      - run: {command}\n"
            self.assertTrue(problems(text), command)

    def test_release_please_needs_dry_run_or_guard(self):
        plan = "on: push\njobs:\n  plan:\n    runs-on: x\n    steps:\n      - run: npx release-please release-pr --dry-run --repo-url a/b\n"
        real = plan.replace(" --dry-run", "")
        self.assertEqual(problems(plan), [])
        self.assertTrue(problems(real))

    def test_multiline_release_please_with_dry_run_is_fine(self):
        text = ("on: push\njobs:\n  plan:\n    runs-on: x\n    steps:\n      - run: |\n"
                "          npx release-please release-pr \\\n            --dry-run \\\n            --repo-url a/b\n")
        self.assertEqual(problems(text), [])

    def test_docker_build_without_push_is_fine(self):
        text = ("on: pull_request\njobs:\n  b:\n    runs-on: x\n    steps:\n"
                "      - uses: docker/build-push-action@x\n        with: {push: false}\n")
        self.assertEqual(problems(text), [])
        self.assertTrue(problems(text.replace("push: false", "push: true")))

    def test_token_minting_counts_as_publishing(self):
        text = "on: push\njobs:\n  j:\n    runs-on: x\n    steps:\n      - uses: actions/create-github-app-token@x\n"
        self.assertTrue(problems(text))

    def test_pull_only_login_is_narrowly_scoped(self):
        for filename, job_id in (("_core.yml", "images"), ("release.yml", "core-started"),
                                 ("release.yml", "core-verified")):
            workflow = yaml.safe_load((_paths.ROOT / ".github/workflows" / filename).read_text(encoding="utf-8"))
            job = workflow["jobs"][job_id]
            steps = job["steps"]
            login = next(s for s in steps if s.get("name") == "Authenticate Docker Hub for pulls only")
            self.assertTrue(guards.pull_only_login(filename, job_id, login))
            self.assertFalse(guards.pull_only_login(filename, "other", login))
            self.assertFalse(guards.pull_only_login("other.yml", job_id, login))
            self.assertIsNone(guards.job_level(job, filename, job_id))
            self.assertLess(steps.index(login), next(i for i, s in enumerate(steps)
                                                   if s.get("uses", "").startswith("docker/setup-buildx-action@")))
            wrong = {**login, "with": {**login["with"], "password": "${{ secrets.DOCKERHUB_TOKEN }}"}}
            self.assertFalse(guards.pull_only_login(filename, job_id, wrong))
            self.assertEqual(guards.job_level({"steps": [wrong]}, filename, job_id)[0], "registry")
            for write in ({"run": "docker push x/y:1"},
                          {"uses": "docker/build-push-action@x", "with": {"push": True}}):
                self.assertEqual(guards.job_level({"steps": [login, write]}, filename, job_id)[0], "registry")
            if filename == "_core.yml":
                unguarded = {k: v for k, v in login.items() if k != "if"}
                self.assertFalse(guards.pull_only_login(filename, job_id, unguarded))

    def test_ci_passes_only_the_pull_credential(self):
        workflow = yaml.safe_load((_paths.ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
        self.assertEqual(workflow["jobs"]["core"]["secrets"],
                         {"DOCKERHUB_CI_TOKEN": "${{ secrets.DOCKERHUB_CI_TOKEN }}"})

    def test_production_login_precedes_buildx(self):
        workflow = yaml.safe_load((_paths.ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
        for job_id in ("core-images", "core-retag"):
            job = workflow["jobs"][job_id]
            steps = job["steps"]
            login = next(i for i, s in enumerate(steps) if s.get("uses", "").startswith("docker/login-action@"))
            buildx = next(i for i, s in enumerate(steps) if s.get("uses", "").startswith("docker/setup-buildx-action@"))
            self.assertLess(login, buildx)
            self.assertEqual(steps[login]["with"]["password"], "${{ secrets.DOCKERHUB_TOKEN }}")
            self.assertEqual(job["environment"], "dockerhub-production")
            self.assertEqual(guards.job_level(job, "release.yml", job_id)[0], "registry")

    def test_the_real_workflows_pass(self):
        paths = sorted((_paths.ROOT / ".github" / "workflows").glob("*.y*ml"))
        self.assertEqual(guards.check(paths), [])


if __name__ == "__main__":
    unittest.main()
