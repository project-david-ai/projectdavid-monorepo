"""The way a browser watches a computer shell (spec 013 T030, INV-SBX-18).

The sandbox service publishes no port: only the API shares its network. A viewer connects to the
API (``SHELL_SERVER_EXTERNAL_URL``), which passes on what the sandbox sends about the room of the
viewer's ticket. The relay asks the sandbox for the viewer's role only and passes on nothing that
the viewer sends; the sandbox admits the ticket as it admits every other.
"""

import asyncio
import os
from collections import Counter
from typing import Optional
from urllib.parse import urlencode

import jwt
import websockets
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect, status
from projectdavid_common import UtilsInterface

router = APIRouter()
logging_utility = UtilsInterface.LoggingUtility()

#: How long one message to a viewer is waited for.
SEND_SECONDS = 10
DEFAULT_VIEWERS_PER_OWNER = 8
#: The viewers that this process relays, by the owner of their ticket.
_watching: Counter = Counter()


def viewers_per_owner() -> int:
    """``SHELL_VIEWERS_PER_OWNER``: a positive whole number, else the default."""
    value = os.getenv("SHELL_VIEWERS_PER_OWNER", "").strip()
    if value.isdecimal() and int(value) > 0:
        return int(value)
    return DEFAULT_VIEWERS_PER_OWNER


def _viewer_of(token: str, room: str) -> Optional[str]:
    """The owner of a viewer's ticket for ``room``, or None. Whether that owner may watch the
    room is the sandbox's admission; this keeps every other caller away from the sandbox.
    """
    secret = os.getenv("SANDBOX_AUTH_SECRET")
    if not secret:
        return None
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.InvalidTokenError:
        return None
    scopes = claims.get("scopes")
    if (
        claims.get("type") != "ws_ticket"
        or claims.get("room") != room
        or not isinstance(scopes, list)
        or "observation" not in scopes
    ):
        return None
    return str(claims["sub"])


async def _pass_on(sandbox, websocket: WebSocket) -> None:
    async for message in sandbox:
        send = (
            websocket.send_text(message)
            if isinstance(message, str)
            else websocket.send_bytes(message)
        )
        await asyncio.wait_for(send, SEND_SECONDS)


async def _until_gone(websocket: WebSocket) -> None:
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass  # what a viewer sends goes nowhere


async def _relay(websocket: WebSocket, room: str, token: str) -> None:
    base = os.getenv("SHELL_SERVER_URL", "ws://localhost:8000/ws/computer").rstrip("?")
    url = base + "?" + urlencode({"room": room, "role": "viewer", "token": token})
    # The sandbox is a neighbour on the API's own network: no proxy of the environment.
    async with websockets.connect(
        url, proxy=None, open_timeout=10, max_size=4 * 1024 * 1024
    ) as sandbox:
        tasks = [
            asyncio.ensure_future(_pass_on(sandbox, websocket)),
            asyncio.ensure_future(_until_gone(websocket)),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


@router.websocket("/ws/computer")
async def watch_computer(
    websocket: WebSocket, room: str = Query(...), token: str = Query(...)
):
    owner = _viewer_of(token, room)
    if owner is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await websocket.accept()
    if _watching[owner] >= viewers_per_owner():
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return
    _watching[owner] += 1
    try:
        await _relay(websocket, room, token)
    except (OSError, asyncio.TimeoutError, websockets.exceptions.WebSocketException):
        logging_utility.warning("A computer shell's viewer could not be relayed.")
    finally:
        _watching[owner] -= 1
        if _watching[owner] <= 0:
            del _watching[owner]
        try:
            await websocket.close()
        except (RuntimeError, WebSocketDisconnect):
            pass  # the viewer has gone
