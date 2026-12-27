import re
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired

import pytest
import yaml
from dotenv import dotenv_values

from projectdavid_platform import runtime_storage as storage
from projectdavid_platform import start_orchestration as cli
from projectdavid_platform.runtime_reconcile import reconcile_compose

ROOT = Path(__file__).resolve().parents[1]


def model(backend):
    env = {"STORAGE_BACKEND": backend, "STORAGE_LOCAL_ROOT": storage.SHARED}
    if backend == "samba":
        env.update(
            SMBCLIENT_SERVER="samba_server",
            SMBCLIENT_SHARE="share",
            SMBCLIENT_USERNAME="user",
            SMBCLIENT_PASSWORD="example-only",
        )
    if backend == "s3":
        env.update(STORAGE_S3_BUCKET="example", STORAGE_S3_REGION="eu-west-1")
    mount = {"type": "bind", "source": "/data", "target": storage.SHARED}
    return {
        "services": {
            "api": {"environment": env, "volumes": [mount]},
            "ingestion-worker": {
                "environment": env.copy(),
                "volumes": [dict(mount, read_only=True)],
            },
        }
    }


@pytest.mark.parametrize("backend", storage.BACKENDS)
def test_each_backend(backend):
    storage.validate_storage(model(backend), backend)


@pytest.mark.parametrize("value", [None, "", "  ", "unknown"])
def test_no_guessing(value, monkeypatch):
    monkeypatch.setattr(
        storage.subprocess, "run", lambda *a, **kw: pytest.fail("called Docker")
    )
    with pytest.raises(storage.StorageError, match="STORAGE_BACKEND"):
        storage.check_storage([], value)


@pytest.mark.parametrize(
    "backend,key",
    [
        ("samba", "SMBCLIENT_PASSWORD"),
        ("samba", "SMBCLIENT_SERVER"),
        ("s3", "STORAGE_S3_BUCKET"),
        ("s3", "STORAGE_S3_REGION"),
        ("local", "STORAGE_LOCAL_ROOT"),
    ],
)
def test_missing_config(backend, key):
    config = model(backend)
    config["services"]["api"]["environment"][key] = " "
    with pytest.raises(storage.StorageError, match=key):
        storage.validate_storage(config, backend)


@pytest.mark.parametrize(
    "key",
    [
        "STORAGE_BACKEND",
        "SMBCLIENT_PASSWORD",
        "SMBCLIENT_PORT",
        "STORAGE_S3_PREFIX",
        "STORAGE_S3_ENDPOINT_URL",
    ],
)
def test_reject_worker_drift_without_leaking_values(key):
    config = model("samba")
    config["services"]["ingestion-worker"]["environment"][key] = "private-value"
    with pytest.raises(storage.StorageError, match=key) as failure:
        storage.validate_storage(config, "samba")
    assert "private-value" not in str(failure.value)


@pytest.mark.parametrize(
    "change", [{"read_only": False}, {"source": "/other"}, {"target": "/other"}]
)
def test_local_requires_same_read_only_mount(change):
    config = model("local")
    config["services"]["ingestion-worker"]["volumes"][0].update(change)
    with pytest.raises(storage.StorageError, match="read-only"):
        storage.validate_storage(config, "local")


