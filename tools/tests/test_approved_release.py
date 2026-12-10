"""Exercise the approved transition contract with real Git objects and tags."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))
from approved_release import manifest_delta, outputs, plan  # noqa: E402


class ApprovedReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "tests@example.invalid")
        self.git("config", "user.name", "Release Test")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "tag.gpgsign", "false")
        self.write("tools/ci/packages.json", {"packages": {
            "core": {"path": "apps/core", "kind": "app"},
            "platform": {"path": "packages/platform", "kind": "library"},
        }})
        self.write("release-please-config.json", {"packages": {
            "apps/core": {"component": "core", "extra-files": [
                {"type": "toml", "path": "sandbox/pyproject.toml", "jsonpath": "$.project.version"}
            ]},
            "packages/platform": {"component": "platform"},
        }})
        self.versions("1.70.2", "1.49.2")
        self.base = self.commit()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True,
                              capture_output=True, text=True).stdout.strip()

    def write(self, path, data):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def versions(self, core, platform):
        self.write(".release-please-manifest.json", {"apps/core": core, "packages/platform": platform})
        for path, version in [("apps/core", core), ("apps/core/sandbox", core),
                              ("packages/platform", platform)]:
            self.write(f"{path}/pyproject.toml", f'[project]\nversion = "{version}"\n')

    def commit(self):
        self.git("add", ".")
        self.git("commit", "--allow-empty", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def test_no_version_change(self):
        self.assertEqual(plan(self.root, self.base, self.commit())["releases"], [])

    def test_core_patch_only(self):
        self.versions("1.70.3", "1.49.2")
        result = plan(self.root, self.base, self.commit())
        self.assertEqual([r["tag"] for r in result["releases"]], ["core-v1.70.3"])

    def test_core_and_platform(self):
        self.versions("1.71.0", "1.49.3")
        head = self.commit()
        result = plan(self.root, self.base, head)
        self.assertEqual([r["tag"] for r in result["releases"]], ["core-v1.71.0", "platform-v1.49.3"])
        self.assertEqual(result["commit"], head)
        self.assertEqual(self.git("tag", "--list"), "")
        self.git("tag", "core-v1.71.0", head)
        self.assertEqual(plan(self.root, self.base, head), result)

    def test_publishing_outputs(self):
        self.versions("1.71.0", "1.49.3")
        result = outputs(plan(self.root, self.base, self.commit()))
        self.assertEqual(result["core_tag"], "core-v1.71.0")
        self.assertEqual(result["core_version"], "1.71.0")
        self.assertEqual(result["has_libraries"], "true")
        self.assertEqual(json.loads(result["libraries"]), {"include": [
            {"package": "platform", "version": "1.49.3", "tag": "platform-v1.49.3"}
        ]})

    def test_empty_publishing_outputs(self):
        result = outputs(plan(self.root, self.base, self.commit()))
        self.assertEqual(result["any"], "false")
        self.assertEqual(result["has_libraries"], "false")
        self.assertEqual(json.loads(result["libraries"]), {"include": []})
        self.assertEqual(result["core_tag"], "")

    def test_annotated_tag_retry(self):
        self.versions("1.70.3", "1.49.2")
        head = self.commit()
        self.git("tag", "-a", "core-v1.70.3", "-m", "release", head)
        self.assertEqual(plan(self.root, self.base, head)["releases"][0]["tag"], "core-v1.70.3")

    def test_tag_collision(self):
        self.git("tag", "core-v1.70.3", self.base)
        self.versions("1.70.3", "1.49.2")
        with self.assertRaisesRegex(ValueError, "another commit"):
            plan(self.root, self.base, self.commit())

    def test_version_regression(self):
        self.versions("1.70.1", "1.49.2")
        with self.assertRaisesRegex(ValueError, "regression"):
            plan(self.root, self.base, self.commit())

    def test_stale_base(self):
        self.commit()
        with self.assertRaisesRegex(ValueError, "first parent"):
            plan(self.root, self.base, self.commit())

    def test_sandbox_version_mismatch(self):
        self.versions("1.70.3", "1.49.2")
        self.write("apps/core/sandbox/pyproject.toml", '[project]\nversion = "1.70.2"\n')
        with self.assertRaisesRegex(ValueError, "sandbox/pyproject.toml"):
            plan(self.root, self.base, self.commit())

    def test_manifest_path_change(self):
        with self.assertRaisesRegex(ValueError, "paths changed"):
            manifest_delta({"a": "1.0.0"}, {"b": "1.0.0"})

    def test_unstable_version(self):
        with self.assertRaisesRegex(ValueError, "stable semantic version"):
            manifest_delta({"a": "1.0.0"}, {"a": "1.1.0-rc.1"})


if __name__ == "__main__":
    unittest.main()
