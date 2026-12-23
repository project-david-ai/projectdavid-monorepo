"""The managed router remains opt-in and accepts no caller provider credential."""

import asyncio
import importlib
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

inference_router = importlib.import_module(
    "src.api.entities_api.routers.inference_router"
)

MODEL = "bedrock/global.amazon.ergo-1.0"


@pytest.fixture
def config(monkeypatch):
    monkeypatch.setenv("MANAGED_BILLING_ROUTING_ENABLED", "true")
    bridge = Mock()
    runtime = Mock()
    monkeypatch.setattr(inference_router, "ManagedBillingBridge", bridge)
    monkeypatch.setattr(inference_router, "BedrockRuntimeConfig", runtime)
    return bridge, runtime


def resolve(**overrides):
    args = dict(
        model=MODEL,
        user_id="owner",
        provider_key_id=None,
        raw_api_key=None,
        allow_managed=True,
    )
    args.update(overrides)
    return asyncio.run(inference_router._resolve_provider_api_key(**args))


@pytest.mark.parametrize(
    "model",
    [
        "projectdavid/ergo-1.0",
        "projectdavid/qwen3-next-80b-a3b",
        "projectdavid/qwen3-coder-next",
        MODEL,
        "bedrock/qwen.qwen3-next-80b-a3b",
        "bedrock/qwen.qwen3-coder-next",
    ],
)
def test_approved_stateful_model_uses_operator_configuration(config, model):
    assert resolve(model=model) is None
    config[0].load.assert_called_once_with()
    config[1].load.assert_called_once_with()


@pytest.mark.parametrize("flag", [None, "false", "TRUE", "1"])
def test_router_requires_exact_opt_in(config, monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv("MANAGED_BILLING_ROUTING_ENABLED")
    else:
        monkeypatch.setenv("MANAGED_BILLING_ROUTING_ENABLED", flag)
    with pytest.raises(HTTPException) as exc:
        resolve()
    assert exc.value.status_code == 503
    config[0].load.assert_not_called()


@pytest.mark.parametrize(
    "model",
    [
        "bedrock/us.amazon.ergo-1.0",
        "bedrock/unpriced",
        "BEDROCK/global.amazon.ergo-1.0",
        "PROJECTDAVID/ergo-1.0",
        "projectdavid/global.amazon.ergo-1.0",
        "projectdavid/us.amazon.ergo-1.0",
        "projectdavid/unpriced",
    ],
)
def test_unpriced_models_remain_blocked(config, model):
    with pytest.raises(HTTPException) as exc:
        resolve(model=model)
    assert exc.value.status_code == 503
    config[0].load.assert_not_called()


def test_stateless_route_remains_blocked(config):
    with pytest.raises(HTTPException) as exc:
        resolve(allow_managed=False)
    assert exc.value.status_code == 503
    config[0].load.assert_not_called()


@pytest.mark.parametrize(
    "key,reference", [("caller-key", None), (None, "pkey"), ("", None)]
)
def test_managed_route_rejects_caller_credentials(config, key, reference):
    with pytest.raises(HTTPException) as exc:
        resolve(raw_api_key=key, provider_key_id=reference)
    assert exc.value.status_code == 422
    config[0].load.assert_not_called()


@pytest.mark.parametrize("index", [0, 1])
def test_runtime_configuration_failure_is_closed(config, index):
    config[index].load.side_effect = RuntimeError("sensitive failure details")
    with pytest.raises(HTTPException) as exc:
        resolve()
    assert exc.value.status_code == 503
    assert exc.value.detail == "Inference provider unavailable."
