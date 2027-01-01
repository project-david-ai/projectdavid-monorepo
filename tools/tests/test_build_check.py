"""What makes two builds of one commit the same, without building."""
from __future__ import annotations

import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import build_check


class BuildTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "package"
        self.source.mkdir()

    def build(self, **more) -> list[tuple[list[str], dict]]:
        calls = []
        with mock.patch.object(build_check, "run", lambda command, cwd=None, env=None: calls.append((command, env))):
            build_check.build(self.source, self.root / "dist", self.root / "venv", **more)
        return calls

    def test_the_files_have_the_time_of_the_commit(self):
        self.assertEqual(self.build()[-1][1]["SOURCE_DATE_EPOCH"], build_check.NO_COMMIT)
        for args in (["init", "-q"], ["-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                                      "commit", "--allow-empty", "-qm", "x", "--date", "@1700000000 +0000"]):
            subprocess.run(["git", *args], cwd=self.source, check=True, env={"PATH": "/usr/bin:/bin", "GIT_COMMITTER_DATE": "@1700000000 +0000"})
        self.assertEqual(self.build()[-1][1]["SOURCE_DATE_EPOCH"], "1700000000")
        self.assertEqual(self.build(when="1")[-1][1]["SOURCE_DATE_EPOCH"], "1")

    def test_the_tools_have_exact_versions_in_both_environments(self):
        calls = self.build()
        self.assertIn(str(build_check.TOOLS), calls[1][0])
        self.assertEqual(calls[-1][1]["PIP_CONSTRAINT"], str(build_check.TOOLS))
        lines = [line for line in build_check.TOOLS.read_text(encoding="utf-8").splitlines() if line and line[0] != "#"]
        self.assertTrue(all(re.fullmatch(r"[a-z0-9-]+==[0-9.]+", line) for line in lines), lines)
        self.assertLessEqual({"build", "setuptools", "twine", "wheel"}, {line.split("==")[0] for line in lines})

    def test_the_files_have_one_mode(self):
        with mock.patch("subprocess.run") as run:
            build_check.run(["true"])
        self.assertEqual(run.call_args.kwargs["umask"], 0o022)


if __name__ == "__main__":
    unittest.main()
