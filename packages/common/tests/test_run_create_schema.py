from projectdavid_common.schemas.runs_schema import RunCreate


def test_a_new_run_names_its_thread_and_its_assistant_alone():
    """The server sets the id and the times of a Run, so no caller has to make some up."""
    created = RunCreate(thread_id="thread_1", assistant_id="asst_1")
    assert (created.id, created.created_at, created.expires_at) == (None, None, None)
    required = RunCreate.model_json_schema()["required"]
    assert sorted(required) == ["assistant_id", "thread_id"]


def test_a_run_with_the_fields_of_an_earlier_client_is_still_read():
    sent = {"id": "run_1", "created_at": 1, "expires_at": 2}
    created = RunCreate(thread_id="thread_1", assistant_id="asst_1", **sent)
    assert created.model_dump(include=set(sent)) == sent
