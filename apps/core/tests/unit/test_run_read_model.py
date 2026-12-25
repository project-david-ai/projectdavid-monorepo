"""What Core answers about a Run stays readable by the clients that are released."""

from types import SimpleNamespace

import pytest

from src.api.entities_api.services.runs_service import RunService


@pytest.mark.parametrize("stored", [None, "", "Count the files."])
def test_a_runs_instructions_are_answered_as_text(stored):
    """A Run keeps no instructions when its request gave none. Clients older than common 0.84.1
    require a string, so they could not list such a Run."""
    fields = dict.fromkeys(
        (
            "cancelled_at completed_at created_at expires_at failed_at incomplete_details "
            "last_error max_completion_tokens max_prompt_tokens meta_data model object "
            "parallel_tool_calls required_action response_format started_at tool_choice tools "
            "truncation_strategy temperature top_p tool_resources user_id"
        ).split()
    )
    row = SimpleNamespace(
        **fields
        | {
            "id": "run_1",
            "assistant_id": "asst_1",
            "thread_id": "thread_1",
            "created_at": 1,
        },
        status="queued",
        instructions=stored,
    )

    assert RunService()._to_read_model(row).instructions == (stored or "")
