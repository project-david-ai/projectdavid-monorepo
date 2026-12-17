import os
import time
from typing import List, Optional

import jwt

ALGORITHM = "HS256"


class TicketSigningUnavailable(RuntimeError):
    """The signing secret is not configured, so no ticket is minted (constitution V)."""


def _signing_secret() -> str:
    """The secret the sandbox verifies tickets with. There is no default: a signer whose
    key is missing refuses, as every other signer of the sandbox does (INV-AUT-07)."""
    secret = os.getenv("SANDBOX_AUTH_SECRET")
    if not secret:
        raise TicketSigningUnavailable("SANDBOX_AUTH_SECRET is not configured")
    return secret


def mint_computer_ticket(
    user_id: str, room_id: str, scopes: Optional[List[str]] = None
) -> str:
    """
    SERVER SIDE ONLY.
    Creates a temporary, short-lived JWT for WebSocket connection.

    Args:
        user_id: The ID of the user (observer).
        room_id: The ID of the thread/room to join.
        scopes: List of permissions. Defaults to ["observation"] for safety.
    """

    # 2. Default Scope Logic (Safety First)
    # If no scopes are provided, assume read-only observation.
    if scopes is None:
        scopes = ["observation"]

    # 3. Define Claims (Aligned with Agent Tokens)
    payload = {
        "sub": user_id,  # Subject (User)
        "room": room_id,  # Context (Room) - Critical for your security check
        "scopes": scopes,  # Capabilities - Aligned with agent structure
        "type": "ws_ticket",  # Purpose - distinct from login tokens
        "exp": time.time() + 30,  # Expiration - 30s window to connect
        "iat": time.time(),  # Issued At
    }

    # 4. Sign the Token
    token = jwt.encode(payload, _signing_secret(), algorithm=ALGORITHM)

    return token
