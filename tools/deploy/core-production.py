#!/usr/bin/env python3
"""Host-local Core deployment. No cloud credentials, no builds, no volume operations.

    core-production.py --version X.Y.Z --api sha256:... --router ... --sandbox ... --ingestion-worker ... [--apply]
    core-production.py --recover latest|deployment-NAME [--restore-database]

It gives Core's services the images of one release, checks that release, and puts back what was there
when a check fails. What it may do besides stands in a file of this host (SETTINGS; RELEASING.md,
"Deployment"): migrate the database, take the platform's definitions of other services, wait for work in
flight, and prove the release as a customer would. Without that file it does none of this.
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import NamedTuple
from urllib.parse import urlsplit

ROOT, PROJECT = Path('/home/ubuntu/projectdavid-runtime'), 'projectdavid-runtime'
STATE = Path('/var/lib/projectdavid-core-deploy')
SETTINGS = Path('/etc/projectdavid/core-deployment.json')
BASE, BILLING, PRODUCTION = 'docker-compose.yml', '.projectdavid-billing.yml', 'docker-compose.production.yml'
# What a release's platform package says of a service and the host's own file does not (`pdavid` writes
# the same file), and how an API starts on a database that a later release has migrated.
RECONCILED, NEWER_DATABASE = '.projectdavid-reconciled.yml', '.projectdavid-newer-database.yml'
SERVICES = ('sandbox', 'api', 'router', 'ingestion-worker')
REPO = 'thanosprime/projectdavid-core-'
# A release is about 6 GB of images; a pull below this much free space is refused.
MINIMUM_FREE = 5 * 1024**3
# Services that run the API's image with an entry point of their own (the coding proxies, the
# agent egress plane and SearxNG's relay): each moves with the API, pinned to the same image.
API_IMAGE = re.compile(re.escape(REPO) + r'api:[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:@sha256:[0-9a-f]{64})?')
# The agent egress plane's socket for Core, as the API's container mounts it.
PLANE = 'agent-egress'
PLANE_SOCKET = '/run/agent-egress/core.sock'
# Run by the images themselves: what a release brings along for its own deployment.
CHECKS = 'src.api.entities_api.cli.deployment'
CARRIED = '/opt/projectdavid/siblings/locked/platform'
# The stores of the customers' data. No deployment takes definitions for them or starts them again.
STORES = ('db', 'qdrant', 'redis')
# The container in which a release asks the public address for what a customer does.
ACCEPTANCE = 'projectdavid-core-acceptance'
# The container that migrates the database.
MIGRATION = 'projectdavid-core-migration'
# The SSM document ends a deployment after 2,100 seconds. What changes the host begins before this
# second of it, or not at all, so that the way back has its time too.
LATEST_START = 1000
NAME = re.compile(r'[a-z0-9][a-z0-9_-]*')
# Workload identities and the metadata firewall (spec 019): a Compose file beside the others
# turns them on, and the host's preflight decides whether a deployment may go ahead.
IDENTITY_OVERLAYS = ('docker-compose.workload-identity.yml',
                     'docker-compose.workload-identity-interim.yml')
IDENTITY_CONFIG = Path('/etc/projectdavid/workload-identity.json')
IDENTITY_PREFLIGHT = Path('/usr/local/lib/projectdavid/workload_preflight.py')
IDENTITY_SOCKETS = '/run/projectdavid/workload-credentials'
# What the API tells every browser, and for how many seconds it asks for HTTPS where the host's
# configuration does not say (spec 001, FR-027): as in the API's services/security_headers.py.
HEADERS = {'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'same-origin'}
HTTPS_ONLY, HTTPS_ONLY_SECONDS = 'Strict-Transport-Security', '300'
# This host keeps a log for at most 30 days (spec 001, FR-033). Docker limits the log of a container
# by its size alone, the journal keeps what the disk has room for, and the system's own rotation
# keeps up to five weeks. Each path with its mode and its text. What the host notes of itself (its
# packages, who signed in to it) is not a log of the service and stays with the system's rotation.
CONTAINER_LOGS = '/var/lib/docker/containers'
CONTAINER_LOG = PurePosixPath(CONTAINER_LOGS, 'id', 'id-json.log')
# How the name of a file ends that logrotate passes over in its directory (its "taboo" endings).
NOT_READ = re.compile(r'(,v|~|\.(bak|cfsaved|disabled|new|old|orig|swp|(dpkg|rhn-cfg-tmp|ucf)-[^.]*'
                      r'|(pac|rpm)(new|orig|save)))$')
SYSTEM_LOGS = ' -o '.join(f"-name '{name}.*'" for name in (
    'syslog', 'messages', 'debug', 'auth.log', 'cron.log', 'daemon.log', 'kern.log', 'mail.log',
    'ufw.log', 'user.log'))
LOG_LIMITS = {
    'etc/logrotate.d/projectdavid-containers': (0o644, f'''# Written by the Core deployment.
{CONTAINER_LOGS}/*/*-json.log {{
    weekly
    rotate 3
    maxage 30
    dateext
    copytruncate
    compress
    missingok
}}
'''),
    'etc/systemd/journald.conf.d/projectdavid.conf': (0o644, '''# Written by the Core deployment.
[Journal]
MaxRetentionSec=30day
MaxFileSec=1day
'''),
    # A rotated file covers a week: once its last line is 23 days old, its first one is 30. Docker
    # keeps a second file of a container (max-file) until the first is full once more. The copies of the
    # database from before a migration go too, if no deployment has taken them away.
    'etc/cron.daily/projectdavid-logs': (0o755, f'''#!/bin/sh
# Written by the Core deployment.
find /var/log -maxdepth 1 -type f -mtime +22 \\
    \\( {SYSTEM_LOGS} \\) -delete
find {CONTAINER_LOGS} -mindepth 2 -maxdepth 2 -type f -mtime +22 -name '*-json.log.*' -delete
[ ! -d {STATE} ] || find {STATE} -mindepth 2 -maxdepth 2 -type f -mtime +28 -name '*.sql.gz' -delete
'''),
}
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
VERSION = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+')
REVISION = re.compile(r'^([0-9a-f]+)(?: \(head\))?$', re.M)
# Run inside the API images; do not read env files or connect to the DB.
MIGRATION_HASH = '''import hashlib,pathlib
root=pathlib.Path('/app')
paths=sorted((root/'migrations').rglob('*.py'))+[root/'alembic.ini']
assert any(p.parent.name=='versions' for p in paths)
h=hashlib.sha256()
for p in paths:
    h.update(str(p.relative_to(root)).encode()+b'\\0'+p.read_bytes()+b'\\0')
print(h.hexdigest())'''
# Each revision that an image knows: the name of its file, and the hash of that.
MIGRATIONS = '''import hashlib,json,pathlib
from alembic.config import Config
from alembic.script import ScriptDirectory
paths={r.revision:pathlib.Path(r.path) for r in ScriptDirectory.from_config(Config('alembic.ini')).walk_revisions()}
print(json.dumps({r:[p.name,hashlib.sha256(p.read_bytes()).hexdigest()] for r,p in paths.items()}))'''


class Allowed(NamedTuple):
    """What this host lets a deployment do besides the exchange of images."""
    # Whether it may bring the database to the head of the new release.
    migrate: bool = False
    # The services whose definitions it takes from the release's platform package.
    platform_services: tuple[str, ...] = ()
    # How long it waits for Runs and documents in flight before it stops a service.
    quiet_seconds: int = 600
    # The public address, the file with the key of an ordinary account, and the model of the
    # acceptance: {"address": "https://...", "key_file": "/etc/...", "model": "..."}.
    acceptance: dict | None = None


def own_text(path, others):
    """The text of a file of the user that deploys, to which nobody else has the rights ``others``."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & others:
        raise RuntimeError(f'{path} has to be a regular file of this user, closed to everybody else '
                           f'(chmod {0o777 & ~others & 0o644:o})')
    return path.read_text()


