import json
import unittest

import _paths  # noqa: F401
import registry as reg
import released


class ReleasedTests(unittest.TestCase):
    def setUp(self):
        self.registry = reg.load_registry()

    def test_nothing_released_without_component_tags(self):
        found = released.released(self.registry, ["v1.2.3", "random", "orm-v1.0.0-dev.1", "orm-1.0.0"])
        self.assertEqual(found, {})
        self.assertEqual(released.outputs(self.registry, found)["any"], "false")

    def test_library_and_core_tags_are_split(self):
        found = released.released(self.registry, ["orm-v1.21.1", "core-v1.71.0", "sdk-v1.125.0"])
        out = released.outputs(self.registry, found)
        matrix = json.loads(out["libraries"])["include"]
        self.assertEqual({row["package"] for row in matrix}, {"orm", "sdk"})
        self.assertEqual(out["core_version"], "1.71.0")
        self.assertEqual(out["core_tag"], "core-v1.71.0")
        self.assertEqual(out["has_libraries"], "true")

    def test_core_alone_has_no_library_matrix(self):
        out = released.outputs(self.registry, released.released(self.registry, ["core-v2.0.0"]))
        self.assertEqual(out["has_libraries"], "false")
        self.assertEqual(json.loads(out["libraries"]), {"include": []})

    def test_highest_version_wins_when_two_tags_share_a_commit(self):
        found = released.released(self.registry, ["orm-v1.9.0", "orm-v1.10.0"])
        self.assertEqual(found["orm"]["version"], "1.10.0")

    def test_a_component_name_is_not_a_prefix_match(self):
        self.assertEqual(released.released(self.registry, ["common-extra-v1.0.0", "xorm-v1.0.0"]), {})


if __name__ == "__main__":
    unittest.main()
