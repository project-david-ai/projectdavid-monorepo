"""An existing runtime is upgraded without being locked out and without keeping the exposure.

``OLD`` holds what an earlier release shipped, reduced to what matters here: data stores published
on every interface, no credential for Redis or Qdrant, and clients that present none.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
from importlib import resources

import pytest
import yaml
from dotenv import dotenv_values

from projectdavid_platform import runtime_reconcile as module
from projectdavid_platform import start_orchestration
from projectdavid_platform.start_orchestration import Orchestrator

PACKAGED = (resources.files("projectdavid_platform") / "docker-compose.yml").read_text(
    encoding="utf-8"
)
SHIPPED = yaml.safe_load(PACKAGED)["services"]

OLD = f"""
services:
  db:
    image: mysql:8.0
    environment:
      MYSQL_ROOT_PASSWORD: ${{MYSQL_ROOT_PASSWORD:-default}}
    ports:
      - "3307:3306"
      - "3308:3306"
  qdrant:
    image: qdrant/qdrant:v1
    environment:
      QDRANT__LOG_LEVEL: "INFO"
  redis:
    image: redis:7
    ports:
      - "6379:6379"
  api:
    image: {SHIPPED["api"]["image"]}
    env_file:
      - .env
    environment:
      - REDIS_URL=redis://redis:6379/0
      - QDRANT_URL=http://qdrant:6333
  ingestion-worker:
    image: {SHIPPED["ingestion-worker"]["image"]}
    environment:
      - QDRANT_URL=http://qdrant:6333
  training-worker:
    image: {SHIPPED["training-worker"]["image"]}
    profiles: ["training"]
    environment:
      - REDIS_URL=redis://redis:6379/0
  training-api:
    image: {SHIPPED["training-api"]["image"]}
    profiles: ["training"]
    environment:
      - REDIS_URL=redis://redis:6379/0
