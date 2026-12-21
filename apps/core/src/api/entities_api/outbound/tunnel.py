"""The agent egress plane's tunnel head and its answers (spec 017, contracts/agent-egress.md,
sections 3.1 and 3.3), which Core's client writes and reads and the plane reads and writes.

Standard library only: Core's API and the plane both import it.
"""

from __future__ import annotations

#: The most bytes of a head; the plane reads it within its own time limit.
HEAD_LIMIT = 4096

#: The plane's answer when the tunnel is open; bytes flow both ways after it.
ESTABLISHED = b"HTTP/1.1 200 Connection established\r\n\r\n"

BAD_REQUEST = "bad_request"
NOT_PERMITTED = "not_permitted"
BOUND = "bound"
UNREACHABLE = "unreachable"
TIMEOUT = "timeout"

#: Each refusal's status and reason phrase. The plane closes the connection after one.
REFUSALS: dict[str, tuple[int, str]] = {
    BAD_REQUEST: (400, "Bad Request"),
    NOT_PERMITTED: (403, "Forbidden"),
    BOUND: (429, "Too Many Requests"),
    UNREACHABLE: (502, "Bad Gateway"),
    TIMEOUT: (504, "Gateway Timeout"),
}


def refusal(outcome: str) -> bytes:
    """The answer of a refused tunnel: its status, the refusal's name, and no body."""
    status, reason = REFUSALS[outcome]
    return (
        f"HTTP/1.1 {status} {reason}\r\n"
        f"Gateway-Refusal: {outcome}\r\n"
        "Content-Length: 0\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")


def target(address: str, port: int) -> str:
    """``203.0.113.10:443`` or ``[2001:db8::1]:443``: the numeric address that Core pinned."""
    return f"[{address}]:{port}" if ":" in address else f"{address}:{port}"


def head(
    address: str, port: int, purpose: str, origin: str, owner: str, run: str
) -> bytes:
    """Core's head for one tunnel: where to, for what, for which origin, owner and Run."""
    where = target(address, port)
    return (
        f"CONNECT {where} HTTP/1.1\r\n"
        f"Host: {where}\r\n"
        f"Gateway-Purpose: {purpose}\r\n"
        f"Gateway-Origin: {origin}\r\n"
        f"Gateway-Owner: {owner}\r\n"
        f"Gateway-Run: {run}\r\n\r\n"
    ).encode("ascii")
