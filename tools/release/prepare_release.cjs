#!/usr/bin/env node
'use strict';

// Read release-please candidates without creating PRs. Materialize only release
// metadata, locally, from the exact remote branch snapshot that was planned.
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {parseArgs} = require('node:util');
const MANIFEST = '.release-please-manifest.json';
const CONFIG = 'release-please-config.json';
const STABLE = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;

function read(root, name) {
  if (typeof name !== 'string' || !name || name.includes('\\') ||
      name.split('/').some(part => !part || part === '.' || part === '..' || part.includes(':'))) {
    throw new Error(`Unsafe update path: ${name}`);
  }
  let file = root;
  const parts = name.split('/');
  for (const part of parts) {
    file = path.join(file, part);
    if (!fs.existsSync(file)) {
      // lstat also detects dangling symlinks.
      try { fs.lstatSync(file); } catch (error) {
        if (error.code === 'ENOENT') return undefined;
        throw error;
      }
    }
    if (fs.lstatSync(file).isSymbolicLink()) throw new Error(`Symlink update: ${name}`);
  }
  if (!fs.statSync(file).isFile()) throw new Error(`Not a regular file: ${name}`);
  return fs.readFileSync(file, 'utf8');
}

function allowed(name, config) {
  if (name === MANIFEST) return true;
  return Object.entries(config.packages).some(([prefix, pkg]) => {
    if (!name.startsWith(`${prefix}/`)) return false;
    const rel = name.slice(prefix.length + 1);
    return /^(CHANGELOG\.md|pyproject\.toml|setup\.py|setup\.cfg|version\.py)$/.test(rel) ||
      /^(?:[A-Za-z0-9_]+\/)*(?:__init__|_version|version)\.py$/.test(rel) ||
      (pkg['extra-files'] || []).some(extra =>
        (typeof extra === 'string' ? extra : extra.path) === rel);
  });
}

function newer(old, next) {
  if (!STABLE.test(old) || !STABLE.test(next)) throw new Error(`Invalid stable version: ${old} -> ${next}`);
  const a = old.split('.').map(BigInt), b = next.split('.').map(BigInt);
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return b[i] > a[i];
  return false;
}

function collect(root, candidates) {
  const config = JSON.parse(read(root, CONFIG));
  const originalText = read(root, MANIFEST);
  const original = JSON.parse(originalText);
  const manifest = {...original};
  const keys = Object.keys(original).sort();
  if (JSON.stringify(keys) !== JSON.stringify(Object.keys(config.packages).sort())) {
    throw new Error('Manifest and configuration paths differ');
  }
  for (const value of Object.values(original)) if (!STABLE.test(value)) throw new Error(`Invalid version: ${value}`);
  const changes = new Map();
  for (const candidate of candidates) {
    if (candidate.draft) throw new Error('Draft release candidate cannot be prepared');
    for (const update of candidate.updates) {
      const name = update.path;
      const old = read(root, name);
      if (old === undefined && !update.createIfMissing) continue;
      if (!allowed(name, config)) throw new Error(`Unexpected release update: ${name}`);
      // Every candidate is based on the same snapshot. In separate-PR mode,
      // each updater may return a full manifest with only its own bump.
      const next = update.updater.updateContent(old);
      if (typeof next !== 'string' || !next) throw new Error(`Empty updater output: ${name}`);
      if (next === old) continue;
      if (name === MANIFEST) {
        const proposed = JSON.parse(next);
        if (JSON.stringify(Object.keys(proposed).sort()) !== JSON.stringify(keys)) throw new Error('Manifest paths changed');
        for (const key of keys) {
          if (proposed[key] === original[key]) continue;
          if (!newer(original[key], proposed[key])) throw new Error(`Non-increasing version: ${key}`);
          if (manifest[key] !== original[key] && manifest[key] !== proposed[key]) throw new Error(`Conflicting version: ${key}`);
          manifest[key] = proposed[key];
        }
      } else {
        if (changes.has(name) && changes.get(name) !== next) throw new Error(`Conflicting update: ${name}`);
        changes.set(name, next);
      }
    }
  }
  const releases = keys.filter(key => manifest[key] !== original[key]).map(key => ({
    path: key, package: config.packages[key].component, previous: original[key], version: manifest[key],
  }));
  if (releases.length) {
    changes.set(MANIFEST, `${JSON.stringify(manifest, null, 2)}\n`);
    for (const release of releases) {
      if (!changes.has(`${release.path}/pyproject.toml`)) throw new Error(`Missing pyproject update: ${release.path}`);
    }
  } else if (changes.size) throw new Error('Metadata updates without a version bump');
  for (const name of changes.keys()) {
    if (name !== MANIFEST && !releases.some(release => name.startsWith(`${release.path}/`))) {
      throw new Error(`Update outside released components: ${name}`);
    }
  }
  return {releases, changes};
}

