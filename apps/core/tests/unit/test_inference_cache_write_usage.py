"""Cache-write evidence must be distinct from cache-read and unknown usage."""

import pytest

from src.api.entities_api.clients.inference_usage import (
    InferenceAttemptMeter,
    InferenceUsage,
)
from src.api.entities_api.clients.inference_usage_persistence import _outcome
from src.api.entities_api.services.inference_usage_service import (
    AttemptOutcome,
    UsageValidationError,
    _validate_outcome,
)


@pytest.mark.parametrize(
    "details,flat,expected",
    [
        ({}, {}, None),
        ({"cache_write_tokens": 0}, {}, 0),
        ({"cache_write_tokens": 20}, {}, 20),
        ({}, {"cache_write_tokens": 20}, 20),
        ({"cache_write_tokens": 20}, {"cache_write_tokens": 20}, 20),
    ],
)
def test_explicit_write_evidence(details, flat, expected):
    usage = InferenceUsage.from_provider(
        {
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "prompt_tokens_details": {"cached_tokens": 30, **details},
            **flat,
        }
    )
    assert usage.cache_write_input_tokens == expected
    assert usage.cached_input_tokens == 30
    assert usage.total_tokens == 110


@pytest.mark.parametrize(
    "nested,flat", [(True, None), (-1, None), (71, None), (20, 21)]
)
def test_bad_write_evidence(nested, flat):
    with pytest.raises(ValueError):
        InferenceUsage.from_provider(
            {
                "prompt_tokens": 100,
                "prompt_tokens_details": {
                    "cached_tokens": 30,
                    "cache_write_tokens": nested,
                },
                "cache_write_tokens": flat,
            }
        )


def test_persistence_preserves_evidence_without_asserting_finality():
    meter = InferenceAttemptMeter()
    meter.begin("test-model")
    meter.observe(
        {
            "id": "response-1",
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 10,
                "prompt_tokens_details": {
                    "cached_tokens": 30,
                    "cache_write_tokens": 20,
                },
            },
        }
    )
    meter.finish("completed")
    outcome = _outcome(meter)
    assert outcome.cache_write_input_tokens == 20
    assert outcome.usage_is_final is None
    _validate_outcome(outcome)


@pytest.mark.parametrize("write", [True, -1, 71, 2**63])
def test_writer_rejects_bad_evidence(write):
    with pytest.raises(UsageValidationError):
        _validate_outcome(
            AttemptOutcome(
                transport_status="completed",
                authority="provider_reported",
                input_tokens=100,
                output_tokens=10,
                total_tokens=110,
                cached_input_tokens=30,
                cache_write_input_tokens=write,
            )
        )


def test_unavailable_cannot_contain_zero_write_evidence():
    with pytest.raises(UsageValidationError):
        _validate_outcome(
            AttemptOutcome(transport_status="completed", cache_write_input_tokens=0)
        )


def test_write_only_provider_evidence():
    _validate_outcome(
        AttemptOutcome(
            transport_status="completed",
            authority="provider_reported",
            cache_write_input_tokens=0,
        )
    )


def test_conflict_quarantines_cache_write():
    meter = InferenceAttemptMeter()
    meter.begin("test-model")
    meter.observe({"id": "first", "usage": {"cache_write_tokens": 20}})
    meter.observe({"id": "second"})
    meter.finish("completed")
    outcome = _outcome(meter)
    assert outcome.cache_write_input_tokens is None
    assert outcome.authority == "unavailable"
    _validate_outcome(outcome)
