"""A coding Run against a running deployment, with the SDK alone (specs/016-coding-agent, SC-011).

Skipped unless a deployment is named:

    PROJECTDAVID_E2E_BASE_URL=http://localhost:80 \
    PROJECTDAVID_E2E_API_KEY=<a user's key> \
    PROJECTDAVID_E2E_MODEL=<a model that calls tools> \
    pytest tests/e2e/test_coding_run_flow.py

``PROJECTDAVID_E2E_PROVIDER_KEY`` is sent where the model needs a provider's key. The
deployment needs coding sessions (gVisor). The run costs what the model's calls cost.
"""

import os

import pytest

from projectdavid import Entity, events

BASE_URL = os.getenv("PROJECTDAVID_E2E_BASE_URL")
API_KEY = os.getenv("PROJECTDAVID_E2E_API_KEY")
MODEL = os.getenv("PROJECTDAVID_E2E_MODEL")
PROVIDER_KEY = os.getenv("PROJECTDAVID_E2E_PROVIDER_KEY")

pytestmark = pytest.mark.skipif(
    not (BASE_URL and API_KEY and MODEL),
    reason="needs a running deployment: set PROJECTDAVID_E2E_BASE_URL, _API_KEY and _MODEL",
)

PROMPT = (
    "[sc011] greeting() in greeting.py returns a misspelled word. Fix it so that it returns "
    "'hello', then show what it returns by running: "
    'python3 -c "from greeting import greeting; print(greeting())"'
)


def test_a_coding_run_shows_its_calls_and_gives_the_diff(tmp_path):
    (tmp_path / "greeting.py").write_text("def greeting():\n    return 'helo'\n")
    client = Entity(base_url=BASE_URL, api_key=API_KEY)
    assistant = client.assistants.create_assistant(
        name="e2e-coder",
        model=MODEL,
        agent_mode=True,
        max_turns=12,
        tools=[{"type": "coding", "mode": "build"}],
    )
    thread = client.threads.create_thread()
    client.workspaces.upload_directory(thread.id, str(tmp_path))
    message = client.messages.create_message(
        thread_id=thread.id, assistant_id=assistant.id, content=PROMPT
    )
    run = client.runs.create_run(assistant_id=assistant.id, thread_id=thread.id)
    stream = client.synchronous_inference_stream
    stream.setup(
        thread_id=thread.id,
        assistant_id=assistant.id,
        message_id=message.id,
        run_id=run.id,
        api_key=PROVIDER_KEY,
    )

    seen = list(stream.stream_events(model=MODEL, max_turns=12))

    calls = [e for e in seen if isinstance(e, events.CodingCallEvent)]
    results = {e.action_id: e for e in seen if isinstance(e, events.CodingResultEvent)}
    printed = "".join(
        e.content for e in seen if isinstance(e, events.CodingOutputEvent)
    )
    edits = [e for e in seen if isinstance(e, events.CodingEditEvent)]
    assert any(call.command for call in calls), "no command was shown"
    assert all(call.action_id in results for call in calls), "a call showed no result"
    assert "hello" in printed, "the command's output was not shown"
    for call in calls:
        if call.tool == "file_editor" and call.operation != "view":
            if results[call.action_id].outcome == "ok":
                assert any(edit.action_id == call.action_id for edit in edits)

    finished = client.runs.retrieve_run(run.id)
    assert str(finished.status).split(".")[-1].lower() == "completed"
    diff = client.workspaces.download_diff(thread.id)
    assert "+    return 'hello'" in diff
