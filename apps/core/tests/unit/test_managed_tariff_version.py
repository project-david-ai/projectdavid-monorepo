"""The public Core understands receipt versions, not private tariff rates."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.api.entities_api.clients.managed_billing_bridge import ManagedBillingBridge


@pytest.mark.parametrize("version", ["ergo-v1-", "ergo-v2-", "ergo-v3-"])
def test_receipt_tariff_version(monkeypatch, version):
    model = "global.amazon.ergo-1.0"
    attempt = "a" * 32
    identity = SimpleNamespace(
        provider="bedrock",
        provider_key_id=None,
        requested_model=f"bedrock/{model}",
        owner_user_id="test-owner",
    )
    payload = {
        "attempt_id": attempt,
        "model": identity.requested_model,
        "price_version": version + "b" * 64,
        "reserved_nanos": "5000",
    }
    monkeypatch.setattr(ManagedBillingBridge, "_post", AsyncMock(return_value=payload))
    bridge = ManagedBillingBridge("https://portal.invalid", "a" * 64)
    if version == "ergo-v3-":
        with pytest.raises(RuntimeError, match="Managed billing unavailable"):
            asyncio.run(bridge.admit(identity, attempt, model, 32))
    else:
        receipt = asyncio.run(bridge.admit(identity, attempt, model, 32))
        assert receipt.price_version == payload["price_version"]
        assert receipt.reserved_nanos == 5000
