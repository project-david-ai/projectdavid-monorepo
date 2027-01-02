import unittest
from unittest import mock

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

    def test_the_code_of_a_package_concerns_the_images_that_contain_it(self):
        everything = ["api", "inference", "ingestion", "sandbox", "training"]
        for package, images in {
            "orm": ["api", "inference", "ingestion", "training"],
            "common": everything,
            "services": ["api", "ingestion", "training"],
            "sdk": ["api", "sandbox"],
            "platform": [],
        }.items():
            self.assertEqual(self.on(f"packages/{package}/src/x/y.py"), images, package)
            self.assertEqual(self.on(f"packages/{package}/README.md", f"packages/{package}/tests/test_x.py"), [])

    def test_a_release_concerns_the_images_that_contain_the_package(self):
        before = {"packages/orm": "1.0.0", "packages/sdk": "1.0.0", "packages/platform": "1.0.0", "apps/core": "1.0.0"}

        def on(**changed):
            after = {**before, **{f"packages/{key}": version for key, version in changed.items()}}
            answers = {"old": before, "new": after}
            with mock.patch.object(cc, "git_json", lambda revision, _: answers[revision]):
                flags = cc.affected(self.rules, [cc.MANIFEST, "packages/orm/CHANGELOG.md"], "old", "new")
            return sorted(name for name, flag in flags.items() if flag)

        self.assertEqual(on(), [])
        self.assertEqual(on(sdk="1.0.1"), ["api", "sandbox"])
        self.assertEqual(on(platform="1.0.1"), [])

    def test_what_a_package_asks_for_counts_and_its_version_line_does_not(self):
        texts = {"old": b'[project]\nversion = "1"\ndependencies = ["a>=1"]\n'}

        def on(after):
            texts["new"] = after
            with mock.patch.object(cc, "git_json", lambda *_: {}), \
                    mock.patch.object(cc, "git_file", lambda revision, _: texts[revision]):
                return any(cc.affected(self.rules, ["packages/orm/pyproject.toml"], "old", "new").values())

        self.assertFalse(on(texts["old"].replace(b'"1"', b'"2"')))
        self.assertTrue(on(texts["old"].replace(b"a>=1", b"a>=2")))

    def test_a_file_that_the_image_carries_counts_by_more_than_the_versions_in_it(self):
        compose = "packages/platform/projectdavid_platform/docker-compose.yml"
        module = "packages/platform/projectdavid_platform/__init__.py"
        self.assertEqual(self.on(compose), ["api"])
        self.assertEqual(self.on("packages/platform/projectdavid_platform/start_orchestration.py"), [])
        old = {
            compose: b"services:\n  api:\n    image: thanosprime/projectdavid-core-api:1.98\n    restart: always\n"
                     b"  cache:\n    image: redis:7\n",
            module: b'# the package\n__version__ = "1.64.0"\n',
        }

        def on(path, before, after):
            texts = {"old": old[path], "new": old[path].replace(before, after)}
            self.assertNotEqual(texts["old"], texts["new"])
            with mock.patch.object(cc, "git_json", lambda *_: {}), \
                    mock.patch.object(cc, "git_file", lambda revision, _: texts.get(revision)):
                return sorted(name for name, flag in cc.affected(self.rules, [path], "old", "new").items() if flag)

        self.assertEqual(on(compose, b"core-api:1.98", b"core-api:1.99"), [])
        self.assertEqual(on(module, b"1.64.0", b"1.65.0"), [])
        for before, after in ((b"restart: always", b"restart: no"), (b"redis:7", b"redis:8"),
                              (b"core-api:1.98", b"core-router:1.98")):
            self.assertEqual(on(compose, before, after), ["api"], after)
        self.assertTrue(cc.meaningful_change(None, old[compose]))

    def test_the_installer_concerns_every_image_with_our_packages(self):
        found = self.on("apps/core/docker/siblings/image_packages.py")
        self.assertEqual(found, sorted(name for name, spec in self.rules["components"].items() if spec.get("siblings")))
        # A list says what its release already said.
        self.assertEqual(self.on("apps/core/docker/siblings/api.txt"), [])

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
