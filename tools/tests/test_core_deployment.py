"""Offline deployment contract tests; no Docker daemon or AWS account required."""
import ast
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

import _paths
import check_publish_guards as guards

ROOT = _paths.ROOT


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'tools/deploy' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


host = load('core-production')
resolver = load('resolve-core-release')
MANIFEST = json.loads((ROOT / 'tools/deploy/core-1.74.1-bootstrap.json').read_text())
DIGESTS = {s: MANIFEST['images'][host.REPO + s] for s in host.SERVICES}
BASE = ''.join(f'  {s}:\n    image: {host.REPO}{s}:1.72.0\n' for s in host.SERVICES)
BASE += '  inference-worker:\n    image: thanosprime/projectdavid-core-inference-worker:1.70\n'
# The services that run the API's image with an entry point of their own (spec 017).
COMPANIONS = ('agent-egress', 'searxng-relay')
WITH_PLANE = BASE + ''.join(f'  {s}:\n    image: {host.REPO}api:1.72.0\n' for s in COMPANIONS)
# The fingerprint that the deployment takes of Core's migrations, for the releases since Core 1.96.0.
RELEASED_MIGRATIONS = '977f2baa7e0b58f9517e5f0c3cce84c5fe3f451c009645c7cf38cd2d88d620ba'
# What the API answers through the host's port 80, as curl prints the head of an answer.
HTTPS_ONLY = 'strict-transport-security: max-age=300'
HEAD = ('HTTP/1.1 200 OK\r\nserver: nginx\r\ncontent-type: application/json\r\n'
        f'x-content-type-options: nosniff\r\nreferrer-policy: same-origin\r\n{HTTPS_ONLY}')


