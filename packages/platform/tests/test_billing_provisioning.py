from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from dotenv import dotenv_values
from typer.testing import CliRunner

import projectdavid_platform.billing_provisioning as bp
import projectdavid_platform.start_orchestration as orchestration

#: The line that the Portal's .env.example ships: a folder a new installation does not have.
EXAMPLE_ADMIN_KEY_LINE = (
    "CORE_ADMIN_KEY_PATH=../reference-projectdavid-platform/credentials/admin-api-key\n"
)


def _make_portal_tree(
    root: Path, *, with_stripe: bool = True, exports_ca: bool = True
) -> Path:
    frontend = root / "apps" / "frontend"
    backend_app = root / "apps" / "backend" / "app"
    backend_secrets = root / "apps" / "backend" / ".secrets"
    frontend.mkdir(parents=True)
    backend_app.mkdir(parents=True)
    backend_secrets.mkdir(parents=True)

    (frontend / "docker-compose.dev.yml").write_text("services: {}\n", encoding="utf-8")
    (frontend / ".env.example").write_text(
        "BACKEND_PORT=8001\nGOOGLE_OIDC_CLIENT_ID=keep\n" + EXAMPLE_ADMIN_KEY_LINE,
        encoding="utf-8",
    )
    if exports_ca:
        (frontend / "docker-compose.billing.dev.yml").write_text(
            "services:\n  tls-ca-bundle:\n    volumes:\n"
            "      - ${INTERNAL_TLS_CA_EXPORT_DIR:-portal_ca_export}:/export\n",
            encoding="utf-8",
        )
    (backend_app / "billing_bridge.py").write_text("", encoding="utf-8")
    (backend_app / "billing_storage_bridge.py").write_text("", encoding="utf-8")

    if with_stripe:
        (backend_secrets / "stripe_api_key").write_text(
            "sk_test_dummy", encoding="utf-8"
        )
        (backend_secrets / "stripe_webhook_secret").write_text(
            "whsec_dummy", encoding="utf-8"
        )
    return root