def test_canonical_storage_contract():
    services = yaml.safe_load(
        (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    )["services"]

    def settings(name):
        return dict(
            item.split("=", 1)
            for item in services[name]["environment"]
            if item.startswith(("STORAGE_", "SMBCLIENT_", "SHARED_PATH="))
        )

    api = settings("api")
    assert api == settings("ingestion-worker")
    assert api["STORAGE_BACKEND"].startswith("${STORAGE_BACKEND:?")
    assert {
        "STORAGE_S3_REGION",
        "STORAGE_S3_BUCKET",
        "STORAGE_S3_PREFIX",
        "SMBCLIENT_PORT",
    } <= api.keys()
    assert "env_file" not in services["ingestion-worker"]
    assert (
        "${SHARED_PATH:-./shared_data}:/app/shared_data:ro"
        in services["ingestion-worker"]["volumes"]
    )


@pytest.mark.parametrize(
    "compose,service,names",
    [
        (compose, service, names)
        for compose in (
            "docker-compose.yml",
            "projectdavid_platform/docker-compose.yml",
        )
        for service, names in (
            (
                "ingestion-worker",
                ("INGESTION_PARSE_SECONDS", "INGESTION_PARSE_MEMORY_MB"),
            ),
            (
                "training-api",
                (
                    "TRAINING_MAX_DATASET_BYTES",
                    "TRAINING_MAX_DATASET_RECORDS",
                    "TRAINING_MAX_UNFINISHED_JOBS",
                    "TRAINING_MAX_PREPARATIONS",
                ),
            ),
        )
    ]
    + [
        (
            compose,
            "training-api",
            ("TRAINING_MAX_DATASET_BYTES", "TRAINING_MAX_PREPARATIONS"),
        )
        for compose in (
            "docker-compose.training.yml",
            "projectdavid_platform/docker-compose.training.yml",
        )
    ],
)
def test_a_documented_limit_reaches_the_service_that_reads_it(compose, service, names):
    """These services take no env_file: a limit that .env documents has to be listed."""
    documented = (ROOT / "projectdavid_platform" / ".env.example").read_text(
        encoding="utf-8"
    )
    environment = yaml.safe_load((ROOT / compose).read_text(encoding="utf-8"))[
        "services"
    ][service]["environment"]
    for name in names:
        assert f"# {name}=" in documented
        assert name in environment


def test_every_compose_file_pins_the_same_core_release():
    tags = set()
    for path in [
        *ROOT.glob("docker-compose*.yml"),
        *ROOT.glob("projectdavid_platform/docker-compose*.yml"),
    ]:
        tags.update(
            re.findall(
                r"thanosprime/projectdavid-core-[a-z-]+[:@]([^\s\"']+)",
                path.read_text(encoding="utf-8"),
            )
        )
    assert len(tags) == 1, tags


def test_upgrade_does_not_grant_a_new_bind(tmp_path):
    source = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    original = yaml.safe_load(source)
    del original["services"]["ingestion-worker"]["volumes"]
    base = tmp_path / "docker-compose.yml"
    base.write_text(yaml.safe_dump(original), encoding="utf-8")
    assert not reconcile_compose(
        packaged_compose=source,
        local_compose=base,
        overlay_path=tmp_path / "generated.yml",
    )


def test_standalone_bootstrap_does_not_backfill_selection(
    make_orchestrator, tmp_env, monkeypatch
):
    instance = make_orchestrator()
    assert "STORAGE_BACKEND" not in instance._DEFAULT_VALUES
    monkeypatch.setattr(instance, "_prompt_user_required", lambda *args: None)
    instance._generate_dot_env_file()
    assert dotenv_values(tmp_env)["STORAGE_BACKEND"] == "local"


def test_preflight_uses_rendered_model_before_start(
    make_orchestrator, tmp_env, monkeypatch
):
    instance = make_orchestrator()
    tmp_env.write_text("STORAGE_BACKEND=samba\n")
    monkeypatch.setattr(cli, "_enforce_runtime_license", lambda: True)
    monkeypatch.setattr(instance, "_has_docker", lambda: True)
    monkeypatch.setattr(instance, "_has_docker_compose", lambda: True)

    def render(command, **kwargs):
        assert command == [
            "docker",
            "compose",
            *instance._compose_files(),
            "config",
            "--format",
            "json",
        ]
        return CompletedProcess(
            command,
            0,
            stdout=b'{"services":{"api":{"environment":{"STORAGE_BACKEND":"local"}}}}',
        )

    monkeypatch.setattr(storage.subprocess, "run", render)
    assert instance._preflight() is False


def test_opaque_render_errors(monkeypatch):
    def fail(*args, **kwargs):
        raise TimeoutExpired("docker", 45, stderr="private-value")

    monkeypatch.setattr(storage.subprocess, "run", fail)
    with pytest.raises(storage.StorageError, match="Cannot render") as failure:
        storage.check_storage([], "s3")
    assert "private-value" not in str(failure.value)
