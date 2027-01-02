"""The versions of this repository's packages in Core's images, without a build or a registry."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import _paths
import registry as reg
import siblings

REGISTRY = {
    "packages": {
        "base": {"path": "packages/base", "kind": "library", "dist": "projectdavid_base", "internal": []},
        "top": {"path": "packages/top", "kind": "library", "dist": "projectdavid-top", "internal": ["base"]},
        "core": {"path": "apps/core", "kind": "app", "dist": "projectdavid-core", "internal": ["base", "top"]},
    }
}
RULES = {"components": {"api": {"siblings": ["top", "base"]}, "box": {"siblings": ["base"]}, "router": {}}}
NEEDS = {"base": [], "top": ["projectdavid-base>=1.2.0", "requests (>=2,<3)", 'tomli>=2; python_version < "3.11"']}
VERSIONS = {"base": "1.2.0", "top": "3.0.1", "core": "9.0.0"}


def wheel(source: Path, module: str, needs: list[str], extra: dict[str, bytes] | None = None) -> bytes:
    """A wheel of a package's sources, with the metadata that setuptools would write."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for file in sorted((source / "src").rglob("*.py")):
            archive.writestr(file.relative_to(source / "src").as_posix(), file.read_bytes())
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
        lines = ["Metadata-Version: 2.4", f"Name: {module}", *(f"Requires-Dist: {need}" for need in needs)]
        archive.writestr(f"{module}-1.dist-info/METADATA", "\n".join(lines) + "\n\nText\n")
        archive.writestr(f"{module}-1.dist-info/RECORD", "")
    return out.getvalue()


