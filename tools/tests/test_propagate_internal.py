"""What a release of one of our packages brings about, on real Git tags."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))
from propagate_internal import MANIFEST, propagate, raise_floors  # noqa: E402

DAY = "2026-12-31"
VERSIONS = {"packages/base": "1.2.0", "packages/mid": "0.9.4", "packages/top": "3.0.1", "apps/core": "9.1.0", "packages/tool": "5.0.0"}
KEYS = {path: path.split("/")[1] for path in VERSIONS}
NEEDS = {
    "packages/base": ['"sqlalchemy>=2"'],
    "packages/mid": ['"projectdavid_base>=1.2.0"', '"pydantic>=2.7,<3"'],
    "packages/top": ['"projectdavid-base[web]>=1.1.0,<2"', "'projectdavid_mid >= 0.9.0'"],
    "apps/core": ['"projectdavid-top>=3.0.0"', '"projectdavid-base>=1.2.0"'],
    "packages/tool": ['"projectdavid-top>=2.0.0"'],
}
INTERNAL = {"base": [], "mid": ["base"], "top": ["base", "mid"], "core": ["base", "mid", "top"], "tool": ["top"]}
#: A file of a package that no image contains, which one brings along for a deployment.
STACK = "packages/tool/src/projectdavid_tool/stack.yml"
RULES = {"components": {"api": {"siblings": ["base", "mid", "top"], "carries": [STACK]},
                        "worker": {"siblings": ["base", "mid"]}, "router": {}}}


def project(path: str, version: str, needs: list[str]) -> str:
    dist = f"projectdavid-{KEYS.get(path, 'box')}"
    lines = "".join(f"    {need},\n" for need in needs)
    return f'[project]\nname = "{dist}"\nversion = "{version}"\ndependencies = [\n{lines}]\n'


class PropagationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for args in (("init", "-q"), ("config", "user.email", "tests@example.invalid"), ("config", "user.name", "Test"),
                     ("config", "commit.gpgsign", "false"), ("config", "tag.gpgsign", "false")):
            self.git(*args)
        self.write("tools/ci/packages.json", json.dumps({"packages": {
            key: {"path": path, "kind": "app" if key == "core" else "library", "dist": f"projectdavid-{key}", "internal": INTERNAL[key]}
            for path, key in KEYS.items()
        }}))
        self.write("tools/ci/core_components.json", json.dumps(RULES))
        extra = {"extra-files": [{"type": "toml", "path": "box/pyproject.toml", "jsonpath": "$.project.version"}]}
        self.write("release-please-config.json", json.dumps({"packages": {
            path: {"component": key, **(extra if key == "core" else {})} for path, key in KEYS.items()
        }}))
        self.write(MANIFEST, json.dumps(VERSIONS))
        for path, version in VERSIONS.items():
            self.write(f"{path}/pyproject.toml", project(path, version, NEEDS[path]))
            self.write(f"{path}/CHANGELOG.md", f"# Changelog\n\n## [{version}](x) (2026-12-01)\n\n* earlier\n")
            self.write(f"{path}/src/projectdavid_{KEYS[path]}/__init__.py", "X = 1\n")
        self.write("apps/core/box/pyproject.toml", project("box", VERSIONS["apps/core"], ['"projectdavid-top>=3.0.0"']))
        self.write(STACK, "image: thanosprime/projectdavid-core-api:9.1\nmemory: 1g\n")
        self.commit()
        for path, version in VERSIONS.items():
            self.git("tag", f"{KEYS[path]}-v{version}")
        # The state between two releases: the lists and floors that the last release left.
        self.apply(self.plan(core="9.1.1"))
        self.versions = json.loads((self.root / MANIFEST).read_text())
        self.commit()
        self.git("tag", "core-v9.1.1")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout

    def write(self, name, text):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", ".")
        self.git("commit", "--allow-empty", "-qm", "change")

    def payload(self, **releases):
        """What release-please plans by itself: versions and changelogs of the named packages."""
        manifest = json.loads((self.root / MANIFEST).read_text())
        changes, planned = {}, []
        for path, key in KEYS.items():
            if key not in releases:
                continue
            old, new = manifest[path], releases[key]
            for name in [f"{path}/pyproject.toml", *(["apps/core/box/pyproject.toml"] if key == "core" else [])]:
                changes[name] = (self.root / name).read_text().replace(f'version = "{old}"', f'version = "{new}"')
            head, tail = (self.root / path / "CHANGELOG.md").read_text().split("\n\n", 1)
            changes[f"{path}/CHANGELOG.md"] = f"{head}\n\n## [{new}](x) ({DAY})\n\n### Bug Fixes\n\n* its own fix\n\n{tail}"
            planned.append({"path": path, "package": key, "previous": old, "version": new})
            manifest[path] = new
        if planned:
            changes[MANIFEST] = json.dumps(manifest, indent=2) + "\n"
        return {"releases": planned, "changes": changes}

    def plan(self, **releases):
        return propagate(self.root, self.payload(**releases), DAY)

    def apply(self, result):
        for name, text in result["changes"].items():
            self.write(name, text)

    def released(self, result):
        return {release["package"]: release["version"] for release in result["releases"]}

    def needs(self, result, path):
        return tomllib.loads(result["changes"][f"{path}/pyproject.toml"])["project"]["dependencies"]

    def pins(self, result, image):
        text = result["changes"][f"apps/core/docker/siblings/{image}.txt"]
        return dict(line.split("==") for line in text.splitlines() if not line.startswith("#"))

    def test_nothing_changed_nothing_released(self):
        self.assertEqual(self.plan(), {"releases": [], "changes": {}})

    def test_a_package_that_no_image_contains_brings_nothing(self):
        result = self.plan(tool="5.0.1")
        self.assertEqual(self.released(result), {"tool": "5.0.1"})
        self.assertNotIn("projectdavid-top>=3.0.1", result["changes"]["packages/tool/pyproject.toml"])

    def test_a_library_brings_core_and_its_images_lists(self):
        result = self.plan(base="1.2.1")
        self.assertEqual(self.released(result), {"base": "1.2.1", "core": "9.1.2"})
        self.assertEqual(self.pins(result, "api"), {"projectdavid-base": "1.2.1", "projectdavid-mid": "0.9.4", "projectdavid-top": "3.0.1"})
        self.assertEqual(self.pins(result, "worker"), {"projectdavid-base": "1.2.1", "projectdavid-mid": "0.9.4"})
        self.assertEqual(self.needs(result, "apps/core"), ["projectdavid-top>=3.0.1", "projectdavid-base>=1.2.1"])
        self.assertIn('version = "9.1.2"', result["changes"]["apps/core/box/pyproject.toml"])
        changelog = result["changes"]["apps/core/CHANGELOG.md"]
        self.assertIn(f"## [9.1.2](https://github.com/project-david-ai/projectdavid-monorepo/compare/core-v9.1.1...core-v9.1.2) ({DAY})", changelog)
        self.assertIn("* **core:** ship projectdavid-base 1.2.1\n", changelog)
        # The other libraries keep their releases: those allow the newer one.
        self.assertFalse({"packages/mid/pyproject.toml", "packages/top/pyproject.toml"} & set(result["changes"]))

    def test_a_cascade_asks_for_the_versions_of_the_plan(self):
        result = self.plan(base="2.0.0", mid="0.10.0", top="3.1.0")
        self.assertEqual(self.released(result), {"base": "2.0.0", "mid": "0.10.0", "top": "3.1.0", "core": "9.1.2"})
        self.assertEqual(self.needs(result, "packages/base"), ["sqlalchemy>=2"])
        self.assertEqual(self.needs(result, "packages/mid"), ["projectdavid_base>=2.0.0", "pydantic>=2.7,<3"])
        self.assertEqual(self.needs(result, "packages/top"), ["projectdavid-base[web]>=2.0.0,<2", "projectdavid_mid >= 0.10.0"])
        self.assertIn("### Dependencies\n\n* **top:** require projectdavid-base 2.0.0\n* **top:** require projectdavid-mid 0.10.0\n",
                      result["changes"]["packages/top/CHANGELOG.md"])
        self.assertIn("* its own fix", result["changes"]["packages/top/CHANGELOG.md"])

    def test_a_planned_core_release_keeps_its_version_and_notes(self):
        result = self.plan(core="9.2.0", mid="0.9.5")
        self.assertEqual(self.released(result), {"core": "9.2.0", "mid": "0.9.5"})
        changelog = result["changes"]["apps/core/CHANGELOG.md"]
        self.assertEqual(changelog.count("## [9.2.0]"), 1)
        self.assertIn("### Dependencies\n\n* **core:** ship projectdavid-mid 0.9.5\n", changelog)
        self.assertIn("* its own fix", changelog)

    def test_core_alone_changes_no_list(self):
        result = self.plan(core="9.2.0")
        self.assertEqual(self.released(result), {"core": "9.2.0"})
        self.assertFalse([name for name in result["changes"] if "docker/siblings" in name])

    def test_what_an_image_brings_to_a_deployment_brings_core(self):
        # The versions that a release writes into it are no change of it.
        self.write(STACK, "image: thanosprime/projectdavid-core-api:9.2\nmemory: 1g\n")
        self.commit()
        self.assertEqual(self.plan(tool="5.0.1")["releases"], self.payload(tool="5.0.1")["releases"])
        self.write(STACK, "image: thanosprime/projectdavid-core-api:9.2\nmemory: 2g\n")
        self.commit()
        result = self.plan(tool="5.0.1")
        self.assertEqual(self.released(result), {"tool": "5.0.1", "core": "9.1.2"})
        self.assertIn("* **core:** bring the platform's present definitions to a deployment\n",
                      result["changes"]["apps/core/CHANGELOG.md"])
        self.assertEqual(propagate(self.root, result, DAY), result)
        self.apply(result)
        self.commit()
        for tag in ("tool-v5.0.1", "core-v9.1.2"):
            self.git("tag", tag)
        self.assertEqual(self.plan(), {"releases": [], "changes": {}})
        # So does a file that the last release did not have.
        name = f"{STACK}.more"
        self.write("tools/ci/core_components.json", json.dumps({"components": {"api": {
            **RULES["components"]["api"], "carries": [STACK, name]}, "worker": RULES["components"]["worker"]}}))
        self.write(name, "one more\n")
        self.commit()
        self.assertEqual(self.released(self.plan()), {"core": "9.1.3"})

    def test_code_that_no_commit_called_a_release_is_released(self):
        for name, text in (("packages/mid/src/projectdavid_mid/__init__.py", "X = 2\n"),
                           ("packages/mid/pyproject.toml", project("packages/mid", "0.9.4", [*NEEDS["packages/mid"], '"rich>=13"']))):
            with self.subTest(name):
                self.write(name, text)
                self.commit()
                result = self.plan()
                self.assertEqual(self.released(result), {"mid": "0.9.5", "core": "9.1.2"})
                self.assertIn("* **mid:** release the changes of its code since 0.9.4\n", result["changes"]["packages/mid/CHANGELOG.md"])
                self.assertEqual(self.pins(result, "worker")["projectdavid-mid"], "0.9.5")
                self.git("reset", "-q", "--hard", "HEAD~1")

    def test_tests_and_documents_are_not_its_code(self):
        self.write("packages/mid/tests/test_x.py", "pass\n")
        self.write("packages/mid/README.md", "More.\n")
        self.write("packages/mid/pyproject.toml", (self.root / "packages/mid/pyproject.toml").read_text() + '\n[tool.isort]\nprofile = "black"\n')
        self.commit()
        # The metadata of the wheel is the same, but the file is not: rather one release too many.
        self.assertEqual(self.released(self.plan()), {"mid": "0.9.5", "core": "9.1.2"})
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.write("packages/mid/README.md", "More.\n")
        self.commit()
        self.assertEqual(self.plan(), {"releases": [], "changes": {}})

    def test_a_completed_plan_stays_as_it_is(self):
        for releases in ({"base": "1.2.1"}, {"base": "2.0.0", "top": "3.1.0", "core": "9.2.0"}, {"tool": "5.1.0"}):
            once = self.plan(**releases)
            self.assertEqual(propagate(self.root, once, DAY), once)

    def test_a_release_that_was_made_brings_no_other(self):
        self.apply(self.plan(base="1.2.1", top="3.0.2"))
        self.commit()
        for tag in ("base-v1.2.1", "top-v3.0.2", "core-v9.1.2"):
            self.git("tag", tag)
        self.assertEqual(self.plan(), {"releases": [], "changes": {}})

    def test_a_requirement_without_a_lowest_version_stops_the_plan(self):
        path = "packages/top"
        self.write(f"{path}/pyproject.toml", project(path, "3.0.1", ['"projectdavid-base==1.2.0"', '"projectdavid_mid>=0.9.0"']))
        self.commit()
        with self.assertRaisesRegex(ValueError, "projectdavid-top names no lowest version of projectdavid-base"):
            self.plan(top="3.0.2")

    def test_a_release_without_its_tag_stops_the_plan(self):
        self.git("tag", "-d", "mid-v0.9.4")
        with self.assertRaisesRegex(ValueError, "mid 0.9.4 has no tag mid-v0.9.4"):
            self.plan()

    def test_a_plan_that_contradicts_itself_is_refused(self):
        payload = self.payload(base="1.2.1")
        payload["releases"][0]["version"] = "1.3.0"
        with self.assertRaisesRegex(ValueError, "does not agree with its manifest"):
            propagate(self.root, payload, DAY)

    def test_a_floor_keeps_everything_else_of_its_requirement(self):
        text = "[project]\nname = 'x'\ndependencies = [ 'Projectdavid.Base[a, b] >=1.0 , !=1.1; os_name == \"nt\"', \"other>=1.0\" ]  # base>=1.0\n"
        updated, notes = raise_floors(text, {"projectdavid-base": "1.4.0"})
        self.assertEqual(updated, text.replace(">=1.0 ,", ">=1.4.0 ,"))
        self.assertEqual(notes, ["require projectdavid-base 1.4.0"])
        self.assertEqual(raise_floors(updated, {"projectdavid-base": "1.4.0"}), (updated, []))


if __name__ == "__main__":
    unittest.main()
