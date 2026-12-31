#!/usr/bin/env python3
"""Host-local Core deployment. No cloud credentials, no builds, no volume operations."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath

ROOT = Path('/home/ubuntu/projectdavid-runtime')
STATE = Path('/var/lib/projectdavid-core-deploy')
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
    # keeps a second file of a container (max-file) until the first is full once more.
    'etc/cron.daily/projectdavid-logs': (0o755, f'''#!/bin/sh
# Written by the Core deployment.
find /var/log -maxdepth 1 -type f -mtime +22 \\
    \\( {SYSTEM_LOGS} \\) -delete
find {CONTAINER_LOGS} -mindepth 2 -maxdepth 2 -type f -mtime +22 -name '*-json.log.*' -delete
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


def run(*args, timeout=300):
    result = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, timeout=timeout, check=False)
    if result.returncode:
        # Compose errors can contain interpolated credentials. Do not log raw output.
        raise RuntimeError(f'{args[0]} {args[1]} failed (exit {result.returncode})')
    return result.stdout.strip()


def compose(*args, timeout=300):
    overlays = [arg for name in IDENTITY_OVERLAYS if (ROOT / name).is_file() for arg in ('-f', name)]
    return run('docker', 'compose', '-p', 'projectdavid-runtime', '-f', 'docker-compose.yml',
               '-f', '.projectdavid-billing.yml',
               '-f', 'docker-compose.production.yml', *overlays, *args, timeout=timeout)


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


def config():
    return json.loads(compose('config', '--format', 'json'))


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


def deploy(version, digests, apply=False):
    target = refs(version, digests)
    base = ROOT / 'docker-compose.yml'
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
    revision = db_revision()
    old_hash = run('docker', 'exec', container('api'), 'python', '-c', MIGRATION_HASH)
    require_free_space('before')
    for s in SERVICES:
        print(f'Pulling {target[s]}', flush=True)
        run('docker', 'pull', target[s], timeout=600)
    new = {s: image_id(pins[s]) for s in moving}
    require_free_space('after')
    new_hash = run('docker', 'run', '--rm', '--network', 'none', '--entrypoint', 'python',
                   target['api'], '-c', MIGRATION_HASH)
    heads = run('docker', 'run', '--rm', '--network', 'none', '--entrypoint', 'alembic',
                '-w', '/app', target['api'], 'heads')
    if old_hash != new_hash or REVISION.findall(heads) != [revision]:
        raise RuntimeError('Migration files or head changed; separate migration approval required')
    changed = [s for s in moving if old[s] != new[s]]
    print(f'Preflight passed: database {revision}; recreate {changed}; image IDs {new}', flush=True)
    if not apply:
        return
    if base.read_bytes() != original or config() != before or any(live_id(s) != old[s] for s in moving):
        raise RuntimeError('Production configuration changed during preflight')
    backup = Path(tempfile.mkdtemp(prefix='deployment-', dir=STATE))
    (backup / 'docker-compose.yml').write_bytes(original)
    (backup / 'state.json').write_text(json.dumps({'old': old, 'new': new, 'revision': revision,
                                                  'version': version}, indent=2))
    print(f'Rollback state: {backup}', flush=True)
    attempted = []
    try:
        atomic_write(base, proposed)
        expected_config = json.loads(json.dumps(before))
        for s in moving:
            expected_config['services'][s]['image'] = pins[s]
        if config() != expected_config:
            raise RuntimeError('Effective Compose configuration changed beyond approved image pins')
        for s in changed:
            attempted.append(s)
            recreate(s)
        wait_healthy(new)
        require_security_headers(expected_config)
        validate_workload_identity(expected_config)
        if db_revision() != revision:
            raise RuntimeError('Database revision unexpectedly changed')
    except Exception:
        print('Deployment failed; restoring previous Compose pins', flush=True)
        atomic_write(base, original)
        if attempted:
            # Migration scripts/head were identical, but do not downgrade the database.
            # An unexpected revision or unavailable DB needs operator intervention.
            try:
                if db_revision() != revision:
                    raise RuntimeError('Database revision changed')
            except Exception:
                raise RuntimeError(f'Automatic rollback blocked: database revision unverified; {backup}') from None
            for s in attempted:
                if image_id(before['services'][s]['image']) != old[s]:
                    raise RuntimeError(f'Rollback image unavailable: {s}; {backup}') from None
                recreate(s)
            wait_healthy(old)
        print('Previous configuration restored; deployment remains failed', flush=True)
        raise
    print(f'Core {version} deployed; readiness passed', flush=True)
    limit_logs()
    # Only after a deployment that replaced an image: one that repeats the running release would
    # take the release before it, which a rollback still needs.
    if changed:
        named = {service.get('image') for model in (before, expected_config)
                 for service in model['services'].values()}
        prune_superseded_images({*old.values(), *new.values()},
                                sorted(ref for ref in named if ref and ref.startswith(REPO)))


def main():
    if sys.platform != "linux":
        raise SystemExit("Core production deployment must run on Linux")
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', required=True)
    for s in SERVICES:
        parser.add_argument(f'--{s}', required=True)
    parser.add_argument('--apply', action='store_true', help='Recreate after preflight; otherwise only pull and inspect')
    args = parser.parse_args()
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / 'deploy.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deploy(args.version, {s: getattr(args, s.replace('-', '_')) for s in SERVICES}, args.apply)


if __name__ == '__main__':
    main()
