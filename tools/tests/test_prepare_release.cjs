'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {collect} = require('../release/prepare_release.cjs');
const manifestPath = '.release-please-manifest.json';
const original = {'apps/core': '1.70.2', 'packages/platform': '1.49.2'};
function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pd-prepare-'));
  t.after(() => fs.rmSync(root, {recursive: true, force: true}));
  const packages = {};
  for (const [key, version] of Object.entries(original)) {
    packages[key] = {component: key.split('/')[1]};
    fs.mkdirSync(path.join(root, key), {recursive: true});
    fs.writeFileSync(path.join(root, key, 'pyproject.toml'), `[project]\nversion = "${version}"\n`);
  }
  fs.writeFileSync(path.join(root, 'release-please-config.json'), JSON.stringify({packages}));
  fs.writeFileSync(path.join(root, manifestPath), JSON.stringify(original));
  return root;
}
const update = (path, text, createIfMissing = true) => ({path, createIfMissing, updater: {updateContent: () => text}});
function candidate(key, version) {
  return {updates: [update(manifestPath, JSON.stringify({...original, [key]: version})),
    update(`${key}/pyproject.toml`, `[project]\nversion = "${version}"\n`)]};
}
test('no release is a no-op', t => {
  assert.equal(collect(fixture(t), []).changes.size, 0);
});
test('separate PR manifest changes combine without reverting siblings', t => {
  const root = fixture(t);
  const result = collect(root, [candidate('apps/core', '1.71.0'), candidate('packages/platform', '1.49.3')]);
  assert.deepEqual(JSON.parse(result.changes.get(manifestPath)), {'apps/core': '1.71.0', 'packages/platform': '1.49.3'});
  assert.equal(result.releases.length, 2);
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(root, manifestPath))), original);
});
test('Core-only patch does not bump Platform', t => {
  const result = collect(fixture(t), [candidate('apps/core', '1.70.3')]);
  assert.deepEqual(result.releases.map(r => r.package), ['core']);
});
test('conflicting versions fail closed', t => {
  assert.throws(() => collect(fixture(t), [candidate('apps/core', '1.71.0'), candidate('apps/core', '1.72.0')]), /Conflicting version/);
});
test('version regression fails closed', t => {
  assert.throws(() => collect(fixture(t), [candidate('apps/core', '1.70.1')]), /Non-increasing/);
});
test('unexpected engineering changes rejected', t => {
  assert.throws(() => collect(fixture(t), [{updates: [update('.github/workflows/release.yml', 'bad')]}]), /Unexpected/);
});
test('path traversal rejected', t => {
  assert.throws(() => collect(fixture(t), [{updates: [update('../outside', 'bad')]}]), /Unsafe/);
});
test('optional nonexistent metadata skipped', t => {
  const c = candidate('apps/core', '1.71.0');
  c.updates.push(update('apps/core/setup.py', 'unused', false));
  assert.equal(collect(fixture(t), [c]).changes.size, 2);
});
test('version bump requires pyproject change', t => {
  const c = candidate('apps/core', '1.71.0'); c.updates.pop();
  assert.throws(() => collect(fixture(t), [c]), /Missing pyproject/);
});
test('unreleased component metadata rejected', t => {
  const c = candidate('apps/core', '1.71.0');
  c.updates.push(update('packages/platform/CHANGELOG.md', 'unexpected'));
  assert.throws(() => collect(fixture(t), [c]), /outside released/);
});

test('Python reconciliation bridge is a no-op for a Core patch', t => {
  const root = fixture(t);
  const compose = 'services:\n  api:\n    image: thanosprime/projectdavid-core-api:1.70\n' +
    '  ingestion-worker:\n    image: thanosprime/projectdavid-core-ingestion-worker:1.70\n';
  fs.mkdirSync(path.join(root, 'packages/platform/projectdavid_platform'), {recursive: true});
  for (const name of ['docker-compose.yml', 'projectdavid_platform/docker-compose.yml']) {
    fs.writeFileSync(path.join(root, 'packages/platform', name), compose);
  }
  const prepared = collect(root, [candidate('apps/core', '1.70.3')]);
  const {reconcilePlatform} = require('../release/prepare_release.cjs');
  assert.deepEqual(reconcilePlatform(root, prepared, '2026-12-10'), prepared);
});

test('Python reconciliation bridge adds a Platform release on Core minor', t => {
  const root = fixture(t);
  const compose = 'services:\n  api:\n    image: thanosprime/projectdavid-core-api:1.70\n' +
    '  ingestion-worker:\n    image: thanosprime/projectdavid-core-ingestion-worker:1.70\n';
  fs.mkdirSync(path.join(root, 'packages/platform/projectdavid_platform'), {recursive: true});
  for (const name of ['docker-compose.yml', 'projectdavid_platform/docker-compose.yml']) {
    fs.writeFileSync(path.join(root, 'packages/platform', name), compose);
  }
  fs.writeFileSync(path.join(root, 'packages/platform/projectdavid_platform/__init__.py'), '__version__ = "1.3.0"\n');
  fs.writeFileSync(path.join(root, 'packages/platform/CHANGELOG.md'), '# Changelog\n\n## [1.49.2]\n\nPrior release.\n');
  const prepared = collect(root, [candidate('apps/core', '1.71.0')]);
  const {reconcilePlatform} = require('../release/prepare_release.cjs');
  const result = reconcilePlatform(root, prepared, '2026-12-10');
  assert.deepEqual(result.releases.map(r => r.version), ['1.71.0', '1.49.3']);
  assert.ok(result.changes.get('packages/platform/docker-compose.yml').includes(':1.71'));
  assert.ok(result.changes.get('packages/platform/pyproject.toml').includes('1.49.3'));
  assert.equal(fs.readFileSync(path.join(root, 'packages/platform/docker-compose.yml'), 'utf8'), compose);
});

test('Python propagation bridge leaves a plan alone in which no image contains a package', t => {
  const root = fixture(t);
  fs.mkdirSync(path.join(root, 'tools/ci'), {recursive: true});
  const packages = Object.fromEntries(Object.keys(original).map(key => [key.split('/')[1],
    {path: key, kind: 'app', dist: key.split('/')[1], internal: []}]));
  fs.writeFileSync(path.join(root, 'tools/ci/packages.json'), JSON.stringify({packages}));
  fs.writeFileSync(path.join(root, 'tools/ci/core_components.json'), JSON.stringify({components: {router: {}}}));
  const prepared = collect(root, [candidate('packages/platform', '1.49.3')]);
  const {propagateInternal} = require('../release/prepare_release.cjs');
  assert.deepEqual(propagateInternal(root, prepared, '2026-12-10'), prepared);
  prepared.releases[0].version = '1.50.0';
  assert.throws(() => propagateInternal(root, prepared, '2026-12-10'), /does not agree with its manifest/);
});
