"""Whole deployments of Core on a host that is played here: what Docker, Compose, MySQL and the release's own
checks would answer, and what a deployment makes of that host. No Docker daemon or AWS account required."""
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

import _paths
from test_core_deployment import HEAD, load

ROOT = _paths.ROOT
host = load('core-production')
KEY = 'a key that no answer of a deployment may hold'
WRITERS = ('api', 'ingestion-worker')
#: The migrations of the release before: each revision with the text of its file.
KNOWN = {'aa01': 'the first', 'aa02': 'the second'}


def more_room(tables):
    """A migration that the release before can go on with."""
    tables['notes'] = {'id': 'int NO 0', 'text': 'text YES NULL'}
    tables['agents']['colour'] = 'text YES NULL'


def less_room(tables):
    """One that takes what the release before reads."""
    del tables['agents']['name']


class Release:
    """What one version of the four images holds and does."""

    def __init__(self, version, contents, known=KNOWN, effects=None, starts=True, accepted=True, reaches=True):
        self.version, self.contents = version, contents
        self.known, self.effects = dict(known), effects or {}
        self.starts, self.accepted, self.reaches = starts, accepted, reaches

    def digests(self):
        return {s: 'sha256:' + hashlib.sha256(f'{s} {self.contents[s]}'.encode()).hexdigest() for s in host.SERVICES}


def release(version, content, only=host.SERVICES, **what):
    return Release(version, {s: content if s in only else 'first' for s in host.SERVICES}, **what)