def sandbox_model():
    """The shipped stack's sandbox, API and networks as ``docker compose config`` gives them."""
    stack = yaml.safe_load((ROOT / 'packages/platform/docker-compose.yml').read_text())
    return {
        'services': {name: {**{k: v for k, v in service.items() if k != 'environment'},
                            'networks': {n: None for n in service.get('networks') or ['default']}}
                     for name, service in stack['services'].items() if name in ('sandbox', 'api')},
        'networks': {name: dict(network or {}) for name, network in stack['networks'].items()},
    }


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        # What a deployment writes into the host's /etc never reaches the machine of these tests.
        self.limit_logs = host.limit_logs
        limits = patch.object(host, 'limit_logs')
        self.limits = limits.start()
        self.addCleanup(limits.stop)

    def test_unified_production_compose_assembly(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(host, 'ROOT', Path(directory)), patch.object(host, 'run') as run:
                host.compose('config', '--format', 'json', timeout=60)
        run.assert_called_once_with(
            'docker', 'compose', '-p', 'projectdavid-runtime',
            '-f', 'docker-compose.yml',
            '-f', '.projectdavid-billing.yml',
            '-f', 'docker-compose.production.yml',
            'config', '--format', 'json', timeout=60,
        )

    def test_identity_overlay_joins_the_compose_files_when_present(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'docker-compose.workload-identity.yml').write_text('services: {}\n')
            with patch.object(host, 'ROOT', root), patch.object(host, 'run') as run:
                host.compose('config', '--format', 'json', timeout=60)
        self.assertEqual(
            run.call_args.args[-7:],
            ('-f', 'docker-compose.production.yml',
             '-f', 'docker-compose.workload-identity.yml', 'config', '--format', 'json'),
        )

    def test_identity_is_expected_from_any_sign_of_it(self):
        mounted = {'services': {'api': {'volumes': [
            {'type': 'bind', 'source': '/run/projectdavid/workload-credentials/core-api'}]}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(host, 'ROOT', root), \
                 patch.object(host, 'IDENTITY_CONFIG', root / 'workload-identity.json'):
                self.assertFalse(host.identity_expected({'services': {'api': {}}}))
                self.assertTrue(host.identity_expected(mounted))
                (root / 'docker-compose.workload-identity-interim.yml').write_text('x\n')
                self.assertTrue(host.identity_expected({'services': {}}))
                (root / 'docker-compose.workload-identity-interim.yml').unlink()
                (root / 'workload-identity.json').write_text('{}')
                self.assertTrue(host.identity_expected({'services': {}}))

    def test_identity_preflight_refuses_when_missing_or_failing(self):
        model = {'services': {}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'workload-identity.json').write_text('{}')
            with patch.object(host, 'ROOT', root), \
                 patch.object(host, 'IDENTITY_CONFIG', root / 'workload-identity.json'):
                with patch.object(host, 'IDENTITY_PREFLIGHT', root / 'absent.py'):
                    with self.assertRaisesRegex(RuntimeError, 'not installed'):
                        host.validate_workload_identity(model)
                (root / 'preflight.py').write_text('')
                with patch.object(host, 'IDENTITY_PREFLIGHT', root / 'preflight.py'), \
                     patch.object(host.subprocess, 'run') as run, patch('builtins.print'):
                    run.return_value.returncode, run.return_value.stdout = 1, 'FAIL probe: reached\n'
                    with self.assertRaisesRegex(RuntimeError, 'preflight failed'):
                        host.validate_workload_identity(model)
                    self.assertEqual(json.loads(run.call_args.kwargs['input']), model)
                    self.assertEqual(run.call_args.args[0][:2], ['/usr/bin/python3', '-I'])
                    run.return_value.returncode = 0
                    host.validate_workload_identity(model)

    def test_failed_identity_preflight_blocks_deployment_before_side_effects(self):
        for apply in (False, True):
            with self.subTest(apply=apply), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                base = root / 'docker-compose.yml'
                base.write_bytes(BASE.encode())
                with (
                    patch.object(host, 'ROOT', root),
                    patch.object(host, 'config', return_value={'services': {}}),
                    patch.object(host, 'validate_platform_storage'),
                    patch.object(host, 'validate_workload_identity',
                                 side_effect=RuntimeError('Workload identity preflight failed')),
                    patch.object(host, 'run') as run,
                    patch.object(host, 'atomic_write') as write,
                    patch.object(host, 'recreate') as recreate,
                ):
                    with self.assertRaisesRegex(RuntimeError, 'preflight failed'):
                        host.deploy('1.74.1', DIGESTS, apply=apply)
                    run.assert_not_called()
                    write.assert_not_called()
                    recreate.assert_not_called()

    def test_platform_storage_validation_contract(self):
        model = {'services': {}}
        with patch.object(host.subprocess, 'run') as run:
            run.return_value.returncode = 0
            host.validate_platform_storage(model)

        args, kwargs = run.call_args
        self.assertEqual(args[0][:6], [
            '/usr/bin/sudo', '-n', '-u', 'ubuntu', '-H',
            '/home/ubuntu/venvs/projectdavid-platform-1.54.0/bin/python',
        ])
        self.assertEqual(args[0][6:9], ['-I', '-B', '-c'])
        self.assertIn('1.54.0', args[0][-1])
        self.assertIn('validate_storage(json.load(sys.stdin), "s3")', args[0][-1])
        self.assertEqual(json.loads(kwargs['input']), model)
        self.assertEqual(kwargs['cwd'], host.ROOT)
        self.assertEqual(kwargs['timeout'], 60)
        self.assertTrue(kwargs['capture_output'])

    def test_platform_storage_validation_fails_closed(self):
        with patch.object(host.subprocess, 'run') as run:
            run.return_value.returncode = 2
            with self.assertRaisesRegex(
                RuntimeError, 'Platform production storage validation failed'
            ):
                host.validate_platform_storage({'services': {}})

    def test_invalid_storage_blocks_deployment_before_side_effects(self):
        for apply in (False, True):
            with self.subTest(apply=apply), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                base = root / 'docker-compose.yml'
                base.write_bytes(BASE.encode())
                model = {'services': {}}

                with (
                    patch.object(host, 'ROOT', root),
                    patch.object(host, 'config', return_value=model),
                    patch.object(
                        host, 'validate_platform_storage',
                        side_effect=RuntimeError('Invalid production storage'),
                    ) as validate,
                    patch.object(host, 'run') as run,
                    patch.object(host, 'atomic_write') as write,
                    patch.object(host, 'recreate') as recreate,
                ):
                    with self.assertRaisesRegex(
                        RuntimeError, 'Invalid production storage'
                    ):
                        host.deploy('1.74.1', DIGESTS, apply=apply)

                    validate.assert_called_once_with(model)
                    run.assert_not_called()
                    write.assert_not_called()
                    recreate.assert_not_called()

                self.assertEqual(base.read_bytes(), BASE.encode())

    def test_import_does_not_require_linux_lock_module(self):
        with patch.dict(sys.modules, {'fcntl': None}):
            load('core-production')

    def test_host_entrypoint_rejects_non_linux(self):
        with patch.object(host.sys, 'platform', 'win32'):
            with self.assertRaisesRegex(SystemExit, 'must run on Linux'):
                host.main()

    def test_host_entrypoint_parses_hyphenated_service_argument(self):
        argv = ['core-production.py', '--version', '1.77.0']
        for service, digest in DIGESTS.items():
            argv.extend([f'--{service}', digest])
        fake_fcntl = type('FakeFcntl', (), {'LOCK_EX': 1, 'LOCK_NB': 2, 'flock': staticmethod(lambda *_: None)})
        with tempfile.TemporaryDirectory() as directory:
            with (patch.object(host.sys, 'platform', 'linux'),
                  patch.object(host.sys, 'argv', argv),
                  patch.object(host, 'STATE', Path(directory)),
                  patch.dict(sys.modules, {'fcntl': fake_fcntl}),
                  patch.object(host, 'deploy') as deploy_mock):
                host.main()
        deploy_mock.assert_called_once_with('1.77.0', DIGESTS, False)

    @unittest.skipUnless(sys.platform == 'linux', 'Linux host filesystem contract')
    def test_atomic_write_preserves_permissions_and_ownership(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'docker-compose.yml'
            path.write_bytes(b'old')
            path.chmod(0o640)
            before = path.stat()
            host.atomic_write(path, b'new')
            after = path.stat()
            self.assertEqual(path.read_bytes(), b'new')
            self.assertEqual(stat.S_IMODE(after.st_mode), 0o640)
            self.assertEqual((after.st_uid, after.st_gid), (before.st_uid, before.st_gid))
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_only_four_image_pins_change(self):
        targets = host.refs('1.74.1', DIGESTS)
        result = host.replace_images(BASE, targets)
        for ref in targets.values():
            self.assertIn(ref, result)
        self.assertIn('inference-worker:1.70', result)
        self.assertEqual(host.replace_images(result, targets), result)

    def test_reject_missing_or_duplicate_pin(self):
        targets = host.refs('1.74.1', DIGESTS)
        for base in (BASE.replace('core-api:1.72.0', 'other/api:1.72.0'), BASE + BASE):
            with self.assertRaises(RuntimeError):
                host.replace_images(base, targets)

    def test_reject_injected_parameters(self):
        for version in ('latest', '1.74.1; id', '1.74'):
            with self.assertRaises(ValueError):
                host.refs(version, DIGESTS)
        with self.assertRaises(ValueError):
            host.refs('1.74.1', {**DIGESTS, 'api': 'sha256:bad'})

    def test_recreate_does_not_start_dependencies(self):
        for service, timeout in (('api', 240), ('ingestion-worker', 900)):
            with patch.object(host, 'compose') as compose, patch.object(host, 'run', return_value=''):
                host.recreate(service)
                compose.assert_called_once_with('up', '-d', '--no-deps', '--pull', 'never',
                                                '--force-recreate', service, timeout=timeout)

    def test_recreate_first_removes_what_an_interrupted_one_made_and_never_started(self):
        calls = []

        def fake_run(*args, **kwargs):
            calls.append(args)
            return 'one\ntwo' if args[1] == 'ps' else ''

        with (patch.object(host, 'run', side_effect=fake_run),
              patch.object(host, 'compose', side_effect=lambda *args, **kwargs: calls.append(args))):
            host.recreate('api')
        listed, removed, started = calls
        self.assertEqual(listed[:2], ('docker', 'ps'))
        self.assertEqual({a for a in listed if '=' in a},
                         {'status=created', f'label=com.docker.compose.project={host.PROJECT}',
                          'label=com.docker.compose.service=api'})
        self.assertEqual(removed, ('docker', 'container', 'rm', 'one', 'two'))  # not by force: a running one stays
        self.assertEqual(started[0], 'up')

    def test_healthy_checks_ingestion_worker_programs_and_port(self):
        expected = {s: f'id-{s}' for s in host.SERVICES}
        responses = [
            '{"status": "healthy", "database": true}',
            'ok',
            'fastapi   RUNNING   pid 10, uptime 0:01:00',
            '',
            'document_worker   RUNNING   pid 20, uptime 0:01:00\nquery_worker   RUNNING   pid 21, uptime 0:01:00',
            '',
        ]
        with (patch.object(host, 'live_id', side_effect=expected.__getitem__),
              patch.object(host, 'container', side_effect=lambda s: f'cid-{s}'),
              patch.object(host, 'run', side_effect=responses) as run_mock):
            host.healthy(expected)
        self.assertIn("('ingestion-worker',9011)", run_mock.call_args_list[-1].args[-1])
        bad_responses = [*responses[:4], 'document_worker   RUNNING\nquery_worker   FATAL']
        with (patch.object(host, 'live_id', side_effect=expected.__getitem__),
              patch.object(host, 'container', side_effect=lambda s: f'cid-{s}'),
              patch.object(host, 'run', side_effect=bad_responses)):
            with self.assertRaisesRegex(RuntimeError, 'query_worker health failed'):
                host.healthy(expected)

    def test_preflight_and_apply_fail_closed_on_migration_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / 'docker-compose.yml'
            base.write_bytes(BASE.encode())
            config = {'services': {s: {'image': f'{host.REPO}{s}:1.72.0'} for s in host.SERVICES}}
            with (patch.object(host, 'ROOT', root), patch.object(host, 'config', return_value=config),
                  patch.object(host, 'report_sandbox_boundary'),
                      patch.object(host, 'validate_platform_storage'),
                  patch.object(host, 'live_id', return_value='old'), patch.object(host, 'image_id', return_value='old'),
                  patch.object(host, 'container', return_value='cid'), patch.object(host, 'healthy'),
                  patch.object(host, 'db_revision', return_value='f2b7c91e4a63'),
                  patch.object(host.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 20 * 1024**3})()),
                  patch.object(host, 'run', side_effect=['', '', '', '', 'oldhash', '', '', '', '', 'newhash', 'f2b7c91e4a63 (head)']),
                  patch.object(host, 'recreate') as recreate):
                with self.assertRaisesRegex(RuntimeError, 'Migration files or head changed'):
                    host.deploy('1.74.1', DIGESTS, apply=True)
                recreate.assert_not_called()
                self.assertEqual(base.read_text(), BASE)

    def test_a_changed_migration_is_seen_before_the_release_that_it_stops(self):
        code = host.MIGRATION_HASH.replace("'/app'", repr(str(ROOT / 'apps/core')))
        found = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True)
        self.assertEqual(found.stdout.strip(), RELEASED_MIGRATIONS, (
            'apps/core/migrations or alembic.ini changed, so the Core deployment has a migration to make: a host '
            'that allows none refuses the next release, and any other goes on only if the release before can work '
            'with the result. For a new revision, write its fingerprint here and say in the pull request which it '
            'is. Take every other change back, a tidier import too.'))

    def test_success_and_rollback_only_changed_services(self):
        for fail in (False, True):
            self.limits.reset_mock()
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                base = root / 'docker-compose.yml'
                base.write_bytes(BASE.encode())
                before = {'services': {s: {'image': f'{host.REPO}{s}:1.72.0'} for s in host.SERVICES}}
                after = {'services': {s: {'image': ref} for s, ref in host.refs('1.74.1', DIGESTS).items()}}
                old = {s: f'old-{s}' for s in host.SERVICES}
                new = {**old, 'api': 'new-api', 'sandbox': 'new-sandbox', 'ingestion-worker': 'new-ingestion-worker'}
                ids = {**{v['image']: old[s] for s, v in before['services'].items()},
                       **{v['image']: new[s] for s, v in after['services'].items()}}
                calls = []

                def fake_config():
                    return before if base.read_text() == BASE else after

                def fake_recreate(service):
                    calls.append(service)

                with (patch.object(host, 'ROOT', root), patch.object(host, 'STATE', root),
                      patch.object(host, 'config', side_effect=fake_config),
                      patch.object(host, 'report_sandbox_boundary'),
                      patch.object(host, 'validate_platform_storage'),
                      patch.object(host, 'live_id', side_effect=old.__getitem__),
                      patch.object(host, 'image_id', side_effect=ids.__getitem__),
                      patch.object(host, 'container', return_value='cid'), patch.object(host, 'healthy'),
                      patch.object(host, 'db_revision', return_value='f2b7c91e4a63'),
                      patch.object(host.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 20 * 1024**3})()),
                      patch.object(host, 'run', side_effect=['', '', '', '', 'hash', '', '', '', '', 'hash',
                                                             'f2b7c91e4a63 (head)', HEAD]),
                      patch.object(host, 'recreate', side_effect=fake_recreate),
                      patch.object(host, 'atomic_write', side_effect=lambda path, data: path.write_bytes(data)),
                      patch.object(host, 'wait_healthy', side_effect=[RuntimeError('readiness'), None] if fail else None),
                      patch.object(host, 'prune_superseded_images') as prune):
                    if fail:
                        with self.assertRaisesRegex(RuntimeError, 'readiness'):
                            host.deploy('1.74.1', DIGESTS, apply=True)
                        self.assertEqual(base.read_text(), BASE)
                        self.assertEqual(calls, ['sandbox', 'api', 'ingestion-worker', 'sandbox', 'api', 'ingestion-worker'])
                        prune.assert_not_called()
                        self.limits.assert_not_called()
                    else:
                        host.deploy('1.74.1', DIGESTS, apply=True)
                        self.limits.assert_called_once_with()
                        self.assertEqual(base.read_text(), host.replace_images(BASE, host.refs('1.74.1', DIGESTS)))
                        self.assertEqual(calls, ['sandbox', 'api', 'ingestion-worker'])
                        keep, named = prune.call_args.args
                        self.assertEqual(keep, {*old.values(), *new.values()})
                        self.assertEqual(named, sorted({*(v['image'] for v in before['services'].values()),
                                                        *(v['image'] for v in after['services'].values())}))

    def test_redeploying_the_running_release_removes_no_image(self):
        """A repeat replaces nothing, and its cleanup would take the release that a rollback needs."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / 'docker-compose.yml'
            targets = host.refs('1.74.1', DIGESTS)
            base.write_bytes(host.replace_images(BASE, targets).encode())
            model = {'services': {s: {'image': ref} for s, ref in targets.items()}}
            with (patch.object(host, 'ROOT', root), patch.object(host, 'STATE', root),
                  patch.object(host, 'config', return_value=model),
                  patch.object(host, 'report_sandbox_boundary'),
                  patch.object(host, 'validate_platform_storage'),
                  patch.object(host, 'live_id', return_value='same'),
                  patch.object(host, 'image_id', return_value='same'),
                  patch.object(host, 'container', return_value='cid'), patch.object(host, 'healthy'),
                  patch.object(host, 'db_revision', return_value='f2b7c91e4a63'),
                  patch.object(host.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 20 * 1024**3})()),
                  patch.object(host, 'run', side_effect=['', '', '', '', 'hash', '', '', '', '', 'hash',
                                                         'f2b7c91e4a63 (head)', HEAD]),
                  patch.object(host, 'recreate') as recreate,
                  patch.object(host, 'atomic_write'), patch.object(host, 'wait_healthy'),
                  patch.object(host, 'prune_superseded_images') as prune):
                host.deploy('1.74.1', DIGESTS, apply=True)
            recreate.assert_not_called()
            prune.assert_not_called()

    def test_pruning_removes_only_superseded_images_of_the_four_repositories(self):
        api, sandbox = host.REPO + 'api', host.REPO + 'sandbox'
        # repository, tag, digest and id, as `docker image ls --digests` lists them
        listed = '\n'.join([
            f'{api} 1.95.3 sha256:d1 sha256:new-api', f'{api} 1.95.2 sha256:d2 sha256:old-api',
            f'{api} 1.94 sha256:d3 sha256:older-api', f'{api} 1.94.0 sha256:d3 sha256:older-api',
            f'{sandbox} <none> sha256:d4 sha256:held-by-a-stopped-container',
            f'{sandbox} <none> sha256:d5 sha256:older-sandbox',
            f'{sandbox} <none> sha256:d6 sha256:named-by-the-configuration',
            f'{host.REPO}inference-worker 1.0 sha256:d7 sha256:another-repository',
            'mysql 8.0 sha256:d8 sha256:mysql', '<none> <none> <none> sha256:dangling'])
        commands = []

        def fake_run(*args, **kwargs):
            commands.append(args)
            if args[:2] == ('docker', 'ps'):
                return 'c1\nc2'
            if args[:2] == ('docker', 'inspect'):
                return 'sha256:held-by-a-stopped-container\nsha256:new-api'
            if args[:3] == ('docker', 'image', 'ls'):
                return listed
            if args[-1] == 'sha256:older-api':  # it has two names: Docker refuses its id
                raise RuntimeError('docker image failed (exit 1)')
            return ''

        ids = {'ref-named': 'sha256:named-by-the-configuration'}

        def fake_image_id(ref):
            if ref not in ids:
                raise RuntimeError('docker image failed (exit 1)')
            return ids[ref]

        with (patch.object(host, 'run', side_effect=fake_run),
              patch.object(host, 'image_id', side_effect=fake_image_id),
              patch.object(host.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 30 * 1024**3})()),
              patch('builtins.print') as printed):
            host.prune_superseded_images({'sha256:new-api', 'sha256:old-api'}, ['ref-named', 'ref-absent'])
        removals = [args for args in commands if args[:3] == ('docker', 'image', 'rm')]
        self.assertEqual(removals, [('docker', 'image', 'rm', reference) for reference in (
            'sha256:older-api', f'{api}:1.94', f'{api}:1.94.0', 'sha256:older-sandbox')])  # no -f
        said = [str(c.args[0]) for c in printed.call_args_list]
        self.assertIn('Removed superseded image sha256:older-api', said)
        self.assertIn('Removed superseded image sha256:older-sandbox', said)
        self.assertIn(('docker', 'ps', '--all', '--quiet', '--no-trunc'), commands)
        self.assertFalse([args for args in commands if 'prune' in args or 'volume' in args])

    def test_pruning_never_fails_a_deployment(self):
        refused = RuntimeError('docker image failed (exit 1)')
        listed = (f'{host.REPO}api <none> sha256:da sha256:a\n'
                  f'{host.REPO}api <none> sha256:db sha256:b')
        with (patch.object(host, 'run', side_effect=['', listed, refused, refused, '']),
              patch.object(host.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 30 * 1024**3})()),
              patch('builtins.print') as printed):
            host.prune_superseded_images(set(), [])
        said = ' '.join(str(c.args[0]) for c in printed.call_args_list)
        self.assertIn('Superseded image kept, Docker would not remove it: sha256:a', said)
        self.assertIn('Removed superseded image sha256:b', said)
        with (patch.object(host, 'run', side_effect=subprocess.TimeoutExpired('docker', 300)),
              patch('builtins.print') as printed):
            host.prune_superseded_images(set(), [])
        self.assertIn('Superseded images were not removed', printed.call_args.args[0])

    def test_the_host_keeps_its_logs_for_thirty_days(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(host, 'run') as run:
            root = Path(directory)
            with patch('builtins.print') as said:
                self.limit_logs(root)
                self.assertEqual([call.args for call in run.call_args_list], [
                    ('logrotate', '--debug', str(root / 'etc/logrotate.d/projectdavid-containers')),
                    ('systemctl', 'restart', 'systemd-journald')])
                run.reset_mock()
                self.limit_logs(root)
            run.assert_not_called()  # nothing is restarted for what is there already
            self.assertEqual(said.call_args.args, ('Limits of the logs: in place',))
            rotation = (root / 'etc/logrotate.d/projectdavid-containers').read_text()
            # The file being written and three before it, a week each.
            for line in ('weekly', 'rotate 3', 'copytruncate', 'dateext'):
                self.assertIn(f'    {line}\n', rotation)
            journal = (root / 'etc/systemd/journald.conf.d/projectdavid.conf').read_text()
            self.assertIn('MaxRetentionSec=30day\nMaxFileSec=1day\n', journal)

            # The daily script itself, on logs of this test.
            daily = root / 'etc/cron.daily/projectdavid-logs'
            self.assertEqual(stat.S_IMODE(daily.stat().st_mode), 0o755)
            logs = root / 'log'
            logs.mkdir()
            now = time.time()
            ages = {'syslog': 40, 'syslog.1': 22, 'syslog.2.gz': 24, 'auth.log.3.gz': 30, 'ufw.log.4.gz': 30,
                    'dpkg.log.4.gz': 90, 'c0/c0-json.log': 40, 'c0/c0-json.log.1': 24, 'c0/config.v2.json': 40,
                    'c1/c1-json.log.1': 22}
            for name, days in ages.items():
                (logs / name).parent.mkdir(exist_ok=True)
                (logs / name).write_text('a line')
                os.utime(logs / name, (now - days * 86400 - 60,) * 2)
            script = daily.read_text()
            for place in ('/var/log', host.CONTAINER_LOGS):
                self.assertIn(f'find {place} ', script)
                script = script.replace(place, str(logs))
            subprocess.run(['sh', '-c', script], check=True)
            left = {str(path.relative_to(logs)) for path in logs.rglob('*') if path.is_file()}
            # What is still written, whatever its date says, and what the host notes of itself.
            self.assertEqual(ages.keys() - left,
                             {'syslog.2.gz', 'auth.log.3.gz', 'ufw.log.4.gz', 'c0/c0-json.log.1'})

    def test_a_limit_that_cannot_be_put_in_place_is_said_and_tried_again(self):
        rotation, journal = 'etc/logrotate.d/projectdavid-containers', 'etc/systemd/journald.conf.d/projectdavid.conf'
        for refusal in (RuntimeError('logrotate --debug failed'), FileNotFoundError('logrotate')):
            with tempfile.TemporaryDirectory() as directory, patch('builtins.print') as said:
                root = Path(directory)
                with patch.object(host, 'run', side_effect=refusal):
                    self.limit_logs(root)
                # Each is tried by itself, and one that its program did not take is not left there.
                self.assertFalse((root / rotation).exists() or (root / journal).exists())
                self.assertTrue((root / 'etc/cron.daily/projectdavid-logs').is_file())
                self.assertEqual(said.call_args.args[0], 'The limits of the logs are not all in place: '
                                 f'{rotation} ({refusal}); {journal} ({refusal})')
                with patch.object(host, 'run') as run:
                    self.limit_logs(root)
                self.assertEqual([call.args[0] for call in run.call_args_list], ['logrotate', 'systemctl'])
                self.assertEqual(said.call_args.args[0], f'Limits of the logs: {rotation}, {journal}')

    def test_another_rule_for_the_logs_of_the_containers_is_said_at_every_deployment(self):
        for place in ('etc/logrotate.conf', 'etc/logrotate.d/docker'):
            with tempfile.TemporaryDirectory() as directory, patch.object(host, 'run'), \
                 patch('builtins.print') as said:
                other = Path(directory) / place
                other.parent.mkdir(parents=True)
                other.write_text('/var/lib/docker/containers/*/*.log {\n    rotate 52\n}\n')
                for _ in range(2):  # the limits themselves are in place the second time
                    self.limit_logs(Path(directory))
                    self.assertIn(f'{other} has a rule for the logs of the containers too', said.call_args.args[0])
                other.unlink()
                self.limit_logs(Path(directory))
                self.assertEqual(said.call_args.args, ('Limits of the logs: in place',))

    def test_only_a_rule_that_logrotate_reads_and_that_names_these_logs_counts(self):
        logs = '/var/lib/docker/containers'
        rules = {
            'docker': (f'"{logs}/*/*-json.log" {{\n    daily\n}}', True),
            'wide': ('/var/log/app.log /var/lib/docker/*/*/*.log{\n}', True),
            'app.log': (f'{logs}/*/*.log {{\n}}', True),
            'app': (f'  # {logs}/*/*.log is left to others\n/var/log/app.log {{\n}}', False),
            'volumes': ('/var/lib/docker/volumes/*/_data/*.log {\n}', False),
            **{f'docker{ending}': (f'{logs}/*/*.log {{\n}}', False)
               for ending in ('.disabled', '.dpkg-old', '.dpkg-dist', '.rpmsave', '.ucf-new', '.bak', '~')},
        }
        for name, (text, counts) in rules.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as directory, \
                 patch.object(host, 'run'), patch('builtins.print') as said:
                other = Path(directory) / 'etc/logrotate.d' / name
                other.parent.mkdir(parents=True)
                other.write_text(text + '\n')
                self.limit_logs(Path(directory))
                self.assertEqual(counts, 'has a rule for the logs of the containers too' in str(said.call_args_list))

    def test_a_refusal_for_lack_of_space_says_what_holds_it(self):
        disk = type('Disk', (), {'free': 3 * 1024**3})()
        for when in ('before', 'after'):
            with (patch.object(host.shutil, 'disk_usage', return_value=disk),
                  patch.object(host, 'run', return_value='Images 40GB (30GB reclaimable)') as run):
                with self.assertRaises(RuntimeError) as refusal:
                    host.require_free_space(when)
            said = str(refusal.exception)
            self.assertIn(f'Less than 5 GiB free {when} pull (3.0 GiB free)', said)
            self.assertIn('never a volume', said)
            self.assertIn('30GB reclaimable', said)
            run.assert_called_once_with('docker', 'system', 'df', timeout=60)
        with (patch.object(host.shutil, 'disk_usage', return_value=disk),
              patch.object(host, 'run', side_effect=RuntimeError('docker system failed (exit 1)'))):
            with self.assertRaisesRegex(RuntimeError, 'did not answer'):
                host.require_free_space('before')
        with (patch.object(host.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 5 * 1024**3})()),
              patch.object(host, 'run') as run):
            host.require_free_space('before')
        run.assert_not_called()

    def test_companions_move_with_the_api(self):
        config = {'services': {**{s: {'image': f'{host.REPO}{s}:1.72.0'} for s in host.SERVICES},
                               **{s: {'image': f'{host.REPO}api:1.72.0'} for s in COMPANIONS},
                               'searxng': {'image': 'searxng/searxng@sha256:' + 'a' * 64}}}
        others = host.companions(config)
        self.assertEqual(others, COMPANIONS)
        targets = host.refs('1.74.1', DIGESTS)
        result = host.replace_images(WITH_PLANE, targets, others)
        self.assertEqual(result.count(f'    image: {targets["api"]}\n'), 3)
        self.assertNotIn('core-api:1.72.0', result)
        self.assertEqual(host.replace_images(result, targets, others), result)
        # A pin that the configuration does not account for, or one that it lacks, is refused.
        for text, listed in ((WITH_PLANE, ()), (WITH_PLANE, others + ('coding-egress',)),
                             (BASE, others)):
            with self.assertRaises(RuntimeError):
                host.replace_images(text, targets, listed)

    def test_a_companion_on_another_version_is_refused(self):
        config = {'services': {**{s: {'image': f'{host.REPO}{s}:1.72.0'} for s in host.SERVICES},
                               'agent-egress': {'image': f'{host.REPO}api:1.71.0'}}}
        with self.assertRaisesRegex(RuntimeError, 'agent-egress: runs another version'):
            host.companions(config)

    def test_success_recreates_the_companions_with_the_api(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / 'docker-compose.yml'
            base.write_bytes(WITH_PLANE.encode())
            targets = host.refs('1.74.1', DIGESTS)
            before = {'services': {**{s: {'image': f'{host.REPO}{s}:1.72.0'} for s in host.SERVICES},
                                   **{s: {'image': f'{host.REPO}api:1.72.0'} for s in COMPANIONS}}}
            after = {'services': {**{s: {'image': ref} for s, ref in targets.items()},
                                  **{s: {'image': targets['api']} for s in COMPANIONS}}}
            # The companions run the API's image: the same image id, before and after.
            old = {**{s: f'old-{s}' for s in host.SERVICES}, **{s: 'old-api' for s in COMPANIONS}}
            ids = {**{f'{host.REPO}{s}:1.72.0': f'old-{s}' for s in host.SERVICES},
                   targets['api']: 'new-api', targets['sandbox']: 'new-sandbox',
                   targets['router']: 'old-router', targets['ingestion-worker']: 'new-ingestion-worker'}
            calls = []

            def fake_config():
                return before if base.read_text() == WITH_PLANE else after

            with (patch.object(host, 'ROOT', root), patch.object(host, 'STATE', root),
                  patch.object(host, 'config', side_effect=fake_config),
                  patch.object(host, 'report_sandbox_boundary'),
                      patch.object(host, 'validate_platform_storage'),
                  patch.object(host, 'live_id', side_effect=old.__getitem__),
                  patch.object(host, 'image_id', side_effect=ids.__getitem__),
                  patch.object(host, 'container', return_value='cid'), patch.object(host, 'healthy'),
                  patch.object(host, 'db_revision', return_value='f2b7c91e4a63'),
                  patch.object(host.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 20 * 1024**3})()),
                  patch.object(host, 'run', side_effect=['', '', '', '', '', '', 'hash', '', '', '', '', 'hash',
                                                         'f2b7c91e4a63 (head)', HEAD]),
                  patch.object(host, 'recreate', side_effect=calls.append),
                  patch.object(host, 'atomic_write', side_effect=lambda path, data: path.write_bytes(data)),
                  patch.object(host, 'wait_healthy') as wait,
                  patch.object(host, 'prune_superseded_images') as prune):
                host.deploy('1.74.1', DIGESTS, apply=True)
            self.assertLessEqual({'old-api', 'new-api', 'old-router'}, prune.call_args.args[0])
            self.assertEqual(calls, ['sandbox', 'api', 'ingestion-worker', 'agent-egress', 'searxng-relay'])
            self.assertEqual(base.read_text(), host.replace_images(WITH_PLANE, targets, COMPANIONS))
            self.assertEqual(wait.call_args.args[0],
                             {'sandbox': 'new-sandbox', 'api': 'new-api', 'router': 'old-router',
                              'ingestion-worker': 'new-ingestion-worker',
                              'agent-egress': 'new-api', 'searxng-relay': 'new-api'})

    def test_a_failure_after_recreation_restores_the_previous_pins(self):
        targets = host.refs('1.74.1', DIGESTS)
        before = {'services': {s: {'image': f'{host.REPO}{s}:1.72.0'} for s in host.SERVICES}}
        after = {'services': {s: {'image': ref} for s, ref in targets.items()}}
        old = {s: f'old-{s}' for s in host.SERVICES}
        ids = {**{f'{host.REPO}{s}:1.72.0': f'old-{s}' for s in host.SERVICES},
               **{ref: f'new-{s}' for s, ref in targets.items()}}
        failed = RuntimeError('Workload identity preflight failed')
        for reason, head, identity in (('preflight failed', HEAD, [None, failed]),
                                       ('without its security headers: Strict-Transport-Security$',
                                        HEAD.replace(HTTPS_ONLY, ''), [None, None])):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                base = root / 'docker-compose.yml'
                base.write_bytes(BASE.encode())
                recreated = []
                with (patch.multiple(host, ROOT=root, STATE=root, container=lambda s: 'cid', healthy=lambda ids: None,
                                     config=lambda: before if base.read_text() == BASE else after,
                                     db_revision=lambda: 'f2b7c91e4a63', live_id=old.__getitem__,
                                     image_id=ids.__getitem__, recreate=recreated.append,
                                     atomic_write=lambda path, data: path.write_bytes(data),
                                     report_sandbox_boundary=lambda model: None,
                                     validate_platform_storage=lambda model: None),
                      patch.object(host, 'validate_workload_identity', side_effect=identity),
                      patch.object(host.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 20 * 1024**3})()),
                      # A drift check for each service, the old hash, four pulls, the new hash and head,
                      # and what the new API answers.
                      patch.object(host, 'run', side_effect=['', '', '', '', 'hash', '', '', '', '', 'hash',
                                                             'f2b7c91e4a63 (head)', head]),
                      patch.object(host, 'wait_healthy') as wait,
                      patch.object(host, 'prune_superseded_images') as prune, patch('builtins.print')):
                    with self.assertRaisesRegex(RuntimeError, reason):
                        host.deploy('1.74.1', DIGESTS, apply=True)
                self.assertEqual(base.read_text(), BASE)
                # Every service that was recreated is recreated once more from the previous pins.
                self.assertEqual(recreated, list(host.SERVICES) * 2)
                self.assertEqual(wait.call_args.args[0], old)
                prune.assert_not_called()

    def test_the_security_headers_that_the_running_api_lacks(self):
        """HTTPS only is asked for five minutes, or for as long as the host's configuration says."""
        https = 'Strict-Transport-Security'
        without = HEAD.replace(HTTPS_ONLY, '')
        for environment, head, missing in (
                (None, HEAD, []), ({}, HEAD, []), ({'HSTS_MAX_AGE': None}, HEAD, []),
                ({}, without, [https]),
                ({'HSTS_MAX_AGE': '86400'}, HEAD.replace('=300', '=86400'), []),
                ({'HSTS_MAX_AGE': '86400'}, HEAD, [https]),
                ({'HSTS_MAX_AGE': ''}, without, []), ({'HSTS_MAX_AGE': '1y'}, without, []),
                # A browser reads the first value of a header: a proxy's own stands behind it.
                ({}, HEAD + '\r\nStrict-Transport-Security: max-age=0', []),
                ({}, HEAD.replace('nosniff', 'sniff').replace('same-origin', 'unsafe-url'),
                 ['X-Content-Type-Options', 'Referrer-Policy']),
                ({}, 'HTTP/1.1 200 OK\r\nserver: nginx',
                 ['X-Content-Type-Options', 'Referrer-Policy', https])):
            with self.subTest(environment=environment, head=head), \
                    patch.object(host, 'run', return_value=head) as run:
                model = {'services': {'api': {'environment': environment}}}
                self.assertEqual(host.missing_security_headers(model), missing)
                # The address of the health check, through the host's port 80 like every request.
                self.assertEqual((run.call_args.args[0], run.call_args.args[-1]),
                                 ('curl', 'http://127.0.0.1/v1/health'))

    def test_the_deployment_asks_for_the_headers_that_the_api_sends(self):
        source = ROOT / 'apps/core/src/api/entities_api/services/security_headers.py'
        said = {statement.targets[0].id: ast.literal_eval(statement.value)
                for statement in ast.parse(source.read_text()).body
                if isinstance(statement, ast.Assign)
                and statement.targets[0].id in ('HSTS', 'DEFAULT_MAX_AGE', 'DEFAULTS')}
        self.assertEqual(said, {'HSTS': host.HTTPS_ONLY, 'DEFAULT_MAX_AGE': host.HTTPS_ONLY_SECONDS,
                                'DEFAULTS': host.HEADERS})

    def test_readiness_checks_the_plane_socket_only_where_the_plane_runs(self):
        commands = []

        def fake_run(*args, timeout=300):
            commands.append(args)
            if args[0] == 'curl':
                return json.dumps({'status': 'healthy', 'database': True})
            if any('supervisorctl' in a for a in args):
                return 'fastapi RUNNING pid 1\ndocument_worker RUNNING pid 2\nquery_worker RUNNING pid 3'
            return 'ok' if 'http://localhost:9100/_router/health' in args else ''

        for expected, checked in (({'api': 'i'}, False), ({'api': 'i', host.PLANE: 'i'}, True)):
            commands.clear()
            with (patch.object(host, 'run', side_effect=fake_run),
                  patch.object(host, 'live_id', return_value='i'),
                  patch.object(host, 'container', return_value='cid')):
                host.healthy(expected)
            self.assertEqual(any(host.PLANE_SOCKET in ' '.join(c) for c in commands), checked)

    def test_manifest_binding(self):
        run = {'id': int(MANIFEST['run_id']), 'head_sha': 'a' * 40}
        manifest = {**MANIFEST, 'sha': run['head_sha']}
        self.assertEqual(resolver.validate(manifest, run), manifest)
        for invalid in ({**manifest, 'sha': 'b' * 40}, {**manifest, 'run_id': '0'},
                        {**manifest, 'images': {}}, {**manifest, 'version': 'latest'}):
            with self.assertRaises(ValueError):
                resolver.validate(invalid, run)

    def test_deployment_guard(self):
        workflow = (ROOT / '.github/workflows/deploy-core.yml').read_text()
        self.assertEqual(guards.check_workflow('deploy-core.yml', yaml.safe_load(workflow)), [])
        for old, new in (("vars.CORE_DEPLOY_ENABLED == 'true'", 'true'),
                         ('environment: core-production', 'environment: release'),
                         ('id-token: write', 'id-token: read')):
            self.assertTrue(guards.check_workflow('deploy-core.yml', yaml.safe_load(workflow.replace(old, new))))

    def test_ssm_document_accepts_no_shell_parameter(self):
        document = json.loads((ROOT / 'tools/deploy/core-ssm-document.json').read_text())
        self.assertEqual(
            set(document['parameters']),
            {'Version', 'ApiDigest', 'RouterDigest', 'SandboxDigest', 'IngestionWorkerDigest'},
        )
        for parameter in document['parameters'].values():
            self.assertNotRegex("1.2.3'; id; #", parameter['allowedPattern'])
        policy = json.loads((ROOT / 'tools/deploy/core-iam-policy.json').read_text())
        self.assertEqual(policy['Statement'][0]['Action'], 'ssm:SendCommand')
        self.assertNotIn('*', policy['Statement'][0]['Resource'])

    def test_deploy_workflow_checks_metadata_options_for_workload_identity(self):
        step = yaml.safe_load((ROOT / '.github/workflows/deploy-core.yml').read_text())['jobs']['deploy']['steps'][0]
        self.assertEqual(step['env']['WORKLOAD_IDENTITY'], '${{ vars.CORE_WORKLOAD_IDENTITY }}')
        run = step['run']
        self.assertIn('HttpPutResponseHopLimit <= $hops', run)
        self.assertIn('enforced) hops=1', run)
        self.assertLess(run.index('describe-instances'), run.index('ssm send-command'))
        policy = json.loads((ROOT / 'tools/deploy/core-iam-policy.json').read_text())
        self.assertIn('ec2:DescribeInstances', [s['Action'] for s in policy['Statement']])


    def test_sandbox_boundary_of_the_shipped_stack_lacks_nothing(self):
        model = sandbox_model()
        self.assertEqual(host.sandbox_boundary(model, model), [])

    def test_sandbox_boundary_names_each_missing_control_and_no_value(self):
        model = sandbox_model()
        model['networks']['sandbox_network'] = {'driver': 'bridge'}
        model['services']['other'] = {'networks': {'sandbox_network': None}}
        model['services']['sandbox'].update(
            privileged=True, cap_add=['SYS_ADMIN'], devices=[{'source': '/dev/fuse'}],
            device_cgroup_rules=['c 10:229 rwm'], ports=[{'target': 8000}])
        unresolved = {'services': {'sandbox': {'env_file': [{'path': '/runtime/.env'}]}}}
        self.assertEqual(host.sandbox_boundary(model, unresolved), [
            'network sandbox_network is not internal',
            'network sandbox_network has no isolated gateway mode',
            'network sandbox_network is shared with other',
            'the sandbox is privileged',
            'the sandbox has added capabilities',
            'the sandbox has devices',
            'the sandbox has device rules',
            'the sandbox publishes ports',
            'the sandbox reads an env_file',
        ])
        self.assertEqual(host.sandbox_boundary({'services': {'sandbox': {}}}, None),
                         ['the sandbox has no network of its own',
                          "the sandbox keeps Docker's default capabilities",
                          'env_file could not be checked'])
        model = sandbox_model()
        model['networks']['sandbox_network']['enable_ipv6'] = True
        del model['networks']['sandbox_network']['driver_opts'][
            'com.docker.network.bridge.gateway_mode_ipv6']
        self.assertEqual(host.sandbox_boundary(model, model),
                         ['network sandbox_network has no isolated gateway mode'])

    def test_sandbox_boundary_report_never_stops_a_deployment_or_prints_a_value(self):
        model = sandbox_model()
        model['services']['sandbox']['environment'] = {'SECRET': 'not-for-the-log'}
        for response in (json.dumps(model), RuntimeError('docker compose failed (exit 1)')):
            with self.subTest(response=type(response).__name__), \
                    patch.object(host, 'compose', side_effect=[response]) as compose, \
                    patch('builtins.print') as printed:
                host.report_sandbox_boundary(model)
            self.assertEqual(compose.call_args.args, ('config', '--format', 'json', '--no-env-resolution'))
            lines = [call.args[0] for call in printed.call_args_list]
            expected = 'nothing missing' if isinstance(response, str) else 'env_file could not be checked'
            self.assertEqual(lines, [f'Sandbox boundary: {expected}'])
            self.assertNotIn('not-for-the-log', ''.join(lines))


if __name__ == '__main__':
    unittest.main()
