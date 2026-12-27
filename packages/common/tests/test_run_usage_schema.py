"""The public Run usage contract never upgrades legacy JSON to ledger evidence."""

import pytest
from pydantic import TypeAdapter, ValidationError

from projectdavid_common.schemas.runs_schema import (
    Run,
    RunReadDetailed,
    RunUsageRead,
    RunUsageSummary,
)

FIELDS = (
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cached_input_tokens",
    "reasoning_output_tokens",
    "cache_write_input_tokens",
)


def breakdown(count):
    observed = {field: 0 if count else None for field in FIELDS}
    coverage = {
        field: {
            "observed_attempts": count,
            "final_attempts": 0,
            "unknown_attempts": 0,
        }
        for field in FIELDS
    }
    return {
        **observed,
        "attempt_count": count,
        "in_flight_attempts": 0,
        "unavailable_attempts": 0,
        "provider_reported": {**observed, "attempt_count": count, "coverage": coverage},
        "estimated": {
            **dict.fromkeys(FIELDS),
            "attempt_count": 0,
            "coverage": {
                field: {
                    "observed_attempts": 0,
                    "final_attempts": 0,
                    "unknown_attempts": count,
                }
                for field in FIELDS
            },
        },
    }


def payload():
    return {
        **breakdown(1),
        "scope": "run_and_root_descendants",
        "coverage_scope": "recorded_attempts_only",
        "direct": breakdown(1),
        "delegated": breakdown(0),
    }


@pytest.mark.parametrize("legacy", [None, {}, {"total_tokens": 999}, "legacy", 0])
def test_unversioned_usage_is_not_accounting_evidence(legacy):
    assert TypeAdapter(RunUsageRead).validate_python(legacy) is None


def test_typed_usage_preserves_zero_null_and_breakdowns():
    value = TypeAdapter(RunUsageRead).validate_python(payload())
    assert isinstance(value, RunUsageSummary)
    assert value.total_tokens == 0
    assert value.estimated.total_tokens is None
    assert value.delegated.total_tokens is None
    assert value.provider_reported.coverage.total_tokens.final_attempts == 0
    assert value.model_dump(mode="json") == payload()


def test_an_older_servers_usage_has_no_written_cache_count():
    def older(node):
        if isinstance(node, dict):
            return {
                key: older(item)
                for key, item in node.items()
                if key != "cache_write_input_tokens"
            }
        return node

    value = TypeAdapter(RunUsageRead).validate_python(older(payload()))
    assert value.cache_write_input_tokens is None
    assert value.provider_reported.coverage.cache_write_input_tokens is None


@pytest.mark.parametrize("invalid", [-1, True, "5"])
def test_invalid_claimed_contract_is_not_silently_accepted(invalid):
    value = payload()
    value["total_tokens"] = invalid
    with pytest.raises(ValidationError):
        TypeAdapter(RunUsageRead).validate_python(value)


def test_incomplete_claimed_contract_is_rejected():
    with pytest.raises(ValidationError):
        TypeAdapter(RunUsageRead).validate_python({"scope": "run_and_root_descendants"})


@pytest.mark.parametrize("model", [Run, RunReadDetailed])
def test_public_models_document_read_only_usage(model):
    prop = model.model_json_schema()["properties"]["usage"]
    assert prop["readOnly"] is True
    assert any(
        branch.get("$ref", "").endswith("/RunUsageSummary") for branch in prop["anyOf"]
    )