class Host:
    """A production host, its registry and its database, as far as a deployment meets them."""

    def __init__(self, root):
        self.root, self.state = root / 'runtime', root / 'state'
        self.root.mkdir()
        self.images, self.registry, self.made, self.containers, self.trial = {}, {}, {}, {}, None
        self.commands, self.unknown, self.seconds, self.free, self.busy = [], [], 0.0, 20 * 1024**3, 0
        self.database = {'revision': 'aa02', 'tables': {'agents': {'id': 'int NO 0', 'name': 'text NO 0'}},
                         'rows': {'agents': ['Ada', 'Bob']}}
        self.before_command = lambda command: None
        # Containers that were made and never started, and a migration that goes on by itself.
        self.left, self.pending, self.dumps_end = {}, None, b'\n-- Dump completed on a day\n'
        first = release('1.98.0', 'first')
        self.publish(first)
        services = {s: {'image': ref} for s, ref in host.refs('1.98.0', first.digests()).items()}
        services['coding-egress'] = {'image': services['api']['image']}
        for service in WRITERS:
            services[service]['environment'] = {'DATABASE_URL': 'mysql+pymysql://api:secret@db:3306/entities'}
        services.update({s: {'image': f'{s}:1'} for s in ('db', 'redis', 'qdrant', 'nginx', 'otel-collector')})
        self.write(host.BASE, {'services': services})
        # As the base file of the host is written: one line for the image of each service.
        (self.root / host.BASE).write_text(''.join(
            ['services:\n'] + [f'  {name}:\n' + ''.join(f'    {key}: {json.dumps(value) if key != "image" else value}\n'
                                                       for key, value in said.items())
                               for name, said in services.items()]))
        self.write(host.BILLING, {})
        self.write(host.PRODUCTION, {})
        self.images.update(self.registry)
        for service in services:
            self.start(service, self.effective([host.BASE])['services'][service])

    def write(self, name, document):
        (self.root / name).write_text(yaml.safe_dump(document))

    def publish(self, made):
        for service, digest in made.digests().items():
            self.registry[f'{host.REPO}{service}:{made.version}@{digest}'] = digest
            if service == 'api' or digest not in self.made:
                self.made[digest] = made
        return made

    def effective(self, files):
        model = {'services': {}, 'networks': {}, 'volumes': {}}
        for file in files:
            document = yaml.safe_load((self.root / file).read_text()) or {}
            for kind, there in model.items():
                for name, said in (document.get(kind) or {}).items():
                    for key, value in said.items():
                        old = there.setdefault(name, {}).get(key)
                        there[name][key] = {**old, **value} if isinstance(old, dict) else value
        return model

    def start(self, service, settings):
        image = self.images.get(settings['image'], settings['image'])
        made, state = self.made.get(image), 'healthy'
        if service == 'api' and made:
            # Its image migrates before it starts, and ends at a revision that it does not know.
            if 'entrypoint' not in settings and self.database['revision'] not in made.known:
                state = 'ended'
            elif not made.starts:
                state = 'ended'
        self.seconds += 1
        self.containers[service] = {'id': f'{service}-{len(self.commands)}-{self.seconds}', 'image': image,
                                    'settings': settings, 'state': state}

    def running(self, service):
        return self.containers[service]['state'] not in ('stopped', 'removed')

    def runs(self, service):
        """The release whose image a service runs."""
        return self.made[self.containers[service]['image']]

    def told(self, *words):
        """The places of the commands that hold all these words."""
        return [n for n, command in enumerate(self.commands) if all(word in command for word in words)]

    # ---------------------------------------------------------------- what the programs answer
    def run(self, command, timeout=None, input=None, env=None, stdout=None, stderr=None, **_):
        self.commands.append(tuple(command))
        self.seconds += 1
        self.before_command(command)
        answer = self.answer(list(command), input, env or {})
        if answer is None:
            self.unknown.append(command)
        status, said = answer if isinstance(answer, tuple) else (0, answer or '')
        return subprocess.CompletedProcess(command, status, said, '')

    def answer(self, command, given, env):
        if command[0] == 'curl':
            if self.containers['api']['state'] != 'healthy':
                return 22, ''
            return HEAD if '-D' in command else json.dumps({'status': 'healthy', 'database': True})
        if command[0] == '/usr/bin/sudo':
            return ''
        known = {'compose': self.compose, 'exec': self.exec, 'run': self.in_a_container, 'image': self.image}
        if command[1] in known:
            return known[command[1]](command[2:], given, env)
        return self.docker(command[1], command[2:])

    def docker(self, name, rest):
        by_id = {container['id']: container for container in self.containers.values()}
        if name == 'inspect':
            if 'Config.Cmd' in rest[1]:
                return 'null'
            if 'State.Running' in rest[1]:
                return {'healthy': 'true 0 healthy', 'restarting': 'true 3 healthy'}.get(
                    by_id[rest[2]]['state'], 'false 0 healthy')
            return '\n'.join(by_id[cid]['image'] for cid in rest[2:])
        if name == 'pull':
            if rest[0] not in self.registry:
                return 1, 'manifest unknown'
            self.images[rest[0]] = self.registry[rest[0]]
            return ''
        if name == 'tag':
            self.images[rest[1]] = rest[0]
            return ''
        if name == 'ps':
            return self.left.get(rest[-1].rpartition('=')[2], '') if 'status=created' in rest else '\n'.join(by_id)
        if name == 'logs':
            return 'started\nTraceback (most recent call last)\n  a word of a customer\n'
        if name == 'wait':
            if self.pending is None:
                return 1, 'No such container'
            self.pending()
        if name == 'container' and rest[-1] == host.TRIAL:
            self.trial = None
        if name == 'container':
            self.left = {service: cid for service, cid in self.left.items() if cid not in rest}
        return '' if name in ('diff', 'network', 'container', 'system', 'wait') else None

    def image(self, rest, _given, _env):
        if rest[0] == 'inspect':
            found = self.images.get(rest[-1])
            return found if found else (1, 'no such image')
        if rest[0] == 'ls':
            return '\n'.join(f'{ref.split(":")[0]} {ref.split(":")[1].split("@")[0]} {found} {found}'
                             for ref, found in self.images.items() if ref.startswith(host.REPO))
        names = [ref for ref, found in self.images.items() if rest[-1] in (ref.split('@')[0], found)]
        if len(names) != 1:
            return 1, 'in use by other names'
        del self.images[names[0]]
        return ''

    def compose(self, rest, _given, env):
        files = [rest[n + 1] for n, word in enumerate(rest) if word == '-f']
        words = rest[len(rest) - rest[::-1].index('-f') + 1:]
        model = self.effective(files)
        if words[0] == 'config':
            return json.dumps(model)
        if words[0] == 'ps':
            if words[1] == '-q':
                return self.containers[words[2]]['id'] if self.running(words[2]) else ''
            return '\n'.join(s for s in self.containers if self.running(s))
        if words[0] == 'up':
            settings = model['services'][words[-1]]
            if settings['image'] not in self.images and ':' + '1' != settings['image'][-2:]:
                return 1, 'no such image'
            if words[-1] in self.left:
                return 1, 'the name is in use by another container'
            self.start(words[-1], settings)
        elif words[0] == 'stop':
            for service in words[1:]:
                self.containers[service]['state'] = 'stopped'
        elif words[0] == 'start':
            self.containers[words[1]]['state'] = 'healthy'
        elif words[0] == 'run':
            return self.upgrade(self.made[self.images[model['services']['api']['image']]], self.database)
        else:
            return None
        return ''

    @staticmethod
    def upgrade(made, database):
        steps = list(made.known)
        for revision in steps[steps.index(database['revision']) + 1:]:
            effect = made.effects.get(revision)
            if effect:
                try:
                    effect(database['tables'])
                except RuntimeError:
                    return 1, 'the statement failed'
            database['revision'] = revision
        return ''

    def exec(self, rest, _given, _env):
        rest = [word for word in rest if word not in ('-w', '/app')]
        cid, program, words = rest[0], rest[1], rest[2:]
        if cid == host.TRIAL or cid == self.containers['db']['id']:
            if program == 'mysqladmin':
                return ''
            return self.query(self.trial if cid == host.TRIAL else self.database, words[-1])
        service = next((s for s, container in self.containers.items() if container['id'] == cid), None)
        if service is None or self.containers[service]['state'] != 'healthy':
            return 1, 'the container does not run'
        if program in ('supervisorctl', '/usr/bin/supervisorctl'):
            return 'fastapi RUNNING\ndocument_worker RUNNING\nquery_worker RUNNING'
        if program == 'curl':
            return 'ok'
        if program == 'alembic':
            return f'{self.database["revision"]} (head)'
        if 'replay_deletions' in ' '.join(words):
            return ''
        if words[:2] == ['-m', host.CHECKS]:
            if words[2] == 'in-flight':
                self.busy = max(0, self.busy - 1)
                return json.dumps({'runs': self.busy, 'requests': 0, 'documents': 0})
            there = self.runs(service).reaches
            return int(not there), json.dumps({'database': True, 'redis': there, 'qdrant': True})
        return '' if words[1].startswith('import socket') else self.migrations(self.runs(service), words[1])

    @staticmethod
    def migrations(made, code):
        if code == host.MIGRATION_HASH:
            return hashlib.sha256(json.dumps(made.known).encode()).hexdigest()
        if code == host.MIGRATIONS:
            return json.dumps({revision: [f'{revision}.py', text] for revision, text in made.known.items()})
        return None

    def in_a_container(self, rest, given, _env):
        if host.TRIAL in rest and '--detach' in rest:
            self.trial = {}
            return ''
        ref = next(word for word in rest if word.startswith(host.REPO))
        made, words = self.made[self.images[ref]], rest[rest.index(ref) + 1:]
        if 'acceptance' in words:
            assert given == KEY and KEY not in ' '.join(rest)
            # It asks the public address, so what it finds is what runs behind it.
            accepted = self.containers['api']['state'] == 'healthy' and self.runs('api').accepted
            return int(not accepted), json.dumps({'attempts': 1} if accepted else {'failed': 'HTTPStatusError 502'})
        if 'projectdavid_platform.runtime_deployment' in words:
            runtime = Path(next(word for word in rest if word.endswith(':/runtime')).rpartition(':')[0])
            services = words[-1].split(',')
            (runtime / host.RECONCILED).write_text(yaml.safe_dump(
                {'services': {s: {'mem_limit': f'limit of {made.version}'} for s in services}}))
            return json.dumps({'release': made.version, 'taken': {s: ['mem_limit'] for s in services},
                               'left': {'db': ['mem_limit']}, 'asks': [], 'warnings': ['a word for the operator']})
        if words[-2:] == ['upgrade', 'head']:
            return self.upgrade(made, self.trial)
        return f'{list(made.known)[-1]} (head)' if words == ['heads'] else self.migrations(made, words[-1])

    def query(self, database, statement):
        tables = database.get('tables', {})
        if 'alembic_version' in statement:
            return database['revision']
        if 'collation_database' in statement:
            return 'utf8mb4\tutf8mb4_bin'
        if 'DATA_LENGTH' in statement:
            return '1000'
        if 'DATABASE `entities`' in statement:
            database.clear()
            return ''
        if 'FROM COLUMNS' in statement:
            return '\n'.join('\t'.join((table, name, *said.split())) + '\t\t\t\t.'
                             for table, columns in tables.items() for name, said in columns.items())
        if 'COUNT(*)' in statement:
            return '\n'.join(f'{table}\t{len(rows)}\t{rows}' for table, rows in database['rows'].items())
        return '' if re.search('FROM (TABLE|CHECK|REFERENTIAL)_CONSTRAINTS|FROM TRIGGERS', statement) else None

    @contextlib.contextmanager
    def popen(self, command, stdin=None, stdout=None, **_):
        """``mysqldump`` and ``mysql``, with the database as the text that goes through the pipe."""
        self.commands.append(tuple(command))
        cid = next(word for word in command if word in (host.TRIAL, self.containers['db']['id']))
        database, pipe = self.trial if cid == host.TRIAL else self.database, io.BytesIO()
        if stdout == subprocess.PIPE and stdin is None:
            pipe.write(json.dumps(database).encode() + self.dumps_end)
            pipe.seek(0)
        yield SimpleNamespace(stdin=pipe, stdout=pipe, returncode=0)
        if stdin is not None:
            database.update(json.loads(pipe.getvalue().splitlines()[0]))