def read_settings():
    """What SETTINGS allows, or None where the host has no such file."""
    if not SETTINGS.exists():
        return None
    given = json.loads(own_text(SETTINGS, 0o022))
    unknown = sorted(set(given) - set(Allowed._fields))
    if unknown:
        raise RuntimeError(f'{SETTINGS} has settings that are not known: {", ".join(unknown)}')
    allowed = Allowed(**{**given, 'platform_services': tuple(given.get('platform_services', ()))})
    services, asked = allowed.platform_services, allowed.acceptance
    right = {
        'migrate': isinstance(allowed.migrate, bool),
        'platform_services': all(isinstance(s, str) and NAME.fullmatch(s) and s not in STORES for s in services),
        'quiet_seconds': isinstance(allowed.quiet_seconds, int) and 0 <= allowed.quiet_seconds <= LATEST_START,
        'acceptance': asked is None or (
            isinstance(asked, dict) and set(asked) == {'address', 'key_file', 'model'}
            and re.fullmatch(r'https://[A-Za-z0-9.-]+(:[0-9]+)?', asked['address'])
            and asked['key_file'].startswith('/') and re.fullmatch(r'[\w./:-]+', asked['model'])),
    }
    wrong = sorted(name for name, fits in right.items() if not fits)
    if wrong:
        raise RuntimeError(f'{SETTINGS} has settings that cannot be: {", ".join(wrong)}')
    return allowed


def write_own(path, text):
    """Write a file that nobody else can read."""
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as stream:
        stream.write(text)


def run(*args, timeout=300, evidence=None, **more):
    """What a program answers. ``evidence`` is the file that gets its words when it fails."""
    result = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, timeout=timeout, check=False, **more)
    if result.returncode:
        # Compose errors can contain interpolated credentials. Do not log raw output.
        if evidence:
            write_own(evidence, result.stdout + result.stderr)
        raise RuntimeError(f'{args[0]} {args[1]} failed (exit {result.returncode})'
                           + (f'; see {evidence}' if evidence else ''))
    return result.stdout.strip()


def compose(*args, staged=None, timeout=300, **more):
    """Docker Compose with this host's files, in their order. ``staged`` names files that are not in their
    place yet, each with where it stands, or with None for one that goes."""
    chosen = {name: name for name in (RECONCILED, *IDENTITY_OVERLAYS, NEWER_DATABASE) if (ROOT / name).is_file()}
    chosen.update({name: name for name in (BASE, BILLING, PRODUCTION)})
    chosen.update(staged or {})
    order = (BASE, RECONCILED, BILLING, PRODUCTION, *IDENTITY_OVERLAYS, NEWER_DATABASE)
    files = [arg for name in order if chosen.get(name) for arg in ('-f', str(chosen[name]))]
    folder = ('--project-directory', str(ROOT)) if staged else ()
    return run('docker', 'compose', '-p', PROJECT, *folder, *files, *args, timeout=timeout, **more)


def image_id(ref):
    return run('docker', 'image', 'inspect', '--format', '{{.Id}}', ref)


def container(service):
    cid = compose('ps', '-q', service)
    if not cid or '\n' in cid:
        raise RuntimeError(f'{service}: expected exactly one running container')
    return cid


def live_id(service):
    return run('docker', 'inspect', '--format', '{{.Image}}', container(service))


def refs(version, digests):
    if not VERSION.fullmatch(version) or set(digests) != set(SERVICES):
        raise ValueError('Invalid version or service set')
    if not all(DIGEST.fullmatch(d) for d in digests.values()):
        raise ValueError('Invalid image digest')
    return {s: f'{REPO}{s}:{version}@{digests[s]}' for s in SERVICES}


def companions(configuration):
    """The services other than the API that run the API's image, in name order. Each must run
    exactly the API's configured image: another version of it is an ambiguous pin."""
    services = configuration['services']
    api = services['api']['image']
    found = []
    for name in sorted(services):
        image = services[name].get('image') or ''
        if name == 'api' or not API_IMAGE.fullmatch(image):
            continue
        if image != api:
            raise RuntimeError(f'{name}: runs another version of the API image')
        found.append(name)
    return tuple(found)


def replace_images(text, targets, others=()):
    """Pin each service's image line; the API's image has one line for the API and one for each
    of its companions (``others``), and no other count is accepted."""
    for service, ref in targets.items():
        pattern = rf'(?m)^(    image: ){re.escape(REPO + service)}:[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:@sha256:[0-9a-f]{{64}})?[ \t]*$'
        text, count = re.subn(pattern, lambda m: m[1] + ref, text)
        expected = 1 + len(others) if service == 'api' else 1
        if count != expected:
            raise RuntimeError(f'{service}: expected exactly {expected} image pin(s) in base compose')
    return text


def config(staged=None):
    return json.loads(compose('config', '--format', 'json', **({'staged': staged} if staged else {})))


SUPERVISOR_CAPABILITIES = frozenset({'DAC_OVERRIDE', 'KILL', 'SETGID', 'SETUID'})


def sandbox_boundary(model, unresolved):
    """What the sandbox's container boundary lacks in the effective configuration (spec 013,
    INV-SBX-11): names of controls and services only, never a value, for the configuration holds
    credentials. ``unresolved`` is the configuration with its ``env_file`` entries kept, or None
    where Compose cannot give it."""
    services = model.get('services') or {}
    sandbox = services.get('sandbox') or {}
    missing = []
    networks = sorted(sandbox.get('networks') or {})
    if not networks or sandbox.get('network_mode'):
        missing.append('the sandbox has no network of its own')
    for name in networks:
        network = (model.get('networks') or {}).get(name) or {}
        if not network.get('internal'):
            missing.append(f'network {name} is not internal')
        options = network.get('driver_opts') or {}
        families = ('ipv4', 'ipv6') if network.get('enable_ipv6') else ('ipv4',)
        if any(options.get(f'com.docker.network.bridge.gateway_mode_{family}') != 'isolated'
               for family in families):
            missing.append(f'network {name} has no isolated gateway mode')
        others = sorted(other for other, service in services.items()
                        if other not in ('sandbox', 'api') and name in (service.get('networks') or {}))
        if others:
            missing.append(f'network {name} is shared with ' + ', '.join(others))
    if sandbox.get('privileged'):
        missing.append('the sandbox is privileged')
    # Every capability dropped but the four of the image's supervisor (INV-SBX-09).
    dropped = 'ALL' in (sandbox.get('cap_drop') or [])
    if not dropped:
        missing.append("the sandbox keeps Docker's default capabilities")
    if set(sandbox.get('cap_add') or []) - (SUPERVISOR_CAPABILITIES if dropped else set()):
        missing.append('the sandbox has added capabilities')
    for key, what in (('devices', 'the sandbox has devices'),
                      ('device_cgroup_rules', 'the sandbox has device rules'),
                      ('ports', 'the sandbox publishes ports')):
        if sandbox.get(key):
            missing.append(what)
    if unresolved is None:
        missing.append('env_file could not be checked')
    elif ((unresolved.get('services') or {}).get('sandbox') or {}).get('env_file'):
        missing.append('the sandbox reads an env_file')
    return missing


def report_sandbox_boundary(model):
    """Say what the sandbox's boundary lacks. It does not stop a deployment: a deployment changes
    image pins only, and whether the boundary is required is the maintainer's decision."""
    try:
        unresolved = json.loads(compose('config', '--format', 'json', '--no-env-resolution'))
    except (RuntimeError, ValueError, subprocess.TimeoutExpired):
        unresolved = None
    for what in sandbox_boundary(model, unresolved) or ['nothing missing']:
        print(f'Sandbox boundary: {what}', flush=True)