"""

WITH_PASSWORD = "REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379/0"


def reconcile(tmp_path, local: str, **kwargs):
    base = tmp_path / "docker-compose.yml"
    overlay = tmp_path / ".projectdavid-reconciled.yml"
    base.write_text(local, encoding="utf-8")
    module.reconcile_compose(
        packaged_compose=PACKAGED,
        local_compose=base,
        overlay_path=overlay,
        **kwargs,
    )
    assert base.read_text(encoding="utf-8") == local  # the operator's file is untouched
    text = overlay.read_text(encoding="utf-8") if overlay.exists() else ""
    return text, module.load_compose(text).get("services", {})


def test_an_old_runtime_gets_the_passwords_and_closes_its_data_stores(tmp_path):
    text, services = reconcile(tmp_path, OLD)

    assert "--requirepass" in services["redis"]["command"]
    for client in ("api", "training-api", "training-worker"):
        assert WITH_PASSWORD in services[client]["environment"], client
    for client in ("api", "ingestion-worker"):
        assert any(
            item.startswith("QDRANT_API_KEY=${QDRANT_API_KEY:?")
            for item in services[client]["environment"]
        ), client
    assert "QDRANT__SERVICE__API_KEY" in services["qdrant"]["environment"]
    assert services["db"]["ports"] == [
        "127.0.0.1:3307:3306",
        "127.0.0.1:3308:3306",
    ]
    assert services["redis"]["ports"] == ["127.0.0.1:6379:6379"]
    assert text.count("!override") == 2
    # the same file again, byte for byte
    assert reconcile(tmp_path, OLD)[0] == text


def test_each_port_that_an_upgrade_moves_is_named(tmp_path, caplog):
    reconcile(tmp_path, OLD)

    for service, published in (
        ("db", "127.0.0.1:3307:3306"),
        ("redis", "127.0.0.1:6379:6379"),
    ):
        assert f"{service} was published beyond this host" in caplog.text
        assert published in caplog.text
    assert "packages/platform/docs/UPDATING.md" in caplog.text


def merged(tmp_path, values: dict, *options: str) -> dict:
    """The services as Docker Compose reads the local file and its overlay together."""
    named = (
        dict.fromkeys(re.findall(r"\$\{([A-Z0-9_]+):\?", PACKAGED), "value") | values
    )
    (tmp_path / ".env").write_text(
        "".join(f"{key}={value}\n" for key, value in named.items()), encoding="utf-8"
    )
    rendered = subprocess.run(
        ["docker", "compose", "--project-directory", str(tmp_path)]
        + ["--env-file", str(tmp_path / ".env")]
        + ["-f", str(tmp_path / "docker-compose.yml")]
        + ["-f", str(tmp_path / ".projectdavid-reconciled.yml")]
        + [*options, "config", "--format", "json"],
        capture_output=True,
        text=True,
        # the shell's variables would win over the file's
        env={
            k: v
            for k, v in os.environ.items()
            if k not in named and k != "RAY_BIND_ADDRESS"
        },
    )
    if rendered.returncode and "compose" in rendered.stderr.lower()[:80]:
        pytest.skip("Docker Compose is not installed")
    assert rendered.returncode == 0, rendered.stderr
    return json.loads(rendered.stdout)["services"]


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker is not installed")
def test_compose_merges_the_upgraded_runtime_into_a_closed_stack(tmp_path):
    reconcile(tmp_path, OLD)
    values = {"REDIS_PASSWORD": "r3d1s", "QDRANT_API_KEY": "qdr4nt"}
    services = merged(tmp_path, values, "--profile", "training")

    for name in ("db", "redis"):
        ports = services[name]["ports"]
        assert ports and {p.get("host_ip") for p in ports} == {"127.0.0.1"}, name
    assert services["redis"]["command"][-1] == "r3d1s"
    for client in ("api", "training-api", "training-worker"):
        assert (
            services[client]["environment"]["REDIS_URL"]
            == "redis://:r3d1s@redis:6379/0"
        ), client
    assert services["qdrant"]["environment"]["QDRANT__SERVICE__API_KEY"] == "qdr4nt"
    assert services["ingestion-worker"]["environment"]["QDRANT_API_KEY"] == "qdr4nt"


@pytest.mark.parametrize(
    "local",
    [
        OLD.replace(
            "      - REDIS_URL=redis://redis:6379/0\n      - QDRANT_URL",
            "      - REDIS_URL=redis://redis:6379/3\n      - QDRANT_URL",
        ),
        OLD.replace(
            "      - REDIS_URL=redis://redis:6379/0\n      - QDRANT_URL",
            "      - REDIS_URL=${MY_REDIS_URL}\n      - QDRANT_URL",
        ),
        OLD.replace(
            "    image: redis:7\n",
            "    image: redis:7\n    command: redis-server --appendonly yes\n",
        ),
    ],
    ids=["own-address", "address-from-elsewhere", "own-command"],
)
def test_redis_gets_no_password_that_a_client_could_not_present(
    tmp_path, local, caplog
):
    assert local != OLD
    text, services = reconcile(tmp_path, local)

    assert "REDIS_PASSWORD" not in text and "requirepass" not in text
    assert "Redis still asks for no password" in caplog.text


def test_a_custom_redis_address_elsewhere_does_not_stop_the_password(tmp_path):
    local = OLD.replace(
        "      - REDIS_URL=redis://redis:6379/0\n      - QDRANT_URL",
        "      - REDIS_URL=redis://cache.internal:6379/0\n      - QDRANT_URL",
    )
    _, services = reconcile(tmp_path, local)

    assert "--requirepass" in services["redis"]["command"]
    assert "environment" not in services.get("api", {}) or not any(
        item.startswith("REDIS_URL") for item in services["api"]["environment"]
    )
    assert WITH_PASSWORD in services["training-worker"]["environment"]


def test_qdrant_gets_no_key_while_an_image_of_another_release_runs(tmp_path, caplog):
    local = OLD.replace(SHIPPED["api"]["image"], "projectdavid-api:older")
    text, services = reconcile(tmp_path, local)

    assert "QDRANT__SERVICE__API_KEY" not in text and "QDRANT_API_KEY" not in text
    assert "Qdrant still asks for no key" in caplog.text
    # Redis does not wait for it: every release reads the password from the address.
    assert "--requirepass" in services["redis"]["command"]


def test_ports_that_the_operator_chose_stay_and_are_named(tmp_path, caplog):
    local = OLD.replace('      - "6379:6379"\n', '      - "0.0.0.0:6379:6379"\n')
    _, services = reconcile(tmp_path, local)

    assert "ports" not in services["redis"]
    assert "redis publishes 0.0.0.0:6379:6379, beyond this host" in caplog.text


def test_an_upgrade_publishes_nothing_that_the_local_file_does_not(tmp_path):
    local = OLD.replace('    ports:\n      - "6379:6379"\n', "")
    _, services = reconcile(tmp_path, local)

    assert "ports" not in services["redis"]


def test_an_old_docker_compose_is_told_instead_of_given_a_tag_it_cannot_read(
    tmp_path, caplog
):
    text, services = reconcile(tmp_path, OLD, supports_override=lambda: False)

    assert "!override" not in text
    assert "ports" not in services["redis"] and "ports" not in services["db"]
    assert "127.0.0.1:6379:6379" in caplog.text


@pytest.mark.parametrize(
    ("version", "reads_override"),
    [("2.24.3", False), ("2.24.4", True), ("v5.8.1", True), ("", False)],
)
def test_the_override_tag_needs_compose_2_24_4(version, reads_override):
    instance = Orchestrator.__new__(Orchestrator)
    instance._run_command = lambda *a, **k: subprocess.CompletedProcess(
        a, 0, stdout=f"{version}\n"
    )
    assert instance._compose_supports_override() is reads_override


def test_selecting_a_profile_does_not_ask_for_the_new_secrets(tmp_path):
    env = tmp_path / ".env"
    lines = ["STORAGE_BACKEND=local", "DATABASE_URL=mysql+pymysql://u:p@db/x"]
    lines += [
        f"{key}={module.generate_secret(key)}"
        for key in Orchestrator._GENERATED_SECRETS
        if key not in {"REDIS_PASSWORD", "QDRANT_API_KEY"}
    ]
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")

    assert Orchestrator._profile_backend("sovereign", env) == "local"
    # and the next step of the same run adds them
    added = module.reconcile_env(
        env, generated_names=Orchestrator._GENERATED_SECRETS, defaults={}
    )
    assert set(added) == {"REDIS_PASSWORD", "QDRANT_API_KEY"}
    values = dotenv_values(env)
    assert len(values["REDIS_PASSWORD"]) == len(values["QDRANT_API_KEY"]) == 64


def test_a_running_profile_service_is_recreated_for_the_new_address(tmp_path):
    reconcile(tmp_path, OLD)
    instance = Orchestrator.__new__(Orchestrator)
    instance.log = module.log
    instance.compose_config = module.load_compose(OLD)
    instance._reconciled_compose_overlay = tmp_path / ".projectdavid-reconciled.yml"
    instance._compose_files = lambda: ["-f", "docker-compose.yml"]
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="api\ntraining-api\n")

    instance._run_command = run
    instance._refresh_profile_clients()

    assert commands[-1][-4:] == ["up", "-d", "--no-deps", "training-api"]


# ── Compute interfaces (T206) ────────────────────────────────────────────────────────
PACKAGE_FILES = resources.files("projectdavid_platform")
NGINX = (PACKAGE_FILES / "docker" / "nginx" / "nginx.conf").read_text(encoding="utf-8")
OLLAMA = (PACKAGE_FILES / "docker-compose.ollama.yml").read_text(encoding="utf-8")
FIXTURES = pathlib.Path(__file__).parent / "fixtures"
#: nginx.conf as earlier releases shipped it, with its routes to Ray and Jaeger.
SHIPPED_NGINX = (FIXTURES / "nginx-shipped-open.conf").read_text(encoding="utf-8")
#: And as later ones did, with one allowance of requests for everybody behind a proxy.
ONE_ALLOWANCE = (FIXTURES / "nginx-shipped-one-allowance.conf").read_text(
    encoding="utf-8"
)

OLD_COMPUTE = f"""
services:
  api:
    image: {SHIPPED["api"]["image"]}
    env_file:
      - .env
    environment:
      - REDIS_URL=redis://:${{REDIS_PASSWORD}}@redis:6379/0
  inference-worker:
    image: {SHIPPED["inference-worker"]["image"]}
    profiles: ["vllm", "training"]
    ports:
      - "8002:8000"
      - "8265:8265"
      - "10001:10001"
  nginx:
    image: nginx:alpine
    ports:
      - "80:80"
    volumes:
      - ./docker/nginx/nginx.conf:/etc/nginx/nginx.conf:ro
