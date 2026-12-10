"""Test the real pinning engine and the dependent Platform release plan."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))
from reconcile_platform import CHANGELOG, INIT, MANIFEST, PLATFORM, PYPROJECT, reconcile  # noqa: E402


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manifest = {"apps/core": "1.70.2", PLATFORM: "1.49.2", "packages/services": "1.3.0"}
        self.write(MANIFEST, json.dumps(self.manifest))
        self.write(PYPROJECT, '[project]\nname = "projectdavid-platform"\nversion = "1.49.2"\n[tool.other]\nversion = "9.9.9"\n')
        self.write(INIT, '__version__ = "1.3.0"\n')
        self.write(CHANGELOG, '# Changelog\n\n## [1.49.2] (2026-12-08)\n\nExisting release.\n')
        self.compose = ('services:\n  api:\n    image: thanosprime/projectdavid-core-api:1.70\n'
                        '  ingestion-worker:\n    image: thanosprime/projectdavid-core-ingestion-worker:1.70\n')
        self.base_files = [f'{PLATFORM}/docker-compose.yml', f'{PLATFORM}/projectdavid_platform/docker-compose.yml']
        for name in self.base_files:
            self.write(name, self.compose)
        self.write(f'{PLATFORM}/docker-compose.training.yml', 'image: thanosprime/projectdavid-core-training-api@sha256:1234\n')

    def write(self, name, content):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')

    def payload(self, core='1.71.0', platform=None):
        releases = []
        manifest = dict(self.manifest)
        changes = {}
        if core:
            releases.append({'path': 'apps/core', 'package': 'core', 'previous': '1.70.2', 'version': core})
            manifest['apps/core'] = core
        if platform:
            releases.append({'path': PLATFORM, 'package': 'platform', 'previous': '1.49.2', 'version': platform})
            manifest[PLATFORM] = platform
            changes[PYPROJECT] = (self.root / PYPROJECT).read_text().replace('1.49.2', platform)
            changes[CHANGELOG] = f'# Changelog\n\n## [{platform}] (2026-12-10)\n\n### Features\n\n* independent feature\n\n## [1.49.2]\n'
        if releases:
            changes[MANIFEST] = json.dumps(manifest)
        return {'releases': releases, 'changes': changes}

    def run_plan(self, payload):
        return reconcile(self.root, payload, '2026-12-10')

    def test_patch_noop(self):
        payload = self.payload('1.70.3')
        self.assertEqual(self.run_plan(payload), payload)

    def test_no_core_noop(self):
        payload = self.payload(None, '1.50.0')
        self.assertEqual(self.run_plan(payload), payload)

    def test_minor_generates_platform_patch(self):
        result = self.run_plan(self.payload())
        self.assertEqual([r['version'] for r in result['releases']], ['1.71.0', '1.49.3'])
        changes = result['changes']
        self.assertEqual(json.loads(changes[MANIFEST]), {**self.manifest, 'apps/core': '1.71.0', PLATFORM: '1.49.3'})
        self.assertIn('version = "1.49.3"', changes[PYPROJECT])
        self.assertIn('version = "9.9.9"', changes[PYPROJECT])
        self.assertEqual(changes[INIT], (self.root / INIT).read_bytes().decode("utf-8").replace("1.3.0", "1.49.3"))
        self.assertIn('## [1.49.3]', changes[CHANGELOG])
        self.assertIn('Existing release.', changes[CHANGELOG])
        for name in self.base_files:
            self.assertEqual(changes[name].count(':1.71'), 2)
        self.assertNotIn(f'{PLATFORM}/docker-compose.training.yml', changes)

    def test_major_generates_platform_patch(self):
        result = self.run_plan(self.payload('2.0.0'))
        self.assertEqual(result['releases'][1]['version'], '1.49.3')
        self.assertIn(':2.0', result['changes'][self.base_files[0]])

    def test_existing_platform_release_is_reused(self):
        result = self.run_plan(self.payload(platform='1.50.0'))
        self.assertEqual([r['version'] for r in result['releases']], ['1.71.0', '1.50.0'])
        self.assertIn('independent feature', result['changes'][CHANGELOG])
        self.assertIn('pin Core images', result['changes'][CHANGELOG])
        self.assertEqual(result['changes'][CHANGELOG].count('## [1.50.0]'), 1)

    def test_ingestion_guard_is_preserved(self):
        self.write(self.base_files[1], 'services:\n  api:\n    image: thanosprime/projectdavid-core-api:1.70\n')
        payload = self.payload()
        self.assertEqual(self.run_plan(payload), payload)

    def test_plan_is_deterministic_and_read_only(self):
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        payload = self.payload()
        self.assertEqual(self.run_plan(payload), self.run_plan(payload))
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_version_mismatch_fails_closed(self):
        self.write(PYPROJECT, '[project]\nversion = "1.0.0"\n')
        with self.assertRaisesRegex(ValueError, 'differs from manifest'):
            self.run_plan(self.payload())

    def test_missing_matching_changelog_fails_closed(self):
        payload = self.payload(platform='1.50.0')
        payload['changes'][CHANGELOG] = '# Changelog\n'
        with self.assertRaisesRegex(ValueError, 'no matching release heading'):
            self.run_plan(payload)

    def test_overlapping_pin_update_fails_closed(self):
        payload = self.payload()
        payload['changes'][self.base_files[0]] = 'unexpected'
        with self.assertRaisesRegex(ValueError, 'overlapping pin update'):
            self.run_plan(payload)