def atomic_write(path, data):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink():
        raise RuntimeError('Compose file must be a regular file')
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.core-deploy-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), stat.S_IMODE(info.st_mode))
            os.fchown(stream.fileno(), info.st_uid, info.st_gid)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def db_revision():
    current = run('docker', 'exec', '-w', '/app', container('api'), 'alembic', 'current')
    revisions = REVISION.findall(current)
    if len(revisions) != 1:
        raise RuntimeError('Expected exactly one current database revision')
    return revisions[0]


# The stack's own database, asked as root with the password that its container holds, so that none
# stands on a command line.
MYSQL = 'export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"; exec '
DUMP = (MYSQL + 'mysqldump -uroot --single-transaction --quick --routines --events --triggers --hex-blob '
        '--no-tablespaces --set-gtid-purged=OFF "$1"')
# The server that holds a copy of the database for as long as a migration is tried.
TRIAL = 'projectdavid-core-trial'
# What a release knows of its database: where each kind of thing stands, and what is said of it by its
# table and its name.
SHAPE = {
    'column': ('COLUMNS WHERE TABLE_SCHEMA', 'TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, '
                                             'EXTRA, COLLATION_NAME, GENERATION_EXPRESSION'),
    'constraint': ('TABLE_CONSTRAINTS WHERE TABLE_SCHEMA', 'TABLE_NAME, CONSTRAINT_NAME, CONSTRAINT_TYPE'),
    'check': ('CHECK_CONSTRAINTS WHERE CONSTRAINT_SCHEMA', "'', CONSTRAINT_NAME, CHECK_CLAUSE"),
    'reference': ('REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA',
                  'TABLE_NAME, CONSTRAINT_NAME, REFERENCED_TABLE_NAME, UPDATE_RULE, DELETE_RULE'),
    'trigger': ('TRIGGERS WHERE TRIGGER_SCHEMA',
                'EVENT_OBJECT_TABLE, TRIGGER_NAME, ACTION_TIMING, EVENT_MANIPULATION, ACTION_STATEMENT'),
}
# The API's image brings its database to the newest revision that it knows when it starts, and ends at one
# that it does not know. A release that goes on with a later database starts without that step.
START_AS_IT_IS = """# Written by the Core deployment: the database has the migrations of a later release, which this
# one can go on with. The next deployment that succeeds takes this file away.
services:
  api:
    entrypoint: ["/usr/bin/supervisord", "-n"]
    command: []
"""


def query(cid, database, statement):
    """The rows that a statement gives, each a list of texts."""
    answer = run('docker', 'exec', cid, 'sh', '-c', MYSQL + 'mysql -uroot -N -B "$1" -e "$2"', 'sh',
                 database, statement, timeout=600)
    return [line.split('\t') for line in answer.splitlines()]


def stack_database(model):
    """The name of the API's database, which has to be the one of this stack."""
    environment = model['services']['api'].get('environment') or {}
    address = urlsplit(str(environment.get('DATABASE_URL') or ''))
    name = address.path.lstrip('/')
    if address.hostname != 'db' or not NAME.fullmatch(name):
        raise RuntimeError("The API's database is not the one of this stack; migrate it by hand")
    return name


def revision_in(cid, database):
    rows = query(cid, database, 'SELECT version_num FROM alembic_version')
    if len(rows) != 1:
        raise RuntimeError('Expected exactly one current database revision')
    return rows[0][0]


def stored_revision(model):
    """The revision by the database itself: an API that did not start cannot say it."""
    return revision_in(container('db'), stack_database(model))


def dump(cid, database, target):
    """Write the whole database to a file and read that back: when it was begun, and its hash."""
    began = now()
    command = ['timeout', '900', 'docker', 'exec', cid, 'sh', '-c', DUMP, 'sh', database]
    with (open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as file,
          gzip.open(file, 'wb', compresslevel=1) as packed,
          subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as source):
        shutil.copyfileobj(source.stdout, packed, 1 << 20)
    end = b''
    with gzip.open(target) as packed:
        while block := packed.read(1 << 20):
            end = (end + block)[-200:]
    if source.returncode or b'\n-- Dump completed' not in end:
        raise RuntimeError('The database could not be written to a file as a whole')
    return {'began': began, 'sha256': hash_of(target)}


def hash_of(path):
    digest = hashlib.sha256()
    with path.open('rb') as file:
        while block := file.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def load(cid, database, dumped):
    """Fill a database from a file that ``dump`` wrote."""
    command = ['timeout', '1200', 'docker', 'exec', '-i', cid, 'sh', '-c', MYSQL + 'mysql -uroot "$1"', 'sh', database]
    with (gzip.open(dumped) as packed,
          subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL) as sink):
        shutil.copyfileobj(packed, sink.stdin, 1 << 20)
    if sink.returncode:
        raise RuntimeError('The database could not be filled from the file')


def shape(cid, database):
    """Every column, constraint and trigger, by its kind, its table and its name."""
    found = {}
    for kind, (where, columns) in SHAPE.items():
        for row in query(cid, 'information_schema', f"SELECT {columns}, '.' FROM {where} = '{database}'"):
            found[kind, row[0], row[1]] = row[2:]
    return found


def contents(cid, database, known):
    """How many rows each table of ``known`` has, and a number over what its columns hold."""
    tables = {}
    for kind, table, name in sorted(known):
        if kind == 'column' and table != 'alembic_version':
            tables.setdefault(table, []).append(f"IFNULL(CRC32(`{name}`), 'none')")
    parts = (f"SELECT '{table}', COUNT(*), COALESCE(SUM(CRC32(CONCAT_WS('|', {', '.join(columns)}))), 0) "
             f'FROM `{table}`' for table, columns in tables.items())
    return query(cid, database, ' UNION ALL '.join(parts))


def only_adds(before, after):
    """Whether the release of ``before`` can go on with ``after``: all that it knows is as it was, and
    what is new asks nothing of it."""
    if any(after.get(key) != said for key, said in before.items()):
        return False
    tables = {table for _, table, _ in before}
    for (kind, table, name), said in after.items():
        # A new check is known by its table's constraint, which has the same name.
        if (kind, table, name) in before or kind == 'check':
            continue
        if table not in tables:
            # A row of a new table that keeps a known one from being deleted is in the way as well.
            if kind == 'reference' and said[0] in tables and said[2] not in ('CASCADE', 'SET NULL'):
                return False
            continue
        # A row that the release before writes says nothing of a column that it does not know.
        if kind != 'column' or (said[1] == 'NO' and said[2] == 'NULL' and 'GENERATED' not in said[3]):
            return False
    return True


def remove_trial():
    """Take the trial's server away, with the volume that its image made for it, and its network."""
    for command in (('container', 'rm', '--force', '--volumes', TRIAL), ('network', 'rm', TRIAL)):
        with contextlib.suppress(RuntimeError, subprocess.TimeoutExpired):
            run('docker', *command)


@contextlib.contextmanager
def trial_server(cid, database, dumped):
    """A server of the same image and options that holds ``dumped``, on a network that reaches nothing
    else: the password of its root."""
    image = run('docker', 'inspect', '--format', '{{.Image}}', cid)
    options = json.loads(run('docker', 'inspect', '--format', '{{json .Config.Cmd}}', cid)) or []
    password = secrets.token_hex(24)
    remove_trial()
    try:
        run('docker', 'network', 'create', '--internal', TRIAL)
        run('docker', 'run', '--detach', '--name', TRIAL, '--network', TRIAL, '--memory', '2g', '--cpus', '1',
            '--env', 'MYSQL_ROOT_PASSWORD', image, *options, env={**os.environ, 'MYSQL_ROOT_PASSWORD': password})
        deadline = time.monotonic() + 180
        while True:
            # Over TCP, on which the server answers only once its first start is done.
            try:
                run('docker', 'exec', TRIAL, 'mysqladmin', '--protocol=tcp', '--host=127.0.0.1', 'ping', timeout=10)
                break
            except (RuntimeError, subprocess.TimeoutExpired):
                if time.monotonic() >= deadline:
                    raise RuntimeError('The server for a trial of the migration did not start') from None
                time.sleep(2)
        characters, order = query(cid, database, 'SELECT @@character_set_database, @@collation_database')[0]
        query(TRIAL, 'mysql', f'CREATE DATABASE `{database}` CHARACTER SET {characters} COLLATE {order}')
        load(TRIAL, database, dumped)
        yield password
    finally:
        remove_trial()


