"""Which release of a shared package proves a floor, without installing anything."""
from __future__ import annotations

import unittest
import urllib.error
from unittest import mock

import _paths  # noqa: F401
import floors

REGISTRY = {"packages": {
    "base": {"path": "packages/base", "dist": "projectdavid-base", "internal": []},
    "top": {"path": "packages/top", "dist": "projectdavid-top", "internal": ["base"], "lowest": True},
}}


class FloorTests(unittest.TestCase):
    def sources(self, floor: str, here: str, published: bool) -> str:
        projects = {
            "base": {"version": here, "dependencies": ["sqlalchemy>=2"]},
            "top": {"version": "3.0.0", "dependencies": [f"projectdavid_base>={floor}", "fastapi>=0.115,<1"]},
        }
        asked = []

        def on_pypi(dist, version):
            asked.append((dist, version))
            return published

        with mock.patch.object(floors, "_project", lambda registry, key: projects[key]):
            found = floors.sources(REGISTRY, "top", on_pypi)["base"]
            self.assertEqual(floors.lowest(REGISTRY, "top"), ["fastapi>=0.115,<1"])
            self.assertEqual(floors.lowest(REGISTRY, "base"), [])
        self.assertEqual(asked, [("projectdavid-base", here)] if floor == here else [])
        return found

    def test_an_older_floor_is_proved_with_its_release(self):
        self.assertEqual(self.sources("1.1.0", "1.2.0", published=False), "projectdavid-base==1.1.0")

    def test_a_floor_that_is_still_to_be_released_is_proved_with_this_checkout(self):
        for floor in ("1.2.0", "1.3.0"):
            self.assertTrue(self.sources(floor, "1.2.0", published=False).endswith("packages/base"))

    def test_a_released_floor_is_proved_with_its_release(self):
        self.assertEqual(self.sources("1.2.0", "1.2.0", published=True), "projectdavid-base==1.2.0")

    def test_only_a_missing_release_is_missing(self):
        def answer(code):
            return mock.patch("urllib.request.urlopen", side_effect=urllib.error.HTTPError("x", code, "", {}, None))

        with answer(404):
            self.assertFalse(floors.on_pypi("x", "1"))
        with answer(503), self.assertRaises(urllib.error.HTTPError):
            floors.on_pypi("x", "1")


if __name__ == "__main__":
    unittest.main()
