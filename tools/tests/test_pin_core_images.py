import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401
import pin_core_images as pin

COMPOSE = """services:
  api:
    image: thanosprime/projectdavid-core-api:{minor}
  ingestion-worker:
    image: thanosprime/projectdavid-core-ingestion-worker:{minor}
  sandbox:
    image: thanosprime/projectdavid-core-sandbox:{minor}
"""


def make(root: Path, minor="1.70", ingestion=True, extra=None):
    text = COMPOSE.format(minor=minor)
    if not ingestion:
        text = text.replace("  ingestion-worker:\n    image: thanosprime/projectdavid-core-ingestion-worker:%s\n" % minor, "")
    for name in pin.BASE_FILES:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    for name, content in (extra or {}).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content)


class PinTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_patch_release_changes_nothing(self):
        make(self.root)
        changes, why = pin.plan(self.root, "1.70.5")
        self.assertEqual(changes, {})
        self.assertIn("patch release", why)

    def test_minor_bump_rewrites_every_variant(self):
        make(self.root, extra={
            "docker-compose.gpu.yml": "    image: thanosprime/projectdavid-core-api:1.70.2\n    image: thanosprime/projectdavid-core-router:latest\n",
            "PINNED_IMAGES.md": "api :1.70.2 and sandbox :latest\n",
        })
        changes, _ = pin.plan(self.root, "1.71.0")
        by_name = {p.name: t for p, t in changes.items()}
        self.assertIn(":1.71", by_name["docker-compose.gpu.yml"])
        self.assertNotIn("1.70", by_name["docker-compose.gpu.yml"])
        self.assertIn("projectdavid-core-router:1.71", by_name["docker-compose.gpu.yml"])
        self.assertEqual(by_name["PINNED_IMAGES.md"], "api :1.71 and sandbox :1.71\n")
        self.assertEqual(len([p for p in changes if p.name == "docker-compose.yml"]), 2)  # root and packaged copy

    def test_pins_stay_while_ingestion_worker_is_missing(self):
        make(self.root, ingestion=False)
        changes, why = pin.plan(self.root, "1.71.0")
        self.assertEqual(changes, {})
        self.assertIn("ingestion", why)

    def test_same_minor_but_unpinned_ingestion_still_rewrites(self):
        make(self.root)
        (self.root / "docker-compose.yml").write_text(
            COMPOSE.format(minor="1.70").replace("ingestion-worker:1.70", "ingestion-worker:1.70.3"))
        changes, _ = pin.plan(self.root, "1.70.4")
        self.assertEqual({p.name for p in changes}, {"docker-compose.yml"})

    def test_rejects_prerelease_versions(self):
        with self.assertRaises(ValueError):
            pin.minor_of("1.71.0-dev.1")

    def test_ports_the_three_legacy_substitutions(self):
        text = ("thanosprime/projectdavid-core-api:1.2.3\nthanosprime/projectdavid-core-api:1.2\n"
                "thanosprime/projectdavid-core-api:latest\nthanosprime/other:1.2.3\n")
        self.assertEqual(pin.rewrite(text, "9.9"),
                         "thanosprime/projectdavid-core-api:9.9\nthanosprime/projectdavid-core-api:9.9\n"
                         "thanosprime/projectdavid-core-api:9.9\nthanosprime/other:1.2.3\n")


if __name__ == "__main__":
    unittest.main()
