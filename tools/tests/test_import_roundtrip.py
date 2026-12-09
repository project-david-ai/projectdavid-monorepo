"""End-to-end test of the history importer on two tiny throw-away repositories.

It checks what cutover depends on: tags are prefixed so equal names do not collide, every
commit carries its Imported-From trailer, verify_import proves tree and commit equality, a
catch-up `sync` brings only the new legacy commits, and an open legacy branch can be ported.
Skipped when git-filter-repo is not installed (pip install git-filter-repo).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401

MIGRATION = _paths.ROOT / "tools" / "migration"
ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com", GIT_TERMINAL_PROMPT="0")


def git(*args, cwd=None, check=True):
    result = subprocess.run(["git", *args], cwd=cwd, env=ENV, text=True, capture_output=True)
    if check and result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}\n{result.stdout}\n{result.stderr}")
    return result.stdout.strip()


def script(name, *args, cwd=None):
    return subprocess.run([sys.executable, str(MIGRATION / name), *args], cwd=cwd, env=ENV, text=True, capture_output=True)


@unittest.skipUnless(shutil.which("git-filter-repo"), "git-filter-repo is not installed")
class RoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="roundtrip-"))
        cls.base = cls.tmp / "base"
        cls.work = cls.tmp / "work"
        cls.mono = cls.tmp / "mono"
        cls.legacy = {}
        for name in ("alpha", "beta"):
            repo = cls.tmp / "wc" / name
            repo.mkdir(parents=True)
            git("init", "--quiet", "--initial-branch=main", cwd=repo)
            (repo / "pyproject.toml").write_text(f'[project]\nname = "{name}"\nversion = "1.0.0"\n')
            (repo / "src").mkdir()
            (repo / "src" / "a.py").write_text("x = 1\n")
            git("add", "-A", cwd=repo)
            git("commit", "--quiet", "-m", f"feat: first {name}", cwd=repo)
            git("tag", "v1.0.0", cwd=repo)  # the same tag name in both repositories
            (repo / "src" / "b.py").write_text("y = 2\n")
            git("add", "-A", cwd=repo)
            git("commit", "--quiet", "-m", f"fix: second {name}\n\nBody line.", cwd=repo)
            git("branch", "dev", cwd=repo)
            cls.legacy[name] = repo
        beta = cls.legacy["beta"]
        git("checkout", "--quiet", "dev", cwd=beta)
        (beta / "src" / "dev_only.py").write_text("z = 3\n")
        git("add", "-A", cwd=beta)
        git("commit", "--quiet", "-m", "feat: only on dev", cwd=beta)
        git("checkout", "--quiet", "main", cwd=beta)
        (cls.base / "own").mkdir(parents=True)
        for name, repo in cls.legacy.items():
            git("clone", "--quiet", "--bare", str(repo), str(cls.base / "own" / f"{name}.git"))
        cls.config = cls.tmp / "sources.json"
        cls.config.write_text(json.dumps({
            "monorepo": "o/m", "visibility": "public", "branches": ["main", "dev"],
            "sources": [{"name": "alpha", "repo": "own/alpha", "prefix": "packages/alpha"},
                        {"name": "beta", "repo": "own/beta", "prefix": "apps/beta"}]}))
        cls.common = ["--config", str(cls.config), "--workdir", str(cls.work), "--base-url", f"file://{cls.base}"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def import_all(self):
        for step in ("fetch", "filter"):
            result = script("import_history.py", step, *self.common)
            self.assertEqual(result.returncode, 0, result.stderr)
        result = script("import_history.py", "build", *self.common, "--target", str(self.mono))
        self.assertEqual(result.returncode, 0, result.stderr)

    def verify(self, *extra, fetch=False):
        args = ["--config", str(self.config), "--workdir", str(self.work), "--repo", str(self.mono),
                "--base-url", f"file://{self.base}", *extra]
        if not fetch:
            args.append("--no-fetch")
        return script("verify_import.py", *args)

    def test_1_first_import_is_verified(self):
        self.import_all()
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(git("rev-parse", "main:packages/alpha", cwd=self.mono),
                         git("rev-parse", "main^{tree}", cwd=self.legacy["alpha"]))
        self.assertEqual(git("rev-parse", "main:apps/beta", cwd=self.mono),
                         git("rev-parse", "main^{tree}", cwd=self.legacy["beta"]))
        tags = git("tag", "--list", cwd=self.mono).split()
        self.assertEqual(sorted(tags), ["alpha-v1.0.0", "beta-v1.0.0"])
        self.assertNotEqual(git("rev-parse", "alpha-v1.0.0", cwd=self.mono), git("rev-parse", "beta-v1.0.0", cwd=self.mono))
        message = git("log", "-1", "--format=%B", "alpha-v1.0.0", cwd=self.mono)
        self.assertRegex(message, r"Imported-From: own/alpha@[0-9a-f]{40}")
        # verify says which legacy branch each directory equals: both for alpha, only main for beta on main
        self.assertRegex(result.stdout, r"alpha\s+drift\s+info packages/alpha on main is byte-identical to legacy main and dev as imported")
        self.assertRegex(result.stdout, r"beta\s+drift\s+info apps/beta on main is byte-identical to legacy main as imported")
        on_dev = self.verify("--branch", "dev")
        self.assertEqual(on_dev.returncode, 0, on_dev.stdout + on_dev.stderr)
        self.assertRegex(on_dev.stdout, r"beta\s+drift\s+info apps/beta on dev is byte-identical to legacy dev as imported")
        # dev holds main plus the commit that exists only on legacy beta dev
        self.assertTrue((self.mono / "apps" / "beta").exists())
        self.assertEqual(git("show", "dev:apps/beta/src/dev_only.py", cwd=self.mono), "z = 3")
        self.assertEqual(git("ls-tree", "main", "apps/beta/src/dev_only.py", cwd=self.mono), "")

    def test_2_sync_brings_only_new_commits(self):
        alpha = self.legacy["alpha"]
        (alpha / "src" / "c.py").write_text("w = 4\n")
        git("add", "-A", cwd=alpha)
        git("commit", "--quiet", "-m", "feat: third alpha", cwd=alpha)
        git("tag", "v1.1.0", cwd=alpha)
        git("push", "--quiet", str(self.base / "own" / "alpha.git"), "main", "v1.1.0", cwd=alpha)
        stale = self.verify("--require-current", fetch=True)
        self.assertEqual(stale.returncode, 1, "verify must notice that legacy moved on")
        git("checkout", "--quiet", "main", cwd=self.mono)
        result = script("import_history.py", "sync", *self.common, "--repo", str(self.mono), "--only", "alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git("log", "-1", "--format=%s", cwd=self.mono), "chore(import): sync alpha from legacy main")
        self.assertEqual(git("show", "main:packages/alpha/src/c.py", cwd=self.mono), "w = 4")
        self.assertIn("alpha-v1.1.0", git("tag", "--list", cwd=self.mono).split())
        again = script("import_history.py", "sync", *self.common, "--repo", str(self.mono), "--only", "alpha")
        self.assertIn("already up to date", again.stdout)
        ok = self.verify("--require-current", fetch=True)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

    def test_3_open_legacy_branch_is_ported_with_its_ancestry(self):
        beta = self.legacy["beta"]
        git("checkout", "--quiet", "-b", "feat/open", "main", cwd=beta)
        (beta / "src" / "open.py").write_text("o = 5\n")
        git("add", "-A", cwd=beta)
        git("commit", "--quiet", "-m", "feat: open work", cwd=beta)
        git("push", "--quiet", str(self.base / "own" / "beta.git"), "feat/open", cwd=beta)
        git("checkout", "--quiet", "main", cwd=beta)
        git("checkout", "--quiet", "main", cwd=self.mono)
        result = script("import_history.py", "port", *self.common, "--repo", str(self.mono),
                        "--branch", "beta:feat/open", "--into", "port/open", "--base", "main")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(git("show", "port/open:apps/beta/src/open.py", cwd=self.mono), "o = 5")
        # The ported commit sits on top of the already imported history: no duplicate commits.
        self.assertEqual(git("rev-list", "--count", "main..port/open", "--no-merges", cwd=self.mono), "1")
        ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", "main", "port/open"], cwd=self.mono, env=ENV)
        self.assertEqual(ancestor.returncode, 0, "port/open must contain main as an ancestor")

    def test_4_tags_are_recreated_in_a_fresh_clone_and_pushed(self):
        remote = self.tmp / "remote.git"
        git("init", "--quiet", "--bare", str(remote))
        git("push", "--quiet", str(remote), "main", "dev", cwd=self.mono)  # branches only, like the real remote
        clone = self.tmp / "clone"
        git("clone", "--quiet", str(remote), str(clone))
        self.assertEqual(git("tag", "--list", cwd=clone), "", "a clone of a remote without tags has none")
        dry = script("import_history.py", "tags", *self.common, "--repo", str(clone), "--skip-fetch")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("3 to push", dry.stdout)
        pushed = script("import_history.py", "tags", *self.common, "--repo", str(clone), "--skip-fetch", "--push")
        self.assertEqual(pushed.returncode, 0, pushed.stdout + pushed.stderr)
        remote_tags = git("ls-remote", "--tags", "--refs", str(remote)).splitlines()
        self.assertEqual(sorted(line.split("refs/tags/")[1] for line in remote_tags),
                         ["alpha-v1.0.0", "alpha-v1.1.0", "beta-v1.0.0"])
        for tag in ("alpha-v1.0.0", "alpha-v1.1.0", "beta-v1.0.0"):  # the very same commits as in the original import
            self.assertEqual(git("rev-parse", f"{tag}^{{commit}}", cwd=clone), git("rev-parse", f"{tag}^{{commit}}", cwd=self.mono))
        again = script("import_history.py", "tags", *self.common, "--repo", str(clone), "--skip-fetch")
        self.assertIn("0 to push", again.stdout)


if __name__ == "__main__":
    unittest.main()