def try_migration(model, image, revision, head, stage):
    """Bring a copy of the database to ``head`` with the new image. What the migration is, how long it
    took, and whether the release before could go on with what it makes."""
    cid, database = container('db'), stack_database(model)
    size = int(query(cid, database, 'SELECT COALESCE(SUM(DATA_LENGTH + INDEX_LENGTH), 0) '
                                    'FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE()')[0][0])
    needed = 3 * size + 1024**3
    if shutil.disk_usage(stage).free < needed:
        raise RuntimeError(f'Less than {needed / 1024**3:.1f} GiB free for a trial of the migration on a copy')
    dump(cid, database, stage / 'copy.sql.gz')
    environment = model['services']['api'].get('environment') or {}
    write_own(stage / 'environment', ''.join(
        f'{name}={value}\n' for name, value in environment.items()
        if value is not None and '\n' not in str(value)))
    with trial_server(cid, database, stage / 'copy.sql.gz') as password:
        if revision_in(TRIAL, database) != revision:
            raise RuntimeError('The copy of the database has another revision than the database')
        before = shape(TRIAL, database)
        rows = contents(TRIAL, database, before)
        began = time.monotonic()
        run('docker', 'run', '--rm', '--network', TRIAL, '--env-file', str(stage / 'environment'),
            '--env', 'DATABASE_URL', '--workdir', '/app', '--entrypoint', 'alembic', image, 'upgrade', 'head',
            timeout=600, evidence=STATE / 'migration-trial.log',
            env={**os.environ, 'DATABASE_URL': f'mysql+pymysql://root:{password}@{TRIAL}:3306/{database}'})
        seconds = round(time.monotonic() - began, 1)
        if revision_in(TRIAL, database) != head:
            raise RuntimeError('The migration does not end at the head of the new image')
        after = shape(TRIAL, database)
        fits = only_adds(before, after) and contents(TRIAL, database, before) == rows
    return {'from': revision, 'to': head, 'trial_seconds': seconds, 'release_before_fits': fits}


def plan_migration(model, target, revision, heads, one_way, stage):
    """The migration that this release needs, tried on a copy, or None. What cannot go by itself is refused
    here, where nothing on the host has changed."""
    here = json.loads(run('docker', 'exec', '-w', '/app', container('api'), 'python', '-c', MIGRATIONS))
    there = json.loads(run('docker', 'run', '--rm', '--network', 'none', '-w', '/app', '--entrypoint', 'python',
                           target['api'], '-c', MIGRATIONS))
    if revision not in there:
        raise RuntimeError(f'The new image does not know the revision of the database, {revision}')
    edited = sorted(file[0] for known, file in here.items() if there.get(known) != file)
    if edited:
        raise RuntimeError(f'Released migrations are not the same in the new image: {", ".join(edited)}')
    if len(heads) != 1:
        raise RuntimeError(f'Expected exactly one head of the migrations, found {len(heads)}')
    if heads == [revision]:
        return None
    migration = try_migration(model, target['api'], revision, heads[0], stage)
    print(f'Migration tried on a copy of the database: {revision} to {heads[0]}', flush=True)
    if not migration['release_before_fits'] and not one_way:
        raise RuntimeError('The release before could not go on with the migrated database, so this deployment could '
                           'not be taken back by itself. A person can start it with --one-way')
    return migration


def writers(model):
    """The running services that hold the address of the database."""
    running = compose('ps', '--services', '--status', 'running').split()
    return [s for s in running if (model['services'].get(s, {}).get('environment') or {}).get('DATABASE_URL')]


def migrate(model, migration, folder, attempted):
    """Stop what writes, save the database of that moment, and bring it to its new head."""
    cid, database = container('db'), stack_database(model)
    stopped = writers(model)
    attempted += stopped
    record(folder, stopped=stopped)
    compose('stop', *stopped, timeout=900)
    record(folder, database={'name': database, **dump(cid, database, folder / 'database.sql.gz')})
    write_own(folder / 'shape.json', json.dumps([[*key, said] for key, said in shape(cid, database).items()]))
    compose('run', '--rm', '-T', '--no-deps', '--name', MIGRATION, '--entrypoint', 'alembic', 'api', 'upgrade', 'head',
            timeout=900, evidence=folder / 'migration.log')
    if revision_in(cid, database) != migration['to']:
        raise RuntimeError('The migration did not end at the head of the new image')


def end_migration():
    """A migration goes on when the program that waited for it is gone. Let it end before the database is
    looked at, or end it."""
    for command, seconds in ((('wait', MIGRATION), 120), (('container', 'rm', '--force', MIGRATION), 60)):
        with contextlib.suppress(RuntimeError, subprocess.TimeoutExpired):
            run('docker', *command, timeout=seconds)


def healthy(expected):
    for service, iid in expected.items():
        if live_id(service) != iid:
            raise RuntimeError(f'{service}: unexpected running image')
    health = json.loads(run('curl', '-fsS', '--max-time', '10', 'http://127.0.0.1/v1/health'))
    if health.get('status') != 'healthy' or health.get('database') is not True:
        raise RuntimeError('API/database health failed')
    if run('docker', 'exec', container('router'), 'curl', '-fsS', '--max-time', '10',
           'http://localhost:9100/_router/health') != 'ok':
        raise RuntimeError('Router health failed')
    status = run('docker', 'exec', container('sandbox'), 'supervisorctl', 'status')
    if not re.search(r'^fastapi\s+RUNNING\b', status, re.M):
        raise RuntimeError('Sandbox supervisor health failed')
    # Check the sandbox listener from the API container over the Compose network.
    run('docker', 'exec', container('api'), 'python', '-c',
        "import socket; socket.create_connection(('sandbox',8000),5).close()")
    ingestion_status = run('docker', 'exec', container('ingestion-worker'),
                           '/usr/bin/supervisorctl', '-c', '/etc/ingestion-supervisord.conf', 'status')
    for program in ('document_worker', 'query_worker'):
        if not re.search(rf'^{program}\s+RUNNING\b', ingestion_status, re.M):
            raise RuntimeError(f'Ingestion worker {program} health failed')
    # Check the internal query listener from the API container over the Compose network.
    run('docker', 'exec', container('api'), 'python', '-c',
        "import socket; socket.create_connection(('ingestion-worker',9011),5).close()")
    # The agent egress plane serves its socket where the API's container mounts it.
    if PLANE in expected:
        run('docker', 'exec', container('api'), 'python', '-c',
            f"import os,stat; assert stat.S_ISSOCK(os.stat({PLANE_SOCKET!r}).st_mode)")


def wait_healthy(expected, seconds=240):
    deadline = time.monotonic() + seconds
    while True:
        try:
            healthy(expected)
            return
        except (RuntimeError, ValueError, subprocess.TimeoutExpired):
            if time.monotonic() >= deadline:
                raise RuntimeError('Readiness deadline exceeded') from None
            time.sleep(5)


