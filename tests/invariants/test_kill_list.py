"""The required mutation kill list, run as part of the suite.

Each parametrised case is one mutant of ``mutation/kill_list*.yaml``. The first case selected
runs every selected mutant once, in parallel, through ``mutation/run_kill_list.py``; each case
then asserts that its mutant was killed. Deselect with ``-m "not mutation"`` for a fast run.
Without a MySQL server in ``INVARIANTS_MYSQL_URL`` the mutants that need one are skipped.
"""

from __future__ import annotations

import os

import pytest

from catalogue import SUITE_DIR, load_kill_list, load_module

MUTANTS = load_kill_list()

pytestmark = [
    pytest.mark.mutation,
    pytest.mark.skipif(
        "INVARIANTS_CODE_ROOT" in os.environ,
        reason="already running against a mutant copy; mutants never nest",
    ),
]


def _runner():
    return load_module("run_kill_list", SUITE_DIR / "mutation" / "run_kill_list.py")


def _can_run(mutant) -> bool:
    runner = _runner()
    return bool(os.environ.get(runner.MYSQL_URL)) or not runner.needs_mysql(mutant)


@pytest.fixture(scope="session")
def kill_results(request):
    selected = [
        item.callspec.params["mutant"]
        for item in request.session.items
        if item.get_closest_marker("mutation") and hasattr(item, "callspec")
    ]
    return _runner().run(
        [m["id"] for m in MUTANTS if m["id"] in selected and _can_run(m)]
    )


@pytest.mark.parametrize(
    "mutant",
    [
        pytest.param(
            mutant["id"],
            marks=pytest.mark.skipif(
                not _can_run(mutant), reason="needs a MySQL server"
            ),
        )
        for mutant in MUTANTS
    ],
)
def test_the_required_mutant_is_killed(mutant, kill_results):
    result = kill_results[mutant]
    assert result.outcome == "killed", result.describe()
