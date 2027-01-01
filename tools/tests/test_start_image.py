"""The start check of an image, against a Docker that only answers."""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _paths
import start_image
import yaml

RULES = json.loads(start_image.RULES.read_text(encoding="utf-8"))["components"]
LIST = "projectdavid==1.0.0 --hash=sha256:00\n"


class Docker:
    """Answers the commands that the check gives, and remembers them."""

    def __init__(self, running=True, there=LIST, database="here"):
        self.running, self.there, self.database = running, there, database
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str, check: bool = True) -> str:
        self.calls.append(args)
        if args[0] == "inspect":
            return json.dumps([{"State": {"Running": self.running, "ExitCode": 3}}])
        if args[0] == "port":
            return "127.0.0.1:49153\n"
        if args[0] == "exec" and "mysql" in args:
            return self.database
        if args[0] == "run" and "-c" in args and "locked" in args[-1]:
            return self.there
        return "done\n"

    def ran(self, *words: str) -> list[tuple[str, ...]]:
        return [call for call in self.calls if set(words) <= set(call)]


class StartTests(unittest.TestCase):
    def check(self, component: str, docker: Docker, answers=None, *options: str):
        """Run the command; ``answers`` maps a path to its status, and unnamed paths answer well."""
        service = start_image.SERVICES[component]
        expected = {path: status for path, _, status in service.answers} | (answers or {})
        output = io.StringIO()
        with (
            mock.patch.object(start_image, "docker", docker),
            mock.patch.object(start_image, "status", lambda url, _: expected[re.sub(r"^http://[^/]+", "", url)]),
            mock.patch.object(start_image, "DATABASE_SECONDS", 0),
            mock.patch.object(start_image, "SERVICE_SECONDS", 0),
            mock.patch("time.sleep"),
            mock.patch("subprocess.run"),
            mock.patch.object(sys, "argv", ["start_image.py", component, "an/image", *options]),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            try:
                start_image.main()
            except SystemExit as error:
                return str(error)
        return output.getvalue()

    def test_every_image_has_a_check(self):
        self.assertEqual(set(start_image.SERVICES), set(RULES))
        for component, service in start_image.SERVICES.items():
            self.assertNotEqual(bool(service.answers), bool(service.imports), component)
            text = (_paths.ROOT / "apps/core" / RULES[component]["dockerfile"]).read_text(encoding="utf-8")
            if service.port:
                self.assertRegex(text, rf"(?m)^EXPOSE {service.port}$")
            if RULES[component].get("siblings"):
                self.assertEqual("--base" in text, service.base, component)

    def test_ci_starts_each_image_that_fits(self):
        workflow = yaml.safe_load((_paths.ROOT / ".github/workflows/_core.yml").read_text(encoding="utf-8"))
        job = workflow["jobs"]["images"]
        started = set(json.loads(re.search(r"fromJSON\('(.*?)'\)", job["env"]["STARTS"])[1]))
        self.assertEqual(set(RULES) - started, {"training", "inference"})
        build = next(step["with"] for step in job["steps"] if "build-push-action" in step.get("uses", ""))
        self.assertEqual((build["push"], build["load"]), (False, "${{ env.STARTS }}"))

    def test_the_stores_are_those_of_the_platform(self):
        services = yaml.safe_load(start_image.COMPOSE.read_text(encoding="utf-8"))["services"]
        self.assertEqual(start_image.store_images(), (services["db"]["image"], services["redis"]["image"]))
        self.assertTrue(all("@sha256:" in image for image in start_image.store_images()))

    def test_the_api_is_started_asked_and_compared_with_its_database(self):
        docker = Docker()
        self.assertTrue(self.check("api", docker).endswith("an/image starts\n"))
        self.assertTrue(docker.ran("run", "an/image", "check", "api"))
        self.assertTrue(docker.ran("exec", "check", "api", "--database"))
        started = docker.ran("run", "--detach", "an/image")[0]
        self.assertEqual(started[-1], "an/image", "its own command")
        self.assertIn("127.0.0.1::9000", started)

    def test_an_image_that_does_not_need_a_store_gets_none(self):
        docker = Docker()
        self.check("router", docker)
        self.assertEqual(len(docker.ran("run", "--detach")), 1)
        self.assertFalse(docker.ran("image_packages.py"))

    def test_an_image_that_is_not_started_is_imported(self):
        docker = Docker()
        self.assertIn("inference: its modules can be imported", self.check("inference", docker))
        self.assertFalse(docker.ran("--detach"))
        self.assertTrue(docker.ran("check", "inference", "--base"))

    def test_an_image_of_another_list_is_refused(self):
        with tempfile.TemporaryDirectory() as work:
            wanted = Path(work) / "sandbox.txt"
            wanted.write_text(LIST, encoding="utf-8")
            self.assertIn("starts", self.check("sandbox", Docker(), None, "--list", str(wanted)))
            other = Docker(there=LIST.replace("1.0.0", "0.9.0"))
            self.assertIn("built from another list", self.check("sandbox", other, None, "--list", str(wanted)))
            self.assertFalse(other.ran("--detach"))

    def test_whatever_does_not_work_fails_and_leaves_nothing(self):
        cases = {
            "the service stopped with 3": (Docker(running=False), {}),
            "the database did not answer": (Docker(database=""), {}),
            "api did not answer": (Docker(), {"/openapi.json": 0}),
            "/v1/assistants answered 500, not 401": (Docker(), {"/v1/assistants": 500}),
        }
        for message, (docker, answers) in cases.items():
            with self.subTest(message):
                self.assertIn(message, self.check("api", docker, answers))
                removed = {call[-1] for call in docker.calls if call[0] == "rm"}
                self.assertEqual(len(removed), 3)
                self.assertEqual(docker.calls[-1][:2], ("network", "rm"))


if __name__ == "__main__":
    unittest.main()
