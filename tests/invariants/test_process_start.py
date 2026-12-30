"""What a program of Core does before it serves anything, seen in a process of its own.

A release asks the new image which migration it expects before the image is given any setting
(INV-ARC-11), and the API's log is set up by the API and by no module that it imports
(INV-ARC-12). Neither shows inside the suite, where Core is imported already.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

import pytest
from conftest import CODE_ROOT, SOURCE_DIRS

#: Imports the API and says who set up the log, how it stands, and which of our loggers set up
#: something for themselves.
LOG_PROBE = """
import json, logging, sys
by, configure = [], logging.basicConfig
def recorded(*arguments, **named):
    by.append(sys._getframe(1).f_globals["__name__"])
    return configure(*arguments, **named)
logging.basicConfig = recorded
import src.api.entities_api.app
root = logging.getLogger()
form = root.handlers[0].formatter._fmt
own = [
    name
    for name, one in root.manager.loggerDict.items()
    if name.startswith(("src.", "entities_api", "projectdavid"))
    and (getattr(one, "handlers", 0) or getattr(one, "level", 0))
]
print("log:" + json.dumps([by, logging.getLevelName(root.level), form, own]))
"""


def _run(*arguments, cwd, environ):
    """Python on the code under test with these settings and no others."""
    roots = os.pathsep.join(str(CODE_ROOT / directory) for directory in SOURCE_DIRS)
    done = subprocess.run(
        [sys.executable, *arguments],
        cwd=cwd,
        env={**environ, "PYTHONPATH": roots, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout


@pytest.mark.invariant("INV-ARC-11")
def test_an_image_names_its_one_migration_head_without_any_setting():
    """As a release asks it: ``alembic heads`` with no environment. A migration can take its
    table from the service that uses it, and that service must not open a database for it.
    """
    told = _run("-m", "alembic", "heads", cwd=CODE_ROOT / "apps/core", environ={})
    heads = re.findall(r"^([0-9a-f]+) \(head\)$", told, re.M)
    assert len(heads) == 1, told


@pytest.mark.invariant("INV-ARC-12")
def test_the_api_alone_sets_up_its_log_as_the_operator_asks(tmp_path):
    environ = {**os.environ, "LOG_LEVEL": "WARNING"}
    told = _run("-c", LOG_PROBE, cwd=tmp_path, environ=environ)
    (line,) = [line for line in told.splitlines() if line.startswith("log:")]
    by, level, form, own = json.loads(line.removeprefix("log:"))
    assert by == ["src.api.entities_api.app"]
    assert level == "WARNING"
    assert "%(asctime)s" in form and "%(name)s" in form
    assert own == [], "these write their lines whatever LOG_LEVEL says"


@pytest.mark.invariant("INV-ARC-12", "INV-RUN-11")
@pytest.mark.parametrize(
    "named, level",
    [
        ("INFO", "INFO"),
        (" error ", "ERROR"),
        ("CRITICAL", "CRITICAL"),
        # what a line below INFO holds is not the log's
        ("DEBUG", "INFO"),
        ("NOTSET", "INFO"),
        # a setting that names no level does not keep the API from starting
        (None, "INFO"),
        ("", "INFO"),
        ("very verbose", "INFO"),
        ("10", "INFO"),
    ],
)
def test_a_level_that_is_none_or_too_low_is_info(monkeypatch, named, level):
    import logging

    from src.api.entities_api.app import log_level

    monkeypatch.delenv("LOG_LEVEL", raising=False)
    if named is not None:
        monkeypatch.setenv("LOG_LEVEL", named)
    assert logging.getLevelName(log_level()) == level
