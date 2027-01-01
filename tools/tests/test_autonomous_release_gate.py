"""The order of a release's jobs and its final gate, without contacting a registry."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
JOBS = yaml.safe_load((ROOT / '.github/workflows/release.yml').read_text(encoding='utf-8'))['jobs']


def needs(job: str) -> set[str]:
    named = JOBS[job].get('needs', [])
    return {named} if isinstance(named, str) else set(named)


def before(job: str) -> set[str]:
    """Every job that has ended when this one starts."""
    found = set()
    for other in needs(job):
        found |= {other} | before(other)
    return found


def steps(job: str, text: str) -> list[int]:
    return [i for i, step in enumerate(JOBS[job]['steps']) if text in json.dumps(step)]


class ReleaseOrderTests(unittest.TestCase):
    ORDER = ['release', 'publish-libraries', 'core-packages', 'core-images', 'core-started', 'core-retag',
             'core-verified', 'publish-platform', 'sync-dev', 'release-gate']

    def test_each_step_waits_for_the_one_before_it(self):
        for earlier, later in zip(self.ORDER, self.ORDER[1:]):
            self.assertIn(earlier, before(later))

    def test_a_job_that_runs_after_a_skipped_one_checks_each_that_it_needs(self):
        """`!cancelled()` lets a job run after a failure, so its condition has to name each of them."""
        for job in self.ORDER[2:-1]:
            condition = JOBS[job]['if']
            self.assertIn('!cancelled()', condition, job)
            for other in needs(job) - {'release'}:
                guaranteed = any(other in before(third) for third in needs(job) - {other})
                named = f'needs.{other}.result' in condition
                self.assertTrue(named or guaranteed, f'{job} does not look at {other}')

    def test_both_publications_wait_check_and_are_recorded(self):
        for job, matrix in (('publish-libraries', 'libraries'), ('publish-platform', 'platform')):
            self.assertEqual(JOBS[job]['strategy']['matrix'], f'${{{{ fromJSON(needs.release.outputs.{matrix}) }}}}')
            self.assertEqual(JOBS[job]['environment'], 'pypi-${{ matrix.package }}')
            order = [steps(job, text)[0] for text in
                     ('build_check.py', 'siblings.py wait', 'pypa/gh-action-pypi-publish', 'siblings.py published')]
            self.assertEqual(order, sorted(order))
        self.assertEqual(JOBS['publish-libraries']['steps'], JOBS['publish-platform']['steps'])

    def test_images_install_what_was_looked_up(self):
        self.assertTrue(steps('core-packages', 'siblings.py lock --from pypi --published published'))
        self.assertLess(steps('core-images', '"name": "core-packages"')[0], steps('core-images', 'build-push-action')[0])

    def test_no_image_gets_a_version_before_it_has_started(self):
        tags = JOBS['core-images']['steps'][steps('core-images', '"id": "tags"')[0]]
        self.assertNotIn('VERSION', json.dumps(tags))
        self.assertNotIn('latest', tags['run'])
        start = JOBS['core-started']['steps'][steps('core-started', 'start_image.py')[0]]['run']
        self.assertLess(start.index('start_image.py'), start.index('started/'))
        self.assertIn('"$repo@$digest"', start)
        self.assertIn('[.include[].repositories[]] | unique', json.dumps(JOBS['core-verified']))

    def test_unchanged_images_come_from_a_release_that_has_them(self):
        compared = JOBS['release']['steps'][steps('release', '"id": "core"')[0]]['run']
        self.assertIn('previous="$(python tools/release/tagged_images.py --before "$BEFORE")"', compared)
        self.assertLess(compared.index('tagged_images.py'), compared.index('core_components.py --base "$previous"'))
        self.assertEqual(JOBS['release']['outputs']['core_previous'], '${{ steps.core.outputs.previous }}')
        self.assertIn('source="${PREVIOUS#core-v}"', json.dumps(JOBS['core-retag']).replace('\\"', '"'))


class AutonomousReleaseGateTests(unittest.TestCase):
    def setUp(self):
        run = JOBS['release-gate']['steps'][0]['run']
        self.script = run.split("python - <<'PYTHON'\n", 1)[1].rsplit('\nPYTHON', 1)[0]

    def check(self, core=False, images=False, libraries=False, platform=False, override=None):
        built = 'success' if core and images else 'skipped'
        results = {
            'plan': 'success', 'release': 'success', 'sync-dev': 'success',
            'core-packages': built, 'core-images': built, 'core-started': built,
            'core-retag': 'success' if core else 'skipped',
            'core-verified': 'success' if core else 'skipped',
            'publish-libraries': 'success' if libraries else 'skipped',
            'publish-platform': 'success' if platform else 'skipped',
        }
        self.assertEqual(set(results), needs('release-gate'))
        results.update(override or {})
        jobs = {name: {'result': result} for name, result in results.items()}
        jobs['release']['outputs'] = {
            'core_version': '1.71.0' if core else '',
            'core_any_image': str(images).lower(),
            'has_libraries': str(libraries).lower(),
            'has_platform': str(platform).lower(),
        }
        return subprocess.run([sys.executable, '-c', self.script],
                              env={**os.environ, 'NEEDS': json.dumps(jobs)},
                              text=True, capture_output=True)

    def test_complete_releases_pass(self):
        for release in ({}, {'platform': True}, {'core': True}, {'core': True, 'images': True, 'libraries': True},
                        {'core': True, 'images': True, 'libraries': True, 'platform': True}):
            self.assertEqual(self.check(**release).returncode, 0, release)

    def test_whatever_is_missing_is_named(self):
        everything = {'core': True, 'images': True, 'libraries': True, 'platform': True}
        for job in needs('release-gate'):
            for result in ('failure', 'skipped', 'cancelled'):
                done = self.check(**everything, override={job: result})
                self.assertNotEqual(done.returncode, 0, job)
                self.assertIn(f'{job}: {result} (expected success)', done.stderr)

    def test_a_publication_that_was_not_planned_is_named(self):
        for job in ('publish-libraries', 'publish-platform', 'core-images', 'core-retag'):
            done = self.check(override={job: 'success'})
            self.assertNotEqual(done.returncode, 0, job)
            self.assertIn(f'{job}: success (expected skipped)', done.stderr)


if __name__ == '__main__':
    unittest.main()
