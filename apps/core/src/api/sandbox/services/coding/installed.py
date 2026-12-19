"""The coding service that the sandbox app built at start-up (spec 016).

``None`` until start-up has built it, and in any process that never does: every coding call is
then refused in fixed words, and an account drain is the one it always was. It lives apart from
the routes so that another route module reaches it without importing them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sandbox.services.coding.service import CodingService

#: The installed service, or ``None``.
state: dict[str, CodingService | None] = {"service": None}


def service() -> CodingService | None:
    return state["service"]