"""


def with_proxy(tmp_path, text=SHIPPED_NGINX):
    path = tmp_path / "docker" / "nginx" / "nginx.conf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_the_proxy_stops_serving_ray_and_jaeger_and_ray_leaves_the_network(tmp_path):
    local = with_proxy(tmp_path)
    text, services = reconcile(tmp_path, OLD_COMPUTE, packaged_nginx=NGINX)

    assert services["inference-worker"]["ports"] == SHIPPED["inference-worker"]["ports"]
    assert services["nginx"]["volumes"] == [
        "./.projectdavid-reconciled.nginx.conf:/etc/nginx/nginx.conf:ro"
    ]
    copy = tmp_path / ".projectdavid-reconciled.nginx.conf"
    assert copy.read_text(encoding="utf-8").endswith(NGINX)
    assert "inference_worker" not in NGINX and "jaeger_ui" not in NGINX
    assert local.read_text(encoding="utf-8") == SHIPPED_NGINX  # untouched
    assert reconcile(tmp_path, OLD_COMPUTE, packaged_nginx=NGINX)[0] == text


def nginx_label(service, name="projectdavid.nginx-config"):
    found = [
        value.partition("=")[2]
        for value in service.get("labels") or []
        if value.startswith(f"{name}=")
    ]
    assert len(found) == 1, service.get("labels")
    return found[0]


def test_a_runtime_of_a_later_release_gets_the_new_allowances_too(tmp_path):
    """Its proxy already has the label: it is recreated because the value is another one."""
    local = with_proxy(tmp_path, ONE_ALLOWANCE)
    before = PACKAGED.replace(
        nginx_label(SHIPPED["nginx"]), "7d45cb100a38"  # as that release had it
    )
    text, services = reconcile(tmp_path, before, packaged_nginx=NGINX)

    assert services["nginx"] == {
        "labels": [f"projectdavid.nginx-config={nginx_label(SHIPPED['nginx'])}"],
        "volumes": ["./.projectdavid-reconciled.nginx.conf:/etc/nginx/nginx.conf:ro"],
    }
    copy = tmp_path / ".projectdavid-reconciled.nginx.conf"
    assert copy.read_text(encoding="utf-8").endswith(NGINX)
    assert local.read_text(encoding="utf-8") == ONE_ALLOWANCE  # untouched
    assert reconcile(tmp_path, before, packaged_nginx=NGINX)[0] == text
    # The next change of the file recreates the proxy again, although the mount stays the same.
    _, services = reconcile(tmp_path, before, packaged_nginx=NGINX + "\n")
    assert nginx_label(services["nginx"]) != nginx_label(SHIPPED["nginx"])


def test_the_label_of_the_proxy_changes_with_its_configuration():
    digest = hashlib.sha256(NGINX.encode("utf-8")).hexdigest()
    assert nginx_label(SHIPPED["nginx"]) == digest[:12]


# ── The collector of traces, and what a container may keep and use ───────────────────
COLLECTOR = (PACKAGE_FILES / "docker" / "otel" / "otel-config.yaml").read_text(
    encoding="utf-8"
)
#: Its configuration as earlier releases shipped it: each trace went into the container's log.
PRINTING = (FIXTURES / "otel-shipped-printing.yaml").read_text(encoding="utf-8")
OLD_COLLECTOR = """
services:
  otel-collector:
    image: otel/opentelemetry-collector-contrib:1
    restart: always
    command: ["--config=/etc/otel-config.yaml"]
    volumes:
      - ./docker/otel/otel-config.yaml:/etc/otel-config.yaml
