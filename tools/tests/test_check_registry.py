import json
import shutil
import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401
import check_registry


class RegistryTests(unittest.TestCase):
    def test_the_repository_is_consistent(self):
        self.assertEqual(check_registry.check(), [])

    def make_copy(self):
        """A minimal copy of the files the check reads, which a test may then damage."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = _paths.ROOT
        (tmp / "tools" / "ci").mkdir(parents=True)
        shutil.copy(root / "tools" / "ci" / "packages.json", tmp / "tools" / "ci" / "packages.json")
        for name in ("release-please-config.json", ".release-please-manifest.json"):
            shutil.copy(root / name, tmp / name)
        registry = json.loads((root / "tools" / "ci" / "packages.json").read_text())
        for pkg in registry["packages"].values():
            target = tmp / pkg["path"]
            target.mkdir(parents=True)
            shutil.copy(root / pkg["path"] / "pyproject.toml", target / "pyproject.toml")
            shutil.copy(root / pkg["path"] / "LICENSE", target / "LICENSE")
            for name in pkg.get("dependency_files", []) + pkg.get("requirements_files", []):
                (target / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(root / pkg["path"] / name, target / name)
            for extra in json.loads((root / "release-please-config.json").read_text())["packages"][pkg["path"]].get("extra-files", []):
                (target / extra["path"]).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(root / pkg["path"] / extra["path"], target / extra["path"])
        return tmp

    def test_copy_passes_before_damage(self):
        self.assertEqual(check_registry.check(self.make_copy()), [])

    def test_stale_manifest_version_is_reported(self):
        tmp = self.make_copy()
        path = tmp / ".release-please-manifest.json"
        manifest = json.loads(path.read_text())
        manifest["packages/orm"] = "0.0.1"
        path.write_text(json.dumps(manifest))
        self.assertTrue(any("packages/orm" in p and "0.0.1" in p for p in check_registry.check(tmp)))

    def test_a_license_other_than_that_of_the_file_is_reported(self):
        tmp = self.make_copy()
        path = tmp / "packages" / "common" / "pyproject.toml"
        declared = 'license = { text = "PolyForm Noncommercial License 1.0.0" }'
        text = path.read_text()
        self.assertIn(declared, text)
        path.write_text(text.replace(declared, 'license = { text = "MIT" }'))
        self.assertTrue(any("common: pyproject.toml declares" in p for p in check_registry.check(tmp)))
        path.write_text(text.replace(declared, declared + '\nclassifiers = ["License :: OSI Approved :: MIT License"]'))
        self.assertTrue(any("common: classifier" in p for p in check_registry.check(tmp)))

    def test_missing_dependency_edge_is_reported(self):
        tmp = self.make_copy()
        path = tmp / "tools" / "ci" / "packages.json"
        registry = json.loads(path.read_text())
        registry["packages"]["sdk"]["internal"] = []
        path.write_text(json.dumps(registry))
        self.assertTrue(any("sdk: depends on common" in p for p in check_registry.check(tmp)))

    def test_extra_registry_edge_is_a_note_not_a_failure(self):
        tmp = self.make_copy()
        path = tmp / "tools" / "ci" / "packages.json"
        registry = json.loads(path.read_text())
        registry["packages"]["platform"]["internal"] = ["orm"]  # platform does not depend on orm
        path.write_text(json.dumps(registry))
        self.assertEqual(check_registry.check(tmp), [])
        self.assertTrue(any("platform" in note and "orm" in note for note in check_registry.extra_edges(tmp)))

    def test_dependency_cycle_is_reported(self):
        tmp = self.make_copy()
        path = tmp / "tools" / "ci" / "packages.json"
        registry = json.loads(path.read_text())
        registry["packages"]["orm"]["internal"] = ["services"]  # services already needs orm
        path.write_text(json.dumps(registry))
        self.assertTrue(any("cycle" in p for p in check_registry.check(tmp)))

    def test_component_mismatch_is_reported(self):
        tmp = self.make_copy()
        path = tmp / "release-please-config.json"
        config = json.loads(path.read_text())
        config["packages"]["packages/sdk"]["component"] = "projectdavid"
        path.write_text(json.dumps(config))
        self.assertTrue(any("component" in p for p in check_registry.check(tmp)))


if __name__ == "__main__":
    unittest.main()
