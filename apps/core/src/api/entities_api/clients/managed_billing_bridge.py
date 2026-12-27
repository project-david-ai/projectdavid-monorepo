"""Operator-owned managed billing transport. No pricing or wallet logic in Core."""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from src.api.entities_api.utilities.safe_errors import InsufficientManagedCredit
from src.api.entities_api.utilities.trust_store import internal_trust_store

from .bedrock_models import MODELS
from .call_faults import ProviderFault, is_passing_status

_UNAVAILABLE = "Managed billing unavailable."
_MAX_BIGINT = 2**63 - 1
_MODELS = frozenset(MODELS)


@dataclass(frozen=True)
class AdmissionReceipt:
    attempt_id: str
    model: str
    price_version: str
    reserved_nanos: int
    authorized_max_completion_tokens: int | None = None


def _money(value, *, positive=False):
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]{0,18}", value):
        raise RuntimeError(_UNAVAILABLE)
    amount = int(value)
    if not int(positive) <= amount <= _MAX_BIGINT:
        raise RuntimeError(_UNAVAILABLE)
    return amount


@dataclass(frozen=True)
class ManagedBillingBridge:
    base_url: str
    secret: str = field(repr=False)

    @classmethod
    def load(cls):
        # Independent opt-in. Public API routing remains disabled in this change.
        if os.getenv("MANAGED_BILLING_TRANSPORT_ENABLED") != "true":
            raise RuntimeError("Inference provider unavailable.")
        try:
            url = os.environ["MANAGED_BILLING_BRIDGE_URL"].rstrip("/")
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
                    and os.getenv("MANAGED_BILLING_ALLOW_DEV_HTTP") != "true"
                )
            ):
                raise ValueError
            # Validate the port, even when the URL otherwise parses successfully.
            _ = parsed.port
            path = Path(os.environ["MANAGED_BILLING_BRIDGE_SECRET_FILE"])
            if not path.is_absolute() or not path.is_file():
                raise ValueError
            with path.open("rb") as handle:
                secret = handle.read(129).decode("ascii").strip()
            if not re.fullmatch(r"[0-9a-f]{64}", secret):
                raise ValueError
            internal_trust_store()
        except (KeyError, OSError, UnicodeError, ValueError):
            raise RuntimeError(_UNAVAILABLE) from None
        return cls(url, secret)

    async def _post(self, action, body):
        # No automatic retry: an ambiguous response may hide a committed hold.
        # Do not inherit proxies or follow redirects with a service credential.
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(15.0, connect=5.0),
                verify=internal_trust_store(),
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = await client.post(
                    f"{self.base_url}/internal/managed-inference/v1/{action}",
                    json=body,
                    headers={"Authorization": f"Bearer {self.secret}"},
                )
                if action == "admit" and response.status_code == 402:
                    raise InsufficientManagedCredit()
                # An admission that is refused (409: the account, the model or the budget) would
                # be refused again; a settlement that meets a conflict is about its own attempt.
                refused = action == "admit" and response.status_code == 409
                if is_passing_status(response.status_code) and not refused:
                    raise ProviderFault(_UNAVAILABLE)
                if response.status_code != 200:
                    raise RuntimeError(_UNAVAILABLE)
                return response.json()
        except (httpx.HTTPError, ValueError):
            raise ProviderFault(_UNAVAILABLE) from None

    async def admit(
        self, identity, attempt_id, model, completion_cap, *, input_token_bound=None
    ):
        spec = MODELS.get(model)
        if (
            identity.provider != "bedrock"
            or identity.provider_key_id is not None
            or spec is None
            or identity.requested_model != f"bedrock/{model}"
            or not isinstance(identity.owner_user_id, str)
            or not 1 <= len(identity.owner_user_id) <= 100
            or not isinstance(attempt_id, str)
            or not re.fullmatch(r"[0-9a-f]{32}", attempt_id)
            or not isinstance(completion_cap, int)
            or isinstance(completion_cap, bool)
            or not 1 <= completion_cap <= spec.completion_cap
            or (
                input_token_bound is not None
                and (
                    not isinstance(input_token_bound, int)
                    or isinstance(input_token_bound, bool)
                    or not spec.context_window
                    or not 1 <= input_token_bound <= spec.context_window
                )
            )
        ):
            raise RuntimeError(_UNAVAILABLE)
        body = {
            "core_user_id": identity.owner_user_id,
            "attempt_id": attempt_id,
            "provider": "bedrock",
            "requested_model": identity.requested_model,
            "upstream_model": model,
            "provider_key_id": None,
            "max_completion_tokens": completion_cap,
            "allow_budget_clamp": True,
        }
        if input_token_bound is not None:
            body["input_token_bound"] = input_token_bound
        data = await self._post("admit", body)
        base_keys = {"attempt_id", "model", "price_version", "reserved_nanos"}
        clamped_keys = base_keys | {"authorized_max_completion_tokens"}
        if (
            not isinstance(data, dict)
            or set(data) not in (base_keys, clamped_keys)
            or data["attempt_id"] != attempt_id
            or data["model"] != identity.requested_model
            or not isinstance(data["price_version"], str)
            or not re.fullmatch(spec.tariff_pattern, data["price_version"])
        ):
            raise RuntimeError(_UNAVAILABLE)
        authorized = data.get("authorized_max_completion_tokens")
        if authorized is not None and (
            not isinstance(authorized, int)
            or isinstance(authorized, bool)
            or not 1 <= authorized <= completion_cap
        ):
            raise RuntimeError(_UNAVAILABLE)
        return AdmissionReceipt(
            attempt_id,
            identity.requested_model,
            data["price_version"],
            _money(data["reserved_nanos"], positive=True),
            authorized,
        )

    async def settle(self, identity, receipt):
        if identity.provider != "bedrock" or identity.requested_model != receipt.model:
            raise RuntimeError(_UNAVAILABLE)
        data = await self._post(
            "settle",
            {
                "core_user_id": identity.owner_user_id,
                "attempt_id": receipt.attempt_id,
            },
        )
        if (
            not isinstance(data, dict)
            or set(data) != {"attempt_id", "charged_nanos"}
            or data["attempt_id"] != receipt.attempt_id
            or _money(data["charged_nanos"]) > receipt.reserved_nanos
        ):
            raise RuntimeError(_UNAVAILABLE)

    async def reject(self, identity, receipt):
        if (
            identity.provider != "bedrock"
            or identity.provider_key_id is not None
            or identity.requested_model != receipt.model
        ):
            raise RuntimeError(_UNAVAILABLE)
        data = await self._post(
            "reject",
            {
                "core_user_id": identity.owner_user_id,
                "attempt_id": receipt.attempt_id,
            },
        )
        if data != {"attempt_id": receipt.attempt_id, "state": "released"}:
            raise RuntimeError(_UNAVAILABLE)
