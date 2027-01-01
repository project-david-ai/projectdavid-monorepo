"""Agent configuration context: Assistant aggregate."""

from __future__ import annotations

import hashlib
import secrets
from types import SimpleNamespace

import pytest
from projectdavid_common import ValidationInterface
from pydantic import ValidationError
from projectdavid_orm import Assistant, VectorStore
from projectdavid_orm.enums import StatusEnum
from sqlalchemy import text
from src.api.entities_api.routers.admin_router import inspect_protected_resources
from src.api.entities_api.routers.assistants_router import (
    bootstrap_playground_assistant,
    update_assistant,
)
from src.api.entities_api.routers.runs_router import create_run
from src.api.entities_api.services.assistants_service import (
    PLAYGROUND_ASSISTANT_PREFIX,
    PLAYGROUND_KINDS,
    AssistantService,
    AssistantSummary,
    SummaryFilters,
    playground_assistant_id,
    summary_query,
)
from src.api.entities_api.services.mcp_registration_service import (
    McpRegistrationService,
)
from src.api.entities_api.services.mcp_tool_config import (
    merge_user_tools_preserving_managed,
)

from invariant_support import answer, http_status, outcome, principal

validator = ValidationInterface()


@pytest.fixture
def service():
    return AssistantService()


def _stored(db, assistant_id):
    db.expire_all()
    return db.query(Assistant).filter(Assistant.id == assistant_id).first()


@pytest.mark.invariant("INV-AGT-01", "INV-IAM-08")
def test_only_the_owner_reads_changes_shares_or_deletes_an_assistant(db, make, service):
    owner, shared, stranger = make.user(), make.user(), make.user()
    assistant = make.assistant(owner, shared_with=[shared])
    rename = validator.AssistantUpdate(name="renamed")

    calls = {
        "read": lambda target, user: service.retrieve_assistant(target, user.id),
        "update": lambda target, user: service.update_assistant(
            target, rename, user.id
        ),
        "share": lambda target, user: service.associate_assistant_with_user(
            user.id, target, actor_user_id=user.id
        ),
        "unshare": lambda target, user: service.disassociate_assistant_from_user(
            user.id, target, actor_user_id=user.id
        ),
        "delete": lambda target, user: service.delete_assistant(target, user.id),
    }
    for name, call in calls.items():
        # Sharing grants use, not management, and a user the assistant is shared with can see
        # it: they are told the truth (403).
        assert http_status(call, assistant.id, shared) == 403, name
        # A stranger is told exactly what a missing assistant is told, in the same words, so
        # nothing confirms that another tenant's assistant exists (GAP-10).
        missing = answer(call, "asst_missing", stranger, asked=("asst_missing",))
        assert missing == (404, "Assistant not found"), name
        assert (
            answer(call, assistant.id, stranger, asked=(assistant.id,)) == missing
        ), name
    assert _stored(db, assistant.id).name == "assistant"
    assert _stored(db, assistant.id).deleted_at is None

    assert service.retrieve_assistant(assistant.id, owner.id).id == assistant.id
    assert service.update_assistant(assistant.id, rename, owner.id).name == "renamed"


@pytest.mark.invariant("INV-AGT-01", "INV-IAM-08")
def test_only_an_owner_learns_whether_a_user_to_share_with_exists(db, make, service):
    owner, stranger = make.user(), make.user()
    assistant = make.assistant(owner)

    # The assistant is looked up, and its owner checked, before the target user: a stranger
    # hears about the assistant alone, whichever user id they name.
    for target in (owner.id, stranger.id, "user_missing"):
        for share in (
            service.associate_assistant_with_user,
            service.disassociate_assistant_from_user,
        ):
            heard = answer(share, target, assistant.id, actor_user_id=stranger.id)
            assert heard == (404, "Assistant not found"), (share.__name__, target)

    # The owner is told, because naming the user is the point of the call.
    assert answer(
        service.associate_assistant_with_user,
        "user_missing",
        assistant.id,
        actor_user_id=owner.id,
    ) == (404, "User not found")
    service.associate_assistant_with_user(
        stranger.id, assistant.id, actor_user_id=owner.id
    )
    assert [u.id for u in _stored(db, assistant.id).users] == [stranger.id]