def missing_security_headers(model):
    """The security headers that the running API leaves out of an answer or says otherwise, by name.

    The answer is the one that the host's port 80 gives, so a proxy in front of the API counts too.
    A browser reads the first value of a header. With HSTS_MAX_AGE empty, or not a number of
    seconds, the operator has turned HTTPS only off, and nothing is asked of it."""
    expected = dict(HEADERS)
    seconds = (model['services']['api'].get('environment') or {}).get('HSTS_MAX_AGE')
    seconds = HTTPS_ONLY_SECONDS if seconds is None else str(seconds)
    if seconds.isascii() and seconds.isdigit():
        expected[HTTPS_ONLY] = f'max-age={seconds}'
    answer = run('curl', '-fsS', '--max-time', '10', '-o', '/dev/null', '-D', '-', 'http://127.0.0.1/v1/health')
    said = {}
    for line in answer.splitlines():
        name, colon, value = line.partition(':')
        if colon:
            said.setdefault(name.strip().lower(), value.strip())
    return [name for name, value in expected.items() if said.get(name.lower()) != value]


def require_security_headers(model):
    """A release whose API leaves one out is not done: the deployment fails and is taken back."""
    missing = missing_security_headers(model)
    if missing:
        raise RuntimeError('The API answers without its security headers: ' + ', '.join(missing))


def recreate(service):
    timeout = 900 if service == 'ingestion-worker' else 240
    # What an ``up`` that was cut off has made and never started is in the way of the next one.
    left = run('docker', 'ps', '--all', '--quiet', '--filter', 'status=created',
               '--filter', f'label=com.docker.compose.project={PROJECT}',
               '--filter', f'label=com.docker.compose.service={service}')
    if left:
        run('docker', 'container', 'rm', *left.split())
    compose('up', '-d', '--no-deps', '--pull', 'never', '--force-recreate', service, timeout=timeout)



def validate_platform_storage(model):
    """Validate production storage using Platform 1.54.0."""
    result = subprocess.run(
        [
            "/usr/bin/sudo", "-n", "-u", "ubuntu", "-H",
            "/home/ubuntu/venvs/projectdavid-platform-1.54.0/bin/python",
            "-I", "-B", "-c",
            "import json, sys; "
            "from importlib.metadata import version; "
            "from projectdavid_platform.runtime_storage import validate_storage; "
            "sys.exit(2) if version(\"projectdavid-platform\") != \"1.54.0\" else None; "
            "validate_storage(json.load(sys.stdin), \"s3\")",
        ],
        cwd=ROOT,
        input=json.dumps(model),
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )

    if result.returncode:
        raise RuntimeError("Platform production storage validation failed")

    print("Platform 1.54.0 storage validation passed", flush=True)


def identity_expected(model):
    """Whether this host is set up for workload identities: any sign of it means all of it."""
    if IDENTITY_CONFIG.exists() or any((ROOT / name).is_file() for name in IDENTITY_OVERLAYS):
        return True
    return any(str(mount.get('source', '')).startswith(IDENTITY_SOCKETS)
               for service in (model.get('services') or {}).values()
               for mount in service.get('volumes') or [])


def validate_workload_identity(model):
    """The host's preflight of spec 019: identities, sockets, firewall and containers."""
    if not identity_expected(model):
        return
    if not IDENTITY_PREFLIGHT.is_file():
        raise RuntimeError('Workload identity is set up but its preflight is not installed')
    result = subprocess.run(
        ['/usr/bin/python3', '-I', str(IDENTITY_PREFLIGHT)],
        cwd=ROOT, input=json.dumps(model), text=True, capture_output=True, timeout=600, check=False,
    )
    # The preflight prints the names of its checks and reasons, never a setting's value.
    print(result.stdout, end='', flush=True)
    if result.returncode:
        raise RuntimeError('Workload identity preflight failed')


def require_free_space(when):
    """Refuse a pull that the disk has no room for, and say what holds the space."""
    free = shutil.disk_usage(ROOT).free
    if free >= MINIMUM_FREE:
        return
    try:
        report = run('docker', 'system', 'df', timeout=60)
    except (RuntimeError, subprocess.TimeoutExpired):
        report = 'docker system df did not answer'
    raise RuntimeError(f'Less than {MINIMUM_FREE // 1024**3} GiB free {when} pull ({free / 1024**3:.1f} GiB free). '
                       'Remove images of earlier releases with docker image rm, never a volume, '
                       f'and deploy again.\n{report}')


def used_image_ids(refs_in_use):
    """The images that a container holds, in any state, and those of ``refs_in_use``."""
    containers = run('docker', 'ps', '--all', '--quiet', '--no-trunc').split()
    used = set()
    if containers:
        used.update(run('docker', 'inspect', '--format', '{{.Image}}', *containers).split())
    for ref in refs_in_use:
        try:
            used.add(image_id(ref))
        except RuntimeError:
            pass  # named by the configuration and not on the host: nothing to keep
    return used


def remove_image(reference):
    """``docker image rm`` without force: whether Docker did it."""
    try:
        run('docker', 'image', 'rm', reference)
        return True
    except (RuntimeError, subprocess.TimeoutExpired):
        return False


def prune_superseded_images(keep, refs_in_use):
    """After a deployment that passed, remove the images of earlier releases from the four
    repositories that this script deploys. Kept: ``keep`` (what runs now and what ran before,
    for a rollback), whatever a container holds and whatever the configuration names. No volume,
    no other repository and nothing by force. It never fails a deployment."""
    try:
        keep = set(keep) | used_image_ids(refs_in_use)
        repositories = {REPO + s for s in SERVICES}
        listed = run('docker', 'image', 'ls', '--no-trunc', '--digests',
                     '--format', '{{.Repository}} {{.Tag}} {{.Digest}} {{.ID}}')
        stale = {}
        for line in listed.splitlines():
            repository, tag, digest, iid = line.split()
            if repository in repositories and iid not in keep:
                # A pull by digest leaves no tag; its name is then the digest.
                name = f'{repository}:{tag}' if tag != '<none>' else f'{repository}@{digest}'
                stale.setdefault(iid, []).append(name)
        for iid, names in sorted(stale.items()):
            # By its id an image with one name goes at once. Docker refuses the id of one with
            # several names, so each of them is taken away instead.
            if remove_image(iid) or any([remove_image(name) for name in names]):
                print(f'Removed superseded image {iid}', flush=True)
            else:
                print(f'Superseded image kept, Docker would not remove it: {iid}', flush=True)
        free = shutil.disk_usage(ROOT).free / 1024**3
        print(f'Disk after cleanup: {free:.1f} GiB free', flush=True)
    except Exception as error:  # the release is live and verified: cleaning up is not part of it
        print(f'Superseded images were not removed: {error}', flush=True)


def put_limit(path, mode, text):
    """Put one limit in place and let its program take it. Whether it was new."""
    if path.is_file() and path.read_text() == text and stat.S_IMODE(path.stat().st_mode) == mode:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)
    try:
        if 'logrotate.d' in path.parts:
            run('logrotate', '--debug', str(path))
        elif 'journald.conf.d' in path.parts:
            run('systemctl', 'restart', 'systemd-journald')
    except Exception:
        # One bad file spoils every rotation of the host, and what is not there is tried again.
        path.unlink()
        raise
    return True


def names_the_containers(rules):
    """Whether these rules for logrotate name a log of a container, by its path or by a pattern."""
    lines = (line for line in rules.splitlines() if not line.lstrip().startswith('#'))
    words = (word.strip('"\'{') for line in lines for word in line.split())
    return any(word.startswith('/') and CONTAINER_LOG.match(word) for word in words)


def require_one_rotation(etc):
    """Of two rules for the same logs logrotate takes the first alone, which may keep them longer."""
    for path in [etc / 'logrotate.conf', *sorted((etc / 'logrotate.d').glob('*'))]:
        if (path.name != 'projectdavid-containers' and not NOT_READ.search(path.name)
                and path.is_file() and names_the_containers(path.read_text(errors='replace'))):
            raise RuntimeError(f'{path} has a rule for the logs of the containers too; remove it')


