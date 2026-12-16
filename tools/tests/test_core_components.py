import unittest

import _paths  # noqa: F401
import core_components as cc


class ComponentTests(unittest.TestCase):
    def setUp(self):
        self.rules = cc.load_rules()

    def flags(self, *files):
        return cc.affected(self.rules, list(files))

    def on(self, *files):
        return sorted(name for name, flag in self.flags(*files).items() if flag)

    def test_unrelated_change_rebuilds_nothing(self):
        self.assertEqual(self.on("apps/core/README.md", "packages/orm/x.py"), [])

    def test_router_dockerfile_rebuilds_only_router(self):
        self.assertEqual(self.on("apps/core/docker/router/Dockerfile"), ["router"])

    def test_api_sources_rebuild_api_and_ingestion(self):
        self.assertEqual(self.on("apps/core/src/api/entities_api/x.py"), ["api", "ingestion"])

    def test_sandbox_pyproject_is_excluded_from_api(self):
        self.assertNotIn("api", self.on("apps/core/src/api/sandbox/pyproject.toml"))

    def test_shared_docker_files_rebuild_everything(self):
        self.assertEqual(self.on("apps/core/docker/common/entrypoint.sh"), sorted(self.rules["components"]))

    def test_wait_for_it_is_not_shared(self):
        self.assertEqual(self.on("apps/core/docker/common/wait-for-it.sh"), ["sandbox"])

    def test_core_image_ci_tooling_rebuilds_api_and_ingestion(self):
        for path in (".github/workflows/_core.yml", "tools/ci/core_components.py", "tools/ci/core_components.json"):
            self.assertEqual(self.on(path), ["api", "ingestion"], path)

    def test_unknown_base_rebuilds_everything(self):
        self.assertTrue(all(cc.affected(self.rules, None).values()))

    def test_version_only_change_is_not_a_rebuild(self):
        before = b'[project]\nname = "x"\nversion = "1.0.0"\n'
        after = b'[project]\nname = "x"\nversion = "1.0.1"\n'
        self.assertFalse(cc.meaningful_toml_change(before, after))
        self.assertTrue(cc.meaningful_toml_change(before, after.replace(b'"x"', b'"y"')))
        self.assertTrue(cc.meaningful_toml_change(None, after))


if __name__ == "__main__":
    unittest.main()
