"""Explicit Agent Mode activation (spec 014, INV-HRN-01).

Agent Mode is a property of a Run, never of a request. It is chosen where an Assistant is
configured (``Assistant.agent_mode``, off by default), copied onto the Run when the Run is
created (``Run.agent_mode``) and read from the Run from then on, so switching the Assistant on
later cannot start the harness under a Run that has begun.

``Run.agent_mode`` is a short string whose documented values are ``standard`` and
``autonomous``, but the column was filled with the Assistant's boolean, so rows hold ``1`` and
``0`` as well. This reader accepts every spelling that has ever been stored and treats
anything else, including a missing value, as ordinary chat.
"""

from __future__ import annotations

from typing import Any

# Every stored spelling of "on". Anything else, and a missing value, is ordinary chat.
_ON = frozenset({"1", "true", "autonomous"})


def is_agent_mode(value: Any) -> bool:
    """True only when ``value`` is an affirmative Agent Mode snapshot."""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(getattr(value, "value", value)).strip().lower() in _ON


def run_is_agent_mode(run: Any) -> bool:
    """True when the Run was created in Agent Mode."""
    return run is not None and is_agent_mode(getattr(run, "agent_mode", None))
