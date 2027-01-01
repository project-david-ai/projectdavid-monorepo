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
import re
import stat
from pathlib import Path

import pytest
import yaml
from dotenv import dotenv_values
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
        assert type(ceiling) is int and ceiling > 0, model  # noqa: E721
        assert ceiling == _spec(model).completion_cap, model
        # what a coding Run asks for on Auto is exactly what the bridge admits for the model
        assert coding_tool.completion_cap(model) == ceiling, model


@pytest.mark.invariant("INV-INF-17")
def test_each_models_input_ceiling_covers_its_context_window():
    for model, entry in _policies().items():
        window = _spec(model).context_window
        assert window is not None, f"{model} states no context window"
        ceiling = entry["input_token_ceiling"]
        assert type(ceiling) is int and ceiling >= window, model  # noqa: E721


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


# --- INV-INF-29: what the local provisioning of the billing bridge leaves behind ----------------


def _portal(root):
    """The files of a Portal checkout that the provisioning looks for."""
    frontend = root / "apps" / "frontend"
    backend = root / "apps" / "backend" / "app"
    frontend.mkdir(parents=True)
    backend.mkdir(parents=True)
    (frontend / "docker-compose.dev.yml").write_text("services: {}\n")
    (frontend / ".env.example").write_text("BACKEND_PORT=8001\n")
    (backend / "billing_bridge.py").write_text("")
    (backend / "billing_storage_bridge.py").write_text("")
    return root


@pytest.mark.invariant("INV-INF-29")
def test_provisioning_keeps_the_bridges_secrets_private_and_never_turns_routing_on(
    tmp_path,
):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _portal(tmp_path / "portal")

    first = billing_provisioning.provision_local_billing(
        runtime_dir=runtime, portal_dir=portal
    )
    files = [first.managed_secret.path, first.vector_secret.path]
    values = [path.read_text().strip() for path in files]
    billing_provisioning.provision_local_billing(
        runtime_dir=runtime, portal_dir=portal
    )

    assert all(re.fullmatch("[0-9a-f]{64}", value) for value in values)
    assert values[0] != values[1]
    assert [stat.S_IMODE(path.stat().st_mode) for path in files] == [0o600, 0o600]
    # A later run replaces neither.
    assert [path.read_text().strip() for path in files] == values
    overlay = yaml.safe_load(first.core_overlay_path.read_text())
    for service in overlay["services"].values():
        assert all(volume["read_only"] for volume in service["volumes"])
        assert not any("ROUTING" in setting for setting in service["environment"])
        assert not any(value in str(service) for value in values)


# --- INV-INF-30: Core can reach the billing service that the provisioning names it ---------------


@pytest.mark.invariant("INV-INF-30")
def test_provisioning_gives_core_the_authority_of_the_billing_address(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _portal(tmp_path / "portal")
    key = tmp_path / "bedrock-key"
    key.write_text("test-key\n")

    result = billing_provisioning.provision_local_billing(
        runtime_dir=runtime, portal_dir=portal, bedrock_key_file=key
    )

    services = yaml.safe_load(result.core_overlay_path.read_text())["services"]
    frontend = dotenv_values(portal / "apps" / "frontend" / ".env")
    written_to = Path(frontend["INTERNAL_TLS_CA_EXPORT_DIR"]).resolve()
    for name, service in services.items():
        env = dict(setting.split("=", 1) for setting in service["environment"])
        urls = [value for setting, value in env.items() if setting.endswith("_BRIDGE_URL")]
        assert urls and all(url.startswith("https://") for url in urls), name
        mounts = {volume["target"]: volume for volume in service["volumes"]}
        folder, certificate = env["INTERNAL_TLS_CA_FILE"].rsplit("/", 1)
        # Core reads the file that the Portal writes: one folder on the host, mounted read-only
        assert (runtime / mounts[folder]["source"]).resolve() == written_to, name
        assert mounts[folder]["read_only"] and certificate == "root.crt", name

    # the provider key reaches the API alone, read-only, and a later run keeps it
    billing_provisioning.provision_local_billing(runtime_dir=runtime, portal_dir=portal)
    services = yaml.safe_load(result.core_overlay_path.read_text())["services"]
    holders = {
        name: volume
        for name, service in services.items()
        for volume in service["volumes"]
        if volume["source"] == key.as_posix()
    }
    assert list(holders) == ["api"] and holders["api"]["read_only"]
