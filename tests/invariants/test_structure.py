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
