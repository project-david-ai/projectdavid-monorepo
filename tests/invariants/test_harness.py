"""The harness itself: production code comes from the configured code root.

The mutation runner points ``INVARIANTS_CODE_ROOT`` at a mutated copy of the code. Its pre-flight
runs this module against that copy first, so a kill can never come from testing the checkout.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from invariant_support import answer


@pytest.mark.parametrize(
    "module",
    [
        "src.api.entities_api",
        "entities_api",
        "projectdavid_orm",
        "projectdavid_common",
        "projectdavid_services",
        "projectdavid",
        "projectdavid_platform",
    ],
)
def test_production_code_is_imported_from_the_code_root(module, code_root):
    origin = Path(importlib.import_module(module).__file__).resolve()
    assert origin.is_relative_to(
        code_root
    ), f"{module} came from {origin}, not {code_root}"


def test_answer_blanks_the_longest_asked_id_first_and_ignores_empty_ones():
    """``answer()`` is what makes a foreign id and a missing id comparable (INV-IAM-08).

    A text may repeat the ids the caller asked about. They are blanked, so that two refusals
    compare equal exactly when nothing but those ids differs; a fragment of an id that contains
    another id, or a text rewritten around an empty id, would make the comparison lie.
    """
    from fastapi import HTTPException

    def refuse(detail):
        raise HTTPException(status_code=404, detail=detail)

    async def refuse_later(detail):
        raise HTTPException(status_code=404, detail=detail)

    blank = (404, "Run <asked> not found")
    text = "Run run_1234 not found"
    # an id that contains another id leaves no fragment of itself, whatever the order
    assert answer(refuse, text, asked=("run_1", "run_1234")) == blank
    assert answer(refuse, text, asked=("run_1234", "run_1")) == blank
    # every occurrence of every asked id goes
    assert answer(refuse, "run_9, run_9 and thr_9", asked=("run_9", "thr_9")) == (
        404,
        "<asked>, <asked> and <asked>",
    )
    # an empty id cannot rewrite the text
    assert answer(refuse, "Run not found", asked=("",)) == (404, "Run not found")
    # a coroutine is run to completion and refuses in the same words
    assert answer(refuse_later, text, asked=("run_1234",)) == blank
    # a call that returns is not a refusal, and an error that is not a refusal is not swallowed
    assert answer(lambda: 7) == (None, 7)
    with pytest.raises(KeyError):
        answer(lambda: {}["missing"])