def limit_logs(root=Path('/')):
    """Put the limits of this host's logs in place, for a release that is live. A limit that is
    there already is left alone, each is tried by itself, and what goes wrong here is said and
    never fails a deployment: the next one tries it again."""
    written, failed = [], []
    for name, (mode, text) in LOG_LIMITS.items():
        try:
            if put_limit(root / name, mode, text):
                written.append(name)
        except Exception as error:
            failed.append(f'{name} ({error})')
    try:
        require_one_rotation(root / 'etc')
    except Exception as error:
        failed.append(str(error))
    if written or not failed:
        print(f'Limits of the logs: {", ".join(written) or "in place"}', flush=True)
    if failed:
        print(f'The limits of the logs are not all in place: {"; ".join(failed)}', flush=True)


def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def record(folder, **said):
    """Add to what the folder of a deployment says of it."""
    path = folder / 'state.json'
    write_own(path, json.dumps({**(json.loads(path.read_text()) if path.exists() else {}), **said}, indent=2))


def refuse_after_an_unfinished_one():
    """A deployment that was cut off, or that could not be taken back, comes before the next one. A look ahead
    that was cut off leaves nothing but its copies."""
    for path in STATE.glob('preflight-*'):
        shutil.rmtree(path, ignore_errors=True)
    for path in sorted(STATE.glob('deployment-*/state.json')):
        status = json.loads(path.read_text()).get('status')
        if status in ('applying', 'needs a person'):
            raise RuntimeError(f'{path.parent.name} has not ended ({status}): look at {path.parent}, then run this '
                               f'script with --recover {path.parent.name}, or give the folder another name once '
                               'this host is in order')


def asked(*command, timeout, **more):
    """Whether one of the release's own checks is satisfied, and the line of JSON that it ends with."""
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=timeout, check=False, **more)
    try:
        return result.returncode == 0, dict(json.loads(result.stdout.splitlines()[-1]))
    except (IndexError, ValueError, TypeError):
        return False, {}


def wait_for_quiet(seconds):
    """Wait until no Run, request or document is in flight, at most ``seconds``. What is then still
    there is cut off, as by any restart. An API of before this check cannot say."""
    deadline = time.monotonic() + seconds
    while True:
        answered, busy = asked('docker', 'exec', container('api'), 'python', '-m', CHECKS, 'in-flight', timeout=60)
        said = ', '.join(f'{count} {name}' for name, count in busy.items() if count) if answered else 'not known'
        if not answered or not said or time.monotonic() >= deadline:
            return said or 'none'
        print('Waiting for work in flight', flush=True)
        time.sleep(10)


def accept(image, asking, when):
    """Ask the public address for what a customer does, with the release's own check: a Run whose model works
    with the code interpreter. Its key goes in by its standard input."""
    command = ['docker', 'run', '--rm', '--interactive', '--name', ACCEPTANCE, '--read-only', '--tmpfs', '/tmp',
               '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--user', '65534:65534',
               '--env', 'HOME=/tmp', '--env', 'PYTHONDONTWRITEBYTECODE=1', '--entrypoint', 'python', image,
               '-m', CHECKS, 'acceptance', '--address', asking['address'], '--model', asking['model']]
    try:
        accepted, said = asked(*command, timeout=480, input=own_text(Path(asking['key_file']), 0o077))
    except subprocess.TimeoutExpired:
        accepted, said = False, {}
        with contextlib.suppress(RuntimeError, subprocess.TimeoutExpired):
            run('docker', 'container', 'rm', '--force', ACCEPTANCE)
    if not accepted:
        raise RuntimeError(f'Acceptance {when} the deployment: {said.get("failed", "no answer")}')
    print(f'Acceptance {when} the deployment passed: {json.dumps(said)}', flush=True)
    return said


def definitions(image, services, proposed, stage):
    """What the release's platform package says of ``services`` and the host's own file does not: the files that
    take it up, each with its text, and what was taken and left, by name alone."""
    runtime = stage / 'runtime'
    runtime.mkdir()
    (runtime / BASE).write_bytes(proposed)
    staged = {BASE: runtime / BASE, NEWER_DATABASE: None}
    files, said = {BASE: proposed, NEWER_DATABASE: None}, None
    if services:
        staged[RECONCILED] = None
        own = config(staged)['services']
        for mount in (mount for s in services for mount in (own.get(s) or {}).get('volumes') or []):
            source = Path(mount.get('source') or '')
            if source.suffix in ('.conf', '.yaml', '.yml') and source.is_relative_to(ROOT) and source.is_file():
                copied = runtime / source.relative_to(ROOT)
                copied.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, copied)
        said = json.loads(run(
            'docker', 'run', '--rm', '--network', 'none', '--read-only', '--cap-drop', 'ALL',
            '--security-opt', 'no-new-privileges', '--user', '0:0', '--env', f'PYTHONPATH={CARRIED}',
            '--env', 'PYTHONDONTWRITEBYTECODE=1', '--volume', f'{runtime}:/runtime', '--entrypoint', 'python', image,
            '-m', 'projectdavid_platform.runtime_deployment', '/runtime', '--services', ','.join(services),
            evidence=STATE / 'definitions.log'))
        print(f'Definitions of platform {said["release"]} for: {", ".join(sorted(said["taken"])) or "nothing new"}', flush=True)
        files.update((path.name, None) for path in ROOT.glob(f'{Path(RECONCILED).stem}.*'))
        files.update((path.name, path.read_bytes()) for path in runtime.glob(f'{Path(RECONCILED).stem}.*'))
        if files.get(RECONCILED):
            staged[RECONCILED] = runtime / RECONCILED
    try:
        return files, config(staged), said
    except RuntimeError as error:
        asks = ', '.join((said or {}).get('asks') or []) or 'nothing'
        raise RuntimeError(f'{error}: the definitions of this release ask for these settings in .env: {asks}') from None


def differences(before, planned):
    """The services whose effective configuration differs, each with the names of its settings that do."""
    found = {}
    for name in sorted({*before['services'], *planned['services']}):
        old, new = (model['services'].get(name) or {} for model in (before, planned))
        changed = sorted(key for key in {*old, *new} if old.get(key) != new.get(key))
        if changed:
            found[name] = changed
    return found


def unapproved(before, planned, moving, services):
    """What the planned configuration changes beside the images of ``moving`` and the definitions of
    ``services``, by name."""
    found = []
    for name, changed in differences(before, planned).items():
        start = ('entrypoint', 'command') if name == 'api' and (ROOT / NEWER_DATABASE).is_file() else ()
        others = [key for key in changed if not (name in moving and key in ('image', *start))]
        if name not in before['services'] or (others and name not in services):
            found.append(f'{name} ({", ".join(others or changed)})')
    for kind in ('networks', 'volumes'):
        old, new = (model.get(kind) or {} for model in (before, planned))
        found += [f'{kind[:-1]} {name}' for name in sorted(old) if new.get(name) != old[name]]
    return found


def put(files):
    """Put each file in place by its name, or take it away where it has no text."""
    for name, text in files.items():
        path = ROOT / name
        if text is None:
            path.unlink(missing_ok=True)
        elif path.exists():
            atomic_write(path, text)
        else:
            # The containers read it as their own user. It holds the names of settings, no value.
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), 'wb') as stream:
                os.fchmod(stream.fileno(), 0o644)
                owner = (ROOT / BASE).stat()
                os.fchown(stream.fileno(), owner.st_uid, owner.st_gid)
                stream.write(text)