@unittest.skipUnless(sys.platform == 'linux', 'the deployment runs on Linux')
class DeploymentScenarios(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.host = Host(directory)
        key = directory / 'key'
        host.write_own(key, KEY)
        self.settings = directory / 'settings.json'
        self.allow()
        clock = SimpleNamespace(monotonic=lambda: self.host.seconds, time=lambda: 1_800_000_000 + self.host.seconds,
                                sleep=lambda seconds: setattr(self.host, 'seconds', self.host.seconds + seconds))
        when = lambda: time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(1_800_000_000 + self.host.seconds))  # noqa: E731
        for name, value in (('ROOT', self.host.root), ('STATE', self.host.state), ('SETTINGS', self.settings),
                            ('time', clock), ('now', when), ('limit_logs', lambda: None), ('IDENTITY_CONFIG', directory / 'none')):
            self.enterContext(patch.object(host, name, value))
        self.enterContext(patch.object(host.subprocess, 'run', self.host.run))
        self.enterContext(patch.object(host.subprocess, 'Popen', self.host.popen))
        self.enterContext(patch.object(host.shutil, 'disk_usage', lambda _: SimpleNamespace(free=self.host.free)))
        handler = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, handler)
        self.addCleanup(lambda: self.assertEqual(self.host.unknown, []))

    def allow(self, **more):
        """Write the settings of the host, with its acceptance and its one service of the platform's."""
        self.settings.write_text(json.dumps({
            'migrate': True, 'platform_services': ['nginx'],
            'acceptance': {'address': 'https://api.example', 'key_file': str(self.settings.with_name('key')),
                           'model': 'a-model'}, **more}))
        self.settings.chmod(0o600)

    def start(self, *arguments):
        """The program as the SSM document calls it: its output, and the error that it ended with."""
        said, error = io.StringIO(), None
        with patch.object(sys, 'argv', ['core-production.py', *arguments]), contextlib.redirect_stdout(said):
            try:
                host.main()
            except (Exception, SystemExit) as raised:
                error = raised
        self.assertNotIn(KEY, said.getvalue())
        return said.getvalue(), error

    def deploy(self, made, *arguments, apply=True):
        self.host.publish(made)
        digests = [word for s, digest in made.digests().items() for word in (f'--{s}', digest)]
        self.said, error = self.start('--version', made.version, *digests, *(['--apply'] if apply else []), *arguments)
        return error

    def line(self):
        """What the last deployment said for a program to read."""
        return json.loads(next(line for line in reversed(self.said.splitlines())
                               if line.startswith('CORE_DEPLOYMENT ')).partition(' ')[2])

    def record(self):
        return json.loads((self.host.state / self.line()['record'] / 'state.json').read_text())

    def ids(self):
        return {service: container['id'] for service, container in self.host.containers.items()}

    def files(self):
        return {path.name: path.read_text() for path in self.host.root.iterdir()}

    def untouched(self, ids, files):
        self.assertEqual((self.ids(), self.files()), (ids, files))

    def refused(self, error, words, ids, files):
        """Nothing on the host is different after a deployment that was refused."""
        self.assertRegex(str(error), words)
        self.untouched(ids, files)
        self.assertFalse(list(self.host.state.glob('deployment-*')))

    # ---------------------------------------------------------------- a release that is good
    def test_a_complete_release_goes_live_and_is_proved_from_outside(self):
        ids = self.ids()
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        moved = {*host.SERVICES, 'coding-egress', 'nginx'}
        self.assertEqual({s for s, cid in self.ids().items() if cid != ids[s]}, moved)
        self.assertEqual(self.host.runs('api').version, '1.99.0')
        # The proxy comes last, when what it passes on is ready.
        started = [command[-1] for command in self.host.commands if '--force-recreate' in command]
        self.assertEqual(started[-1], 'nginx')
        self.assertEqual(len(self.host.told('acceptance')), 2)
        line, record = self.line(), self.record()
        self.assertEqual((line['status'], line['version'], line['acceptance']), ('deployed', '1.99.0', {'attempts': 1}))
        self.assertEqual(line['images'], release('1.99.0', 'second').digests())
        self.assertEqual(record['definitions']['taken'], {'nginx': ['mem_limit']})
        self.assertEqual(record['tracebacks']['api'], 1)
        # The release before stays, by a name of its own, and nothing older does.
        before = release('1.98.0', 'first').digests()
        for service in host.SERVICES:
            self.assertEqual(self.host.images[f'projectdavid-core-rollback:{service}'], before[service])

    def test_the_proxy_starts_last_whatever_else_takes_a_definition(self):
        self.allow(platform_services=['nginx', 'otel-collector'])
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        started = [command[-1] for command in self.host.commands if '--force-recreate' in command]
        self.assertEqual(started[-2:], ['otel-collector', 'nginx'])

    def test_what_everybody_can_read_says_nothing_of_the_customers_or_the_host(self):
        self.host.busy = 3
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        for private in ('Traceback', 'customer', 'mem_limit', 'operator', 'secret', 'runs', 'documents'):
            self.assertNotIn(private, self.said)
        self.assertEqual(self.record()['definitions']['left'], {'db': ['mem_limit']})
        self.assertEqual(self.said.count('Waiting for work in flight'), 2)

    def test_a_partial_release_leaves_the_other_services_alone(self):
        self.allow(platform_services=[])
        ids = self.ids()
        self.assertIsNone(self.deploy(release('1.99.0', 'second', only=('router',))))
        self.assertEqual({s for s, cid in self.ids().items() if cid != ids[s]}, {'router'})

    def test_a_release_that_runs_already_changes_nothing(self):
        made = release('1.99.0', 'second')
        self.assertIsNone(self.deploy(made))
        ids, files, images = self.ids(), self.files(), dict(self.host.images)
        self.assertIsNone(self.deploy(made))
        self.untouched(ids, files)
        # The way back to the release before is still there.
        self.assertEqual(self.host.images, images)
        self.assertEqual(self.line()['status'], 'deployed')

    def test_without_the_hosts_settings_only_images_move(self):
        self.settings.unlink()
        ids = self.ids()
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        self.assertEqual({s for s, cid in self.ids().items() if cid != ids[s]}, {*host.SERVICES, 'coding-egress'})
        for word in ('acceptance', 'in-flight', 'tag', 'connections', host.TRIAL):
            self.assertEqual(self.host.told(word), [], word)
        self.assertNotIn(host.RECONCILED, self.files())
        late = release('1.100.0', 'third', known={**KNOWN, 'aa03': 'the third'}, effects={'aa03': more_room})
        self.assertRegex(str(self.deploy(late)), 'separate migration approval required')

    def test_looking_ahead_changes_nothing_and_says_what_is_left(self):
        ids, files = self.ids(), self.files()
        self.assertIsNone(self.deploy(release('1.99.0', 'second'), apply=False))
        self.untouched(ids, files)
        self.assertIn('a word for the operator', self.said)
        self.assertEqual(list(self.host.state.glob('*-*')), [])

    # ---------------------------------------------------------------- the platform's definitions
    def test_definitions_of_the_platform_arrive_for_the_named_services_alone(self):
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        limits = {s: c['settings'].get('mem_limit') for s, c in self.host.containers.items()}
        self.assertEqual({s: limit for s, limit in limits.items() if limit}, {'nginx': 'limit of 1.99.0'})
        # The next release brings its own, also where nothing else moves.
        ids = self.ids()
        self.assertIsNone(self.deploy(Release('1.99.1', release('1.99.0', 'second').contents)))
        self.assertEqual(self.host.containers['nginx']['settings']['mem_limit'], 'limit of 1.99.1')
        self.assertEqual({s for s, cid in self.ids().items() if cid != ids[s]}, {'nginx'})

    def test_definitions_that_the_operator_wrote_by_hand_are_not_taken_away(self):
        self.host.write(host.RECONCILED, {'services': {'redis': {'mem_limit': 'by hand'}}})
        ids, files = self.ids(), self.files()
        error = self.deploy(release('1.99.0', 'second'))
        self.refused(error, r'beyond what is approved: redis \(mem_limit\)', ids, files)
        # Where no service is named, the file is not this deployment's.
        self.allow(platform_services=[])
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        self.assertEqual(self.files()[host.RECONCILED], files[host.RECONCILED])

    # ---------------------------------------------------------------- what is refused beforehand
    def test_an_image_that_the_registry_does_not_hold_stops_the_deployment(self):
        ids, files, made = self.ids(), self.files(), release('1.99.0', 'second')
        self.host.publish(made)
        del self.host.registry[host.refs('1.99.0', made.digests())['router']]
        with patch.object(self.host, 'publish'):
            self.refused(self.deploy(made), 'docker pull failed', ids, files)

    def test_too_little_room_stops_the_deployment_and_says_what_to_do(self):
        ids, files = self.ids(), self.files()
        self.host.free = 4 * 1024**3
        error = self.deploy(release('1.99.0', 'second'))
        self.refused(error, 'Less than 5 GiB free before pull .*docker image rm, never a volume', ids, files)
        self.assertEqual(self.host.told('pull'), [])

    def test_an_older_release_is_refused(self):
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        ids, files = self.ids(), self.files()
        self.assertRegex(str(self.deploy(release('1.98.0', 'first'))), 'downgrade refused')
        self.untouched(ids, files)

    def test_a_release_that_cannot_be_asked_from_outside_is_not_begun(self):
        """The same check has to pass against what runs now, or nobody could tell a bad release from a check
        that fails for another reason, an account without credit for example."""
        ids, files = self.ids(), self.files()
        self.host.runs('api').accepted = False
        self.refused(self.deploy(release('1.99.0', 'second')), 'Acceptance before the deployment: HTTPStatusError 502',
                     ids, files)

    def test_a_host_that_changes_in_the_meantime_is_left_alone(self):
        def change(command):
            if 'in-flight' in command:
                self.host.write(host.PRODUCTION, {'services': {'redis': {'mem_limit': 'somebody was here'}}})
        self.host.before_command = change
        ids = self.ids()
        self.assertRegex(str(self.deploy(release('1.99.0', 'second'))), 'changed during preflight')
        self.assertEqual(self.ids(), ids)

    def test_two_deployments_never_run_at_once(self):
        ids, files = self.ids(), self.files()

        def second(command):
            self.host.before_command = lambda command: None
            self.refused(self.deploy(release('1.100.0', 'third')), 'temporarily unavailable', ids, files)
        self.host.before_command = second
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))

    def test_a_preparation_that_took_too_long_is_not_gone_on_with(self):
        """Or Systems Manager would end the deployment on its way back."""
        def slowly(command):
            if 'acceptance' in command:
                self.host.seconds += host.LATEST_START
        self.host.before_command, ids, files = slowly, self.ids(), self.files()
        self.refused(self.deploy(release('1.99.0', 'second')), 'run it again', ids, files)

    def test_settings_that_are_wrong_stop_everything(self):
        ids, files = self.ids(), self.files()
        for wrong, words in (({'migrates': True}, 'not known: migrates'), ({'migrate': 'yes'}, 'cannot be: migrate'),
                             ({'platform_services': ['db']}, 'platform_services'), ({'quiet_seconds': 9999}, 'quiet'),
                             ({'acceptance': {'address': 'http://api.example', 'key_file': '/k', 'model': 'm'}},
                              'acceptance')):
            self.allow(**wrong)
            self.refused(self.deploy(release('1.99.0', 'second')), words, ids, files)
        self.allow()
        self.settings.chmod(0o622)
        self.refused(self.deploy(release('1.99.0', 'second')), 'closed to everybody else', ids, files)
        self.settings.chmod(0o600)
        self.settings.with_name('key').chmod(0o644)
        self.refused(self.deploy(release('1.99.0', 'second')), 'key has to be a regular file', ids, files)

    # ---------------------------------------------------------------- the database
    def with_migration(self, effect=more_room, version='1.99.0', content='second', **what):
        return release(version, content, known={**KNOWN, 'aa03': 'the third'}, effects={'aa03': effect}, **what)

    def test_a_database_at_its_head_is_not_touched(self):
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        self.assertEqual(self.host.told(host.DUMP) + self.host.told('stop') + self.host.told('upgrade'), [])

    def test_a_migration_is_tried_on_a_copy_then_made_behind_a_backup(self):
        before = json.loads(json.dumps(self.host.database))
        self.assertIsNone(self.deploy(self.with_migration()))
        self.assertEqual(self.host.database['revision'], 'aa03')
        self.assertEqual(self.line()['migrated'], 'aa02 to aa03')
        # The copy first; then whoever writes stands still while the backup is made and the database changes.
        copied, saved = self.host.told(host.DUMP)
        tried, made = self.host.told('upgrade', 'head')
        stopped = self.host.told('stop')[0]
        self.assertEqual(sorted((copied, tried, stopped, saved, made)), [copied, tried, stopped, saved, made])
        self.assertEqual(self.host.commands[stopped][-2:], WRITERS)
        self.assertTrue(all(self.host.running(service) for service in WRITERS))
        folder = self.host.state / self.line()['record']
        with host.gzip.open(folder / 'database.sql.gz') as dumped:
            self.assertEqual(json.loads(dumped.readline()), before)
        self.assertEqual(self.record()['database']['sha256'], host.hash_of(folder / 'database.sql.gz'))
        self.assertEqual(stat_of(folder / 'database.sql.gz'), 0o600)
        self.assertEqual(list(self.host.state.glob('preflight-*')), [])
        self.assertIsNone(self.host.trial)

    def test_a_revision_that_the_release_does_not_know_stops_the_deployment(self):
        self.host.database['revision'] = 'bb01'
        ids, files = self.ids(), self.files()
        self.refused(self.deploy(release('1.99.0', 'second')), 'does not know the revision of the database, bb01',
                     ids, files)

    def test_an_edited_migration_of_an_earlier_release_stops_the_deployment(self):
        ids, files = self.ids(), self.files()
        made = release('1.99.0', 'second', known={**KNOWN, 'aa01': 'the first, tidier'})
        self.refused(self.deploy(made), r'not the same in the new image: aa01\.py', ids, files)

    def test_a_migration_that_fails_on_the_copy_is_not_begun(self):
        def fails(tables):
            raise RuntimeError
        ids, files, database = self.ids(), self.files(), json.loads(json.dumps(self.host.database))
        self.refused(self.deploy(self.with_migration(fails)), 'docker run failed .*migration-trial.log', ids, files)
        self.assertEqual(self.host.database, database)
        self.assertEqual(list(self.host.state.glob('preflight-*')), [])

    def test_a_migration_that_ends_elsewhere_on_the_copy_is_not_begun(self):
        ids, files = self.ids(), self.files()
        with patch.object(Host, 'upgrade', lambda *_: ''):
            self.refused(self.deploy(self.with_migration()), 'does not end at the head of the new image', ids, files)

    def test_a_copy_that_is_not_whole_stops_a_migration(self):
        ids, files, self.host.dumps_end = self.ids(), self.files(), b'\nINSERT INTO'
        self.refused(self.deploy(self.with_migration()), 'could not be written to a file as a whole', ids, files)

    def test_a_migration_that_the_release_before_could_not_go_on_with_needs_a_person(self):
        ids, files = self.ids(), self.files()
        self.refused(self.deploy(self.with_migration(less_room)), 'A person can start it with --one-way', ids, files)
        # Nor one that leaves the columns and changes what stands in them.
        made = self.with_migration(lambda tables: self.host.trial['rows'].update(agents=['ADA', 'BOB']))
        self.refused(self.deploy(made), 'A person can start it with --one-way', ids, files)

    def test_a_migration_that_goes_on_by_itself_ends_before_anything_starts_on_it(self):
        made, files = self.with_migration(), self.files()

        def cut(command):
            if host.MIGRATION in command and 'upgrade' in command:
                self.host.pending = lambda: self.host.upgrade(made, self.host.database)
                raise RuntimeError('The deployment was told to stop')
        self.host.before_command = cut
        self.taken_back(self.deploy(made), 'told to stop', {**files, host.NEWER_DATABASE: host.START_AS_IT_IS})
        self.assertEqual(self.host.database['revision'], 'aa03')

    # ---------------------------------------------------------------- a release that is not good
    def taken_back(self, error, words, files):
        self.assertRegex(str(error), words)
        self.assertEqual(self.files(), files)
        self.assertEqual(self.host.runs('api').version, '1.98.0')
        self.assertEqual({c['state'] for c in self.host.containers.values()}, {'healthy'})
        self.assertEqual(self.line()['status'], 'rolled back')
        self.assertRegex(self.line()['reason'], words)

    def test_a_release_that_does_not_start_is_taken_back(self):
        files = self.files()
        error = self.deploy(release('1.99.0', 'second', starts=False))
        self.taken_back(error, 'Readiness deadline exceeded', files)
        # What its containers said is kept for a person, closed to everybody else.
        evidence = self.host.state / self.line()['record'] / 'api.log'
        self.assertIn('a word of a customer', evidence.read_text())
        self.assertEqual(stat_of(evidence), 0o600)

    def test_a_release_that_starts_and_does_not_serve_a_customer_is_taken_back(self):
        files = self.files()
        self.taken_back(self.deploy(release('1.99.0', 'second', accepted=False)),
                        'Acceptance after the deployment: HTTPStatusError 502', files)
        self.taken_back(self.deploy(release('1.99.1', 'third', reaches=False)),
                        'does not reach its stores: redis', files)

    def test_a_release_whose_container_starts_again_and_again_is_taken_back(self):
        def restarts(command):
            if 'connections' in command:
                self.host.containers['coding-egress']['state'] = 'restarting'
        self.host.before_command, files = restarts, self.files()
        self.taken_back(self.deploy(release('1.99.0', 'second')), 'coding-egress: the container did not stay up', files)

    def test_a_failed_release_can_be_tried_again(self):
        made = release('1.99.0', 'second', accepted=False)
        self.assertIsNotNone(self.deploy(made))
        made.accepted = True
        self.assertIsNone(self.deploy(made))
        self.assertEqual(self.host.runs('api').version, '1.99.0')

    def test_the_release_before_goes_on_with_the_database_of_a_later_one(self):
        files = self.files()
        error = self.deploy(self.with_migration(accepted=False))
        # It starts without its own migrations, which would end at a revision that they do not know.
        self.taken_back(error, 'Acceptance after', {**files, host.NEWER_DATABASE: host.START_AS_IT_IS})
        self.assertEqual(self.host.database['revision'], 'aa03')
        self.assertEqual(self.host.containers['api']['settings']['entrypoint'], ['/usr/bin/supervisord', '-n'])
        # The next release that is good starts as ever.
        self.assertIsNone(self.deploy(self.with_migration(version='1.99.1', content='third')))
        self.assertNotIn(host.NEWER_DATABASE, self.files())
        self.assertNotIn('entrypoint', self.host.containers['api']['settings'])

    def test_a_migration_that_stopped_halfway_is_looked_at_before_anything_starts_on_it(self):
        def halfway(tables):
            more_room(tables)
            if tables is self.host.database['tables']:
                raise RuntimeError
        files = self.files()
        self.taken_back(self.deploy(self.with_migration(halfway)), 'docker compose failed', files)

        def half_of_a_change(tables):
            if tables is self.host.database['tables']:
                less_room(tables)
                raise RuntimeError
            more_room(tables)
        made = release('1.99.1', 'third', known={**KNOWN, 'aa04': 'another'}, effects={'aa04': half_of_a_change})
        self.assertRegex(str(self.deploy(made)), 'Automatic rollback blocked')
        self.assertEqual(self.line()['status'], 'needs a person')

    def test_a_database_whose_contents_have_changed_is_not_started_on_either(self):
        def other_words(tables):
            for database in (self.host.trial, self.host.database):
                if database and database['tables'] is tables:
                    database['rows'].update(agents=['ADA', 'BOB'])
        self.allow(platform_services=[])
        error = self.deploy(self.with_migration(other_words, accepted=False), '--one-way')
        self.assertRegex(str(error), 'Automatic rollback blocked')
        self.assertEqual(self.line()['status'], 'needs a person')
        # A person goes back with the database of before, and the service is open again after it.
        _, error = self.start('--recover', 'latest', '--restore-database')
        self.assertIsNone(error)
        self.assertEqual(self.host.database['rows'], {'agents': ['Ada', 'Bob']})
        self.assertEqual({c['state'] for c in self.host.containers.values()}, {'healthy'})

    def test_a_deployment_that_is_told_to_stop_goes_back_and_ends(self):
        handlers, files = [], self.files()

        def stop(command):
            if '--force-recreate' in command and command[-1] == 'router':
                handlers.append(signal.getsignal(signal.SIGTERM))
                if len(handlers) == 1:
                    handlers[0](signal.SIGTERM, None)
        self.host.before_command = stop
        self.taken_back(self.deploy(release('1.99.0', 'second')), 'told to stop', files)
        # Told again on the way back, it goes on: a host in between serves nobody.
        self.assertEqual(handlers[1:], [signal.SIG_IGN])

    def test_what_an_interrupted_start_left_is_not_in_the_way(self):
        self.host.left = {'router': 'made-and-never-started'}
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        self.assertEqual(self.host.left, {})

    def test_what_cannot_be_taken_back_by_itself_is_taken_back_by_a_person(self):
        before, files = json.loads(json.dumps(self.host.database)), self.files()
        error = self.deploy(self.with_migration(less_room, accepted=False), '--one-way')
        self.assertRegex(str(error), 'Automatic rollback blocked')
        name = self.line()['record']
        self.assertEqual(self.line()['status'], 'needs a person')
        self.assertIn(f'--recover {name} --restore-database', self.said)
        # Nothing else is deployed before that.
        self.assertRegex(str(self.deploy(release('1.100.0', 'third'))), f'{name} has not ended')
        _, error = self.start('--recover', 'latest')
        self.assertRegex(str(error), 'cannot go on with the database as it is now')

        self.host.database['rows']['agents'].append('Cy, made since')
        self.said, error = self.start('--recover', 'latest', '--restore-database')
        self.assertIsNone(error)
        self.assertEqual((self.host.database, self.files()), (before, files))
        self.assertEqual(self.host.runs('api').version, '1.98.0')
        self.assertEqual({c['state'] for c in self.host.containers.values()}, {'healthy'})
        self.assertEqual(self.line()['status'], 'recovered')
        # What was written since is kept in a file, and what was deleted since is deleted again.
        later = next((self.host.state / name).glob('database-until-*.sql.gz'))
        with host.gzip.open(later) as dumped:
            self.assertIn('Cy, made since', dumped.readline().decode())
        replayed = self.host.commands[self.host.told('--since')[0]]
        self.assertEqual(replayed[-1], self.record()['database']['began'])
        self.assertIsNone(self.deploy(release('1.100.0', 'third')))

    def test_a_deployment_that_was_cut_off_comes_before_the_next_one(self):
        class Killed(BaseException):
            """As a signal that no program can catch: nothing of the deployment runs after it."""

        def kill(command):
            if '--force-recreate' in command and command[-1] == 'router':
                raise Killed
        self.host.before_command, files = kill, self.files()
        with patch.object(host, 'take_back', side_effect=Killed), patch.object(host, 'finish'), \
             patch.object(host, 'keep_evidence'), self.assertRaises(Killed):
            self.deploy(release('1.99.0', 'second'))
        self.host.before_command = lambda command: None
        self.assertNotEqual(self.files(), files)
        self.assertRegex(str(self.deploy(release('1.99.0', 'second'))), r'has not ended \(applying\)')
        self.said, error = self.start('--recover', 'latest')
        self.assertIsNone(error)
        self.assertEqual((self.files(), self.host.runs('api').version), (files, '1.98.0'))
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))

    def test_going_back_needs_the_images_of_before(self):
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        ref = host.refs('1.98.0', release('1.98.0', 'first').digests())['api']
        del self.host.images[ref]
        ids, files = self.ids(), self.files()
        _, error = self.start('--recover', 'latest')
        self.assertRegex(str(error), f'pull {re.escape(ref)} first')
        self.untouched(ids, files)
        self.host.images[ref] = self.host.registry[ref]
        _, error = self.start('--recover', 'latest')
        self.assertIsNone(error)
        self.assertEqual(self.host.runs('api').version, '1.98.0')

    def test_old_records_and_copies_of_the_database_do_not_stay(self):
        self.host.state.mkdir()
        for n in range(12):
            folder = self.host.state / f'deployment-{n:02}'
            folder.mkdir()
            (folder / 'state.json').write_text('{"status": "deployed"}')
            (folder / 'database.sql.gz').write_text('a copy')
            age = 1_800_000_000 - (40 - 3 * n) * 86400
            os.utime(folder / 'database.sql.gz', (age, age))
            os.utime(folder, (age, age))
        left = self.host.state / 'preflight-cut'
        left.mkdir()
        (left / 'copy.sql.gz').write_text('a copy')
        self.assertIsNone(self.deploy(release('1.99.0', 'second')))
        self.assertFalse(left.exists())
        self.assertEqual(len(list(self.host.state.glob('deployment-*'))), 10)
        self.assertFalse((self.host.state / 'deployment-03/database.sql.gz').exists())
        self.assertTrue((self.host.state / 'deployment-04/database.sql.gz').exists())


