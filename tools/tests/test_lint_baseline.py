"""The lint rule is one rule: whole directories, on a pull request and on a push, and a finding fails.

Ruff's findings in Core were annotations that failed nothing: a push ran `ruff check` with
`--exit-zero`, and a pull request looked only at the files it touched. These tests keep it from
coming back, and keep the version of Ruff the same wherever it is named.
"""
import json
import re
import unittest

import yaml

import _paths

ROOT = _paths.ROOT
RUFF = re.compile(r"\bruff[=><~ ]*=\s*v?(\d+\.\d+\.\d+)")


def lint_steps(workflow, job):
    text = (ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8")
    return {step["name"]: step for step in yaml.safe_load(text)["jobs"][job]["steps"] if "name" in step}


class LintBaselineTests(unittest.TestCase):
    def test_core_is_read_whole_and_a_finding_fails_on_every_event(self):
        steps = lint_steps("_core.yml", "lint")
        self.assertEqual(steps["Ruff"]["run"], "ruff check . --output-format=github")
        self.assertEqual(steps["Black"]["run"], "black --check .")
        for name in ("Ruff", "Black"):
            self.assertFalse({"if", "env", "continue-on-error"} & set(steps[name]), name)

    def test_every_library_is_read_whole_and_a_finding_fails(self):
        packages = json.loads((ROOT / "tools/ci/packages.json").read_text(encoding="utf-8"))["packages"]
        for key, package in packages.items():
            if package["kind"] == "library":
                self.assertIn("ruff check .", package["lint"], key)

    def test_the_tooling_and_the_invariant_suite_are_read_too(self):
        step = lint_steps("ci.yml", "repo-checks")["Ruff over the tooling and the invariant suite"]
        self.assertEqual(step["run"], "ruff check tools tests --output-format=github")
        self.assertFalse({"if", "env", "continue-on-error"} & set(step))

    def test_nothing_turns_a_finding_into_a_remark(self):
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            self.assertNotIn("--exit-zero", path.read_text(encoding="utf-8"), path.name)

    def test_the_same_ruff_reads_everything(self):
        named = set()
        for path in ("tools/ci/packages.json", ".github/workflows/_core.yml", ".github/workflows/ci.yml"):
            found = RUFF.findall((ROOT / path).read_text(encoding="utf-8"))
            self.assertTrue(found, path)
            named.update(found)
        hooks = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"]
        named.update(repo["rev"].lstrip("v") for repo in hooks if repo["repo"].endswith("/ruff-pre-commit"))
        self.assertEqual(len(named), 1, named)


if __name__ == "__main__":
    unittest.main()
