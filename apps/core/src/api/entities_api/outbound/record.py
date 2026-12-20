"""A plane's record line, and what it may show of a host or a method that its client named
(spec 017, contracts/shared-core.md)."""

from __future__ import annotations

from .hosts import exact_name

#: The longest host and method that a log line or a fact line shows.
MAX_SHOWN = 253


def shown_host(value: str) -> str:
    """What a log line and a fact line may show of a host that the guest named."""
    if exact_name(value):
        return value
    if (
        value
        and len(value) <= MAX_SHOWN
        and all(c.isalnum() or c in ".:[]-" for c in value)
    ):
        return value  # an IP literal or a name with a port: shown as it was asked for
    return "(not a host name)"


def shown_method(value: str) -> str:
    return value if value.isalpha() and len(value) <= 16 else "OTHER"