def steady(services, seconds=240):
    """Each container runs since its first start, and does not call itself unhealthy."""
    deadline = time.monotonic() + seconds
    for service in services:
        while True:
            said = run('docker', 'inspect', '--format', '{{.State.Running}} {{.RestartCount}} '
                       '{{if .State.Health}}{{.State.Health.Status}}{{else}}healthy{{end}}', container(service))
            if said == 'true 0 healthy':
                break
            if said != 'true 0 starting' or time.monotonic() >= deadline:
                raise RuntimeError(f'{service}: the container did not stay up (running, restarts, health: {said})')
            time.sleep(5)


def log_of(service):
    """The last words of a container, which can hold a customer's: for a file of this host, or to count."""
    return subprocess.run(['docker', 'logs', '--tail', '5000', container(service)], text=True, errors='replace',
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60, check=False).stdout


def keep_evidence(folder, services):
    """What the containers said that are about to go, in files that only root reads."""
    for service in services:
        with contextlib.suppress(Exception):
            write_own(folder / f'{service}.log', log_of(service))


def take_back(folder, allowed, attempted, old, before, revision):
    """Put the files of before the deployment back, and start from them what it had started or stopped."""
    saved = json.loads((folder / 'state.json').read_text())['files']
    put({name: (folder / name).read_bytes() if there else None for name, there in saved.items()})
    if not attempted:
        return
    # Do not downgrade the database. One that has only gained tables and columns goes on with the
    # release of before; any other, or one that does not answer, needs a person.
    try:
        if allowed:
            end_migration()
        fits = revision_fits(folder, allowed, before, revision)
    except Exception:
        fits = False
    if not fits:
        raise RuntimeError(f'Automatic rollback blocked: database revision unverified; {folder}')
    if allowed:
        start_on_newer(before, revision)
    for service in attempted:
        if service in old and image_id(before['services'][service]['image']) != old[service]:
            raise RuntimeError(f'Rollback image unavailable: {service}; {folder}')
        recreate(service)
    wait_healthy(old)


def revision_fits(folder, allowed, before, revision):
    """Whether the release of before can run on the database as it is now."""
    if not allowed:
        return db_revision() == revision
    if not (folder / 'shape.json').is_file():
        return stored_revision(before) == revision
    # A migration has begun. One that failed can have made a part of its changes.
    known = {tuple(key): said for *key, said in json.loads((folder / 'shape.json').read_text())}
    return (json.loads((folder / 'state.json').read_text())['migration']['release_before_fits']
            and only_adds(known, shape(container('db'), stack_database(before))))


def start_on_newer(before, revision):
    """Let the API of before start without its migrations where the database has later ones."""
    if stored_revision(before) != revision:
        put({NEWER_DATABASE: START_AS_IT_IS.encode()})


def finish(folder, began, status, **said):
    """End the record of a deployment, and say it in one line that a program reads. That line can end in a log
    that everybody reads: nothing in it is about the customers' work or this host's own configuration."""
    said = {'status': status, 'finished': now(), 'seconds': round(time.monotonic() - began), **said}
    record(folder, **said)
    state = json.loads((folder / 'state.json').read_text())
    if state.get('migration'):
        state['migrated'] = f'{state["migration"]["from"]} to {state["migration"]["to"]}'
    told = ('version', 'status', 'services', 'images', 'migrated', 'acceptance', 'reason', 'started', 'finished',
            'seconds')
    print('CORE_DEPLOYMENT ' + json.dumps({'record': folder.name, **{k: state[k] for k in told if state.get(k)}}),
          flush=True)


