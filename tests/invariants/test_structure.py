"""Architecture invariants checked statically against the source tree (no imports)."""

from __future__ import annotations

import ast

import pytest

from invariant_support import gap

CANONICAL = "src.api.entities_api"
ALIAS = "entities_api"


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


@pytest.mark.invariant("INV-ARC-01")
@gap("GAP-15", "Core modules import each other under two package names")
def test_core_modules_are_imported_under_one_name_only(code_root):
    aliased = sorted(
        str(path.relative_to(code_root))
        for path in _core_modules(code_root)
        if any(
            name == ALIAS or name.startswith(ALIAS + ".")
            for name in _imported_names(path)
        )
    )
    assert not aliased, f"{len(aliased)} modules import '{ALIAS}.*', e.g. {aliased[:3]}"


SOURCE_ROOTS = ("apps/core/src", "packages/services/src")
BROAD_EXCEPTIONS = {"Exception", "BaseException"}


def _catches_everything(handler):
    if handler.type is None:
        return True
    caught = (
        handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    )
    return any(getattr(node, "id", None) in BROAD_EXCEPTIONS for node in caught)


def _mentions(node, name):
    if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "type":
        return False  # type(exc).__name__ is a class name, not the exception's text
    if isinstance(node, ast.Name):
        return node.id == name
    return any(_mentions(child, name) for child in ast.iter_child_nodes(node))


def _error_text_sites(code_root):
    """Every HTTPException raised in a catch-all handler whose detail uses the caught exception."""
    sites = set()
    for root in SOURCE_ROOTS:
        for path in sorted((code_root / root).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
            for handler in ast.walk(tree):
                if not (
                    isinstance(handler, ast.ExceptHandler)
                    and handler.name
                    and _catches_everything(handler)
                ):
                    continue
                for call in ast.walk(handler):
                    if (
                        isinstance(call, ast.Call)
                        and getattr(call.func, "id", getattr(call.func, "attr", None))
                        == "HTTPException"
                    ):
                        details = [
                            kw.value for kw in call.keywords if kw.arg == "detail"
                        ]
                        details += call.args[1:2]
                        if any(_mentions(detail, handler.name) for detail in details):
                            sites.add(f"{path.relative_to(code_root)}:{call.lineno}")
    return sorted(sites)


@pytest.mark.invariant("INV-ARC-03")
@gap(
    "GAP-18",
    "Core HTTP errors still carry the text of the exception that was caught",
)
def test_no_error_response_carries_the_text_of_a_caught_exception(code_root):
    sites = _error_text_sites(code_root)
    assert (
        not sites
    ), f"{len(sites)} HTTP errors embed a caught exception, e.g. {sites[:3]}"
