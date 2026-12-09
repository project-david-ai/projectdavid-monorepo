import json
import unittest

import _paths  # noqa: F401
import registry as reg
import sync_manifest


class SyncManifestTests(unittest.TestCase):
    def test_versions_come_from_pyproject(self):
        registry = reg.load_registry()
        found = sync_manifest.versions(registry, _paths.ROOT)
        manifest = json.loads((_paths.ROOT / ".release-please-manifest.json").read_text())
        self.assertEqual(found, manifest)


if __name__ == "__main__":
    unittest.main()
