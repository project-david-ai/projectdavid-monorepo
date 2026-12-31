"""What the published packages ask for (spec 012, INV-SDK-02 and INV-SDK-06).

pip resolves against a package's metadata, so the floor that it declares for a shared package has
to hold every name that it imports from it, or an upgrade of the one package alone passes pip and
fails at import. CI proves that for each library by installing the shared packages at their floors
and importing every module (``tools/ci/floors.py``); these tests keep that check in place and
working, without a network. The last ones look at the other side: that a client installs nothing
that only the server works with.
"""

from __future__ import annotations

import importlib
import os
import re
import subprocess
import sys

import pytest
import yaml
from conftest import CODE_ROOT, SOURCE_DIRS
from fastapi import HTTPException
from invariant_support import principal

TOOLING = ("floors", "deps", "registry")


@pytest.fixture
def floors(monkeypatch):
    """``tools/ci/floors.py`` of the code under test."""
    monkeypatch.syspath_prepend(str(CODE_ROOT / "tools" / "ci"))
    for name in TOOLING:
        monkeypatch.delitem(sys.modules, name, raising=False)
    import floors as module

    yield module
    for name in TOOLING:
        sys.modules.pop(name, None)


def _version(text: str) -> tuple:
    return tuple(int(part) for part in text.split("."))


