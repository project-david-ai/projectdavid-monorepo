"""Core is loaded under one package name, so a process holds one copy of each module.

A module that two spellings import (``src.api.entities_api.x`` and ``entities_api.x``) is
loaded twice, with its own singletons, caches and locks. The source scan of the invariant
suite sees the spelling of an import; this test looks at what a process really loads.
"""

import os
import subprocess  # nosec B404
import sys
import textwrap
from pathlib import Path

CORE_ROOT = Path(__file__).resolve().parents[2]

# The application, the engine and the daemons that supervisord starts as scripts.
ENTRY_MODULES = (
    "src.api.entities_api.app",
    "src.api.entities_api.orchestration.engine.orchestrator_core",
    "src.api.entities_api.daemons.purge_expired_runs",
    "src.api.entities_api.daemons.purge_orphaned_threads",
    "src.api.entities_api.daemons.purge_soft_deleted_files",
    "src.api.entities_api.daemons.purge_expired_evidence",
    "src.api.entities_api.daemons.evidence_holds",
    "src.api.entities_api.daemons.replay_deletions",
    "src.api.entities_api.daemons.anchor_execution_ledger",
    "src.api.entities_api.daemons.verify_execution_ledger",
)

PROBE = textwrap.dedent(
    """
    import importlib
    import sys

    for name in {modules!r}:
        importlib.import_module(name)
    for name in sorted(sys.modules):
        if name == "entities_api" or name.startswith("entities_api."):
            print(name)
    """
)


def test_the_application_and_the_daemons_load_no_second_copy_of_a_module(tmp_path):
    env = dict(os.environ)
    env.update(
        {
            # the PYTHONPATH of the API image (/app:/app/src/api), with /app being this directory
            "PYTHONPATH": os.pathsep.join([str(CORE_ROOT), str(CORE_ROOT / "src/api")]),
            "DATABASE_URL": f"sqlite:///{tmp_path / 'probe.sqlite'}",
            "WAIT_FOR_SPECIAL_DB": "0",
            "REDIS_URL": "redis://127.0.0.1:9/0",
            "ENTITIES_API_KEY": "unused",
            "ENTITIES_BASE_URL": "http://127.0.0.1:9/",
        }
    )
    env.pop("SPECIAL_DB_URL", None)

    probe = subprocess.run(  # nosec B603
        [sys.executable, "-c", PROBE.format(modules=ENTRY_MODULES)],
        cwd=CORE_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )

    assert probe.returncode == 0, probe.stderr[-2000:]
    second_copies = probe.stdout.split()
    assert not second_copies, (
        f"{len(second_copies)} modules were loaded under the name 'entities_api', "
        f"e.g. {second_copies[:5]}"
    )