@pytest.mark.invariant("INV-AGT-01", "INV-IAM-08")
def test_an_assistant_that_is_not_shared_cannot_be_used_or_configured_by_anyone_else(
    db, make, session_factory
):
    from src.api.entities_api.services.mcp_registration_service import (
        McpRegistrationService,
    )
    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )

    owner, shared, stranger = make.user(), make.user(), make.user()
    assistant = make.assistant(owner, shared_with=[shared])
    mcp = McpRegistrationService(session_factory=session_factory)
    inference = NativeExecutionService()

    uses = {
        "inference access": lambda target, user: inference.assert_assistant_access(
            target, user.id
        ),
        "mcp tool list": lambda target, user: mcp.list_assistant_tools(
            assistant_id=target, user_id=user.id
        ),
    }
    for name, call in uses.items():
        # The owner may; a stranger is told what a missing assistant is told (GAP-10).
        assert http_status(call, assistant.id, owner) is None, name
        asked = ("asst_missing", assistant.id)
        missing = answer(call, "asst_missing", stranger, asked=asked)
        assert missing[0] == 404, name
        assert answer(call, assistant.id, stranger, asked=asked) == missing, name

    # A shared user may run it (INV-RUN-02) but is told the truth where it is not theirs to
    # configure: the MCP attachments are the owner's.
    assert http_status(uses["inference access"], assistant.id, shared) is None
    assert http_status(uses["mcp tool list"], assistant.id, shared) == 403


@pytest.mark.invariant("INV-AGT-01")
def test_a_soft_deleted_assistant_is_gone_for_every_user_api(db, make, service):
    owner = make.user()
    assistant = make.assistant(owner)
    service.delete_assistant(assistant.id, owner.id)
    assert _stored(db, assistant.id).deleted_at is not None

    rename = validator.AssistantUpdate(name="renamed")
    assert http_status(service.retrieve_assistant, assistant.id, owner.id) == 404
    assert http_status(service.update_assistant, assistant.id, rename, owner.id) == 404
    assert http_status(service.delete_assistant, assistant.id, owner.id) == 404
    assert (
        http_status(
            service.associate_assistant_with_user,
            owner.id,
            assistant.id,
            actor_user_id=owner.id,
        )
        == 404
    )


@pytest.mark.invariant("INV-AGT-02")
@pytest.mark.parametrize("kind", PLAYGROUND_KINDS)
def test_a_protected_assistant_is_reachable_only_by_its_owners_protected_key(
    db, make, service, kind
):
    owner, other = make.user(), make.user()
    playground = make.assistant(owner, protected=True)
    playground_id = playground_assistant_id(owner.id, kind)
    db.execute(
        Assistant.__table__.update()
        .where(Assistant.id == playground.id)
        .values(id=playground_id)
    )
    db.commit()
    rename = validator.AssistantUpdate(name="renamed")

    # Ordinary keys, other users and any deletion never see it.
    assert http_status(service.retrieve_assistant, playground_id, owner.id) == 404
    assert (
        http_status(
            service.retrieve_assistant, playground_id, other.id, is_protected_key=True
        )
        == 404
    )
    assert http_status(service.update_assistant, playground_id, rename, owner.id) == 404
    assert http_status(service.delete_assistant, playground_id, owner.id) == 404
    assert (
        http_status(service.delete_assistant, playground_id, owner.id, permanent=True)
        == 404
    )
    assert _stored(db, playground_id) is not None

    # Its owner's protected key may read and configure it.
    read = service.retrieve_assistant(playground_id, owner.id, is_protected_key=True)
    assert read.id == playground_id
    assert (
        service.update_assistant(
            playground_id, rename, owner.id, is_protected_key=True
        ).name
        == "renamed"
    )


