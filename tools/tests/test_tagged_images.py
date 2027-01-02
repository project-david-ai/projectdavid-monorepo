"""The last release of Core with images, with real Git tags and a stand-in for Docker Hub."""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))
import tagged_images  # noqa: E402

REPOSITORIES = ["somebody/core-api", "somebody/router"]


class LastTaggedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "tests@example.invalid")
        self.git("config", "user.name", "Release Test")
        self.git("config", "commit.gpgsign", "false")
        for version in ("1.9.0", "1.10.0", "1.10.1"):
            self.release(version)
        self.asked = []

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True,
                              capture_output=True, text=True).stdout.strip()

    def release(self, version, tag=True):
        (self.root / tagged_images.MANIFEST).write_text(json.dumps({"apps/core": version}), encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", version)
        if tag:
            self.git("tag", f"core-v{version}")

    def last(self, *without):
        """What the next release compares with, where the images of some versions have no tag."""
        def tagged(repository, version):
            self.asked.append((repository, version))
            return (repository, version) not in without

        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            found = tagged_images.last(tagged_images.releases(self.root, "HEAD"), REPOSITORIES, tagged)
        return found, said.getvalue()

    def test_the_newest_release_is_the_one_where_its_images_are_there(self):
        self.assertEqual(self.last(), ("1.10.1", ""))
        self.assertEqual(self.asked, [(name, "1.10.1") for name in REPOSITORIES])

    def test_a_release_that_stopped_before_its_tags_is_passed_over(self):
        found, said = self.last((REPOSITORIES[1], "1.10.1"), (REPOSITORIES[0], "1.10.0"))
        self.assertEqual(found, "1.9.0")
        self.assertIn(f"Core 1.10.1 stopped before its images got its version: {REPOSITORIES[1]}", said)

    def test_only_versions_that_the_commit_contains_count(self):
        self.git("tag", "core-v1.11.0-rc.1")
        self.git("checkout", "-qb", "elsewhere")
        self.release("2.0.0")
        self.git("checkout", "-q", "main")
        self.assertEqual(tagged_images.releases(self.root, "HEAD"), ["1.10.1", "1.10.0", "1.9.0"])

    def test_a_checkout_without_the_newest_tag_is_refused(self):
        """It would compare with an older release, and nobody would learn why every image is built."""
        self.release("1.11.0", tag=False)
        with self.assertRaisesRegex(ValueError, "core-v1.11.0 is not the newest tag"):
            tagged_images.releases(self.root, "HEAD")

    def test_releases_without_images_end_the_search(self):
        versions = [f"1.0.{number}" for number in range(50)]
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(ValueError, "no release"):
            tagged_images.last(versions, REPOSITORIES[:1], lambda *asked: self.asked.append(asked))
        self.assertEqual(len(self.asked), tagged_images.LOOK_BACK)


class DockerHubTests(unittest.TestCase):
    def ask(self, *answers):
        """A status for each time that Docker Hub is asked, or 0 where it cannot be reached."""
        def urlopen(url, timeout):
            self.assertEqual(url, "https://hub.docker.com/v2/repositories/somebody/core-api/tags/1.9.0")
            status = left.pop(0)
            if status == 200:
                return contextlib.nullcontext()
            if status:
                raise urllib.error.HTTPError(url, status, "", {}, None)
            raise urllib.error.URLError("no route")

        left = list(answers)
        with mock.patch.object(tagged_images.urllib.request, "urlopen", urlopen):
            try:
                return tagged_images.on_docker_hub("somebody/core-api", "1.9.0", waits=(0, 0))
            finally:
                self.assertEqual(left, [])

    def test_a_tag_is_there_or_it_is_not(self):
        self.assertIs(self.ask(200), True)
        self.assertIs(self.ask(404), False)

    def test_no_answer_is_neither(self):
        self.assertIs(self.ask(503, 0, 200), True)
        self.assertIs(self.ask(0, 429, 404), False)
        for last in (500, 0):
            with self.assertRaises(OSError):
                self.ask(0, 500, last)


if __name__ == "__main__":
    unittest.main()