def test_provision_local_billing_is_idempotent_and_isolated(tmp_path):
    runtime_a = tmp_path / "runtime-francis"
    runtime_b = tmp_path / "runtime-tim"
    portal_a = _make_portal_tree(tmp_path / "portal-a")
    portal_b = _make_portal_tree(tmp_path / "portal-b")
    runtime_a.mkdir()
    runtime_b.mkdir()
    (runtime_a / "credentials").mkdir()
    (runtime_a / "credentials" / "admin-api-key").write_text(
        "ad_test", encoding="utf-8"
    )

    first = bp.provision_local_billing(runtime_dir=runtime_a, portal_dir=portal_a)
    assert first.managed_secret.created is True
    assert first.vector_secret.created is True
    assert first.stripe_ready is True
    assert first.core_network == "runtime-francis_my_custom_network"

    managed_val = first.managed_secret.path.read_text(encoding="utf-8").strip()
    vector_val = first.vector_secret.path.read_text(encoding="utf-8").strip()
    assert len(managed_val) == 64
    assert len(vector_val) == 64
    assert managed_val != vector_val

    second = bp.provision_local_billing(runtime_dir=runtime_a, portal_dir=portal_a)
    assert second.managed_secret.created is False
    assert second.vector_secret.created is False
    assert second.managed_secret.path.read_text(encoding="utf-8").strip() == managed_val
    assert second.vector_secret.path.read_text(encoding="utf-8").strip() == vector_val

    other = bp.provision_local_billing(runtime_dir=runtime_b, portal_dir=portal_b)
    assert other.managed_secret.path.read_text(encoding="utf-8").strip() != managed_val
    assert other.vector_secret.path.read_text(encoding="utf-8").strip() != vector_val

    overlay = yaml.safe_load(first.core_overlay_path.read_text(encoding="utf-8"))
    api_env = overlay["services"]["api"]["environment"]
    worker_env = overlay["services"]["ingestion-worker"]["environment"]
    assert "MANAGED_BILLING_TRANSPORT_ENABLED=true" in api_env
    assert "MANAGED_BILLING_BRIDGE_URL=https://platform.local" in api_env
    assert "MANAGED_BILLING_ALLOW_DEV_HTTP=true" not in api_env
    assert "VECTOR_STORAGE_BILLING_TRANSPORT=1" in api_env
    assert "VECTOR_STORAGE_BRIDGE_URL=https://platform.local" in api_env
    assert "VECTOR_STORAGE_ALLOW_DEV_HTTP=1" not in api_env
    assert "VECTOR_STORAGE_BILLING_AUTOMATION=1" in api_env
    assert "VECTOR_INVENTORY_SHADOW=1" in api_env
    assert "VECTOR_STORAGE_BILLING_TRANSPORT=1" in worker_env
    assert "VECTOR_STORAGE_BRIDGE_URL=https://platform.local" in worker_env
    assert "VECTOR_STORAGE_ALLOW_DEV_HTTP=1" not in worker_env
    assert "MANAGED_BILLING_TRANSPORT_ENABLED=true" not in worker_env
    assert len(overlay["services"]["api"]["volumes"]) == 3
    assert len(overlay["services"]["ingestion-worker"]["volumes"]) == 2

    portal_env = dotenv_values(first.portal_env_path)
    assert portal_env["CORE_NETWORK_NAME"] == "runtime-francis_my_custom_network"
    assert portal_env["MANAGED_BRIDGE_SECRET_PATH"].endswith("managed-bridge-secret")
    assert portal_env["VECTOR_STORAGE_SECRET_PATH"].endswith("vector-storage-secret")
    assert portal_env["MANAGED_BRIDGE_POLICY_PATH"].endswith(
        "managed-bridge-policy.json"
    )
    assert Path(portal_env["CORE_ADMIN_KEY_PATH"]) == (
        runtime_a / "credentials" / "admin-api-key"
    )
    assert first.admin_key_ready is True
    assert first.portal_exports_ca is True
    assert first.bedrock_key_file is None

    policy = json.loads(first.policy_path.read_text(encoding="utf-8"))
    assert len(policy["policies"]) == 8


def test_provision_fails_closed_on_corrupt_or_duplicate_secrets(tmp_path):
    runtime = tmp_path / "runtime"
    (runtime / "credentials").mkdir(parents=True)
    portal = _make_portal_tree(tmp_path / "portal")

    bad = runtime / "credentials" / bp.MANAGED_SECRET_FILENAME
    bad.write_text("not-hex", encoding="utf-8")
    with pytest.raises(bp.BillingProvisioningError, match="invalid"):
        bp.provision_local_billing(runtime_dir=runtime, portal_dir=portal)
    assert bad.read_text(encoding="utf-8") == "not-hex"

    valid_hex = "a" * 64
    bad.write_text(valid_hex + "\n", encoding="utf-8")
    (runtime / "credentials" / bp.VECTOR_SECRET_FILENAME).write_text(
        valid_hex + "\n", encoding="utf-8"
    )
    with pytest.raises(bp.BillingProvisioningError, match="independent"):
        bp.provision_local_billing(runtime_dir=runtime, portal_dir=portal)