@pytest.mark.invariant("INV-AGT-01")
def test_a_summary_says_who_has_the_coding_tool_and_reads_no_tool(db, make, service):
    owner = make.user()
    entry = {"type": "coding", "mode": "build"}
    search = {"type": "web_search"}
    named = {"type": "coding", "properties": {"tool": entry}}
    mention = {"type": "function", "function": {"name": "coding", "parameters": named}}
    tools = {
        "the coding tool alone": [entry],
        "the coding tool among others": [mention, search, entry],
        "a function that names it": [mention],
        "another tool": [search],
        "no tool": [],
        "tools that are null": None,
    }
    assistants = {}
    for name, configured in tools.items():
        row = make.assistant(owner)
        row.tool_configs = configured
        assistants[row.id] = name
    db.commit()
    unset = make.assistant(owner)
    assistants[unset.id] = "tools that were never set"
    db.execute(
        text("UPDATE assistants SET tool_configs = NULL WHERE id = :id"),
        {"id": unset.id},
    )
    db.commit()

    page = service.list_summaries(db, owner.id, SummaryFilters())

    assert {assistants[item.id]: item.coding for item in page.items} == {
        name: name.startswith("the coding tool") for name in assistants.values()
    }
    # What is asked of the database is what the page shows: nothing else leaves it.
    asked = db.execute(summary_query(owner.id, SummaryFilters())).keys()
    assert set(asked) == set(AssistantSummary.model_fields)
    assert not {"instructions", "tools", "tool_configs", "meta_data"} & set(asked)


@pytest.mark.invariant("INV-AGT-02")
def test_a_protected_assistant_must_carry_its_owners_derived_id(db, make, service):
    owner = make.user()
    impostor = make.assistant(
        owner, protected=True
    )  # protected, but not the derived id
    assert (
        http_status(
            service.retrieve_assistant, impostor.id, owner.id, is_protected_key=True
        )
        == 404
    )
    assert (
        http_status(
            service.update_assistant,
            impostor.id,
            validator.AssistantUpdate(name="renamed"),
            owner.id,
            is_protected_key=True,
        )
        == 404
    )
    for kind in PLAYGROUND_KINDS:
        derived = playground_assistant_id(owner.id, kind)
        assert derived.startswith(PLAYGROUND_ASSISTANT_PREFIX) and len(derived) <= 64
        assert derived != playground_assistant_id("someone-else", kind)


@pytest.mark.invariant("INV-AGT-02")
def test_a_user_has_one_protected_assistant_for_the_chat_and_one_for_coding_tasks(
    db, make, service
):
    owner = make.user()
    key = principal(owner.id, protected=True)

    def bootstrap(**body):
        request = validator.PlaygroundBootstrapRequest(**body)
        return bootstrap_playground_assistant(request, auth_key=key)

    chat = bootstrap(model="model-x")
    coding = bootstrap(model="model-y", kind="coding")
    # The chat's keeps the id that it had before there was a second one.
    digest = hashlib.sha256(owner.id.encode()).hexdigest()[:48]
    assert chat.id == PLAYGROUND_ASSISTANT_PREFIX + digest
    assert coding.id == playground_assistant_id(owner.id, "coding") != chat.id
    # It starts as plain as the chat's: what it may do is its owner's protected key to say.
    row = _stored(db, coding.id)
    assert (row.owner_id, row.is_protected, row.model) == (owner.id, True, "model-y")
    assert (row.tool_configs, row.instructions, row.agent_mode) == ([], "", False)
    assert row.max_tokens is None
    # Each is made once, whatever is asked for later.
    assert bootstrap(model="model-z", kind="coding").model == "model-y"
    assert bootstrap(model="model-z").id == chat.id
    # An image that is built by hand can hold the package from before there was a second one.
    earlier = SimpleNamespace(model="model-z")
    assert bootstrap_playground_assistant(earlier, auth_key=key).id == chat.id
    with pytest.raises(ValidationError):
        validator.PlaygroundBootstrapRequest(model="model-x", kind="research")