"""


def with_collector(tmp_path, text=PRINTING):
    path = tmp_path / "docker" / "otel" / "otel-config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_an_upgrade_ends_the_printing_of_every_trace(tmp_path, caplog):
    local = with_collector(tmp_path)
    text, services = reconcile(tmp_path, OLD_COLLECTOR, packaged_collector=COLLECTOR)

    copy = ".projectdavid-reconciled.otel-config.yaml"
    assert services["otel-collector"]["volumes"] == [
        f"./{copy}:/etc/otel-config.yaml:ro"
    ]
    written = (tmp_path / copy).read_text(encoding="utf-8")
    assert written.splitlines()[0].endswith("otel-config.yaml is left as it is.")
    assert yaml.safe_load(written) == yaml.safe_load(COLLECTOR)
    told = yaml.safe_load(COLLECTOR)
    assert set(told["exporters"]) == {"otlp/jaeger"}
    assert told["service"]["pipelines"]["traces"]["exporters"] == ["otlp/jaeger"]
    assert local.read_text(encoding="utf-8") == PRINTING  # untouched
    label = nginx_label(services["otel-collector"], "projectdavid.otel-config")
    assert label == hashlib.sha256(COLLECTOR.encode("utf-8")).hexdigest()[:12]
    assert label == nginx_label(SHIPPED["otel-collector"], "projectdavid.otel-config")
    assert "every caller" not in caplog.text
    again = reconcile(tmp_path, OLD_COLLECTOR, packaged_collector=COLLECTOR)
    assert again[0] == text


@pytest.mark.parametrize("own", [PRINTING + "# mine\n", COLLECTOR])
def test_another_configuration_of_the_collector_is_left(tmp_path, own):
    with_collector(tmp_path, own)
    _, services = reconcile(tmp_path, OLD_COLLECTOR, packaged_collector=COLLECTOR)

    assert "volumes" not in services["otel-collector"]
    assert not list(tmp_path.glob(".projectdavid-reconciled.otel*"))


def test_an_upgrade_bounds_the_log_and_the_memory_of_a_running_stack(tmp_path):
    _, services = reconcile(tmp_path, OLD)

    for name in ("db", "qdrant", "redis", "api", "ingestion-worker"):
        assert services[name]["logging"] == SHIPPED[name]["logging"]
        assert services[name]["mem_limit"] == SHIPPED[name]["mem_limit"]


@pytest.mark.parametrize(
    "own, left_out",
    [
        ("logging: {driver: awslogs, options: {awslogs-group: mine}}", ["logging"]),
        ("logging: {driver: local}", ["logging"]),
        ("mem_limit: 20g", []),
        ("mem_reservation: 6g", ["mem_limit"]),
        ("deploy: {resources: {limits: {memory: 20g}}}", ["mem_limit"]),
        ("deploy: {resources: {reservations: {memory: 6g}}}", ["mem_limit"]),
        (
            "deploy: {resources: {limits: {cpus: '3', pids: 90}}}",
            ["cpus", "pids_limit"],
        ),
        ("deploy: {replicas: 1}", []),
    ],
)
def test_an_operators_own_way_to_limit_a_service_gets_no_second_one(
    tmp_path, own, left_out
):
    """Docker and Compose refuse a service whose limits are said twice."""
    service = SHIPPED["sandbox"]
    limits = ("logging", "mem_limit", "cpus", "pids_limit", "oom_score_adj")
    assert set(limits) <= set(service)
    local = f"services:\n  sandbox:\n    image: {service['image']}\n    {own}\n"
    _, services = reconcile(tmp_path, local)

    added = set(services["sandbox"])
    expected = {name for name in limits if name not in left_out}
    if own.startswith("mem_limit"):
        expected.discard("mem_limit")  # it has its own, which stays
    assert added & set(limits) == expected
    assert "deploy" not in added


PRIVILEGED = f"""
services:
  sandbox:
    image: {SHIPPED["sandbox"]["image"]}
    cap_add: [SYS_ADMIN]
    devices: [/dev/fuse]
    security_opt: [seccomp:unconfined, apparmor:unconfined]
