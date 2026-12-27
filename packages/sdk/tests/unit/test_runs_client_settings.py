"""A Run request sends only the settings that its caller set.

Core applies a Run's settings or refuses them, so a value that the SDK put there by itself would
override the Assistant's, or be refused.
"""

import pytest

from projectdavid.clients.runs import RunsClient
from tests.unit.test_runs_client_reasoning_effort import _FakeHTTPClient

SETTINGS = (
    "temperature",
    "top_p",
    "tool_choice",
    "max_completion_tokens",
    "max_prompt_tokens",
    "parallel_tool_calls",
)


def _sent(**given):
    client = RunsClient.__new__(RunsClient)
    client.client = _FakeHTTPClient()
    client.create_run("asst_1", "thread_1", **given)
    return client.client.calls[0][1]


def test_a_setting_that_is_left_out_is_not_sent():
    body = _sent()

    assert [name for name in SETTINGS if name in body] == []


@pytest.mark.parametrize(
    "given", [{"temperature": 0.2}, {"top_p": 1.0}, {"tool_choice": "auto"}]
)
def test_a_setting_that_the_caller_sets_is_sent(given):
    body = _sent(**given)

    assert {name: body[name] for name in SETTINGS if name in body} == given
