"""Operator-owned billing transport for coding session time. No pricing or wallet logic in Core."""

from __future__ import annotations

import hmac
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from src.api.entities_api.utilities.trust_store import internal_trust_store

_UNAVAILABLE = "Sandbox billing unavailable."
_MAX_BIGINT = 2**63 - 1
_SESSION_RE = re.compile(r"^[0-9a-f]{32}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_PRICE_VERSION_RE = re.compile(r"^sandbox-v1-[0-9a-f]{64}$")


class SandboxBillingUnavailable(RuntimeError):
    """Bridge could not be reached or refused the request."""


class InsufficientSandboxCredit(SandboxBillingUnavailable):
    """Definitive 402 from the billing service's admission endpoint."""


@dataclass(frozen=True)
class SandboxAdmissionReceipt:
    session_id: str
    price_version: str
    reserved_nanos: int
    max_seconds: int


def _whole(value: object) -> bool:
    """A JSON whole number: a boolean is not one."""
    return isinstance(value, int) and not isinstance(value, bool)


def _money(value: object, *, positive: bool = False) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]{0,18}", value):
        raise SandboxBillingUnavailable(_UNAVAILABLE)
    amount = int(value)
    if not int(positive) <= amount <= _MAX_BIGINT:
        raise SandboxBillingUnavailable(_UNAVAILABLE)
    return amount


def _read_secret(path_str: str) -> str:
    path = Path(path_str)
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Invalid secret file path")
    with path.open("rb") as handle:
        secret = handle.read(129).decode("ascii").strip()
    if _HEX64_RE.fullmatch(secret) is None:
        raise ValueError("Invalid secret format")
    return secret


def is_sandbox_billing_enabled() -> bool:
    return os.getenv("SANDBOX_BILLING_TRANSPORT_ENABLED") == "true"


@dataclass(frozen=True)
class SandboxBillingBridge:
    base_url: str
    secret: str = field(repr=False)

    @classmethod
    def load(cls) -> SandboxBillingBridge:
        if not is_sandbox_billing_enabled():
            raise SandboxBillingUnavailable(_UNAVAILABLE)
        try:
            url = os.environ["SANDBOX_BILLING_BRIDGE_URL"].rstrip("/")
            parsed = urlsplit(url)
            if (
                parsed.scheme not in ("https", "http")
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path
                or parsed.query
                or parsed.fragment
                or any(c.isspace() for c in url)
                or "\\" in url
                or (
                    parsed.scheme == "http"
                    and os.getenv("SANDBOX_BILLING_ALLOW_DEV_HTTP") != "true"
                )
            ):
                raise ValueError("Invalid bridge URL")
            _ = parsed.port
            secret = _read_secret(os.environ["SANDBOX_BILLING_BRIDGE_SECRET_FILE"])
            for other_env in (
                "MANAGED_BILLING_BRIDGE_SECRET_FILE",
                "VECTOR_STORAGE_BRIDGE_SECRET_FILE",
                "PLATFORM_TOOL_BILLING_BRIDGE_SECRET_FILE",
            ):
                other_path = os.getenv(other_env)
                if other_path and hmac.compare_digest(secret, _read_secret(other_path)):
                    raise ValueError("Bridge credentials must be independent")
            internal_trust_store()
        except (KeyError, OSError, UnicodeError, ValueError):
            raise SandboxBillingUnavailable(_UNAVAILABLE) from None
        return cls(url, secret)

    async def _post(self, action: str, body: dict) -> dict:
        # No automatic retry: an ambiguous response may hide a committed hold.
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(15.0, connect=5.0),
                verify=internal_trust_store(),
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = await client.post(
                    f"{self.base_url}/internal/sandbox-billing/v1/{action}",
                    json=body,
                    headers={"Authorization": f"Bearer {self.secret}"},
                )
                if action == "admit" and response.status_code == 402:
                    raise InsufficientSandboxCredit(
                        "Insufficient available service credit."
                    )
                if response.status_code != 200:
                    raise SandboxBillingUnavailable(_UNAVAILABLE)
                data = response.json()
                if not isinstance(data, dict):
                    raise SandboxBillingUnavailable(_UNAVAILABLE)
                return data
        except SandboxBillingUnavailable:
            raise
        except (httpx.HTTPError, ValueError):
            raise SandboxBillingUnavailable(_UNAVAILABLE) from None

    async def admit(
        self, *, core_user_id: str, session_id: str, run_id: str, max_seconds: int
    ) -> SandboxAdmissionReceipt:
        if (
            not isinstance(core_user_id, str)
            or not 1 <= len(core_user_id) <= 100
            or not isinstance(session_id, str)
            or _SESSION_RE.fullmatch(session_id) is None
            or not isinstance(run_id, str)
            or not run_id
            or not _whole(max_seconds)
            or max_seconds < 1
        ):
            raise SandboxBillingUnavailable(_UNAVAILABLE)
        data = await self._post(
            "admit",
            {
                "core_user_id": core_user_id,
                "session_id": session_id,
                "run_id": run_id,
                "max_seconds": max_seconds,
            },
        )
        if (
            set(data)
            != {"session_id", "price_version", "reserved_nanos", "max_seconds"}
            or data["session_id"] != session_id
            or not isinstance(data["price_version"], str)
            or _PRICE_VERSION_RE.fullmatch(data["price_version"]) is None
            or not _whole(data["max_seconds"])
            or not 1 <= data["max_seconds"] <= max_seconds
        ):
            raise SandboxBillingUnavailable(_UNAVAILABLE)
        return SandboxAdmissionReceipt(
            session_id=session_id,
            price_version=data["price_version"],
            reserved_nanos=_money(data["reserved_nanos"], positive=True),
            max_seconds=data["max_seconds"],
        )

    async def settle(self, *, core_user_id: str, session_id: str) -> int:
        data = await self._post(
            "settle", {"core_user_id": core_user_id, "session_id": session_id}
        )
        if (
            set(data) != {"session_id", "charged_nanos"}
            or data["session_id"] != session_id
        ):
            raise SandboxBillingUnavailable(_UNAVAILABLE)
        return _money(data["charged_nanos"])

    async def reject(self, *, core_user_id: str, session_id: str) -> None:
        data = await self._post(
            "reject", {"core_user_id": core_user_id, "session_id": session_id}
        )
        if data != {"session_id": session_id, "state": "released"}:
            raise SandboxBillingUnavailable(_UNAVAILABLE)
