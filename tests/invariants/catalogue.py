"""Read the invariant catalogue, the kill list and the suite's markers without importing code.

Shared by ``test_registry.py`` (traceability checks) and ``render_contracts.py`` (the rendered
contracts: the whole catalogue under ``specs/001-platform-baseline/contracts/`` and each bounded
context's slice under its own spec). Tests are found by parsing the test modules, so nothing here
imports production code or runs a test.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

SUITE_DIR = Path(__file__).resolve().parent
REPO_ROOT = SUITE_DIR.parents[1]
CATALOGUE = SUITE_DIR / "invariants.yaml"
#: The gaps, in a file of their own beside the catalogue: with them it passed the 500 KB that the
#: repository's pre-commit check allows a file. The two are one book.
GAPS = "gaps.yaml"
KILL_LIST = SUITE_DIR / "mutation" / "kill_list.yaml"
CONTRACTS_DIR = REPO_ROOT / "specs" / "001-platform-baseline" / "contracts"
# Modules that check the suite itself rather than prove an invariant.
META_MODULES = frozenset({"test_harness.py", "test_kill_list.py", "test_registry.py"})


@dataclass
class Proof:
    node: str  # "test_module.py::test_name"
    invariants: tuple[str, ...] = ()
    gap: str | None = None
    gap_helper: bool = (
        False  # the gap marker came from invariant_support.gap (strict xfail)
    )
    parametrized: bool = False


@dataclass
class Index:
    tests: dict[str, Proof] = field(default_factory=dict)

    def proving(self, invariant: str) -> list[Proof]:
        return [t for t in self.tests.values() if invariant in t.invariants]


def load_catalogue(path: Path = CATALOGUE) -> dict:
    book = yaml.safe_load(path.read_text(encoding="utf-8"))
    gaps = yaml.safe_load(path.with_name(GAPS).read_text(encoding="utf-8"))
    assert set(gaps) == {"gaps"} and not set(book) & set(gaps), f"{GAPS} holds gaps only"
    return {**book, **gaps}


def kill_list_files() -> list[Path]:
    """``kill_list.yaml``, then ``kill_list_*.yaml`` in name order: one list in several files,
    each under the 500 KB that the repository's pre-commit check allows."""
    return [KILL_LIST, *sorted(KILL_LIST.parent.glob("kill_list_*.yaml"))]


def load_kill_list(paths: list[Path] | None = None) -> list[dict]:
    mutants: list[dict] = []
    for path in kill_list_files() if paths is None else paths:
        mutants.extend(yaml.safe_load(path.read_text(encoding="utf-8"))["mutants"])
    return mutants


def function_of(node: str) -> str:
    """``test_module.py::test_name[case]`` without its case: a mutant may name one of them."""
    return node.split("[", 1)[0]


def _strings(call: ast.Call) -> tuple[str, ...]:
    return tuple(
        arg.value
        for arg in call.args
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
    )


def scan_tests(suite_dir: Path = SUITE_DIR) -> Index:
    """Every test function of the suite with its invariant and gap markers."""
    index = Index()
    for module in sorted(suite_dir.glob("test_*.py")):
        if module.name in META_MODULES:
            continue
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not node.name.startswith("test_"):
                continue
            info = Proof(node=f"{module.name}::{node.name}")
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call):
                    continue
                name = ast.unparse(decorator.func)
                if name == "pytest.mark.invariant":
                    info.invariants += _strings(decorator)
                elif name == "gap":
                    info.gap, info.gap_helper = _strings(decorator)[0], True
                elif name == "pytest.mark.gap":
                    info.gap = _strings(decorator)[0]
                elif name == "pytest.mark.parametrize":
                    info.parametrized = True
            index.tests[info.node] = info
    return index


def defined_symbols(path: Path) -> set[str]:
    """Names of the functions, classes and module-level assignments defined in a file."""
    tree = ast.parse(path.read_bytes())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return names


def split_location(location: str) -> tuple[str, str | None]:
    """``path::symbol`` -> (path, symbol); a bare path has no symbol."""
    path, _, symbol = location.partition("::")
    return path, symbol or None


def load_module(name: str, path: Path):
    """Import a helper script (the kill-list runner, the renderer) by path, once."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = (
            module  # dataclasses resolve their module through sys.modules
        )
        spec.loader.exec_module(module)
    return sys.modules[name]
