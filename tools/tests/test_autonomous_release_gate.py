"""Exercise the actual final workflow gate without contacting a registry."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


class AutonomousReleaseGateTests(unittest.TestCase):
    def setUp(self):
        workflow = yaml.safe_load((ROOT / '.github/workflows/release.yml').read_text(encoding='utf-8'))
        run = workflow['jobs']['release-gate']['steps'][0]['run']
        self.script = run.split("python - <<'PYTHON'\n", 1)[1].rsplit('\nPYTHON', 1)[0]

    def check(self, core=False, images=False, libraries=False, override=None):
        results = {
            'plan': 'success', 'release': 'success', 'sync-dev': 'success',
            'core-images': 'success' if core and images else 'skipped',
            'core-retag': 'success' if core else 'skipped',
            'core-verified': 'success' if core else 'skipped',
            'publish-python': 'success' if libraries else 'skipped',
        }
        results.update(override or {})
        needs = {name: {'result': result} for name, result in results.items()}
        needs['release']['outputs'] = {
            'core_version': '1.71.0' if core else '',
            'core_any_image': str(images).lower(),
            'has_libraries': str(libraries).lower(),
        }
        return subprocess.run([sys.executable, '-c', self.script],
                              env={**os.environ, 'NEEDS': json.dumps(needs)},
                              text=True, capture_output=True)

    def test_no_release(self):
        self.assertEqual(self.check().returncode, 0)

    def test_libraries_only(self):
        self.assertEqual(self.check(libraries=True).returncode, 0)

    def test_core_and_platform(self):
        self.assertEqual(self.check(core=True, images=True, libraries=True).returncode, 0)

    def test_retag_only_core(self):
        self.assertEqual(self.check(core=True).returncode, 0)

    def test_failed_core(self):
        result = self.check(core=True, images=True, libraries=True,
                            override={'core-images': 'failure', 'core-verified': 'skipped',
                                      'publish-python': 'skipped', 'sync-dev': 'skipped'})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('core-images', result.stderr)

    def test_skipped_required_publication(self):
        result = self.check(libraries=True, override={'publish-python': 'skipped'})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('publish-python', result.stderr)

    def test_skipped_core_verification(self):
        result = self.check(core=True, override={'core-verified': 'skipped'})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('core-verified', result.stderr)

    def test_failed_sync(self):
        self.assertNotEqual(self.check(override={'sync-dev': 'failure'}).returncode, 0)


if __name__ == '__main__':
    unittest.main()
