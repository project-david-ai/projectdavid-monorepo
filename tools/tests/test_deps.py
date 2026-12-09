import unittest

import _paths  # noqa: F401
import deps
import registry as reg


class StripTests(unittest.TestCase):
    def setUp(self):
        self.registry = reg.load_registry()

    def test_drops_internal_plain_and_hashed_entries(self):
        text = (
            "fastapi==0.1 \\\n    --hash=sha256:aaa \\\n    --hash=sha256:bbb\n"
            "projectdavid-orm==1.19.0 \\\n    --hash=sha256:ccc\n"
            "projectdavid_common>=0.1\n"
            "# a comment\n"
            "sqlalchemy>=2\n"
        )
        out = deps.strip_internal(self.registry, text)
        self.assertIn("fastapi==0.1", out)
        self.assertIn("--hash=sha256:bbb", out)
        self.assertIn("sqlalchemy>=2", out)
        self.assertNotIn("projectdavid-orm", out)
        self.assertNotIn("ccc", out)
        self.assertNotIn("projectdavid_common", out)

    def test_does_not_mistake_similar_names_for_internal(self):
        out = deps.strip_internal(self.registry, "projectdavid-something-else>=1\nprojectdavid>=1\n")
        self.assertIn("projectdavid-something-else", out)
        self.assertNotIn("\nprojectdavid>=1", "\n" + out)

    def test_requirements_never_contain_internal_distributions(self):
        internal = reg.internal_dists(self.registry)
        for key in self.registry["packages"]:
            for requirement in deps.external_requirements(self.registry, key, ["dev"]):
                self.assertNotIn(reg.requirement_name(requirement), internal, f"{key}: {requirement}")

    def test_exclude_self_lists_only_what_the_siblings_need(self):
        with_self = set(deps.external_requirements(self.registry, "core", []))
        siblings_only = set(deps.external_requirements(self.registry, "core", [], include_self=False))
        self.assertIn("sseclient-py>=1.7.2,<2.0", siblings_only)  # the SDK's own dependency
        self.assertLessEqual(siblings_only, with_self)
        self.assertEqual(deps.external_requirements(self.registry, "orm", [], include_self=False), [])

    def test_requirement_name_normalises(self):
        self.assertEqual(reg.requirement_name("Projectdavid_Common[extra]>=1; python_version>'3'"), "projectdavid-common")
        self.assertIsNone(reg.requirement_name("--hash=sha256:abc"))
        self.assertIsNone(reg.requirement_name("# comment"))


if __name__ == "__main__":
    unittest.main()
