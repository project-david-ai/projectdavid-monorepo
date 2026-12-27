"""The credential between the API and the sandbox service (spec 013 T027, INV-SBX-17).

``SANDBOX_SERVICE_KEY`` is a secret that the API and the sandbox share. The API accepts it for its
internal sandbox routes and nothing else, so it is all that the sandbox's container needs to hold.
Without it both sides use the administrator's key, as before.
"""

import hmac
import logging
import os

log = logging.getLogger(__name__)

#: The internal routes answer on the API's public port: a shorter key could be guessed there.
MINIMUM_LENGTH = 32


def service_key() -> str:
    """``SANDBOX_SERVICE_KEY``, or an empty string when none that is long enough is set."""
    key = os.getenv("SANDBOX_SERVICE_KEY", "")
    if key and len(key) < MINIMUM_LENGTH:
        log.warning(
            "SANDBOX_SERVICE_KEY is shorter than %s characters and is not used.",
            MINIMUM_LENGTH,
        )
        return ""
    return key


def key_for_sandbox() -> str:
    """What the API presents to the sandbox."""
    return service_key() or os.getenv("ADMIN_API_KEY", "")


def _same(own: str, presented: str) -> bool:
    return bool(own and presented) and hmac.compare_digest(
        own.encode(), presented.encode()
    )


def is_service_key(presented) -> bool:
    """Whether ``presented`` is the sandbox's own key."""
    return _same(service_key(), presented or "")


def is_sent_to_the_sandbox(presented: str) -> bool:
    """Whether ``presented`` is a key that this API may present to the sandbox."""
    return is_service_key(presented) or _same(os.getenv("ADMIN_API_KEY", ""), presented)