@pytest.mark.invariant("INV-AGT-02")
def test_a_coding_run_on_the_protected_assistant_needs_its_owners_protected_key(
    db, make, service
):
    owner, other = make.user(), make.user()
    coding = service.bootstrap_playground_assistant(owner.id, "model-x", "coding")
    declared = validator.AssistantUpdate(
        name="Engineer",
        agent_mode=True,
        tools=[{"type": "coding", "mode": "build"}],
    )
    ordinary, service_key = principal(owner.id), principal(owner.id, protected=True)

    def declare(key):
        return http_status(update_assistant, coding.id, declared, auth_key=key)

    def run(key, thread):
        request = validator.RunCreate(
            id="run_chosen",
            assistant_id=coding.id,
            thread_id=thread.id,
            created_at=0,
            expires_at=0,
            instructions="",
        )
        return outcome(create_run, request, auth_key=key)

    assert declare(ordinary) == 404
    assert declare(principal(other.id, protected=True)) == 404
    assert _stored(db, coding.id).tool_configs == []
    assert declare(service_key) is None
    assert _stored(db, coding.id).tool_configs == [{"type": "coding", "mode": "build"}]

    thread = make.thread(owner)
    assert run(ordinary, thread)[0] == 404
    foreign = make.thread(other)
    assert run(principal(other.id, protected=True), foreign)[0] == 404
    status, created = run(service_key, thread)
    assert status is None and created.assistant_id == coding.id
    assert created.tools == [{"type": "coding", "mode": "build"}]


@pytest.mark.invariant("INV-AGT-02")
def test_the_coding_tasks_assistant_is_listed_only_for_who_asks_for_it(
    db, make, service
):
    owner = make.user()
    chat = service.bootstrap_playground_assistant(owner.id, "model-x").id
    coding = service.bootstrap_playground_assistant(owner.id, "model-x", "coding").id

    def listed(protected, **filters):
        page = service.list_summaries(
            db, owner.id, SummaryFilters(**filters), is_protected_key=protected
        )
        return {item.id for item in page.items}

    # A client from before there was a second one is told what it was told then.
    assert listed(True) == {chat}
    assert listed(True, include_playground_coding=True) == {chat, coding}
    assert listed(True, include_playground=False, include_playground_coding=True) == {
        coding
    }
    assert listed(True, include_playground=False) == set()
    assert listed(False, include_playground_coding=True) == set()


@pytest.mark.invariant("INV-AGT-02")
def test_the_inventory_of_protected_resources_knows_both_assistants(db, make, service):
    owner, admin = make.user(), make.user()
    admin.is_admin = True
    db.commit()

    def inventory():
        return inspect_protected_resources(
            owner.id, "prefix01", db=db, auth_key=principal(admin.id)
        )

    service.bootstrap_playground_assistant(owner.id, "model-x")
    service.bootstrap_playground_assistant(owner.id, "model-x", "coding")
    found = inventory()
    assert found.assistant_id == playground_assistant_id(owner.id)
    assert (found.assistant_state, found.other_protected_assistants) == ("protected", 0)
    make.assistant(owner, protected=True)  # with an id that is not derived
    assert inventory().other_protected_assistants == 1


@pytest.mark.invariant("INV-AGT-02")
def test_mcp_tools_of_a_protected_assistant_are_its_owners_protected_keys(
    make, service
):
    owner, other = make.user(), make.user()
    allowed = McpRegistrationService._can_access_protected_assistant
    for kind in PLAYGROUND_KINDS:
        own = SimpleNamespace(
            id=playground_assistant_id(owner.id, kind), owner_id=owner.id
        )
        assert allowed(own, user_id=owner.id, is_protected_key=True)
        assert not allowed(own, user_id=owner.id, is_protected_key=False)
        assert not allowed(own, user_id=other.id, is_protected_key=True)
    impostor = SimpleNamespace(id="asst_playground_other", owner_id=owner.id)
    assert not allowed(impostor, user_id=owner.id, is_protected_key=True)


@pytest.mark.invariant("INV-AGT-03")
def test_assistant_ids_are_unique_and_the_playground_namespace_is_reserved(
    db, make, service
):
    owner, other = make.user(), make.user()
    existing = make.assistant(other)

    def create(assistant_id):
        return http_status(
            service.create_assistant,
            validator.AssistantCreate(id=assistant_id, name="a", model="model-x"),
            owner.id,
        )

    assert create(existing.id) == 400  # cannot take over another tenant's assistant
    assert _stored(db, existing.id).owner_id == other.id
    assert create(playground_assistant_id(owner.id)) == 400
    assert create(PLAYGROUND_ASSISTANT_PREFIX + "anything") == 400
    assert create("asst_fresh_inv") is None
    created = _stored(db, "asst_fresh_inv")
    assert created.owner_id == owner.id and created.is_protected is False


_MANAGED = {"type": "function", "function": {"name": "mcp_tool", "parameters": {}}}
_ORDINARY = {"type": "function", "function": {"name": "user_tool", "parameters": {}}}