class PyPI:
    """What the index holds: the answers of its JSON interface and of its files."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.asked: list[str] = []

    def add(self, dist: str, version: str, content: bytes, **more) -> str:
        name = f"{dist.replace('-', '_')}-{version}-py3-none-any.whl"
        digest = hashlib.sha256(content).hexdigest()
        url = f"https://files.example.invalid/{name}"
        entry = {"packagetype": "bdist_wheel", "filename": name, "digests": {"sha256": digest}, "url": url, **more}
        source = {"packagetype": "sdist", "filename": f"{dist}-{version}.tar.gz", "digests": {"sha256": "0" * 64}}
        self.files[f"{siblings.PYPI}/{dist}/{version}/json"] = json.dumps({"urls": [source, entry]}).encode()
        self.files[url] = content
        return digest

    def get(self, url: str) -> bytes | None:
        self.asked.append(url)
        return self.files.get(url)


class Tree(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.write(siblings.REGISTRY, json.dumps(REGISTRY))
        self.write(siblings.RULES, json.dumps(RULES))
        paths = {REGISTRY["packages"][key]["path"]: version for key, version in VERSIONS.items()}
        self.write(siblings.MANIFEST, json.dumps(paths))
        for key in ("base", "top"):
            quoted = ", ".join(f"'{need}'" for need in NEEDS[key])
            project = f'[project]\nname = "x"\nversion = "{VERSIONS[key]}"\ndependencies = [{quoted}]\n'
            self.write(f"packages/{key}/pyproject.toml", project)
            self.write(f"packages/{key}/src/projectdavid_{key}/__init__.py", f"NAME = '{key}'\n")
        self.pypi = PyPI()

    def write(self, name: str, text: str) -> None:
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def built(self, key: str, extra=None) -> bytes:
        asked = {"base": [], "top": ["requests<3,>=2", "projectdavid-base>=1.2.0", "tomli>=2; python_version < '3.11'"]}
        return wheel(self.root / f"packages/{key}", f"projectdavid_{key}", asked[key], extra)

    def publish(self, *keys: str) -> dict[str, str]:
        return {key: self.pypi.add(f"projectdavid-{key}", VERSIONS[key], self.built(key)) for key in keys}

    def lock(self, images=(), published=None):
        no_pause = lambda look: siblings.until(look, waits=(), sleep=None)  # noqa: E731
        return siblings.lock_from_pypi(self.root, list(images), published, self.pypi.get, no_pause)


class ImageTests(Tree):
    def test_an_image_names_whatever_its_packages_need(self):
        self.assertEqual(siblings.image_siblings(RULES, REGISTRY), {"api": ["base", "top"], "box": ["base"]})
        with self.assertRaisesRegex(siblings.SiblingError, "api image needs base"):
            siblings.image_siblings({"components": {"api": {"siblings": ["top"]}}}, REGISTRY)

    def test_the_libraries_of_the_images_are_published_first(self):
        self.assertEqual(siblings.before_images(REGISTRY, RULES), {"base", "top"})
        real = siblings.before_images(reg.load_registry(), siblings.load(_paths.ROOT, siblings.RULES))
        self.assertEqual(real, {"orm", "common", "services", "sdk"})

    def test_lists_hold_one_exact_version_each(self):
        files = siblings.pin_files(REGISTRY, RULES, VERSIONS)
        self.assertEqual(sorted(files), ["apps/core/docker/siblings/api.txt", "apps/core/docker/siblings/box.txt"])
        pins = [line for line in files["apps/core/docker/siblings/api.txt"].splitlines() if line[0] != "#"]
        self.assertEqual(pins, ["projectdavid-base==1.2.0", "projectdavid-top==3.0.1"])

    def test_a_list_that_lags_behind_the_manifest_is_named_and_written(self):
        self.assertEqual(len(siblings.behind(self.root)), 2)
        siblings.write(self.root, siblings.pin_files(REGISTRY, RULES, VERSIONS))
        self.assertEqual(siblings.behind(self.root), [])
        self.write(siblings.MANIFEST, json.dumps({"packages/base": "1.2.1", "packages/top": "3.0.1", "apps/core": "9.0.0"}))
        self.assertEqual(len(siblings.behind(self.root)), 2)

    def test_only_a_stable_version_can_be_installed(self):
        self.write(siblings.MANIFEST, json.dumps({"packages/base": "1.2", "packages/top": "3.0.1", "apps/core": "9.0.0"}))
        with self.assertRaisesRegex(siblings.SiblingError, "base has no stable version"):
            siblings.versions(self.root)

    def test_the_committed_lists_have_this_form(self):
        """Their versions may lag behind the manifest: a release writes its own from it."""
        root = _paths.ROOT
        images = siblings.image_siblings(siblings.load(root, siblings.RULES), reg.load_registry())
        for image, keys in images.items():
            text = (root / siblings.PINS / f"{image}.txt").read_text(encoding="utf-8")
            pins = [tuple(line.split("==")) for line in text.splitlines() if not line.startswith("#")]
            self.assertEqual(text, siblings.pin_text(image, [(name, version, "") for name, version in pins]))
            dists = sorted(reg.normalize(reg.load_registry()["packages"][key]["dist"]) for key in keys)
            self.assertEqual([name for name, _ in pins], dists, image)


class WheelTests(Tree):
    def test_one_requirement_has_one_spelling(self):
        same = ["Foo_Bar[X]<2, >=1 ; python_version<'3.11'", 'foo-bar[x] (>=1,<2); (python_version < "3.11")']
        self.assertEqual({siblings.canonical(text) for text in same}, {'foo-bar[x]<2,>=1;python_version<"3.11"'})
        self.assertNotEqual(siblings.canonical("foo>=1"), siblings.canonical("foo>=2"))

    def test_an_extra_is_a_condition(self):
        project = {"dependencies": ["a"], "optional-dependencies": {"web": ["b>=1", 'c; sys_platform == "linux"']}}
        built = ["a", 'b>=1; extra == "web"', 'c; sys_platform == "linux" and extra == "web"']
        self.assertEqual(siblings.declared(project), {siblings.canonical(text) for text in built})

    def test_a_wheel_of_this_source_is_accepted(self):
        for key in ("base", "top"):
            self.assertEqual(siblings.differences(self.built(key), self.root / f"packages/{key}"), [])

    def test_every_difference_is_named(self):
        package = self.root / "packages/top"
        before = self.built("top")
        cases = {
            "projectdavid_top/__init__.py differs": lambda: self.write("packages/top/src/projectdavid_top/__init__.py", "NAME = 2\n"),
            "projectdavid_top/new.py is not in the wheel": lambda: self.write("packages/top/src/projectdavid_top/new.py", "x = 1\n"),
            "it asks for other packages: requests<3,>=2, requests<4,>=2": lambda: self.write(
                "packages/top/pyproject.toml", (package / "pyproject.toml").read_text().replace("<3", "<4")
            ),
        }
        expected = []
        for problem, change in cases.items():
            change()
            expected.append(problem)
            self.assertEqual(siblings.differences(before, package), expected)
        more = self.built("top", {"projectdavid_top/gone.py": b"y = 1\n"})
        self.assertIn("projectdavid_top/gone.py is only in the wheel", siblings.differences(more, package))

    def test_the_index_has_to_hold_one_wheel(self):
        def look():
            return siblings.wheel_on_pypi("projectdavid-base", "1.2.0", self.pypi.get)

        self.assertIsNone(look())
        digest = self.publish("base")["base"]
        self.assertEqual(look()["sha256"], digest)
        self.pypi.add("projectdavid-base", "1.2.0", b"x", yanked=True)
        with self.assertRaisesRegex(siblings.SiblingError, "no one wheel"):
            look()
        address = f"{siblings.PYPI}/projectdavid-base/1.2.0/json"
        urls = json.loads(self.pypi.files[address])["urls"]
        self.pypi.files[address] = json.dumps({"urls": [{**urls[1], "yanked": False}] * 2}).encode()
        with self.assertRaisesRegex(siblings.SiblingError, "no one wheel"):
            look()
        self.pypi.files[address] = json.dumps({"urls": urls[:1]}).encode()
        self.assertIsNone(look(), "a release whose wheel is still to come")


class WaitingTests(unittest.TestCase):
    def run_until(self, *answers, waits=(1, 2)):
        pauses, answers = [], list(answers)

        def look():
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with contextlib.suppress(OSError):
            return siblings.until(look, waits, pauses.append), pauses, answers
        return "raised", pauses, answers

    def test_it_looks_again_until_there_is_an_answer(self):
        self.assertEqual(self.run_until(None, "here", "never asked"), ("here", [1], ["never asked"]))
        self.assertEqual(self.run_until(None, None, None), (None, [1, 2], []))

    def test_a_network_fault_is_not_an_answer(self):
        self.assertEqual(self.run_until(OSError("down"), "here"), ("here", [1], []))
        self.assertEqual(self.run_until(OSError(), OSError(), OSError()), ("raised", [1, 2], []))

    def test_a_refusal_is_final(self):
        with self.assertRaises(siblings.SiblingError):
            self.run_until(siblings.SiblingError("yanked"), "never asked")


class LockTests(Tree):
    def hashes(self, image: str) -> str:
        return (self.root / siblings.LOCKED / f"{image}.txt").read_text(encoding="utf-8")

    def test_a_release_installs_the_published_wheels_by_their_hashes(self):
        digests = self.publish("base", "top")
        self.write(f"{siblings.LOCKED}/projectdavid_base-0.0.1-py3-none-any.whl", "an older build")
        record = self.lock()
        self.assertEqual({key: entry["sha256"] for key, entry in record.items()}, digests)
        self.assertEqual({entry["from"] for entry in record.values()}, {"an earlier release"})
        self.assertIn(f"projectdavid-top==3.0.1 --hash=sha256:{digests['top']}\n", self.hashes("api"))
        self.assertNotIn("projectdavid-top", self.hashes("box"))
        names = sorted(path.name for path in (self.root / siblings.LOCKED).iterdir())
        self.assertEqual(names, ["api.txt", "box.txt"], "no wheel: pip takes them from PyPI")

    def test_one_image_gets_its_list_alone(self):
        self.publish("base")
        self.assertEqual(list(self.lock(["box"])), ["base"])
        self.assertFalse((self.root / siblings.LOCKED / "api.txt").exists())
        self.assertEqual(self.lock(["router"]), {})
        with self.assertRaisesRegex(siblings.SiblingError, "no such image: bax"):
            self.lock(["bax"])

    def test_what_is_not_published_stops_the_release(self):
        self.publish("base")
        with self.assertRaisesRegex(siblings.SiblingError, "projectdavid-top 3.0.1 is not on PyPI"):
            self.lock()

    def test_a_change_that_was_never_released_stops_it(self):
        self.publish("base", "top")
        self.write("packages/base/src/projectdavid_base/__init__.py", "NAME = 'changed'\n")
        with self.assertRaisesRegex(siblings.SiblingError, "base 1.2.0 on PyPI is not the source of this commit"):
            self.lock()

    def test_a_file_that_is_not_what_the_index_says_stops_it(self):
        self.publish("base", "top")
        url = next(url for url in self.pypi.files if url.endswith("projectdavid_base-1.2.0-py3-none-any.whl"))
        self.pypi.files[url] += b"more"
        with self.assertRaisesRegex(siblings.SiblingError, "is not what PyPI says"):
            self.lock()

    def test_what_this_release_built_has_to_be_what_is_published(self):
        digests = self.publish("base", "top")
        published = self.root / "published"
        entry = {"package": "top", "version": "3.0.1", "sha256": digests["top"]}
        self.write("published/top.json", json.dumps(entry))
        self.assertEqual(self.lock(published=published)["top"]["from"], "this release")
        self.write("published/top.json", json.dumps({**entry, "sha256": "1" * 64}))
        with self.assertRaisesRegex(siblings.SiblingError, "not the wheel that this release built"):
            self.lock(published=published)

    def lock_checkout(self) -> tuple[dict, set[str]]:
        """What a checkout locks, with a build that answers at once, and the times it was given."""
        import build_check

        when = set()

        def build(source: Path, outdir: Path, tools: Path, epoch: str) -> list[Path]:
            when.add(epoch)
            outdir.mkdir(parents=True)
            key = source.name
            target = outdir / f"projectdavid_{key}-{VERSIONS[key]}-py3-none-any.whl"
            target.write_bytes(self.built(key))
            archive = outdir / f"projectdavid_{key}.tar.gz"
            archive.write_bytes(b"")
            return [archive, target]

        with mock.patch.object(build_check, "build", build):
            return siblings.lock_from_checkout(self.root, []), when

    def test_a_checkout_builds_its_own(self):
        import build_check

        record, when = self.lock_checkout()
        self.assertEqual(when, {build_check.NO_COMMIT})
        for key, entry in record.items():
            file = self.root / siblings.LOCKED / entry["wheel"]
            self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), entry["sha256"])
            self.assertIn(f"--hash=sha256:{entry['sha256']}", self.hashes("api"), key)

    def test_an_image_brings_the_files_that_a_deployment_takes(self):
        name = "packages/platform/stack/docker/proxy.conf"
        self.write(name, "listen 80;\n")
        components = {**RULES["components"], "api": {**RULES["components"]["api"], "carries": [name]}}
        self.write(siblings.RULES, json.dumps({"components": components}))
        self.publish("base", "top")
        carried = self.root / siblings.CARRIED / "stack/docker/proxy.conf"
        for lock, there in ((self.lock, True), (lambda: self.lock(["box"]), False),
                            (self.lock_checkout, True), (lambda: self.lock(["api"]), True)):
            lock()
            self.assertEqual(carried.is_file() and carried.read_text() == "listen 80;\n", there)

    def test_the_files_that_the_api_brings_are_enough_to_take_a_service_from_them(self):
        rules = json.loads((_paths.ROOT / siblings.RULES).read_text(encoding="utf-8"))
        names = set(rules["components"]["api"]["carries"])
        for name in names:
            text = (_paths.ROOT / name).read_text(encoding="utf-8")
            if name.endswith(".py"):
                for module in re.findall(r"(?m)^from \.(\w+) import", text):
                    self.assertIn(f"packages/platform/projectdavid_platform/{module}.py", names)

    def test_git_ignores_what_a_build_writes(self):
        text = (_paths.ROOT / "apps/core/.gitignore").read_text(encoding="utf-8")
        self.assertIn("docker/siblings/locked/", text.splitlines())


class PublicationTests(Tree):
    def test_a_package_waits_for_what_it_asks_for(self):
        self.assertEqual(siblings.asked_siblings(self.root, "top"), {"projectdavid-base": "1.2.0"})
        with self.assertRaisesRegex(siblings.SiblingError, "top asks for projectdavid-base 1.2.0"):
            siblings.wait_for_siblings(self.root, "top", self.pypi.get, waits=())
        self.publish("base")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            siblings.wait_for_siblings(self.root, "top", self.pypi.get, waits=())
        self.assertIn("projectdavid-base 1.2.0 is on PyPI", out.getvalue())

    def test_a_person_has_time_to_approve_the_other_package(self):
        self.assertGreaterEqual(sum(siblings.WAITS_FOR_A_SIBLING), 20 * 60)

    def test_what_was_built_has_to_be_what_is_served(self):
        dist = self.root / "dist"
        self.write("dist/projectdavid-base-1.2.0.tar.gz", "source")
        (dist / "projectdavid_base-1.2.0-py3-none-any.whl").write_bytes(self.built("base"))

        def confirm():
            no_pause = lambda look: siblings.until(look, waits=(), sleep=None)  # noqa: E731
            return siblings.confirm(self.root, "base", dist, self.pypi.get, no_pause)

        with self.assertRaisesRegex(siblings.SiblingError, "does not have both files"):
            confirm()
        digest = self.publish("base")["base"]
        entry = confirm()
        self.assertEqual((entry["package"], entry["version"], entry["sha256"]), ("base", "1.2.0", digest))
        self.pypi.add("projectdavid-base", "1.2.0", b"another build")
        with self.assertRaisesRegex(siblings.SiblingError, "serves another"):
            confirm()
        self.pypi.add("projectdavid-base", "1.2.0", self.built("base"), yanked=True)
        with self.assertRaisesRegex(siblings.SiblingError, "serves another"):
            confirm()
        self.write("dist/second-1-py3-none-any.whl", "")
        with self.assertRaisesRegex(siblings.SiblingError, "one wheel and one source archive"):
            confirm()


if __name__ == "__main__":
    unittest.main()
