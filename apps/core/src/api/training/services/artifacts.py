# src/api/training/services/artifacts.py
"""The adapter directories that training writes, ``SHARED_PATH/models/<id>``.

Removing one is used by the worker, by the sweeper and by account erasure in the main API, so this
module imports nothing of either application.
"""

import os
import shutil
from typing import Optional

ADAPTERS = "models"


def adapter_directory(shared_root: str, relative: Optional[str]) -> Optional[str]:
    """The directory that a stored path names, only if it is one directly below the adapters'
    directory; None for anything else, so that a removal can never reach further."""
    if not shared_root or not relative:
        return None
    adapters = os.path.realpath(os.path.join(shared_root, ADAPTERS))
    target = os.path.realpath(os.path.join(shared_root, relative))
    return target if os.path.dirname(target) == adapters else None


def remove_adapter(shared_root: str, relative: Optional[str]) -> None:
    """Remove the adapter directory that a stored path names; raises when it cannot."""
    target = adapter_directory(shared_root, relative)
    if target and os.path.exists(target):
        shutil.rmtree(target)
