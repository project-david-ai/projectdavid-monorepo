import json
import unittest

import _paths  # noqa: F401
import changes
import registry as reg


class ImpactTests(unittest.TestCase):
    def setUp(self):
        self.registry = reg.load_registry()

    def impacted(self, *files):
        return changes.impacted(self.registry, list(files))

    def test_docs_only_change_runs_nothing(self):
        result = self.impacted("README.md", "docs/x.md")
        self.assertEqual(result["impacted"], [])
        self.assertFalse(result["all"])

    def test_leaf_change_stays_local(self):
        result = self.impacted("packages/platform/projectdavid_platform/x.py")
        self.assertEqual(result["impacted"], ["platform"])

    def test_library_change_reaches_every_consumer(self):
        result = self.impacted("packages/common/src/projectdavid_common/x.py")
        self.assertEqual(set(result["impacted"]), {"common", "services", "sdk", "core"})

    def test_a_change_of_the_tables_reaches_no_client(self):
        result = self.impacted("packages/orm/src/projectdavid_orm/x.py")
        self.assertEqual(set(result["impacted"]), {"orm", "services", "core"})

    def test_sdk_change_reaches_core_only(self):
        result = self.impacted("packages/sdk/src/projectdavid/x.py")
        self.assertEqual(set(result["impacted"]), {"sdk", "core"})

    def test_core_change_reaches_nothing_else(self):
        result = self.impacted("apps/core/src/api/x.py")
        self.assertEqual(result["impacted"], ["core"])

    def test_tooling_change_runs_everything(self):
        for path in ("tools/ci/changes.py", ".github/workflows/ci.yml", ".github/workflows/_core.yml",
                     ".github/actions/free-disk-space/action.yml"):
            result = self.impacted(path)
            self.assertTrue(result["all"], path)
            self.assertEqual(set(result["impacted"]), set(self.registry["packages"]))

    def test_unknown_base_runs_everything(self):
        self.assertTrue(changes.impacted(self.registry, None)["all"])

    def test_path_prefix_is_not_a_substring_match(self):
        # packages/orm-extra must not count as packages/orm
        self.assertEqual(self.impacted("packages/orm-extra/x.py")["impacted"], [])

    def test_outputs_have_matrices_for_libraries_only(self):
        outputs = changes.build_outputs(self.registry, self.impacted("packages/orm/x.py", "packages/common/x.py"))
        libraries = json.loads(outputs["libraries"])
        self.assertNotIn("core", libraries)
        self.assertEqual(libraries, ["common", "orm", "sdk", "services"])
        lint = json.loads(outputs["lint_matrix"])["include"]
        self.assertEqual([row["package"] for row in lint], libraries)
        test = json.loads(outputs["test_matrix"])["include"]
        self.assertEqual(len(test), sum(len(self.registry["packages"][k]["python"]) for k in libraries))
        self.assertEqual(outputs["pkg_core"], "true")
        self.assertEqual(outputs["pkg_platform"], "false")

    def test_dependencies_come_first(self):
        order = reg.topological(self.registry, ["core"])
        for key in order:
            for dep in self.registry["packages"][key]["internal"]:
                self.assertLess(order.index(dep), order.index(key))


if __name__ == "__main__":
    unittest.main()
