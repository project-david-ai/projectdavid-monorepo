"""Traceability: the catalogue, the tests, the kill list and the rendered contracts agree.

These checks keep the suite honest while code and documents change:

* every catalogued invariant is proved by at least one test, and every marker names a catalogued id;
* an invariant's status matches its tests (``enforced``: no gap test; ``partial``: both kinds;
  ``violated``: gap tests only), and every open gap is a strict expected failure or documented;
* a closed gap keeps its record: its regression tests prove its invariants and a required
  mutant reopens it;
* every invariant the code enforces has at least one required mutant, each mutant still matches
  the code, and the tests mapped to it prove the mutant's invariant;
* the contracts are rendered from the catalogue: the whole catalogue and the kill list under
  ``specs/001-platform-baseline/contracts/``, each context's slice under its own spec;
* every bounded context has its own Spec Kit spec (the platform's cross-cutting rules live in the
  baseline), and each spec names its invariants, its gaps and its aggregates;
* the constitution names every invariant, and the baseline's table and context map have each
  context's invariants and aggregates.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

import pytest

from catalogue import (
    CONTRACTS_DIR,
    REPO_ROOT,
    SUITE_DIR,
    defined_symbols,
    function_of,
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
SPEC_DIR = re.compile(r"^specs/(\d{3})-[a-z0-9]+(?:-[a-z0-9]+)*$")
SPEC_DOCUMENTS = ("spec.md", "plan.md", "data-model.md", "tasks.md")
BASELINE = PurePosixPath(CATALOGUE["spec"]).parent.as_posix()
RANGE = re.compile(r"\b(INV-[A-Z]{3}-|PI-)(\d{2})\b(?:\s+to\s+(?:\1)?(\d{2})\b)?")


def _is_open(gap: dict) -> bool:
    return gap.get("status", "open") == "open"


def _named(text: str) -> set[str]:
    """The invariants that a text names, those inside "INV-IAM-01 to INV-IAM-05" included."""
    return {
        f"{prefix}{number:02d}"
        for prefix, first, last in RANGE.findall(text)
        for number in range(int(first), int(last or first) + 1)
    }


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
        assert gap.get("status", "open") in ("open", "closed"), gap["id"]
        assert gap["invariants"] and set(gap["invariants"]) <= set(INVARIANTS), gap[
            "id"
        ]
        for invariant in gap["invariants"]:
            # An open gap weakens its invariants; a closed one no longer does.
            listed = gap["id"] in INVARIANTS[invariant].get("gaps", [])
            assert listed == _is_open(gap), (gap["id"], invariant)
        if _is_open(gap):
            assert "resolution" not in gap and "regression_tests" not in gap, gap["id"]
        else:
            assert gap.get("resolution", "").strip(), f"{gap['id']}: how was it closed?"
            assert gap.get("regression_tests"), f"{gap['id']}: name its regression tests"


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
        if not _is_open(gap):
            assert not encoded, f"{gap['id']} is closed: remove its gap markers"
            continue
        if not encoded:
            assert gap.get(
                "doc_only", ""
            ).strip(), f"{gap['id']} needs a test or a doc_only reason"
    for proof in INDEX.tests.values():
        if proof.gap is not None:
            # invariant_support.gap applies xfail(strict=True, raises=AssertionError).
            assert proof.gap_helper, f"{proof.node} must use invariant_support.gap"


def test_every_closed_gap_is_guarded_by_its_tests_and_a_required_mutant():
    """A closed gap stays closed: its former expected failures now prove its invariants,
    and at least one required mutant reopens it and is killed by them."""
    for gap in GAPS.values():
        if _is_open(gap):
            continue
        for node in gap["regression_tests"]:
            proof = INDEX.tests.get(node)
            assert proof is not None, f"{gap['id']}: {node} is not a test of the suite"
            assert proof.gap is None, f"{gap['id']}: {node} still carries a gap marker"
            assert set(proof.invariants) & set(gap["invariants"]), (gap["id"], node)
        reopening = [
            mutant["id"]
            for mutant in MUTANTS
            if mutant["invariant"] in gap["invariants"]
            and set(map(function_of, mutant["tests"])) & set(gap["regression_tests"])
        ]
        assert reopening, f"{gap['id']}: no required mutant reopens it"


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
            proof = INDEX.tests.get(function_of(node))
            assert (
                proof is not None
            ), f"{mutant['id']}: {node} is not a test of the suite"
            assert mutant["invariant"] in proof.invariants, (mutant["id"], node)
            assert proof.gap is None, f"{mutant['id']}: a gap test cannot kill a mutant"


def test_the_rendered_contracts_are_current():
    renderer = _renderer()
    rendered = renderer.render()
    assert {
        CONTRACTS_DIR.relative_to(REPO_ROOT).as_posix() + "/invariants.md",
        CONTRACTS_DIR.relative_to(REPO_ROOT).as_posix() + "/mutation-kill-list.md",
    } <= set(rendered)
    # the whole list leaves some mutants to their context's own contract: none is left out of both
    listed = re.findall(r"^\| (M-[\w-]+) \|", "\n".join(rendered.values()), re.M)
    assert set(listed) == {mutant["id"] for mutant in MUTANTS}
    for name, text in rendered.items():
        target = REPO_ROOT / name
        assert target.exists(), f"run `python render_contracts.py` to write {name}"
        assert (
            target.read_text(encoding="utf-8") == text
        ), f"run `python render_contracts.py` to refresh {name}"


def test_the_contract_of_a_rule_names_all_of_its_mutants():
    """Three or more in a row by the first and the last of them."""
    named = {}
    for text in _renderer().render().values():
        for section in re.split(r"^### ", text, flags=re.M)[1:]:
            line = re.search(r"^- Mutants: (M-.+)$", section, re.M)
            for run in line.group(1).split(", ") if line else ():
                first, _, last = run.partition(" to ")
                family, _, low = first.rpartition("-")
                high = (last or first).rpartition("-")[2]
                named.setdefault(section.split(":")[0], set()).update(
                    f"{family}-{number:02d}" for number in range(int(low), int(high) + 1)
                )
    assert {(rule, name) for rule, names in named.items() for name in names} == {
        (mutant["invariant"], mutant["id"]) for mutant in MUTANTS
    }


def test_each_bounded_context_has_its_own_spec():
    specs = {key: context["spec"] for key, context in CONTEXTS.items()}
    assert specs["platform"] == BASELINE, "the cross-cutting rules live in the baseline"
    own = [spec for key, spec in specs.items() if key != "platform"]
    assert len(own) == len(set(own)), "two contexts share a spec"
    assert BASELINE not in own, "only the platform's rules live in the baseline"
    numbers = []
    for spec in set(specs.values()):
        match = SPEC_DIR.match(spec)
        assert match, f"{spec}: Spec Kit features are specs/NNN-short-name"
        numbers.append(match.group(1))
    assert len(numbers) == len(set(numbers)), "two specs share a feature number"


@pytest.mark.parametrize("context", sorted(CONTEXTS))
def test_each_context_spec_names_its_invariants_gaps_and_aggregates(context):
    spec_dir = REPO_ROOT / CONTEXTS[context]["spec"]
    for name in SPEC_DOCUMENTS:
        assert (spec_dir / name).is_file(), f"{spec_dir.name}/{name} is missing"
    spec = (spec_dir / "spec.md").read_text(encoding="utf-8")
    tasks = (spec_dir / "tasks.md").read_text(encoding="utf-8")
    model = (spec_dir / "data-model.md").read_text(encoding="utf-8")
    owned = {inv["id"] for inv in INVARIANTS.values() if inv["context"] == context}
    for invariant in sorted(owned):
        assert re.search(
            rf"\b{invariant}\b", spec
        ), f"{spec_dir.name}/spec.md does not name {invariant}"
    for gap in GAPS.values():
        if owned & set(gap["invariants"]):
            assert re.search(
                rf"\b{gap['id']}\b", tasks
            ), f"{spec_dir.name}/tasks.md has no task for {gap['id']}"
    for aggregate in CONTEXTS[context]["aggregates"]:
        assert re.search(
            rf"\b{aggregate}\b", model
        ), f"{spec_dir.name}/data-model.md does not model {aggregate}"


def test_the_constitution_names_every_invariant():
    text = (REPO_ROOT / CATALOGUE["constitution"]).read_text(encoding="utf-8")
    named = _named(re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL))  # not the amendments' record
    assert not set(INVARIANTS) - named, "the constitution does not name these"
    assert not named - set(INVARIANTS), "the constitution names these, and the catalogue does not"


def test_the_baseline_names_each_contexts_invariants_and_aggregates():
    rows = {}
    for line in (REPO_ROOT / CATALOGUE["spec"]).read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        spec = re.match(r"\[(\d{3}-[a-z0-9-]+)\]\(|this spec$", cells[0])
        if spec and len(cells) == 4:
            rows[f"specs/{spec[1]}" if spec[1] else BASELINE] = _named(cells[2])
    model = (CONTRACTS_DIR.parent / "data-model.md").read_text(encoding="utf-8")
    context_map = model[model.index("## Context map") : model.index("## Aggregates")]
    for key, context in CONTEXTS.items():
        owned = {inv["id"] for inv in INVARIANTS.values() if inv["context"] == key}
        assert rows.get(context["spec"]) == owned, f"the row of {context['spec']}"
        for aggregate in context["aggregates"]:
            assert re.search(rf"\b{aggregate}\b", context_map), f"the context map lacks {aggregate}"


def test_the_gap_report_covers_every_gap():
    report = (CONTRACTS_DIR.parent / "gap-report.md").read_text(encoding="utf-8")
    for gap in GAPS:
        assert gap in report, f"{gap} is missing from gap-report.md"
