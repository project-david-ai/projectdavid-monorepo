"""Operator-owned platform-tool billing transport. No pricing or wallet logic in Core."""

from __future__ import annotations

import hmac
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from src.api.entities_api.utilities.trust_store import internal_trust_store

_UNAVAILABLE = "Platform tool billing unavailable."
_MAX_BIGINT = 2**63 - 1
_ATTEMPT_RE = re.compile(r"^[0-9a-f]{32}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_PRICE_VERSION_RE = re.compile(r"^tool-v1-[0-9a-f]{64}$")


class PlatformToolBillingUnavailable(RuntimeError):
    """Bridge could not be reached or refused the request."""


class InsufficientPlatformToolCredit(PlatformToolBillingUnavailable):
    """Definitive 402 from Portal's platform-tool admission endpoint."""


@dataclass(frozen=True)
class ToolAdmissionReceipt:
    attempt_id: str
    tool_name: str
    action_id: str
    price_version: str
    reserved_nanos: int


def _money(value: object, *, positive: bool = False) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]{0,18}", value):
        raise PlatformToolBillingUnavailable(_UNAVAILABLE)
    amount = int(value)
    if not int(positive) <= amount <= _MAX_BIGINT:
        raise PlatformToolBillingUnavailable(_UNAVAILABLE)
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


def is_platform_tool_billing_enabled() -> bool:
    return os.getenv("PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED") == "true"


@dataclass(frozen=True)
class PlatformToolBillingBridge:
    base_url: str
    secret: str = field(repr=False)

    @classmethod
    def load(cls) -> PlatformToolBillingBridge:
        if not is_platform_tool_billing_enabled():
            raise PlatformToolBillingUnavailable(_UNAVAILABLE)
        try:
            url = os.environ["PLATFORM_TOOL_BILLING_BRIDGE_URL"].rstrip("/")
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
                    and os.getenv("PLATFORM_TOOL_BILLING_ALLOW_DEV_HTTP") != "true"
                )
            ):
                raise ValueError("Invalid bridge URL")
            _ = parsed.port
            secret = _read_secret(
                os.environ["PLATFORM_TOOL_BILLING_BRIDGE_SECRET_FILE"]
            )
            for other_env in (
                "MANAGED_BILLING_BRIDGE_SECRET_FILE",
                "VECTOR_STORAGE_BRIDGE_SECRET_FILE",
            ):
                other_path = os.getenv(other_env)
                if other_path and hmac.compare_digest(secret, _read_secret(other_path)):
                    raise ValueError("Bridge credentials must be independent")
            internal_trust_store()
        except (KeyError, OSError, UnicodeError, ValueError):
            raise PlatformToolBillingUnavailable(_UNAVAILABLE) from None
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
                    f"{self.base_url}/internal/platform-tools/v1/{action}",
                    json=body,
                    headers={"Authorization": f"Bearer {self.secret}"},
                )
                if action == "admit" and response.status_code == 402:
                    raise InsufficientPlatformToolCredit(
                        "Insufficient available service credit."
                    )
                if response.status_code != 200:
                    raise PlatformToolBillingUnavailable(_UNAVAILABLE)
                data = response.json()
                if not isinstance(data, dict):
                    raise PlatformToolBillingUnavailable(_UNAVAILABLE)
                return data
        except PlatformToolBillingUnavailable:
            raise
        except (httpx.HTTPError, ValueError):
            raise PlatformToolBillingUnavailable(_UNAVAILABLE) from None

    async def admit(
        self,
        *,
        core_user_id: str,
        attempt_id: str,
        tool_name: str,
        run_id: str,
        action_id: str,
    ) -> ToolAdmissionReceipt:
        if (
            not isinstance(core_user_id, str)
            or not 1 <= len(core_user_id) <= 100
            or not isinstance(attempt_id, str)
            or _ATTEMPT_RE.fullmatch(attempt_id) is None
            or not isinstance(tool_name, str)
            or not tool_name
            or not isinstance(run_id, str)
            or not run_id
            or not isinstance(action_id, str)
            or not action_id
        ):
            raise PlatformToolBillingUnavailable(_UNAVAILABLE)
        data = await self._post(
            "admit",
            {
                "core_user_id": core_user_id,
                "attempt_id": attempt_id,
                "tool_name": tool_name,
                "run_id": run_id,
                "action_id": action_id,
            },
        )
        if (
            set(data)
            != {
                "attempt_id",
                "tool_name",
                "action_id",
                "price_version",
                "reserved_nanos",
            }
            or data["attempt_id"] != attempt_id
            or data["tool_name"] != tool_name
            or data["action_id"] != action_id
            or not isinstance(data["price_version"], str)
            or _PRICE_VERSION_RE.fullmatch(data["price_version"]) is None
        ):
            raise PlatformToolBillingUnavailable(_UNAVAILABLE)
        return ToolAdmissionReceipt(
            attempt_id=attempt_id,
            tool_name=tool_name,
            action_id=action_id,
            price_version=data["price_version"],
            reserved_nanos=_money(data["reserved_nanos"], positive=True),
        )

    async def settle(self, *, core_user_id: str, attempt_id: str) -> int:
        data = await self._post(
            "settle",
            {"core_user_id": core_user_id, "attempt_id": attempt_id},
        )
        if (
            set(data) != {"attempt_id", "charged_nanos"}
            or data["attempt_id"] != attempt_id
        ):
            raise PlatformToolBillingUnavailable(_UNAVAILABLE)
        return _money(data["charged_nanos"])

    async def reject(self, *, core_user_id: str, attempt_id: str) -> None:
        data = await self._post(
            "reject",
            {"core_user_id": core_user_id, "attempt_id": attempt_id},
        )
        if data != {"attempt_id": attempt_id, "state": "released"}:
            raise PlatformToolBillingUnavailable(_UNAVAILABLE)
