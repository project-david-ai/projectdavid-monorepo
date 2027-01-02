#!/usr/bin/env python3
"""Resolve only successful main Release runs, never mutable registry tags."""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

REPOS = {f'thanosprime/projectdavid-core-{s}' for s in (
    'api', 'router', 'sandbox', 'ingestion-worker', 'inference-worker', 'training-api', 'training-worker')}
BOOTSTRAP = '49730304450'


def validate(manifest, run):
    if (manifest['run_id'] != str(run['id']) or manifest['sha'] != run['head_sha']
            or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', manifest['version'])
            or set(manifest['images']) != REPOS
            or not all(re.fullmatch(r'sha256:[0-9a-f]{64}', d) for d in manifest['images'].values())):
        raise ValueError('Invalid verified release manifest')
    return manifest


def gh(*args):
    return subprocess.check_output(['gh', *args], text=True)


def resolve(run_id, manual):
    if not re.fullmatch(r'[0-9]+', run_id):
        raise ValueError('Invalid release run ID')
    repo = os.environ['GITHUB_REPOSITORY']
    run = json.loads(gh('api', f'repos/{repo}/actions/runs/{run_id}'))
    if (run['path'] != '.github/workflows/release.yml' or run['head_branch'] != 'main'
            or run['event'] != 'push' or run['conclusion'] != 'success'
            or run['status'] != 'completed' or run['head_repository']['full_name'] != repo):
        raise ValueError('Not a successful main Release run from this repository')
    jobs = json.loads(gh('api', f'repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=100'))
    if jobs['total_count'] > len(jobs['jobs']):
        raise ValueError('Incomplete release job listing')
    for name in ('Autonomous release complete', 'Verify Core images before dependent publication'):
        matches = [j for j in jobs['jobs'] if j['name'] == name]
        if len(matches) != 1:
            raise ValueError(f'Missing or ambiguous release gate: {name}')
        if matches[0]['conclusion'] == 'skipped' and name.startswith('Verify') and not manual:
            return None
        if matches[0]['conclusion'] != 'success':
            raise ValueError(f'Release gate did not succeed: {name}')
    if manual and run_id == BOOTSTRAP:
        manifest = json.loads(Path(__file__).with_name('core-1.74.1-bootstrap.json').read_text())
        # This historical run predates manifest publication. Verify the exact recorded log lines.
        job = next(j for j in jobs['jobs'] if j['name'] == 'Verify Core images before dependent publication')
        log = gh('run', 'view', run_id, '--job', str(job['id']), '--log', '--repo', repo)
        for image, digest in manifest['images'].items():
            version = manifest['version']
            minor = version.rsplit('.', 1)[0]
            if f'{image}:{version} and :{minor} verified at {digest}' not in log:
                raise ValueError('Historical verification log does not match bootstrap manifest')
        manifest['sha'] = run['head_sha']
    else:
        with tempfile.TemporaryDirectory() as directory:
            gh('run', 'download', run_id, '--repo', repo, '--name', 'core-deploy-manifest', '--dir', directory)
            manifest = json.loads((Path(directory) / 'core-deploy-manifest.json').read_text())
    return validate(manifest, run)


def main():
    manifest = resolve(os.environ['RELEASE_RUN_ID'], os.environ['MANUAL'] == 'true')
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
        print(f'has_core={str(manifest is not None).lower()}', file=out)
        if manifest:
            print(f'version={manifest["version"]}', file=out)
            print(f'source={manifest["sha"]}', file=out)
            for service in ('api', 'router', 'sandbox', 'ingestion-worker'):
                key = service.replace('-', '_')
                print(f'{key}={manifest["images"]["thanosprime/projectdavid-core-" + service]}', file=out)
    if manifest:
        print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
