"""Traceability: the catalogue, the tests, the kill list and the rendered contracts agree.

These checks keep the suite honest while code and documents change:

* every catalogued invariant is proved by at least one test, and every marker names a catalogued id;
* an invariant's status matches its tests (``enforced``: no gap test; ``partial``: both kinds;
  ``violated``: gap tests only), and every gap is a strict expected failure or documented;
* every invariant the code enforces has at least one required mutant, each mutant still matches
  the code, and the tests mapped to it prove the mutant's invariant;
* the contracts under ``specs/001-platform-baseline/contracts/`` are rendered from the catalogue;
"""

from __future__ import annotations

import re

import pytest

from catalogue import (
    CONTRACTS_DIR,
    REPO_ROOT,
    SUITE_DIR,
    defined_symbols,
    load_catalogue,
    load_kill_list,
    load_module,
    scan_tests,
    split_location,
)

CATALOGUE = load_catalogue()
INVARIANTS = {entry["id"]: entry for entry in CATALOGUE["invariants"]}
GAPS = {entry["id"]: entry for entry in CATALOGUE["gaps"]}
CONTEXTS = CATALOGUE["contexts"]
INDEX = scan_tests()
MUTANTS = load_kill_list()
ID = re.compile(r"^(INV-[A-Z]{3}-\d{2}|PI-\d{2})$")


def _runner():
    return load_module("run_kill_list", SUITE_DIR / "mutation" / "run_kill_list.py")


def _renderer():
    return load_module("render_contracts", SUITE_DIR / "render_contracts.py")


def test_the_catalogue_is_well_formed():
    assert len(INVARIANTS) == len(CATALOGUE["invariants"]), "duplicate invariant ids"
    assert len(GAPS) == len(CATALOGUE["gaps"]), "duplicate gap ids"
    for inv in INVARIANTS.values():
        where = inv["id"]
        assert ID.match(where), f"{where}: ids are INV-XXX-NN or PI-NN"
        assert inv["kind"] in ("aggregate", "process", "architecture"), where
        assert inv["context"] in CONTEXTS, where
        if inv["kind"] == "aggregate":
            assert inv["aggregate"] in CONTEXTS[inv["context"]]["aggregates"], where
            assert where.startswith("INV-") and not where.startswith("INV-ARC-"), where
        elif inv["kind"] == "process":
            assert where.startswith("PI-") and len(inv["spans"]) >= 2, where
            assert inv["context"] in inv["spans"] and set(inv["spans"]) <= set(
                CONTEXTS
            ), where
        else:
            assert where.startswith("INV-ARC-"), where
        assert inv["status"] in ("enforced", "partial", "violated"), where
        assert inv["rule"].strip() and inv["code"], where
        assert set(inv.get("gaps", [])) <= set(GAPS), where
    for gap in GAPS.values():
        assert gap["severity"] in ("critical", "high", "medium", "low"), gap["id"]
        assert gap["invariants"] and set(gap["invariants"]) <= set(INVARIANTS), gap[
            "id"
        ]
        for invariant in gap["invariants"]:
            assert gap["id"] in INVARIANTS[invariant].get("gaps", []), (
                gap["id"],
                invariant,
            )


@pytest.mark.parametrize(
    "location",
    sorted(
        {loc for inv in CATALOGUE["invariants"] for loc in inv["code"]}
        | {loc for gap in CATALOGUE["gaps"] for loc in gap["observed"]}
    ),
)
def test_every_cited_code_location_exists(location):
    path, symbol = split_location(location)
    target = REPO_ROOT / path
    assert target.exists(), f"{path} does not exist"
    if symbol and target.suffix == ".py":
        assert symbol in defined_symbols(target), f"{symbol} is not defined in {path}"


def test_every_invariant_is_proved_by_a_test_and_its_status_matches():
    for inv in INVARIANTS.values():
        proofs = INDEX.proving(inv["id"])
        assert proofs, f"{inv['id']} has no test"
        enforced = [p for p in proofs if p.gap is None]
        gapped = [p for p in proofs if p.gap is not None]
        expected = "violated" if not enforced else ("partial" if gapped else "enforced")
        assert (
            inv["status"] == expected
        ), f"{inv['id']}: status {inv['status']}, tests say {expected}"
        assert {p.gap for p in gapped} <= set(inv.get("gaps", [])), inv["id"]


def test_every_marker_names_a_catalogued_id():
    for proof in INDEX.tests.values():
        assert proof.invariants, f"{proof.node} proves no invariant"
        assert set(proof.invariants) <= set(INVARIANTS), proof.node
        if proof.gap is not None:
            assert proof.gap in GAPS, proof.node
            assert set(proof.invariants) <= set(
                GAPS[proof.gap]["invariants"]
            ), proof.node


def test_every_gap_is_a_strict_expected_failure_or_documented():
    for gap in GAPS.values():
        encoded = sorted(p.node for p in INDEX.tests.values() if p.gap == gap["id"])
        assert encoded == sorted(gap["encoded_by"]), gap["id"]
        if not encoded:
            assert gap.get(
                "doc_only", ""
            ).strip(), f"{gap['id']} needs a test or a doc_only reason"
    for proof in INDEX.tests.values():
        if proof.gap is not None:
            # invariant_support.gap applies xfail(strict=True, raises=AssertionError).
            assert proof.gap_helper, f"{proof.node} must use invariant_support.gap"


def test_every_enforced_invariant_has_a_required_mutant():
    by_invariant = {}
    for mutant in MUTANTS:
        by_invariant.setdefault(mutant["invariant"], []).append(mutant["id"])
    for inv in INVARIANTS.values():
        if inv["status"] == "violated":
            assert (
                inv["id"] not in by_invariant
            ), f"{inv['id']} has no enforcing code to mutate"
        elif inv.get("mutation_exempt"):
            assert inv["id"] not in by_invariant, inv["id"]
        else:
            assert inv["id"] in by_invariant, f"{inv['id']} needs a required mutant"


def test_the_kill_list_matches_the_code_and_maps_to_proving_tests():
    runner = _runner()
    runner.check(runner.load())  # fragments still match exactly; mutants compile
    for mutant in MUTANTS:
        assert mutant["invariant"] in INVARIANTS, mutant["id"]
        for node in mutant["tests"]:
            proof = INDEX.tests.get(node)
            assert (
                proof is not None
            ), f"{mutant['id']}: {node} is not a test of the suite"
            assert mutant["invariant"] in proof.invariants, (mutant["id"], node)
            assert proof.gap is None, f"{mutant['id']}: a gap test cannot kill a mutant"


def test_the_rendered_contracts_are_current():
    renderer = _renderer()
    for name, text in renderer.render().items():
        current = (CONTRACTS_DIR / name).read_text(encoding="utf-8")
        assert (
            current == text
        ), f"run `python render_contracts.py` to refresh contracts/{name}"


def test_the_gap_report_covers_every_gap():
    report = (CONTRACTS_DIR.parent / "gap-report.md").read_text(encoding="utf-8")
    for gap in GAPS:
        assert gap in report, f"{gap} is missing from gap-report.md"