def test_provision_reports_stale_backend_env_keys_without_modifying_them(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _make_portal_tree(tmp_path / "portal")
    backend_env = portal / "apps" / "backend" / ".env"
    original = (
        "PORTAL_MANAGED_BRIDGE_ENABLED=true\n"
        "PORTAL_VECTOR_STORAGE_BRIDGE_ENABLED=false\n"
        "UNRELATED_KEY=keep\n"
    )
    backend_env.write_text(original, encoding="utf-8")

    result = bp.provision_local_billing(runtime_dir=runtime, portal_dir=portal)
    assert result.stale_backend_env_keys == (
        "PORTAL_MANAGED_BRIDGE_ENABLED",
        "PORTAL_VECTOR_STORAGE_BRIDGE_ENABLED",
    )
    assert backend_env.read_text(encoding="utf-8") == original


def test_provision_cli_and_compose_overlay_selection(tmp_path, monkeypatch):
    runtime = tmp_path / "my-core-runtime"
    runtime.mkdir()
    portal = _make_portal_tree(tmp_path / "any-portal-location", with_stripe=False)
    bedrock_key = tmp_path / "bedrock-key"
    bedrock_key.write_text("token", encoding="utf-8")

    runner = CliRunner()
    result = runner.invoke(
        orchestration.app,
        [
            "--runtime-dir",
            str(runtime),
            "provision-billing",
            "--portal-dir",
            str(portal),
            "--bedrock-key-file",
            str(bedrock_key),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["status"] == "ok"
    assert payload["stripe_ready"] is False
    assert payload["core_network"] == "my-core-runtime_my_custom_network"
    assert payload["portal_exports_ca"] is True
    assert payload["admin_key_ready"] is False
    assert payload["bedrock_key_mounted"] is True
    assert "token" not in result.output

    monkeypatch.chdir(runtime)
    orch = orchestration.Orchestrator.__new__(orchestration.Orchestrator)
    orch.args = orchestration.SimpleNamespace(
        ollama=False, vllm=False, training=False, release_override=None
    )
    orch.base_compose = str(runtime / "docker-compose.yml")
    orch.ollama_compose = str(runtime / "docker-compose.ollama.yml")
    files = orch._compose_files()
    assert str(runtime / bp.BILLING_OVERLAY_FILENAME) in files


def test_platform_tools_share_only_the_bridge_secret_with_core(tmp_path):
    runtime = tmp_path / "runtime"
    creds = runtime / "credentials"
    creds.mkdir(parents=True)
    portal = _make_portal_tree(tmp_path / "portal")
    (portal / "apps/frontend/docker-compose.platform-tools.dev.yml").touch()
    secret = creds / bp.TOOL_SECRET_FILENAME
    policy = creds / bp.TOOL_POLICY_FILENAME
    secret.write_text("c" * 64)
    policy.write_text('{"policies":[{}]}')
    options = dict(runtime_dir=runtime, portal_dir=portal)
    result = bp.provision_local_billing(**options, platform_tools=True)
    overlay = result.core_overlay_path.read_text()
    assert "c" * 64 not in overlay
    services = yaml.safe_load(overlay)["services"]
    assert bp.TOOL_ENABLED in services["api"]["environment"]
    assert bp.TOOL_ENABLED not in services["ingestion-worker"]["environment"]
    assert services["api"]["volumes"][-1]["read_only"]
    assert policy.name not in overlay
    env = dotenv_values(result.portal_env_path)
    assert Path(env["PLATFORM_TOOL_BRIDGE_SECRET_PATH"]) == secret
    assert Path(env["PLATFORM_TOOL_BRIDGE_POLICY_PATH"]) == policy
    keep = '{"policies":[{"custom":true}]}'
    result.policy_path.write_text(keep)
    bp.provision_local_billing(**options)
    assert result.core_overlay_path.read_text() == overlay
    assert result.policy_path.read_text() == keep
    secret.unlink()
    with pytest.raises(bp.BillingProvisioningError, match="existing"):
        bp.provision_local_billing(**options)
    assert not secret.exists()


def test_sandbox_time_shares_only_the_bridge_secret_with_core(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _make_portal_tree(tmp_path / "portal")
    with pytest.raises(bp.BillingProvisioningError, match="Compose file"):
        bp.provision_local_billing(
            runtime_dir=runtime, portal_dir=portal, sandbox_time=True
        )
    (portal / "apps/frontend/docker-compose.sandbox-billing.dev.yml").touch()
    options = dict(runtime_dir=runtime, portal_dir=portal)
    result = bp.provision_local_billing(**options, sandbox_time=True)
    creds = runtime / "credentials"
    secret = (creds / bp.SANDBOX_SECRET_FILENAME).read_text().strip()
    policy = creds / bp.SANDBOX_POLICY_FILENAME
    assert json.loads(policy.read_text()) == bp.PLACEHOLDER_SANDBOX_POLICY
    overlay = result.core_overlay_path.read_text()
    assert secret not in overlay and policy.name not in overlay
    services = yaml.safe_load(overlay)["services"]
    assert bp.SANDBOX_ENABLED in services["api"]["environment"]
    assert bp.SANDBOX_ENABLED not in services["ingestion-worker"]["environment"]
    assert services["api"]["volumes"][-1]["read_only"]
    env = dotenv_values(result.portal_env_path)
    assert Path(env["SANDBOX_BRIDGE_POLICY_PATH"]) == policy
    assert Path(env["SANDBOX_BRIDGE_SECRET_PATH"]) == creds / bp.SANDBOX_SECRET_FILENAME
    bp.validate_existing_billing_secrets(runtime)
    # a later run without the option keeps what was chosen, and the same secret
    policy.write_text('{"rate_nanos_per_hour": 7}')
    bp.provision_local_billing(**options)
    assert result.core_overlay_path.read_text() == overlay
    assert (creds / bp.SANDBOX_SECRET_FILENAME).read_text().strip() == secret
    assert policy.read_text() == '{"rate_nanos_per_hour": 7}'
    (creds / bp.SANDBOX_SECRET_FILENAME).write_text(
        (creds / bp.MANAGED_SECRET_FILENAME).read_text()
    )
    with pytest.raises(bp.BillingProvisioningError, match="distinct"):
        bp.validate_existing_billing_secrets(runtime)


def test_no_redirect_or_rotation(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _make_portal_tree(tmp_path / "portal")
    env = portal / "apps/frontend/.env"
    env.write_text("CORE_NETWORK_NAME=another_runtime\n")
    with pytest.raises(bp.BillingProvisioningError, match="CORE_NETWORK_NAME"):
        bp.provision_local_billing(runtime_dir=runtime, portal_dir=portal)
    assert env.read_text() == "CORE_NETWORK_NAME=another_runtime\n"
    assert not (runtime / "credentials").exists()
    env.unlink()
    result = bp.provision_local_billing(runtime_dir=runtime, portal_dir=portal)
    result.vector_secret.path.unlink()
    with pytest.raises(bp.BillingProvisioningError, match="missing"):
        bp.provision_local_billing(runtime_dir=runtime, portal_dir=portal)
    assert not result.vector_secret.path.exists()


def test_core_is_given_the_authority_that_the_portal_signs_with(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _make_portal_tree(tmp_path / "portal")

    result = bp.provision_local_billing(runtime_dir=runtime, portal_dir=portal)

    exported = runtime / "credentials" / bp.PORTAL_CA_DIRNAME
    assert exported.is_dir()
    assert exported.stat().st_mode & 0o777 == 0o755
    portal_env = dotenv_values(result.portal_env_path)
    assert Path(portal_env[bp.PORTAL_CA_EXPORT_ENV]) == exported
    services = yaml.safe_load(result.core_overlay_path.read_text())["services"]
    for name in ("api", "ingestion-worker"):
        assert (
            "INTERNAL_TLS_CA_FILE=/run/portal-tls/root.crt"
            in services[name]["environment"]
        )
        mount = services[name]["volumes"][-1]
        assert mount["source"] == "./credentials/portal-tls"
        assert mount["target"] == "/run/portal-tls"
        assert mount["read_only"] is True


def test_a_portal_that_does_not_export_its_authority_is_reported(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _make_portal_tree(tmp_path / "portal", exports_ca=False)

    result = bp.provision_local_billing(runtime_dir=runtime, portal_dir=portal)

    assert result.portal_exports_ca is False


def test_the_example_admin_key_path_is_replaced_and_a_real_one_is_kept(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _make_portal_tree(tmp_path / "portal")

    first = bp.provision_local_billing(runtime_dir=runtime, portal_dir=portal)

    wired = dotenv_values(first.portal_env_path)["CORE_ADMIN_KEY_PATH"]
    assert Path(wired) == runtime / "credentials" / "admin-api-key"
    assert first.admin_key_ready is False

    own = tmp_path / "another-admin-key"
    own.write_text("ad_mine", encoding="utf-8")
    env = first.portal_env_path
    env.write_text(
        env.read_text(encoding="utf-8").replace(wired, own.as_posix()),
        encoding="utf-8",
    )
    second = bp.provision_local_billing(runtime_dir=runtime, portal_dir=portal)

    assert dotenv_values(env)["CORE_ADMIN_KEY_PATH"] == own.as_posix()
    assert second.admin_key_ready is True


def test_the_bedrock_key_is_mounted_into_the_api_only_and_kept(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _make_portal_tree(tmp_path / "portal")
    key = tmp_path / "private $keys" / "bedrock"
    key.parent.mkdir()
    key.write_text("bedrock-bearer-token", encoding="utf-8")
    options = dict(runtime_dir=runtime, portal_dir=portal)

    result = bp.provision_local_billing(**options, bedrock_key_file=key)

    overlay = result.core_overlay_path.read_text(encoding="utf-8")
    assert "bedrock-bearer-token" not in overlay
    services = yaml.safe_load(overlay)["services"]
    api = services["api"]
    assert "BEDROCK_API_KEY_FILE=/run/secrets/bedrock_api_key" in api["environment"]
    mount = api["volumes"][-1]
    assert mount["target"] == "/run/secrets/bedrock_api_key"
    assert mount["read_only"] is True
    assert mount["bind"] == {"create_host_path": False}
    # Compose reads "$" as a variable, so the path is written with it doubled.
    assert mount["source"] == key.resolve().as_posix().replace("$", "$$")
    assert "BEDROCK" not in str(services["ingestion-worker"])

    again = bp.provision_local_billing(**options)

    assert again.bedrock_key_file == key.resolve()
    assert again.core_overlay_path.read_text(encoding="utf-8") == overlay

    key.unlink()
    with pytest.raises(bp.BillingProvisioningError, match="missing or empty"):
        bp.provision_local_billing(**options)


@pytest.mark.parametrize("content", [None, ""])
def test_an_unusable_bedrock_key_file_stops_before_anything_is_written(
    tmp_path, content
):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _make_portal_tree(tmp_path / "portal")
    key = tmp_path / "bedrock"
    if content is not None:
        key.write_text(content, encoding="utf-8")

    with pytest.raises(bp.BillingProvisioningError, match="missing or empty"):
        bp.provision_local_billing(
            runtime_dir=runtime, portal_dir=portal, bedrock_key_file=key
        )

    assert not (runtime / "credentials").exists()
    assert not (runtime / bp.BILLING_OVERLAY_FILENAME).exists()


def test_the_tool_bridge_files_are_created_once_and_kept(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    portal = _make_portal_tree(tmp_path / "portal")
    (portal / "apps/frontend/docker-compose.platform-tools.dev.yml").touch()
    options = dict(runtime_dir=runtime, portal_dir=portal, platform_tools=True)

    first = bp.provision_local_billing(**options)

    creds = runtime / "credentials"
    secret = creds / bp.TOOL_SECRET_FILENAME
    value = secret.read_text(encoding="utf-8").strip()
    assert secret.stat().st_mode & 0o777 == 0o600
    assert value not in (
        first.managed_secret.path.read_text().strip(),
        first.vector_secret.path.read_text().strip(),
    )
    policy = json.loads((creds / bp.TOOL_POLICY_FILENAME).read_text())
    # a placeholder to bill with, not a price of the platform's
    assert policy == {"policies": [{"tool_name": "file_search", "rate_nanos": 1}]}

    bp.provision_local_billing(**options)

    assert secret.read_text(encoding="utf-8").strip() == value