function git(root, ...args) {
  return execFileSync('git', args, {cwd: root, encoding: 'utf8'}).trim();
}
function assertSnapshot(root, branch, expected) {
  if (git(root, 'rev-parse', 'HEAD') !== expected || git(root, 'status', '--porcelain', '--untracked-files=no')) {
    throw new Error('HEAD changed or tracked worktree is dirty');
  }
  const remote = git(root, 'ls-remote', '--exit-code', 'origin', `refs/heads/${branch}`);
  if (remote !== `${expected}\trefs/heads/${branch}`) throw new Error('Remote branch changed; discard stale plan');
}

// A Python step completes the plan: it reads one as JSON and answers with one.
function complete(script, root, {releases, changes}, day) {
  const input = JSON.stringify({releases, changes: Object.fromEntries(changes)});
  const result = JSON.parse(execFileSync('python', [path.join(__dirname, script),
    '--root', root, '--date', day], {input, encoding: 'utf8', env: {...process.env, PYTHONUTF8: '1'},
      maxBuffer: 32 * 1024 * 1024}));
  return {releases: result.releases, changes: new Map(Object.entries(result.changes))};
}
// The order counts: a library that is released brings a Core release, and Core's the Platform's.
const propagateInternal = (root, plan, day) => complete('propagate_internal.py', root, plan, day);
const reconcilePlatform = (root, plan, day) => complete('reconcile_platform.py', root, plan, day);

async function main() {
  const {values} = parseArgs({options: {
    branch: {type: 'string', default: 'dev'}, apply: {type: 'boolean', default: false},
    root: {type: 'string', default: path.resolve(__dirname, '../..')},
  }});
  const root = fs.realpathSync(values.root);
  const branch = values.branch;
  git(root, 'check-ref-format', `refs/heads/${branch}`);
  const sha = git(root, 'rev-parse', 'HEAD');
  const origin = git(root, 'remote', 'get-url', 'origin');
  const repo = origin.match(/^(?:https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)([\w.-]+)\/([\w.-]+?)(?:\.git)?$/);
  if (!repo) throw new Error('Expected a github.com origin');
  const token = process.env.GH_TOKEN || process.env.GITHUB_TOKEN;
  if (!token) throw new Error('Set GH_TOKEN (repository read access)');
  assertSnapshot(root, branch, sha);
  const {GitHub, Manifest, VERSION} = require('release-please');
  if (VERSION !== '17.12.0') throw new Error(`Unexpected release-please version: ${VERSION}`);
  const github = await GitHub.create({owner: repo[1], repo: repo[2], token});
  const manifest = await Manifest.fromManifest(github, branch, CONFIG, MANIFEST);
  const candidates = await manifest.buildPullRequests();
  const day = new Date().toISOString().slice(0, 10);
  const {releases, changes} = reconcilePlatform(root, propagateInternal(root, collect(root, candidates), day), day);
  assertSnapshot(root, branch, sha);
  console.log(JSON.stringify({branch, commit: sha, releases, files: [...changes.keys()].sort(), apply: values.apply}, null, 2));
  if (values.apply) {
    for (const name of changes.keys()) {
      // Fail rather than overwrite an untracked file that release-please would create.
      if (fs.existsSync(path.join(root, name))) git(root, 'ls-files', '--error-unmatch', '--', name);
    }
    for (const [name, content] of changes) {
      const dest = path.join(root, name);
      fs.mkdirSync(path.dirname(dest), {recursive: true});
      fs.writeFileSync(dest, content, 'utf8');
    }
  }
}

module.exports = {collect, propagateInternal, reconcilePlatform};
if (require.main === module) main().catch(error => { console.error(error.message); process.exitCode = 1; });
