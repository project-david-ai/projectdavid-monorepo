"""The faults of one model call that the next call may not meet (spec 016, INV-COD-36).

A coding Run makes one model call after another, so an answer that breaks off once must not
throw away the work of all the calls before it. The clients raise these classes for a fault that
passes: the provider or the billing service was away or busy, the connection broke, or the
answer that came is not a whole turn. The engine then asks the Run's model again
(``OrchestratorCore._wait_before_asking_again``).

Everything else keeps ending the Run at once, because a second call would meet it again or must
not be made: a refusal (no credit, a request that the provider confirmed invalid, a context that
no longer fits), a setting that is wrong, a cancel, and a fault of our own.

Each class keeps the type and the text that its place always raised, so a caller that knows only
``RuntimeError`` or ``ValueError`` is unchanged.
"""

from __future__ import annotations

import httpx


class PassingFault(Exception):
    """The mark of a failure that says nothing about the request itself."""


class ProviderFault(PassingFault, RuntimeError):
    """The provider, the billing service or the way to one of them failed the call."""


class BrokenAnswer(PassingFault, ValueError):
    """The provider answered, and what came is not a whole turn that can be used."""


def is_passing_status(status_code: int) -> bool:
    """An HTTP answer that is about the server or its load, not about the request."""
    return status_code in (408, 409, 425, 429) or status_code >= 500


def is_passing(exc: BaseException) -> bool:
    """Whether another call, a moment later, may succeed where this one failed."""
    if isinstance(exc, httpx.HTTPStatusError):
        return is_passing_status(exc.response.status_code)
    return isinstance(exc, (PassingFault, httpx.TransportError))