#: What stands for the programs that the workflow calls: each notes how it was called and answers as the
#: test says.
PROGRAM = '''#!{python}
import json, os, pathlib, sys
folder = pathlib.Path({folder!r})
name, words = os.path.basename(sys.argv[0]), sys.argv[1:]
with (folder / 'calls').open('a') as calls:
    calls.write(json.dumps([name, *words]) + '\\n')
answers = json.loads((folder / 'answers.json').read_text())
key = name if name != 'aws' else words[1]
found = answers.get(key, '')
if isinstance(found, list):
    found, rest = found[0], found[1:]
    (folder / 'answers.json').write_text(json.dumps({{**answers, key: rest or [found]}}))
if found is None:
    sys.exit(254)
print(found if isinstance(found, str) else json.dumps(found))
'''


@unittest.skipUnless(shutil.which('bash') and shutil.which('jq'), 'the step is written for bash and jq')
class WorkflowScenarios(unittest.TestCase):
    """The step of the workflow that gives a release to the host, with AWS played here."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ('aws', 'curl', 'sleep'):
            (self.folder / name).write_text(PROGRAM.format(python=sys.executable, folder=str(self.folder)))
            (self.folder / name).chmod(0o755)
        workflow = yaml.safe_load((ROOT / '.github/workflows/deploy-core.yml').read_text())
        self.step = workflow['jobs']['deploy']['steps'][0]
        self.said = {'record': 'deployment-1', 'version': '1.99.0', 'status': 'deployed', 'services': ['api', 'nginx'],
                     'images': {'api': 'sha256:' + 'a' * 64}, 'started': 'then', 'finished': 'now'}

    def start(self, status='Success', reached='Online', command='command-1', said=(), **settings):
        said = {**self.said, **dict(said)}
        answer = {'Status': status, 'StandardOutputContent': f'Pulling\nCORE_DEPLOYMENT {json.dumps(said)}\n',
                  'StandardErrorContent': 'an error'}
        (self.folder / 'answers.json').write_text(json.dumps({
            'curl': {'value': 'a token'}, 'describe-instance-information': reached, 'send-command': command,
            'get-command-invocation': [None, {'Status': 'InProgress'}, answer]}))
        given = {name: '' for name in self.step['env']}
        given.update(AWS_REGION='eu-west-1', AWS_ROLE_ARN='arn:role', INSTANCE_ID='i-1', VERSION='1.99.0',
                     SOURCE='c' * 40, ACTIONS_ID_TOKEN_REQUEST_TOKEN='t', ACTIONS_ID_TOKEN_REQUEST_URL='https://token',
                     GITHUB_RUN_ID='7', GITHUB_SERVER_URL='https://github.example', GITHUB_REPOSITORY='o/r',
                     GITHUB_STEP_SUMMARY=str(self.folder / 'summary'), PATH=f'{self.folder}:{os.environ["PATH"]}',
                     TMPDIR=str(self.folder))
        given.update(settings)
        for left in ('calls', 'summary'):
            (self.folder / left).unlink(missing_ok=True)
        done = subprocess.run(['bash', '-e', '-c', self.step['run']], env=given, capture_output=True, text=True,
                              timeout=60)
        calls = (self.folder / 'calls')
        self.calls = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
        self.assertEqual(list(self.folder.glob('tmp.*')), [])  # the token of this run
        return done

    def sent(self):
        return [call for call in self.calls if 'send-command' in call]

    def summary(self):
        path = self.folder / 'summary'
        return path.read_text() if path.exists() else ''

    def test_a_release_that_goes_live_is_told_in_the_summary(self):
        done = self.start()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.sent()), 1)
        self.assertIn('## Core 1.99.0: deployed', self.summary())
        for row in ('| Services started again | api, nginx |', f'| Source | {"c" * 40} |',
                    f'| Image of api | sha256:{"a" * 64} |', '| Record on the host | deployment-1 |'):
            self.assertIn(row, self.summary())
        self.assertNotIn('Migration', self.summary())

    def test_a_deployment_that_failed_never_reports_success(self):
        for status in ('Failed', 'TimedOut', 'Cancelled', 'Undeliverable'):
            self.assertNotEqual(self.start(status=status).returncode, 0, status)
        # Nor where the program says otherwise than Systems Manager.
        done = self.start(said={'status': 'rolled back', 'reason': 'no | answer'}, ALERT_TOPIC_ARN='arn:topic')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('## Core 1.99.0: rolled back', self.summary())
        self.assertIn('| Reason | no   answer |', self.summary())
        told = next(call for call in self.calls if 'publish' in call)
        self.assertIn('https://github.example/o/r/actions/runs/7', told)

    def test_an_instance_that_is_not_reached_gets_no_command(self):
        for reached in ('ConnectionLost', 'None'):
            done = self.start(reached=reached)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn('nothing was deployed', done.stderr)
            self.assertEqual(self.sent(), [])
        # A role that may not ask does not stop a deployment.
        done = self.start(reached=None)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('was not checked', done.stdout)

    def test_a_document_or_a_setting_that_is_not_there_fails_the_run(self):
        done = self.start(command=None)
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse([call for call in self.calls if 'get-command-invocation' in call])
        for missing in ('AWS_REGION', 'AWS_ROLE_ARN', 'INSTANCE_ID'):
            self.assertNotEqual(self.start(**{missing: ''}).returncode, 0, missing)
            self.assertEqual(self.calls, [], missing)

    def test_the_switch_and_the_branch_decide_whether_a_job_runs(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/deploy-core.yml').read_text())['jobs']
        for job in jobs.values():
            self.assertIn("vars.CORE_DEPLOY_ENABLED == 'true' && github.ref == 'refs/heads/main'",
                          ' '.join(job['if'].split()))


def stat_of(path):
    return path.stat().st_mode & 0o777


if __name__ == '__main__':
    unittest.main()
