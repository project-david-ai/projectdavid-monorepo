"""Agent configuration context: Assistant aggregate."""

from __future__ import annotations

import pytest
from projectdavid_common import ValidationInterface
from projectdavid_orm import Assistant
from src.api.entities_api.services.assistants_service import (
    PLAYGROUND_ASSISTANT_PREFIX,
    AssistantService,
    playground_assistant_id,
)
from src.api.entities_api.services.mcp_tool_config import (
    merge_user_tools_preserving_managed,
)

from invariant_support import http_status

validator = ValidationInterface()


@pytest.fixture
def service():
    return AssistantService()


def _stored(db, assistant_id):
    db.expire_all()
    return db.query(Assistant).filter(Assistant.id == assistant_id).first()


@pytest.mark.invariant("INV-AGT-01")
def test_only_the_owner_reads_changes_shares_or_deletes_an_assistant(db, make, service):
    owner, shared, stranger = make.user(), make.user(), make.user()
    assistant = make.assistant(owner, shared_with=[shared])
    rename = validator.AssistantUpdate(name="renamed")

    for outsider in (shared, stranger):  # sharing grants use, not management
        assert http_status(service.retrieve_assistant, assistant.id, outsider.id) == 403
        assert (
            http_status(service.update_assistant, assistant.id, rename, outsider.id)
            == 403
        )
        assert (
            http_status(
                service.associate_assistant_with_user,
                outsider.id,
                assistant.id,
                actor_user_id=outsider.id,
            )
            == 403
        )
        assert http_status(service.delete_assistant, assistant.id, outsider.id) == 403
    assert _stored(db, assistant.id).name == "assistant"
    assert _stored(db, assistant.id).deleted_at is None

    assert service.retrieve_assistant(assistant.id, owner.id).id == assistant.id
    assert service.update_assistant(assistant.id, rename, owner.id).name == "renamed"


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
def test_a_protected_assistant_is_reachable_only_by_its_owners_protected_key(
    db, make, service
):
    owner, other = make.user(), make.user()
    playground = make.assistant(owner, protected=True)
    playground_id = playground_assistant_id(owner.id)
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
    assert playground_assistant_id(owner.id).startswith(PLAYGROUND_ASSISTANT_PREFIX)
    assert playground_assistant_id(owner.id) != playground_assistant_id("someone-else")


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
