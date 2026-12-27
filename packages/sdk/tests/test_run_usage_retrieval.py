"""Exercise SDK Run retrieval against the actual shared accounting contract."""

from types import SimpleNamespace

import httpx
import pytest
from projectdavid_common import ValidationInterface
from pydantic import ValidationError

from projectdavid.clients.runs import RunsClient

FIELDS = (
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cached_input_tokens",
    "reasoning_output_tokens",
    "cache_write_input_tokens",
)


def breakdown(attempts, counts=None):
    tokens = dict.fromkeys(FIELDS)
    if counts is not None:
        tokens.update(zip(FIELDS, counts))
    coverage = {
        field: {
            "observed_attempts": attempts if value is not None else 0,
            "final_attempts": 0,
            "unknown_attempts": attempts if value is None else 0,
        }
        for field, value in tokens.items()
    }
    return {
        **tokens,
        "attempt_count": attempts,
        "in_flight_attempts": 0,
        "unavailable_attempts": 0,
        "provider_reported": {
            **tokens,
            "attempt_count": attempts,
            "coverage": coverage,
        },
        "estimated": {
            **dict.fromkeys(FIELDS),
            "attempt_count": 0,
            "coverage": {
                field: {
                    "observed_attempts": 0,
                    "final_attempts": 0,
                    "unknown_attempts": attempts,
                }
                for field in FIELDS
            },
        },
    }


def usage_payload():
    return {
        **breakdown(2, (20, 10, 30, 0, 4, 8)),
        "scope": "run_and_root_descendants",
        "coverage_scope": "recorded_attempts_only",
        "direct": breakdown(1, (10, 5, 15, 0, 2, 4)),
        "delegated": breakdown(1, (10, 5, 15, 0, 2, 4)),
    }


def retrieve(usage):
    payload = {
        "id": "run_accounting",
        "user_id": "user_accounting",
        "assistant_id": "asst_accounting",
        "thread_id": "thread_accounting",
        "created_at": 1,
        "instructions": "",
        "meta_data": {},
        "model": "test-model",
        "object": "run",
        "parallel_tool_calls": False,
        "response_format": "text",
        "status": "completed",
        "temperature": 0.7,
        "top_p": 0.9,
        "tool_resources": {},
        "usage": usage,
    }

    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/v1/runs/run_accounting"
        return httpx.Response(200, json=payload)

    with httpx.Client(
        base_url="https://accounting.invalid", transport=httpx.MockTransport(handler)
    ) as client:
        # Only transport is substituted. Execute the SDK's real retrieval method
        # and the real Common model, without credentials or a running API.
        return RunsClient.retrieve_run(SimpleNamespace(client=client), "run_accounting")


def test_sdk_retrieves_typed_usage():
    run = retrieve(usage_payload())
    assert isinstance(run, ValidationInterface.RunReadDetailed)
    assert isinstance(run.usage, ValidationInterface.RunUsageSummary)
    assert run.usage.input_tokens == 20
    assert run.usage.output_tokens == 10
    assert run.usage.total_tokens == 30
    assert run.usage.cached_input_tokens == 0
    assert run.usage.reasoning_output_tokens == 4
    assert run.usage.cache_write_input_tokens == 8
    assert run.usage.direct.total_tokens == 15
    assert run.usage.delegated.total_tokens == 15
    assert run.usage.estimated.total_tokens is None
    assert run.usage.provider_reported.coverage.total_tokens.final_attempts == 0
    assert run.usage.model_dump(mode="json") == usage_payload()


@pytest.mark.parametrize("usage", [None, {}, {"total_tokens": 999}])
def test_sdk_does_not_promote_legacy_usage(usage):
    assert retrieve(usage).usage is None


def test_sdk_rejects_invalid_claimed_usage():
    usage = usage_payload()
    usage["total_tokens"] = -1
    with pytest.raises(ValidationError):
        retrieve(usage)