@pytest.mark.invariant("INV-AGT-04")
def test_a_generic_update_never_alters_or_drops_mcp_managed_tools():
    managed = {"mcp_tool"}
    current = [_ORDINARY, _MANAGED]

    # Omitting the managed tool keeps it; replacing ordinary tools is allowed.
    replaced = merge_user_tools_preserving_managed(current, [], managed)
    assert replaced == [_MANAGED]
    roundtrip = merge_user_tools_preserving_managed(current, [_MANAGED], managed)
    assert roundtrip == [_MANAGED]

    altered = {
        "type": "function",
        "function": {"name": "mcp_tool", "parameters": {"x": 1}},
    }
    with pytest.raises(ValueError):
        merge_user_tools_preserving_managed(current, [altered], managed)
    with pytest.raises(ValueError):  # provenance without a model-facing spec
        merge_user_tools_preserving_managed([_ORDINARY], [], managed)
    with pytest.raises(ValueError):  # ambiguous duplicate managed spec
        merge_user_tools_preserving_managed([_MANAGED, _MANAGED], [], managed)


@pytest.mark.invariant("INV-AGT-05")
def test_the_playground_assistant_starts_on_auto_max_tokens(db, make, service):
    owner = make.user()
    read = service.bootstrap_playground_assistant(owner.id, "model-x")
    assert read.id == playground_assistant_id(owner.id)
    # SQL NULL is Auto. The column's own default (2048) would cap every Playground answer, and a
    # cap counts the hidden reasoning of a thinking model: a turn could end with nothing to say.
    assert _stored(db, read.id).max_tokens is None
    assert read.max_tokens is None
    # Bootstrapping again returns the same assistant and leaves what is stored alone.
    again = service.bootstrap_playground_assistant(owner.id, "model-x")
    assert again.id == read.id and again.max_tokens is None
    assert _stored(db, read.id).max_tokens is None


@pytest.mark.invariant("INV-AGT-05")
def test_auto_max_tokens_is_stored_as_null_and_a_cap_the_owner_sets_is_kept(
    db, make, service
):
    owner = make.user()

    def create(assistant_id, **fields):
        return http_status(
            service.create_assistant,
            validator.AssistantCreate(
                id=assistant_id, name="a", model="model-x", **fields
            ),
            owner.id,
        )

    # An assistant created on Auto explicitly stays on Auto; one created with a cap keeps it.
    assert create("asst_auto_inv", max_tokens=None) is None
    assert _stored(db, "asst_auto_inv").max_tokens is None
    assert create("asst_capped_inv", max_tokens=4096) is None
    assert _stored(db, "asst_capped_inv").max_tokens == 4096

    # The owner of the Playground assistant may set a cap through its protected key, and go back
    # to Auto.
    playground = service.bootstrap_playground_assistant(owner.id, "model-x")

    def set_cap(value):
        return service.update_assistant(
            playground.id,
            validator.AssistantUpdate(max_tokens=value),
            owner.id,
            is_protected_key=True,
        )

    assert set_cap(4096).max_tokens == 4096
    assert _stored(db, playground.id).max_tokens == 4096
    assert set_cap(None).max_tokens is None
    assert _stored(db, playground.id).max_tokens is None


# --- INV-AGT-06: an accepted update leaves the assistant readable ----------------------------


@pytest.mark.invariant("INV-AGT-06")
@pytest.mark.parametrize("field", sorted(validator.AssistantUpdate.model_fields))
def test_no_update_field_set_to_null_leaves_an_assistant_unreadable(
    db, make, service, field
):
    """GAP-152: one ``PUT {"temperature": null}`` answered 500 after the NULL was committed, and
    from then on the assistant, its owner's whole list and every Run that read it failed.
    """
    owner, shared = make.user(), make.user()
    assistant = make.assistant(owner, shared_with=[shared])
    before = (
        assistant.name,
        assistant.model,
        assistant.temperature,
        list(assistant.tool_configs),
        len(assistant.users),
    )
    change = validator.AssistantUpdate(**{field: None})

    status = http_status(service.update_assistant, assistant.id, change, owner.id)

    assert status in (None, 422), field
    stored = _stored(db, assistant.id)
    if status == 422:
        assert (
            stored.name,
            stored.model,
            stored.temperature,
            list(stored.tool_configs),
            len(stored.users),
        ) == before
    read = service.retrieve_assistant(assistant.id, owner.id)
    assert read.model and read.temperature is not None and read.tools
    assert [a.id for a in service.list_assistants_by_user(owner.id)] == [assistant.id]
    assert service.retrieve_assistant_internal(assistant.id).model
    page = service.list_summaries(db, owner.id, SummaryFilters())
    assert [a.id for a in page.items] == [assistant.id]


