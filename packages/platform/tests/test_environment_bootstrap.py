"""Exercise first-run generation without pulling images or starting services."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values
from typer.testing import CliRunner

from projectdavid_platform.runtime_storage import check_storage
from projectdavid_platform.start_orchestration import Orchestrator, app


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.env = self.root / ".env"
        self.addCleanup(os.chdir, Path.cwd())
        guard = patch.dict(os.environ)
        guard.start()
        self.addCleanup(guard.stop)
        for key in list(os.environ):
            if (
                key.startswith(("COMPOSE_", "STORAGE_", "SMBCLIENT_", "PDAVID_"))
                or key == "HF_TOKEN"
            ):
                del os.environ[key]

    def invoke(self, profile=None, *, reject=None):
        args = ["--runtime-dir", str(self.root), "--mode", "up"]
        if profile:
            args.extend(["--environment", profile])
        with (
            patch.object(Orchestrator, "run", autospec=True) as start,
            patch.object(Orchestrator, "_print_summary"),
            patch.object(Orchestrator, "_prompt_user_required"),
        ):
            result = CliRunner().invoke(app, args)
        if reject:
            self.assertNotEqual(result.exit_code, 0)
            self.assertIn(reject, result.output)
            start.assert_not_called()
            return None
        self.assertEqual(result.exit_code, 0, "Bootstrap failed")
        start.assert_called_once()
        return start.call_args.args[0]

    def test_dev_creates_complete_samba_config_and_reuses_it(self):
        self.invoke("dev")
        first = dotenv_values(self.env)
        self.assertEqual(first["STORAGE_BACKEND"], "samba")
        keys = (
            "DATABASE_URL",
            "MYSQL_PASSWORD",
            "SMBCLIENT_SERVER",
            "SMBCLIENT_SHARE",
            "SMBCLIENT_USERNAME",
            "SMBCLIENT_PASSWORD",
            "INGESTION_QUERY_TOKEN",
        )
        self.assertTrue(all(first.get(key) for key in keys))
        self.assertTrue(first["MYSQL_PASSWORD"] in first["DATABASE_URL"])
        for profile in (None, "dev"):
            self.invoke(profile)
            again = dotenv_values(self.env)
            self.assertTrue(
                all(first[k] == again[k] for k in (*keys, "STORAGE_BACKEND"))
            )

    def test_sovereign_filesystem(self):
        self.invoke("sovereign")
        self.assertEqual(dotenv_values(self.env)["STORAGE_BACKEND"], "local")

    def test_other_backend_is_untouched(self):
        self.env.write_bytes(b"STORAGE_BACKEND=s3\nDATABASE_URL=existing\n")
        before = self.env.read_bytes()
        self.invoke("dev", reject="STORAGE_BACKEND")
        self.assertEqual(self.env.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.env])

    def test_partial_env_is_left_alone(self):
        self.env.write_bytes(b"STORAGE_BACKEND=samba\n")
        self.invoke("dev", reject="DATABASE_URL")
        self.assertEqual(self.env.read_bytes(), b"STORAGE_BACKEND=samba\n")
        self.assertEqual(list(self.root.iterdir()), [self.env])

    def test_missing_password_is_not_regenerated(self):
        self.invoke("dev")
        original = self.env.read_bytes().splitlines(keepends=True)
        incomplete = b"".join(
            line for line in original if not line.startswith(b"SMBCLIENT_PASSWORD=")
        )
        self.env.write_bytes(incomplete)
        self.invoke("dev", reject="SMBCLIENT_PASSWORD")
        self.assertTrue(self.env.read_bytes() == incomplete)

    def test_hosted_production_stays_with_release_workflow(self):
        self.invoke("production", reject="release workflow")
        self.assertEqual(list(self.root.iterdir()), [])

    @unittest.skipUnless(shutil.which("docker"), "requires Docker Compose")
    def test_dev_compose_render(self):
        instance = self.invoke("dev")
        self.assertIn("ingestion-worker", instance.compose_config["services"])
        check_storage(instance._compose_files(), "samba")