@pytest.mark.invariant("INV-SDK-02")
def test_ci_installs_every_library_at_its_floors_and_the_gate_requires_it():
    workflow = yaml.safe_load(
        (CODE_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    )
    job = workflow["jobs"]["floors"]
    assert job["if"] == "needs.changes.outputs.has_libraries == 'true'"
    assert (
        job["strategy"]["matrix"]
        == "${{ fromJSON(needs.changes.outputs.lint_matrix) }}"
    )
    assert any(
        step.get("run", "").startswith(
            "python tools/ci/floors.py ${{ matrix.package }} "
        )
        for step in job["steps"]
    )
    assert "floors" in workflow["jobs"]["ci-gate"]["needs"]


def _probe(root, shared_names: str) -> None:
    """An installed distribution whose submodule imports ``Added`` from a shared package."""
    files = {
        "floorprobe/__init__.py": "",
        "floorprobe/__main__.py": "raise SystemExit('a __main__ module is not imported')\n",
        "floorprobe/sub/__init__.py": "",
        "floorprobe/sub/user.py": "from floorshared import Added\n",
        "floorshared/__init__.py": shared_names,
        "floorprobe-1.0.dist-info/METADATA": "Metadata-Version: 2.1\nName: floorprobe\nVersion: 1.0\n",
    }
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    record = [name for name in files if name.startswith("floorprobe")]
    (root / "floorprobe-1.0.dist-info/RECORD").write_text(
        "".join(f"{name},,\n" for name in record), encoding="utf-8"
    )


@pytest.mark.invariant("INV-SDK-02")
@pytest.mark.parametrize(
    ("shared_names", "imports"), [("Added = 1\n", True), ("Older = 1\n", False)]
)
def test_a_name_that_the_floor_lacks_fails_the_import_of_the_whole_library(
    floors, tmp_path, shared_names, imports
):
    _probe(tmp_path, shared_names)
    env = {**os.environ, "PYTHONPATH": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}

    done = subprocess.run(
        [sys.executable, "-c", floors.IMPORT_ALL, "floorprobe"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert (done.returncode == 0) is imports, done.stderr
    if not imports:
        assert "cannot import name 'Added'" in done.stderr


@pytest.mark.invariant("INV-SDK-02")
def test_the_floor_that_is_installed_is_the_highest_that_the_closure_declares(
    floors, monkeypatch, tmp_path
):
    registry = {
        "packages": {
            key: {"path": key, "dist": f"toy-{key}", "internal": internal}
            for key, internal in (("a", []), ("b", ["a"]), ("c", ["a", "b"]))
        }
    }

    def library(key: str, version: str, *dependencies: str) -> None:
        directory = tmp_path / key
        directory.mkdir(exist_ok=True)
        listed = "".join(f'  "{dependency}",\n' for dependency in dependencies)
        (directory / "pyproject.toml").write_text(
            f'[project]\nname = "toy-{key}"\nversion = "{version}"\n'
            f"dependencies = [\n{listed}]\n",
            encoding="utf-8",
        )

    library("a", "3.0.0")
    library("b", "3.0.0", "toy-a>=2.0.0")
    library("c", "1.0.0", "toy-a>=1.0.0", "toy-b>=4.0.0")
    monkeypatch.setattr(floors.reg, "ROOT", tmp_path)

    assert floors.floors(registry, "c") == {"a": "2.0.0", "b": "4.0.0"}
    # A floor that names a release which the tree has not made yet is the checkout's package.
    assert floors.sources(registry, "c") == {
        "a": "toy-a==2.0.0",
        "b": str(tmp_path / "b"),
    }
    library("b", "3.0.0", "toy-a")
    with pytest.raises(floors.FloorError):
        floors.floors(registry, "c")


@pytest.mark.invariant("INV-SDK-02")
def test_every_shared_package_that_a_library_needs_has_a_floor(floors):
    registry = floors.reg.load_registry()
    libraries = [
        key for key, pkg in registry["packages"].items() if pkg["kind"] == "library"
    ]
    assert {"orm", "common", "services", "sdk", "platform"} <= set(libraries)
    for key in libraries:
        floors.floors(registry, key)  # raises for a shared package without a floor


@pytest.mark.invariant("INV-SDK-02")
def test_the_sdk_asks_for_the_release_of_common_that_has_what_it_imports(floors):
    """GAP-218: ``ReasoningEffort`` came with projectdavid-common 0.85.0."""
    runs = CODE_ROOT / "packages/sdk/src/projectdavid/clients/runs.py"
    assert "ReasoningEffort" in runs.read_text(encoding="utf-8")
    listed = re.search(
        r"^projectdavid_common>=([0-9.]+)",
        (CODE_ROOT / "packages/sdk/requirements.txt").read_text(encoding="utf-8"),
        re.MULTILINE,
    )

    declared = floors.floors(floors.reg.load_registry(), "sdk")["common"]

    assert _version(declared) >= (0, 85, 0)
    assert listed and _version(listed.group(1)) >= (0, 85, 0)


# --- INV-SDK-06: what an application installs with the SDK -------------------------------------

#: What only the server works with: its tables, the toolkit and the driver of its database, its
#: hashing of passwords, its storage. As the package index names them, and as Python imports them.
SERVERS_OWN = {
    "projectdavid-orm": "projectdavid_orm",
    "projectdavid-services": "projectdavid_services",
    "sqlalchemy": "sqlalchemy",
    "pymysql": "pymysql",
    "passlib": "passlib",
    "bcrypt": "bcrypt",
}

#: Imports every module of the SDK and of the shared package where the named packages are missing.
IMPORT_WITHOUT = """
import importlib, pkgutil, sys
for missing in sys.argv[1:]:
    sys.modules[missing] = None
loaded = 0
for top in ("projectdavid", "projectdavid_code", "projectdavid_common"):
    package = importlib.import_module(top)
    for info in pkgutil.walk_packages(package.__path__, top + "."):
        if info.name.rsplit(".", 1)[-1] == "__main__":
            continue
        try:
            importlib.import_module(info.name)
        except ModuleNotFoundError as error:
            if error.name != "acp":  # the editor's mode has an extra of its own
                raise
        loaded += 1
print(loaded)
"""


@pytest.mark.invariant("INV-SDK-06")
def test_nothing_that_only_the_server_needs_comes_with_the_sdk(floors):
    registry = floors.reg.load_registry()
    own = floors.reg.internal_dists(registry)
    asked, waiting = {}, ["sdk"]
    while waiting:
        key = waiting.pop()
        declared = floors.reg.read_pyproject(
            CODE_ROOT / registry["packages"][key]["path"]
        )["project"]["dependencies"]
        asked[key] = {floors.reg.requirement_name(line) for line in declared}
        waiting += [own[name] for name in asked[key] if own.get(name, key) not in asked]

    assert set(asked) == {"sdk", "common"}
    assert {name for names in asked.values() for name in names} & set(
        SERVERS_OWN
    ) == set()


@pytest.mark.invariant("INV-SDK-06")
def test_every_module_of_the_sdk_loads_without_the_servers_packages(tmp_path):
    roots = [str(CODE_ROOT / place) for place in SOURCE_DIRS if "packages" in place]
    done = subprocess.run(
        [sys.executable, "-c", IMPORT_WITHOUT, *SERVERS_OWN.values()],
        cwd=tmp_path,
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join(roots),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert done.returncode == 0, done.stderr[-2000:]
    assert int(done.stdout.split()[-1]) > 50


@pytest.mark.invariant("INV-SDK-06")
@pytest.mark.parametrize(
    "module",
    [
        "src.api.entities_api.utilities.check_admin_status",
        "src.api.training.utilities.check_admin_status",
    ],
)
def test_each_application_of_the_server_says_itself_who_is_an_administrator(
    db, make, module
):
    is_admin = importlib.import_module(module)._is_admin
    tenant, admin = make.user(), make.user(is_admin=True)

    assert is_admin(admin.id, db) is True
    assert is_admin(tenant.id, db) is False
    assert is_admin("user_of_nobody", db) is False


@pytest.mark.invariant("INV-SDK-06")
def test_the_web_tools_own_routes_are_an_administrators(db, make):
    routes = importlib.import_module("src.api.entities_api.routers.tools_router")
    tenant, admin = make.user(), make.user(is_admin=True)

    with pytest.raises(HTTPException) as refused:
        routes.verify_admin_privileges(db, principal(tenant.id))

    assert refused.value.status_code == 403
    assert routes.verify_admin_privileges(db, principal(admin.id)).id == admin.id
