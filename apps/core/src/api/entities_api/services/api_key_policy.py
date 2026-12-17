"""What a kind of API key may do: decided from the stored key and the request alone.

An ordinary key acts with all the rights of its owner. A read-only key is made on purpose, with
its own prefix, and may only use the safe methods: it can read what its owner can read and can
create, change, run or revoke nothing. The kind is part of the key that the server issued (the
stored prefix is the first characters of the key and the key's hash covers all of them), so a
holder cannot turn a read-only key into an ordinary one, and no column is needed (constitution
XI: a field a client can write is never an authority).

Every place that resolves a key calls ``enforce_key_kind`` after it has authenticated the key: the
main API's dependency, the handlers that authenticate inside themselves, and the training API.
The module imports nothing from the platform, so a new way of authenticating a key reads the same
rule (INV-AUT-10).
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status

# The prefix of a key that may only read. The ordinary prefix is "ea_" (the service's default),
# the bootstrap administrator's is "ad_".
READ_ONLY_KEY_PREFIX = "ro_"

# Methods that do not change anything (RFC 9110, section 9.2.1).
SAFE_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})


def is_read_only_key(prefix: Any) -> bool:
    """True when the stored prefix of a key says that the key may only read."""
    return isinstance(prefix, str) and prefix.startswith(READ_ONLY_KEY_PREFIX)


def enforce_key_kind(prefix: Any, method: Any) -> None:
    """Refuse a request that this kind of key may not make.

    ``prefix`` is the prefix stored with the authenticated key, never the string a caller sent.
    """
    if is_read_only_key(prefix) and str(method or "").upper() not in SAFE_METHODS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This API key is read-only.",
        )