def forget_old_records(keep=10, days=30):
    """Keep the records of the last deployments, and no copy of the database for longer than a log."""
    with contextlib.suppress(OSError, ValueError):
        folders = sorted(STATE.glob('deployment-*'), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in folders[keep:]:
            shutil.rmtree(path)
        for path in STATE.glob('deployment-*/*.sql.gz'):
            if path.stat().st_mtime < time.time() - days * 86400:
                path.unlink()


def recover(name, restore_database=False):
    """Go back to what was there before a deployment, by hand and with nothing but this host. With
    ``restore_database`` the database too is the one of before its migration: what was written since is
    lost to the service and kept in a file, and what was deleted since is deleted again."""
    folders = sorted(STATE.glob('deployment-*'), key=lambda path: path.stat().st_mtime)
    folder = folders[-1] if name == 'latest' and folders else STATE / name
    state = json.loads((folder / 'state.json').read_text())
    if folder.parent != STATE or 'files' not in state:
        raise RuntimeError(f'{name} is no record that this script can go back to')
    began = time.monotonic()
    before = config({file: folder / file if there else None for file, there in state['files'].items()})
    for service, image in state['old'].items():
        ref = before['services'][service]['image']
        try:
            there = image_id(ref) == image
        except RuntimeError:
            there = False
        if not there:
            raise RuntimeError(f'{service}: the image of before is not on this host any more; pull {ref} first')
    end_migration()
    if not restore_database and not revision_fits(folder, Allowed(), before, state['revision']):
        raise RuntimeError('The release of before cannot go on with the database as it is now: what it knows has '
                           'changed. --restore-database puts the database of before the migration back')
    put({file: (folder / file).read_bytes() if there else None for file, there in state['files'].items()})
    stopped = set(state.get('stopped') or ())
    if restore_database:
        stopped.update(restore(folder, state, before))
    else:
        start_on_newer(before, state['revision'])
    for service in state['services']:
        recreate(service)
    # The proxy last: what it passes on is ready then.
    for service in sorted(stopped - set(state['services']), key=lambda s: s == 'nginx'):
        compose('start', service)
    wait_healthy(state['old'])
    steady([*state['services'], *stopped])
    finish(folder, began, 'recovered')


def restore(folder, state, before):
    """Put the database of before the migration back while nobody writes, and repeat what was deleted since:
    the services that stand still, the proxy last."""
    saved, cid, dumped = state.get('database'), container('db'), folder / 'database.sql.gz'
    if not saved or not dumped.is_file() or hash_of(dumped) != saved['sha256']:
        raise RuntimeError('There is no whole copy of the database of before this deployment')
    database, stopped = saved['name'], [*writers(before), 'nginx']
    compose('stop', *stopped, timeout=900)
    later = folder / f'database-until-{now().replace(":", "")}.sql.gz'
    dump(cid, database, later)
    print(f'The database as it was until now: {later}', flush=True)
    characters, order = query(cid, database, 'SELECT @@character_set_database, @@collation_database')[0]
    query(cid, 'mysql', f'DROP DATABASE `{database}`; '
                        f'CREATE DATABASE `{database}` CHARACTER SET {characters} COLLATE {order}')
    load(cid, database, dumped)
    recreate('api')
    steady(['api'])
    # It ends with status 1 while something waits, a service that is not there yet for example.
    for wait in (20, 20, 0):
        try:
            run('docker', 'exec', container('api'), 'python', '-m', 'src.api.entities_api.daemons.replay_deletions',
                '--since', saved['began'], timeout=900, evidence=folder / 'deletions.log')
            return stopped
        except RuntimeError:
            if not wait:
                raise
            time.sleep(wait)


def deploy(version, digests, apply=False, one_way=False):
    started, began = now(), time.monotonic()
    refuse_after_an_unfinished_one()
    allowed = read_settings()
    services = allowed.platform_services if allowed else ()
    target = refs(version, digests)
    base = ROOT / BASE
    original = base.read_bytes()
    before = config()
    validate_platform_storage(before)
    validate_workload_identity(before)
    report_sandbox_boundary(before)
    others = companions(before)
    proposed = replace_images(original.decode(), target, others).encode()
    moving = SERVICES + others
    pins = {**target, **{s: target['api'] for s in others}}
    old = {s: live_id(s) for s in moving}
    for s in SERVICES:
        old_ref = before['services'][s]['image']
        match = re.fullmatch(re.escape(REPO + s) + r':([0-9]+\.[0-9]+\.[0-9]+)(?:@sha256:[0-9a-f]{64})?', old_ref)
        if not match or tuple(map(int, version.split('.'))) < tuple(map(int, match[1].split('.'))):
            raise RuntimeError(f'{s}: invalid current version or downgrade refused')
    for s in moving:
        if image_id(before['services'][s]['image']) != old[s]:
            raise RuntimeError(f'{s}: configured image does not match running image')
        drift = run('docker', 'diff', container(s))
        if re.search(r'^[ACD] /app/.*\.py$', drift, re.M):
            raise RuntimeError(f'{s}: Python runtime drift; review before recreation')
    healthy(old)
    revision = stored_revision(before) if allowed else db_revision()
    old_hash = run('docker', 'exec', container('api'), 'python', '-c', MIGRATION_HASH)
    require_free_space('before')
    for s in SERVICES:
        print(f'Pulling {target[s]}', flush=True)
        run('docker', 'pull', target[s], timeout=600)
    new = {s: image_id(pins[s]) for s in moving}
    require_free_space('after')
    new_hash = run('docker', 'run', '--rm', '--network', 'none', '--entrypoint', 'python',
                   target['api'], '-c', MIGRATION_HASH)
    heads = REVISION.findall(run('docker', 'run', '--rm', '--network', 'none', '--entrypoint', 'alembic',
                                 '-w', '/app', target['api'], 'heads'))
    files, planned, taken, migration = {BASE: proposed}, json.loads(json.dumps(before)), None, None
    for s in moving:
        planned['services'][s]['image'] = pins[s]
    to_migrate = old_hash != new_hash or heads != [revision]
    if to_migrate and not (allowed and allowed.migrate):
        raise RuntimeError('Migration files or head changed; separate migration approval required')
    if allowed:
        with tempfile.TemporaryDirectory(prefix='preflight-', dir=STATE) as stage:
            files, planned, taken = definitions(target['api'], services, proposed, Path(stage))
            found = unapproved(before, planned, moving, services)
            if found:
                raise RuntimeError(f'The effective configuration would change beyond what is approved: {"; ".join(found)}')
            if to_migrate:
                migration = plan_migration(before, target, revision, heads, one_way, Path(stage))
        if allowed.acceptance:
            accept(target['api'], allowed.acceptance, 'before')
    changed = [s for s in moving if old[s] != new[s]]
    # The proxy last: what it passes on is ready then.
    changed += sorted((s for s in differences(before, planned) if s in services and s not in changed),
                      key=lambda s: s == 'nginx')
    print(f'Preflight passed: database {revision}; recreate {changed}; image IDs {new}', flush=True)
    if not apply:
        if taken:
            print(f'Definitions that it takes, and those left for the operator: {json.dumps(taken, indent=2)}', flush=True)
        return
    in_flight = None
    if allowed:
        left = LATEST_START - (time.monotonic() - began)
        if left < 0:
            raise RuntimeError('The preparation took too long for a deployment that can be taken back in time; '
                               'the images are here now, so run it again')
        in_flight = wait_for_quiet(min(allowed.quiet_seconds, left)) if changed or migration else None
    if base.read_bytes() != original or config() != before or any(live_id(s) != old[s] for s in moving):
        raise RuntimeError('Production configuration changed during preflight')
    backup = Path(tempfile.mkdtemp(prefix='deployment-', dir=STATE))
    there = {name: (ROOT / name).is_file() for name in files}
    for name in files:
        if there[name]:
            (backup / name).write_bytes((ROOT / name).read_bytes())
    record(backup, status='applying', started=started, version=version, images=digests, old=old, new=new,
           revision=revision, files=there, services=changed, migration=migration, in_flight=in_flight,
           definitions=taken)
    print(f'Rollback state: {backup}', flush=True)
    attempted = []
    try:
        if allowed and any(old[s] != new[s] for s in moving):
            for s in moving:
                run('docker', 'tag', old[s], f'projectdavid-core-rollback:{s}')
        put(files)
        if config() != planned:
            raise RuntimeError('Effective Compose configuration changed beyond approved image pins')
        if migration:
            migrate(planned, migration, backup, attempted)
        for s in changed + [s for s in attempted if s not in changed]:
            attempted += [s] if s not in attempted else []
            recreate(s)
        wait_healthy(new)
        if allowed:
            steady(attempted)
        require_security_headers(planned)
        validate_workload_identity(planned)
        expected = migration['to'] if migration else revision
        if (stored_revision(planned) if allowed else db_revision()) != expected:
            raise RuntimeError('Database revision unexpectedly changed')
        if allowed and attempted:
            prove(target['api'], allowed, attempted, backup)
    except BaseException as error:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        reason = f'{type(error).__name__}: {error}' if not isinstance(error, RuntimeError) else str(error)
        print(f'Deployment failed: {reason}', flush=True)
        print('Deployment failed; restoring previous Compose pins', flush=True)
        if allowed:
            keep_evidence(backup, attempted)
        try:
            take_back(backup, allowed, attempted, old, before, revision)
        except BaseException:
            finish(backup, began, 'needs a person', reason=reason)
            again = ' --restore-database' if migration else ''
            print(f'To go back by hand: sudo python3 {Path(__file__).resolve()} --recover {backup.name}{again}', flush=True)
            raise
        print('Previous configuration restored; deployment remains failed', flush=True)
        finish(backup, began, 'rolled back', reason=reason)
        raise
    print(f'Core {version} deployed; readiness passed', flush=True)
    finish(backup, began, 'deployed')
    limit_logs()
    forget_old_records()
    # Only after a deployment that replaced an image: one that repeats the running release would
    # take the release before it, which a rollback still needs.
    if any(old[s] != new[s] for s in moving):
        named = {service.get('image') for model in (before, planned)
                 for service in model['services'].values()}
        prune_superseded_images({*old.values(), *new.values()},
                                sorted(ref for ref in named if ref and ref.startswith(REPO)))


def prove(image, allowed, services, folder):
    """What readiness does not show: that the new API reaches its stores, that the containers stay up, and that
    a customer's request is answered from outside."""
    satisfied, reached = asked('docker', 'exec', container('api'), 'python', '-m', CHECKS, 'connections', timeout=60)
    if not satisfied:
        lost = ', '.join(name for name, there in reached.items() if there is False) or 'no answer'
        raise RuntimeError(f'The new API does not reach its stores: {lost}')
    if allowed.acceptance:
        record(folder, acceptance=accept(image, allowed.acceptance, 'after'))
    steady(services)
    record(folder, tracebacks={s: log_of(s).count('Traceback (most recent call last)') for s in services})


def main():
    if sys.platform != "linux":
        raise SystemExit("Core production deployment must run on Linux")
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--version')
    for s in SERVICES:
        parser.add_argument(f'--{s}')
    parser.add_argument('--apply', action='store_true', help='Recreate after preflight; otherwise only pull and inspect')
    parser.add_argument('--one-way', action='store_true',
                        help='Also migrate where the release before could not go on with the database')
    parser.add_argument('--recover', metavar='NAME', help='Go back to before the deployment NAME, or the latest')
    parser.add_argument('--restore-database', action='store_true', help='With --recover: the database of then too')
    args = parser.parse_args()
    digests = {s: getattr(args, s.replace('-', '_')) for s in SERVICES}
    if not args.recover and not (args.version and all(digests.values())):
        parser.error('a deployment needs --version and the digest of each service')
    signal.signal(signal.SIGTERM, stop)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / 'deploy.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.recover:
            recover(args.recover, args.restore_database)
        else:
            deploy(args.version, digests, args.apply, **({'one_way': True} if args.one_way else {}))


def stop(*_):
    raise RuntimeError('The deployment was told to stop')


if __name__ == '__main__':
    main()
