"""Architecture invariants checked statically against the source tree (no imports)."""

from __future__ import annotations

import ast
import configparser
import re

import pytest
from error_text_scan import error_text_sites

CANONICAL = "src.api.entities_api"
ALIAS = "entities_api"
# The installed wheel names the package `entities_api` (pyproject.toml: package-dir src/api) and
# has no `src` package. Its console script and `python -m entities_api` start in these two
# modules, each in a process of its own, so they are the only modules that spell the wheel's name
# and they cannot spell the other one.
WHEEL_ENTRY_POINTS = ("__main__.py", "cli/bootstrap_admin.py")
# The API image copies `src` to /app, so that is the directory `src.api.entities_api` lives in.
IMAGE_ROOT = "/app"
SUPERVISORD = "apps/core/docker/api/supervisord.conf"
API_DOCKERFILE = "apps/core/docker/api/Dockerfile"


def _core_modules(code_root):
    package = code_root / "apps/core/src/api/entities_api"
    return sorted(p for p in package.rglob("*.py") if "__pycache__" not in p.parts)


def _imported_names(path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module
        elif isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name


@pytest.mark.invariant("INV-ARC-01")
def test_core_has_a_canonical_import_root(code_root):
    modules = _core_modules(code_root)
    assert len(modules) > 100
    canonical = sum(
        1
        for path in modules
        for name in _imported_names(path)
        if name.startswith(CANONICAL)
    )
    assert canonical > 100  # the canonical spelling is the established one


def _spells(path, root):
    return any(
        name == root or name.startswith(root + ".") for name in _imported_names(path)
    )


@pytest.mark.invariant("INV-ARC-01")
def test_core_modules_are_imported_under_one_name_only(code_root):
    package = code_root / "apps/core/src/api/entities_api"
    aliased = sorted(
        path.relative_to(package).as_posix()
        for path in _core_modules(code_root)
        if _spells(path, ALIAS)
    )
    assert aliased == sorted(WHEEL_ENTRY_POINTS), (
        f"'{ALIAS}.*' is imported by {aliased}; only the wheel's entry points "
        f"{WHEEL_ENTRY_POINTS} may spell it, and they must"
    )
    mixed = [e for e in WHEEL_ENTRY_POINTS if _spells(package / e, CANONICAL)]
    assert (
        not mixed
    ), f"{mixed} import '{CANONICAL}', which an installed wheel does not have"


def _import_path(text):
    """The directories of a PYTHONPATH="..." setting, or None when the text has none."""
    found = re.search(r'PYTHONPATH="([^"]*)"', text)
    return found.group(1).split(":") if found else None


@pytest.mark.invariant("INV-ARC-01")
def test_every_process_core_starts_can_import_the_canonical_root(code_root):
    config = configparser.RawConfigParser()
    config.read_string((code_root / SUPERVISORD).read_text(encoding="utf-8"))
    image = re.search(
        r"^ENV PYTHONPATH=(\S+)$",
        (code_root / API_DOCKERFILE).read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert image, "the API image sets no PYTHONPATH"
    image_path = image.group(1).split(":")
    assert (
        IMAGE_ROOT in image_path
    ), f"the image's PYTHONPATH {image_path} lacks {IMAGE_ROOT}"

    programs = [name for name in config.sections() if name.startswith("program:")]
    scripts = 0
    for name in programs:
        command = config[name]["command"]
        if command.startswith("uvicorn"):
            assert f"--app-dir {IMAGE_ROOT} {CANONICAL}.app:app" in command, command
        elif "/app/src/api/entities_api/" in command:
            scripts += 1
            path = _import_path(config[name].get("environment", "")) or image_path
            assert IMAGE_ROOT in path, (
                f"{name} runs `{command}` with PYTHONPATH {path}: "
                f"'{CANONICAL}' cannot be imported"
            )
    assert len(programs) >= 6 and scripts >= 5, "the supervisord programs were not read"


TRAINING = "apps/core/src/api/training"
TRAINING_IMAGE = "apps/core/docker/training/Dockerfile"


@pytest.mark.invariant("INV-ARC-03")
def test_no_catch_all_handler_sends_the_text_of_the_exception_it_caught(code_root):
    """A handler that does not know what failed (``except Exception``, or one for a class that
    wraps foreign failures such as ``RuntimeError`` and ``OSError``) may log the exception and
    nothing more: ``error_text_scan.py`` lists the statements that send its text to a caller.
    """
    sites = error_text_sites(code_root)
    assert not sites, (
        f"{len(sites)} statements send the text of a caught exception to a caller, a stream or a "
        f"stored field, e.g. {sites[:3]}"
    )


@pytest.mark.invariant("INV-ARC-03")
def test_the_training_application_imports_nothing_from_the_api_package(code_root):
    """The fixed messages the training application says are its own copy, because its image has
    no API package: a module that imported one from there would stop at startup in the image.
    """
    dockerfile = (code_root / TRAINING_IMAGE).read_text(encoding="utf-8")
    shipped = re.findall(r"^COPY\s+(src/\S+)\s", dockerfile, flags=re.MULTILINE)
    assert shipped == ["src/api/training"], shipped

    modules = sorted((code_root / TRAINING).rglob("*.py"))
    assert len(modules) >= 10, "the training modules were not found"
    for path in modules:
        for name in _imported_names(path):
            assert not re.match(
                r"(src\.api\.)?entities_api(\.|$)", name
            ), f"{path.relative_to(code_root)} imports {name}, which the training image does not ship"
