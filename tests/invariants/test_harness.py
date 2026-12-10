"""The harness itself: production code comes from the configured code root.

The mutation runner points ``INVARIANTS_CODE_ROOT`` at a mutated copy of the code. Its pre-flight
runs this module against that copy first, so a kill can never come from testing the checkout.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest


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