@pytest.mark.invariant("INV-AGT-06")
def test_a_null_that_an_earlier_update_stored_is_read_with_the_default(
    db, make, service
):
    owner = make.user()
    assistant = make.assistant(owner)
    for column in ("model", "temperature", "top_p", "response_format", "max_turns"):
        db.execute(
            text(f"UPDATE assistants SET {column} = NULL WHERE id = :id"),
            {"id": assistant.id},
        )
    db.commit()

    read = service.retrieve_assistant(assistant.id, owner.id)

    assert (
        read.model,
        read.temperature,
        read.top_p,
        read.response_format,
        read.max_turns,
    ) == ("", 1.0, 1.0, "auto", 1)
    assert service.list_assistants_by_user(owner.id)[0].id == assistant.id


# --- INV-AGT-07: an assistant route stores what it accepts, or refuses it -----------------------


def _store(db, owner):
    row = VectorStore(
        id=f"vs_{secrets.token_hex(6)}",
        name="store",
        user_id=owner.id,
        collection_name=f"col_{secrets.token_hex(6)}",
        vector_size=8,
        distance_metric="Cosine",
        status=StatusEnum.active,
        file_count=0,
    )
    db.add(row)
    db.commit()
    return row


@pytest.mark.invariant("INV-AGT-07")
@pytest.mark.parametrize(
    "field, value",
    [("webhook_url", "https://example.invalid/hook"), ("webhook_secret", "s" * 16)],
)
def test_no_webhook_is_accepted_and_dropped(db, make, service, field, value):
    """GAP-156: both schemas took a webhook that no column held; an update even answered it
    back."""
    for schema in (validator.AssistantCreate, validator.AssistantUpdate):
        with pytest.raises(ValidationError):
            schema(name="a", model="m", **{field: value})
    # the schema of an older release of the shared package has the fields: Core refuses them
    owner = make.user()
    assistant = make.assistant(owner)
    old_create = validator.AssistantCreate(name="a", model="m")
    old_create.__dict__[field] = value
    old_update = SimpleNamespace(model_dump=lambda **kwargs: {field: value})
    assert http_status(service.create_assistant, old_create, owner.id) == 422
    status = http_status(service.update_assistant, assistant.id, old_update, owner.id)
    assert status == 422
    assert db.query(Assistant).count() == 1


@pytest.mark.invariant("INV-AGT-07")
def test_a_share_list_is_taken_whole_or_not_at_all(db, make, service):
    """A mistyped id removed every share that the list was meant to keep, without a word."""
    owner, shared = make.user(), make.user()
    assistant = make.assistant(owner, shared_with=[shared])

    change = validator.AssistantUpdate(users=[shared.id, "user_mistyped"])
    assert http_status(service.update_assistant, assistant.id, change, owner.id) == 422
    assert [u.id for u in _stored(db, assistant.id).users] == [shared.id]
    # the same id twice is one share
    twice = validator.AssistantUpdate(users=[shared.id, shared.id])
    service.update_assistant(assistant.id, twice, owner.id)
    assert [u.id for u in _stored(db, assistant.id).users] == [shared.id]


@pytest.mark.invariant("INV-AGT-07")
def test_a_store_list_is_refused_and_never_dropped(db, make, service):
    """The answer of an update listed the caller's stores as attached; nothing held them."""
    owner = make.user()
    assistant = make.assistant(owner)
    mine = _store(db, owner)
    change = validator.AssistantUpdate(name="renamed", vector_stores=[mine.id])

    assert http_status(service.update_assistant, assistant.id, change, owner.id) == 422
    assert _stored(db, assistant.id).name == "assistant"
