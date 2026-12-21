"""Inference accounting context, the bridge policy that the platform ships (specs/016-coding-agent,
task T088): INV-INF-17.

``pdavid provision-billing`` gives a local billing service the packaged policy of the managed
bridge. The billing service admits a managed call against that policy's ceilings and refuses one
above them (409), whatever the reason. Core asks for a model's completion cap (a coding Run whose
Assistant leaves the maximum on Auto) or less (its managed client and the OpenAI-compatible
route refuse more before anything is spent), so the file and Core's catalogue must state the same
cap for each model: a ceiling below it refuses every coding call on Auto, a ceiling above it
admits what Core never sends. The file is read through the platform's own loader and the
catalogue through Core's, so a change on one side that is not made on the other fails here.
"""

from __future__ import annotations

import json

import pytest
from projectdavid_platform import billing_provisioning
from src.api.entities_api.clients import bedrock_models
from src.api.entities_api.services import coding_tool

#: The prefix that the bridge's policy puts on a catalogue name.
PREFIX = "bedrock/"


def _policies() -> dict[str, dict]:
    """The packaged policy, as ``provision-billing`` writes it: one entry for each model."""
    entries = json.loads(billing_provisioning.load_packaged_policy_text())["policies"]
    named = [entry["model"] for entry in entries]
    assert named, "the packaged policy names no model"
    assert len(named) == len(set(named)), "a model has two policies"
    return {entry["model"]: entry for entry in entries}


def _spec(model: str) -> bedrock_models.BedrockModel:
    assert model.startswith(PREFIX), f"{model} is not a managed Bedrock name"
    spec = bedrock_models.MODELS.get(model.removeprefix(PREFIX))
    assert spec is not None, f"{model} is in the policy and not in Core's catalogue"
    return spec


@pytest.mark.invariant("INV-INF-17")
def test_each_models_output_ceiling_is_the_completion_cap_that_core_states_for_it():
    for model, entry in _policies().items():
        ceiling = entry["output_token_ceiling"]
        assert type(ceiling) is int and ceiling > 0, model
        assert ceiling == _spec(model).completion_cap, model
        # what a coding Run asks for on Auto is exactly what the bridge admits for the model
        assert coding_tool.completion_cap(model) == ceiling, model


@pytest.mark.invariant("INV-INF-17")
def test_each_models_input_ceiling_covers_its_context_window():
    for model, entry in _policies().items():
        window = _spec(model).context_window
        assert window is not None, f"{model} states no context window"
        ceiling = entry["input_token_ceiling"]
        assert type(ceiling) is int and ceiling >= window, model


@pytest.mark.invariant("INV-INF-17")
def test_every_public_model_has_a_policy_and_no_policy_names_a_model_core_does_not_know():
    policies = _policies()
    for model in policies:
        _spec(model)
    public = {
        PREFIX + name for name, spec in bedrock_models.MODELS.items() if spec.public
    }
    assert public, "the catalogue has no public model"
    assert public <= set(policies), sorted(public - set(policies))
    assert set(bedrock_models.PUBLIC_MODELS) <= set(policies)