"""


@pytest.mark.parametrize(
    "local",
    [PRIVILEGED, PRIVILEGED.replace(", apparmor:unconfined", "")],
    ids=["december", "before"],
)
def test_the_sandbox_of_an_old_runtime_gets_the_privileges_of_this_release(
    tmp_path, caplog, local
):
    """``cap_drop`` beside the old ``cap_add`` would take away what its supervisor needs."""
    text, services = reconcile(tmp_path, local)

    sandbox, shipped = services["sandbox"], SHIPPED["sandbox"]
    assert sandbox["cap_drop"] == shipped["cap_drop"] == ["ALL"]
    assert sandbox["cap_add"] == shipped["cap_add"]
    assert sandbox["devices"] == [] and "devices" not in shipped
    assert sandbox["security_opt"] == shipped["security_opt"]
    assert text.count("!override") == 3
    assert "capabilities" not in caplog.text


@pytest.mark.parametrize(
    "local, compose_overrides, why",
    [
        (
            PRIVILEGED.replace("[SYS_ADMIN]", "[SYS_ADMIN, NET_ADMIN]"),
            True,
            "its cap_add is your own",
        ),
        (PRIVILEGED.replace("/dev/fuse", "/dev/kvm"), True, "its cap_add is your own"),
        (PRIVILEGED, False, "older than 2.24.4"),
    ],
    ids=["own capabilities", "own device", "old compose"],
)
def test_privileges_that_cannot_be_replaced_stay_as_they_are(
    tmp_path, caplog, local, compose_overrides, why
):
    _, services = reconcile(
        tmp_path, local, supports_override=lambda: compose_overrides
    )

    assert not {"cap_drop", "cap_add", "devices", "security_opt"} & set(
        services["sandbox"]
    )
    assert "sandbox keeps Docker's default capabilities" in caplog.text
    assert why in caplog.text


def test_a_sandbox_without_privileges_of_its_own_gets_those_of_this_release(tmp_path):
    local = f"services:\n  sandbox:\n    image: {SHIPPED['sandbox']['image']}\n"
    _, services = reconcile(tmp_path, local)

    for key in ("cap_drop", "cap_add", "security_opt"):
        assert services["sandbox"][key] == SHIPPED["sandbox"][key]


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker is not installed")
def test_compose_merges_the_old_sandbox_into_the_privileges_of_this_release(tmp_path):
    reconcile(tmp_path, PRIVILEGED)
    sandbox = merged(tmp_path, {})["sandbox"]

    assert sandbox["cap_drop"] == ["ALL"] and not sandbox.get("devices")
    for key in ("cap_add", "security_opt"):
        assert sandbox[key] == SHIPPED["sandbox"][key]


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker is not installed")
def test_compose_merges_the_upgraded_proxy_and_publishes_ray_on_loopback(tmp_path):
    with_proxy(tmp_path)
    reconcile(tmp_path, OLD_COMPUTE, packaged_nginx=NGINX)
    services = merged(tmp_path, {}, "--profile", "vllm")

    ports = services["inference-worker"]["ports"]
    assert len(ports) == 3 and {p.get("host_ip") for p in ports} == {"127.0.0.1"}
    sources = [
        volume["source"]
        for volume in services["nginx"]["volumes"]
        if volume["target"] == "/etc/nginx/nginx.conf"
    ]
    assert sources == [str(tmp_path / ".projectdavid-reconciled.nginx.conf")]


def test_the_operators_own_proxy_configuration_is_left_and_its_routes_named(
    tmp_path, caplog
):
    with_proxy(tmp_path, SHIPPED_NGINX.replace("worker_connections 1024", "w 1"))
    _, services = reconcile(tmp_path, OLD_COMPUTE, packaged_nginx=NGINX)

    assert "volumes" not in services.get("nginx", {})
    assert not (tmp_path / ".projectdavid-reconciled.nginx.conf").exists()
    assert "serves inference_worker, jaeger_ui to every caller" in caplog.text


def test_a_runtime_of_this_release_is_not_warned(tmp_path, caplog):
    with_proxy(tmp_path, NGINX)
    text, _ = reconcile(tmp_path, PACKAGED, packaged_nginx=NGINX)

    assert not text and "beyond this host" not in caplog.text
    assert "every caller" not in caplog.text


def test_the_old_ollama_port_is_published_on_loopback(tmp_path):
    local = 'services:\n  ollama:\n    image: ollama/ollama\n    ports:\n      - "11434:11434"\n'
    base = tmp_path / "docker-compose.ollama.yml"
    base.write_text(local, encoding="utf-8")
    overlay = tmp_path / ".projectdavid-reconciled.ollama.yml"
    module.reconcile_compose(
        packaged_compose=OLLAMA, local_compose=base, overlay_path=overlay
    )

    ports = module.load_compose(overlay.read_text(encoding="utf-8"))
    assert ports["services"]["ollama"]["ports"] == ["127.0.0.1:11434:11434"]


@pytest.mark.parametrize("managed", [False, True])
def test_a_running_inference_worker_is_recreated_off_the_network(tmp_path, managed):
    with_proxy(tmp_path)
    reconcile(tmp_path, OLD_COMPUTE, packaged_nginx=NGINX)
    instance = Orchestrator.__new__(Orchestrator)
    instance.log = module.log
    instance.managed_runtime = managed
    instance.compose_config = module.load_compose(PACKAGED if managed else OLD_COMPUTE)
    instance._reconciled_compose_overlay = (
        None if managed else tmp_path / ".projectdavid-reconciled.yml"
    )
    instance._compose_files = lambda: ["-f", "docker-compose.yml"]
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="inference-worker\n")

    instance._run_command = run
    instance._refresh_profile_clients()

    assert commands[-1][-4:] == ["up", "-d", "--no-deps", "inference-worker"]


@pytest.mark.parametrize("given", [None, "10.0.0.5"])
def test_a_joining_worker_publishes_ray_serve_where_the_operator_says(
    monkeypatch, tmp_path, given
):
    kwargs = {} if given is None else {"bind_address": given}
    worker = start_orchestration.WorkerNodeOrchestrator(
        head_ip="192.0.2.1",
        ray_port=10001,
        serve_port=8000,
        hf_cache_path=str(tmp_path / "hf"),
        shared_path=str(tmp_path / "shared"),
        pull=False,
        verbose=False,
        **kwargs,
    )
    monkeypatch.setattr(start_orchestration.shutil, "which", lambda name: name)
    monkeypatch.setattr(worker, "_check_nvidia", lambda: True)
    monkeypatch.setattr(worker, "_verify_head_reachable", lambda: True)
    commands = []
    monkeypatch.setattr(worker, "_run_command", lambda cmd, **k: commands.append(cmd))

    worker.join()

    published = [
        commands[-1][i + 1]
        for i, part in enumerate(commands[-1])
        if part == "--publish"
    ]
    assert published == [f"{given or '127.0.0.1'}:8000:8000"]
